"""Content-based document classification (never filename-based)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from duco_agent.schemas.documents import DocumentType, FileKind

_SIGNALS: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.RADIOLOGY_REPORT: (
        r"radiology report",
        r"\bimpression\b",
        r"\bfindings\b",
        r"\bmri\b",
        r"\bct scan\b",
        r"\bx-?ray\b",
        r"clinical history",
    ),
    DocumentType.SURGICAL_ESTIMATE: (
        r"\bestimate\b",
        r"estimated (amount|charges)",
        r"planned procedure",
        r"\bsurgical\b",
    ),
    DocumentType.BILLING_INVOICE: (
        r"\binvoice\b",
        r"balance due",
        r"amount paid",
        r"payment status",
        r"total charges",
    ),
    DocumentType.USER_QUERY: (
        r"\?",
        r"\b(can|could) you\b",
        r"\bhelp\b",
        r"\b(hi|hello)\b",
        r"\b(we|i) (need|have)\b",
    ),
}


@dataclass(frozen=True)
class Classification:
    document_type: DocumentType
    confidence: float
    matched_signals: tuple[str, ...]


def classify(text: str, file_kind: FileKind) -> Classification:
    lowered = text.lower()
    scores: dict[DocumentType, list[str]] = {
        doc_type: [p for p in patterns if re.search(p, lowered)]
        for doc_type, patterns in _SIGNALS.items()
    }
    if file_kind is not FileKind.TEXT:
        scores[DocumentType.USER_QUERY] = []  # conversational queries arrive as text
    elif len(scores[DocumentType.USER_QUERY]) >= 2:
        # A typed request may mention invoices or estimates; conversational markers win.
        for other in (DocumentType.BILLING_INVOICE, DocumentType.SURGICAL_ESTIMATE):
            scores[other] = scores[other][:1]
    ranked = sorted(scores.items(), key=lambda kv: (len(kv[1]), kv[0].value), reverse=True)
    best, signals = ranked[0]
    runner_up = len(ranked[1][1])
    if len(signals) < 2 or len(signals) == runner_up:
        return Classification(DocumentType.UNKNOWN, 0.3, tuple(signals))
    confidence = min(0.99, 0.5 + 0.1 * len(signals) + 0.05 * (len(signals) - runner_up))
    return Classification(best, round(confidence, 2), tuple(signals))
