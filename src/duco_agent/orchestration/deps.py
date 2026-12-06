"""Injected services for the agent nodes (never stored in graph state)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from duco_agent.clinical.coding import ClinicalCodingService
from duco_agent.config.settings import Settings
from duco_agent.extraction.intake import IntakeService
from duco_agent.insurance.directory import InsurerDirectory
from duco_agent.orchestration.routing import RoutingPolicy
from duco_agent.outputs.audio import TtsProvider
from duco_agent.tools.cob_tools import ToolPlanner
from duco_agent.tools.registry import ToolRegistry


@dataclass
class AgentDeps:
    settings: Settings
    intake: IntakeService
    coder: ClinicalCodingService
    insurers: InsurerDirectory
    routing: RoutingPolicy
    planner: ToolPlanner
    tools: ToolRegistry
    tts: Sequence[TtsProvider]
    runs_root: Path
    hooks: dict = field(default_factory=dict)  # test-only fault injection points

    def run_dir(self, run_id: str) -> Path:
        path = self.runs_root / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path
