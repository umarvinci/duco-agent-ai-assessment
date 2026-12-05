"""Financial summary: card values equal the canonical case and the brief's golden figures."""

from __future__ import annotations

from decimal import Decimal

import pytest
from case_helpers import reference_case

from duco_agent.domain.scenarios import PriorityMode
from duco_agent.outputs.summary import (
    PROVISIONAL_BANNER,
    build_summary,
    render_summary_markdown,
)
from duco_agent.schemas.case import CaseResult


@pytest.fixture(scope="module")
def case() -> CaseResult:
    return reference_case()


def test_cards_equal_case_values_and_golden_figures(case: CaseResult) -> None:
    cards = {c.label: c for c in build_summary(case).cards}
    assert list(cards) == [
        "Total expenses",
        "Plan A projected payment",
        "Plan B projected payment",
        "Patient out-of-pocket",
        "Potential savings",
        "Authorization status",
    ]
    selected = case.selected
    assert cards["Total expenses"].value == selected.billed == Decimal("480000.00")
    assert cards["Plan A projected payment"].value == selected.paid_by("SYN-INS1-PLAN-A-0001")
    assert cards["Plan A projected payment"].value == Decimal("103500.00")
    assert cards["Plan B projected payment"].value == selected.paid_by("SYN-INS2-PLAN-B-0001")
    assert cards["Plan B projected payment"].value == Decimal("350000.00")
    assert cards["Patient out-of-pocket"].value == selected.patient_total == Decimal("26500.00")
    assert cards["Potential savings"].value == case.optimization.savings == Decimal("3100.00")
    assert cards["Total expenses"].display == "INR 4,80,000"
    auth = cards["Authorization status"]
    assert auth.value is None
    assert auth.display == "Required - not yet requested"
    assert "not guaranteed" in auth.note
    assert all(c.note for c in cards.values())  # status in words, not colour only


def test_claim_rows_follow_payer_order(case: CaseResult) -> None:
    rows = {r.claim_id: r for r in build_summary(case).claims}
    surgery = rows["claim-est"]
    assert surgery.billed == Decimal("450000.00")
    assert surgery.payments == [
        ("Plan B (Insurer2 (synthetic)) (primary)", Decimal("334000.00")),
        ("Plan A (Insurer1 (synthetic)) (secondary)", Decimal("95400.00")),
    ]
    assert surgery.patient_share == Decimal("20600.00")
    physio = rows["claim-inv"]
    assert [amount for _, amount in physio.payments] == [Decimal("16000.00"), Decimal("8100.00")]
    assert physio.patient_share == Decimal("5900.00")
    assert physio.kind == "actual" and surgery.kind == "projected"
    for row in rows.values():  # conservation, as displayed
        assert row.billed == sum((a for _, a in row.payments), Decimal(0)) + row.patient_share


def test_scenario_rows_cover_all_four_orders(case: CaseResult) -> None:
    rows = build_summary(case).scenarios
    assert len(rows) == 4
    assert len({r.order_text for r in rows}) == 4
    assert rows[0].name == case.baseline.name
    assert rows[0].patient_total == Decimal("29600.00")
    assert rows[0].difference_vs_baseline == Decimal("0.00")
    assert rows[1].patient_total == Decimal("26500.00")
    assert rows[1].difference_vs_baseline == Decimal("-3100.00")
    assert {r.patient_total for r in rows} == {
        Decimal("29600.00"),
        Decimal("26500.00"),
        Decimal("53520.00"),
        Decimal("60000.00"),
    }


def test_markdown_formatting_banner_and_assumptions(case: CaseResult) -> None:
    md = render_summary_markdown(case)
    assert "INR 4,80,000" in md
    assert "INR 26,500" in md
    assert PROVISIONAL_BANNER in md
    assert "not guarantees of insurer approval" in md
    assert "**A-003**" in md and "**A-012**" in md
    assert "Policyholder choice (A-004)" in md
    assert "approved" not in md.lower()


def test_summary_steps_and_uncertainties(case: CaseResult) -> None:
    summary = build_summary(case)
    assert summary.provisional is True
    assert any("pre-authorisation" in s for s in summary.next_steps)
    assert any("Confirm the policyholder's choice" in s for s in summary.next_steps)
    assert any("Laterality" in u for u in summary.uncertainties)


def test_employee_first_selected_mode_uses_baseline() -> None:
    case = reference_case(PriorityMode.EMPLOYEE_FIRST)
    cards = {c.key: c for c in build_summary(case).cards}
    assert cards["patient_out_of_pocket"].value == Decimal("29600.00")
    assert cards["potential_savings"].value == Decimal("3100.00")
    assert "Available only if" in cards["potential_savings"].note
    md = render_summary_markdown(case)
    assert "Employee-first mock rule (A-003)" in md
