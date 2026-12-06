"""End-to-end offline demo: four reference documents in, validated artefacts out.

Runs the real graph with real local engines (Tesseract OCR, local speech) and mock
insurer APIs, then reads every artefact back from disk. Simulated (rule-based routing and
planning); no paid model is called.
"""

from __future__ import annotations

import os
import re
import shutil
import wave
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from duco_agent.config.settings import Settings
from duco_agent.demo import SCENARIOS, scenario_config, scenario_inputs, scenario_runner
from duco_agent.outputs.audio import spoken_inr
from duco_agent.outputs.consistency import check_outputs
from duco_agent.outputs.letters import DRAFT_LABEL
from duco_agent.schemas.case import WorkflowStatus

pytestmark = pytest.mark.e2e
HAS_TTS = any(shutil.which(e) for e in ("say", "espeak-ng", "espeak"))
REQUIRE_TTS = os.environ.get("DUCO_REQUIRE_TTS") == "1"


@pytest.fixture(scope="module")
def outcome(tmp_path_factory):
    if not HAS_TTS and not REQUIRE_TTS:
        pytest.skip("no local speech engine; set DUCO_REQUIRE_TTS=1 to require it")
    root = tmp_path_factory.mktemp("e2e")
    scenario = SCENARIOS["standard"]
    runner = scenario_runner(Settings(), scenario, runs_root=root)
    return runner.start(scenario_inputs(scenario), scenario_config(scenario), run_id="e2e")


def pdf_text(path: Path) -> str:
    with pymupdf.open(path) as doc:
        return re.sub(r"\s+", " ", " ".join(p.get_text() for p in doc))


def test_run_completes_with_reconciled_golden_totals(outcome) -> None:
    case = outcome.case
    assert outcome.status is WorkflowStatus.COMPLETED_PROVISIONAL
    best, base = case.optimization.best, case.optimization.baseline
    assert best.billed == Decimal("480000.00")
    assert best.patient_total == Decimal("26500.00")
    assert base.patient_total == Decimal("29600.00")
    for scenario in (base, best):
        paid = sum((scenario.paid_by(p) for p in case.policies), Decimal(0))
        assert paid + scenario.patient_total == scenario.billed  # conservation
    assert check_outputs(case, outcome.artifacts, outcome.values["audio"]) == []


def test_letters_are_insurer_specific_drafts(outcome) -> None:
    arts = {a.name: a for a in outcome.artifacts}
    letters = sorted(n for n in arts if n.endswith(".pdf"))
    assert len(letters) == 4
    for name in letters:
        text = pdf_text(arts[name].path)
        insurer = "Insurer1" if "insurer1" in name else "Insurer2"
        own = "SYN-INS1-PLAN-A-0001" if insurer == "Insurer1" else "SYN-INS2-PLAN-B-0001"
        assert own in text and insurer in text
        assert DRAFT_LABEL.split(" - ")[0] in text
        assert not re.search(r"\b(left|right) knee\b", text, re.IGNORECASE)
        assert not re.search(r"\b(is|has been) approved\b", text, re.IGNORECASE)

    def letter(prefix: str) -> str:
        (name,) = [n for n in letters if n.startswith(prefix)]  # ids vary with file names
        return pdf_text(arts[name].path)

    preauth = letter("preauth_insurer2_")
    assert "29888" in preauth and "29881" in preauth  # procedures from the estimate
    reimb = letter("reimbursement_insurer2_")
    assert "INR 30,000" in reimb and "INR 16,000" in reimb  # billed, Plan B primary share


def test_sankey_page_is_self_contained_and_reconciled(outcome) -> None:
    page = next(a for a in outcome.artifacts if a.name == "sankey.html").path.read_text()
    assert "Plotly" in page and "<script src=" not in page  # works offline
    assert "INR 4,80,000.00" in page and "INR 26,500.00" in page
    assert "Text alternative" in page


def test_audio_briefing_is_a_playable_wav_with_matching_transcript(outcome) -> None:
    audio = outcome.values["audio"]
    assert audio["status"] == "generated", audio["error"]
    wav = next(a for a in outcome.artifacts if a.name == "briefing.wav").path
    with wave.open(str(wav), "rb") as w:
        seconds = w.getnframes() / w.getframerate()
    assert 20 < seconds < 300
    transcript = next(a for a in outcome.artifacts if a.name == "transcript.txt").path
    text = transcript.read_text()
    assert spoken_inr(Decimal("26500.00")) in text
    assert spoken_inr(Decimal("480000.00")) in text


def test_run_records_trace_and_metrics(outcome) -> None:
    names = {a.name for a in outcome.artifacts}
    assert {"trace.json", "metrics.json", "case.json", "summary.md"} <= names
    summary = next(a for a in outcome.artifacts if a.name == "summary.md").path.read_text()
    assert "INR 26,500" in summary and "INR 3,100" in summary
