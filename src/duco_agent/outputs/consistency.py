"""Cross-modal consistency checks: every artefact must agree with the canonical case.

Reads the generated files back from disk (PDF text via PyMuPDF, the Sankey page, the
summary and the transcript) and compares them with ``CaseResult``, so a mismatch caused by
any rendering path is caught before outputs are released. Returns problems; never fixes.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

import pymupdf

from duco_agent.domain.money import format_inr
from duco_agent.outputs.audio import spoken_inr
from duco_agent.outputs.letters import build_letter_contents
from duco_agent.outputs.sankey import SankeyReconciliationError, reconcile, scenario_flows
from duco_agent.outputs.summary import PROVISIONAL_BANNER, inr
from duco_agent.schemas.case import Artifact, CaseResult

# Claims no output may make: approval decisions and invented laterality (A-013).
BANNED = (
    re.compile(r"\b(is|has been|was|were|are) (pre-?)?approved\b", re.IGNORECASE),
    re.compile(r"\bapproval is guaranteed\b|\bguaranteed (approval|payment)\b", re.IGNORECASE),
    re.compile(r"\b(left|right|bilateral) knee\b", re.IGNORECASE),
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _pdf_text(path: Any) -> str:
    with pymupdf.open(path) as doc:
        return _norm(" ".join(page.get_text() for page in doc))


def _banned(name: str, text: str, source_text: str) -> list[str]:
    out = []
    for pattern in BANNED:
        match = pattern.search(text)
        if match and not pattern.search(source_text):
            out.append(f"{name}: contains unsupported claim '{match.group(0)}'")
    return out


def check_outputs(
    case: CaseResult,
    artifacts: Sequence[Artifact],
    audio: Mapping[str, Any] | None = None,
    *,
    source_text: str = "",
) -> list[str]:
    """Return every disagreement between the artefacts on disk and the case result.

    ``source_text`` is the concatenated document text; a banned phrase that appears in the
    source documents themselves (e.g. a stated laterality) is not an invention.
    """
    problems: list[str] = []
    by_name = {a.name: a for a in artifacts}
    for art in artifacts:
        if not art.path.exists():
            problems.append(f"{art.name}: file missing")
            continue
        if hashlib.sha256(art.path.read_bytes()).hexdigest() != art.sha256:
            problems.append(f"{art.name}: content changed after generation (sha256 mismatch)")

    selected = case.selected
    # Summary: headline numbers and the provisional banner.
    summary = by_name.get("summary.md")
    if summary is None:
        problems.append("summary.md missing")
    elif summary.path.exists():
        text = _norm(summary.path.read_text(encoding="utf-8"))
        for label, amount in (
            ("total expenses", selected.billed),
            ("patient out-of-pocket", selected.patient_total),
        ):
            if inr(amount) not in text:
                problems.append(f"summary.md: {label} {inr(amount)} not shown")
        if case.provisional and PROVISIONAL_BANNER not in text:
            problems.append("summary.md: provisional banner missing")
        if not case.provisional and PROVISIONAL_BANNER in text:
            problems.append("summary.md: provisional banner shown for a final result")
        problems += _banned("summary.md", text, source_text)

    # Letters: each expected letter exists and prints every figure of its content model.
    for content in build_letter_contents(case):
        art = by_name.get(f"{content.letter_id}.pdf")
        if art is None:
            continue  # letters are produced only for the requested intents
        if not art.path.exists():
            continue
        text = _pdf_text(art.path)
        for label, amount in content.amounts.items():
            if inr(amount) not in text:
                problems.append(f"{art.name}: amount '{label}' {inr(amount)} missing from PDF")
        if "DRAFT" not in text:
            problems.append(f"{art.name}: draft label missing")
        problems += _banned(art.name, text, source_text)

    # Sankey: flows reconcile in Decimal to the billed amount and the page exists.
    try:
        reconcile(scenario_flows(case, selected), selected.billed)
        for result in selected.claims:
            reconcile(scenario_flows(case, selected, result.claim.claim_id), result.billed)
    except SankeyReconciliationError as exc:
        problems.append(f"sankey: {exc}")
    sankey = by_name.get("sankey.html")
    if sankey is None:
        problems.append("sankey.html missing")
    elif sankey.path.exists():
        page = sankey.path.read_text(encoding="utf-8")
        for flow in scenario_flows(case, selected):
            if format_inr(flow.amount, paise=True) not in page:
                problems.append(f"sankey.html: flow {flow.source} -> {flow.target} not in table")

    # Transcript: spoken headline figures match the case.
    transcript = by_name.get("transcript.txt")
    if transcript is None:
        problems.append("transcript.txt missing")
    elif transcript.path.exists():
        text = _norm(transcript.path.read_text(encoding="utf-8"))
        for label, amount in (
            ("total expenses", selected.billed),
            ("family share", selected.patient_total),
        ):
            if spoken_inr(amount) not in text:
                problems.append(f"transcript: {label} '{spoken_inr(amount)}' not spoken")
        problems += _banned("transcript", text, source_text)

    if audio and audio.get("status") == "generated" and "briefing.wav" not in by_name:
        problems.append("audio reported generated but briefing.wav is not an artefact")
    return problems


__all__ = ["BANNED", "check_outputs"]
