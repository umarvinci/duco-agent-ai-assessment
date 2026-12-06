"""Deterministic line-level adjudication and coordination of benefits.

Order of cost-sharing steps for one payer on one line (A-005, configured per policy):
  exclusion -> deductible -> copayment -> coinsurance (rounded, A-008)
  -> OPD sublimit -> procedure limit -> family sum insured
The base a payer adjudicates is the amount still unpaid on the line when its turn comes
(residual adjudication, A-017), or for BENEFIT_CAP policies its own benefit on the full
line capped at that residual. Inputs are never mutated; new balances are returned.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from duco_agent.domain.claims import Claim, ClaimLine
from duco_agent.domain.money import ZERO, round_money
from duco_agent.domain.policy import (
    BenefitCategory,
    BenefitState,
    PolicyTerms,
    SecondaryMethod,
    annual_reset,
)

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class CoverageError(ValueError):
    """The requested payer order is not possible (patient not a member, unknown policy)."""


class StepKind(StrEnum):
    EXCLUSION = "exclusion"
    DEDUCTIBLE = "deductible"
    DEDUCTIBLE_CREDIT = "deductible_credit"
    COPAY = "copay"
    COINSURANCE = "coinsurance"
    OPD_SUBLIMIT = "opd_sublimit"
    PROCEDURE_LIMIT = "procedure_limit"
    SUM_INSURED = "sum_insured"
    BENEFIT_CAP = "benefit_cap"
    POLICY_YEAR_RESET = "policy_year_reset"


class LedgerEntry(BaseModel):
    """One traceable rule step: which clause turned which input into which output."""

    model_config = _FROZEN

    claim_id: str
    line_id: str | None
    policy_id: str
    payer_rank: int
    step: StepKind
    clause_id: str
    description: str
    amount_in: Decimal
    amount_out: Decimal
    assumption_ids: tuple[str, ...] = ()


class LinePayment(BaseModel):
    model_config = _FROZEN

    line_id: str
    base: Decimal  # amount this payer adjudicated (residual for secondaries)
    deductible: Decimal = ZERO
    copay: Decimal = ZERO
    benefit_before_limits: Decimal = ZERO  # after coinsurance
    limit_reduction: Decimal = ZERO
    paid: Decimal = ZERO
    excluded_reason: str | None = None


class PayerResult(BaseModel):
    model_config = _FROZEN

    policy_id: str
    insurer_name: str
    member_id: str
    rank: int  # 1 = primary
    method: SecondaryMethod | None  # None for the primary payer
    lines: tuple[LinePayment, ...]
    state_before: BenefitState
    state_after: BenefitState

    @property
    def paid(self) -> Decimal:
        return sum((ln.paid for ln in self.lines), ZERO)

    @property
    def deductible_applied(self) -> Decimal:
        return sum((ln.deductible for ln in self.lines), ZERO)


class ClaimResult(BaseModel):
    model_config = _FROZEN

    claim: Claim
    order: tuple[str, ...]
    payers: tuple[PayerResult, ...]
    patient_by_line: dict[str, Decimal]
    ledger: tuple[LedgerEntry, ...]

    @property
    def billed(self) -> Decimal:
        return self.claim.billed

    @property
    def patient_responsibility(self) -> Decimal:
        return sum(self.patient_by_line.values(), ZERO)

    def paid_by(self, policy_id: str) -> Decimal:
        return sum((p.paid for p in self.payers if p.policy_id == policy_id), ZERO)


def exclusion_reason(policy: PolicyTerms, line: ClaimLine) -> str | None:
    if line.code and line.code in policy.excluded_codes:
        return f"code {line.code} excluded by {policy.clauses.exclusion}"
    if line.category is BenefitCategory.OPD and not policy.opd_covered:
        return f"outpatient services not covered ({policy.clauses.exclusion})"
    return None


def _year_end(start: date) -> date:
    return start.replace(year=start.year + 1) - timedelta(days=1)


def state_for_claim(policy: PolicyTerms, state: BenefitState, claim: Claim) -> BenefitState:
    """Balances that apply on the claim's service date, resetting for a later policy year.

    The window follows the balances' own policy year, so several claims in a new year
    share one reset. A claim without a date (planned surgery, date to be confirmed) is
    assumed to fall in the current policy year (A-019).
    """
    day = claim.service_date
    if day is None or day <= _year_end(state.policy_year_start):
        return state
    start = state.policy_year_start
    while _year_end(start) < day:
        start = start.replace(year=start.year + 1)
    return annual_reset(policy, start)


class _Payer:
    """Mutable working balances for one payer while it adjudicates one claim."""

    def __init__(self, policy: PolicyTerms, state: BenefitState, member_id: str) -> None:
        self.policy = policy
        self.member_id = member_id
        self.deductible = state.deductible_remaining.get(member_id, ZERO)
        self.copay = policy.copay_per_claim
        self.opd = state.opd_sublimit_remaining
        self.sum_insured = state.family_sum_insured_remaining
        self.procedure_used: dict[str, Decimal] = {}

    def snapshot(self, state: BenefitState) -> BenefitState:
        deductibles = dict(state.deductible_remaining)
        deductibles[self.member_id] = self.deductible
        return state.model_copy(
            update={
                "family_sum_insured_remaining": self.sum_insured,
                "opd_sublimit_remaining": self.opd,
                "deductible_remaining": deductibles,
            }
        )


def _adjudicate_line(
    payer: _Payer,
    claim: Claim,
    line: ClaimLine,
    base: Decimal,
    rank: int,
    ledger: list[LedgerEntry],
    *,
    cap: Decimal | None = None,
) -> LinePayment:
    policy, clauses = payer.policy, payer.policy.clauses

    def log(step: StepKind, clause: str, text: str, amount_in: Decimal, out: Decimal) -> None:
        ledger.append(
            LedgerEntry(
                claim_id=claim.claim_id,
                line_id=line.line_id,
                policy_id=policy.policy_id,
                payer_rank=rank,
                step=step,
                clause_id=clause,
                description=text,
                amount_in=amount_in,
                amount_out=out,
                assumption_ids=policy.assumption_ids,
            )
        )

    reason = exclusion_reason(policy, line)
    if reason:
        log(StepKind.EXCLUSION, clauses.exclusion, reason, base, ZERO)
        return LinePayment(line_id=line.line_id, base=base, excluded_reason=reason)

    deductible = min(payer.deductible, base)
    payer.deductible -= deductible
    after_deductible = base - deductible
    if deductible:
        log(
            StepKind.DEDUCTIBLE,
            clauses.deductible,
            f"deductible applied {deductible}; remaining deductible {payer.deductible}",
            base,
            after_deductible,
        )
    copay = min(payer.copay, after_deductible)
    payer.copay -= copay
    after_copay = after_deductible - copay
    if copay:
        log(StepKind.COPAY, clauses.copay, f"copayment {copay}", after_deductible, after_copay)
    benefit = round_money(after_copay * policy.insurer_coinsurance_share)
    log(
        StepKind.COINSURANCE,
        clauses.coinsurance,
        f"insurer share {policy.insurer_coinsurance_share} of {after_copay}",
        after_copay,
        benefit,
    )

    paid = benefit
    if cap is not None and cap < paid:
        log(StepKind.BENEFIT_CAP, clauses.coordination, f"capped at residual {cap}", paid, cap)
        paid = cap
    if line.category is BenefitCategory.OPD and payer.opd is not None and payer.opd < paid:
        log(
            StepKind.OPD_SUBLIMIT,
            clauses.opd_sublimit,
            f"OPD sublimit {payer.opd}",
            paid,
            payer.opd,
        )
        paid = payer.opd
    limit = policy.procedure_limits.get(line.code or "")
    if limit is not None:
        available = max(ZERO, limit - payer.procedure_used.get(line.code or "", ZERO))
        if available < paid:
            log(
                StepKind.PROCEDURE_LIMIT,
                clauses.procedure_limit,
                f"procedure limit {limit}",
                paid,
                available,
            )
            paid = available
    if payer.sum_insured < paid:
        log(
            StepKind.SUM_INSURED,
            clauses.sum_insured,
            f"family sum insured remaining {payer.sum_insured}",
            paid,
            payer.sum_insured,
        )
        paid = payer.sum_insured

    payer.sum_insured -= paid
    if line.category is BenefitCategory.OPD and payer.opd is not None:
        payer.opd -= paid
    if limit is not None and line.code:
        payer.procedure_used[line.code] = payer.procedure_used.get(line.code, ZERO) + paid
    return LinePayment(
        line_id=line.line_id,
        base=base,
        deductible=deductible,
        copay=copay,
        benefit_before_limits=benefit,
        limit_reduction=benefit - paid,
        paid=paid,
    )


def adjudicate_payer(
    policy: PolicyTerms,
    state: BenefitState,
    claim: Claim,
    residual: Mapping[str, Decimal],
    rank: int,
    *,
    primary_deductible: Decimal = ZERO,
) -> tuple[PayerResult, list[LedgerEntry]]:
    """Adjudicate one payer's share of a claim against the residual balance per line."""
    member = policy.member_for(claim.patient_name)
    if member is None:
        raise CoverageError(f"{claim.patient_name} is not a member of {policy.policy_id}")
    ledger: list[LedgerEntry] = []
    start = state_for_claim(policy, state, claim)
    if start is not state:
        ledger.append(
            LedgerEntry(
                claim_id=claim.claim_id,
                line_id=None,
                policy_id=policy.policy_id,
                payer_rank=rank,
                step=StepKind.POLICY_YEAR_RESET,
                clause_id=policy.clauses.deductible,
                description=f"new policy year from {start.policy_year_start}",
                amount_in=state.family_sum_insured_remaining,
                amount_out=start.family_sum_insured_remaining,
            )
        )
    payer = _Payer(policy, start, member.member_id)
    method = None if rank == 1 else policy.secondary_method

    if rank > 1 and policy.credit_other_payer_deductible and primary_deductible:
        credit = min(payer.deductible, primary_deductible)
        payer.deductible -= credit
        ledger.append(
            LedgerEntry(
                claim_id=claim.claim_id,
                line_id=None,
                policy_id=policy.policy_id,
                payer_rank=rank,
                step=StepKind.DEDUCTIBLE_CREDIT,
                clause_id=policy.clauses.deductible,
                description=f"credit for deductible borne under the primary payer: {credit}",
                amount_in=payer.deductible + credit,
                amount_out=payer.deductible,
            )
        )

    lines = []
    for line in claim.lines:
        remaining = residual[line.line_id]
        if method is SecondaryMethod.BENEFIT_CAP:
            lines.append(
                _adjudicate_line(payer, claim, line, line.amount, rank, ledger, cap=remaining)
            )
        else:
            lines.append(_adjudicate_line(payer, claim, line, remaining, rank, ledger))
    result = PayerResult(
        policy_id=policy.policy_id,
        insurer_name=policy.insurer_name,
        member_id=member.member_id,
        rank=rank,
        method=method,
        lines=tuple(lines),
        state_before=start,
        state_after=payer.snapshot(start),
    )
    return result, ledger


def coordinate_claim(
    claim: Claim,
    order: Sequence[str],
    policies: Mapping[str, PolicyTerms],
    states: Mapping[str, BenefitState],
) -> tuple[ClaimResult, dict[str, BenefitState]]:
    """Run the payers in ``order`` over one claim. Returns the result and new balances."""
    if len(set(order)) != len(order):
        raise CoverageError("a policy cannot appear twice in one payer order")
    residual = {line.line_id: line.amount for line in claim.lines}
    new_states = dict(states)
    payers: list[PayerResult] = []
    ledger: list[LedgerEntry] = []
    primary_deductible = ZERO
    for rank, policy_id in enumerate(order, start=1):
        if policy_id not in policies or policy_id not in states:
            raise CoverageError(f"unknown policy {policy_id}")
        result, steps = adjudicate_payer(
            policies[policy_id],
            new_states[policy_id],
            claim,
            residual,
            rank,
            primary_deductible=primary_deductible,
        )
        if rank == 1:
            primary_deductible = result.deductible_applied
        for line in result.lines:
            residual[line.line_id] -= line.paid
        new_states[policy_id] = result.state_after
        payers.append(result)
        ledger.extend(steps)
    claim_result = ClaimResult(
        claim=claim,
        order=tuple(order),
        payers=tuple(payers),
        patient_by_line=residual,
        ledger=tuple(ledger),
    )
    return claim_result, new_states


__all__ = [
    "ClaimResult",
    "CoverageError",
    "LedgerEntry",
    "LinePayment",
    "PayerResult",
    "StepKind",
    "adjudicate_payer",
    "coordinate_claim",
    "exclusion_reason",
    "state_for_claim",
]
