"""Intake service: validate, read, classify, parse and quality-check one uploaded document.

Strategy order per input kind (bounded by settings.max_extraction_attempts):
  text  -> plain text
  PDF   -> native text layer; scanned pages -> [vision (LIVE)] -> OCR variants
  image -> [vision (LIVE)] -> OCR standard -> OCR binarised -> OCR alternative layout
After each attempt the result is validated; an attempt whose findings require
re-extraction (missing fields, arithmetic/total mismatch, low confidence) triggers the next
strategy. The best attempt is kept and every attempt is recorded for the trace.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from PIL import Image, UnidentifiedImageError

from duco_agent.config.settings import Settings
from duco_agent.extraction.classify import Classification, classify
from duco_agent.extraction.files import FileValidationError, UploadedFile, validate_upload
from duco_agent.extraction.ocr import OcrEngine, OcrError
from duco_agent.extraction.parsers import parse_billing, parse_radiology, parse_user_query
from duco_agent.extraction.pdf import PdfError, read_pdf
from duco_agent.extraction.preprocess import PreprocessVariant, preprocess
from duco_agent.extraction.repair import reconcile_line_amount
from duco_agent.extraction.security import detect_injection
from duco_agent.extraction.text import SourceLine, lines_from_text
from duco_agent.extraction.vision import (
    VISION_INSTRUCTIONS,
    VisionBilling,
    VisionRadiology,
    billing_from_vision,
    radiology_from_vision,
)
from duco_agent.providers.base import ImageInput, ModelError, ModelUsage, StructuredVisionModel
from duco_agent.schemas.documents import (
    AttemptOutcome,
    BillingDocument,
    DocumentContent,
    DocumentExtraction,
    DocumentMetadata,
    DocumentType,
    ExtractionAttempt,
    FileKind,
    RadiologyReport,
)
from duco_agent.schemas.evidence import (
    ExtractionMethod,
    FindingCode,
    ReviewStatus,
    RouteHint,
    Severity,
    ValidationFinding,
)
from duco_agent.validation.documents import blocks_acceptance, validate_content

NATIVE_TEXT_CONFIDENCE = 0.99


@dataclass
class _Result:
    lines: list[SourceLine]
    content: DocumentContent | None = None  # set by strategies that build content directly
    usage: ModelUsage | None = None


@dataclass(frozen=True)
class _Strategy:
    name: str
    method: ExtractionMethod
    run: Callable[[], _Result]


@dataclass
class _Candidate:
    attempt: ExtractionAttempt
    classification: Classification
    content: DocumentContent | None
    findings: list[ValidationFinding]
    lines: list[SourceLine] = field(default_factory=list)
    usage: ModelUsage | None = None

    @property
    def accepted(self) -> bool:
        return self.content is not None and not blocks_acceptance(self.findings)

    def rank(self) -> tuple[bool, bool, int, float]:
        errors = sum(f.severity is Severity.ERROR for f in self.findings)
        return (self.accepted, self.content is not None, -errors, self.attempt.confidence)


def _content_confidence(content: DocumentContent, classification: Classification) -> float:
    if isinstance(content, BillingDocument):
        values = [content.patient_name, content.total, *(i.amount for i in content.line_items)]
    elif isinstance(content, RadiologyReport):
        values = [content.patient_name, *content.impression]
    else:
        values = list(content.intents)
    confidences = [v.confidence for v in values if v is not None]
    if not confidences:
        return 0.0
    return round(min(min(confidences), max(classification.confidence, 0.5)), 4)


def _has_unreviewed_amount(content: DocumentContent | None) -> bool:
    """An inferred or unverified monetary value must be reviewed before it is relied on."""
    if not isinstance(content, BillingDocument):
        return False
    amounts = [content.total, content.amount_paid, content.balance_due]
    for item in content.line_items:
        amounts += [item.amount, item.unit_rate]
    return any(a is not None and a.review_status is ReviewStatus.NEEDS_REVIEW for a in amounts)


class IntakeService:
    """Extracts one document. Stateless apart from injected engines; safe to reuse."""

    def __init__(
        self,
        settings: Settings,
        ocr: OcrEngine,
        vision: StructuredVisionModel | None = None,
    ) -> None:
        self._settings = settings
        self._ocr = ocr
        self._vision = vision if settings.live else None
        self.model_usage: list[ModelUsage] = []

    # -- public -------------------------------------------------------------------------

    def process(
        self, upload: UploadedFile, document_id: str, *, extended: bool = False
    ) -> DocumentExtraction:
        """Extract one document. ``extended`` (used when the agent re-extracts after a failed
        validation) adds further OCR strategies and raises the attempt cap accordingly."""
        metadata = validate_upload(
            upload, max_bytes=self._settings.max_upload_bytes, document_id=document_id
        )
        try:
            metadata, strategies = self._plan(metadata, upload.data, extended=extended)
        except (PdfError, FileValidationError) as exc:
            return self._failed(metadata, str(exc))
        cap = len(strategies) if extended else self._settings.max_extraction_attempts
        candidates: list[_Candidate] = []
        for number, strategy in enumerate(strategies[:cap], 1):
            candidate = self._attempt(number, strategy, metadata)
            candidates.append(candidate)
            if candidate.accepted:
                break
        if not any(c.accepted for c in candidates) and (repaired := self._repair(candidates)):
            candidates.append(repaired)
        return self._finalise(metadata, candidates)

    def _repair(self, candidates: list[_Candidate]) -> _Candidate | None:
        """Last resort after re-extraction: constrained arithmetic reconciliation."""
        started = time.perf_counter()
        for candidate in sorted(candidates, key=_Candidate.rank, reverse=True):
            if not isinstance(candidate.content, BillingDocument):
                continue
            repair = reconcile_line_amount(
                candidate.content, min_total_confidence=self._settings.min_field_confidence
            )
            if repair is None:
                continue
            doc_id = candidate.lines[0].document_id if candidate.lines else ""
            findings = validate_content(
                repair.document, doc_id, min_confidence=self._settings.min_field_confidence
            )
            if blocks_acceptance(findings):
                continue
            findings.append(
                ValidationFinding(
                    code=FindingCode.VALUE_CORRECTED,
                    severity=Severity.WARNING,
                    message=repair.description,
                    route_to=RouteHint.HUMAN_REVIEW,
                    document_ids=(doc_id,),
                    field=f"line_items[{repair.line_number}].amount",
                    correction="Confirm the corrected amount against the original document.",
                )
            )
            return _Candidate(
                attempt=ExtractionAttempt(
                    attempt=len(candidates) + 1,
                    method=ExtractionMethod.RULE,
                    strategy=f"arithmetic_reconciliation_of_attempt_{candidate.attempt.attempt}",
                    outcome=AttemptOutcome.SUCCEEDED,
                    confidence=_content_confidence(repair.document, candidate.classification),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    detail=repair.description,
                ),
                classification=candidate.classification,
                content=repair.document,
                findings=findings,
                lines=candidate.lines,
            )
        return None

    # -- planning -----------------------------------------------------------------------

    def _plan(
        self, meta: DocumentMetadata, data: bytes, *, extended: bool = False
    ) -> tuple[DocumentMetadata, list[_Strategy]]:
        doc_id = meta.document_id
        if meta.file_kind is FileKind.TEXT:
            text = data.decode("utf-8")
            return meta, [
                _Strategy(
                    "plain_text",
                    ExtractionMethod.PLAIN_TEXT,
                    lambda: _Result(
                        lines_from_text(
                            text,
                            document_id=doc_id,
                            method=ExtractionMethod.PLAIN_TEXT,
                            page=None,
                            confidence=NATIVE_TEXT_CONFIDENCE,
                        )
                    ),
                )
            ]
        if meta.file_kind is FileKind.PDF:
            pages = read_pdf(data, max_pages=self._settings.max_pdf_pages)
            meta = meta.model_copy(update={"page_count": len(pages)})
            native = [
                line
                for p in pages
                if not p.is_scanned
                for line in lines_from_text(
                    p.native_text,
                    document_id=doc_id,
                    method=ExtractionMethod.PDF_NATIVE,
                    page=p.number,
                    confidence=NATIVE_TEXT_CONFIDENCE,
                )
            ]
            scanned = [(p.number, p.image) for p in pages if p.image is not None]
            if not scanned:
                return meta, [
                    _Strategy(
                        "pdf_native_text", ExtractionMethod.PDF_NATIVE, lambda: _Result(native)
                    )
                ]
            return meta, self._image_strategies(doc_id, scanned, prefix=native, extended=extended)
        image = self._open_image(data)
        return meta, self._image_strategies(
            doc_id, [(None, image)], media_type=meta.media_type, extended=extended
        )

    def _open_image(self, data: bytes) -> Image.Image:
        try:
            with Image.open(io.BytesIO(data)) as probe:
                if probe.width * probe.height > self._settings.max_image_pixels:
                    raise FileValidationError("image dimensions exceed the configured limit")
                probe.load()
                return probe.copy()
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
            raise FileValidationError(f"image cannot be decoded: {exc}") from exc

    def _image_strategies(
        self,
        doc_id: str,
        images: Sequence[tuple[int | None, Image.Image]],
        *,
        prefix: Sequence[SourceLine] = (),
        media_type: str = "image/png",
        extended: bool = False,
    ) -> list[_Strategy]:
        def ocr(variant: PreprocessVariant, psm: int) -> Callable[[], _Result]:
            def run() -> _Result:
                lines = list(prefix)
                for page, image in images:
                    processed = preprocess(image, variant).image
                    result = self._ocr.recognize(processed, psm=psm)
                    lines += [
                        SourceLine(ln.text, ln.confidence, page, ExtractionMethod.OCR, doc_id)
                        for ln in result.lines
                    ]
                return _Result(lines)

            return run

        strategies = []
        if self._vision is not None:
            strategies.append(
                _Strategy(
                    "vision_llm",
                    ExtractionMethod.VISION_LLM,
                    self._vision_run(doc_id, images, prefix),
                )
            )
        strategies += [
            _Strategy(
                "ocr_standard_psm6", ExtractionMethod.OCR, ocr(PreprocessVariant.STANDARD, 6)
            ),
            _Strategy(
                "ocr_binarized_psm6", ExtractionMethod.OCR, ocr(PreprocessVariant.BINARIZED, 6)
            ),
            _Strategy(
                "ocr_standard_psm4", ExtractionMethod.OCR, ocr(PreprocessVariant.STANDARD, 4)
            ),
        ]
        if extended:  # agent-requested fallback after a rejected extraction
            strategies += [
                _Strategy("ocr_raw_psm6", ExtractionMethod.OCR, ocr(PreprocessVariant.RAW, 6)),
                _Strategy(
                    "ocr_binarized_psm4", ExtractionMethod.OCR, ocr(PreprocessVariant.BINARIZED, 4)
                ),
                _Strategy(
                    "ocr_standard_psm11", ExtractionMethod.OCR, ocr(PreprocessVariant.STANDARD, 11)
                ),
            ]
        return strategies

    def _vision_run(
        self, doc_id: str, images: Sequence[tuple[int | None, Image.Image]], prefix
    ) -> Callable[[], _Result]:
        def run() -> _Result:
            if self._vision is None:
                raise ModelError("vision model is not configured")
            verify_lines: list[SourceLine] = list(prefix)
            for page, image in images:  # local OCR is used only to verify model quotes
                try:
                    result = self._ocr.recognize(preprocess(image).image)
                except OcrError:
                    continue
                verify_lines += [
                    SourceLine(ln.text, ln.confidence, page, ExtractionMethod.OCR, doc_id)
                    for ln in result.lines
                ]
            verify_text = "\n".join(ln.text for ln in verify_lines) or None
            kind = classify(verify_text or "", FileKind.PNG).document_type
            payload = []
            for _, image in images:
                buf = io.BytesIO()
                image.convert("RGB").save(buf, format="PNG")
                payload.append(ImageInput(buf.getvalue(), "image/png"))
            if kind is DocumentType.RADIOLOGY_REPORT:
                parsed, usage = self._vision.extract(
                    instructions=VISION_INSTRUCTIONS, images=payload, schema=VisionRadiology
                )
                content: DocumentContent = radiology_from_vision(parsed, doc_id, verify_text)
            else:
                parsed, usage = self._vision.extract(
                    instructions=VISION_INSTRUCTIONS, images=payload, schema=VisionBilling
                )
                content = billing_from_vision(parsed, doc_id, verify_text)
            self.model_usage.append(usage)
            return _Result(verify_lines, content=content, usage=usage)

        return run

    # -- execution ----------------------------------------------------------------------

    def _attempt(self, number: int, strategy: _Strategy, meta: DocumentMetadata) -> _Candidate:
        started = time.perf_counter()
        doc_id = meta.document_id
        try:
            result = strategy.run()
        except (OcrError, ModelError) as exc:
            attempt = ExtractionAttempt(
                attempt=number,
                method=strategy.method,
                strategy=strategy.name,
                outcome=AttemptOutcome.FAILED,
                confidence=0.0,
                duration_ms=int((time.perf_counter() - started) * 1000),
                detail=f"{type(exc).__name__}: {str(exc)[:200]}",
            )
            return _Candidate(attempt, Classification(DocumentType.UNKNOWN, 0.0, ()), None, [])
        text = "\n".join(line.text for line in result.lines)
        classification = classify(text, meta.file_kind)
        content = result.content
        if content is None:
            content = self._parse(classification.document_type, result.lines)
        elif isinstance(content, BillingDocument) and classification.document_type in (
            DocumentType.UNKNOWN,
            DocumentType.USER_QUERY,
        ):
            doc_type = (
                DocumentType.SURGICAL_ESTIMATE
                if content.is_estimate
                else DocumentType.BILLING_INVOICE
            )
            classification = Classification(doc_type, 0.6, ("vision_document_kind",))
        findings: list[ValidationFinding] = []
        confidence = 0.0
        if content is not None:
            findings = validate_content(
                content, doc_id, min_confidence=self._settings.min_field_confidence
            )
            confidence = _content_confidence(content, classification)
        candidate = _Candidate(
            attempt=ExtractionAttempt(
                attempt=number,
                method=strategy.method,
                strategy=strategy.name,
                outcome=AttemptOutcome.SUCCEEDED,
                confidence=confidence,
                duration_ms=int((time.perf_counter() - started) * 1000),
            ),
            classification=classification,
            content=content,
            findings=findings,
            lines=result.lines,
            usage=result.usage,
        )
        if not candidate.accepted:
            reasons = sorted({f.code.value for f in findings if f.route_to is RouteHint.INTAKE})
            detail = ", ".join(reasons) or (
                "document type could not be determined" if content is None else ""
            )
            candidate.attempt = candidate.attempt.model_copy(
                update={"outcome": AttemptOutcome.LOW_CONFIDENCE, "detail": detail}
            )
        return candidate

    @staticmethod
    def _parse(doc_type: DocumentType, lines: list[SourceLine]) -> DocumentContent | None:
        if doc_type is DocumentType.BILLING_INVOICE:
            return parse_billing(lines, is_estimate=False)
        if doc_type is DocumentType.SURGICAL_ESTIMATE:
            return parse_billing(lines, is_estimate=True)
        if doc_type is DocumentType.RADIOLOGY_REPORT:
            return parse_radiology(lines)
        if doc_type is DocumentType.USER_QUERY:
            return parse_user_query(lines)
        return None

    def _finalise(self, meta: DocumentMetadata, candidates: list[_Candidate]) -> DocumentExtraction:
        best = max(candidates, key=_Candidate.rank)
        attempts = tuple(c.attempt for c in candidates)
        text = "\n".join(line.text for line in best.lines)
        if best.content is None:
            reason = "; ".join(f"{a.strategy}: {a.outcome}" for a in attempts)
            failed = self._failed(meta, f"no extraction strategy succeeded ({reason})", attempts)
            # Unclassifiable text is still untrusted input: scan it for instructions.
            return failed.model_copy(
                update={
                    "findings": failed.findings + detect_injection(text, meta.document_id),
                    "text_pages": (text,) if text else (),
                }
            )
        findings = list(best.findings) + list(detect_injection(text, meta.document_id))
        if len(candidates) > 1 and best.accepted:
            findings.append(
                ValidationFinding(
                    code=FindingCode.EXTRACTION_RECOVERED,
                    severity=Severity.INFO,
                    message=(
                        f"Recovered on attempt {best.attempt.attempt} using "
                        f"{best.attempt.strategy} after {len(candidates) - 1} rejected attempt(s)"
                    ),
                    document_ids=(meta.document_id,),
                )
            )
        review = (
            not best.accepted
            or any(f.severity is Severity.ERROR for f in findings)
            or any(f.route_to is RouteHint.HUMAN_REVIEW for f in findings)
            or _has_unreviewed_amount(best.content)
        )
        pages = tuple(
            "\n".join(ln.text for ln in best.lines if ln.page == page)
            for page in sorted({ln.page or 1 for ln in best.lines})
        )
        return DocumentExtraction(
            metadata=meta,
            document_type=best.classification.document_type,
            content=best.content,
            text_pages=pages,
            primary_method=best.attempt.method,
            attempts=attempts,
            findings=tuple(findings),
            confidence=best.attempt.confidence,
            review_required=review,
        )

    @staticmethod
    def _failed(
        meta: DocumentMetadata, reason: str, attempts: tuple[ExtractionAttempt, ...] = ()
    ) -> DocumentExtraction:
        return DocumentExtraction(
            metadata=meta,
            document_type=DocumentType.UNKNOWN,
            content=None,
            primary_method=attempts[-1].method if attempts else ExtractionMethod.RULE,
            attempts=attempts,
            findings=(
                ValidationFinding(
                    code=FindingCode.EXTRACTION_FAILED,
                    severity=Severity.ERROR,
                    message=reason[:400],
                    route_to=RouteHint.HUMAN_REVIEW,
                    document_ids=(meta.document_id,),
                    correction="Upload a clearer copy or enter the details manually.",
                ),
            ),
            confidence=0.0,
            review_required=True,
        )
