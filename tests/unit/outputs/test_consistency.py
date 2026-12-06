"""The cross-modal checker must catch each kind of disagreement with the case."""

from __future__ import annotations

from pathlib import Path

import pytest
from case_helpers import reference_case

from duco_agent.agents.outputs import write_case_json
from duco_agent.outputs.audio import build_transcript
from duco_agent.outputs.consistency import check_outputs
from duco_agent.outputs.files import file_artifact
from duco_agent.outputs.letters import render_letters
from duco_agent.outputs.sankey import write_sankey_html
from duco_agent.outputs.summary import render_summary_markdown


def render(case, out: Path) -> list:
    out.mkdir(parents=True, exist_ok=True)
    arts = [write_case_json(case, out)]
    (out / "summary.md").write_text(render_summary_markdown(case))
    arts.append(file_artifact(out / "summary.md", "md", ""))
    arts += render_letters(case, out)
    arts += write_sankey_html(case, out)
    (out / "transcript.txt").write_text(build_transcript(case))
    arts.append(file_artifact(out / "transcript.txt", "txt", ""))
    return arts


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    case = reference_case()
    return case, render(case, tmp_path_factory.mktemp("out"))


def rewrite(art, old: str, new: str):
    """Change a file and re-describe it, so only the content check can catch it."""
    text = art.path.read_text()
    assert old in text
    art.path.write_text(text.replace(old, new))
    return file_artifact(art.path, art.kind, art.description)


def test_consistent_outputs_pass(rendered) -> None:
    case, arts = rendered
    assert check_outputs(case, arts) == []


def test_file_changed_after_generation_is_detected(rendered, tmp_path) -> None:
    case = reference_case()
    arts = render(case, tmp_path)
    summary = next(a for a in arts if a.name == "summary.md")
    summary.path.write_text(summary.path.read_text() + "\nedited")
    assert any("sha256 mismatch" in p for p in check_outputs(case, arts))


def test_wrong_headline_amount_in_summary_is_detected(tmp_path) -> None:
    case = reference_case()
    arts = render(case, tmp_path)
    arts = [rewrite(a, "26,500", "16,500") if a.name == "summary.md" else a for a in arts]
    problems = check_outputs(case, arts)
    assert any("summary.md: patient out-of-pocket" in p for p in problems)


def test_invented_laterality_or_approval_is_detected(tmp_path) -> None:
    case = reference_case()
    arts = render(case, tmp_path)
    arts = [
        rewrite(a, "Your family", "The left knee claim is approved. Your family")
        if a.name == "transcript.txt"
        else a
        for a in arts
    ]
    problems = check_outputs(case, arts)
    assert any("left knee" in p for p in problems)
    assert any("is approved" in p for p in problems)
    # A phrase present in the source documents is not an invention.
    assert not any("left knee" in p for p in check_outputs(case, arts, source_text="Left knee MRI"))


def test_sankey_and_missing_artefacts_are_detected(tmp_path) -> None:
    case = reference_case()
    arts = render(case, tmp_path)
    sankey = next(a for a in arts if a.name == "sankey.html")
    flows_changed = rewrite(sankey, "INR 16,000.00", "INR 61,000.00")
    arts = [flows_changed if a.name == "sankey.html" else a for a in arts]
    assert any(p.startswith("sankey.html: flow") for p in check_outputs(case, arts))
    only_case = [a for a in arts if a.name == "case.json"]
    problems = check_outputs(case, only_case, {"status": "generated"})
    assert {"summary.md missing", "sankey.html missing", "transcript.txt missing"} <= set(problems)
    assert any("briefing.wav" in p for p in problems)


def test_letter_amount_missing_from_pdf_is_detected(tmp_path, monkeypatch) -> None:
    case = reference_case()
    arts = render(case, tmp_path)
    monkeypatch.setattr(
        "duco_agent.outputs.consistency._pdf_text", lambda path: "DRAFT letter without figures"
    )
    problems = check_outputs(case, arts)
    assert any(".pdf: amount" in p for p in problems)
