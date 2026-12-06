"""Reference scenario against hand-derived expectations (fixtures/expected/cob_golden.json)."""

from __future__ import annotations

from decimal import Decimal

from cob_helpers import A, B, aarav_surgery, golden, load_reference, priya_pt

from duco_agent.domain.scenarios import employee_first_scenario, optimise

D = Decimal
G = golden()


def _check(scenario, expected: dict) -> None:
    for claim_id, key in (("priya-pt", "priya"), ("aarav-acl", "aarav")):
        claim = scenario.claim(claim_id)
        assert claim.paid_by(A) == D(expected[key]["plan_a"])
        assert claim.paid_by(B) == D(expected[key]["plan_b"])
        assert claim.patient_responsibility == D(expected[key]["patient"])
    assert scenario.patient_total == D(expected["patient_total"])


def test_employee_first_baseline_matches_hand_derivation() -> None:
    policies, states = load_reference()
    scenario = employee_first_scenario([aarav_surgery(), priya_pt()], policies, states)
    assert scenario.orders == {"priya-pt": (A, B), "aarav-acl": (B, A)}
    assert [c.claim.claim_id for c in scenario.claims] == ["priya-pt", "aarav-acl"]  # chronology
    _check(scenario, G["baseline"])


def test_optimiser_finds_hand_derived_best_order_and_savings() -> None:
    policies, states = load_reference()
    result = optimise([priya_pt(), aarav_surgery()], policies, states)
    best = result.best
    assert best.orders == {"priya-pt": (B, A), "aarav-acl": (B, A)}
    _check(best, G["optimized"])
    assert best.paid_by(A) == D(G["optimized"]["plan_a_total"])
    assert best.paid_by(B) == D(G["optimized"]["plan_b_total"])
    assert best.billed == D(G["optimized"]["total"])
    assert best.paid_by(A) + best.paid_by(B) + best.patient_total == best.billed
    assert result.savings == D(G["savings"])


def test_all_four_order_combinations_match_hand_derivation() -> None:
    policies, states = load_reference()
    result = optimise([priya_pt(), aarav_surgery()], policies, states)
    name = {A: "A", B: "B"}
    got = {
        f"{name[s.orders['priya-pt'][0]]},{name[s.orders['aarav-acl'][0]]}": s.patient_total
        for s in result.alternatives
    }
    assert got == {k: D(v) for k, v in G["all_orders_patient_total"].items()}


def test_sum_insured_cap_and_projected_balances() -> None:
    policies, states = load_reference()
    best = optimise([priya_pt(), aarav_surgery()], policies, states).best
    surgery_b = best.claim("aarav-acl").payers[0]
    assert surgery_b.lines[1].limit_reduction == D("10000.00")  # 80000 capped to 70000
    assert best.final_states[B].family_sum_insured_remaining == D("0.00")
    assert best.final_states[A].family_sum_insured_remaining == D("196500.00")
    assert best.final_states[A].opd_sublimit_remaining == D("11900.00")
    # inputs untouched (isolation)
    assert states[A].family_sum_insured_remaining == D("300000.00")
    assert states[B].deductible_remaining["SYN-B-M02"] == D("10000.00")
