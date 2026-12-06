"""Canonical case result: the single source for every output modality.

Built by the orchestration layer from validated extraction, clinical coding, insurer
data and the deterministic COB engine. Outputs format this object; they never compute
money themselves.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from duco_agent.clinical.coding import CodingResult
from duco_agent.domain.claims import Claim, ClaimStatus
from duco_agent.domain.policy import BenefitState, MemberRole, PolicyTerms
from duco_agent.domain.scenarios import OptimizationResult, PriorityMode, ScenarioResult
from duco_agent.schemas.documents import DocumentType
from duco_agent.schemas.evidence import RouteHint, Severity

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class WorkflowStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"  # all results final, no open review items
    COMPLETED_PROVISIONAL = "completed_provisional"  # outputs produced, review items open
    NEEDS_REVIEW = "needs_review"  # paused at a human-review checkpoint
    FAILED = "failed"


class Issue(BaseModel):
    """An open item the agent tracks until it is resolved or handed to a human."""

    model_config = _FROZEN

    issue_id: str
    severity: Severity
    route_to: RouteHint
    message: str
    blocking: bool  # True: final results cannot be produced until resolved
    source: str  # agent or check that raised it
    document_ids: tuple[str, ...] = ()
    resolved: bool = False
    resolution: str | None = None


class DocumentSummary(BaseModel):
    model_config = _FROZEN

    document_id: str
    filename: str
    document_type: DocumentType
    method: str
    confidence: float
    review_required: bool
    patient_name: str | None = None
    total: Decimal | None = None
    attempts: int = 1
    findings: tuple[str, ...] = ()


class Membership(BaseModel):
    model_config = _FROZEN

    patient_name: str
    policy_id: str
    insurer_name: str
    member_id: str
    relationship: str
    role: MemberRole
    verified: bool


class PolicySnapshot(BaseModel):
    model_config = _FROZEN

    terms: PolicyTerms
    balances: BenefitState
    source: str  # e.g. "mock-insurer-api insurer1"
    retrieved_at: datetime


class AuthorizationStatus(StrEnum):
    REQUIRED_NOT_REQUESTED = "required_not_requested"  # draft letter only; never submitted
    NOT_REQUIRED = "not_required"
    RETROSPECTIVE_REIMBURSEMENT = "retrospective_reimbursement"  # completed services


class AuthorizationRequirement(BaseModel):
    model_config = _FROZEN

    claim_id: str
    policy_id: str
    insurer_name: str
    code: str | None
    status: AuthorizationStatus
    clause_id: str
    required_documents: tuple[str, ...] = ()
    note: str = ""


class ClaimView(BaseModel):
    """A claim plus where it came from, for letters and the dashboard."""

    model_config = _FROZEN

    claim: Claim
    kind: ClaimStatus
    source_document_ids: tuple[str, ...]
    provisional_reasons: tuple[str, ...] = ()


class Assumption(BaseModel):
    model_config = _FROZEN

    assumption_id: str
    text: str


class Artifact(BaseModel):
    model_config = _FROZEN

    name: str
    kind: str  # pdf | html | wav | md | json | txt
    path: Path
    sha256: str
    size_bytes: int = Field(ge=0)
    description: str = ""


class CaseResult(BaseModel):
    model_config = _FROZEN

    run_id: str
    generated_at: datetime
    status: WorkflowStatus
    provisional: bool
    documents: tuple[DocumentSummary, ...]
    memberships: tuple[Membership, ...]
    policies: dict[str, PolicySnapshot]
    claims: tuple[ClaimView, ...]
    coding: CodingResult
    authorizations: tuple[AuthorizationRequirement, ...]
    baseline: ScenarioResult
    optimization: OptimizationResult
    selected_mode: PriorityMode
    issues: tuple[Issue, ...] = ()
    assumptions: tuple[Assumption, ...] = ()

    @property
    def selected(self) -> ScenarioResult:
        """The scenario outputs describe: employee-first, or the best permitted order."""
        if self.selected_mode is PriorityMode.POLICYHOLDER_CHOICE:
            return self.optimization.best
        return self.baseline

    @property
    def open_issues(self) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if not i.resolved)

    def policy_name(self, policy_id: str) -> str:
        terms = self.policies[policy_id].terms
        return f"{terms.plan_name.split(' - ')[0]} ({terms.insurer_name})"
