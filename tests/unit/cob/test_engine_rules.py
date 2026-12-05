"""Rule-level COB tests on small synthetic policies. Expected values derived in comments."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from cob_helpers import A, B, aarav_surgery, load_reference, priya_pt

from duco_agent.domain.adjudication import CoverageError, StepKind, coordinate_claim
from duco_agent.domain.claims import Claim, ClaimLine, ClaimStatus
from duco_agent.domain.invariants import InvariantViolation, check_scenario
from duco_agent.domain.money import format_inr, money
from duco_agent.domain.policy import (
    BenefitCategory,
    BenefitState,
    ClauseIds,
    MemberRole,
    PolicyMember,
    PolicyTerms,
    SecondaryMethod,
)
from duco_agent.domain.scenarios import (
    DuplicateClaimError,
    PriorityMode,
    employee_first_scenario,
    optimise,
    permitted_orders,
    run_scenario,
)

D = Decimal
CLAUSES = ClauseIds(
    exclusion="X-EXC",
    deductible="X-DED",
    copay="X-COP",
    coinsurance="X-COI",
    opd_sublimit="X-OPD",
    procedure_limit="X-PRL",
    sum_insured="X-SI",
    coordination="X-COB",
    preauthorization="X-PA",
)


def policy(
    pid: str,
    *,
    share: str = "0.80",
    deductible: str = "0",
    employee: str = "Pat One",
    members: tuple[str, ...] = ("Pat One", "Pat Two"),
    **kw,
) -> PolicyTerms:
    return PolicyTerms(
        policy_id=pid,
        insurer_id=pid.lower(),
        insurer_name=pid,
        plan_name=pid,
        policy_year_start=date(2026, 4, 1),
        policy_year_end=date(2027, 3, 31),
        members=tuple(
            PolicyMember(
                member_id=f"{pid}-{i}",
                name=n,
                relationship="self",
                role=MemberRole.EMPLOYEE if n == employee else MemberRole.DEPENDENT,
                annual_deductible=D(deductible),
            )
            for i, n in enumerate(members)
        ),
        annual_family_sum_insured=D(kw.pop("annual_si", "100000")),
        insurer_coinsurance_share=D(share),
        clauses=CLAUSES,
        **kw,
    )


def state(
    p: PolicyTerms, *, si: str = "100000", opd: str | None = None, deductible: str | None = None
) -> BenefitState:
    return BenefitState(
        policy_id=p.policy_id,
        policy_year_start=p.policy_year_start,
        family_sum_insured_remaining=D(si),
        opd_sublimit_remaining=D(opd) if opd else None,
        deductible_remaining={
            m.member_id: D(deductible) if deductible is not None else m.annual_deductible
            for m in p.members
        },
    )


def claim(
    cid: str = "c1",
    *amounts: str,
    patient: str = "Pat One",
    codes=None,
    category: BenefitCategory = BenefitCategory.IPD,
    day: date | None = date(2026, 6, 1),
    status: ClaimStatus = ClaimStatus.ACTUAL,
) -> Claim:
    amounts = amounts or ("10000.00",)
    codes = codes or [None] * len(amounts)
    return Claim(
        claim_id=cid,
        patient_name=patient,
        status=status,
        service_date=day,
        lines=tuple(
            ClaimLine(
                line_id=str(i), description=f"line {i}", amount=D(a), code=c, category=category
            )
            for i, (a, c) in enumerate(zip(amounts, codes, strict=True), 1)
        ),
    )


def run(c: Claim, order, policies, states):
    res, new = coordinate_claim(
        c, order, {p.policy_id: p for p in policies}, {s.policy_id: s for s in states}
    )
    return res, new


def test_skill_golden_residual_vs_benefit_cap() -> None:
    # Bill 10000. Primary P: deductible 500, insurer 80% -> (10000-500)x0.8 = 7600; residual 2400.
    p = policy("P", share="0.80", deductible="500")
    # Residual method on S (deductible 1000, 90%): (2400-1000)x0.9 = 1260; patient 1140.
    s = policy("S", share="0.90", deductible="1000")
    res, _ = run(claim(), ["P", "S"], [p, s], [state(p), state(s)])
    assert (res.paid_by("P"), res.paid_by("S"), res.patient_responsibility) == (
        D("7600.00"),
        D("1260.00"),
        D("1140.00"),
    )
    # Benefit cap on S: own benefit (10000-1000)x0.9 = 8100, capped at residual 2400; patient 0.
    s_cap = policy(
        "S", share="0.90", deductible="1000", secondary_method=SecondaryMethod.BENEFIT_CAP
    )
    res, _ = run(claim(), ["P", "S"], [p, s_cap], [state(p), state(s_cap)])
    assert (res.paid_by("S"), res.patient_responsibility) == (D("2400.00"), D("0.00"))
    assert any(e.step is StepKind.BENEFIT_CAP for e in res.ledger)


def test_no_dual_coverage_single_payer() -> None:
    p = policy("P", share="0.80", deductible="1000")
    res, new = run(claim(), ["P"], [p], [state(p)])
    # (10000-1000) x 0.8 = 7200; patient 2800
    assert (res.paid_by("P"), res.patient_responsibility) == (D("7200.00"), D("2800.00"))
    assert new["P"].deductible_remaining["P-0"] == D("0.00")


@pytest.mark.parametrize(
    ("remaining", "paid"),
    [
        ("0", "8000.00"),  # zero / fully satisfied deductible: 10000 x 0.8
        ("2500", "6000.00"),  # partial: (10000-2500) x 0.8
        ("12000", "0.00"),
    ],  # deductible larger than bill
)
def test_deductible_states(remaining: str, paid: str) -> None:
    p = policy("P", deductible="20000")
    res, new = run(claim(), ["P"], [p], [state(p, deductible=remaining)])
    assert res.paid_by("P") == D(paid)
    assert new["P"].deductible_remaining["P-0"] == max(D("0"), D(remaining) - D("10000"))


def test_exhausted_and_partly_exhausted_sum_insured() -> None:
    p = policy("P", share="1.00")
    res, _ = run(claim(), ["P"], [p], [state(p, si="0")])
    assert res.paid_by("P") == D("0.00") and res.patient_responsibility == D("10000.00")
    res, new = run(claim(), ["P"], [p], [state(p, si="2500")])
    assert res.paid_by("P") == D("2500.00") and new["P"].family_sum_insured_remaining == D("0.00")
    assert any(e.step is StepKind.SUM_INSURED for e in res.ledger)


def test_excluded_procedure_and_partial_eligibility() -> None:
    p = policy("P", share="1.00", excluded_codes=("99999",))
    res, _ = run(
        claim("c1", "4000.00", "6000.00", codes=["99999", "29888"]), ["P"], [p], [state(p)]
    )
    lines = {ln.line_id: ln for ln in res.payers[0].lines}
    assert lines["1"].paid == D("0.00") and "99999" in lines["1"].excluded_reason
    assert lines["2"].paid == D("6000.00")
    assert res.patient_by_line == {"1": D("4000.00"), "2": D("0.00")}


def test_opd_exclusion_and_opd_sublimit() -> None:
    no_opd = policy("P", share="1.00", opd_covered=False)
    res, _ = run(claim(category=BenefitCategory.OPD), ["P"], [no_opd], [state(no_opd)])
    assert res.paid_by("P") == D("0.00")
    capped = policy("Q", share="1.00", opd_annual_sublimit=D("5000"))
    res, new = run(
        claim(category=BenefitCategory.OPD), ["Q"], [capped], [state(capped, opd="3000")]
    )
    assert res.paid_by("Q") == D("3000.00") and new["Q"].opd_sublimit_remaining == D("0.00")


def test_copay_then_coinsurance_and_procedure_limit() -> None:
    # (10000 - 1000 deductible - 500 copay) x 0.8 = 6800, then procedure limit 5000.
    p = policy(
        "P", deductible="1000", copay_per_claim=D("500"), procedure_limits={"29888": D("5000")}
    )
    res, _ = run(claim(codes=["29888"]), ["P"], [p], [state(p)])
    line = res.payers[0].lines[0]
    assert (line.deductible, line.copay, line.benefit_before_limits, line.paid) == (
        D("1000.00"),
        D("500.00"),
        D("6800.00"),
        D("5000.00"),
    )


def test_deductible_credit_only_when_policy_says_so() -> None:
    p = policy("P", share="0.80", deductible="1000")
    # Primary: (10000-1000)x0.8 = 7200; residual 2800; patient bore 1000 deductible under P.
    s = policy("S", share="1.00", deductible="1500", credit_other_payer_deductible=True)
    res, new = run(claim(), ["P", "S"], [p, s], [state(p), state(s)])
    # S own deductible 1500 - credit 1000 = 500 -> (2800-500) x 1.0 = 2300; patient 500
    assert res.paid_by("S") == D("2300.00") and res.patient_responsibility == D("500.00")
    assert new["S"].deductible_remaining["S-0"] == D("0.00")
    assert any(e.step is StepKind.DEDUCTIBLE_CREDIT and e.clause_id == "X-DED" for e in res.ledger)


def test_rounding_half_up_at_coinsurance_only() -> None:
    p = policy("P", share="0.90")
    res, _ = run(claim("c1", "0.05"), ["P"], [p], [state(p)])
    assert res.paid_by("P") == D("0.05")  # 0.045 -> 0.05 (ROUND_HALF_UP)
    assert res.patient_responsibility == D("0.00")


def test_shared_family_limit_and_distinct_deductibles_across_claims() -> None:
    p = policy("P", share="1.00", deductible="1000")
    st = state(p, si="15000")
    c1, c2 = claim("c1", patient="Pat One"), claim("c2", patient="Pat Two", day=date(2026, 7, 1))
    s = run_scenario(
        "x",
        PriorityMode.EMPLOYEE_FIRST,
        [c1, c2],
        {"c1": ("P",), "c2": ("P",)},
        {"P": p},
        {"P": st},
    )
    # c1: 10000-1000 = 9000; c2 (own deductible 1000): 9000 capped by SI 6000
    assert [c.paid_by("P") for c in s.claims] == [D("9000.00"), D("6000.00")]
    assert s.final_states["P"].deductible_remaining == {"P-0": D("0.00"), "P-1": D("0.00")}


def test_policy_year_reset_applies_once_per_new_year() -> None:
    p = policy("P", share="1.00", deductible="1000", annual_si="50000")
    st = state(p, si="500", deductible="0")
    c1 = claim("c1", day=date(2027, 5, 1))  # next policy year: fresh SI 50000, deductible 1000
    c2 = claim("c2", "2000.00", day=date(2027, 6, 1))
    s = run_scenario(
        "x",
        PriorityMode.EMPLOYEE_FIRST,
        [c1, c2],
        {"c1": ("P",), "c2": ("P",)},
        {"P": p},
        {"P": st},
    )
    assert [c.paid_by("P") for c in s.claims] == [D("9000.00"), D("2000.00")]
    assert s.final_states["P"].family_sum_insured_remaining == D("39000.00")
    assert s.final_states["P"].policy_year_start == date(2027, 4, 1)


def test_duplicate_claim_replay_rejected_and_runs_are_idempotent() -> None:
    policies, states = load_reference()
    replay = priya_pt().model_copy(update={"claim_id": "priya-pt-again"})
    orders = {"priya-pt": (A, B), "priya-pt-again": (A, B)}
    with pytest.raises(DuplicateClaimError):
        run_scenario(
            "x", PriorityMode.EMPLOYEE_FIRST, [priya_pt(), replay], orders, policies, states
        )
    with pytest.raises(DuplicateClaimError):
        run_scenario(
            "x", PriorityMode.EMPLOYEE_FIRST, [priya_pt(), priya_pt()], orders, policies, states
        )
    one = optimise([priya_pt(), aarav_surgery()], policies, states)
    two = optimise([priya_pt(), aarav_surgery()], policies, states)
    assert one == two


def test_invalid_orders_rejected() -> None:
    policies, states = load_reference()
    outsider = priya_pt().model_copy(update={"patient_name": "Rohan Mehta"})
    with pytest.raises(CoverageError):
        coordinate_claim(outsider, (A,), policies, states)
    with pytest.raises(CoverageError):
        coordinate_claim(priya_pt(), (A, A), policies, states)
    with pytest.raises(CoverageError):
        employee_first_scenario([outsider], policies, states)


def test_choice_disabled_falls_back_to_employee_first() -> None:
    policies, _ = load_reference()
    locked = {
        **policies,
        A: policies[A].model_copy(update={"policyholder_choice_permitted": False}),
    }
    assert permitted_orders("Priya Sen", locked, PriorityMode.POLICYHOLDER_CHOICE) == [(A, B)]
    assert permitted_orders("Priya Sen", policies, PriorityMode.POLICYHOLDER_CHOICE) == [
        (A, B),
        (B, A),
    ]


def test_tampered_result_fails_invariants() -> None:
    policies, states = load_reference()
    s = employee_first_scenario([priya_pt()], policies, states)
    claim_result = s.claims[0]
    bad_line = claim_result.payers[0].lines[1].model_copy(update={"paid": D("99999.00")})
    bad_payer = claim_result.payers[0].model_copy(
        update={
            "lines": (claim_result.payers[0].lines[0], bad_line, claim_result.payers[0].lines[2])
        }
    )
    bad = s.model_copy(
        update={
            "claims": (
                claim_result.model_copy(update={"payers": (bad_payer, *claim_result.payers[1:])}),
            )
        }
    )
    with pytest.raises(InvariantViolation) as err:
        check_scenario(bad, policies)
    text = " ".join(err.value.violations)
    assert "conservation" in text and "duplicate indemnity" in text


def test_money_helpers() -> None:
    assert money("12.345") == D("12.35")
    assert format_inr(D("480000")) == "INR 4,80,000"
    assert format_inr(D("1234567.5"), paise=True) == "INR 12,34,567.50"
    assert format_inr(D("999")) == "INR 999"
    assert format_inr(D("-1000")) == "-INR 1,000"
