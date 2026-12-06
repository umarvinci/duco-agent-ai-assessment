"""Financial invariants, checked independently of the code that produced the numbers.

Every scenario passes through ``check_scenario`` before it is returned, and the agent's
validation step re-runs it on whatever result reaches it (a result is never trusted just
because it came from the engine).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from duco_agent.domain.adjudication import ClaimResult, StepKind
from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import BenefitCategory, BenefitState, PolicyTerms

if TYPE_CHECKING:
    from duco_agent.domain.scenarios import ScenarioResult


class InvariantViolation(ValueError):
    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = tuple(violations)


def claim_violations(result: ClaimResult, policies: Mapping[str, PolicyTerms]) -> list[str]:
    out: list[str] = []
    cid = result.claim.claim_id
    lines = {ln.line_id: ln for ln in result.claim.lines}
    residual = {lid: ln.amount for lid, ln in lines.items()}
    for payer in result.payers:
        if payer.policy_id not in policies:
            out.append(f"{cid}: unknown policy {payer.policy_id}")
        before, after = payer.state_before, payer.state_after
        opd_paid = ZERO
        for lp in payer.lines:
            line = lines[lp.line_id]
            values = (lp.base, lp.deductible, lp.copay, lp.benefit_before_limits, lp.paid)
            if any(v < 0 for v in values):
                out.append(f"{cid}/{lp.line_id}/{payer.policy_id}: negative amount")
            if lp.paid > residual[lp.line_id]:
                out.append(
                    f"{cid}/{lp.line_id}: {payer.policy_id} paid {lp.paid} above the unpaid "
                    f"balance {residual[lp.line_id]} (duplicate indemnity)"
                )
            if lp.paid > lp.benefit_before_limits:
                out.append(f"{cid}/{lp.line_id}: {payer.policy_id} paid above its own benefit")
            if lp.excluded_reason and lp.paid:
                out.append(f"{cid}/{lp.line_id}: excluded line paid by {payer.policy_id}")
            residual[lp.line_id] -= lp.paid
            if line.category is BenefitCategory.OPD:
                opd_paid += lp.paid
        credited = before.deductible_remaining.get(
            payer.member_id, ZERO
        ) - after.deductible_remaining.get(payer.member_id, ZERO)
        has_credit = any(
            e.step is StepKind.DEDUCTIBLE_CREDIT and e.policy_id == payer.policy_id
            for e in result.ledger
        )
        if not has_credit and credited != payer.deductible_applied:
            out.append(
                f"{cid}/{payer.policy_id}: deductible balance does not match deductible applied"
            )
        if after.family_sum_insured_remaining != before.family_sum_insured_remaining - payer.paid:
            out.append(f"{cid}/{payer.policy_id}: sum insured balance does not match payments")
        if before.opd_sublimit_remaining is not None and (
            after.opd_sublimit_remaining != before.opd_sublimit_remaining - opd_paid
        ):
            out.append(f"{cid}/{payer.policy_id}: OPD sublimit balance does not match payments")
    for lid, line in lines.items():
        paid = sum((lp.paid for p in result.payers for lp in p.lines if lp.line_id == lid), ZERO)
        patient = result.patient_by_line.get(lid)
        if patient is None or patient < 0 or paid + patient != line.amount:
            out.append(f"{cid}/{lid}: line does not reconcile (billed {line.amount})")
    insurer_total = sum((p.paid for p in result.payers), ZERO)
    if insurer_total + result.patient_responsibility != result.billed:
        out.append(
            f"{cid}: conservation failed: billed {result.billed} != insurers {insurer_total} "
            f"+ patient {result.patient_responsibility}"
        )
    return out


def scenario_violations(scenario: ScenarioResult, policies: Mapping[str, PolicyTerms]) -> list[str]:
    out: list[str] = []
    latest: dict[str, BenefitState] = dict(scenario.initial_states)
    for result in scenario.claims:
        out.extend(claim_violations(result, policies))
        for payer in result.payers:
            prior = latest[payer.policy_id]
            reset = payer.state_before.policy_year_start != prior.policy_year_start
            if not reset and payer.state_before != prior:
                out.append(
                    f"{result.claim.claim_id}/{payer.policy_id}: balances changed between claims "
                    "outside adjudication"
                )
            latest[payer.policy_id] = payer.state_after
    if latest != dict(scenario.final_states):
        out.append("final balances do not match the adjudicated claims")
    for pid, state in scenario.final_states.items():
        if state.family_sum_insured_remaining < 0:
            out.append(f"{pid}: family sum insured exceeded")
        if state.opd_sublimit_remaining is not None and state.opd_sublimit_remaining < 0:
            out.append(f"{pid}: OPD sublimit exceeded")
    return out


def check_scenario(scenario: ScenarioResult, policies: Mapping[str, PolicyTerms]) -> None:
    violations = scenario_violations(scenario, policies)
    if violations:
        raise InvariantViolation(violations)
