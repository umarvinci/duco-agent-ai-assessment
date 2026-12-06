"""Run, pause and resume cases: the single entry point used by the CLI, API and dashboard."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer, Command

from duco_agent.clinical.coding import ClinicalCodingService
from duco_agent.clinical.reference import load_reference
from duco_agent.config.settings import Settings
from duco_agent.extraction.intake import IntakeService
from duco_agent.extraction.ocr import TesseractOcr
from duco_agent.insurance.directory import directory_from_settings
from duco_agent.orchestration.deps import AgentDeps
from duco_agent.orchestration.graph import build_graph
from duco_agent.orchestration.routing import LLMRoutingPolicy, RulePolicy
from duco_agent.orchestration.state import DocumentRef, ReviewDecision, RunConfig
from duco_agent.outputs.audio import default_providers
from duco_agent.persistence.checkpoint import sqlite_checkpointer
from duco_agent.schemas.case import Artifact, CaseResult, WorkflowStatus
from duco_agent.tools.cob_tools import LLMPlanner, RulePlanner, cob_registry

DEFAULT_RUNS_ROOT = Path("outputs/runs")


def build_deps(
    settings: Settings,
    config: RunConfig,
    *,
    run_id: str,
    runs_root: Path = DEFAULT_RUNS_ROOT,
    sleep: Callable[[float], None] = time.sleep,
    **overrides: Any,
) -> AgentDeps:
    """Wire real services: OFFLINE uses rules and local engines; LIVE adds model choices."""
    vision = routing_model = None
    if settings.live:
        from duco_agent.providers.openai_provider import OpenAIVisionModel

        vision = OpenAIVisionModel(settings)
        reasoning = settings.model_copy(
            update={"vision_model": settings.reasoning_model or settings.vision_model}
        )
        routing_model = OpenAIVisionModel(reasoning)
    values: dict[str, Any] = {
        "settings": settings,
        "intake": IntakeService(settings, TesseractOcr(), vision),
        "coder": ClinicalCodingService(load_reference()),
        "insurers": directory_from_settings(
            settings, faults=config.faults, correlation_id=run_id, sleep=sleep
        ),
        "routing": LLMRoutingPolicy(routing_model) if routing_model else RulePolicy(),
        "planner": LLMPlanner(routing_model) if routing_model else RulePlanner(),
        "tools": cob_registry(),
        "tts": default_providers(settings),
        "runs_root": runs_root,
    }
    values.update(overrides)
    return AgentDeps(**values)


def document_id(filename: str, taken: set[str]) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", Path(filename).stem.lower()).strip("-") or "document"
    candidate, n = stem[:40], 2
    while candidate in taken:
        candidate, n = f"{stem[:36]}-{n}", n + 1
    taken.add(candidate)
    return candidate


@dataclass
class RunOutcome:
    run_id: str
    status: WorkflowStatus
    paused: bool
    review_request: dict | None
    case: CaseResult | None
    artifacts: list[Artifact]
    values: dict[str, Any] = field(repr=False)

    @property
    def run_dir(self) -> Path | None:
        return self.artifacts[0].path.parent.parent if self.artifacts else None


DepsFactory = Callable[[RunConfig, str], AgentDeps]


class CaseRunner:
    """Owns the compiled graphs and the checkpointer; one graph per run's dependencies."""

    def __init__(
        self,
        settings: Settings,
        *,
        runs_root: Path = DEFAULT_RUNS_ROOT,
        checkpointer: Checkpointer | None = None,
        deps_factory: DepsFactory | None = None,
    ) -> None:
        self.settings = settings
        self.runs_root = runs_root
        runs_root.mkdir(parents=True, exist_ok=True)
        self.checkpointer = checkpointer or sqlite_checkpointer(runs_root / "checkpoints.sqlite")
        self._factory = deps_factory or (
            lambda config, run_id: build_deps(settings, config, run_id=run_id, runs_root=runs_root)
        )
        self._graphs: dict[str, CompiledStateGraph] = {}

    def _graph(self, run_id: str, config: RunConfig) -> CompiledStateGraph:
        if run_id not in self._graphs:
            self._graphs[run_id] = build_graph(self._factory(config, run_id), self.checkpointer)
        return self._graphs[run_id]

    def _config(self, run_id: str) -> dict:
        return {
            "configurable": {"thread_id": run_id},
            "recursion_limit": self.settings.max_graph_steps * 2 + 20,
        }

    def start(
        self,
        files: Sequence[Path | tuple[str, bytes]],
        config: RunConfig | None = None,
        *,
        run_id: str | None = None,
    ) -> RunOutcome:
        config = config or RunConfig()
        run_id = run_id or f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        inputs = self.runs_root / run_id / "inputs"
        inputs.mkdir(parents=True, exist_ok=True)
        refs, taken = [], set()
        for item in files:
            name, data = (item.name, item.read_bytes()) if isinstance(item, Path) else item
            safe = Path(name).name
            path = inputs / safe
            path.write_bytes(data)
            refs.append(DocumentRef(document_id=document_id(safe, taken), filename=safe, path=path))
        graph = self._graph(run_id, config)
        initial = {"run_id": run_id, "config": config, "documents": refs}
        graph.invoke(initial, self._config(run_id))
        return self.outcome(run_id)

    def resume(self, run_id: str, decision: ReviewDecision) -> RunOutcome:
        values = self.values(run_id)
        graph = self._graph(run_id, values.get("config") or RunConfig())
        graph.invoke(Command(resume=decision.model_dump()), self._config(run_id))
        return self.outcome(run_id)

    def values(self, run_id: str) -> dict[str, Any]:
        snapshot = self._any_graph().get_state(self._config(run_id))
        return dict(snapshot.values)

    def _any_graph(self) -> CompiledStateGraph:
        if self._graphs:
            return next(iter(self._graphs.values()))
        return build_graph(self._factory(RunConfig(), "inspect"), self.checkpointer)

    def outcome(self, run_id: str) -> RunOutcome:
        snapshot = self._any_graph().get_state(self._config(run_id))
        values = dict(snapshot.values)
        request = None
        for task in snapshot.tasks:
            for intr in task.interrupts:
                request = intr.value
        paused = request is not None
        status = WorkflowStatus.NEEDS_REVIEW if paused else values.get("status")
        return RunOutcome(
            run_id=run_id,
            status=status or WorkflowStatus.RUNNING,
            paused=paused,
            review_request=request,
            case=values.get("case"),
            artifacts=list(values.get("artifacts", [])),
            values=values,
        )
