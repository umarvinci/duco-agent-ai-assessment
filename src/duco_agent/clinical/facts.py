"""Detect documented clinical facts in extracted text. Only what the text states."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict

from duco_agent.schemas.documents import BillingDocument, DocumentExtraction, RadiologyReport
from duco_agent.schemas.evidence import EvidenceRef, Extracted, ExtractionMethod


class ClinicalFact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    concept: str  # e.g. "acl_tear"
    label: str
    patient_name: str | None
    qualifiers: dict[str, str]  # only qualifiers stated in the source
    evidence: tuple[EvidenceRef, ...]
    confidence: float


_ACL = re.compile(
    r"(?P<q>complete|partial|full[- ]thickness)?\s*(tear|rupture) of the "
    r"anterior cruciate ligament"
    r"|(?P<q2>complete|partial)?\s*(anterior cruciate ligament|\bacl\b)"
    r"\W+(\w+\W+){0,3}?(tear|rupture)",
    re.IGNORECASE,
)
_MENISCUS = re.compile(
    r"(tear of the (?P<c>medial|lateral) meniscus)"
    r"|((?P<c2>medial|lateral) meniscus\W+(\w+\W+){0,2}?tear)",
    re.IGNORECASE,
)
_BACK = re.compile(r"\b(?P<q>chronic|acute)?\s*(?P<r>low(?:er)?)?\s*back pain\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(no|without|negative for|intact)\b", re.IGNORECASE)


def _rule_evidence(source: Extracted[str]) -> tuple[EvidenceRef, ...]:
    base = source.evidence[0] if source.evidence else None
    if base is None:
        return ()
    return (base.model_copy(update={"method": ExtractionMethod.RULE}),)


def _facts_from_text(item: Extracted[str], patient: str | None) -> list[ClinicalFact]:
    text = item.value
    if _NEGATION.search(text):
        return []  # negated or "intact" statements are never turned into positive findings
    out = []
    if m := _ACL.search(text):
        quality = (m.group("q") or m.group("q2") or "").lower()
        out.append(
            ClinicalFact(
                concept="acl_tear",
                label="Anterior cruciate ligament tear",
                patient_name=patient,
                qualifiers={"extent": quality} if quality else {},
                evidence=_rule_evidence(item),
                confidence=item.confidence,
            )
        )
    if m := _MENISCUS.search(text):
        compartment = (m.group("c") or m.group("c2")).lower()
        out.append(
            ClinicalFact(
                concept="meniscus_tear",
                label=f"{compartment.title()} meniscus tear",
                patient_name=patient,
                qualifiers={"compartment": compartment},
                evidence=_rule_evidence(item),
                confidence=item.confidence,
            )
        )
    if m := _BACK.search(text):
        qualifiers = {}
        if m.group("q"):
            qualifiers["course"] = m.group("q").lower()
        if m.group("r"):
            qualifiers["region"] = "low back"
        out.append(
            ClinicalFact(
                concept="low_back_pain" if m.group("r") else "back_pain_unspecified",
                label="Low back pain" if m.group("r") else "Back pain (region not specified)",
                patient_name=patient,
                qualifiers=qualifiers,
                evidence=_rule_evidence(item),
                confidence=item.confidence,
            )
        )
    return out


def _merge(facts: list[ClinicalFact], fact: ClinicalFact) -> None:
    """Add a fact unless it repeats one already found.

    Repeats (the impression restating a finding) have compatible qualifiers, one set
    containing the other; the more specific statement is kept. Conflicting qualifiers,
    such as medial and lateral meniscus tears, are distinct findings.
    """
    new = fact.qualifiers.items()
    for i, existing in enumerate(facts):
        if existing.concept != fact.concept:
            continue
        old = existing.qualifiers.items()
        if new <= old:
            return
        if old <= new:
            facts[i] = fact
            return
    facts.append(fact)


def extract_facts(extraction: DocumentExtraction) -> list[ClinicalFact]:
    content = extraction.content
    facts: list[ClinicalFact] = []
    if isinstance(content, RadiologyReport):
        patient = content.patient_name.value if content.patient_name else None
        for item in (*content.impression, *content.findings):
            for fact in _facts_from_text(item, patient):
                _merge(facts, fact)
    elif isinstance(content, BillingDocument) and content.stated_diagnosis:
        patient = content.patient_name.value if content.patient_name else None
        facts.extend(_facts_from_text(content.stated_diagnosis, patient))
    return facts
