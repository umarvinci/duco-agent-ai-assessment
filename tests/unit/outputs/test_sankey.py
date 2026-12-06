"""Sankey flows reconcile exactly with the canonical CaseResult.

Golden figures (reference case, best permitted order) are restated as literals from the
independently derived COB golden tests: household billed 4,80,000.00; Plan A 1,03,500.00;
Plan B 3,50,000.00; household out-of-pocket 26,500.00. Priya's completed physiotherapy
(30,000.00): Plan B primary 16,000.00, Plan A secondary 8,100.00, patient 5,900.00.
Employee-first baseline household out-of-pocket: 29,600.00.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path

import pytest
from case_helpers import reference_case

from duco_agent.outputs.sankey import (
    HOUSEHOLD_OOP_NODE,
    TOTAL_NODE,
    Flow,
    SankeyReconciliationError,
    household_and_claim_figures,
    node_amounts,
    reconcile,
    sankey_figure,
    scenario_flows,
    write_sankey_html,
)
from duco_agent.schemas.case import CaseResult

PLAN_A = "Plan A - Insurer1 (synthetic)"
PLAN_B = "Plan B - Insurer2 (synthetic)"
PLAN_A_ID = "SYN-INS1-PLAN-A-0001"
PLAN_B_ID = "SYN-INS2-PLAN-B-0001"
PRIYA = "claim-inv"


@pytest.fixture(scope="module")
def case() -> CaseResult:
    return reference_case()


def _inflow(flows: list[Flow], node: str) -> Decimal:
    return sum((f.amount for f in flows if f.target == node), Decimal("0"))


def test_household_flows_reconcile_to_billed(case: CaseResult) -> None:
    best = case.optimization.best
    flows = scenario_flows(case, best)
    reconcile(flows, best.billed)
    out_of_total = sum((f.amount for f in flows if f.source == TOTAL_NODE), Decimal("0"))
    assert out_of_total == best.billed == Decimal("480000.00")


def test_household_payer_nodes_match_case_and_golden_literals(case: CaseResult) -> None:
    best = case.optimization.best
    flows = scenario_flows(case, best)
    assert _inflow(flows, PLAN_A) == best.paid_by(PLAN_A_ID) == Decimal("103500.00")
    assert _inflow(flows, PLAN_B) == best.paid_by(PLAN_B_ID) == Decimal("350000.00")
    assert _inflow(flows, HOUSEHOLD_OOP_NODE) == best.patient_total == Decimal("26500.00")
    assert all(isinstance(f.amount, Decimal) for f in flows)


def test_priya_claim_flows_show_roles_and_amounts(case: CaseResult) -> None:
    best = case.optimization.best
    flows = scenario_flows(case, best, PRIYA)
    reconcile(flows, best.claim(PRIYA).billed)
    by_target = {f.target: f.amount for f in flows}
    assert by_target == {
        f"{PLAN_B} (primary payer)": Decimal("16000.00"),
        f"{PLAN_A} (secondary payer)": Decimal("8100.00"),
        "Priya Sen out-of-pocket": Decimal("5900.00"),
    }
    assert {f.source for f in flows} == {"Priya Sen - completed services"}


def test_zero_flows_are_omitted(case: CaseResult) -> None:
    # Employee-first: Plan B pays nothing on Priya's claim after Plan A, so no edge is drawn.
    flows = scenario_flows(case, case.optimization.baseline, PRIYA)
    assert all(f.amount > 0 for f in flows)
    assert not any(f.target.startswith(PLAN_B) for f in flows)
    reconcile(flows, Decimal("30000.00"))


def test_employee_first_household_out_of_pocket(case: CaseResult) -> None:
    baseline = case.optimization.baseline
    flows = scenario_flows(case, baseline)
    reconcile(flows, baseline.billed)
    assert _inflow(flows, HOUSEHOLD_OOP_NODE) == Decimal("29600.00")


@pytest.mark.parametrize(
    "tamper",
    [
        lambda fl: [fl[0].model_copy(update={"amount": fl[0].amount + Decimal("0.01")}), *fl[1:]],
        lambda fl: fl[:-1],
        lambda fl: [*fl, Flow(source="Ghost", target=PLAN_A, amount=Decimal("1.00"))],
        lambda fl: [fl[0].model_copy(update={"amount": Decimal("-1.00")}), *fl[1:]],
    ],
    ids=["paisa-added", "flow-dropped", "second-source", "negative"],
)
def test_tampered_flows_raise(case: CaseResult, tamper) -> None:
    best = case.optimization.best
    flows = scenario_flows(case, best)
    with pytest.raises(SankeyReconciliationError):
        reconcile(tamper(flows), best.billed)


def test_wrong_billed_raises(case: CaseResult) -> None:
    flows = scenario_flows(case, case.optimization.best)
    with pytest.raises(SankeyReconciliationError, match="billed"):
        reconcile(flows, Decimal("479999.99"))


def test_flow_rejects_float() -> None:
    with pytest.raises(ValueError, match="float"):
        Flow(source="a", target="b", amount=1.5)


def test_figure_has_accessible_inr_labels(case: CaseResult) -> None:
    flows = scenario_flows(case, case.optimization.best)
    figure = sankey_figure(flows, "Household test")
    trace = figure.data[0]
    labels = list(trace.node.label)
    assert all("INR" in label for label in labels)
    assert f"{PLAN_A}: INR 1,03,500" in labels
    assert f"{HOUSEHOLD_OOP_NODE}: INR 26,500" in labels
    assert all("INR" in text for text in trace.link.customdata)
    assert "deterministic" in figure.layout.title.subtitle.text
    # Rendering values equal the reconciled Decimal amounts.
    assert [Decimal(str(v)) for v in trace.link.value] == [f.amount for f in flows]
    assert node_amounts(flows)[TOTAL_NODE] == Decimal("480000.00")


def test_household_and_claim_figures_keys(case: CaseResult) -> None:
    figures = household_and_claim_figures(case)
    assert set(figures) == {"household", "claim-inv", "claim-est"}
    assert "Best permitted order" in figures["household"].layout.title.text


def test_write_sankey_html(case: CaseResult, tmp_path: Path) -> None:
    artifacts = write_sankey_html(case, tmp_path)
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.kind == "html"
    text = artifact.path.read_text(encoding="utf-8")
    assert artifact.size_bytes == artifact.path.stat().st_size > 0
    assert artifact.sha256 == hashlib.sha256(artifact.path.read_bytes()).hexdigest()
    assert "plotly" in text.lower()
    assert text.count("Plotly.newPlot") == 5  # 3 selected + 2 comparison figures
    for title in (
        "Household expenses: who pays",
        "Priya Sen - completed services: who pays",
        "Aarav Sen - planned procedure (estimate): who pays",
    ):
        assert title in text
    assert "Employee-first baseline" in text
    assert "INR 29,600.00" in text  # employee-first household out-of-pocket
    assert "INR 26,500.00" in text
    assert "INR 3,100.00" in text  # savings from case.optimization.savings
    assert "Provisional" in text
    assert "<script src=" not in text  # plotly.js embedded, works offline
