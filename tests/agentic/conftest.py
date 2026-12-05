"""Fixtures for running the real agent graph offline on the reference inputs.

Simulated, not live: rule-based routing/planning, local Tesseract OCR, in-process mock
insurers and a silent WAV writer in place of speech synthesis (kept fast and portable).
"""

from __future__ import annotations

import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from duco_agent.config.settings import Settings
from duco_agent.orchestration.runner import CaseRunner, RunOutcome, build_deps
from duco_agent.orchestration.state import RunConfig

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ROOT / "fixtures" / "inputs"


class SilentTts:
    """Writes three seconds of silence: a valid WAV without a speech engine."""

    name = "silent-test"

    def synthesize(self, text: str, out_path: Path) -> None:
        with wave.open(str(out_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(b"\x00\x00" * 8000 * 3)


def reference_files(*, without: str | None = None) -> list[Path]:
    return [p for p in sorted(INPUTS.iterdir()) if without is None or without not in p.name]


RunnerFactory = Callable[..., CaseRunner]


@pytest.fixture
def make_runner(tmp_path: Path) -> RunnerFactory:
    def factory(settings: Settings | None = None, **overrides: Any) -> CaseRunner:
        cfg = settings or Settings()
        root = tmp_path / "runs"
        overrides.setdefault("tts", [SilentTts()])

        def deps(config: RunConfig, run_id: str):
            return build_deps(
                cfg, config, run_id=run_id, runs_root=root, sleep=lambda _s: None, **overrides
            )

        return CaseRunner(cfg, runs_root=root, deps_factory=deps)

    return factory


def nodes_visited(outcome: RunOutcome) -> list[str]:
    return [e.summary.split(":")[0][3:] for e in outcome.values["trace"] if e.kind == "route"]


def events(outcome: RunOutcome, kind: str, node: str | None = None) -> list:
    return [
        e for e in outcome.values["trace"] if e.kind == kind and (node is None or e.node == node)
    ]
