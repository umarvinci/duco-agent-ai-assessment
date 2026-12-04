"""Shared fixtures. No test in the default suite makes network or paid model calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from duco_agent.config.settings import Settings
from duco_agent.extraction.intake import IntakeService
from duco_agent.extraction.ocr import TesseractOcr

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = ROOT / "fixtures" / "expected"


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def intake(settings: Settings) -> IntakeService:
    return IntakeService(settings, TesseractOcr())


@pytest.fixture(scope="session")
def expected_intake() -> dict:
    return json.loads((EXPECTED / "intake_expected.json").read_text())
