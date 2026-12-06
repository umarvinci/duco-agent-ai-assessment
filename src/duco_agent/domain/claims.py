"""Claims built from validated extraction results (amounts are Decimal INR)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import BenefitCategory

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class ClaimStatus(StrEnum):
    ACTUAL = "actual"  # services completed (reimbursement)
    PROJECTED = "projected"  # planned services (estimate, pre-authorisation)


class ClaimLine(BaseModel):
    model_config = _FROZEN

    line_id: str
    description: str
    amount: Decimal = Field(ge=0)
    code: str | None = None  # e.g. "29888"; CPT numbers are mock billing identifiers (A-012)
    category: BenefitCategory
    provisional: bool = False  # amount or code still awaits human review


class Claim(BaseModel):
    model_config = _FROZEN

    claim_id: str
    patient_name: str
    status: ClaimStatus
    service_date: date | None = None  # None: planned date not yet known
    description: str = ""
    document_ids: tuple[str, ...] = ()
    lines: tuple[ClaimLine, ...] = Field(min_length=1)

    @property
    def billed(self) -> Decimal:
        return sum((line.amount for line in self.lines), ZERO)

    def fingerprint(self) -> tuple:
        """Content identity used to detect the same claim replayed under a new id."""
        return (
            self.patient_name.lower(),
            self.service_date,
            tuple((ln.code, ln.amount, ln.description.lower()) for ln in self.lines),
        )
