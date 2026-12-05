"""LangGraph supervisor graph: hub-and-spoke with state-derived routing.

Every agent returns to the supervisor, which computes the permitted transitions from the
current state (mandatory validation, corrections, review gates, stage dependencies) and
lets the routing policy choose among them. Agent failures are caught at the node boundary
and turned into bounded retries, then a controlled failure, never an unhandled crash.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from duco_agent.agents.clinical import clinical_node
from duco_agent.agents.cob import cob_node
from duco_agent.agents.insurance import insurance_node
from duco_agent.agents.intake import intake_node
from duco_agent.agents.outputs import (
    build_case,
    outputs_node,
    write_case_json,
    write_run_records,
)
from duco_agent.agents.review import review_node
from duco_agent.agents.validation import validation_node
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.deps import AgentDeps
from duco_agent.orchestration.routing import (
    STAGE_ORDER,
    permitted_transitions,
    state_summary,
)
from duco_agent.orchestration.state import (
    STAGE_NODE,
    AgentState,
    Correction,
    Node,
    RouteDecision,
    StageStatus,
)
from duco_agent.schemas.case import WorkflowStatus

NodeFn = Callable[[AgentState, AgentDeps], dict]
NODE_STAGE = {node: stage for stage, node in STAGE_NODE.items()}


def supervisor_node(state: AgentState, deps: AgentDeps) -> dict:
    transitions = permitted_transitions(state, deps.settings)
    model_calls: list[dict] = []
    if len(transitions.permitted) > 1:
        usage = getattr(deps.routing, "usage", None)
        seen = len(usage) if usage is not None else 0
        node, reason = deps.routing.choose(state_summary(state), transitions)
        decided_by = "llm" if deps.routing.name == "llm" else "rules"
        if usage is not None:
            model_calls = [{"role": "routing", **u} for u in usage[seen:]]
    else:
        node, reason, decided_by = transitions.default, transitions.reason, "rules"
    decision = RouteDecision(
        next_node=node, reason=reason, permitted=transitions.permitted, decided_by=decided_by
    )
    update: dict = {
        "route": decision,
        "steps": 1,
        "model_calls": model_calls,
        "trace": [
            event(
                state["run_id"],
                Node.SUPERVISOR,
                EventKind.ROUTE,
                f"-> {node.value}: {reason}"[:300],
                permitted=[n.value for n in transitions.permitted],
                decided_by=decided_by,
            )
        ],
    }
    if not state.get("started_at"):
        update["started_at"] = time.time()
    return update


def finalize_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    stages = state.get("stage_status", {})
    open_issues = [i for i in state.get("issues", {}).values() if not i.resolved]
    route = state.get("route")
    if state.get("status") is WorkflowStatus.FAILED:
        status, reason = WorkflowStatus.FAILED, state.get("status_reason", "failed")
    elif all(stages.get(s) is StageStatus.VALIDATED for s in STAGE_ORDER):
        status = WorkflowStatus.COMPLETED_PROVISIONAL if open_issues else WorkflowStatus.COMPLETED
        reason = f"{len(open_issues)} open review item(s)" if open_issues else "all checks passed"
    else:
        status = WorkflowStatus.NEEDS_REVIEW
        reason = route.reason if route else "workflow stopped before completion"
    update: dict = {"status": status, "status_reason": reason}
    artifacts = list(state.get("artifacts", []))
    out_dir = deps.run_dir(run_id) / "artifacts"
    out_dir.mkdir(parents=True, exist_ok=True)
    if state.get("case") is not None and status is not WorkflowStatus.FAILED:
        case = build_case(state, status)
        artifacts = [a for a in artifacts if a.name != "case.json"]
        artifacts.insert(0, write_case_json(case, out_dir))
        update["case"] = case
    final_event = event(run_id, Node.FINALIZE, EventKind.STATUS, f"{status.value}: {reason}"[:300])
    records = write_run_records(
        {**state, "status": status, "trace": [*state.get("trace", []), final_event]}, out_dir
    )
    artifacts = [a for a in artifacts if a.name not in {"trace.json", "metrics.json"}]
    update["artifacts"] = artifacts + records
    update["trace"] = [final_event]
    return update


def guarded(node: Node, fn: NodeFn, deps: AgentDeps) -> Callable[[AgentState], dict]:
    """Run an agent; on an unexpected error, retry it (bounded) or fail the run cleanly."""

    def run(state: AgentState) -> dict:
        started = time.perf_counter()
        try:
            return fn(state, deps)
        except GraphBubbleUp:
            raise  # interrupts and control flow belong to LangGraph
        except Exception as exc:  # node boundary: convert any agent failure into routing
            attempts = state.get("attempts", {}).get(node, 0) + 1
            error = f"{type(exc).__name__}: {exc}"[:300]
            trace = [
                event(
                    state["run_id"],
                    node,
                    EventKind.ERROR,
                    f"{node.value} raised {type(exc).__name__}",
                    outcome="error",
                    started=started,
                    error=error,
                    attempt=attempts,
                )
            ]
            stage = NODE_STAGE.get(node)
            if stage is not None and attempts < 1 + deps.settings.max_node_retries:
                retry = Correction(
                    target=node, stage=stage, action="retry_after_error", reason=error
                )
                others = [c for c in state.get("corrections", []) if c.target is not node]
                return {
                    "attempts": {node: 1},
                    "corrections": [*others, retry],
                    "trace": trace,
                }
            return {
                "attempts": {node: 1},
                "status": WorkflowStatus.FAILED,
                "status_reason": f"{node.value} failed after retries: {error}",
                "trace": trace,
            }

    run.__name__ = f"{node.value}_node"
    return run


AGENTS: dict[Node, NodeFn] = {
    Node.INTAKE: intake_node,
    Node.CLINICAL: clinical_node,
    Node.INSURANCE: insurance_node,
    Node.COB: cob_node,
    Node.VALIDATION: validation_node,
    Node.OUTPUTS: outputs_node,
}


def build_graph(deps: AgentDeps, checkpointer: Checkpointer = None) -> CompiledStateGraph:
    graph = StateGraph(AgentState)
    graph.add_node(Node.SUPERVISOR.value, lambda s: supervisor_node(s, deps))
    for node, fn in AGENTS.items():
        graph.add_node(node.value, guarded(node, fn, deps))
    graph.add_node(Node.HUMAN_REVIEW.value, lambda s: review_node(s, deps))
    graph.add_node(Node.FINALIZE.value, lambda s: finalize_node(s, deps))
    graph.add_edge(START, Node.SUPERVISOR.value)
    targets = [n.value for n in Node if n is not Node.SUPERVISOR]
    graph.add_conditional_edges(
        Node.SUPERVISOR.value,
        lambda s: s["route"].next_node.value,
        {t: t for t in targets},
    )
    for node in [*AGENTS, Node.HUMAN_REVIEW]:
        graph.add_edge(node.value, Node.SUPERVISOR.value)
    graph.add_edge(Node.FINALIZE.value, END)
    return graph.compile(checkpointer=checkpointer)
