"""Helpers shared by agent nodes."""

from __future__ import annotations

import hashlib

from duco_agent.orchestration.state import AgentState, Correction, Node, Stage, StageStatus
from duco_agent.schemas.case import Issue
from duco_agent.schemas.evidence import RouteHint, Severity, ValidationFinding

DOWNSTREAM = {
    Stage.INTAKE: (Stage.CLINICAL, Stage.INSURANCE, Stage.COB, Stage.OUTPUTS),
    Stage.CLINICAL: (Stage.INSURANCE, Stage.COB, Stage.OUTPUTS),
    Stage.INSURANCE: (Stage.COB, Stage.OUTPUTS),
    Stage.COB: (Stage.OUTPUTS,),
    Stage.OUTPUTS: (),
}


def produced(state: AgentState, stage: Stage) -> dict[str, StageStatus]:
    """Mark a stage produced; invalidate validated downstream stages (they must re-run)."""
    current = state.get("stage_status", {})
    update = {stage: StageStatus.PRODUCED}
    for later in DOWNSTREAM[stage]:
        if later in current:
            update[later] = StageStatus.NEEDS_REWORK
    return update


def remaining_corrections(state: AgentState, node: Node) -> list[Correction]:
    return [c for c in state.get("corrections", []) if c.target is not node]


def corrections_for(state: AgentState, node: Node) -> list[Correction]:
    return [c for c in state.get("corrections", []) if c.target is node]


def issue_id(source: str, *parts: str) -> str:
    digest = hashlib.sha1("|".join(parts).encode()).hexdigest()[:8]  # noqa: S324 - id only
    return f"{source}-{digest}"


def issue_from_finding(
    finding: ValidationFinding, source: str, *, blocking: bool, route: RouteHint | None = None
) -> Issue:
    return Issue(
        issue_id=issue_id(source, finding.code.value, finding.message, *finding.document_ids),
        severity=finding.severity,
        route_to=route or finding.route_to,
        message=f"{finding.code.value}: {finding.message}",
        blocking=blocking,
        source=source,
        document_ids=finding.document_ids,
    )


def new_issue(
    source: str,
    message: str,
    *,
    blocking: bool,
    route: RouteHint = RouteHint.HUMAN_REVIEW,
    severity: Severity = Severity.WARNING,
    key: str | None = None,
    document_ids: tuple[str, ...] = (),
) -> Issue:
    return Issue(
        issue_id=issue_id(source, key or message),
        severity=severity,
        route_to=route,
        message=message,
        blocking=blocking,
        source=source,
        document_ids=document_ids,
    )


def resolve(issue: Issue, resolution: str) -> Issue:
    return issue.model_copy(update={"resolved": True, "resolution": resolution})
