"""Deterministic parsers that turn recognised text lines into typed documents.

Used directly in OFFLINE mode (native PDF text / OCR) and as the verification baseline in
LIVE mode. Values are only produced when the text supports them; otherwise fields are None.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from duco_agent.extraction.text import (
    DATE_TOKEN,
    MONEY_TOKEN,
    SourceLine,
    money_tokens,
    normalise,
    parse_dates,
)
from duco_agent.schemas.documents import (
    BillingDocument,
    LineItem,
    RadiologyReport,
    ServicePeriod,
    UserIntent,
    UserQuery,
)
from duco_agent.schemas.evidence import Extracted, Provenance, ReviewStatus

_CODE = re.compile(r"\bCPT\s*[:#-]?\s*(\d{5})\b", re.IGNORECASE)
# Summary rows ("Total Charges: ...", "Balance Due - ..."), matched as labels only, so that a
# description such as "Total knee replacement" is still read as a billable line.
_NON_ITEM = re.compile(
    r"^\W*(?:grand |sub ?)?total\b"
    r"|\b(?:total[\w ]{0,25}|amount paid|balance(?: due)?|payment status)\s*[:\-]",
    re.IGNORECASE,
)
_LABELS = {
    "patient_name": r"patient(?:'s)? name\s*[:\-]?\s*(.+)",
    "document_number": r"(?:invoice|estimate|bill|report)\s*(?:no|number|#)\.?\s*[:\-]?\s*(\S+)",
    "document_date": r"(?:invoice|estimate|bill|exam|report)\s*date\s*[:\-]?\s*(.+)",
    "stated_diagnosis": r"(?:referred for|diagnosis|provisional diagnosis)\s*[:\-]?\s*(.+)",
    "payment_status": r"payment status\s*[:\-]?\s*(partially paid|unpaid|paid)\b",
    "study": r"\bstudy\s*[:\-]\s*(.+)",
}
_MONEY_LABELS = {
    "total": r"total(?: estimated)?(?: charges| amount)?\s*[:\-]",
    "amount_paid": r"amount paid\s*[:\-]",
    "balance_due": r"balance due\s*[:\-]",
}
_PROVIDER = re.compile(r"\b(clinic|hospital|centre|center|unit|nursing home)\b", re.IGNORECASE)
_BANNER = re.compile(r"synthetic document|software testing", re.IGNORECASE)
_BOILERPLATE = re.compile(
    r"^(tax )?invoice$|cost estimate$|description.*amount|code\s+procedure|all amounts in",
    re.IGNORECASE,
)
_NAME_CLEAN = re.compile(r"[^A-Za-z .'-]+")


def _value(line: SourceLine, value, provenance: Provenance = Provenance.EXTRACTED) -> Extracted:
    return Extracted(
        value=value,
        evidence=(line.evidence(),),
        confidence=round(line.confidence, 4),
        provenance=provenance,
    )


def _find_label(lines: Sequence[SourceLine], pattern: str) -> tuple[SourceLine, str] | None:
    regex = re.compile(pattern, re.IGNORECASE)
    for line in lines:
        if match := regex.search(line.text):
            return line, match.group(1).strip(" .:;|_~-")
    return None


def _clean_description(text: str) -> str:
    """Strip dates, codes, OCR debris and the 'to' of date ranges from a description."""
    text = DATE_TOKEN.sub(" ", text)
    text = _CODE.sub(" ", text)
    text = re.sub(r"[^A-Za-z/&()' -]+", " ", text)
    return " ".join(w for w in text.split() if len(w) > 1 and w.lower() != "to").strip(" -")


def _parse_line_item(line: SourceLine, number: int) -> LineItem | None:
    text = line.text
    amounts = money_tokens(text)
    has_date_or_code = bool(DATE_TOKEN.search(text) or _CODE.search(text))
    if not amounts or not has_date_or_code or _NON_ITEM.search(text):
        return None
    amount_value, _ = amounts[-1]
    rate_value = amounts[-2][0] if len(amounts) >= 2 else None
    first_money = MONEY_TOKEN.search(text)
    head = text[: first_money.start()] if first_money else text
    qty_match = re.search(r"(\d{1,3})\s*[^\w,.]*\s*$", head)
    quantity = int(qty_match.group(1)) if qty_match else None
    if qty_match:
        head = head[: qty_match.start()]
    description = _clean_description(head)
    if not description:
        return None
    dates = parse_dates(text)
    period = None
    if dates:
        period = _value(line, ServicePeriod(start=min(dates), end=max(dates)))
    codes = tuple(_value(line, f"CPT {c}") for c in _CODE.findall(text))
    return LineItem(
        line_number=number,
        description=_value(line, description),
        amount=_value(line, amount_value),
        unit_rate=_value(line, rate_value) if rate_value is not None else None,
        quantity=_value(line, quantity) if quantity is not None else None,
        service_period=period,
        explicit_codes=codes,
    )


def _labelled_money(lines: Sequence[SourceLine], pattern: str) -> Extracted[Decimal] | None:
    regex = re.compile(pattern, re.IGNORECASE)
    for line in lines:
        if match := regex.search(line.text):
            tokens = money_tokens(line.text[match.end() :])
            if tokens:
                return _value(line, tokens[0][0])
    return None


def _labelled_date(lines: Sequence[SourceLine], pattern: str) -> Extracted[date] | None:
    if found := _find_label(lines, pattern):
        line, raw = found
        if dates := parse_dates(raw):
            return _value(line, dates[0])
    return None


def _person_name(found: tuple[SourceLine, str] | None) -> Extracted[str] | None:
    if not found:
        return None
    line, raw = found
    name = " ".join(_NAME_CLEAN.sub(" ", raw).split()[:4]).title()
    return _value(line, name) if name else None


def parse_billing(lines: Sequence[SourceLine], *, is_estimate: bool) -> BillingDocument:
    items: list[LineItem] = []
    consumed: set[int] = set()
    for index, line in enumerate(lines):
        if item := _parse_line_item(line, len(items) + 1):
            items.append(item)
            consumed.add(index)
    provider = next(
        (ln for ln in lines if _PROVIDER.search(ln.text) and not _BANNER.search(ln.text)), None
    )
    status = _find_label(lines, _LABELS["payment_status"])
    number = _find_label(lines, _LABELS["document_number"])
    diagnosis = _find_label(lines, _LABELS["stated_diagnosis"])
    label_res = [re.compile(p, re.IGNORECASE) for p in (*_LABELS.values(), *_MONEY_LABELS.values())]
    annotations = tuple(
        _value(line, line.text)
        for index, line in enumerate(lines)
        if index not in consumed
        and line is not provider
        and not _BANNER.search(line.text)
        and not _BOILERPLATE.search(line.text.strip(" .,;:"))
        and not any(r.search(line.text) for r in label_res)
        and len(normalise(line.text)) > 6
    )
    return BillingDocument(
        is_estimate=is_estimate,
        patient_name=_person_name(_find_label(lines, _LABELS["patient_name"])),
        provider_name=_value(provider, provider.text.strip(" ,.;:")) if provider else None,
        document_number=_value(*number) if number else None,
        document_date=_labelled_date(lines, _LABELS["document_date"]),
        stated_diagnosis=_value(diagnosis[0], diagnosis[1]) if diagnosis else None,
        line_items=tuple(items),
        total=_labelled_money(lines, _MONEY_LABELS["total"]),
        amount_paid=_labelled_money(lines, _MONEY_LABELS["amount_paid"]),
        balance_due=_labelled_money(lines, _MONEY_LABELS["balance_due"]),
        payment_status=_value(status[0], status[1].upper()) if status else None,
        annotations=annotations,
    )


def _section(lines: Sequence[SourceLine], header: str, stop: Sequence[str]) -> list[SourceLine]:
    start = next(
        (i for i, ln in enumerate(lines) if re.match(rf"\s*{header}\s*:?\s*$", ln.text, re.I)), None
    )
    if start is None:
        return []
    out = []
    for line in lines[start + 1 :]:
        if any(re.match(rf"\s*{s}\b", line.text, re.I) for s in stop):
            break
        out.append(line)
    return out


_SECTIONS = ("clinical history", "findings", "impression", "reported by", "this synthetic")


def parse_radiology(lines: Sequence[SourceLine]) -> RadiologyReport:
    history = _section(lines, "clinical history", _SECTIONS)
    findings = _section(lines, "findings", _SECTIONS)
    impression = _section(lines, "impression", _SECTIONS)
    study = _find_label(lines, _LABELS["study"])
    laterality = None
    for line in (*([study[0]] if study else []), *findings, *impression):
        if match := re.search(r"\b(left|right|bilateral)\b", line.text, re.IGNORECASE):
            laterality = _value(line, match.group(1).lower())
            break
    return RadiologyReport(
        patient_name=_person_name(_find_label(lines, _LABELS["patient_name"])),
        study=_value(study[0], study[1]) if study else None,
        exam_date=_labelled_date(lines, _LABELS["document_date"]),
        clinical_history=(
            _value(history[0], " ".join(ln.text for ln in history)) if history else None
        ),
        findings=tuple(_value(ln, ln.text) for ln in findings),
        impression=tuple(_value(ln, ln.text) for ln in impression),
        laterality=laterality,
    )


_INTENTS: dict[UserIntent, str] = {
    UserIntent.DETERMINE_PAYMENT_ORDER: r"pays? first|which (plan|insurer)|primary|payment order",
    UserIntent.ESTIMATE_OUT_OF_POCKET: r"out of (our|my) (own )?pocket|how much will (we|i)",
    UserIntent.GENERATE_PREAUTH_LETTERS: r"pre-?auth|prior authori[sz]ation",
    UserIntent.CLAIM_REIMBURSEMENT: r"\bbills?\b|reimburse|invoice",
}
_PLAN = re.compile(r"\b(Insurer\s*\d+)\s*\((Plan\s+[A-Z])\)", re.IGNORECASE)
_CONDITIONS = r"\b(knee|surgery|physical therapy|physiotherapy|back pain|operated)\b"
_NOT_NAMES = {"Hi", "Hello", "Can", "How", "Also", "Please", "We", "I", "Plan", "DuCO-Agent"}


def parse_user_query(lines: Sequence[SourceLine]) -> UserQuery:
    text = " ".join(line.text for line in lines)
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", text) if s.strip()]
    source = lines[0] if lines else None

    def sentence_value(value, sentence: str) -> Extracted:
        evidence = source.evidence().model_copy(update={"text": sentence[:500]})
        return Extracted(
            value=value,
            evidence=(evidence,),
            confidence=0.8,
            provenance=Provenance.INFERRED,
            review_status=ReviewStatus.NOT_REQUIRED,
        )

    intents, people, plans, conditions = [], [], [], []
    seen: set[str] = set()
    for sentence in sentences:
        for intent, pattern in _INTENTS.items():
            if intent.value not in seen and re.search(pattern, sentence, re.IGNORECASE):
                seen.add(intent.value)
                intents.append(sentence_value(intent, sentence))
        for match in _PLAN.finditer(sentence):
            label = f"{' '.join(match.group(1).split())} ({match.group(2).title()})"
            if label not in seen:
                seen.add(label)
                plans.append(sentence_value(label, sentence))
        for word in re.findall(r"(?<![\w-])[A-Z][a-z]{2,}\b", sentence):
            is_name = word not in _NOT_NAMES and word not in seen
            if is_name and not re.match(rf"^{word}\b", sentence):  # skip sentence-initial words
                seen.add(word)
                people.append(sentence_value(word, sentence))
        for match in re.finditer(_CONDITIONS, sentence, re.IGNORECASE):
            term = match.group(1).lower()
            if term not in seen:
                seen.add(term)
                conditions.append(sentence_value(term, sentence))
    return UserQuery(
        text=text,
        intents=tuple(intents),
        mentioned_people=tuple(people),
        mentioned_plans=tuple(plans),
        mentioned_conditions=tuple(conditions),
    )
