"""Synthetic policy terms and benefit balances (A-001, A-016..A-019).

Terms are configuration loaded from fixtures or the mock insurer APIs; nothing here
encodes a real insurance product or a regulatory requirement.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from duco_agent.domain.money import ZERO

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class MemberRole(StrEnum):
    EMPLOYEE = "employee"
    DEPENDENT = "dependent"


class BenefitCategory(StrEnum):
    OPD = "opd"  # outpatient, including completed physiotherapy
    IPD = "ipd"  # inpatient / day-care procedures


class SecondaryMethod(StrEnum):
    """How a policy pays when it is not the primary payer."""

    # Default mock rule: own remaining deductible, copay and coinsurance applied to the
    # residual balance left by earlier payers.
    RESIDUAL_ADJUDICATION = "residual_adjudication"
    # Alternative: own benefit computed on the full line, capped at the residual balance.
    BENEFIT_CAP = "benefit_cap"


def normalise_name(name: str) -> str:
    return " ".join(name.lower().split())


class PolicyMember(BaseModel):
    model_config = _FROZEN

    member_id: str
    name: str
    relationship: str  # e.g. "self", "spouse"
    role: MemberRole
    annual_deductible: Decimal = Field(ge=0)


class ClauseIds(BaseModel):
    """Synthetic clause identifiers cited in every ledger step."""

    model_config = _FROZEN

    exclusion: str
    deductible: str
    copay: str
    coinsurance: str
    opd_sublimit: str
    procedure_limit: str
    sum_insured: str
    coordination: str
    preauthorization: str


class PolicyTerms(BaseModel):
    model_config = _FROZEN

    policy_id: str
    insurer_id: str
    insurer_name: str
    plan_name: str
    synthetic: bool = True
    policy_year_start: date
    policy_year_end: date
    members: tuple[PolicyMember, ...]
    annual_family_sum_insured: Decimal = Field(ge=0)
    insurer_coinsurance_share: Decimal = Field(ge=0, le=1)
    copay_per_claim: Decimal = Field(default=ZERO, ge=0)
    opd_covered: bool = True
    opd_annual_sublimit: Decimal | None = Field(default=None, ge=0)
    excluded_codes: tuple[str, ...] = ()
    procedure_limits: dict[str, Decimal] = Field(default_factory=dict)
    preauth_required_codes: tuple[str, ...] = ()
    preauth_documents: tuple[str, ...] = ()  # synthetic checklist for planned procedures
    reimbursement_documents: tuple[str, ...] = ()  # synthetic checklist for completed care
    secondary_method: SecondaryMethod = SecondaryMethod.RESIDUAL_ADJUDICATION
    credit_other_payer_deductible: bool = False
    policyholder_choice_permitted: bool = True
    clauses: ClauseIds
    assumption_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> PolicyTerms:
        if self.policy_year_end <= self.policy_year_start:
            raise ValueError("policy year end must follow its start")
        if len({m.member_id for m in self.members}) != len(self.members):
            raise ValueError("duplicate member ids")
        return self

    def member_for(self, patient_name: str) -> PolicyMember | None:
        key = normalise_name(patient_name)
        return next((m for m in self.members if normalise_name(m.name) == key), None)

    def covers_date(self, day: date) -> bool:
        return self.policy_year_start <= day <= self.policy_year_end


class BenefitState(BaseModel):
    """Remaining balances of one policy for one policy year. Immutable: updates return copies."""

    model_config = _FROZEN

    policy_id: str
    policy_year_start: date
    family_sum_insured_remaining: Decimal = Field(ge=0)
    opd_sublimit_remaining: Decimal | None = Field(default=None, ge=0)
    deductible_remaining: dict[str, Decimal]  # member_id -> remaining

    @model_validator(mode="after")
    def _non_negative(self) -> BenefitState:
        if any(v < 0 for v in self.deductible_remaining.values()):
            raise ValueError("deductible balance cannot be negative")
        return self


def annual_reset(policy: PolicyTerms, year_start: date) -> BenefitState:
    """Fresh balances at the start of a new policy year (A-019)."""
    return BenefitState(
        policy_id=policy.policy_id,
        policy_year_start=year_start,
        family_sum_insured_remaining=policy.annual_family_sum_insured,
        opd_sublimit_remaining=policy.opd_annual_sublimit,
        deductible_remaining={m.member_id: m.annual_deductible for m in policy.members},
    )
