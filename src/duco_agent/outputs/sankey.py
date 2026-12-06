"""Accessible Plotly Sankey diagrams of money flow, built only from the canonical CaseResult.

Every flow amount is read from the deterministic engine's results (``paid_by``,
``patient_responsibility``, ``billed``). Flows are reconciled in ``Decimal`` before any
figure is drawn; ``float`` conversion happens only for Plotly's rendering values, and all
visible amounts (labels, hover text, data tables) are formatted from the Decimal values.
"""

from __future__ import annotations

import hashlib
import html
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import plotly.graph_objects as go
from pydantic import BaseModel, ConfigDict, field_validator

from duco_agent.domain.adjudication import ClaimResult
from duco_agent.domain.claims import ClaimStatus
from duco_agent.domain.money import ZERO, format_inr
from duco_agent.domain.scenarios import ScenarioResult
from duco_agent.schemas.case import Artifact, CaseResult

TOTAL_NODE = "Total expenses"
HOUSEHOLD_OOP_NODE = "Household out-of-pocket"
SUBTITLE = "Amounts come from the deterministic COB engine (synthetic records, not a guarantee)."

# Colour-blind-safe navy / teal / neutral palette (blue-vs-orange contrast for the patient
# share). Colour is never the only cue: every label states the role and the INR amount.
NAVY = "#1B365D"
SLATE = "#4A6382"
TEAL = "#00796B"
TEAL_LIGHT = "#4DA89B"
AMBER = "#B26B00"
NEUTRAL_BG = "#F5F7FA"
TEXT = "#1F2933"

_ROLE_WORDS = {1: "primary", 2: "secondary"}


class SankeyReconciliationError(ValueError):
    """Sankey flows do not reconcile exactly with the canonical billed amount."""


class Flow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    target: str
    amount: Decimal

    @field_validator("amount", mode="before")
    @classmethod
    def _no_float(cls, value: object) -> object:
        if isinstance(value, float):
            raise ValueError("flow amounts must be Decimal, never float")
        return value


def _plan_label(case: CaseResult, policy_id: str) -> str:
    terms = case.policies[policy_id].terms
    return f"{terms.plan_name.split(' - ')[0]} - {terms.insurer_name}"


def _role_word(rank: int) -> str:
    return _ROLE_WORDS.get(rank, f"payer {rank}")


def _claim_kind(result: ClaimResult) -> str:
    if result.claim.status is ClaimStatus.ACTUAL:
        return "completed services"
    return "planned procedure (estimate)"


def claim_label(result: ClaimResult) -> str:
    return f"{result.claim.patient_name} - {_claim_kind(result)}"


def _claim_labels(scenario: ScenarioResult) -> dict[str, str]:
    labels = {c.claim.claim_id: claim_label(c) for c in scenario.claims}
    counts: dict[str, int] = defaultdict(int)
    for label in labels.values():
        counts[label] += 1
    return {
        cid: (f"{label} ({cid})" if counts[label] > 1 else label) for cid, label in labels.items()
    }


def scenario_flows(
    case: CaseResult, scenario: ScenarioResult, claim_id: str | None = None
) -> list[Flow]:
    """Money-flow edges for the household (``claim_id=None``) or for one claim.

    Household: Total expenses -> each claim -> each paying plan / household out-of-pocket.
    One claim: claim -> each paying plan (labelled primary/secondary) / patient share.
    Zero-amount flows are omitted.
    """
    if claim_id is not None:
        result = scenario.claim(claim_id)
        source = claim_label(result)
        flows = [
            Flow(
                source=source,
                target=f"{_plan_label(case, p.policy_id)} ({_role_word(p.rank)} payer)",
                amount=p.paid,
            )
            for p in result.payers
        ]
        flows.append(
            Flow(
                source=source,
                target=f"{result.claim.patient_name} out-of-pocket",
                amount=result.patient_responsibility,
            )
        )
        return [f for f in flows if f.amount != ZERO]

    labels = _claim_labels(scenario)
    flows = []
    for result in scenario.claims:
        node = labels[result.claim.claim_id]
        flows.append(Flow(source=TOTAL_NODE, target=node, amount=result.billed))
        flows.extend(
            Flow(source=node, target=_plan_label(case, p.policy_id), amount=p.paid)
            for p in result.payers
        )
        flows.append(
            Flow(source=node, target=HOUSEHOLD_OOP_NODE, amount=result.patient_responsibility)
        )
    return [f for f in flows if f.amount != ZERO]


def _node_totals(flows: list[Flow]) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    inflow: dict[str, Decimal] = defaultdict(lambda: ZERO)
    outflow: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for f in flows:
        outflow[f.source] += f.amount
        inflow[f.target] += f.amount
    return dict(inflow), dict(outflow)


def reconcile(flows: list[Flow], billed: Decimal) -> None:
    """Check in Decimal that flows conserve money and total exactly ``billed``."""
    if not flows:
        raise SankeyReconciliationError("no flows to draw")
    problems = [
        f"flow {f.source!r} -> {f.target!r} has non-positive amount {f.amount}"
        for f in flows
        if f.amount <= ZERO
    ]
    problems += [f"flow {f.source!r} loops to itself" for f in flows if f.source == f.target]
    inflow, outflow = _node_totals(flows)
    nodes = set(inflow) | set(outflow)
    sources = sorted(n for n in nodes if n not in inflow)
    terminals = sorted(n for n in nodes if n not in outflow)
    if len(sources) != 1:
        problems.append(f"expected exactly one source node, found {sources}")
    out_of_sources = sum((outflow[n] for n in sources), ZERO)
    if out_of_sources != billed:
        problems.append(f"flows out of source total {out_of_sources}, billed is {billed}")
    into_terminals = sum((inflow[n] for n in terminals), ZERO)
    if into_terminals != billed:
        problems.append(f"flows into terminal nodes total {into_terminals}, billed is {billed}")
    for node in sorted(set(inflow) & set(outflow)):
        if inflow[node] != outflow[node]:
            problems.append(f"node {node!r}: inflow {inflow[node]} != outflow {outflow[node]}")
    if problems:
        raise SankeyReconciliationError("; ".join(problems))


def _node_colour(node: str, is_source: bool, is_terminal: bool) -> str:
    if is_source:
        return NAVY
    if not is_terminal:
        return SLATE
    if "out-of-pocket" in node:
        return AMBER
    return TEAL_LIGHT if "secondary" in node else TEAL


def _rgba(hex_colour: str, alpha: float) -> str:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha})"


def node_amounts(flows: list[Flow]) -> dict[str, Decimal]:
    """Each node's throughput (outflow for the source, inflow otherwise), in Decimal."""
    inflow, outflow = _node_totals(flows)
    order = list(dict.fromkeys(n for f in flows for n in (f.source, f.target)))
    return {n: inflow.get(n, outflow.get(n, ZERO)) for n in order}


def sankey_figure(flows: list[Flow], title: str) -> go.Figure:
    """Draw already-reconciled flows. Labels carry role and INR amount, not colour alone."""
    inflow, outflow = _node_totals(flows)
    amounts = node_amounts(flows)
    nodes = list(amounts)
    index = {n: i for i, n in enumerate(nodes)}
    colours = [_node_colour(n, n not in inflow, n not in outflow) for n in nodes]
    labels = [f"{n}: {format_inr(amounts[n])}" for n in nodes]
    figure = go.Figure(
        go.Sankey(
            arrangement="snap",
            valueformat=",.2f",
            node={
                "label": labels,
                "color": colours,
                "pad": 22,
                "thickness": 18,
                "line": {"color": TEXT, "width": 0.5},
                "customdata": [format_inr(amounts[n], paise=True) for n in nodes],
                "hovertemplate": "%{label}<br>Exact: %{customdata}<extra></extra>",
            },
            link={
                "source": [index[f.source] for f in flows],
                "target": [index[f.target] for f in flows],
                # float only for Plotly's geometry; all text comes from Decimal below.
                "value": [float(f.amount) for f in flows],
                "color": [_rgba(colours[index[f.target]], 0.35) for f in flows],
                "customdata": [
                    f"{f.source} -> {f.target}: {format_inr(f.amount, paise=True)}" for f in flows
                ],
                "hovertemplate": "%{customdata}<extra></extra>",
            },
        )
    )
    figure.update_layout(
        title={"text": title, "subtitle": {"text": SUBTITLE}, "x": 0.01, "xanchor": "left"},
        font={"family": "Inter, Segoe UI, Arial, sans-serif", "size": 13, "color": TEXT},
        paper_bgcolor=NEUTRAL_BG,
        plot_bgcolor=NEUTRAL_BG,
        margin={"l": 20, "r": 20, "t": 90, "b": 20},
        height=440,
    )
    return figure


def _figure_title(scenario: ScenarioResult, claim_id: str | None) -> str:
    if claim_id is None:
        return f"Household expenses: who pays ({scenario.name})"
    return f"{claim_label(scenario.claim(claim_id))}: who pays ({scenario.name})"


def _check_against_scenario(case: CaseResult, scenario: ScenarioResult, flows: list[Flow]) -> None:
    """Household payer nodes must equal the engine's per-policy and patient totals."""
    amounts = node_amounts(flows)
    expected = {_plan_label(case, pid): scenario.paid_by(pid) for pid in case.policies}
    expected[HOUSEHOLD_OOP_NODE] = scenario.patient_total
    for node, value in expected.items():
        if amounts.get(node, ZERO) != value:
            raise SankeyReconciliationError(
                f"node {node!r} shows {amounts.get(node, ZERO)}, engine total is {value}"
            )


def household_and_claim_figures(
    case: CaseResult, scenario: ScenarioResult | None = None
) -> dict[str, go.Figure]:
    """Reconciled figures keyed ``"household"`` and by claim id (default: selected scenario)."""
    scenario = case.selected if scenario is None else scenario
    household = scenario_flows(case, scenario)
    reconcile(household, scenario.billed)
    _check_against_scenario(case, scenario, household)
    figures = {"household": sankey_figure(household, _figure_title(scenario, None))}
    for result in scenario.claims:
        cid = result.claim.claim_id
        flows = scenario_flows(case, scenario, cid)
        reconcile(flows, result.billed)
        figures[cid] = sankey_figure(flows, _figure_title(scenario, cid))
    return figures


def _data_table(flows: list[Flow], caption: str) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(f.source)}</td><td>{html.escape(f.target)}</td>"
        f'<td class="num">{html.escape(format_inr(f.amount, paise=True))}</td></tr>'
        for f in flows
    )
    return (
        f"<details><summary>Text alternative: {html.escape(caption)}</summary>"
        f"<table><caption>{html.escape(caption)}</caption>"
        '<thead><tr><th scope="col">From</th><th scope="col">To</th>'
        f'<th scope="col">Amount</th></tr></thead><tbody>{rows}</tbody></table></details>'
    )


def _comparison_table(case: CaseResult) -> str:
    baseline, best = case.optimization.baseline, case.optimization.best
    values = [
        (_plan_label(case, pid), baseline.paid_by(pid), best.paid_by(pid)) for pid in case.policies
    ]
    values.append((HOUSEHOLD_OOP_NODE, baseline.patient_total, best.patient_total))
    rows = [
        f"<tr><th scope='row'>{html.escape(label)}</th>"
        f'<td class="num">{format_inr(base, paise=True)}</td>'
        f'<td class="num">{format_inr(opt, paise=True)}</td></tr>'
        for label, base, opt in values
    ]
    return (
        "<table><caption>Employee-first baseline vs best permitted order</caption>"
        "<thead><tr><th scope='col'>Payer</th>"
        f"<th scope='col'>{html.escape(baseline.name)}</th>"
        f"<th scope='col'>{html.escape(best.name)}</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        f"<p><strong>Potential household savings:</strong> "
        f"{format_inr(case.optimization.savings, paise=True)}. The alternative order needs "
        "policyholder confirmation and insurer acceptance; it is not a guarantee.</p>"
    )


_CSS = f"""
body {{ font-family: Inter, 'Segoe UI', Arial, sans-serif; background: {NEUTRAL_BG};
  color: {TEXT}; margin: 0 auto; max-width: 1100px; padding: 24px; line-height: 1.5; }}
h1 {{ color: {NAVY}; }} h2 {{ color: {NAVY}; border-bottom: 2px solid {TEAL}; }}
.banner {{ background: #FFF4E5; border-left: 6px solid {AMBER}; padding: 10px 14px; }}
table {{ border-collapse: collapse; margin: 8px 0 16px; background: #fff; }}
th, td {{ border: 1px solid #C9D2DC; padding: 6px 10px; text-align: left; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
section {{ background: #fff; padding: 12px 16px; margin: 16px 0; border-radius: 8px; }}
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_sankey_html(case: CaseResult, out_dir: Path) -> list[Artifact]:
    """Write one self-contained, offline HTML page (plotly.js embedded once)."""
    selected = case.selected
    figures = household_and_claim_figures(case, selected)
    plotly_js_written = False

    def render(heading: str, scenario: ScenarioResult, cid: str | None, fig: go.Figure) -> str:
        nonlocal plotly_js_written
        div = fig.to_html(
            full_html=False, include_plotlyjs=not plotly_js_written, config={"responsive": True}
        )
        plotly_js_written = True
        flows = scenario_flows(case, scenario, cid)
        return (
            f"<section aria-label='{html.escape(heading)}'><h3>{html.escape(heading)}</h3>"
            f"{div}{_data_table(flows, heading)}</section>"
        )

    parts = [render(f"Household - {selected.name}", selected, None, figures["household"])]
    parts += [
        render(f"Claim - {claim_label(c)}", selected, c.claim.claim_id, figures[c.claim.claim_id])
        for c in selected.claims
    ]
    compare_parts = [
        render(f"Household - {s.name}", s, None, household_and_claim_figures(case, s)["household"])
        for s in (case.optimization.baseline, case.optimization.best)
    ]
    banner = (
        "<p class='banner' role='note'><strong>Provisional:</strong> some inputs await human "
        "review, so these amounts may change.</p>"
        if case.provisional
        else ""
    )
    page = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>DuCO-Agent money flow - {html.escape(case.run_id)}</title>"
        f"<style>{_CSS}</style></head><body>"
        "<h1>Where the money goes</h1>"
        f"<p>{html.escape(SUBTITLE)} Total expenses: "
        f"<strong>{format_inr(selected.billed, paise=True)}</strong>. Scenario shown: "
        f"<strong>{html.escape(selected.name)}</strong>.</p>{banner}"
        f"<h2>Selected scenario</h2>{''.join(parts)}"
        f"<h2>Employee-first vs best permitted order</h2>{_comparison_table(case)}"
        f"{''.join(compare_parts)}</body></html>"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "sankey.html"
    path.write_text(page, encoding="utf-8")
    return [
        Artifact(
            name=path.name,
            kind="html",
            path=path,
            sha256=_sha256(path),
            size_bytes=path.stat().st_size,
            description="Interactive money-flow Sankey diagrams (household, per claim, "
            "employee-first vs best order)",
        )
    ]
