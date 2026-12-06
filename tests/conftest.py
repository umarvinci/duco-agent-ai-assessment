"""Shared fixtures. No test in the default suite makes network or paid model calls."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from duco_agent.config.settings import Settings
from duco_agent.extraction.intake import IntakeService
from duco_agent.extraction.ocr import TesseractOcr

# Isolate the suite from local credentials: never read the developer's .env and never
# inherit LIVE settings from the shell, so no test can make a paid call by accident.
os.environ["DUCO_ENV_FILE"] = os.devnull
for _name in (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "DUCO_MODE",
    "DUCO_ALLOW_EXTERNAL_TRANSMISSION",
    "DUCO_VISION_MODEL",
    "DUCO_REASONING_MODEL",
    "DUCO_TTS_MODEL",
):
    os.environ.pop(_name, None)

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
