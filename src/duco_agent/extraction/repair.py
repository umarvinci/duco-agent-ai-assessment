"""Constrained, explainable correction of OCR-damaged line amounts.

Used only after every re-extraction strategy has failed. A line amount is corrected only
when two independent constraints agree:
  1. exactly one line's own quantity x unit rate disagrees with its recognised amount, and
  2. substituting quantity x unit rate makes the line items sum *exactly* to the stated
     total, which itself was recognised above the confidence threshold.
The corrected value is marked INFERRED and NEEDS_REVIEW and keeps the original evidence;
the document is then routed to human review (D-010).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from duco_agent.schemas.documents import BillingDocument
from duco_agent.schemas.evidence import (
    EvidenceRef,
    Extracted,
    ExtractionMethod,
    Provenance,
    ReviewStatus,
)

REPAIR_CONFIDENCE = 0.85


@dataclass(frozen=True)
class Repair:
    document: BillingDocument
    line_number: int
    recognised: Decimal
    corrected: Decimal

    @property
    def description(self) -> str:
        return (
            f"Line {self.line_number} amount recognised as INR {self.recognised} was corrected "
            f"to INR {self.corrected} (quantity x rate, and the only value that reconciles "
            f"the line items with the stated total)"
        )


def reconcile_line_amount(doc: BillingDocument, *, min_total_confidence: float) -> Repair | None:
    if doc.total is None or doc.total.confidence < min_total_confidence:
        return None
    inconsistent = [
        item
        for item in doc.line_items
        if item.quantity is not None
        and item.unit_rate is not None
        and item.quantity.value * item.unit_rate.value != item.amount.value
    ]
    if len(inconsistent) != 1:
        return None
    item = inconsistent[0]
    if item.quantity is None or item.unit_rate is None:  # narrowed above; keeps typing exact
        return None
    expected = (item.quantity.value * item.unit_rate.value).quantize(Decimal("0.01"))
    if doc.line_total - item.amount.value + expected != doc.total.value:
        return None
    source = item.amount.evidence[0] if item.amount.evidence else None
    rule_evidence = EvidenceRef(
        document_id=source.document_id if source else "unknown",
        page=source.page if source else None,
        text=(
            f"quantity {item.quantity.value} x rate {item.unit_rate.value} = {expected}; "
            f"stated total {doc.total.value}"
        ),
        method=ExtractionMethod.RULE,
        confidence=REPAIR_CONFIDENCE,
    )
    corrected = Extracted[Decimal](
        value=expected,
        evidence=(*item.amount.evidence, rule_evidence),
        confidence=REPAIR_CONFIDENCE,
        provenance=Provenance.INFERRED,
        review_status=ReviewStatus.NEEDS_REVIEW,
    )
    items = tuple(
        i.model_copy(update={"amount": corrected}) if i is item else i for i in doc.line_items
    )
    return Repair(
        document=doc.model_copy(update={"line_items": items}),
        line_number=item.line_number,
        recognised=item.amount.value,
        corrected=expected,
    )
