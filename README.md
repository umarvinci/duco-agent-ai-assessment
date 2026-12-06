# DuCO-Agent

**An agentic, multimodal Coordination of Benefits (COB) assistant for health insurance.**
It reads a household's bills, estimates, reports and question:
- scanned PNG, photographed JPEG, PDF and text;
- it codes the clinical facts;
- it verifies two policies with mock insurer APIs;
- it decides which plan pays first;
- it delivers a reconciled financial summary, insurer-specific draft letters, an
  interactive money-flow chart and a spoken briefing.

> All people, policies, providers and documents are **synthetic** (A-001). Payments are
> estimates, not insurer decisions. Nothing is ever submitted to an insurer.

![Dashboard overview](docs/images/dashboard-overview.png)

## Quick start (offline, no API keys)
```bash
uv sync                                   # Python 3.12 env from uv.lock
uv run duco-agent demo                    # one-command demo on the reference case
uv run streamlit run app/streamlit_app.py # dashboard -> http://localhost:8501
```
System tools:
- **Tesseract** is required for OCR: `brew install tesseract` or
  `apt install tesseract-ocr`.
- **Speech** uses macOS `say` or `espeak-ng`. If neither is available, the transcript is
  still produced.

Open `http://localhost:8501/?scenario=standard` to run a scenario straight from a link.

### Live mode (optional, sends synthetic documents to OpenAI)
```bash
cp .env.example .env    # .env is gitignored and excluded from Docker builds
# edit .env and set:
#   DUCO_MODE=live
#   OPENAI_API_KEY=<your key>
#   DUCO_ALLOW_EXTERNAL_TRANSMISSION=true
#   DUCO_VISION_MODEL=gpt-4.1-2025-04-14
#   DUCO_REASONING_MODEL=gpt-4.1-mini-2025-04-14
#   DUCO_TTS_MODEL=gpt-4o-mini-tts
uv run duco-agent demo  # the first line of output says LIVE or OFFLINE
```
- The CLI, the dashboard and the API all load `./.env` at startup. Use `DUCO_ENV_FILE` to
  point to another file.
- Variables already set in your shell are never overridden.
- Without a `.env` file the app runs OFFLINE.
- LIVE mode refuses to start unless the key, the vision model and the transmission opt-in
  are all set. Configuration errors name the field that is wrong, never its value.
- The test suite ignores `.env` and your shell's LIVE variables, so it never makes paid
  calls.

With Docker, the stack runs the mock insurers as separate HTTP services, plus the API and
the dashboard:
```bash
docker compose up --build   # dashboard :8501, API :8000, insurers :8101 / :8102
```

### Expected result (reference case)
| | Plan A (Insurer1) | Plan B (Insurer2) | Household pays |
|---|---|---|---|
| Employee-first (mock default) | INR 1,06,400 | INR 3,44,000 | INR 29,600 |
| **Recommended** (Plan B primary for both, policyholder choice) | INR 1,03,500 | INR 3,50,000 | **INR 26,500** |

Total expenses are INR 4,80,000, so the recommended order saves INR 3,100.
- These values were derived by hand, line by line, in
  [`fixtures/expected/cob_golden.json`](fixtures/expected/cob_golden.json).
- Tests assert them exactly. They are never hard-coded in application code.

## What makes it agentic
A LangGraph **supervisor** routes between specialist agents. The path depends on the case:
- **intake**: extraction strategy chain, re-extraction on demand;
- **clinical coding**;
- **insurance**: insurer APIs with retries;
- **COB strategy**: a planner chooses COB tools;
- **validation**: evidence-based reflection;
- **outputs**;
- **human review**: interrupt and resume.

How a step is chosen:
- Constraints are computed from state. Validation is mandatory after every agent,
  corrections have bounded retries, and blocking issues go to a person.
- A routing policy chooses among the permitted steps: rules offline, a structured-output
  model in LIVE mode.
- Every decision, tool call, retry and correction is traced.

| Scenario (`duco-agent demo --scenario ...`) | What the agent does |
|---|---|
| `standard` | Extracts four documents, codes, verifies both policies, simulates every permitted payer order, validates and renders. The result is *provisional* while the inferred PT codes await review. |
| `extraction-failure` | OCR fails on the first pass. Validation sends the document back for **extended re-extraction** and it recovers. |
| `insurer-failure` | Insurer 2 returns HTTP 503s. The client retries with backoff, then validation has the insurance agent **re-run**. A permanent outage goes to a reviewer. |
| `financial-correction` | Insurer 1 serves stale balances. The validator **re-fetches** them, sends a refresh, and COB **recomputes**. |
| `missing-evidence` | The MRI is absent. The run **pauses** for a reviewer, then the clinical stage pauses again on unsupported procedures. |

Add `--auto-approve NAME` to approve pauses for the demo, or resume a paused run with
`duco-agent resume <run_id> --action approve|retry|reject --reviewer NAME`. You can also
use the dashboard's Review tab or `POST /v1/cases/{id}/review`. Paused runs are
checkpointed in SQLite and survive restarts.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Outputs (per run in `outputs/runs/<run_id>/artifacts/`)
| Output | Sample |
|---|---|
| Financial summary (Markdown) | [summary.md](docs/examples/summary.md) |
| Draft letters, one per insurer: pre-authorisation for Aarav's surgery and reimbursement for Priya's physiotherapy, each with a COB disclosure | [Plan B pre-auth](docs/examples/preauth_insurer2_claim-surgeon-estimate.pdf), [Plan A pre-auth](docs/examples/preauth_insurer1_claim-surgeon-estimate.pdf), [Plan B reimbursement](docs/examples/reimbursement_insurer2_claim-priya-pt-invoice.pdf), [Plan A reimbursement](docs/examples/reimbursement_insurer1_claim-priya-pt-invoice.pdf) |
| Interactive Plotly Sankey: self-contained HTML, reconciled in Decimal, with a text alternative | screenshot below |
| Audio briefing (WAV) and transcript | [transcript.txt](docs/examples/transcript.txt) |
| Canonical case, trace and metrics | [case.json](docs/examples/case.json), [trace.json](docs/examples/trace.json), [metrics.json](docs/examples/metrics.json) |

Every artefact is rendered from one validated `CaseResult`. Before release, the
validation agent re-reads each artefact from disk and checks it against the case:
amounts, hashes, the provisional banner, and no approval or laterality claims.

| Money flow (choose an order per claim) | Draft pre-authorisation letter |
|---|---|
| ![Sankey](docs/images/dashboard-money-flow.png) | ![Letter](docs/images/letter-preauth-plan-b.png) |
| **Agent timeline** | **Human review** |
| ![Timeline](docs/images/dashboard-timeline.png) | ![Review](docs/images/dashboard-review.png) |

## Accuracy and compliance
- **Decimal-only engine** (`domain/`), applied per line in this order:
  - exclusion;
  - deductible;
  - copay;
  - coinsurance, rounded half-up to the paisa (A-008);
  - OPD sublimit;
  - procedure limit;
  - family sum insured (A-005).
- **Secondary payers** apply their own deductible and coinsurance to the residual (A-017).
- **Invariants are enforced on every scenario:**
  - conservation;
  - no overpayment;
  - no duplicate indemnity;
  - limits and exclusions.
  They are also checked with Hypothesis property tests.
- **Isolated scenarios.** Actual claims are coordinated before projected ones (A-021).
  Every simulation runs on immutable copies of the balances.
- **Clinical codes** are validated against a versioned reference set and labelled
  *extracted* vs *inferred*. Laterality is never assumed. CPT numbers are mock insurer
  identifiers (A-012, A-013).
- **Uploaded text is untrusted data.** Injection attempts are flagged and block the run
  for review.

Assumptions: [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md). Decisions:
[docs/DECISIONS.md](docs/DECISIONS.md).

## Validation (what actually ran)
| Check | Result | Mode |
|---|---|---|
| `uv run pytest` (unit, property, integration, agentic, e2e, UI) | 406 passed | local (macOS, Tesseract 5.5.4, `say`) and CI (Ubuntu, espeak-ng); no model calls |
| Coverage | 96% overall; COB domain 97% | local |
| `ruff check` / `ruff format --check` / `uv lock --check` | clean | local |
| Docker image build and in-container demo | pass (CI job `docker`, PR #3) | CI only; not run locally |
| LIVE models: vision extraction, LLM routing and planning, OpenAI TTS | validated on 5 runs (see below) | LIVE, synthetic inputs only, 2026-12-06 |

The offline demo uses simulated models:
- rule-based routing and tool planning;
- local OCR;
- in-process mock insurer apps.

The test suite uses stub models and makes no paid calls.

### Live validation (2026-12-06, synthetic inputs only)
Configuration:
- `DUCO_MODE=live` and `DUCO_ALLOW_EXTERNAL_TRANSMISSION=true`;
- `DUCO_VISION_MODEL=gpt-4.1-2025-04-14`;
- `DUCO_REASONING_MODEL=gpt-4.1-mini-2025-04-14`;
- `DUCO_TTS_MODEL=gpt-4o-mini-tts`.

| Run | Path and recovery | Model calls (tokens in/out) | Result |
|---|---|---|---|
| `standard` | intake > ... > cob_strategy > validation > **human_review** (model-chosen) > outputs > validation > finalize | vision 2 (3,204/1,189), planning 1 (517/130), routing 1 (562/31), TTS 1 | completed after demo reviewer approval; 4,80,000 / 29,600 / **26,500** / saves 3,100; 29 s |
| `financial-correction` | stale balances, then `refresh_balances` correction, insurance re-run, COB recompute (planner called again), then review | vision 2, planning 2 (1,034/243), routing 1, TTS 1 | same figures after recovery; 31 s |
| Dashboard upload (4 files) | same as `standard`, then approval in the Review tab | vision 2, planning 1, routing 1, TTS 1 | same figures; Sankey, letters, audio (76 s) and downloads shown |

What the runs showed:
- **Real model calls, no silent fallback.**
  - Each run records the model id, tokens and latency. Every route records
    `decided_by: rules|llm`, and planner fallbacks are labelled in the trace.
  - The model is consulted only where the constraints permit more than one step. In these
    runs that was the review/outputs fork, and the model chose `human_review` each time.
- **Vision and the extraction chain.**
  - The surgeon estimate (JPEG) was extracted by `gpt-4.1`, at confidence 0.92.
  - On the noisy PT invoice (PNG), vision returned low confidence (0.5). The chain fell back
    to OCR plus a constrained arithmetic repair and flagged the document for review.
  - The MRI report used native PDF text.
- **Tool choice.** `gpt-4.1-mini` chose `employee_first_baseline` and `optimise_household`.
  All figures come from the Decimal engine.
- **Clinical review stays visible.** The demo approval does not confirm codes: all nine
  remain `inferred / needs_review` in the case. Letters are marked DRAFT, state that
  laterality is not documented, and include no approval claims.
- **Speech.** `briefing.wav` is a valid 24 kHz WAV of 72–78 s (checked with `afinfo`). Its
  spoken figures match the case.
- **Defects found and fixed:**
  - an incomplete COB tool plan, now caught by a validator replan (D-021);
  - a wrong duration in the streamed TTS WAV (D-022).

## Limitations
- LIVE was validated on 5 runs with one model configuration. Other models are untested.
  The offline rules are deterministic stand-ins, not a model.
- In LIVE mode the routing model tends to pause for review whenever open review items
  exist. That is a permitted, conservative choice.
- Policies, balances, COB rules and authorisation checklists are synthetic, and no
  regulation is implied (A-003). Real insurer integration is out of scope.
- OCR on the noisy PT invoice needs a constrained arithmetic repair, so it is flagged for
  review (D-010). Results can vary with the Tesseract version.
- `sankey.html` embeds plotly.js (about 5 MB) so it works offline.
- The dashboard keeps one graph per run in memory. Resuming after a restart works through
  the SQLite checkpoint.

## Development
```bash
scripts/install-hooks.sh                 # Conventional Commits, no commits/pushes to main
uv run pytest -q                         # offline suite
uv run ruff check . && uv run ruff format --check .
uv run uvicorn duco_agent.api.app:create_app --factory   # API on :8000
```
Project rules for AI-assisted development: [CLAUDE.md](CLAUDE.md) and
[.claude/](.claude/). Rubric mapping:
[docs/ASSESSMENT_TRACEABILITY.md](docs/ASSESSMENT_TRACEABILITY.md).
