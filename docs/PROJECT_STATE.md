# Project State

_Keep this file short. Update at the end of every task._

## Current phase
**Consolidated final sprint: phases 3–9** on `feature/complete-duco-agent` (D-018,
owner-authorised). The branch starts from `main` @ `5c35747`, and there is one final PR
to `main`. Phases 1–2 were merged earlier as PR #1 and PR #2.

## Done (this branch)
- Mock insurer APIs, with typed clients, retries and fault injection.
- Decimal COB engine and optimiser, with independently verified golden values.
- LangGraph supervisor:
  - specialist agents;
  - validation and reflection with budgeted corrections;
  - human review via interrupt;
  - SQLite checkpoints;
  - traces.
- Five runtime scenarios.
- Outputs: summary, insurer PDFs, Sankey and audio, plus a cross-modal consistency checker.
- Interfaces: Streamlit dashboard, CLI (`duco-agent`), FastAPI backend, Docker and compose.
- CI: speech engine required, coverage, Docker job.
- Docs: README, ARCHITECTURE, ASSUMPTIONS A-016–A-022, DECISIONS D-013–D-020,
  traceability, screenshots, samples.

## Next
1. Owner: review PR #3 and merge it (**merge gate**; Claude never merges).
2. Owner: rotate the OpenAI API key used for LIVE validation, since it was shared in a
   chat session. It is not stored in the repository.

## Blockers / awaiting owner
- Merge of the final PR.
- Branch protection is unavailable on the current plan (D-006).

## Known limitations
- LIVE was validated on 2026-12-06 on synthetic inputs only, in 5 runs. Models:
  - vision: `gpt-4.1-2025-04-14`;
  - routing and planning: `gpt-4.1-mini-2025-04-14`;
  - speech: `gpt-4o-mini-tts`.
  The figures reconcile with the golden values. Details are in the README section
  "Live validation".
- In LIVE runs the model is consulted only where more than one transition is permitted;
  constraints decide the rest. The model chose `human_review` over provisional outputs in
  every run, so the reviewer workflow is part of a typical LIVE run.
- No `@pytest.mark.live` test was added. LIVE runs are recorded here instead, to keep paid
  calls minimal.
- Docker was not built locally (no Docker installed). It is validated only by the CI
  `docker` job, which passed on PR #3.
- PT invoice OCR depends on the Tesseract version. Repair plus review covers it (D-010).
- Last assessment audit (2026-12-06, self-assessed): about 88/100 weighted after the LIVE
  evidence.

## Failing tests
- None known.

## Validation log
| Date | Commit | Command | Result | Mode |
|---|---|---|---|---|
| 2026-12-04 | 3930b0f | `uv run pytest -q` | 120 passed | local, no model calls |
| 2026-12-05 | 43d50b9 | GitHub Actions `ci / checks` on PR #2 | pass, 232 passed | CI, no model calls |
| 2026-12-06 | 3d29867 + docs | `uv run pytest -q --cov=duco_agent` | 406 passed; 96% overall, `domain/` 97% | local, macOS, Tesseract 5.5.4, `say`; offline simulated models |
| 2026-12-06 | 3d29867 + docs | `ruff check .` / `ruff format --check .` / `uv lock --check` | clean | local |
| 2026-12-06 | 3d29867 | `duco-agent demo` | completed_provisional; household out-of-pocket INR 26,500 (golden) | local offline |
| 2026-12-06 | 4d585d9 | GitHub Actions on PR #3: `checks` + `docker` | both pass; 406 passed, 96% coverage; in-container demo INR 26,500 | CI, Ubuntu, offline simulated models |
| 2026-12-06 | 8399dff + live fixes | `duco-agent demo --scenario standard` (LIVE) | first run found 2 defects (D-021 planner, D-022 WAV header); fixed | LIVE: gpt-4.1 / gpt-4.1-mini / gpt-4o-mini-tts |
| 2026-12-06 | 8399dff + live fixes | LIVE `standard`, `financial-correction`, dashboard upload | all completed after demo reviewer approval; INR 4,80,000 / 29,600 / 26,500 / saves 3,100 | LIVE, synthetic inputs only |
