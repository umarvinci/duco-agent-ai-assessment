"""Command line: run the offline demo scenarios, run on your own files, resume a review.

uv run duco-agent demo                      # standard synthetic case
uv run duco-agent demo --scenario all       # all five runtime scenarios
uv run duco-agent run bill.png estimate.jpg question.txt
uv run duco-agent resume <run_id> --action approve --reviewer "A. Reviewer"
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from duco_agent.config.dotenv import load_settings
from duco_agent.config.settings import Settings
from duco_agent.demo import (
    REFERENCE_INPUTS,
    SCENARIOS,
    scenario_config,
    scenario_inputs,
    scenario_runner,
)
from duco_agent.domain.money import format_inr
from duco_agent.orchestration.runner import DEFAULT_RUNS_ROOT, CaseRunner, RunOutcome
from duco_agent.orchestration.state import ReviewDecision, ReviewPolicy
from duco_agent.schemas.case import WorkflowStatus

MAX_AUTO_REVIEWS = 5


def mode_line(settings: Settings) -> str:
    if settings.live:
        return "LIVE (configured models choose routes and tools; documents sent to provider)"
    return "OFFLINE (simulated models: rule-based routing/planning, local OCR, mock insurers)"


def report(outcome: RunOutcome, out: TextIO | None = None) -> None:
    """Readable summary of one run: route taken, recoveries, figures, issues, artefacts."""
    values = outcome.values
    w = (out or sys.stdout).write
    w(f"\nRun {outcome.run_id}: {outcome.status.value}")
    if values.get("status_reason"):
        w(f" ({values['status_reason']})")
    w("\n")
    trace = values.get("trace", [])
    path = [e.summary.split(":")[0].removeprefix("-> ") for e in trace if e.kind == "route"]
    w(f"  Route: {' > '.join(path)}\n")
    for e in trace:
        if e.kind in ("correction", "retry", "error", "review"):
            w(f"  {e.kind.value:<10} {e.node}: {e.summary}\n")
    case = outcome.case
    if case is not None:
        base, best = case.optimization.baseline, case.optimization.best
        w(f"  Total expenses:            {format_inr(best.billed)}\n")
        w(f"  Employee-first out-of-pocket: {format_inr(base.patient_total)}\n")
        w(f"  Recommended out-of-pocket:    {format_inr(best.patient_total)}")
        w(f"  (saves {format_inr(case.optimization.savings)})\n")
        selected = case.selected
        for pid in sorted(case.policies):
            w(f"  {case.policy_name(pid)} pays: {format_inr(selected.paid_by(pid))}\n")
        w(f"  Selected order ({selected.mode.value}): ")
        w(
            "; ".join(
                f"{r.claim.patient_name}: {' then '.join(case.policy_name(p) for p in r.order)}"
                for r in selected.claims
            )
            + "\n"
        )
        w(f"  Provisional: {'yes' if case.provisional else 'no'}\n")
    open_issues = [i for i in values.get("issues", {}).values() if not i.resolved]
    if open_issues:
        w(f"  Open review items ({len(open_issues)}):\n")
        for i in open_issues:
            w(f"    - {'[blocking] ' if i.blocking else ''}{i.message[:140]}\n")
    if outcome.paused and outcome.review_request:
        w(f"  PAUSED for review: {outcome.review_request['reason']}\n")
        w(
            f"  Resume: duco-agent resume {outcome.run_id} --action approve|retry|reject "
            "--reviewer NAME\n"
        )
    for art in outcome.artifacts:
        w(f"  artefact: {art.path}\n")


def _auto_review(runner: CaseRunner, outcome: RunOutcome, reviewer: str | None) -> RunOutcome:
    for _ in range(MAX_AUTO_REVIEWS):
        if not (outcome.paused and reviewer):
            break
        report(outcome)
        print(f"  -> auto-approving as reviewer '{reviewer}' (demo only)")
        decision = ReviewDecision(action="approve", reviewer=reviewer, notes="demo auto-approval")
        outcome = runner.resume(outcome.run_id, decision)
    return outcome


def cmd_demo(args: argparse.Namespace, settings: Settings) -> int:
    keys = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    worst = 0
    for key in keys:
        scenario = SCENARIOS[key]
        print(f"\n=== {scenario.title}: {scenario.description}")
        runner = scenario_runner(settings, scenario, runs_root=args.runs_root)
        policy = ReviewPolicy.INTERRUPT if args.interrupt else ReviewPolicy.PROVISIONAL
        config = scenario_config(scenario, review_policy=policy)
        outcome = runner.start(scenario_inputs(scenario, args.inputs), config)
        outcome = _auto_review(runner, outcome, args.auto_approve)
        report(outcome)
        worst = max(worst, exit_code(outcome))
    return worst


def cmd_run(args: argparse.Namespace, settings: Settings) -> int:
    runner = scenario_runner(settings, SCENARIOS["standard"], runs_root=args.runs_root)
    config = scenario_config(
        SCENARIOS["standard"],
        review_policy=ReviewPolicy.INTERRUPT if args.interrupt else ReviewPolicy.PROVISIONAL,
        priority_preference="employee_first" if args.employee_first else "recommended",
        scenario_label="user-files",
    )
    outcome = runner.start([Path(f) for f in args.files], config)
    report(outcome)
    return exit_code(outcome)


def cmd_resume(args: argparse.Namespace, settings: Settings) -> int:
    runner = scenario_runner(settings, SCENARIOS["standard"], runs_root=args.runs_root)
    decision = ReviewDecision(action=args.action, reviewer=args.reviewer, notes=args.notes)
    outcome = runner.resume(args.run_id, decision)
    report(outcome)
    return exit_code(outcome)


def exit_code(outcome: RunOutcome) -> int:
    return 1 if outcome.status is WorkflowStatus.FAILED else 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="duco-agent", description=__doc__.split("\n\n")[0])
    p.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    sub = p.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="run synthetic reference scenarios offline")
    demo.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="standard")
    demo.add_argument("--inputs", type=Path, default=REFERENCE_INPUTS)
    demo.add_argument("--interrupt", action="store_true", help="pause before outputs")
    demo.add_argument("--auto-approve", metavar="REVIEWER", help="approve pauses (demo only)")
    run = sub.add_parser("run", help="run on your own documents")
    run.add_argument("files", nargs="+")
    run.add_argument("--interrupt", action="store_true")
    run.add_argument("--employee-first", action="store_true")
    resume = sub.add_parser("resume", help="resume a paused run with a review decision")
    resume.add_argument("run_id")
    resume.add_argument("--action", choices=["approve", "retry", "reject"], required=True)
    resume.add_argument("--reviewer", required=True)
    resume.add_argument("--notes", default="")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    settings = load_settings()
    print(mode_line(settings))
    handler = {"demo": cmd_demo, "run": cmd_run, "resume": cmd_resume}[args.command]
    return handler(args, settings)


if __name__ == "__main__":
    raise SystemExit(main())
