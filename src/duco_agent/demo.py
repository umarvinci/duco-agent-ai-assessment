"""Offline demo scenarios shared by the CLI and the dashboard.

Each scenario runs the same agent graph on the synthetic reference inputs; only the
injected faults differ (OCR outage, insurer API errors, stale balances, a missing report).
Fault injection is explicit and labelled; it never changes how amounts are computed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from duco_agent.config.settings import Settings
from duco_agent.extraction.faults import FaultyOcr
from duco_agent.extraction.intake import IntakeService
from duco_agent.extraction.ocr import TesseractOcr
from duco_agent.insurance.models import FaultPlan
from duco_agent.orchestration.runner import DEFAULT_RUNS_ROOT, CaseRunner, build_deps
from duco_agent.orchestration.state import RunConfig

REFERENCE_INPUTS = Path(__file__).resolve().parents[2] / "fixtures" / "inputs"


@dataclass(frozen=True)
class DemoScenario:
    key: str
    title: str
    description: str
    faults: dict[str, FaultPlan] = field(default_factory=dict)
    ocr_failures: int = 0
    drop_clinical_report: bool = False


SCENARIOS: dict[str, DemoScenario] = {
    s.key: s
    for s in (
        DemoScenario(
            "standard",
            "Standard case",
            "All four documents, both insurers healthy.",
        ),
        DemoScenario(
            "extraction-failure",
            "Extraction failure and recovery",
            "OCR fails for the first image's standard pass; validation sends it back for "
            "extended re-extraction.",
            ocr_failures=3,
        ),
        DemoScenario(
            "insurer-failure",
            "Insurer API failure",
            "Insurer 2 returns HTTP 503 four times; the client retries, then the agent "
            "re-runs the insurance step.",
            faults={"insurer2": FaultPlan(transient_failures=4)},
        ),
        DemoScenario(
            "financial-correction",
            "Financial validation correction",
            "Insurer 1 first serves stale balances; the validator's freshness check "
            "refreshes them and the COB agent recomputes.",
            faults={"insurer1": FaultPlan(stale_balances_once=True)},
        ),
        DemoScenario(
            "missing-evidence",
            "Missing clinical evidence",
            "The MRI report is not uploaded; the surgery lacks supporting evidence and a "
            "human reviewer must decide.",
            drop_clinical_report=True,
        ),
    )
}


def scenario_inputs(scenario: DemoScenario, inputs_dir: Path = REFERENCE_INPUTS) -> list[Path]:
    """Reference files for a scenario. Demo selection only: the 'missing evidence' case
    omits the clinical report (the only PDF in the reference set); values never depend on
    file names."""
    files = sorted(p for p in inputs_dir.iterdir() if p.is_file() and not p.name.startswith("."))
    if scenario.drop_clinical_report:
        files = [p for p in files if p.suffix.lower() != ".pdf"]
    return files


def scenario_config(scenario: DemoScenario, **overrides: Any) -> RunConfig:
    return RunConfig(**{"faults": scenario.faults, "scenario_label": scenario.key, **overrides})


def scenario_runner(
    settings: Settings,
    scenario: DemoScenario,
    *,
    runs_root: Path = DEFAULT_RUNS_ROOT,
    **deps_overrides: Any,
) -> CaseRunner:
    """A runner whose dependencies inject this scenario's faults (fresh per run)."""

    def factory(config: RunConfig, run_id: str):
        extra = dict(deps_overrides)
        if scenario.ocr_failures and "intake" not in extra:
            extra["intake"] = IntakeService(
                settings, FaultyOcr(TesseractOcr(), scenario.ocr_failures)
            )
        return build_deps(settings, config, run_id=run_id, runs_root=runs_root, **extra)

    return CaseRunner(settings, runs_root=runs_root, deps_factory=factory)
