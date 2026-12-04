"""Typed results of document intake and extraction."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from duco_agent.schemas.evidence import (
    Extracted,
    ExtractionMethod,
    ValidationFinding,
)

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class FileKind(StrEnum):
    PNG = "png"
    JPEG = "jpeg"
    PDF = "pdf"
    TEXT = "text"


class DocumentType(StrEnum):
    BILLING_INVOICE = "billing_invoice"
    SURGICAL_ESTIMATE = "surgical_estimate"
    RADIOLOGY_REPORT = "radiology_report"
    USER_QUERY = "user_query"
    UNKNOWN = "unknown"


class DocumentMetadata(BaseModel):
    model_config = _FROZEN

    document_id: str
    original_filename: str
    safe_filename: str
    file_kind: FileKind
    media_type: str
    size_bytes: int = Field(ge=0)
    sha256: str
    page_count: int = Field(default=1, ge=1)


class ServicePeriod(BaseModel):
    model_config = _FROZEN

    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> ServicePeriod:
        if self.end < self.start:
            raise ValueError("service period end precedes start")
        return self


class LineItem(BaseModel):
    model_config = _FROZEN

    line_number: int = Field(ge=1)
    description: Extracted[str]
    amount: Extracted[Decimal]
    service_period: Extracted[ServicePeriod] | None = None
    quantity: Extracted[int] | None = None
    unit_rate: Extracted[Decimal] | None = None
    explicit_codes: tuple[Extracted[str], ...] = ()


class BillingDocument(BaseModel):
    """An invoice for completed services or an estimate for planned services."""

    model_config = _FROZEN

    kind: Literal["billing"] = "billing"
    is_estimate: bool
    currency: Literal["INR"] = "INR"
    patient_name: Extracted[str] | None = None
    provider_name: Extracted[str] | None = None
    document_number: Extracted[str] | None = None
    document_date: Extracted[date] | None = None
    stated_diagnosis: Extracted[str] | None = None
    line_items: tuple[LineItem, ...] = ()
    total: Extracted[Decimal] | None = None
    amount_paid: Extracted[Decimal] | None = None
    balance_due: Extracted[Decimal] | None = None
    payment_status: Extracted[str] | None = None
    annotations: tuple[Extracted[str], ...] = ()

    @property
    def line_total(self) -> Decimal:
        return sum((item.amount.value for item in self.line_items), Decimal("0.00"))


class RadiologyReport(BaseModel):
    model_config = _FROZEN

    kind: Literal["radiology"] = "radiology"
    patient_name: Extracted[str] | None = None
    study: Extracted[str] | None = None
    exam_date: Extracted[date] | None = None
    clinical_history: Extracted[str] | None = None
    findings: tuple[Extracted[str], ...] = ()
    impression: tuple[Extracted[str], ...] = ()
    laterality: Extracted[str] | None = None


class UserIntent(StrEnum):
    DETERMINE_PAYMENT_ORDER = "determine_payment_order"
    ESTIMATE_OUT_OF_POCKET = "estimate_out_of_pocket"
    GENERATE_PREAUTH_LETTERS = "generate_preauth_letters"
    CLAIM_REIMBURSEMENT = "claim_reimbursement"


class UserQuery(BaseModel):
    model_config = _FROZEN

    kind: Literal["user_query"] = "user_query"
    text: str
    intents: tuple[Extracted[UserIntent], ...] = ()
    mentioned_people: tuple[Extracted[str], ...] = ()
    mentioned_plans: tuple[Extracted[str], ...] = ()
    mentioned_conditions: tuple[Extracted[str], ...] = ()


DocumentContent = Annotated[
    BillingDocument | RadiologyReport | UserQuery, Field(discriminator="kind")
]


class AttemptOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    LOW_CONFIDENCE = "low_confidence"
    FAILED = "failed"
    SKIPPED = "skipped"


class ExtractionAttempt(BaseModel):
    """One extraction strategy tried for a document (for traces and recovery)."""

    model_config = _FROZEN

    attempt: int = Field(ge=1)
    method: ExtractionMethod
    strategy: str
    outcome: AttemptOutcome
    confidence: float = Field(ge=0, le=1)
    duration_ms: int = Field(ge=0)
    detail: str = ""


class DocumentExtraction(BaseModel):
    model_config = _FROZEN

    metadata: DocumentMetadata
    document_type: DocumentType
    content: DocumentContent | None = None
    text_pages: tuple[str, ...] = ()
    primary_method: ExtractionMethod
    attempts: tuple[ExtractionAttempt, ...] = ()
    findings: tuple[ValidationFinding, ...] = ()
    confidence: float = Field(ge=0, le=1)
    review_required: bool = False
