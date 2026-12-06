"""The five required runtime scenarios, run through the real LangGraph supervisor offline.

Each test asserts the route the agent actually took (from the execution trace) and that
the financial result still matches the independently derived golden values.
"""

from __future__ import annotations

from decimal import Decimal

from cob_helpers import golden
from conftest import events, nodes_visited, reference_files

from duco_agent.config.settings import Settings
from duco_agent.domain.scenarios import PriorityMode, ScenarioResult
from duco_agent.extraction.faults import FaultyOcr
from duco_agent.extraction.intake import IntakeService
from duco_agent.extraction.ocr import TesseractOcr
from duco_agent.insurance.models import FaultPlan
from duco_agent.orchestration.state import Node, ReviewDecision, RunConfig, StageStatus
from duco_agent.outputs.consistency import check_outputs
from duco_agent.schemas.case import WorkflowStatus

PLAN_A, PLAN_B = "SYN-INS1-PLAN-A-0001", "SYN-INS2-PLAN-B-0001"


def by_patient(scenario: ScenarioResult) -> dict[str, dict[str, Decimal]]:
    out = {}
    for result in scenario.claims:
        first = result.claim.patient_name.split()[0].lower()
        out[first] = {
            "plan_a": result.paid_by(PLAN_A),
            "plan_b": result.paid_by(PLAN_B),
            "patient": result.patient_responsibility,
        }
    return out


def assert_golden(outcome) -> None:
    expected = golden()
    case = outcome.case
    assert case is not None
    base, best = case.optimization.baseline, case.optimization.best
    for patient in ("priya", "aarav"):
        for key in ("plan_a", "plan_b", "patient"):
            assert by_patient(base)[patient][key] == Decimal(expected["baseline"][patient][key])
            assert by_patient(best)[patient][key] == Decimal(expected["optimized"][patient][key])
    assert base.patient_total == Decimal(expected["baseline"]["patient_total"])
    assert best.patient_total == Decimal(expected["optimized"]["patient_total"])
    assert best.billed == Decimal(expected["optimized"]["total"])
    assert case.optimization.savings == Decimal(expected["savings"])
    assert case.selected_mode is PriorityMode.POLICYHOLDER_CHOICE


def assert_validated_after_every_agent(outcome) -> None:
    visited = nodes_visited(outcome)
    for i, node in enumerate(visited):
        if node in {"intake", "clinical_coding", "insurance", "cob_strategy", "outputs"}:
            assert visited[i + 1] == "validation", f"{node} not followed by validation"


# 1 ------------------------------------------------------------------------------------
def test_standard_success(make_runner) -> None:
    out = make_runner().start(reference_files(), RunConfig(), run_id="std")

    assert out.status is WorkflowStatus.COMPLETED_PROVISIONAL  # inferred codes stay open
    assert not out.paused
    assert_golden(out)
    assert_validated_after_every_agent(out)
    stages = out.values["stage_status"]
    assert all(v is StageStatus.VALIDATED for v in stages.values())
    names = {a.name for a in out.artifacts}
    assert {"summary.md", "case.json", "sankey.html", "transcript.txt", "briefing.wav"} <= names
    assert {"trace.json", "metrics.json"} <= names
    assert sum(n.startswith("preauth_") for n in names) == 2  # one per insurer
    assert sum(n.startswith("reimbursement_") for n in names) == 2
    assert check_outputs(out.case, out.artifacts, out.values["audio"]) == []
    auth_keys = [(a.claim_id, a.policy_id, a.code) for a in out.values["authorizations"]]
    assert len(auth_keys) == len(set(auth_keys)) == 8  # 2 claims x 2 codes x 2 policies
    tools = [r.tool for r in out.values["tool_calls"]]
    assert tools == ["employee_first_baseline", "optimise_household"]
    assert out.values["attempts"] == {
        Node.INTAKE: 1,
        Node.CLINICAL: 1,
        Node.INSURANCE: 1,
        Node.COB: 1,
        Node.OUTPUTS: 1,
    }


# 2 ------------------------------------------------------------------------------------
def test_extraction_failure_recovers_with_extended_ocr(make_runner) -> None:
    settings = Settings()
    ocr = FaultyOcr(TesseractOcr(), failures=3)  # the first image's standard pass fails
    out = make_runner(settings, intake=IntakeService(settings, ocr)).start(
        reference_files(), RunConfig(), run_id="ocr"
    )

    assert ocr.injected == 3
    corrections = events(out, "correction", "validation")
    assert any("re_extract_extended" in e.summary for e in corrections)
    assert out.values["attempts"][Node.INTAKE] == 2
    assert out.status is WorkflowStatus.COMPLETED_PROVISIONAL
    assert_golden(out)


# 3 ------------------------------------------------------------------------------------
def test_transient_insurer_failure_is_retried_and_recovered(make_runner) -> None:
    faults = {"insurer2": FaultPlan(transient_failures=4)}
    out = make_runner().start(reference_files(), RunConfig(faults=faults), run_id="api")

    assert events(out, "retry", "insurance")
    assert any("retry_insurer_apis" in e.summary for e in events(out, "correction"))
    assert out.values["attempts"][Node.INSURANCE] == 2
    assert out.values["insurer_errors"] == {}
    assert_golden(out)


def test_insurer_outage_hands_over_to_reviewer_then_reject_fails_cleanly(make_runner) -> None:
    runner = make_runner()
    faults = {"insurer2": FaultPlan(transient_failures=1000)}
    out = runner.start(reference_files(), RunConfig(faults=faults), run_id="down")

    assert out.paused and out.status is WorkflowStatus.NEEDS_REVIEW
    assert out.values["attempts"][Node.INSURANCE] == 3  # 1 + max_node_retries
    blocking = [i for i in out.review_request["issues"] if i["blocking"]]
    assert len(blocking) == 1 and "insurer2 unavailable" in blocking[0]["message"]
    assert "cob_strategy" not in nodes_visited(out)  # no money computed on partial data

    done = runner.resume("down", ReviewDecision(action="reject", reviewer="qa", notes="later"))
    assert done.status is WorkflowStatus.FAILED and not done.paused
    assert "Rejected by reviewer qa" in done.values["status_reason"]


# 4 ------------------------------------------------------------------------------------
def test_stale_balances_trigger_refresh_and_recompute(make_runner) -> None:
    faults = {"insurer1": FaultPlan(stale_balances_once=True)}
    out = make_runner().start(reference_files(), RunConfig(faults=faults), run_id="stale")

    assert any("refresh_balances" in e.summary for e in events(out, "correction"))
    assert out.values["attempts"][Node.INSURANCE] == 2
    assert out.values["attempts"][Node.COB] == 2  # recomputed on fresh balances
    assert_golden(out)


def test_invariant_violation_routes_back_to_cob_for_recompute(make_runner) -> None:
    calls = {"n": 0}

    def tamper(optimization):
        calls["n"] += 1
        if calls["n"] > 1:
            return optimization
        best = optimization.best
        first = best.claims[0]
        line = next(iter(first.patient_by_line))
        broken = first.model_copy(
            update={"patient_by_line": {**first.patient_by_line, line: Decimal("1.00")}}
        )
        bad_best = best.model_copy(update={"claims": (broken, *best.claims[1:])})
        return optimization.model_copy(update={"best": bad_best})

    runner = make_runner(hooks={"cob_result": tamper})
    out = runner.start(reference_files(), RunConfig(), run_id="tamper")

    recompute = [e for e in events(out, "correction") if "recompute" in e.summary]
    assert len(recompute) == 1
    assert out.values["attempts"][Node.COB] == 2
    assert_golden(out)


# 5 ------------------------------------------------------------------------------------
def test_missing_clinical_evidence_requires_human_review(make_runner) -> None:
    runner = make_runner()
    out = runner.start(reference_files(without="mri"), RunConfig(), run_id="nomri")

    assert out.paused and out.status is WorkflowStatus.NEEDS_REVIEW
    blocking = [i for i in out.review_request["issues"] if i["blocking"]]
    assert any("No clinical report supports" in i["message"] for i in blocking)
    assert "outputs" not in nodes_visited(out)

    # Retry re-runs extraction; the evidence is still missing, so it pauses again.
    again = runner.resume("nomri", ReviewDecision(action="retry", reviewer="qa"))
    assert again.paused
    assert again.values["attempts"][Node.INTAKE] == 1  # budget was reset, then used once

    # Accepting the missing report does not bypass clinical checks: the clinical stage
    # independently finds no documented support for the planned procedures.
    clinical = runner.resume("nomri", ReviewDecision(action="approve", reviewer="qa"))
    assert clinical.paused
    flagged = [i for i in clinical.review_request["issues"] if i["blocking"]]
    assert flagged and all("unsupported_procedure_evidence" in i["message"] for i in flagged)

    done = runner.resume("nomri", ReviewDecision(action="approve", reviewer="qa", notes="ok"))
    assert not done.paused
    # Only the policyholder's payer-order confirmation (raised after review) stays open.
    assert done.status is WorkflowStatus.COMPLETED_PROVISIONAL
    assert [i.source for i in done.case.open_issues] == ["cob_strategy"]
    approved = [i for i in done.case.issues if (i.resolution or "").startswith("Approved")]
    assert len(approved) >= 3
