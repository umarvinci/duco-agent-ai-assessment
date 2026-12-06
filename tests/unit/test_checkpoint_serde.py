"""Checkpointed state must reload as the same typed objects (no silent dict fallback)."""

from __future__ import annotations

import warnings
from pathlib import Path

from case_helpers import reference_case, reference_extractions

from duco_agent.extraction.files import UploadedFile
from duco_agent.orchestration.state import Correction, Node, ReviewDecision, Stage
from duco_agent.persistence.checkpoint import project_types, serializer
from duco_agent.schemas.documents import UserQuery

ROOT = Path(__file__).resolve().parents[2]


def roundtrip(value):
    serde = serializer()
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a blocked type would only warn and return a dict
        return serde.loads_typed(serde.dumps_typed(value))


def test_extractions_including_generic_fields_roundtrip(intake) -> None:
    extractions = reference_extractions()
    data = (ROOT / "fixtures" / "inputs" / "user_query.txt").read_bytes()
    query = intake.process(UploadedFile("q.txt", data), "q").content
    assert query.intents  # Extracted[UserIntent] values are present
    loaded = roundtrip({"extractions": extractions, "query": query})
    assert loaded["extractions"] == extractions
    assert all(type(a) is type(b) for a, b in zip(loaded["extractions"], extractions, strict=True))
    assert isinstance(loaded["query"], UserQuery) and loaded["query"] == query


def test_case_and_control_objects_roundtrip() -> None:
    case = reference_case()
    control = [
        Correction(target=Node.COB, stage=Stage.COB, reason="r", action="recompute"),
        ReviewDecision(action="approve", reviewer="qa"),
    ]
    loaded = roundtrip({"case": case, "control": control})
    assert loaded["case"] == case
    assert loaded["control"] == control


def test_allowlist_contains_generic_parametrisations() -> None:
    names = {qualname for _module, qualname in project_types()}
    assert "Extracted[UserIntent]" in names and "Extracted[Decimal]" in names
