"""Intake agent: extract each uploaded document, re-extracting on validation feedback."""

from __future__ import annotations

import time
from dataclasses import asdict
from typing import TYPE_CHECKING

from duco_agent.agents.common import corrections_for, produced, remaining_corrections
from duco_agent.extraction.files import FileValidationError, UploadedFile
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import AgentState, Node, Stage
from duco_agent.schemas.documents import UserIntent, UserQuery

if TYPE_CHECKING:
    from duco_agent.orchestration.deps import AgentDeps

DEFAULT_INTENTS = list(UserIntent)


def intake_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    redo = {d for c in corrections_for(state, Node.INTAKE) for d in c.document_ids}
    existing = state.get("extractions", {})
    usage_start = len(deps.intake.model_usage)
    extractions, rejected, trace = {}, {}, []
    for ref in state.get("documents", []):
        if ref.document_id in existing and ref.document_id not in redo:
            continue
        extended = ref.document_id in redo
        started = time.perf_counter()
        try:
            ex = deps.intake.process(
                UploadedFile(ref.filename, ref.path.read_bytes()),
                ref.document_id,
                extended=extended,
            )
        except FileValidationError as exc:
            rejected[ref.document_id] = str(exc)[:200]
            trace.append(
                event(
                    run_id,
                    Node.INTAKE,
                    EventKind.TOOL,
                    f"{ref.document_id} rejected",
                    outcome="error",
                    started=started,
                )
            )
            continue
        extractions[ref.document_id] = ex
        trace.append(
            event(
                run_id,
                Node.INTAKE,
                EventKind.TOOL,
                f"{ref.document_id}: {ex.document_type.value} via {ex.primary_method.value}",
                outcome="review" if ex.review_required else "ok",
                started=started,
                document_id=ref.document_id,
                strategies=[a.strategy for a in ex.attempts],
                extended=extended,
                confidence=round(ex.confidence, 3),
                findings=[f.code.value for f in ex.findings],
            )
        )
    merged = {**existing, **extractions}
    intents: list[UserIntent] = []
    for ex in merged.values():
        if isinstance(ex.content, UserQuery):
            intents += [i.value for i in ex.content.intents if i.value not in intents]
    if not intents:
        intents = DEFAULT_INTENTS
        trace.append(
            event(
                run_id, Node.INTAKE, EventKind.AGENT, "no user query found: using default intents"
            )
        )
    usage = [asdict(u) for u in deps.intake.model_usage[usage_start:]]
    return {
        "extractions": extractions,
        "rejected_documents": rejected,
        "intents": intents,
        "stage_status": produced(state, Stage.INTAKE),
        "corrections": remaining_corrections(state, Node.INTAKE),
        "attempts": {Node.INTAKE: 1},
        "model_calls": usage,
        "trace": trace,
    }
