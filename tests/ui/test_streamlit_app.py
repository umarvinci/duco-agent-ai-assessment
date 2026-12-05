"""Dashboard smoke test with Streamlit's AppTest (offline; silent speech provider)."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app" / "streamlit_app.py"


class SilentTts:
    name = "silent-test"

    def synthesize(self, text: str, out_path: Path) -> None:
        import wave

        with wave.open(str(out_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(b"\x00\x00" * 8000 * 2)


@pytest.fixture
def app(tmp_path, monkeypatch) -> AppTest:
    monkeypatch.setenv("DUCO_RUNS_ROOT", str(tmp_path / "runs"))
    monkeypatch.setattr(
        "duco_agent.orchestration.runner.default_providers", lambda settings: [SilentTts()]
    )
    at = AppTest.from_file(str(APP), default_timeout=180)
    at.run()
    return at


def text_of(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [m.value for m in at.caption]
    parts += [f"{m.label} {m.value}" for m in at.metric]
    return "\n".join(str(p) for p in parts)


def test_landing_page_renders_without_errors(app: AppTest) -> None:
    assert not app.exception
    assert "synthetic reference case" in text_of(app)
    assert "OFFLINE" in text_of(app)


def test_reference_case_runs_and_shows_reconciled_results(app: AppTest) -> None:
    app.button[0].click().run()  # "Run reference case" (standard scenario)
    assert not app.exception
    text = text_of(app)
    assert "INR 26,500" in text  # recommended household out-of-pocket (golden)
    assert "INR 4,80,000" in text  # total expenses
    assert "Completed - provisional" in text
    labels = [t.label for t in app.tabs]
    assert labels[0] == "Overview" and "Agent timeline" in labels


def test_paused_run_can_be_approved_from_the_review_tab(app: AppTest) -> None:
    app.selectbox[0].select("missing-evidence").run()
    app.button[0].click().run()
    assert not app.exception
    assert "Waiting for a reviewer" in text_of(app)
    app.text_input[0].input("qa reviewer").run()
    approve = next(b for b in app.button if b.label == "Approve and continue")
    approve.click().run()
    assert not app.exception
    # The clinical stage then raises its own blocking evidence check: still waiting.
    assert "Waiting for a reviewer" in text_of(app)
