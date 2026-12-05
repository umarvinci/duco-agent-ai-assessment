"""Human review: pause the graph (LangGraph ``interrupt``) and apply the reviewer's decision.

The run is checkpointed while paused, so it can be resumed later from the dashboard, API
or CLI with a ``ReviewDecision``. Approval resolves review items but can never override a
failed financial check (issues routed to COB): those need a retry or a rejection.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langgraph.types import interrupt

from duco_agent.agents.common import resolve
from duco_agent.agents.validation import REVIEWER_PREFIX
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import (
    STAGE_NODE,
    AgentState,
    Correction,
    Node,
    ReviewDecision,
    Stage,
    StageStatus,
)
from duco_agent.schemas.case import Issue, WorkflowStatus
from duco_agent.schemas.evidence import RouteHint

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps

ISSUE_STAGE = {
    "validation.intake": Stage.INTAKE,
    "validation.clinical": Stage.CLINICAL,
    "validation.insurance": Stage.INSURANCE,
    "validation.cob": Stage.COB,
    "cob_strategy": Stage.COB,
    "validation.outputs": Stage.OUTPUTS,
}
RETRY_ACTION = {
    Stage.INTAKE: "re_extract_extended",
    Stage.CLINICAL: "recode",
    Stage.INSURANCE: "retry_insurer_apis",
    Stage.COB: "recompute",
    Stage.OUTPUTS: "regenerate",
}


def overridable(issue: Issue) -> bool:
    return issue.route_to is not RouteHint.COB


def review_request(state: AgentState) -> dict:
    """What the reviewer sees: identifiers, messages and choices (no raw document text)."""
    route = state.get("route")
    return {
        "run_id": state["run_id"],
        "reason": route.reason if route else "review requested",
        "issues": [
            {
                "issue_id": i.issue_id,
                "message": i.message,
                "blocking": i.blocking,
                "severity": i.severity.value,
                "source": i.source,
                "document_ids": list(i.document_ids),
                "approvable": overridable(i),
            }
            for i in state.get("issues", {}).values()
            if not i.resolved
        ],
        "actions": ["approve", "retry", "reject"],
    }


def review_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    raw = interrupt(review_request(state))
    decision = raw if isinstance(raw, ReviewDecision) else ReviewDecision.model_validate(raw)
    open_issues = {k: i for k, i in state.get("issues", {}).items() if not i.resolved}
    chosen = (
        open_issues
        if decision.issue_ids is None
        else {k: open_issues[k] for k in decision.issue_ids if k in open_issues}
    )
    base = {"review_decisions": [decision]}
    summary = f"{decision.action} by {decision.reviewer} for {len(chosen)} issue(s)"
    if decision.action == "reject":
        return base | {
            "status": WorkflowStatus.FAILED,
            "status_reason": f"Rejected by reviewer {decision.reviewer}: {decision.notes}"[:300],
            "trace": [event(run_id, Node.HUMAN_REVIEW, EventKind.REVIEW, summary)],
        }
    if decision.action == "approve":
        updates, refused = {}, []
        for iid, issue in chosen.items():
            if overridable(issue):
                note = f"{REVIEWER_PREFIX} {decision.reviewer}: {decision.notes}".strip(": ")
                updates[iid] = resolve(issue, note[:300])
            else:
                refused.append(iid)
        return base | {
            "issues": updates,
            "trace": [
                event(
                    run_id,
                    Node.HUMAN_REVIEW,
                    EventKind.REVIEW,
                    summary,
                    refused_financial=refused,
                )
            ],
        }
    # retry: send the stages behind the chosen issues back to their agents, with fresh
    # retry budgets, earliest stage first (downstream stages re-run after it).
    stages = sorted(
        {ISSUE_STAGE.get(i.source, Stage.INTAKE) for i in chosen.values()} or {Stage.INTAKE},
        key=list(Stage).index,
    )
    first = stages[0]
    doc_ids = tuple(dict.fromkeys(d for i in chosen.values() for d in i.document_ids))
    node = STAGE_NODE[first]
    correction = Correction(
        target=node,
        stage=first,
        action=RETRY_ACTION[first],
        document_ids=doc_ids or tuple(state.get("extractions", {})),
        reason=f"reviewer {decision.reviewer} requested a retry: {decision.notes}"[:300],
    )
    superseded = {
        iid: resolve(i, "Superseded: reviewer requested a retry.") for iid, i in chosen.items()
    }
    return base | {
        "issues": superseded,
        "corrections": [correction],
        "attempts": {n: -1 for n in Node},  # reset retry budgets
        "stage_status": {first: StageStatus.NEEDS_REWORK},
        "trace": [event(run_id, Node.HUMAN_REVIEW, EventKind.REVIEW, summary, retry=first.value)],
    }
