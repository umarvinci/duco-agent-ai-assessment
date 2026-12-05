"""Assemble the canonical ``CaseResult`` from validated pieces (no new numbers here)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime

from duco_agent.clinical.coding import CodingResult
from duco_agent.domain.authorization import AuthorizationRule, authorization_rules
from duco_agent.domain.policy import PolicyTerms
from duco_agent.domain.scenarios import OptimizationResult, PriorityMode, ScenarioResult
from duco_agent.schemas.case import (
    Assumption,
    AuthorizationRequirement,
    AuthorizationStatus,
    CaseResult,
    ClaimView,
    DocumentSummary,
    Issue,
    Membership,
    PolicySnapshot,
    WorkflowStatus,
)
from duco_agent.schemas.documents import BillingDocument, DocumentExtraction, RadiologyReport

# Assumptions surfaced in every output. Full text and status: docs/ASSUMPTIONS.md.
ASSUMPTIONS: dict[str, str] = {
    "A-001": "All people, policies, providers and documents are synthetic.",
    "A-003": "Employee-first payer order is a mock assessment rule, not a regulation.",
    "A-004": "Other payer orders need every policy to permit choice and the policyholder's "
    "confirmation.",
    "A-005": "Cost sharing per line: exclusion, deductible, copayment, coinsurance, then OPD "
    "sublimit, procedure limit and family sum insured.",
    "A-008": "Insurer benefit is rounded to the paisa (half-up) once per line, after coinsurance.",
    "A-012": "CPT numbers are mock insurer billing identifiers.",
    "A-013": "Diagnoses use WHO ICD-10 (2019) categories; laterality is never assumed.",
    "A-016": "Policy balances are the brief's synthetic remaining amounts.",
    "A-017": "A secondary payer applies its own remaining deductible and coinsurance to the "
    "unpaid balance.",
    "A-018": "Deductibles are per member and policy; sum insured and OPD sublimit are shared "
    "by the family.",
    "A-019": "The planned surgery is assumed to fall in the current policy year.",
    "A-020": "Completed physiotherapy is outpatient (OPD); the surgery is inpatient/day-care.",
    "A-021": "Completed care is coordinated before planned care; nothing is submitted to insurers.",
    "A-022": "Both plans require pre-authorisation for the knee procedures (synthetic terms).",
}


def assumption_list(ids: Iterable[str] | None = None) -> tuple[Assumption, ...]:
    keys = list(ids) if ids is not None else list(ASSUMPTIONS)
    return tuple(Assumption(assumption_id=k, text=ASSUMPTIONS[k]) for k in keys)


def memberships_from(
    snapshots: Mapping[str, PolicySnapshot], patients: Sequence[str]
) -> tuple[Membership, ...]:
    out = []
    for pid in sorted(snapshots):
        terms = snapshots[pid].terms
        for name in patients:
            member = terms.member_for(name)
            if member:
                out.append(
                    Membership(
                        patient_name=member.name,
                        policy_id=pid,
                        insurer_name=terms.insurer_name,
                        member_id=member.member_id,
                        relationship=member.relationship,
                        role=member.role,
                        verified=True,
                    )
                )
    return tuple(out)


def requirement_from_rule(
    claim_id: str, terms: PolicyTerms, rule: AuthorizationRule
) -> AuthorizationRequirement:
    if rule.retrospective:
        status = AuthorizationStatus.RETROSPECTIVE_REIMBURSEMENT
    elif rule.required:
        status = AuthorizationStatus.REQUIRED_NOT_REQUESTED
    else:
        status = AuthorizationStatus.NOT_REQUIRED
    return AuthorizationRequirement(
        claim_id=claim_id,
        policy_id=terms.policy_id,
        insurer_name=terms.insurer_name,
        code=rule.code,
        status=status,
        clause_id=rule.clause_id,
        required_documents=rule.documents,
        note=rule.note,
    )


def authorizations_from_terms(
    claims: Sequence[ClaimView], snapshots: Mapping[str, PolicySnapshot]
) -> tuple[AuthorizationRequirement, ...]:
    out = []
    for view in claims:
        for pid in sorted(snapshots):
            terms = snapshots[pid].terms
            if terms.member_for(view.claim.patient_name):
                out.extend(
                    requirement_from_rule(view.claim.claim_id, terms, rule)
                    for rule in authorization_rules(terms, view.claim)
                )
    return tuple(out)


def document_summaries(extractions: Sequence[DocumentExtraction]) -> tuple[DocumentSummary, ...]:
    out = []
    for ex in extractions:
        content = ex.content
        patient = None
        total = None
        if isinstance(content, BillingDocument | RadiologyReport) and content.patient_name:
            patient = content.patient_name.value
        if isinstance(content, BillingDocument) and content.total:
            total = content.total.value
        out.append(
            DocumentSummary(
                document_id=ex.metadata.document_id,
                filename=ex.metadata.safe_filename,
                document_type=ex.document_type,
                method=ex.primary_method.value,
                confidence=ex.confidence,
                review_required=ex.review_required,
                patient_name=patient,
                total=total,
                attempts=len(ex.attempts) or 1,
                findings=tuple(f.code.value for f in ex.findings),
            )
        )
    return tuple(out)


def assemble_case(
    *,
    run_id: str,
    status: WorkflowStatus,
    extractions: Sequence[DocumentExtraction],
    coding: CodingResult,
    claims: Sequence[ClaimView],
    snapshots: Mapping[str, PolicySnapshot],
    memberships: Sequence[Membership],
    authorizations: Sequence[AuthorizationRequirement],
    baseline: ScenarioResult,
    optimization: OptimizationResult,
    selected_mode: PriorityMode,
    issues: Sequence[Issue] = (),
) -> CaseResult:
    # Provisional while any review item is open; provisional claim lines (inferred codes,
    # unverified amounts) are raised as issues by validation, so a reviewer's approval of
    # those issues is what makes the result final.
    provisional = any(not i.resolved for i in issues)
    return CaseResult(
        run_id=run_id,
        generated_at=datetime.now(UTC),
        status=status,
        provisional=provisional,
        documents=document_summaries(extractions),
        memberships=tuple(memberships),
        policies=dict(snapshots),
        claims=tuple(claims),
        coding=coding,
        authorizations=tuple(authorizations),
        baseline=baseline,
        optimization=optimization,
        selected_mode=selected_mode,
        issues=tuple(issues),
        assumptions=assumption_list(),
    )
