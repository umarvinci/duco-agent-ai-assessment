"""COB strategy agent: a planner chooses deterministic COB tools; the engine computes."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from duco_agent.agents.common import corrections_for, new_issue, produced, remaining_corrections
from duco_agent.domain.adjudication import CoverageError
from duco_agent.domain.invariants import InvariantViolation
from duco_agent.domain.scenarios import (
    DuplicateClaimError,
    OptimizationResult,
    PriorityMode,
    ScenarioResult,
    covering_policies,
)
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import AgentState, Node, Stage
from duco_agent.schemas.evidence import RouteHint, Severity
from duco_agent.tools.cob_tools import CobContext, ToolCall, baseline_only
from duco_agent.tools.registry import ToolError

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps


def cob_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    snapshots = state.get("policies", {})
    claims = [v.claim for v in state.get("claims", [])]
    policies = {pid: s.terms for pid, s in snapshots.items()}
    balances = {pid: s.balances for pid, s in snapshots.items()}
    digest = hashlib.sha256(
        json.dumps(
            [
                [c.model_dump(mode="json") for c in claims],
                {k: v.model_dump(mode="json") for k, v in sorted(balances.items())},
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    attempt = state.get("attempts", {}).get(Node.COB, 0) + 1
    recompute = bool(corrections_for(state, Node.COB))
    cache_key = f"{digest}:{attempt}" if recompute else digest  # recompute bypasses the cache
    ctx = CobContext(claims=claims, policies=policies, states=balances)
    summary = {
        "claims": len(claims),
        "policies": sorted(policies),
        "dual_coverage": any(len(covering_policies(c.patient_name, policies)) > 1 for c in claims),
    }
    feedback = [c.reason for c in corrections_for(state, Node.COB)]
    if feedback:  # reflection: the planner sees why validation sent the plan back
        summary["validator_feedback"] = feedback
    usage = getattr(deps.planner, "usage", None)
    seen = len(usage) if usage is not None else 0
    plan = deps.planner.plan(state.get("intents", []), summary, deps.tools.catalog())
    model_calls = [{"role": "planning", **u} for u in (usage or [])[seen:]]
    trace = [
        event(
            run_id,
            Node.COB,
            EventKind.AGENT,
            f"{deps.planner.name} planner chose: {', '.join(c.name for c in plan.calls)}",
            rationale=plan.rationale[:300],
        )
    ]
    baseline: ScenarioResult | None = None
    optimization: OptimizationResult | None = None
    records, error = [], ""
    calls = list(plan.calls)
    if not any(c.name == "employee_first_baseline" for c in calls):
        calls.insert(0, ToolCall(name="employee_first_baseline"))
    for call in calls:
        try:
            result, record = deps.tools.invoke(
                call.name,
                call.arguments(),
                context=ctx,
                inputs_digest=cache_key,
                chosen_by=deps.planner.name,
            )
        except ToolError as exc:
            trace.append(
                event(
                    run_id,
                    Node.COB,
                    EventKind.TOOL,
                    f"{call.name} rejected",
                    outcome="rejected",
                    error=str(exc)[:200],
                )
            )
            continue
        except (InvariantViolation, CoverageError, DuplicateClaimError) as exc:
            error = f"{type(exc).__name__}: {exc}"[:400]
            trace.append(
                event(
                    run_id,
                    Node.COB,
                    EventKind.TOOL,
                    f"{call.name} failed",
                    outcome="error",
                    error=error,
                )
            )
            continue
        records.append(record)
        if isinstance(result, OptimizationResult):
            optimization = result
        elif call.name == "employee_first_baseline":
            baseline = result
        trace.append(
            event(
                run_id,
                Node.COB,
                EventKind.TOOL,
                f"{call.name}: {record.outcome}",
                outcome=record.outcome,
                idempotency_key=record.idempotency_key,
            )
        )
    tamper = deps.hooks.get("cob_result")  # test-only fault injection
    if tamper and optimization is not None:
        optimization = tamper(optimization)
    update: dict = {
        "cob_inputs_digest": digest,
        "cob_error": error,
        "cob_plan": plan.model_dump(),
        "tool_calls": records,
        "model_calls": model_calls,
        "stage_status": produced(state, Stage.COB),
        "corrections": remaining_corrections(state, Node.COB),
        "attempts": {Node.COB: 1},
        "trace": trace,
    }
    if baseline is None:
        return update | {"baseline": None, "optimization": None}
    optimization = optimization or baseline_only(baseline)
    config = state.get("config")
    prefer_baseline = config is not None and config.priority_preference == "employee_first"
    mode = (
        PriorityMode.POLICYHOLDER_CHOICE
        if optimization.savings > 0 and not prefer_baseline
        else PriorityMode.EMPLOYEE_FIRST
    )
    issues = {}
    if mode is PriorityMode.POLICYHOLDER_CHOICE:
        issue = new_issue(
            "cob_strategy",
            "The recommended payer order differs from the employee-first default and needs "
            "the policyholder's confirmation and each insurer's acceptance.",
            blocking=False,
            route=RouteHint.HUMAN_REVIEW,
            severity=Severity.INFO,
            key="policyholder-confirmation",
        )
        issues[issue.issue_id] = issue
    return update | {
        "baseline": baseline,
        "optimization": optimization,
        "selected_mode": mode,
        "issues": issues,
    }
