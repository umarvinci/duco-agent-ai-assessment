"""Payer-order rules, isolated scenario simulation and household optimisation.

Every scenario starts from the same initial balances and returns projected balances; no
input state is ever mutated (A-009). Claims are processed in treatment chronology:
completed (actual) claims before planned (projected) ones, then by service date.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from itertools import permutations, product

from pydantic import BaseModel, ConfigDict

from duco_agent.domain.adjudication import ClaimResult, CoverageError, coordinate_claim
from duco_agent.domain.claims import Claim, ClaimStatus
from duco_agent.domain.invariants import check_scenario
from duco_agent.domain.money import ZERO
from duco_agent.domain.policy import BenefitState, MemberRole, PolicyTerms

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class PriorityMode(StrEnum):
    # Assessment-specific constraint (A-003): the policy where the patient is the employee
    # pays first. A project rule, not a regulation.
    EMPLOYEE_FIRST = "employee_first"
    # Any order every covering policy permits, subject to policyholder confirmation (A-004).
    POLICYHOLDER_CHOICE = "policyholder_choice"


class DuplicateClaimError(ValueError):
    """The same claim (by id or by content) was submitted twice in one scenario."""


class ScenarioResult(BaseModel):
    model_config = _FROZEN

    name: str
    mode: PriorityMode
    orders: dict[str, tuple[str, ...]]  # claim_id -> payer order
    claims: tuple[ClaimResult, ...]
    initial_states: dict[str, BenefitState]
    final_states: dict[str, BenefitState]

    @property
    def billed(self) -> Decimal:
        return sum((c.billed for c in self.claims), ZERO)

    @property
    def patient_total(self) -> Decimal:
        return sum((c.patient_responsibility for c in self.claims), ZERO)

    def paid_by(self, policy_id: str) -> Decimal:
        return sum((c.paid_by(policy_id) for c in self.claims), ZERO)

    def claim(self, claim_id: str) -> ClaimResult:
        return next(c for c in self.claims if c.claim.claim_id == claim_id)

    @property
    def order_key(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        return tuple((c.claim.claim_id, c.order) for c in self.claims)


class OptimizationResult(BaseModel):
    model_config = _FROZEN

    baseline: ScenarioResult  # employee-first
    best: ScenarioResult  # lowest household out-of-pocket among permitted orders
    alternatives: tuple[ScenarioResult, ...]  # every permitted combination, ranked
    savings: Decimal
    constraints: tuple[str, ...]
    tie_break: str


def chronological(claims: Sequence[Claim]) -> list[Claim]:
    """Completed services first, then by service date (unknown dates last), then id."""
    return sorted(
        claims,
        key=lambda c: (
            c.status is not ClaimStatus.ACTUAL,
            c.service_date or date.max,
            c.claim_id,
        ),
    )


def covering_policies(patient_name: str, policies: Mapping[str, PolicyTerms]) -> list[str]:
    return sorted(pid for pid, p in policies.items() if p.member_for(patient_name))


def employee_first_order(patient_name: str, policies: Mapping[str, PolicyTerms]) -> tuple[str, ...]:
    """Employee policy first, then dependent coverage (ties by policy id)."""
    covering = covering_policies(patient_name, policies)
    if not covering:
        raise CoverageError(f"{patient_name} is not covered by any policy")

    def rank(pid: str) -> tuple[int, str]:
        member = policies[pid].member_for(patient_name)
        return (0 if member and member.role is MemberRole.EMPLOYEE else 1, pid)

    return tuple(sorted(covering, key=rank))


def permitted_orders(
    patient_name: str, policies: Mapping[str, PolicyTerms], mode: PriorityMode
) -> list[tuple[str, ...]]:
    baseline = employee_first_order(patient_name, policies)
    if mode is PriorityMode.EMPLOYEE_FIRST:
        return [baseline]
    if not all(policies[pid].policyholder_choice_permitted for pid in baseline):
        return [baseline]
    return [baseline, *sorted(o for o in permutations(baseline) if o != baseline)]


def run_scenario(
    name: str,
    mode: PriorityMode,
    claims: Sequence[Claim],
    orders: Mapping[str, Sequence[str]],
    policies: Mapping[str, PolicyTerms],
    states: Mapping[str, BenefitState],
) -> ScenarioResult:
    """Simulate claims in chronological order on an isolated copy of ``states``."""
    ids = [c.claim_id for c in claims]
    if len(set(ids)) != len(ids):
        raise DuplicateClaimError("a claim id appears more than once")
    prints = [c.fingerprint() for c in claims]
    if len(set(prints)) != len(prints):
        raise DuplicateClaimError("the same claim content appears under different ids")
    current = dict(states)
    results = []
    for claim in chronological(claims):
        result, current = coordinate_claim(claim, orders[claim.claim_id], policies, current)
        results.append(result)
    scenario = ScenarioResult(
        name=name,
        mode=mode,
        orders={c.claim.claim_id: c.order for c in results},
        claims=tuple(results),
        initial_states=dict(states),
        final_states=current,
    )
    check_scenario(scenario, policies)
    return scenario


def employee_first_scenario(
    claims: Sequence[Claim],
    policies: Mapping[str, PolicyTerms],
    states: Mapping[str, BenefitState],
) -> ScenarioResult:
    orders = {c.claim_id: employee_first_order(c.patient_name, policies) for c in claims}
    return run_scenario(
        "Employee-first baseline", PriorityMode.EMPLOYEE_FIRST, claims, orders, policies, states
    )


def optimise(
    claims: Sequence[Claim],
    policies: Mapping[str, PolicyTerms],
    states: Mapping[str, BenefitState],
) -> OptimizationResult:
    """Minimise total household out-of-pocket over every permitted order combination.

    Claims are optimised jointly (not greedily per claim) because they share family
    sum insured and deductible balances. Ties: fewer departures from the employee-first
    order, then lexicographic order key, so the result is deterministic.
    """
    ordered = chronological(claims)
    baseline = employee_first_scenario(ordered, policies, states)
    choices = [
        permitted_orders(c.patient_name, policies, PriorityMode.POLICYHOLDER_CHOICE)
        for c in ordered
    ]
    scenarios = []
    for combo in product(*choices):
        orders = {c.claim_id: o for c, o in zip(ordered, combo, strict=True)}
        label = "; ".join(
            f"{c.patient_name}: {' then '.join(o)}" for c, o in zip(ordered, combo, strict=True)
        )
        scenarios.append(
            run_scenario(label, PriorityMode.POLICYHOLDER_CHOICE, ordered, orders, policies, states)
        )

    def departures(s: ScenarioResult) -> int:
        return sum(s.orders[cid] != baseline.orders[cid] for cid in s.orders)

    ranked = sorted(scenarios, key=lambda s: (s.patient_total, departures(s), s.order_key))
    best = ranked[0].model_copy(update={"name": "Best permitted order (policyholder choice)"})
    constraints = (
        "Employee-first order is the assessment's mock default (A-003).",
        "Alternative orders require every covering policy to permit policyholder choice and "
        "the policyholder's confirmation (A-004).",
        "Claims are coordinated in treatment chronology: completed services before planned "
        "ones, sharing family sum insured and deductible balances.",
        "Projected payments for planned procedures depend on pre-authorisation approval and "
        "are estimates, not guarantees of insurer approval.",
    )
    return OptimizationResult(
        baseline=baseline,
        best=best,
        alternatives=tuple(ranked),
        savings=baseline.patient_total - best.patient_total,
        constraints=constraints,
        tie_break="lowest household out-of-pocket, then fewest departures from employee-first, "
        "then policy-id order",
    )
