"""Turn validated billing extractions into domain claims (no LLM, no arithmetic).

Benefit category follows the document type (A-020): an invoice for completed
outpatient physiotherapy is OPD; a surgical estimate is a planned IPD/day-care claim.
"""

from __future__ import annotations

from collections.abc import Sequence

from duco_agent.clinical.coding import CodingResult
from duco_agent.domain.claims import Claim, ClaimLine, ClaimStatus
from duco_agent.domain.policy import BenefitCategory
from duco_agent.schemas.case import ClaimView
from duco_agent.schemas.documents import BillingDocument, DocumentExtraction
from duco_agent.schemas.evidence import Provenance, ReviewStatus


class ClaimBuildError(ValueError):
    """A billing document lacks what a claim needs (patient, line items)."""


def _code_for(item_codes: Sequence[str], coding: CodingResult, doc_id: str, line: int):
    if item_codes:
        return item_codes[0].removeprefix("CPT").strip(), False
    for cand in coding.candidates:
        if cand.document_id == doc_id and cand.line_number == line and cand.kind == "procedure":
            return cand.code, cand.review_status is not ReviewStatus.CONFIRMED
    return None, False


def build_claims(
    extractions: Sequence[DocumentExtraction], coding: CodingResult
) -> tuple[ClaimView, ...]:
    views = []
    for ex in extractions:
        doc = ex.content
        if not isinstance(doc, BillingDocument):
            continue
        doc_id = ex.metadata.document_id
        if doc.patient_name is None or not doc.line_items:
            raise ClaimBuildError(f"{doc_id}: billing document without patient or line items")
        reasons: list[str] = []
        lines = []
        for item in doc.line_items:
            code, inferred = _code_for(
                [c.value for c in item.explicit_codes], coding, doc_id, item.line_number
            )
            amount_unreviewed = item.amount.review_status is ReviewStatus.NEEDS_REVIEW
            if amount_unreviewed:
                reasons.append(f"line {item.line_number} amount was inferred and needs review")
            if inferred:
                reasons.append(
                    f"line {item.line_number} procedure code {code} is an inferred candidate"
                )
            lines.append(
                ClaimLine(
                    line_id=str(item.line_number),
                    description=item.description.value,
                    amount=item.amount.value,
                    code=code,
                    category=BenefitCategory.IPD if doc.is_estimate else BenefitCategory.OPD,
                    provisional=amount_unreviewed
                    or inferred
                    or item.amount.provenance is not Provenance.EXTRACTED,
                )
            )
        service_date = None
        if not doc.is_estimate:
            ends = [i.service_period.value.end for i in doc.line_items if i.service_period]
            service_date = (
                max(ends) if ends else (doc.document_date.value if doc.document_date else None)
            )
        status = ClaimStatus.PROJECTED if doc.is_estimate else ClaimStatus.ACTUAL
        claim = Claim(
            claim_id=f"claim-{doc_id}",
            patient_name=doc.patient_name.value,
            status=status,
            service_date=service_date,
            description=(
                "Planned procedure estimate" if doc.is_estimate else "Completed services invoice"
            )
            + (f" {doc.document_number.value}" if doc.document_number else ""),
            document_ids=(doc_id,),
            lines=tuple(lines),
        )
        views.append(
            ClaimView(
                claim=claim,
                kind=status,
                source_document_ids=(doc_id,),
                provisional_reasons=tuple(dict.fromkeys(reasons)),
            )
        )
    return tuple(views)
