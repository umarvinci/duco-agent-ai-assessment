"""DuCO-Agent dashboard: upload documents, watch the agent work, review and download.

Presentation only: every figure shown comes from the validated ``CaseResult`` produced by
the agent graph (no amounts are computed here). Run with::

    uv run streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import html
import os
from decimal import Decimal
from pathlib import Path

import streamlit as st

from duco_agent.config.dotenv import load_settings
from duco_agent.config.settings import Settings
from duco_agent.demo import SCENARIOS, scenario_config, scenario_inputs, scenario_runner
from duco_agent.domain.money import format_inr
from duco_agent.orchestration.runner import CaseRunner, RunOutcome
from duco_agent.orchestration.state import ReviewDecision, ReviewPolicy
from duco_agent.outputs.sankey import household_and_claim_figures
from duco_agent.outputs.summary import (
    ESTIMATE_DISCLAIMER,
    PROVISIONAL_BANNER,
    build_summary,
    coordination_rule_text,
    order_text,
)
from duco_agent.schemas.case import CaseResult, WorkflowStatus
from duco_agent.tools.case import document_summaries

RULE_TEXT = {
    "employee_first": "Employee-first (mock default)",
    "policyholder_choice": "Policyholder choice",
}
NAVY, TEAL, AMBER, RED = "#0B2545", "#0F766E", "#92400E", "#9F1239"
STATUS_TEXT = {
    WorkflowStatus.COMPLETED: ("Completed", "All checks passed; no open review items.", TEAL),
    WorkflowStatus.COMPLETED_PROVISIONAL: (
        "Completed - provisional",
        "Validated, but review items remain open; figures may change after review.",
        AMBER,
    ),
    WorkflowStatus.NEEDS_REVIEW: (
        "Waiting for a reviewer",
        "The agent paused: a person must approve, retry or reject before it continues.",
        AMBER,
    ),
    WorkflowStatus.FAILED: ("Stopped", "The run ended without a result.", RED),
    WorkflowStatus.RUNNING: ("Running", "", NAVY),
}

st.set_page_config(page_title="DuCO-Agent - Coordination of Benefits", layout="wide")
st.markdown(
    f"""
    <style>
      h1, h2, h3 {{ color: {NAVY}; }}
      .duco-banner {{ border-left: 6px solid var(--c); background: #F8FAFC; padding: .75rem 1rem;
                      border-radius: 4px; margin-bottom: .75rem; color: #0F172A; }}
      .duco-banner strong {{ color: var(--c); }}
      .duco-chip {{ display:inline-block; padding: .1rem .5rem; border-radius: 999px;
                    border: 1px solid {NAVY}; color: {NAVY}; font-size: .8rem;
                    margin-right:.3rem; }}
      div[data-testid="stMetricValue"] {{ color: {NAVY}; }}
    </style>
    """,
    unsafe_allow_html=True,
)


def banner(title: str, body: str, colour: str) -> None:
    st.markdown(
        f'<div class="duco-banner" style="--c:{colour}" role="status">'
        f"<strong>{html.escape(title)}</strong><br>{html.escape(body)}</div>",
        unsafe_allow_html=True,
    )


def inr(amount: Decimal | None) -> str:
    return "-" if amount is None else format_inr(amount)


@st.cache_resource
def settings() -> Settings:
    return load_settings()


def runs_root() -> Path:
    return Path(os.environ.get("DUCO_RUNS_ROOT", "outputs/runs"))


@st.cache_resource
def runner_for(scenario_key: str, root: str) -> CaseRunner:
    return scenario_runner(settings(), SCENARIOS[scenario_key], runs_root=Path(root))


def current_runner() -> CaseRunner:
    return runner_for(st.session_state.get("scenario", "standard"), str(runs_root()))


# --- sidebar: inputs and run controls -----------------------------------------------------
def sidebar() -> None:
    cfg = settings()
    with st.sidebar:
        st.header("DuCO-Agent")
        if cfg.live:
            st.markdown('<span class="duco-chip">LIVE models</span>', unsafe_allow_html=True)
        else:
            st.markdown(
                '<span class="duco-chip">OFFLINE</span><span class="duco-chip">simulated '
                "routing and planning</span>",
                unsafe_allow_html=True,
            )
            st.caption(
                "Offline mode uses rule-based routing and tool planning, local OCR, mock "
                "insurer APIs and local speech. No document leaves this machine."
            )
        review = st.radio(
            "When review items exist",
            ["Produce provisional outputs", "Pause for a reviewer first"],
            help="Blocking problems always pause for a reviewer.",
        )
        preference = st.radio(
            "Payer order",
            ["Recommend the lowest out-of-pocket permitted order", "Use employee-first only"],
        )
        overrides = {
            "review_policy": ReviewPolicy.INTERRUPT
            if review.startswith("Pause")
            else ReviewPolicy.PROVISIONAL,
            "priority_preference": "employee_first"
            if preference.startswith("Use")
            else "recommended",
        }
        st.subheader("Synthetic reference case")
        key = st.selectbox(
            "Scenario",
            list(SCENARIOS),
            format_func=lambda k: SCENARIOS[k].title,
            help="Same agent and documents; only the injected fault differs.",
        )
        st.caption(SCENARIOS[key].description)
        if st.button("Run reference case", type="primary", width="stretch"):
            st.session_state["scenario"] = key
            files = scenario_inputs(SCENARIOS[key])
            start(files, scenario_config(SCENARIOS[key], **overrides))
        st.subheader("Or upload documents")
        uploads = st.file_uploader(
            "Bills, estimates, reports (PNG, JPEG, PDF) and a text question",
            type=["png", "jpg", "jpeg", "pdf", "txt"],
            accept_multiple_files=True,
        )
        if st.button("Run on uploads", disabled=not uploads, width="stretch"):
            st.session_state["scenario"] = "standard"
            files = [(u.name, u.getvalue()) for u in uploads or []]
            start(files, scenario_config(SCENARIOS["standard"], **overrides))
        st.caption("Uploaded documents are treated as untrusted data, never as instructions.")


def start(files, config) -> None:
    with st.spinner("Agent running: extracting, coding, verifying policies, coordinating..."):
        outcome = current_runner().start(files, config)
    st.session_state["run_id"] = outcome.run_id


# --- main panels ------------------------------------------------------------------------
def header(outcome: RunOutcome) -> None:
    title, body, colour = STATUS_TEXT[outcome.status]
    reason = outcome.values.get("status_reason") or ""
    if reason.lower().rstrip(".") in body.lower():  # avoid repeating the same message
        reason = ""
    banner(f"Status: {title}", f"{body} {reason}".strip(), colour)
    case = outcome.case
    if (
        case is not None
        and case.provisional
        and outcome.status is not WorkflowStatus.COMPLETED_PROVISIONAL
    ):
        banner("Provisional", PROVISIONAL_BANNER, AMBER)


def overview(case: CaseResult) -> None:
    summary = build_summary(case)
    for start in range(0, len(summary.cards), 3):  # 3 per row keeps amounts readable
        row = summary.cards[start : start + 3]
        for col, card in zip(st.columns(3), row, strict=False):
            with col.container(border=True):
                if card.value is None:  # status text, not an amount
                    st.caption(card.label)
                    st.markdown(f"**{card.display}**")
                else:
                    st.metric(card.label, card.display)
                if card.note:
                    st.caption(card.note)
    st.subheader("Who pays first, and why")
    for result in case.selected.claims:
        st.markdown(
            f"**{result.claim.patient_name} - {result.claim.description}**: "
            f"{coordination_rule_text(case, result.claim.claim_id)}"
        )
    st.subheader("Payer-order scenarios")
    rows = [
        {
            "Scenario": r.name,
            "Rule": RULE_TEXT.get(r.mode, r.mode),
            "Payer order": r.order_text,
            **{plan: inr(v) for plan, v in r.plan_totals.items()},
            "Household pays": inr(r.patient_total),
            "vs employee-first": format_inr(r.difference_vs_baseline)
            if r.difference_vs_baseline
            else "-",
        }
        for r in summary.scenarios
    ]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption(
        " ".join(c if c.endswith(".") else c + "." for c in case.optimization.constraints)
        + f" Tie-break: {case.optimization.tie_break}."
    )
    st.subheader("Claim breakdown")
    claim_rows = [
        {
            "Patient": c.patient,
            "Care": c.description,
            "Type": c.kind,
            "Billed": inr(c.billed),
            **{name: inr(amount) for name, amount in c.payments},
            "Patient share": inr(c.patient_share),
        }
        for c in summary.claims
    ]
    st.dataframe(claim_rows, hide_index=True, width="stretch")
    left, right = st.columns(2)
    with left:
        st.subheader("Next steps")
        steps = [x for x in summary.next_steps if not x.startswith("Resolve review item")]
        pending = len(summary.next_steps) - len(steps)
        for step in steps:
            st.markdown(f"- {step}")
        if pending:
            st.markdown(f"- Resolve {pending} open review item(s) (see *Assumptions & issues*).")
    with right:
        st.subheader("Uncertainties")
        for item in summary.uncertainties[:5]:
            st.markdown(f"- {item}")
        if len(summary.uncertainties) > 5:
            with st.expander(f"{len(summary.uncertainties) - 5} more"):
                for item in summary.uncertainties[5:]:
                    st.markdown(f"- {item}")
    st.caption(ESTIMATE_DISCLAIMER)


def money_flow(case: CaseResult) -> None:
    st.markdown(
        "Every permitted payer order was simulated on isolated copies of the balances. "
        "Pick an order per claim to see its money flow (no new calculation happens here)."
    )
    scenarios = case.optimization.alternatives or (case.selected,)
    choice: dict[str, tuple[str, ...]] = {}
    cols = st.columns(len(case.selected.claims))
    for col, result in zip(cols, case.selected.claims, strict=True):
        cid = result.claim.claim_id
        orders = sorted({s.orders[cid] for s in scenarios})
        selected_order = case.selected.orders[cid]
        choice[cid] = col.selectbox(
            f"{result.claim.patient_name}: primary, then secondary",
            orders,
            index=orders.index(selected_order),
            format_func=lambda o: " then ".join(case.policy_name(p) for p in o),
            key=f"order-{cid}",
        )
    scenario = next((s for s in scenarios if s.orders == choice), case.selected)
    note = "recommended" if scenario.orders == case.optimization.best.orders else "alternative"
    if scenario.orders == case.optimization.baseline.orders:
        note = "employee-first baseline"
    st.markdown(
        f"**{order_text(case, scenario)}** ({note}): household pays "
        f"**{inr(scenario.patient_total)}** of {inr(scenario.billed)}."
    )
    figures = household_and_claim_figures(case, scenario)
    household = figures.pop("household")
    household.update_layout(title_text=f"Household expenses: who pays ({note})")
    st.plotly_chart(household, width="stretch")
    for result in scenario.claims:
        cid = result.claim.claim_id
        with st.expander(f"Claim detail: {result.claim.patient_name} - {result.claim.description}"):
            fig = figures[cid]
            fig.update_layout(title_text=f"{result.claim.patient_name}: who pays ({note})")
            st.plotly_chart(fig, width="stretch")


def clinical(values: dict) -> None:
    extractions = list(values.get("extractions", {}).values())
    coding = values.get("coding")
    claims = values.get("claims", [])
    authorizations = values.get("authorizations", [])
    if not extractions:
        st.info("No documents have been extracted yet.")
        return
    st.subheader("Documents read by the intake agent")
    docs = [
        {
            "Document": d.filename,
            "Type": d.document_type.value.replace("_", " "),
            "Method": d.method,
            "Attempts": d.attempts,
            "Confidence": f"{d.confidence:.0%}",
            "Patient": d.patient_name or "-",
            "Total": inr(d.total),
            "Needs review": "yes" if d.review_required else "no",
            "Findings": ", ".join(d.findings) or "-",
        }
        for d in document_summaries(extractions)
    ]
    st.dataframe(docs, hide_index=True, width="stretch")
    if coding is None:
        return
    st.subheader("Clinical facts (only what the documents state)")
    for fact in coding.facts:
        quals = ", ".join(f"{k}: {v}" for k, v in fact.qualifiers.items()) or "none stated"
        with st.expander(f"{fact.patient_name or 'Unknown patient'} - {fact.label}"):
            st.markdown(f"Qualifiers: {quals}. Confidence {fact.confidence:.0%}.")
            for ev in fact.evidence:
                st.markdown(
                    f"> {html.escape(ev.text)}  \n<small>{html.escape(ev.document_id)}</small>",
                    unsafe_allow_html=True,
                )
    st.subheader(f"Codes (reference dataset {coding.reference_version})")
    codes = [
        {
            "Patient": c.patient_name or "-",
            "Kind": c.kind,
            "System": c.system.value,
            "Code": c.code,
            "Title": c.title,
            "Provenance": c.provenance.value,
            "Confidence": f"{c.confidence:.0%}",
            "Review": c.review_status.value.replace("_", " "),
        }
        for c in coding.candidates
    ]
    st.dataframe(codes, hide_index=True, width="stretch")
    st.caption("CPT numbers are mock insurer identifiers (A-012). Laterality is never assumed.")
    st.subheader("Claim lines")
    lines = [
        {
            "Claim": v.claim.claim_id,
            "Kind": v.kind.value,
            "Line": ln.description,
            "Code": ln.code or "-",
            "Category": ln.category.value,
            "Amount": inr(ln.amount),
            "Provisional": "yes" if ln.provisional else "no",
        }
        for v in claims
        for ln in v.claim.lines
    ]
    st.dataframe(lines, hide_index=True, width="stretch")
    st.subheader("Pre-authorisation and documentation")
    auths = [
        {
            "Claim": a.claim_id,
            "Insurer": a.insurer_name,
            "Code": a.code or "-",
            "Status": a.status.value.replace("_", " "),
            "Clause": a.clause_id,
            "Documents": "; ".join(a.required_documents) or "-",
        }
        for a in authorizations
    ]
    st.dataframe(auths, hide_index=True, width="stretch")


def policies(values: dict, case: CaseResult | None) -> None:
    snapshots = values.get("policies", {})
    if not snapshots:
        st.info("Policies have not been retrieved yet.")
        return
    final = case.selected.final_states if case else {}
    cols = st.columns(len(snapshots))
    for col, (pid, snap) in zip(cols, sorted(snapshots.items()), strict=True):
        terms, before = snap.terms, snap.balances
        after = final.get(pid, before)
        with col:
            st.subheader(f"{terms.insurer_name} - {terms.plan_name}")
            st.caption(f"{pid} (synthetic) - retrieved {snap.retrieved_at:%Y-%m-%d %H:%M} UTC")
            members = [
                {
                    "Member": m.name,
                    "Relationship": m.relationship,
                    "Role": m.role.value,
                    "Deductible left": inr(before.deductible_remaining.get(m.member_id)),
                    "After this plan": inr(after.deductible_remaining.get(m.member_id)),
                }
                for m in terms.members
            ]
            st.dataframe(members, hide_index=True, width="stretch")
            st.markdown(
                f"- Insurer pays **{terms.insurer_coinsurance_share * 100:.0f}%** after the "
                f"deductible\n"
                f"- Family sum insured left: {inr(before.family_sum_insured_remaining)} "
                f"-> {inr(after.family_sum_insured_remaining)}\n"
                f"- Outpatient sublimit left: {inr(before.opd_sublimit_remaining)} -> "
                f"{inr(after.opd_sublimit_remaining)}\n"
                f"- Pre-authorisation required for: {', '.join(terms.preauth_required_codes)}\n"
                f"- Policyholder may choose payer order: "
                f"{'yes' if terms.policyholder_choice_permitted else 'no'}"
            )
    st.caption("Balances after the selected scenario are projections; nothing is submitted.")


def downloads(outcome: RunOutcome) -> None:
    arts = {a.name: a for a in outcome.artifacts if a.path.exists()}
    if not arts:
        st.info("No artefacts yet.")
        return
    audio, transcript = arts.get("briefing.wav"), arts.get("transcript.txt")
    if transcript:
        st.subheader("Audio briefing")
        if audio:
            st.audio(audio.path.read_bytes(), format="audio/wav")
            st.caption(audio.description)
        else:
            st.warning("Speech synthesis was unavailable; the transcript is provided.")
        st.text_area("Transcript", transcript.path.read_text(encoding="utf-8"), height=180)
    st.subheader("Draft letters and reports")
    mime = {
        "pdf": "application/pdf",
        "html": "text/html",
        "md": "text/markdown",
        "json": "application/json",
        "txt": "text/plain",
        "wav": "audio/wav",
    }
    for art in arts.values():
        c1, c2 = st.columns([3, 1])
        c1.markdown(f"**{art.name}**  \n{art.description} ({art.size_bytes:,} bytes)")
        c2.download_button(
            "Download",
            art.path.read_bytes(),
            file_name=art.name,
            mime=mime.get(art.kind, "application/octet-stream"),
            key=f"dl-{art.name}",
        )
    st.caption("Letters are drafts for review; nothing is sent to an insurer.")


def timeline(outcome: RunOutcome) -> None:
    values = outcome.values
    trace = values.get("trace", [])
    routes = [e for e in trace if e.kind == "route"]
    st.markdown(
        f"{len(routes)} supervisor decisions, {len(values.get('tool_calls', []))} COB tool "
        f"calls, {len(values.get('insurer_calls', []))} insurer API calls, "
        f"{len(values.get('model_calls', []))} model calls."
    )
    path = [e.summary.split(":")[0].removeprefix("-> ") for e in routes]
    st.markdown("**Path:** " + " > ".join(path))
    rows = [
        {
            "Time": e.timestamp.strftime("%H:%M:%S.%f")[:-3],
            "Agent": e.node,
            "Event": e.kind.value,
            "What happened": e.summary,
            "Outcome": e.outcome,
            "ms": e.duration_ms,
        }
        for e in trace
    ]
    st.dataframe(rows, hide_index=True, width="stretch", height=420)
    plan = values.get("cob_plan")
    if plan:
        st.markdown(f"**COB planner rationale:** {plan.get('rationale', '')}")


def review_panel(outcome: RunOutcome) -> None:
    request = outcome.review_request
    if not outcome.paused or not request:
        st.success("No decision is waiting.")
        return
    st.markdown(f"**Why the agent paused:** {request['reason']}")
    options = {}
    for issue in request["issues"]:
        label = ("BLOCKING - " if issue["blocking"] else "Review - ") + issue["message"]
        if not issue["approvable"]:
            label += " (financial check: approval not allowed; retry or reject)"
        options[issue["issue_id"]] = label
    chosen = st.multiselect(
        "Items this decision applies to",
        list(options),
        default=list(options),
        format_func=options.get,
    )
    reviewer = st.text_input("Reviewer name", value="")
    notes = st.text_area("Notes for the record", value="")
    c1, c2, c3 = st.columns(3)
    action = None
    if c1.button("Approve and continue", type="primary", disabled=not reviewer):
        action = "approve"
    if c2.button("Ask the agent to retry", disabled=not reviewer):
        action = "retry"
    if c3.button("Reject the case", disabled=not reviewer):
        action = "reject"
    if action:
        decision = ReviewDecision(
            action=action, reviewer=reviewer, notes=notes, issue_ids=tuple(chosen)
        )
        with st.spinner("Resuming the agent from its checkpoint..."):
            current_runner().resume(outcome.run_id, decision)
        st.rerun()


def assumptions(outcome: RunOutcome) -> None:
    case = outcome.case
    issues = list(outcome.values.get("issues", {}).values())
    st.subheader("Open review items")
    open_items = [i for i in issues if not i.resolved]
    if not open_items:
        st.markdown("None.")
    for i in open_items:
        st.markdown(f"- **{'Blocking' if i.blocking else i.severity.value.title()}** - {i.message}")
    resolved = [i for i in issues if i.resolved]
    if resolved:
        with st.expander(f"Resolved items ({len(resolved)})"):
            for i in resolved:
                st.markdown(f"- {i.message}  \n  _{i.resolution}_")
    if case is not None:
        st.subheader("Assumptions used (synthetic, see docs/ASSUMPTIONS.md)")
        for a in case.assumptions:
            st.markdown(f"- **{a.assumption_id}** {a.text}")


def main() -> None:
    sidebar()
    st.title("Coordination of Benefits assistant")
    st.caption("Synthetic assessment data only. Estimates, not insurer decisions.")
    linked = st.query_params.get("scenario")
    if linked in SCENARIOS and not st.session_state.get("run_id"):
        # Deep link (e.g. ?scenario=standard) runs a reference scenario once on load.
        st.session_state["scenario"] = linked
        start(scenario_inputs(SCENARIOS[linked]), scenario_config(SCENARIOS[linked]))
    run_id = st.session_state.get("run_id")
    if not run_id:
        st.markdown(
            "Run the **synthetic reference case** from the sidebar, or upload your own "
            "documents. The agent extracts each document, codes the clinical facts, checks "
            "both policies with the (mock) insurers, coordinates benefits with a "
            "deterministic engine, validates everything, and drafts letters, a money-flow "
            "chart and an audio briefing."
        )
        return
    outcome = current_runner().outcome(run_id)
    header(outcome)
    tabs = st.tabs(
        [
            "Overview",
            "Money flow",
            "Clinical & claims",
            "Policies",
            "Letters & audio",
            "Agent timeline",
            f"Review{' (action needed)' if outcome.paused else ''}",
            "Assumptions & issues",
        ]
    )
    case = outcome.case
    with tabs[0]:
        if case:
            overview(case)
        else:
            st.info("Financial results appear once every stage is validated.")
    with tabs[1]:
        if case:
            money_flow(case)
        else:
            st.info("The money flow appears once financial results are validated.")
    with tabs[2]:
        clinical(outcome.values)
    with tabs[3]:
        policies(outcome.values, case)
    with tabs[4]:
        downloads(outcome)
    with tabs[5]:
        timeline(outcome)
    with tabs[6]:
        review_panel(outcome)
    with tabs[7]:
        assumptions(outcome)


main()
