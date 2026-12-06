# Decisions

Lightweight ADR log. Status: `accepted`, `proposed`, `superseded`.

## D-001 Python 3.12 with uv and Ruff (accepted)
Reproducible environments via `uv.lock`; Ruff for lint and format; pytest for tests.

## D-002 LangGraph for orchestration (accepted)
Typed state, conditional edges, checkpointing and `interrupt()` support the agentic
criteria (routing, repair loops, human review) directly. Implemented with
`langgraph` 1.2 and `langgraph-checkpoint-sqlite` (see D-013 to D-016).

## D-003 Deterministic Decimal COB engine separate from LLM (accepted)
All monetary results come from a pure domain engine with enforced invariants. LLMs never
produce financial figures. Enables golden and property-based tests.

## D-004 Pydantic v2 for all boundary data (accepted)
LLM structured outputs, extraction results, policies and API payloads are validated
models; `extra="forbid"` for domain objects.

## D-005 Layered guardrails for Git rules (accepted)
1. `.githooks/` via `core.hooksPath` (installed by `scripts/install-hooks.sh`).
2. Claude Code PreToolUse guard `.claude/hooks/guard_bash.py` plus `settings.json`
   deny/ask rules.
3. GitHub branch protection: would be authoritative, but is unavailable on the
   current plan (see D-006).

Limitation: local hooks can be skipped with `--no-verify` or by not installing them,
and the guard parses commands, so obfuscated commands can evade it. Only server-side
protection is enforceable.

## D-006 GitHub branch protection for `main` (accepted: unavailable on current plan)
Checked 2026-12-04 (read-only API): the repository is private and the viewer is an admin, but
`GET .../branches/main/protection` and `GET .../rulesets` both return HTTP 403
"Upgrade to GitHub Pro or make this repository public". The repository **stays private**;
visibility will not be changed to obtain protection.
Consequence: no server-side enforcement exists. The rules rely on D-005 local guardrails
plus owner review. These stop accidents, not a deliberate `--no-verify` or a clone without
hooks. If the owner upgrades the plan, enable on `main`: require a pull request before
merging, require status check `checks` (workflow `ci`) to pass and branches to be up to
date, block force pushes and deletions, and include administrators.

## D-007 Bootstrapping `main` in an empty repository (accepted, done by owner)
The remote had no commits, so there was no `main` to target. Claude must not push to
`main`. The foundation branch therefore starts with an empty root commit
(`chore: initialize repository`). The owner creates `main` at that root commit, so the
PR contains only the foundation work and history stays linear:
`gh api repos/umarvinci/duco-agent-ai-assessment/git/refs -f ref=refs/heads/main -f sha=<root-sha>`,
then sets `main` as the default branch if GitHub did not.

## D-008 Phase numbering and package layout (accepted)
The brief's Phase 1 (foundation) is PR #1; Phase 2 is `feature/intake-agent`. The code
lives in `src/duco_agent/` (`uv_build` backend). Layers map to packages as follows:
- domain: `schemas`, `validation`, `clinical`
- infrastructure: `extraction`, `providers`
- configuration: `config`
- test and demo inputs only: `synthetic`

## D-009 Content-based extraction strategy chain with validation-driven retry (accepted)
The document type is decided by content signals, never by file name.
- Strategy order: text → native PDF text → [vision LLM, LIVE only] → OCR standard →
  OCR binarised → OCR alternative layout.
- The chain is capped at `max_extraction_attempts` (default 3).
- Each attempt is validated. Missing fields, arithmetic or total mismatches and low
  confidence trigger the next strategy.
- Every attempt is recorded for the trace, and the best-ranked attempt is kept.

## D-010 Constrained arithmetic repair as last resort (accepted)
Repair runs only after every strategy has failed. A line amount is replaced by
quantity × rate only when two conditions hold together:
1. exactly one line is internally inconsistent, and
2. the substitution reconciles exactly with a confidently read stated total.

The value becomes INFERRED/NEEDS_REVIEW with both evidences kept, and the document is
routed to human review. This handles the official invoice's scan streak, where OCR reads
`15,000.00` as `15,009.00`.

## D-011 OCR through the Tesseract CLI behind an `OcrEngine` Protocol (accepted)
Tesseract is called as a subprocess with TSV output (no pytesseract), with a timeout and
word confidences. Recovery tests inject `ScriptedOcr`, so they are deterministic. CI
installs `tesseract-ocr`, and `DUCO_REQUIRE_TESSERACT=1` makes the real-OCR tests fail
rather than skip.

## D-012 Vision via OpenAI Responses structured outputs behind a Protocol (accepted)
`StructuredVisionModel.extract(...)` returns a Pydantic schema. The model ID comes from
`DUCO_VISION_MODEL`.
- LIVE mode requires an API key, a model ID and
  `DUCO_ALLOW_EXTERNAL_TRANSMISSION=true`.
- Quoted vision evidence is checked against the local OCR text:
  - verified: confidence 0.92
  - unverifiable: 0.75
  - contradicted: 0.5
- Provider errors fall back to OCR.
- Live calls have not been validated yet (see PROJECT_STATE).

## D-013 Supervisor routing: state-derived constraints, then a policy choice (accepted)
- `permitted_transitions(state)` encodes rules no policy can bypass:
  - validation after every agent;
  - bounded corrections;
  - review gates;
  - stage dependencies.
- A `RoutingPolicy` chooses only among the permitted nodes:
  - OFFLINE: `RulePolicy`;
  - LIVE: `LLMRoutingPolicy`, which uses structured output, sees a PHI-free summary and
    falls back to rules.
- Rejected alternatives:
  - a fixed linear chain, which is not agentic;
  - free model routing, which could skip validation or compute money.

## D-014 Validation agent as evidence-based reflection with retry budgets (accepted)
- Producing agents record results and errors; a separate validation node judges them.
- It uses independent evidence, not model self-assessment:
  - recomputed invariants;
  - re-fetched balances;
  - the insurer's own simulation;
  - artefacts read back from disk.
- Failures become `Correction`s routed to one agent, within `1 + DUCO_MAX_NODE_RETRIES`
  attempts per node. Beyond that they become blocking issues for a person.

## D-015 Human review via interrupt; approval cannot override financial checks (accepted)
- `human_review` calls `interrupt()` and resumes with a `ReviewDecision`
  (approve / retry / reject).
- Approved items are not reopened by re-validation.
- Issues routed to COB (failed financial validation) cannot be approved, only retried or
  rejected.
- Non-blocking items:
  - give provisional outputs under the default policy;
  - pause first under `ReviewPolicy.INTERRUPT` (or when the routing model chooses review).

## D-016 Mock insurers as FastAPI apps, in-process by default (accepted)
- The same app serves both modes:
  - in-process via Starlette's `TestClient`, for the offline demo and tests;
  - over HTTP via `DUCO_INSURER*_URL`, for docker compose.
- Deterministic `FaultPlan`s (503, 504, malformed bodies, stale balances, latency)
  exercise the client retries and agent recovery.
- Simulations are non-binding, and nothing is submitted.

## D-017 Outputs render only the canonical case; consistency is read back from disk (accepted)
- Summary, letters, Sankey, audio, dashboard and API format `CaseResult` and never
  recompute amounts.
- `outputs/consistency.py` re-reads the generated files and rejects:
  - mismatched figures;
  - changed hashes;
  - missing provisional banners;
  - invented approval or laterality wording.

## D-018 One consolidated feature branch and PR for phases 3 to 9 (accepted, owner-authorised)
- The owner authorised finishing the remaining phases on `feature/complete-duco-agent`,
  with one final PR to `main`.
- All other Git rules still apply:
  - no direct commits or pushes to `main`;
  - no force-push;
  - no merging by Claude;
  - the repository stays private.

## D-019 Offline speech via local engines, OpenAI TTS only in LIVE mode (accepted)
- Offline speech uses macOS `say` or `espeak-ng` behind a `TtsProvider` Protocol.
- `OpenAITts` is used only when LIVE and `DUCO_TTS_MODEL` are set.
- Every WAV is validated (RIFF header, frames, minimum duration).
- On failure the transcript is still produced and a review item is raised.

## D-020 Streamlit dashboard for the product experience (accepted)
- Streamlit gives an accessible UI in pure Python:
  - upload;
  - tabs;
  - Plotly charts;
  - audio player;
  - downloads;
  - review form.
- The dashboard resumes runs through the same `CaseRunner` as the CLI and API.
- The design meets the accessibility requirements:
  - navy and teal palette with WCAG AA contrast;
  - status always stated in words;
  - text alternatives for charts.

## D-021 Plan-completeness reflection for COB tool plans (accepted, from live validation)
- Found during LIVE validation (2026-12-06). The user asked about payment order and
  out-of-pocket for dual-covered patients, yet `gpt-4.1-mini` planned only
  `employee_first_baseline`, and validation accepted a baseline-only result.
- Fix: the validation agent now checks that the chosen tools answer the stated intents.
  - If a requested comparison is missing, it issues a `replan` correction. The validator's
    reason is passed to the planner as `state.validator_feedback`.
  - Once the budget is spent, it raises a non-blocking "Recommendation unavailable"
    warning, so the run stays provisional and the gap is never hidden.
- The planner instructions now state when `optimise_household` applies. The choice stays
  with the model; code never computes figures for it.

## D-022 LIVE speech requested as raw PCM, WAV header written locally (accepted, from live validation)
- The OpenAI streamed WAV carries placeholder chunk sizes. Our reader reported a duration
  of 89,478 s, and validation passed it.
- `OpenAITts` now requests `pcm` (24 kHz, 16-bit, mono) and writes the header with
  `wave`.
- WAV validation now rejects a header that declares more audio than the file contains.
