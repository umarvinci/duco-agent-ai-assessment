# Assessment Traceability

Maps each rubric criterion to code, tests that ran and artefacts.
- Status values:
  - `evidenced`: code, tests that ran and artefacts all exist;
  - `partial`;
  - `missing`.
- "Offline" means simulated models: rule policies, local OCR and mock insurers.
- LIVE model paths are implemented but **not validated**, because no API key was available.

| Criterion (weight) | Capability | Evidence | Status |
|---|---|---|---|
| **Agentic autonomy (40%)** | State-dependent routing (hub-and-spoke supervisor, permitted transitions + policy) | `orchestration/routing.py`, `orchestration/graph.py`; `tests/agentic/test_routing_and_recovery.py` (constraints, outputs/review choice, step limit); route traces in every run (`trace.json`) | evidenced |
| | Model-driven decisions where they matter | `LLMRoutingPolicy` and `LLMPlanner`, both structured output and constrained, with rule fallback. Stub-model tests show a model choice changing the graph path, and that rejected or unknown tools are not executed | evidenced offline; live unvalidated |
| | Tool selection and execution | `tools/registry.py`: Pydantic args, unknown tools rejected, idempotency cache. `tools/cob_tools.py`: baseline, optimise, custom order; the planner chooses from intents | evidenced |
| | Reflection, corrective loops, bounded retries | `agents/validation.py`: invariants recomputed, balance freshness re-fetch, insurer cross-simulation, artefact read-back. Corrections are budgeted per node. Covered by scenario tests 2–4, tamper, regenerate and malformed-API tests | evidenced |
| | Failure recovery | Node-boundary error handling (`guarded`) with retry and then a clean failure; client retries with backoff; OCR fault recovery | evidenced |
| | Human review, interrupt/resume, checkpointing | `agents/review.py` (approve / retry / reject; finance not overridable); SQLite checkpointer; restart-resume test; dashboard, CLI and API review | evidenced |
| | Five runtime scenarios | `tests/agentic/test_runtime_scenarios.py`; `duco-agent demo --scenario all` | evidenced |
| | Observability | `TraceEvent`s for routes, tools, retries, corrections, reviews and status; correlation id; `metrics.json`; dashboard timeline | evidenced |
| **Multimodal (20%)** | PNG (noisy scan), JPEG (photo), native PDF, text | `extraction/`; `tests/integration/test_intake_documents.py` on the official inputs, including renamed and perturbed copies | evidenced |
| | OCR fallback, extended re-extraction, constrained repair | D-009, D-010; the extraction-failure scenario | evidenced |
| | Vision extraction (LIVE) | `providers/openai_provider.py`, tested with a fake client | partial (live unvalidated) |
| | Evidence and provenance per field | `Extracted[T]` with evidence and confidence; shown in the dashboard Clinical tab and letters | evidenced |
| | Audio output | `outputs/audio.py`: local `say`/espeak-ng, WAV validated; e2e checks duration and spoken figures | evidenced |
| **Math & compliance (20%)** | Decimal COB engine, configured order | `domain/adjudication.py`; 18 rule tests; coverage 97% for `domain/` | evidenced |
| | Golden values independently derived | `fixtures/expected/cob_golden.json` (hand derivation); `tests/unit/cob/test_golden.py`; asserted again through the full graph in agentic and e2e tests | evidenced |
| | Invariants | `domain/invariants.py`; Hypothesis properties (3 × 150 examples); enforced on every scenario and re-checked by validation | evidenced |
| | EMPLOYEE_FIRST vs POLICYHOLDER_CHOICE; optimiser constraints | `domain/scenarios.py`; summary and letters state which rule decided and why | evidenced |
| | Actual vs projected, isolated state, policy-year reset, duplicates | engine tests | evidenced |
| | Clinical codes: extracted vs inferred, review status, no laterality | `clinical/`; consistency checker blocks invented laterality or approval | evidenced |
| | Pre-authorisation rules | `domain/authorization.py`, insurer `/preauthorization` | evidenced |
| **Output & usability (20%)** | Dashboard: upload, clinical evidence, policies, order selection, breakdowns, scenario comparison, Sankey, letters, audio, downloads, timeline, review, assumptions | `app/streamlit_app.py`; AppTest smoke tests; screenshots in `docs/images/` | evidenced |
| | Insurer-specific PDF letters (pre-auth, reimbursement) | `outputs/letters.py`; e2e reads PDF text; samples in `docs/examples/` | evidenced |
| | Accessible Sankey reconciled in Decimal | `outputs/sankey.py`; reconciliation tests; text alternative table | evidenced |
| | Cross-modal consistency | `outputs/consistency.py` with negative tests | evidenced |
| | One-command offline demo; Docker | `duco-agent demo`; `compose.yaml`; CI docker job | evidenced (Docker in CI only) |

Supporting work, not scored directly:
- **Security.** Uploads are untrusted. Injection is flagged even in unclassifiable files
  and blocks the run. HTML output is escaped. Artefacts are served only by recorded name.
  Logs are redacted.
- **Git safeguards and CI.** See `docs/PROJECT_STATE.md`.
