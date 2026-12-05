"""Typed graph state. Append-only fields use reducers; dict fields merge by key."""

from __future__ import annotations

import operator
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from duco_agent.clinical.coding import CodingResult
from duco_agent.domain.scenarios import OptimizationResult, PriorityMode, ScenarioResult
from duco_agent.insurance.models import FaultPlan
from duco_agent.observability.trace import ToolCallRecord, TraceEvent
from duco_agent.schemas.case import (
    Artifact,
    AuthorizationRequirement,
    CaseResult,
    ClaimView,
    Issue,
    Membership,
    PolicySnapshot,
    WorkflowStatus,
)
from duco_agent.schemas.documents import DocumentExtraction, UserIntent

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class Node(StrEnum):
    SUPERVISOR = "supervisor"
    INTAKE = "intake"
    CLINICAL = "clinical_coding"
    INSURANCE = "insurance"
    COB = "cob_strategy"
    VALIDATION = "validation"
    OUTPUTS = "outputs"
    HUMAN_REVIEW = "human_review"
    FINALIZE = "finalize"


class Stage(StrEnum):
    INTAKE = "intake"
    CLINICAL = "clinical"
    INSURANCE = "insurance"
    COB = "cob"
    OUTPUTS = "outputs"


STAGE_NODE = {
    Stage.INTAKE: Node.INTAKE,
    Stage.CLINICAL: Node.CLINICAL,
    Stage.INSURANCE: Node.INSURANCE,
    Stage.COB: Node.COB,
    Stage.OUTPUTS: Node.OUTPUTS,
}


class StageStatus(StrEnum):
    PRODUCED = "produced"  # agent finished; awaiting mandatory validation
    VALIDATED = "validated"
    NEEDS_REWORK = "needs_rework"  # validation issued a correction
    BLOCKED = "blocked"  # cannot proceed without a human


class ReviewPolicy(StrEnum):
    PROVISIONAL = "provisional"  # non-blocking review items -> provisional outputs
    INTERRUPT = "interrupt"  # pause for a reviewer before producing outputs


class RunConfig(BaseModel):
    model_config = _FROZEN

    review_policy: ReviewPolicy = ReviewPolicy.PROVISIONAL
    priority_preference: Literal["recommended", "employee_first"] = "recommended"
    faults: dict[str, FaultPlan] = Field(default_factory=dict)
    scenario_label: str = "standard"


class DocumentRef(BaseModel):
    model_config = _FROZEN

    document_id: str
    filename: str
    path: Path


class Correction(BaseModel):
    """Actionable instruction from validation to a specific agent."""

    model_config = _FROZEN

    target: Node
    stage: Stage
    reason: str
    document_ids: tuple[str, ...] = ()
    action: str  # e.g. "re_extract_extended", "refresh_balances", "recompute"


class RouteDecision(BaseModel):
    model_config = _FROZEN

    next_node: Node
    reason: str
    permitted: tuple[Node, ...]
    decided_by: Literal["rules", "llm"]


class ReviewDecision(BaseModel):
    model_config = _FROZEN

    action: Literal["approve", "retry", "reject"]
    reviewer: str
    notes: str = ""
    issue_ids: tuple[str, ...] | None = None  # None: every open issue


def merge_dict(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


def add_counts(left: dict[str, int] | None, right: dict[str, int] | None) -> dict[str, int]:
    out = dict(left or {})
    for key, value in (right or {}).items():
        out[key] = out.get(key, 0) + value if value >= 0 else 0  # negative value resets
    return out


class AgentState(TypedDict, total=False):
    run_id: str
    config: RunConfig
    documents: list[DocumentRef]
    extractions: Annotated[dict[str, DocumentExtraction], merge_dict]
    rejected_documents: Annotated[dict[str, str], merge_dict]  # document_id -> reason
    intents: list[UserIntent]
    coding: CodingResult | None
    claims: list[ClaimView]
    memberships: list[Membership]
    policies: Annotated[dict[str, PolicySnapshot], merge_dict]
    authorizations: list[AuthorizationRequirement]
    coverage_notes: list[str]
    insurer_errors: dict[str, str]  # insurer_id -> last error (replaced each insurance run)
    clinical_error: str
    baseline: ScenarioResult | None
    optimization: OptimizationResult | None
    selected_mode: PriorityMode
    cob_inputs_digest: str
    cob_error: str
    cob_plan: dict[str, Any]
    case: CaseResult | None
    artifacts: list[Artifact]
    audio: dict[str, Any]
    issues: Annotated[dict[str, Issue], merge_dict]
    corrections: list[Correction]
    stage_status: Annotated[dict[str, StageStatus], merge_dict]
    attempts: Annotated[dict[str, int], add_counts]
    tool_calls: Annotated[list[ToolCallRecord], operator.add]
    insurer_calls: Annotated[list[dict[str, Any]], operator.add]
    model_calls: Annotated[list[dict[str, Any]], operator.add]
    trace: Annotated[list[TraceEvent], operator.add]
    route: RouteDecision | None
    review_decisions: Annotated[list[ReviewDecision], operator.add]
    status: WorkflowStatus
    status_reason: str
    steps: Annotated[int, operator.add]
    started_at: float
