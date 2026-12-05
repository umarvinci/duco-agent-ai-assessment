"""Insurance intelligence agent: membership, policy terms, balances, coverage, pre-auth.

Recoverable API failures are retried inside the client (bounded backoff). Whatever still
fails is recorded per insurer for the validation agent, which decides whether to send the
work back here or to a human.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from duco_agent.agents.common import corrections_for, produced, remaining_corrections
from duco_agent.domain.claims import Claim
from duco_agent.insurance.client import InsurerError
from duco_agent.insurance.models import CoverageLine, CoverageRequest
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import AgentState, Node, Stage
from duco_agent.schemas.case import AuthorizationRequirement, Membership, PolicySnapshot
from duco_agent.tools.case import requirement_from_rule

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps


def _coverage_request(member_id: str, claim: Claim) -> CoverageRequest:
    return CoverageRequest(
        member_id=member_id,
        status=claim.status,
        lines=[
            CoverageLine(line_id=ln.line_id, code=ln.code, category=ln.category)
            for ln in claim.lines
        ],
    )


def insurance_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    claims = [v.claim for v in state.get("claims", [])]
    patients = list(dict.fromkeys(c.patient_name for c in claims))
    reasons = [c.action for c in corrections_for(state, Node.INSURANCE)]
    calls_before = len(deps.insurers.all_calls())
    memberships: list[Membership] = []
    snapshots: dict[str, PolicySnapshot] = {}
    auths: list[AuthorizationRequirement] = []
    notes: list[str] = []
    errors: dict[str, str] = {}
    trace = []
    for insurer_id in deps.insurers.ids():
        client = deps.insurers[insurer_id]
        started = time.perf_counter()
        try:
            found = []
            for name in patients:
                v = client.verify_member(name)
                if v.found and v.policy_id and v.member_id and v.role:
                    found.append(v)
            for pid in dict.fromkeys(v.policy_id for v in found):
                terms = client.get_policy(pid)
                balances = client.get_balances(pid)
                snapshots[pid] = PolicySnapshot(
                    terms=terms,
                    balances=balances,
                    source=f"mock-insurer-api {insurer_id}",
                    retrieved_at=datetime.now(UTC),
                )
                for v in (x for x in found if x.policy_id == pid):
                    memberships.append(
                        Membership(
                            patient_name=v.name or "",
                            policy_id=pid,
                            insurer_name=terms.insurer_name,
                            member_id=v.member_id or "",
                            relationship=v.relationship or "",
                            role=v.role,
                            verified=True,
                        )
                    )
                    own = [
                        c
                        for c in claims
                        if (m := terms.member_for(c.patient_name)) and m.member_id == v.member_id
                    ]
                    for claim in own:  # each claim is checked once, under its own member
                        coverage = client.check_coverage(
                            pid, _coverage_request(v.member_id or "", claim)
                        )
                        notes += [
                            f"{claim.claim_id} line {d.line_id} not covered by {pid}: {d.reason}"
                            for d in coverage.lines
                            if not d.covered
                        ]
                        pre = client.preauthorization(pid, claim)
                        auths += [
                            requirement_from_rule(claim.claim_id, terms, r) for r in pre.rules
                        ]
        except InsurerError as exc:
            errors[insurer_id] = f"{type(exc).__name__}: {exc}"[:300]
            trace.append(
                event(
                    run_id,
                    Node.INSURANCE,
                    EventKind.TOOL,
                    f"{insurer_id} unavailable",
                    outcome="error",
                    started=started,
                    error=type(exc).__name__,
                )
            )
            continue
        trace.append(
            event(
                run_id,
                Node.INSURANCE,
                EventKind.TOOL,
                f"{insurer_id}: {len(found)} membership(s) verified",
                started=started,
                policies=list(snapshots),
            )
        )
    calls = [c.model_dump(mode="json") for c in deps.insurers.all_calls()[calls_before:]]
    retries = sum(1 for c in calls if c["outcome"] == "retry")
    if retries:
        trace.append(
            event(
                run_id,
                Node.INSURANCE,
                EventKind.RETRY,
                f"{retries} insurer call(s) retried with backoff",
            )
        )
    if reasons:
        trace.append(
            event(
                run_id,
                Node.INSURANCE,
                EventKind.CORRECTION,
                f"re-ran insurance retrieval: {', '.join(reasons)}",
            )
        )
    return {
        "memberships": memberships,
        "policies": snapshots,
        "authorizations": auths,
        "coverage_notes": notes,
        "insurer_errors": errors,
        "insurer_calls": calls,
        "stage_status": produced(state, Stage.INSURANCE),
        "corrections": remaining_corrections(state, Node.INSURANCE),
        "attempts": {Node.INSURANCE: 1},
        "trace": trace,
    }
