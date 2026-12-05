"""Hypothesis properties for the COB engine over generated policies and claims."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from duco_agent.domain.claims import Claim, ClaimLine, ClaimStatus
from duco_agent.domain.invariants import scenario_violations
from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import (
    BenefitCategory,
    BenefitState,
    ClauseIds,
    MemberRole,
    PolicyMember,
    PolicyTerms,
    SecondaryMethod,
)
from duco_agent.domain.scenarios import employee_first_scenario, optimise

PEOPLE = ("Pat One", "Pat Two")
CLAUSES = ClauseIds(
    exclusion="E",
    deductible="D",
    copay="C",
    coinsurance="I",
    opd_sublimit="O",
    procedure_limit="P",
    sum_insured="S",
    coordination="K",
    preauthorization="A",
)
amounts = st.decimals(
    min_value=0, max_value=500000, places=2, allow_nan=False, allow_infinity=False
)
small = st.decimals(min_value=0, max_value=50000, places=2, allow_nan=False, allow_infinity=False)
shares = st.sampled_from(
    [Decimal(x) for x in ("0", "0.5", "0.7", "0.75", "0.8", "0.9", "0.95", "1")]
)


@st.composite
def policy_and_state(draw, pid: str, employee: str):
    terms = PolicyTerms(
        policy_id=pid,
        insurer_id=pid,
        insurer_name=pid,
        plan_name=pid,
        policy_year_start=date(2026, 4, 1),
        policy_year_end=date(2027, 3, 31),
        members=tuple(
            PolicyMember(
                member_id=f"{pid}{i}",
                name=n,
                relationship="self",
                role=MemberRole.EMPLOYEE if n == employee else MemberRole.DEPENDENT,
                annual_deductible=draw(small),
            )
            for i, n in enumerate(PEOPLE)
        ),
        annual_family_sum_insured=draw(amounts),
        insurer_coinsurance_share=draw(shares),
        copay_per_claim=draw(st.sampled_from([ZERO, Decimal("500.00")])),
        opd_covered=draw(st.booleans()),
        opd_annual_sublimit=draw(st.one_of(st.none(), small)),
        excluded_codes=draw(st.sampled_from([(), ("X1",)])),
        secondary_method=draw(st.sampled_from(list(SecondaryMethod))),
        credit_other_payer_deductible=draw(st.booleans()),
        clauses=CLAUSES,
    )
    state = BenefitState(
        policy_id=pid,
        policy_year_start=terms.policy_year_start,
        family_sum_insured_remaining=draw(amounts),
        opd_sublimit_remaining=draw(small) if terms.opd_annual_sublimit is not None else None,
        deductible_remaining={m.member_id: draw(small) for m in terms.members},
    )
    return terms, state


@st.composite
def claims(draw):
    out = []
    for i, person in enumerate(draw(st.lists(st.sampled_from(PEOPLE), min_size=1, max_size=3))):
        n = draw(st.integers(1, 3))
        out.append(
            Claim(
                claim_id=f"c{i}",
                patient_name=person,
                status=draw(st.sampled_from(list(ClaimStatus))),
                service_date=date(2026, 5, 1 + i),
                lines=tuple(
                    ClaimLine(
                        line_id=str(j),
                        description=f"l{j}",
                        amount=draw(amounts),
                        code=draw(st.sampled_from([None, "X1", "29888"])),
                        category=draw(st.sampled_from(list(BenefitCategory))),
                    )
                    for j in range(n)
                ),
            )
        )
    return out


case = st.tuples(policy_and_state("PA", PEOPLE[0]), policy_and_state("PB", PEOPLE[1]), claims())
FAST = settings(
    max_examples=150, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow]
)


def _setup(data):
    (pa, sa), (pb, sb), cs = data
    return {"PA": pa, "PB": pb}, {"PA": sa, "PB": sb}, cs


@FAST
@given(case)
def test_conservation_non_negativity_and_limits(data) -> None:
    policies, states, cs = _setup(data)
    s = employee_first_scenario(cs, policies, states)  # also runs check_scenario
    assert scenario_violations(s, policies) == []
    for c in s.claims:
        insurers = sum((p.paid for p in c.payers), ZERO)
        assert insurers + c.patient_responsibility == c.billed
        assert insurers <= c.billed  # no duplicate reimbursement
        assert all(v >= 0 for v in c.patient_by_line.values())
        for p in c.payers:
            assert all(ln.paid >= 0 and ln.paid <= ln.benefit_before_limits for ln in p.lines)
    for pid, policy in policies.items():
        paid = s.paid_by(pid)
        assert paid <= states[pid].family_sum_insured_remaining  # same policy year
        final = s.final_states[pid]
        assert final.family_sum_insured_remaining >= 0
        assert all(v >= 0 for v in final.deductible_remaining.values())
        if policy.opd_annual_sublimit is not None:
            assert final.opd_sublimit_remaining >= 0


@FAST
@given(case)
def test_simulation_isolation_and_idempotency(data) -> None:
    policies, states, cs = _setup(data)
    before = {k: v.model_dump() for k, v in states.items()}
    first = optimise(cs, policies, states)
    second = optimise(cs, policies, states)
    assert first == second
    assert {k: v.model_dump() for k, v in states.items()} == before


@FAST
@given(case)
def test_optimiser_feasible_and_no_worse_than_baseline(data) -> None:
    policies, states, cs = _setup(data)
    result = optimise(cs, policies, states)
    assert result.best.patient_total <= result.baseline.patient_total
    assert result.savings == result.baseline.patient_total - result.best.patient_total
    assert result.best.patient_total == min(s.patient_total for s in result.alternatives)
    assert result.baseline.order_key in {s.order_key for s in result.alternatives}
    assert scenario_violations(result.best, policies) == []
