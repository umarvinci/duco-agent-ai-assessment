"""Plain-language financial summary built only from the canonical ``CaseResult``.

Every amount shown here is copied from the case (scenario totals, claim results, payer
payments, optimisation savings). The only arithmetic is the scenario difference versus the
employee-first baseline, an exact ``Decimal`` subtraction of two canonical totals used for
the comparison table. Amounts are INR.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from duco_agent.domain.claims import ClaimStatus
from duco_agent.domain.money import format_inr
from duco_agent.domain.scenarios import PriorityMode, ScenarioResult
from duco_agent.schemas.case import AuthorizationStatus, CaseResult

_FROZEN = ConfigDict(frozen=True, extra="forbid")

PROVISIONAL_BANNER = (
    "PROVISIONAL - open review items remain; figures may change after human review."
)
ESTIMATE_DISCLAIMER = (
    "All payments are estimates from synthetic policy terms, not guarantees of insurer "
    "approval or payment. Nothing has been submitted to any insurer."
)
ROLE_NAMES = {1: "primary", 2: "secondary"}


class SummaryCard(BaseModel):
    model_config = _FROZEN

    key: str
    label: str
    value: Decimal | None
    display: str
    note: str = ""  # status in words, so meaning never depends on colour alone


class ClaimRow(BaseModel):
    model_config = _FROZEN

    claim_id: str
    patient: str
    description: str
    kind: str = ""  # "actual" (completed care) or "projected" (planned care)
    billed: Decimal
    payments: list[tuple[str, Decimal]]  # payer display name with role, in payer order
    patient_share: Decimal


class ScenarioRow(BaseModel):
    model_config = _FROZEN

    name: str
    mode: str
    order_text: str
    plan_totals: dict[str, Decimal]  # keyed by ``CaseResult.policy_name(policy_id)``
    patient_total: Decimal
    difference_vs_baseline: Decimal  # negative: household pays less than the baseline


class FinancialSummary(BaseModel):
    model_config = _FROZEN

    cards: list[SummaryCard]
    claims: list[ClaimRow]
    scenarios: list[ScenarioRow]
    next_steps: list[str]
    uncertainties: list[str]
    provisional: bool


def inr(amount: Decimal) -> str:
    """Format INR, keeping paise only when the amount has a fractional part."""
    return format_inr(amount, paise=amount != amount.to_integral_value())


def plan_label(case: CaseResult, policy_id: str) -> str:
    """Short plan name, e.g. ``Plan A``."""
    return case.policies[policy_id].terms.plan_name.split(" - ")[0]


def role_name(rank: int) -> str:
    return ROLE_NAMES.get(rank, f"payer {rank}")


def _dedupe(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def order_text(case: CaseResult, scenario: ScenarioResult) -> str:
    parts = []
    for result in scenario.claims:
        plans = " then ".join(plan_label(case, pid) for pid in result.order)
        parts.append(f"{result.claim.patient_name}: {plans}")
    return "; ".join(parts)


def coordination_rule_text(case: CaseResult, claim_id: str) -> str:
    """Which rule decided the payer order for a claim in the selected scenario, and why."""
    selected = case.selected.orders[claim_id]
    baseline = case.baseline.orders[claim_id]
    patient = case.selected.claim(claim_id).claim.patient_name
    if case.selected_mode is PriorityMode.EMPLOYEE_FIRST:
        return (
            f"Employee-first mock rule (A-003): the policy on which {patient} is the employee "
            "pays first. This is an assessment rule, not a regulation."
        )
    if selected == baseline:
        return (
            "Employee-first order (A-003), which is also the lowest projected household "
            "out-of-pocket order among the permitted alternatives; the policyholder's "
            "confirmation is still requested (A-004)."
        )
    return (
        "Policyholder choice (A-004), pending the policyholder's confirmation: this order "
        "gives the lowest projected household out-of-pocket among the permitted orders. "
        f"Under the employee-first mock rule (A-003), {plan_label(case, baseline[0])} would "
        "pay first."
    )


def _cards(case: CaseResult) -> list[SummaryCard]:
    selected = case.selected
    status = "Provisional estimate" if case.provisional else "Estimate"
    has_projected = any(c.claim.status is ClaimStatus.PROJECTED for c in selected.claims)
    projected_note = " Includes planned-procedure estimates." if has_projected else ""
    cards = [
        SummaryCard(
            key="total_expenses",
            label="Total expenses",
            value=selected.billed,
            display=inr(selected.billed),
            note=f"{status}: completed and planned care for the household.",
        )
    ]
    for pid in sorted(case.policies):
        paid = selected.paid_by(pid)
        cards.append(
            SummaryCard(
                key=f"paid_{pid}",
                label=f"{plan_label(case, pid)} projected payment",
                value=paid,
                display=inr(paid),
                note=f"{status} from {case.policies[pid].terms.insurer_name}.{projected_note}",
            )
        )
    cards.append(
        SummaryCard(
            key="patient_out_of_pocket",
            label="Patient out-of-pocket",
            value=selected.patient_total,
            display=inr(selected.patient_total),
            note=f"{status}: household share across all claims ({selected.name}).",
        )
    )
    savings = case.optimization.savings
    if case.selected_mode is PriorityMode.POLICYHOLDER_CHOICE:
        savings_note = (
            "Lower out-of-pocket than the employee-first baseline; requires the "
            "policyholder's confirmation of payer order (A-004)."
        )
    else:
        savings_note = (
            "Available only if every policy permits policyholder choice and the "
            "policyholder confirms the alternative order (A-004)."
        )
    cards.append(
        SummaryCard(
            key="potential_savings",
            label="Potential savings",
            value=savings,
            display=inr(savings),
            note=savings_note,
        )
    )
    cards.append(_authorization_card(case))
    return cards


def _authorization_card(case: CaseResult) -> SummaryCard:
    required = _dedupe(
        f"{a.claim_id}|{a.policy_id}"
        for a in case.authorizations
        if a.status is AuthorizationStatus.REQUIRED_NOT_REQUESTED
    )
    retrospective = any(
        a.status is AuthorizationStatus.RETROSPECTIVE_REIMBURSEMENT for a in case.authorizations
    )
    if required:
        plans = _dedupe(plan_label(case, key.split("|")[1]) for key in required)
        display = "Required - not yet requested"
        note = (
            f"Pre-authorisation is required by {' and '.join(plans)} for planned care. "
            "Draft requests are prepared for provider review; nothing has been submitted "
            "and approval is not guaranteed."
        )
    else:
        display = "No pre-authorisation required"
        note = "No configured pre-authorisation requirement applies to the planned care."
    if retrospective:
        note += " Completed care is claimed as reimbursement with supporting documents."
    return SummaryCard(
        key="authorization_status",
        label="Authorization status",
        value=None,
        display=display,
        note=note,
    )


def _claim_rows(case: CaseResult) -> list[ClaimRow]:
    rows = []
    for result in case.selected.claims:
        claim = result.claim
        services = ", ".join(_dedupe(line.description for line in claim.lines))
        rows.append(
            ClaimRow(
                claim_id=claim.claim_id,
                patient=claim.patient_name,
                description=f"{claim.description}: {services}" if claim.description else services,
                kind=claim.status.value,
                billed=result.billed,
                payments=[
                    (f"{case.policy_name(p.policy_id)} ({role_name(p.rank)})", p.paid)
                    for p in result.payers
                ],
                patient_share=result.patient_responsibility,
            )
        )
    return rows


def _scenario_row(case: CaseResult, scenario: ScenarioResult, name: str) -> ScenarioRow:
    return ScenarioRow(
        name=name,
        mode=scenario.mode.value,
        order_text=order_text(case, scenario),
        plan_totals={case.policy_name(pid): scenario.paid_by(pid) for pid in sorted(case.policies)},
        patient_total=scenario.patient_total,
        difference_vs_baseline=scenario.patient_total - case.baseline.patient_total,
    )


def _scenario_rows(case: CaseResult) -> list[ScenarioRow]:
    """Baseline, best, then every other permitted order (each order shown once)."""
    baseline, best = case.baseline, case.optimization.best
    rows = [
        _scenario_row(case, baseline, baseline.name),
        _scenario_row(case, best, best.name),
    ]
    seen = {baseline.order_key, best.order_key}
    for alt in case.optimization.alternatives:
        if alt.order_key not in seen:
            seen.add(alt.order_key)
            rows.append(_scenario_row(case, alt, f"Alternative permitted order {len(rows) - 1}"))
    return rows


def _next_steps(case: CaseResult) -> list[str]:
    steps = []
    for result in case.selected.claims:
        claim = result.claim
        plans = [plan_label(case, pid) for pid in result.order]
        if claim.status is ClaimStatus.PROJECTED:
            needs = _dedupe(
                plan_label(case, a.policy_id)
                for a in case.authorizations
                if a.claim_id == claim.claim_id
                and a.status is AuthorizationStatus.REQUIRED_NOT_REQUESTED
            )
            if needs:
                steps.append(
                    f"Ask the treating provider to review, complete and sign the draft "
                    f"pre-authorisation letters for {claim.patient_name} to "
                    f"{' and '.join(needs)} before the planned procedure; approval is not "
                    "guaranteed."
                )
        else:
            steps.append(
                f"Submit {claim.patient_name}'s reimbursement claim for completed care to "
                f"{plans[0]} first"
                + (
                    f", then to {' then '.join(plans[1:])} with the primary settlement statement."
                    if len(plans) > 1
                    else "."
                )
            )
        if case.selected.orders[claim.claim_id] != case.baseline.orders[claim.claim_id]:
            steps.append(
                f"Confirm the policyholder's choice of {plans[0]} as primary payer for "
                f"{claim.patient_name} (A-004); otherwise the employee-first order applies."
            )
    steps.extend(f"Resolve review item: {issue.message}" for issue in case.open_issues)
    return _dedupe(steps)


def _uncertainties(case: CaseResult) -> list[str]:
    items: list[str] = [issue.message for issue in case.open_issues]
    for view in case.claims:
        items.extend(f"{view.claim.patient_name}: {reason}" for reason in view.provisional_reasons)
    items.extend(
        f.message for f in case.coding.findings if f.severity.value in {"warning", "error"}
    )
    for candidate in case.coding.candidates:
        items.extend(candidate.missing_information)
    if any(c.claim.status is ClaimStatus.PROJECTED for c in case.selected.claims):
        items.append(
            "Planned-procedure payments are projections that depend on pre-authorisation "
            "review; they are estimates, not guarantees of insurer approval."
        )
    return _dedupe(items)


def build_summary(case: CaseResult) -> FinancialSummary:
    return FinancialSummary(
        cards=_cards(case),
        claims=_claim_rows(case),
        scenarios=_scenario_rows(case),
        next_steps=_next_steps(case),
        uncertainties=_uncertainties(case),
        provisional=case.provisional,
    )


def _signed(amount: Decimal) -> str:
    if amount > 0:
        return f"+{inr(amount)}"
    return inr(amount)


def render_summary_markdown(case: CaseResult) -> str:
    """Professional plain-language summary (Markdown) of the selected scenario."""
    summary = build_summary(case)
    selected = case.selected
    out: list[str] = ["# Household Coordination of Benefits Summary", ""]
    if summary.provisional:
        out += [f"> **{PROVISIONAL_BANNER}**", ""]
    out += [
        f"> {ESTIMATE_DISCLAIMER}",
        "",
        f"Scenario shown: **{selected.name}**. Total expenses of {inr(selected.billed)} are "
        f"projected to be shared as follows: the insurers pay "
        + ", ".join(
            f"{plan_label(case, pid)} {inr(selected.paid_by(pid))}" for pid in sorted(case.policies)
        )
        + f", and the household pays {inr(selected.patient_total)}.",
        "",
        "## At a glance",
        "",
        "| Measure | Amount / status | Note |",
        "|---|---|---|",
    ]
    out += [f"| {c.label} | {c.display} | {c.note} |" for c in summary.cards]
    out += [
        "",
        "## Who pays what, per claim",
        "",
        "| Claim | Patient | Type | Billed | Insurer payments (in payer order) | Patient pays |",
        "|---|---|---|---|---|---|",
    ]
    for row in summary.claims:
        payments = "; ".join(f"{name}: {inr(amount)}" for name, amount in row.payments)
        kind = "Completed care" if row.kind == ClaimStatus.ACTUAL.value else "Planned (estimate)"
        out.append(
            f"| {row.description} | {row.patient} | {kind} | {inr(row.billed)} | {payments} "
            f"| {inr(row.patient_share)} |"
        )
    out += ["", "Payer order and the rule that decided it:", ""]
    for result in selected.claims:
        out.append(
            f"- **{result.claim.patient_name}**: "
            + " then ".join(plan_label(case, pid) for pid in result.order)
            + f". {coordination_rule_text(case, result.claim.claim_id)}"
        )
    plans = [case.policy_name(pid) for pid in sorted(case.policies)]
    out += [
        "",
        "## Scenario comparison",
        "",
        "| Scenario | Payer order | " + " | ".join(plans) + " | Household pays | vs baseline |",
        "|---|---|" + "---|" * len(plans) + "---|---|",
    ]
    for s in summary.scenarios:
        totals = " | ".join(inr(s.plan_totals[p]) for p in plans)
        out.append(
            f"| {s.name} | {s.order_text} | {totals} | {inr(s.patient_total)} "
            f"| {_signed(s.difference_vs_baseline)} |"
        )
    out += ["", "Constraints on the comparison:", ""]
    out += [f"- {c}" for c in case.optimization.constraints]
    out += [f"- Tie-break: {case.optimization.tie_break}.", "", "## Next steps", ""]
    out += [f"{i}. {step}" for i, step in enumerate(summary.next_steps, start=1)]
    out += ["", "## Open questions and uncertainties", ""]
    out += [f"- {item}" for item in summary.uncertainties] or ["- None recorded."]
    out += ["", "## Assumptions", ""]
    out += [f"- **{a.assumption_id}**: {a.text}" for a in case.assumptions]
    out += [
        "",
        "---",
        "",
        f"Run `{case.run_id}`. Figures come from the deterministic COB engine; these are "
        "estimates, not guarantees of insurer approval.",
        "",
    ]
    return "\n".join(out)
