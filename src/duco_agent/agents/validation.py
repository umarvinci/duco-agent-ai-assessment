"""Validation and reflection agent.

Checks the newest results of each produced stage with deterministic, independent checks
and turns failures into actionable corrections routed to the responsible agent, bounded
by retry counters; what retries cannot fix becomes an issue for a human. Reflection is
evidence-based (recomputed invariants, fresh insurer data, cross-modal comparison), not a
model asked whether its answer looks right.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from duco_agent.agents.common import issue_from_finding, new_issue, resolve
from duco_agent.domain.invariants import scenario_violations
from duco_agent.domain.money import ZERO
from duco_agent.domain.scenarios import PriorityMode, chronological, covering_policies
from duco_agent.insurance.client import InsurerError
from duco_agent.insurance.models import ClaimSimulationRequest
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import (
    AgentState,
    Correction,
    Node,
    Stage,
    StageStatus,
)
from duco_agent.schemas.case import Issue
from duco_agent.schemas.documents import BillingDocument, DocumentType, UserIntent
from duco_agent.schemas.evidence import FindingCode, RouteHint, Severity
from duco_agent.validation.documents import blocks_acceptance, validate_case

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps

STAGE_ORDER = (Stage.INTAKE, Stage.CLINICAL, Stage.INSURANCE, Stage.COB, Stage.OUTPUTS)
REVIEWER_PREFIX = "Approved by reviewer"

BLOCKING_INTAKE = {
    FindingCode.PROMPT_INJECTION_SUSPECTED,
    FindingCode.PATIENT_IDENTITY_MISMATCH,
    FindingCode.UNKNOWN_PATIENT,
    FindingCode.UNCLASSIFIED_DOCUMENT,
}
BLOCKING_CLINICAL = {
    FindingCode.UNSUPPORTED_CODE,
    FindingCode.UNSUPPORTED_PROCEDURE_EVIDENCE,
    FindingCode.CODE_DESCRIPTION_MISMATCH,
}


@dataclass
class Outcome:
    issues: list[Issue] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _can_retry(state: AgentState, deps: AgentDeps, node: Node) -> bool:
    return state.get("attempts", {}).get(node, 0) < 1 + deps.settings.max_node_retries


def _intake(state: AgentState, deps: AgentDeps) -> Outcome:
    out = Outcome()
    for doc_id, reason in state.get("rejected_documents", {}).items():
        out.issues.append(
            new_issue(
                "validation.intake",
                f"Upload {doc_id} rejected: {reason}",
                blocking=True,
                key=f"rejected-{doc_id}",
                document_ids=(doc_id,),
            )
        )
    extractions = state.get("extractions", {})
    redo: list[str] = []
    for doc_id, ex in sorted(extractions.items()):
        codes = {f.code for f in ex.findings}
        failed = ex.content is None or FindingCode.EXTRACTION_FAILED in codes
        if FindingCode.PROMPT_INJECTION_SUSPECTED in codes:
            # Never re-process or obey suspected instructions; a person must look first.
            for f in ex.findings:
                if f.code in BLOCKING_INTAKE or f.code is FindingCode.EXTRACTION_FAILED:
                    out.issues.append(
                        issue_from_finding(
                            f, "validation.intake", blocking=True, route=RouteHint.HUMAN_REVIEW
                        )
                    )
            continue
        if failed or blocks_acceptance(ex.findings):
            redo.append(doc_id)
            continue
        for f in ex.findings:
            if f.code in BLOCKING_INTAKE:
                out.issues.append(
                    issue_from_finding(
                        f, "validation.intake", blocking=True, route=RouteHint.HUMAN_REVIEW
                    )
                )
        if ex.review_required and not codes & BLOCKING_INTAKE:
            detail = ", ".join(sorted(c.value for c in codes)) or "low confidence"
            out.issues.append(
                new_issue(
                    "validation.intake",
                    f"Document {doc_id}: extracted values need confirmation ({detail}).",
                    blocking=False,
                    key=f"review-{doc_id}",
                    document_ids=(doc_id,),
                )
            )
    if redo:
        if _can_retry(state, deps, Node.INTAKE):
            out.corrections.append(
                Correction(
                    target=Node.INTAKE,
                    stage=Stage.INTAKE,
                    action="re_extract_extended",
                    document_ids=tuple(redo),
                    reason=f"extraction rejected for {', '.join(redo)}; retry with extended OCR",
                )
            )
        else:
            for doc_id in redo:
                out.issues.append(
                    new_issue(
                        "validation.intake",
                        f"Document {doc_id} could not be extracted reliably after retries; "
                        "enter or confirm its details manually.",
                        blocking=True,
                        key=f"failed-{doc_id}",
                        document_ids=(doc_id,),
                    )
                )
    usable = [e for e in extractions.values() if e.content is not None]
    for f in validate_case(usable):
        if f.code is FindingCode.MISSING_DOCUMENT:
            needs_evidence = f.route_to is RouteHint.CLINICAL_REVIEW  # surgery lacks a report
            out.issues.append(
                issue_from_finding(
                    f, "validation.intake", blocking=needs_evidence, route=RouteHint.HUMAN_REVIEW
                )
            )
        elif f.code in BLOCKING_INTAKE:
            out.issues.append(
                issue_from_finding(
                    f, "validation.intake", blocking=True, route=RouteHint.HUMAN_REVIEW
                )
            )
        else:
            out.issues.append(issue_from_finding(f, "validation.intake", blocking=False))
    if (
        not any(
            e.document_type in (DocumentType.BILLING_INVOICE, DocumentType.SURGICAL_ESTIMATE)
            for e in usable
        )
        and not redo
    ):
        out.issues.append(
            new_issue(
                "validation.intake",
                "No bill or estimate was found to coordinate.",
                blocking=True,
                key="no-billing",
            )
        )
    return out


def _clinical(state: AgentState, deps: AgentDeps) -> Outcome:
    out = Outcome()
    coding = state.get("coding")
    if state.get("clinical_error"):
        if _can_retry(state, deps, Node.INTAKE):
            out.corrections.append(
                Correction(
                    target=Node.INTAKE,
                    stage=Stage.INTAKE,
                    action="re_extract_extended",
                    document_ids=tuple(state.get("extractions", {})),
                    reason=f"claim could not be built: {state['clinical_error']}",
                )
            )
        else:
            out.issues.append(
                new_issue(
                    "validation.clinical", state["clinical_error"], blocking=True, key="claim-build"
                )
            )
    if coding is not None:
        for f in coding.findings:
            blocking = f.code in BLOCKING_CLINICAL
            route = RouteHint.CLINICAL_REVIEW if blocking else RouteHint.HUMAN_REVIEW
            out.issues.append(
                issue_from_finding(f, "validation.clinical", blocking=blocking, route=route)
            )
    if not state.get("claims") and not out.corrections:
        out.issues.append(
            new_issue(
                "validation.clinical", "No claim could be built.", blocking=True, key="no-claims"
            )
        )
    for view in state.get("claims", []):
        if view.provisional_reasons:
            out.issues.append(
                new_issue(
                    "validation.clinical",
                    f"{view.claim.claim_id}: " + "; ".join(view.provisional_reasons),
                    blocking=False,
                    key=f"provisional-{view.claim.claim_id}",
                    document_ids=view.source_document_ids,
                )
            )
    return out


def _insurance(state: AgentState, deps: AgentDeps) -> Outcome:
    out = Outcome()
    errors = state.get("insurer_errors", {})
    if errors:
        if _can_retry(state, deps, Node.INSURANCE):
            out.corrections.append(
                Correction(
                    target=Node.INSURANCE,
                    stage=Stage.INSURANCE,
                    action="retry_insurer_apis",
                    reason=f"insurer API failure: {', '.join(sorted(errors))}",
                )
            )
        else:
            for insurer_id, err in errors.items():
                out.issues.append(
                    new_issue(
                        "validation.insurance",
                        f"{insurer_id} unavailable after bounded retries ({err[:120]}). Retry "
                        "later or continue with a reviewer's approval.",
                        blocking=True,
                        route=RouteHint.INSURANCE,
                        key=f"unavailable-{insurer_id}",
                    )
                )
        return out
    members = state.get("memberships", [])
    policies = state.get("policies", {})
    auth_keys = {(a.claim_id, a.policy_id) for a in state.get("authorizations", [])}
    for view in state.get("claims", []):
        claim = view.claim
        covering = [m for m in members if m.patient_name.lower() == claim.patient_name.lower()]
        if not covering:
            out.issues.append(
                new_issue(
                    "validation.insurance",
                    f"{claim.claim_id}: patient is not a verified member of any policy.",
                    blocking=True,
                    key=f"no-member-{claim.claim_id}",
                )
            )
        for m in covering:
            if m.policy_id not in policies:
                out.corrections.append(
                    Correction(
                        target=Node.INSURANCE,
                        stage=Stage.INSURANCE,
                        action="retry_insurer_apis",
                        reason=f"missing benefits for {m.policy_id}",
                    )
                )
            if (claim.claim_id, m.policy_id) not in auth_keys:
                out.issues.append(
                    new_issue(
                        "validation.insurance",
                        f"{claim.claim_id}: no authorisation rules from {m.policy_id}.",
                        blocking=True,
                        key=f"no-auth-{claim.claim_id}-{m.policy_id}",
                    )
                )
    if out.corrections and not _can_retry(state, deps, Node.INSURANCE):
        out.corrections = []
        out.issues.append(
            new_issue(
                "validation.insurance",
                "Insurer benefits incomplete after retries.",
                blocking=True,
                key="benefits-incomplete",
            )
        )
    for note in state.get("coverage_notes", []):
        out.issues.append(
            new_issue(
                "validation.insurance", note, blocking=False, key=note, severity=Severity.INFO
            )
        )
    return out


def _cob(state: AgentState, deps: AgentDeps) -> Outcome:
    out = Outcome()
    baseline, optimization = state.get("baseline"), state.get("optimization")
    snapshots = state.get("policies", {})
    policies = {pid: s.terms for pid, s in snapshots.items()}
    problems: list[str] = []
    if state.get("cob_error"):
        problems.append(state["cob_error"])
    if baseline is None or optimization is None:
        problems.append("no baseline scenario was produced")
    else:
        for scenario in (baseline, optimization.best, *optimization.alternatives):
            problems += scenario_violations(scenario, policies)
        billed_docs = sum(
            (
                e.content.total.value
                for e in state.get("extractions", {}).values()
                if isinstance(e.content, BillingDocument) and e.content.total
            ),
            ZERO,
        )
        billed_claims = sum((v.claim.billed for v in state.get("claims", [])), ZERO)
        if billed_docs != billed_claims:
            out.notes.append(f"document totals {billed_docs} vs claim lines {billed_claims}")
            out.issues.append(
                new_issue(
                    "validation.cob",
                    f"Claim lines total {billed_claims} but documents state {billed_docs}.",
                    blocking=True,
                    key="billed-mismatch",
                    route=RouteHint.COB,
                    severity=Severity.ERROR,
                )
            )
    if problems:
        detail = "; ".join(dict.fromkeys(problems))[:400]
        if _can_retry(state, deps, Node.COB):
            out.corrections.append(
                Correction(target=Node.COB, stage=Stage.COB, action="recompute", reason=detail)
            )
        else:
            out.issues.append(
                new_issue(
                    "validation.cob",
                    f"Financial validation failed after retries: {detail}",
                    blocking=True,
                    key="cob-invalid",
                    route=RouteHint.COB,
                    severity=Severity.ERROR,
                )
            )
        return out
    # Plan completeness: the tools chosen must answer what the user asked.
    asked = {UserIntent.DETERMINE_PAYMENT_ORDER, UserIntent.ESTIMATE_OUT_OF_POCKET}
    dual = any(
        len(covering_policies(v.claim.patient_name, policies)) > 1 for v in state.get("claims", [])
    )
    if asked & set(state.get("intents", [])) and dual and len(optimization.alternatives) <= 1:
        reason = (
            "the user asked about payment order or out-of-pocket for a patient with dual "
            "coverage, but the plan compared no alternative payer orders"
        )
        if _can_retry(state, deps, Node.COB):
            out.corrections.append(
                Correction(target=Node.COB, stage=Stage.COB, action="replan", reason=reason)
            )
            return out
        out.issues.append(
            new_issue(
                "validation.cob",
                f"Recommendation unavailable: {reason}.",
                blocking=False,
                key="plan-incomplete",
                severity=Severity.WARNING,
            )
        )
    # Freshness: balances may have changed since retrieval.
    stale = []
    for pid, snap in sorted(snapshots.items()):
        client = deps.insurers[snap.terms.insurer_id]
        try:
            fresh = client.get_balances(pid)
        except InsurerError as exc:
            out.issues.append(
                new_issue(
                    "validation.cob",
                    f"Could not re-check balances for {pid}: {type(exc).__name__}",
                    blocking=False,
                    key=f"fresh-{pid}",
                    severity=Severity.INFO,
                )
            )
            continue
        if fresh != snap.balances:
            stale.append(pid)
    if stale:
        if _can_retry(state, deps, Node.INSURANCE):
            out.corrections.append(
                Correction(
                    target=Node.INSURANCE,
                    stage=Stage.INSURANCE,
                    action="refresh_balances",
                    reason=f"benefit balances changed since retrieval for {', '.join(stale)}",
                )
            )
        else:
            out.issues.append(
                new_issue(
                    "validation.cob",
                    "Benefit balances keep changing; confirm with the insurers.",
                    blocking=True,
                    key="stale-balances",
                )
            )
        return out
    # Independent cross-check: each insurer simulates its first primary claim itself.
    choice = state.get("selected_mode") is PriorityMode.POLICYHOLDER_CHOICE
    selected = optimization.best if choice else baseline
    checked: set[str] = set()
    for result in chronological([c.claim for c in selected.claims]):
        claim_result = selected.claim(result.claim_id)
        primary = claim_result.payers[0]
        if primary.policy_id in checked:
            continue
        checked.add(primary.policy_id)
        client = deps.insurers[snapshots[primary.policy_id].terms.insurer_id]
        try:
            sim = client.simulate_claim(
                primary.policy_id, ClaimSimulationRequest(claim=claim_result.claim, rank=1)
            )
        except InsurerError as exc:
            out.notes.append(f"simulation unavailable for {primary.policy_id}: {exc}")
            continue
        if (
            sim.payer.paid != primary.paid
            and primary.state_before == snapshots[primary.policy_id].balances
        ):
            out.issues.append(
                new_issue(
                    "validation.cob",
                    f"{primary.policy_id} simulation ({sim.payer.paid}) disagrees "
                    f"with the engine ({primary.paid}) for {result.claim_id}.",
                    blocking=True,
                    key=f"sim-{primary.policy_id}",
                    route=RouteHint.COB,
                    severity=Severity.ERROR,
                )
            )
        else:
            out.notes.append(f"{primary.policy_id} simulation agrees for {result.claim_id}")
    return out


def _outputs(state: AgentState, deps: AgentDeps) -> Outcome:
    from duco_agent.outputs.consistency import check_outputs

    out = Outcome()
    case = state.get("case")
    if case is None:
        problems = ["no case result was assembled"]
    else:
        source = " ".join(
            page for e in state.get("extractions", {}).values() for page in e.text_pages
        )
        problems = check_outputs(
            case, state.get("artifacts", []), state.get("audio", {}), source_text=source
        )
    if problems:
        detail = "; ".join(problems)[:400]
        if _can_retry(state, deps, Node.OUTPUTS):
            out.corrections.append(
                Correction(
                    target=Node.OUTPUTS, stage=Stage.OUTPUTS, action="regenerate", reason=detail
                )
            )
        else:
            out.issues.append(
                new_issue(
                    "validation.outputs",
                    f"Outputs inconsistent after retries: {detail}",
                    blocking=True,
                    key="outputs",
                )
            )
    audio = state.get("audio", {})
    if audio and audio.get("status") != "generated":
        out.issues.append(
            new_issue(
                "validation.outputs",
                f"Audio briefing unavailable ({audio.get('error')}); the "
                "transcript is provided instead.",
                blocking=False,
                key="audio-failed",
            )
        )
    return out


CHECKS = {
    Stage.INTAKE: _intake,
    Stage.CLINICAL: _clinical,
    Stage.INSURANCE: _insurance,
    Stage.COB: _cob,
    Stage.OUTPUTS: _outputs,
}


def validation_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    statuses = state.get("stage_status", {})
    stage = next(s for s in STAGE_ORDER if statuses.get(s) is StageStatus.PRODUCED)
    outcome = CHECKS[stage](state, deps)
    source = f"validation.{stage.value}"
    existing = state.get("issues", {})
    fresh = {i.issue_id: i for i in outcome.issues}
    updates: dict[str, Issue] = {}
    for iid, issue in fresh.items():
        prior = existing.get(iid)
        if prior and prior.resolved and (prior.resolution or "").startswith(REVIEWER_PREFIX):
            continue  # a reviewer's decision is not silently reopened
        updates[iid] = issue
    for iid, prior in existing.items():
        if prior.source == source and not prior.resolved and iid not in fresh:
            updates[iid] = resolve(prior, "No longer detected after re-validation.")
    corrections = [c for c in state.get("corrections", []) if c.stage is not stage]
    corrections += outcome.corrections
    status = StageStatus.NEEDS_REWORK if outcome.corrections else StageStatus.VALIDATED
    blocking = [i for i in fresh.values() if i.blocking]
    trace = [
        event(
            run_id,
            Node.VALIDATION,
            EventKind.VALIDATION,
            f"{stage.value}: {status.value}, {len(blocking)} blocking, "
            f"{len(fresh) - len(blocking)} review item(s)",
            outcome="fail" if outcome.corrections or blocking else "pass",
            notes=outcome.notes[:10],
        )
    ]
    trace += [
        event(
            run_id,
            Node.VALIDATION,
            EventKind.CORRECTION,
            f"correction -> {c.target.value}: {c.action}",
            reason=c.reason[:200],
        )
        for c in outcome.corrections
    ]
    return {
        "issues": updates,
        "corrections": corrections,
        "stage_status": {stage: status},
        "trace": trace,
    }


__all__ = ["validation_node"]
