"""Output agent: renders every artefact from the validated ``CaseResult`` only.

No figure is computed here: the summary, letters, Sankey and audio all read the canonical
case assembled from validated stage results. Letters are produced only for what the user
asked for (pre-authorisation and/or reimbursement intents).
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from duco_agent.agents.common import produced, remaining_corrections
from duco_agent.observability.trace import EventKind, event
from duco_agent.orchestration.state import AgentState, Node, Stage
from duco_agent.outputs.audio import audio_artifacts, generate_audio
from duco_agent.outputs.files import file_artifact
from duco_agent.outputs.letters import render_letters
from duco_agent.outputs.sankey import write_sankey_html
from duco_agent.outputs.summary import render_summary_markdown
from duco_agent.schemas.case import Artifact, CaseResult, WorkflowStatus
from duco_agent.schemas.documents import UserIntent
from duco_agent.tools.case import assemble_case

if TYPE_CHECKING:
    from pathlib import Path

    from duco_agent.orchestration.deps import AgentDeps

LETTER_INTENTS = {
    "preauth": UserIntent.GENERATE_PREAUTH_LETTERS,
    "reimbursement": UserIntent.CLAIM_REIMBURSEMENT,
}


def build_case(state: AgentState, status: WorkflowStatus) -> CaseResult:
    issues = list(state.get("issues", {}).values())
    return assemble_case(
        run_id=state["run_id"],
        status=status,
        extractions=list(state.get("extractions", {}).values()),
        coding=state["coding"],
        claims=state.get("claims", []),
        snapshots=state.get("policies", {}),
        memberships=state.get("memberships", []),
        authorizations=state.get("authorizations", []),
        baseline=state["baseline"],
        optimization=state["optimization"],
        selected_mode=state["selected_mode"],
        issues=issues,
    )


def write_case_json(case: CaseResult, out_dir: Path) -> Artifact:
    path = out_dir / "case.json"
    path.write_text(case.model_dump_json(indent=2), encoding="utf-8")
    return file_artifact(path, "json", "Canonical structured case result (source of all outputs)")


def outputs_node(state: AgentState, deps: AgentDeps) -> dict:
    run_id = state["run_id"]
    started = time.perf_counter()
    out_dir = deps.run_dir(run_id) / "artifacts"
    out_dir.mkdir(parents=True, exist_ok=True)
    open_items = any(not i.resolved for i in state.get("issues", {}).values())
    status = WorkflowStatus.COMPLETED_PROVISIONAL if open_items else WorkflowStatus.COMPLETED
    case = build_case(state, status)

    artifacts: list[Artifact] = [write_case_json(case, out_dir)]
    summary_path = out_dir / "summary.md"
    summary_path.write_text(render_summary_markdown(case), encoding="utf-8")
    artifacts.append(file_artifact(summary_path, "md", "Financial summary"))

    intents = set(state.get("intents", []))
    for art in render_letters(case, out_dir):
        prefix = art.name.split("_", 1)[0]
        if LETTER_INTENTS.get(prefix) in intents:
            artifacts.append(art)
        else:
            art.path.unlink(missing_ok=True)  # not requested by the user
    artifacts += write_sankey_html(case, out_dir)
    audio = generate_audio(case, out_dir, deps.tts)
    artifacts += audio_artifacts(audio)
    audio_state = {
        "status": audio.status,
        "provider": audio.provider,
        "duration_seconds": audio.duration_seconds,
        "error": audio.error,
    }
    tamper = deps.hooks.get("outputs")  # test-only fault injection
    if tamper:
        tamper(out_dir, state.get("attempts", {}).get(Node.OUTPUTS, 0))
    trace = [
        event(
            run_id,
            Node.OUTPUTS,
            EventKind.AGENT,
            f"rendered {len(artifacts)} artefacts "
            f"({'provisional' if case.provisional else 'final'})",
            started=started,
            audio=audio.status,
            names=[a.name for a in artifacts],
        )
    ]
    return {
        "case": case,
        "artifacts": artifacts,
        "audio": audio_state,
        "stage_status": produced(state, Stage.OUTPUTS),
        "corrections": remaining_corrections(state, Node.OUTPUTS),
        "attempts": {Node.OUTPUTS: 1},
        "trace": trace,
    }


def metrics(state: AgentState) -> dict:
    trace = state.get("trace", [])
    kinds: dict[str, int] = {}
    for ev in trace:
        kinds[ev.kind.value] = kinds.get(ev.kind.value, 0) + 1
    started = state.get("started_at")
    return {
        "run_id": state.get("run_id"),
        "status": state.get("status").value if state.get("status") else None,
        "graph_steps": state.get("steps", 0),
        "node_attempts": dict(state.get("attempts", {})),
        "events_by_kind": kinds,
        "tool_calls": len(state.get("tool_calls", [])),
        "insurer_calls": len(state.get("insurer_calls", [])),
        "model_calls": len(state.get("model_calls", [])),
        "review_decisions": len(state.get("review_decisions", [])),
        "open_issues": sum(1 for i in state.get("issues", {}).values() if not i.resolved),
        "elapsed_seconds": round(time.time() - started, 3) if started else None,
    }


def write_run_records(state: AgentState, out_dir: Path) -> list[Artifact]:
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / "trace.json"
    trace_path.write_text(
        json.dumps([e.model_dump(mode="json") for e in state.get("trace", [])], indent=2),
        encoding="utf-8",
    )
    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(json.dumps(metrics(state), indent=2, default=str), encoding="utf-8")
    return [
        file_artifact(trace_path, "json", "Agent execution trace (routing, tools, retries)"),
        file_artifact(metrics_path, "json", "Run metrics"),
    ]
