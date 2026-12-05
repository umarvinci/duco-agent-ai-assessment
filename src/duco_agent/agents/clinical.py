"""Clinical coding agent: validate printed codes, propose candidates, build claims."""

from __future__ import annotations

from typing import TYPE_CHECKING

from duco_agent.agents.common import produced, remaining_corrections
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import AgentState, Node, Stage
from duco_agent.schemas.documents import BillingDocument, DocumentExtraction
from duco_agent.tools.claims import ClaimBuildError, build_claims

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps


def _deduplicated(extractions: list[DocumentExtraction]) -> list[DocumentExtraction]:
    """The same bill uploaded twice (same bytes or document number) is used once."""
    seen: set[str] = set()
    out = []
    for ex in extractions:
        keys = {ex.metadata.sha256}
        if isinstance(ex.content, BillingDocument) and ex.content.document_number:
            keys.add(ex.content.document_number.value)
        if keys & seen:
            continue
        seen |= keys
        out.append(ex)
    return out


def clinical_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    extractions = _deduplicated(
        [e for _, e in sorted(state.get("extractions", {}).items()) if e.content is not None]
    )
    coding = deps.coder.code_case(extractions)
    claims, error = [], ""
    try:
        claims = list(build_claims(extractions, coding))
    except ClaimBuildError as exc:
        error = str(exc)
    trace = [
        event(
            run_id,
            Node.CLINICAL,
            EventKind.TOOL,
            f"{len(coding.candidates)} code candidate(s), {len(claims)} claim(s)",
            outcome="error" if error else "ok",
            reference=coding.reference_version,
            inferred=[c.code for c in coding.candidates if c.provenance.value == "inferred"],
            findings=[f.code.value for f in coding.findings],
        )
    ]
    return {
        "coding": coding,
        "claims": claims,
        "clinical_error": error,
        "stage_status": produced(state, Stage.CLINICAL),
        "corrections": remaining_corrections(state, Node.CLINICAL),
        "attempts": {Node.CLINICAL: 1},
        "trace": trace,
    }
