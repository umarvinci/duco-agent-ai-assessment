"""Deterministic validation of extracted documents, individually and across a case.

Every finding carries a severity, the capability that should act on it (`route_to`) and an
actionable correction, so the orchestration layer can route instead of guessing.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from duco_agent.extraction.text import normalise
from duco_agent.schemas.documents import (
    BillingDocument,
    DocumentContent,
    DocumentExtraction,
    DocumentType,
    RadiologyReport,
    UserIntent,
    UserQuery,
)
from duco_agent.schemas.evidence import (
    Extracted,
    FindingCode,
    RouteHint,
    Severity,
    ValidationFinding,
)


def _finding(
    code: FindingCode,
    severity: Severity,
    message: str,
    route: RouteHint,
    doc_ids: Iterable[str],
    field: str | None = None,
    correction: str | None = None,
) -> ValidationFinding:
    return ValidationFinding(
        code=code,
        severity=severity,
        message=message,
        route_to=route,
        document_ids=tuple(doc_ids),
        field=field,
        correction=correction,
    )


def _low_confidence(
    fields: Iterable[tuple[str, Extracted | None]], doc_id: str, threshold: float
) -> list[ValidationFinding]:
    out = []
    for name, value in fields:
        if value is not None and value.confidence < threshold:
            out.append(
                _finding(
                    FindingCode.LOW_CONFIDENCE,
                    Severity.WARNING,
                    f"{name} recognised with confidence {value.confidence:.2f} "
                    f"(threshold {threshold:.2f})",
                    RouteHint.INTAKE,
                    (doc_id,),
                    field=name,
                    correction=f"Re-extract '{name}' with an alternative strategy or confirm it.",
                )
            )
    return out


def _billing(doc: BillingDocument, doc_id: str, threshold: float) -> list[ValidationFinding]:
    out: list[ValidationFinding] = []
    ids = (doc_id,)
    for name, value in (("patient_name", doc.patient_name), ("total", doc.total)):
        if value is None:
            out.append(
                _finding(
                    FindingCode.MISSING_FIELD,
                    Severity.ERROR,
                    f"Required field '{name}' was not found",
                    RouteHint.INTAKE,
                    ids,
                    field=name,
                    correction=f"Re-extract the document and locate '{name}'.",
                )
            )
    if not doc.line_items:
        out.append(
            _finding(
                FindingCode.MISSING_FIELD,
                Severity.ERROR,
                "No billable line items were found",
                RouteHint.INTAKE,
                ids,
                field="line_items",
                correction="Re-extract the itemised table.",
            )
        )
    for item in doc.line_items:
        q, r = item.quantity, item.unit_rate
        if q is not None and r is not None and q.value * r.value != item.amount.value:
            out.append(
                _finding(
                    FindingCode.LINE_ARITHMETIC_MISMATCH,
                    Severity.ERROR,
                    f"Line {item.line_number}: {q.value} x {r.value} != {item.amount.value}",
                    RouteHint.INTAKE,
                    ids,
                    field=f"line_items[{item.line_number}]",
                    correction=f"Re-read quantity, rate and amount on line {item.line_number}.",
                )
            )
        elif q is None and r is not None and r.value > 0 and item.amount.value % r.value != 0:
            # Quantity unreadable: the amount must still be a whole number of unit rates.
            out.append(
                _finding(
                    FindingCode.LINE_ARITHMETIC_MISMATCH,
                    Severity.ERROR,
                    f"Line {item.line_number}: {item.amount.value} is not a whole multiple "
                    f"of the unit rate {r.value}",
                    RouteHint.INTAKE,
                    ids,
                    field=f"line_items[{item.line_number}]",
                    correction=f"Re-read quantity, rate and amount on line {item.line_number}.",
                )
            )
        if not doc.is_estimate and item.service_period is None:
            out.append(
                _finding(
                    FindingCode.MISSING_SERVICE_DATE,
                    Severity.ERROR,
                    f"Line {item.line_number} ('{item.description.value}') has no service date",
                    RouteHint.INTAKE,
                    ids,
                    field=f"line_items[{item.line_number}].service_period",
                    correction="Re-read the service date or request it from the provider.",
                )
            )
    if doc.total is not None and doc.line_items and doc.line_total != doc.total.value:
        out.append(
            _finding(
                FindingCode.TOTAL_MISMATCH,
                Severity.ERROR,
                f"Line items sum to INR {doc.line_total} but the stated total is "
                f"INR {doc.total.value}",
                RouteHint.INTAKE,
                ids,
                field="total",
                correction="Re-extract line amounts and total; if they still differ, a "
                "reviewer must confirm the billed amount.",
            )
        )
    if doc.total and doc.amount_paid and doc.balance_due:
        expected = doc.total.value - doc.amount_paid.value
        if expected != doc.balance_due.value:
            out.append(
                _finding(
                    FindingCode.AMBIGUOUS_AMOUNT,
                    Severity.WARNING,
                    f"Balance due INR {doc.balance_due.value} does not equal total minus paid "
                    f"(INR {expected})",
                    RouteHint.HUMAN_REVIEW,
                    ids,
                    field="balance_due",
                    correction="Confirm the outstanding amount with the provider.",
                )
            )
    fields: list[tuple[str, Extracted | None]] = [
        ("patient_name", doc.patient_name),
        ("total", doc.total),
    ]
    fields += [(f"line_items[{i.line_number}].amount", i.amount) for i in doc.line_items]
    return out + _low_confidence(fields, doc_id, threshold)


def _radiology(doc: RadiologyReport, doc_id: str, threshold: float) -> list[ValidationFinding]:
    out: list[ValidationFinding] = []
    if doc.patient_name is None:
        out.append(
            _finding(
                FindingCode.MISSING_FIELD,
                Severity.ERROR,
                "Patient name not found in report",
                RouteHint.INTAKE,
                (doc_id,),
                field="patient_name",
            )
        )
    if not doc.findings and not doc.impression:
        out.append(
            _finding(
                FindingCode.MISSING_FIELD,
                Severity.ERROR,
                "Report has no findings or impression section",
                RouteHint.INTAKE,
                (doc_id,),
                field="findings",
                correction="Re-extract the report body.",
            )
        )
    fields = [("patient_name", doc.patient_name), *(("impression", i) for i in doc.impression)]
    return out + _low_confidence(fields, doc_id, threshold)


def _query(doc: UserQuery, doc_id: str) -> list[ValidationFinding]:
    if doc.intents:
        return []
    return [
        _finding(
            FindingCode.MISSING_FIELD,
            Severity.WARNING,
            "No supported request could be identified in the user query",
            RouteHint.HUMAN_REVIEW,
            (doc_id,),
            field="intents",
            correction="Ask the user to clarify what they need.",
        )
    ]


def validate_content(
    content: DocumentContent, document_id: str, *, min_confidence: float
) -> list[ValidationFinding]:
    if isinstance(content, BillingDocument):
        return _billing(content, document_id, min_confidence)
    if isinstance(content, RadiologyReport):
        return _radiology(content, document_id, min_confidence)
    return _query(content, document_id)


def blocks_acceptance(findings: Sequence[ValidationFinding]) -> bool:
    """True when the intake agent should try another extraction strategy."""
    return any(
        f.route_to is RouteHint.INTAKE
        and (f.severity is Severity.ERROR or f.code is FindingCode.LOW_CONFIDENCE)
        for f in findings
    )


# --- cross-document -------------------------------------------------------------------


def _patient(extraction: DocumentExtraction) -> str | None:
    content = extraction.content
    if isinstance(content, BillingDocument | RadiologyReport) and content.patient_name:
        return normalise(content.patient_name.value)
    return None


def validate_case(
    extractions: Sequence[DocumentExtraction], *, known_members: Sequence[str] = ()
) -> list[ValidationFinding]:
    """Checks that need several documents: identities, duplicates and missing evidence."""
    out: list[ValidationFinding] = []
    known = {normalise(m) for m in known_members}
    by_type: dict[DocumentType, list[DocumentExtraction]] = {}
    for ex in extractions:
        by_type.setdefault(ex.document_type, []).append(ex)

    seen_hashes: dict[str, str] = {}
    seen_numbers: dict[tuple[str, str], str] = {}
    for ex in extractions:
        doc_id = ex.metadata.document_id
        if (first := seen_hashes.setdefault(ex.metadata.sha256, doc_id)) != doc_id:
            out.append(
                _finding(
                    FindingCode.DUPLICATE_DOCUMENT,
                    Severity.ERROR,
                    f"{doc_id} is byte-identical to {first}; it must not be claimed twice",
                    RouteHint.HUMAN_REVIEW,
                    (first, doc_id),
                    correction="Remove the duplicate upload.",
                )
            )
        content = ex.content
        if isinstance(content, BillingDocument) and content.document_number:
            key = (normalise(content.document_number.value), _patient(ex) or "")
            if (first := seen_numbers.setdefault(key, doc_id)) != doc_id:
                out.append(
                    _finding(
                        FindingCode.DUPLICATE_DOCUMENT,
                        Severity.ERROR,
                        f"{doc_id} repeats bill number {content.document_number.value} "
                        f"from {first}",
                        RouteHint.HUMAN_REVIEW,
                        (first, doc_id),
                        correction="Confirm whether this is a duplicate bill.",
                    )
                )
        patient = _patient(ex)
        if known and patient is not None and patient not in known:
            out.append(
                _finding(
                    FindingCode.UNKNOWN_PATIENT,
                    Severity.ERROR,
                    f"Patient '{patient.title()}' in {doc_id} is not a known household member",
                    RouteHint.HUMAN_REVIEW,
                    (doc_id,),
                    field="patient_name",
                    correction="Confirm the patient identity before any claim is prepared.",
                )
            )

    reports = by_type.get(DocumentType.RADIOLOGY_REPORT, [])
    for estimate in by_type.get(DocumentType.SURGICAL_ESTIMATE, []):
        est_id = estimate.metadata.document_id
        if not reports:
            out.append(
                _finding(
                    FindingCode.MISSING_DOCUMENT,
                    Severity.WARNING,
                    f"No clinical report supports the planned procedures in {est_id}",
                    RouteHint.CLINICAL_REVIEW,
                    (est_id,),
                    correction="Request the diagnostic report supporting the surgery.",
                )
            )
        elif _patient(estimate) and all(_patient(r) != _patient(estimate) for r in reports):
            names = ", ".join(sorted({(_patient(r) or "?").title() for r in reports}))
            out.append(
                _finding(
                    FindingCode.PATIENT_IDENTITY_MISMATCH,
                    Severity.ERROR,
                    f"Estimate {est_id} is for '{(_patient(estimate) or '').title()}' but the "
                    f"clinical report(s) are for: {names}",
                    RouteHint.HUMAN_REVIEW,
                    (est_id, *(r.metadata.document_id for r in reports)),
                    field="patient_name",
                    correction="Confirm which patient the surgery and report belong to.",
                )
            )

    intents = {
        i.value
        for ex in by_type.get(DocumentType.USER_QUERY, [])
        if isinstance(ex.content, UserQuery)
        for i in ex.content.intents
    }
    needs = {
        UserIntent.GENERATE_PREAUTH_LETTERS: DocumentType.SURGICAL_ESTIMATE,
        UserIntent.CLAIM_REIMBURSEMENT: DocumentType.BILLING_INVOICE,
    }
    for intent, doc_type in needs.items():
        if intent in intents and not by_type.get(doc_type):
            out.append(
                _finding(
                    FindingCode.MISSING_DOCUMENT,
                    Severity.WARNING,
                    f"Request '{intent.value}' needs a {doc_type.value.replace('_', ' ')}, "
                    "which was not provided",
                    RouteHint.HUMAN_REVIEW,
                    (),
                    correction=f"Ask the user to upload the {doc_type.value.replace('_', ' ')}.",
                )
            )
    return out
