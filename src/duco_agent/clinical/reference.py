"""Versioned clinical reference dataset (small, synthetic-scenario subset).

Assumptions: A-012 (CPT as mock insurer billing identifiers), A-013 (WHO ICD-10 2019).
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from duco_agent.extraction.text import normalise

DEFAULT_DATASET = (
    Path(__file__).resolve().parents[3] / "fixtures/clinical_codes/clinical_codes_v1.json"
)


class CodeSystem(StrEnum):
    ICD10 = "ICD-10"
    CPT = "CPT"


class SystemInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    name: str
    version: str
    source: str
    verified_on: str | None
    verification: str
    note: str


class ReferenceCode(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    system: CodeSystem
    code: str
    title: str
    kind: Literal["diagnosis", "procedure"]
    concepts: tuple[str, ...]
    match_terms: tuple[str, ...]
    requires_documentation: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    supported_by_concepts: tuple[str, ...] = ()
    timed_unit_minutes: int | None = None
    notes: str | None = None


class ReferenceDataset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    dataset_id: str
    version: str
    released: str
    purpose: str
    systems: dict[CodeSystem, SystemInfo]
    codes: tuple[ReferenceCode, ...] = Field(min_length=1)

    @property
    def label(self) -> str:
        return f"{self.dataset_id}@{self.version}"

    def lookup(self, system: CodeSystem, code: str) -> ReferenceCode | None:
        wanted = code.strip().upper()
        return next((c for c in self.codes if c.system is system and c.code == wanted), None)

    def search(
        self, text: str, *, system: CodeSystem | None = None, min_score: float = 0.75
    ) -> list[tuple[ReferenceCode, float]]:
        """Rank codes whose match terms appear in `text` (phrase match beats word overlap)."""
        words = set(normalise(text).split())
        phrase = f" {normalise(text)} "
        scored = []
        for code in self.codes:
            if system is not None and code.system is not system:
                continue
            best = 0.0
            for term in code.match_terms:
                term_norm = normalise(term)
                term_words = set(term_norm.split())
                if f" {term_norm} " in phrase:
                    score = 1.0
                else:
                    score = 0.9 * len(term_words & words) / len(term_words)
                best = max(best, score)
            if best >= min_score:
                scored.append((code, round(best, 3)))
        return sorted(scored, key=lambda cs: (-cs[1], cs[0].code))


@cache
def load_reference(path: Path = DEFAULT_DATASET) -> ReferenceDataset:
    return ReferenceDataset.model_validate(json.loads(path.read_text(encoding="utf-8")))
