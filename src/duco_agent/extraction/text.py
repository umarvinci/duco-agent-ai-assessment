"""Text primitives shared by parsers: source lines, INR amounts and dates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from duco_agent.schemas.evidence import EvidenceRef, ExtractionMethod


@dataclass(frozen=True)
class SourceLine:
    """One line of document text with its origin and recognition confidence."""

    text: str
    confidence: float
    page: int | None
    method: ExtractionMethod
    document_id: str

    def evidence(self, confidence: float | None = None) -> EvidenceRef:
        return EvidenceRef(
            document_id=self.document_id,
            page=self.page,
            text=self.text[:500],
            method=self.method,
            confidence=round(self.confidence if confidence is None else confidence, 4),
        )


def lines_from_text(
    text: str, *, document_id: str, method: ExtractionMethod, page: int | None, confidence: float
) -> list[SourceLine]:
    return [
        SourceLine(stripped, confidence, page, method, document_id)
        for raw in text.splitlines()
        if (stripped := " ".join(raw.split()))
    ]


# Amount tokens: comma-grouped (Indian 3,50,000 or Western 350,000), optional paise,
# or plain digits with paise. Bare integers are not treated as money (they are dates/qty).
MONEY_TOKEN = re.compile(r"(?<![\w.,-])(\d{1,3}(?:,\d{2,3})+(?:\.\d{2})?|\d+\.\d{2})(?![\w,])")
_INDIAN = re.compile(r"^\d{1,2}(?:,\d{2})*,\d{3}$")
_WESTERN = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_PAISE = Decimal("0.01")


def parse_inr(token: str) -> Decimal | None:
    """Parse an INR amount string into Decimal (two places), validating digit grouping."""
    cleaned = re.sub(r"(?i)\b(inr|rs)\.?|₹", "", token).strip().rstrip(".")
    whole, _, paise = cleaned.partition(".")
    if paise and not re.fullmatch(r"\d{1,2}", paise):
        return None
    if "," in whole and not (_INDIAN.match(whole) or _WESTERN.match(whole)):
        return None
    if not re.fullmatch(r"[\d,]+", whole):
        return None
    try:
        return Decimal(f"{whole.replace(',', '')}.{paise or '0'}").quantize(_PAISE)
    except InvalidOperation:
        return None


def money_tokens(text: str) -> list[tuple[Decimal, str]]:
    out = []
    for match in MONEY_TOKEN.finditer(text):
        value = parse_inr(match.group(1))
        if value is not None:
            out.append((value, match.group(1)))
    return out


DATE_TOKEN = re.compile(r"\b(\d{1,2})[-/ ]([A-Za-z]{3})[-/ ](\d{4})\b")


def parse_dates(text: str) -> list[date]:
    found = []
    for day, mon, year in DATE_TOKEN.findall(text):
        try:
            found.append(datetime.strptime(f"{day}-{mon.title()}-{year}", "%d-%b-%Y").date())
        except ValueError:
            continue  # e.g. OCR produced "96-Oct-2026"
    return found


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())
