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
2. Optional: a LIVE validation run with `OPENAI_API_KEY`, `DUCO_VISION_MODEL` and
   `DUCO_ALLOW_EXTERNAL_TRANSMISSION=true`. Record the model, date and result here.

## Blockers / awaiting owner
- Merge of the final PR.
- Branch protection is unavailable on the current plan (D-006).

## Known limitations
- LIVE models (vision, routing, planning, TTS) are **not validated**: there is no API key,
  so only stub-model tests exist.
- Docker was not built locally (no Docker installed). It is validated only by the CI
  `docker` job, which passed on PR #3.
- PT invoice OCR depends on the Tesseract version. Repair plus review covers it (D-010).
- Last assessment audit (2026-12-06, self-assessed): about 85/100 weighted. The main gap
  is live-model evidence.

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
