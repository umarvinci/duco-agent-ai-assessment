"""Wire schemas of the synthetic mock insurer APIs (A-001, A-016).

Every request and response is a Pydantic v2 model shared by the FastAPI services and the
typed clients, so both sides validate the same contract. Money is ``Decimal`` and is
serialised as a JSON string. Nothing here represents a real insurer, product or API.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from duco_agent.domain.adjudication import LedgerEntry, PayerResult
from duco_agent.domain.authorization import AuthorizationRule
from duco_agent.domain.claims import Claim, ClaimStatus
from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import BenefitCategory, BenefitState, MemberRole, PolicyTerms

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class MemberVerificationRequest(BaseModel):
    model_config = _FROZEN

    patient_name: str = Field(min_length=1)


class MemberVerification(BaseModel):
    """Whether a person is a member of this insurer's policy; ``found=False`` is not an error."""

    model_config = _FROZEN

    found: bool
    insurer_id: str
    policy_id: str | None = None
    member_id: str | None = None
    name: str | None = None
    relationship: str | None = None
    role: MemberRole | None = None


class CoverageLine(BaseModel):
    model_config = _FROZEN

    line_id: str
    code: str | None = None
    category: BenefitCategory


class CoverageRequest(BaseModel):
    model_config = _FROZEN

    member_id: str
    status: ClaimStatus
    lines: list[CoverageLine]


class CoverageLineDecision(BaseModel):
    """Policy-level eligibility of one line; it says nothing about the amount payable."""

    model_config = _FROZEN

    line_id: str
    code: str | None
    covered: bool
    reason: str | None
    clause_id: str


class CoverageResponse(BaseModel):
    model_config = _FROZEN

    policy_id: str
    member_id: str
    lines: list[CoverageLineDecision]


class PreauthResponse(BaseModel):
    """Configured pre-authorisation requirements; never an approval decision."""

    model_config = _FROZEN

    policy_id: str
    rules: list[AuthorizationRule]


class ClaimSimulationRequest(BaseModel):
    """Non-binding simulation of one payer's share of a claim.

    ``rank`` 1 is the primary payer and adjudicates full line amounts. A later payer
    (secondary claim coordination) adjudicates ``residual_by_line``: the amount per line
    still unpaid after earlier payers. When ``residual_by_line`` is omitted the full line
    amounts are used.
    """

    model_config = _FROZEN

    claim: Claim
    rank: int = Field(default=1, ge=1)
    residual_by_line: dict[str, Decimal] | None = None
    primary_deductible: Decimal = Field(default=ZERO, ge=0)

    @model_validator(mode="after")
    def _check_residual(self) -> ClaimSimulationRequest:
        if self.residual_by_line is None:
            return self
        amounts = {line.line_id: line.amount for line in self.claim.lines}
        if set(self.residual_by_line) != set(amounts):
            raise ValueError("residual_by_line must name exactly the claim's line ids")
        for line_id, residual in self.residual_by_line.items():
            if residual < 0 or residual > amounts[line_id]:
                raise ValueError(f"residual for line {line_id} must be between 0 and its amount")
        return self


class ClaimSimulationResponse(BaseModel):
    model_config = _FROZEN

    policy_id: str
    non_binding: Literal[True] = True
    payer: PayerResult
    ledger: list[LedgerEntry]


class InsurerData(BaseModel):
    """Everything one mock insurer serves: its synthetic terms and current balances."""

    model_config = _FROZEN

    terms: PolicyTerms
    balances: BenefitState

    @model_validator(mode="after")
    def _same_policy(self) -> InsurerData:
        if self.balances.policy_id != self.terms.policy_id:
            raise ValueError("balances belong to a different policy than the terms")
        return self


class FaultPlan(BaseModel):
    """Deterministic failure injection for one mock insurer app (resilience testing).

    Faults are applied to ``/v1/*`` requests in order: the first ``transient_failures``
    requests get 503, the next ``timeouts`` get 504, the next ``malformed`` get an HTTP 200
    whose body is not valid JSON. ``delay_seconds`` is wall-clock latency, not money.
    """

    model_config = _FROZEN

    transient_failures: int = Field(default=0, ge=0)
    timeouts: int = Field(default=0, ge=0)
    malformed: int = Field(default=0, ge=0)
    unavailable_policies: tuple[str, ...] = ()
    stale_balances_once: bool = False
    delay_seconds: float = Field(default=0.0, ge=0, le=60)


__all__ = [
    "ClaimSimulationRequest",
    "ClaimSimulationResponse",
    "CoverageLine",
    "CoverageLineDecision",
    "CoverageRequest",
    "CoverageResponse",
    "FaultPlan",
    "InsurerData",
    "MemberVerification",
    "MemberVerificationRequest",
    "PreauthResponse",
]
