# Architecture

> Status: **implemented** on `feature/complete-duco-agent`. Update this file when the
> implementation diverges.

## Principles
- **LLM reasons, code calculates.** Models (LIVE mode) extract, classify, route and choose
  tools. The deterministic Decimal engine in `domain/` produces every monetary figure.
- **One canonical result.** `schemas/case.py::CaseResult` feeds every output: the summary,
  letters, Sankey, audio, dashboard and API.
- **Validate everything, then reflect with evidence.** After every agent step, a validation
  agent re-checks the result against independent evidence and sends corrections back.
- **Untrusted inputs.** Document content is data, never instructions. Instruction-like
  text is flagged and blocks the run until a person looks at it.
- **Offline-first.** The full graph runs without keys or network:
  - rule policies stand in for the models;
  - local Tesseract OCR and local speech;
  - in-process mock insurer APIs.

## Layers (packages)
| Layer | Packages | Responsibility |
|---|---|---|
| domain | `domain/` | Policies, claims, adjudication, COB scenarios, optimiser, invariants, authorisation rules. Pure, no I/O. |
| infrastructure | `extraction/`, `providers/`, `insurance/` (client + mock APIs), `clinical/`, `persistence/`, `outputs/audio.py` (TTS adapters) | OCR, PDF, vision model, insurer HTTP, reference codes, checkpoints. Each sits behind a Protocol. |
| orchestration | `orchestration/` (state, routing, graph, runner, deps), `agents/`, `tools/` | The LangGraph supervisor, the specialist agents, tool registry and planners. |
| presentation | `outputs/`, `app/streamlit_app.py`, `api/`, `cli.py` | Render the validated case. Never recompute it. |

## Agent graph (generated from the compiled graph)
```mermaid
graph TD;
	__start__([start]) --> supervisor;
	supervisor -.-> intake;
	supervisor -.-> clinical_coding;
	supervisor -.-> insurance;
	supervisor -.-> cob_strategy;
	supervisor -.-> validation;
	supervisor -.-> outputs;
	supervisor -.-> human_review;
	supervisor -.-> finalize;
	intake --> supervisor;
	clinical_coding --> supervisor;
	insurance --> supervisor;
	cob_strategy --> supervisor;
	validation --> supervisor;
	outputs --> supervisor;
	human_review --> supervisor;
	finalize --> __end__([end]);
```
It is a hub-and-spoke design. Dotted edges are conditional, and the supervisor picks one
per step, so the path differs per case. This is a state machine, not a linear chain.

### How the supervisor decides (`orchestration/routing.py`)
1. **Constraints.** `permitted_transitions(state)` derives the allowed next nodes from
   state, in priority order:
   | Condition | Permitted |
   |---|---|
   | Run failed, or the step limit or timeout was reached | `finalize` |
   | A stage was just produced | `validation` (mandatory after every agent) |
   | Open corrections with retry budget left | their target agents |
   | Corrections whose budget is exhausted | `human_review` |
   | A blocking issue is open | `human_review` |
   | Next stage not yet validated | that stage's agent |
   | Only non-blocking review items before outputs | `outputs` **or** `human_review` |
   | Everything validated | `finalize` |
2. **Choice.** When more than one transition is permitted, the routing policy chooses:
   - OFFLINE uses `RulePolicy`.
   - LIVE uses `LLMRoutingPolicy`: a model returns `{next_node, reason}` as structured
     output and sees only a PHI-free state summary.
   - A choice outside the permitted set, or a model error, falls back to the rules and is
     traced.
   - Every decision is stored as a `RouteDecision`, with the permitted set and `decided_by`.

### Specialist agents (`agents/`)
| Agent | Does | Tools / services |
|---|---|---|
| intake | Extracts each upload with a strategy chain (native PDF → OCR variants → vision in LIVE → constrained repair). On a correction it re-extracts named documents in **extended** mode. Derives the user's intents. | `IntakeService`, `OcrEngine`, `StructuredVisionModel` |
| clinical_coding | Dedupes documents, codes diagnoses and procedures against the versioned reference set (extracted vs inferred), and builds claims. | `ClinicalCodingService`, `build_claims` |
| insurance | Verifies membership and retrieves terms, balances, coverage and pre-auth rules from each insurer API, with bounded retries and backoff. | `InsurerDirectory` (`HttpInsurerClient`) |
| cob_strategy | A planner chooses COB tools from the intents and coverage, then the registry validates arguments and caches by idempotency key. | `employee_first_baseline`, `optimise_household`, `simulate_custom_order`; `RulePlanner` / `LLMPlanner` |
| validation | Independent checks per stage, turning failures into **corrections** for a specific agent or **issues** for a person (see below). | invariants, insurer re-checks, consistency checker |
| outputs | Renders the summary, requested letters, Sankey and audio from the assembled `CaseResult`. | `outputs/*` |
| human_review | `interrupt()` with a review request; resumes with `ReviewDecision` (approve / retry / reject). | LangGraph checkpointer |
| finalize | Terminal status; writes `case.json`, `trace.json` and `metrics.json`. | |

### Reflection and corrective loops (`agents/validation.py`)
| Stage | Check (evidence, not self-assessment) | On failure |
|---|---|---|
| intake | Extraction failed or rejected | Correction: `re_extract_extended` |
| intake | Injection text, identity mismatch, missing report for a surgery | Blocking issue |
| clinical | Unsupported or mismatched codes, no evidence for a procedure | Blocking issue |
| clinical | Inferred codes, missing laterality | Review item |
| insurance | API errors | Correction: `retry_insurer_apis` |
| insurance | Unknown member, missing authorisation rules | Blocking issue |
| cob | Invariants re-computed on every scenario | Correction: `recompute` |
| cob | Claim lines vs document totals | Blocking issue |
| cob | **Fresh balances** re-fetched and compared with the snapshot | Correction: `refresh_balances` (then COB re-runs) |
| cob | Insurer's own non-binding simulation of the first primary claim | Blocking issue on disagreement |
| outputs | Artefacts read back from disk (PDF text, Sankey table, summary, transcript, hashes) and compared with the case; no invented approval or laterality | Correction: `regenerate` |

Retry budgets are counted per node (`1 + DUCO_MAX_NODE_RETRIES`). When a budget runs out,
the problem becomes a blocking issue for a person; it is never silently accepted.

Further guarantees:
- An agent that raises is caught at the node boundary, then retried or failed cleanly.
- A reviewer may approve review items, but **not** a failed financial check: issues
  routed to COB can only be retried or rejected.
- Approved items are never silently reopened by re-validation.

### Runtime scenarios (each is a test in `tests/agentic/`)
1. **Standard.** Intake → validation → … → outputs → validation → finalize. The result is
   *completed (provisional)* while the inferred PT codes are unreviewed.
2. **Extraction failure.** OCR fails on the first pass. Validation sends the document back
   for extended re-extraction and it recovers.
3. **Insurer failure.** HTTP 503s are retried by the client, then the agent re-runs the
   insurance step. A permanent outage hands over to a reviewer.
4. **Financial correction.** Stale balances are caught by the freshness check, refreshed,
   and COB recomputes. A tampered result is caught by the invariants and recomputed.
5. **Missing evidence.** No MRI report leads to a blocking issue at intake, then an
   independent clinical evidence gate. Each needs a reviewer's decision.

## State, persistence and observability
- `orchestration/state.py::AgentState` is a typed state:
  - dict fields merge by key;
  - logs (trace, tool, insurer and model calls) append;
  - retry counters use a resettable add reducer.
- `persistence/checkpoint.py` provides SQLite (demo) or in-memory checkpointers, with
  one thread per run. The deserialisation allow-list is explicit, including generic
  parametrisations such as `Extracted[UserIntent]`. Paused runs resume after a restart.
- `observability/trace.py`:
  - every route, tool call, retry, correction, review and status is a `TraceEvent` with
    the run id as correlation id;
  - insurer calls carry the same id in a header;
  - logs redact names, member IDs and keys.
- Artefacts per run: `outputs/runs/<run_id>/{inputs,artifacts}`, which includes `case.json`,
  `summary.md`, letters (PDF), `sankey.html`, `transcript.txt`, `briefing.wav`,
  `trace.json` and `metrics.json`.

## COB engine (domain)
- Per line, in order: exclusion → deductible → copay → coinsurance (rounded half-up to the
  paisa) → OPD sublimit → procedure limit → family sum insured (A-005, A-008).
- Secondary payers apply their own remaining deductible and coinsurance to each line's
  unpaid residual (A-017).
- Claims are coordinated chronologically, actual before projected (A-021).
- Every scenario runs on immutable, isolated balance states.
- `check_scenario` enforces conservation, no overpayment, no duplicate indemnity, limits
  and exclusions before any result leaves the engine.
- `optimise` enumerates every permitted payer order per claim and ranks by household
  out-of-pocket, then by fewest departures from employee-first, then by order key.

## Interfaces
- Dashboard: `app/streamlit_app.py`. Covers upload, scenario deep links, overview, money
  flow (pick an order per claim), clinical evidence, policies, letters & audio, agent
  timeline, review and assumptions.
- API: `api/app.py`. Endpoints for case runs, review, case JSON and artefacts.
- CLI: `duco-agent demo|run|resume`.
- Mock insurers: `insurance/api.py`, two FastAPI services. In-process by default, or
  over HTTP via `DUCO_INSURER1_URL` and `DUCO_INSURER2_URL` (docker compose).
