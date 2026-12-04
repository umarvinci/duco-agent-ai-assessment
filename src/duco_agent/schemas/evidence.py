"""Provenance, evidence and validation-finding schemas shared by every layer."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class Provenance(StrEnum):
    EXTRACTED = "extracted"  # stated in the source document
    INFERRED = "inferred"  # derived by the system from source content
    ASSUMED = "assumed"  # configured assumption, not from any document


class ReviewStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class ExtractionMethod(StrEnum):
    PLAIN_TEXT = "plain_text"
    PDF_NATIVE = "pdf_native_text"
    OCR = "ocr_tesseract"
    VISION_LLM = "vision_llm"
    RULE = "deterministic_rule"
    REFERENCE_LOOKUP = "reference_lookup"


class EvidenceRef(BaseModel):
    """Points at the exact source text that supports a value."""

    model_config = _FROZEN

    document_id: str
    page: int | None = Field(default=None, ge=1)
    text: str = Field(max_length=500)
    method: ExtractionMethod
    confidence: float = Field(ge=0, le=1)


class Extracted[T](BaseModel):
    """A value together with where it came from and how much to trust it."""

    model_config = _FROZEN

    value: T
    evidence: tuple[EvidenceRef, ...] = ()
    confidence: float = Field(ge=0, le=1)
    provenance: Provenance = Provenance.EXTRACTED
    review_status: ReviewStatus = ReviewStatus.NOT_REQUIRED


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class RouteHint(StrEnum):
    """Which capability should act on a finding (consumed by the orchestration layer)."""

    INTAKE = "intake"
    CLINICAL_REVIEW = "clinical_review"
    INSURANCE = "insurance"
    COB = "cob"
    OUTPUT = "output"
    HUMAN_REVIEW = "human_review"
    NONE = "none"


class FindingCode(StrEnum):
    LOW_CONFIDENCE = "low_confidence"
    TOTAL_MISMATCH = "total_mismatch"
    LINE_ARITHMETIC_MISMATCH = "line_arithmetic_mismatch"
    AMBIGUOUS_AMOUNT = "ambiguous_amount"
    MISSING_FIELD = "missing_field"
    MISSING_SERVICE_DATE = "missing_service_date"
    PATIENT_IDENTITY_MISMATCH = "patient_identity_mismatch"
    UNKNOWN_PATIENT = "unknown_patient"
    UNSUPPORTED_CODE = "unsupported_code"
    CODE_DESCRIPTION_MISMATCH = "code_description_mismatch"
    CODE_REQUIRES_REVIEW = "code_requires_review"
    MISSING_CLINICAL_INFORMATION = "missing_clinical_information"
    UNSUPPORTED_PROCEDURE_EVIDENCE = "unsupported_procedure_evidence"
    MISSING_DOCUMENT = "missing_document"
    DUPLICATE_DOCUMENT = "duplicate_document"
    VALUE_CORRECTED = "value_corrected"
    EXTRACTION_RECOVERED = "extraction_recovered"
    PROMPT_INJECTION_SUSPECTED = "prompt_injection_suspected"
    UNCLASSIFIED_DOCUMENT = "unclassified_document"
    EXTRACTION_FAILED = "extraction_failed"
    DECODING_ISSUE = "decoding_issue"


class ValidationFinding(BaseModel):
    """A structured, actionable validation result."""

    model_config = _FROZEN

    code: FindingCode
    severity: Severity
    message: str
    route_to: RouteHint = RouteHint.NONE
    document_ids: tuple[str, ...] = ()
    field: str | None = None
    correction: str | None = None  # actionable instruction for the responsible agent
