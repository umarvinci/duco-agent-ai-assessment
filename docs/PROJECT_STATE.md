# Project State

_Keep this file short. Update at the end of every task._

## Current phase
**Phase 0: Engineering foundation** (branch `feature/project-foundation`).
No application code exists yet.

## Done
- Claude Code environment: `CLAUDE.md`, 5 rules, 8 skills, project `settings.json`.
- Git safeguards: `.githooks/` (pre-commit, commit-msg, pre-push), installer script,
  Claude PreToolUse Bash guard, hook test suites.
- Tooling: `pyproject.toml` (Python 3.12, uv, Ruff, pytest), CI workflow, PR template.
- Docs skeletons: architecture (target), assumptions, decisions, traceability.

## Next
1. Owner: bootstrap `main` (D-007), then review the foundation PR.
2. Phase 1: domain models and deterministic COB engine with golden and property tests
   (`cob-calculation` skill).

## Blockers / awaiting owner
- Remote `main` did not exist (empty repository). PR creation needs `main`, and Claude
  must not push to it. See `docs/DECISIONS.md` D-007 for the proposed bootstrap.
- Branch protection and rulesets are unavailable for this private repository on the
  current GitHub plan (HTTP 403). Only local guardrails apply; see D-006.

## Failing tests
- None known.

## Validation log
| Date | Commit | Command | Result | Mode |
|---|---|---|---|---|
| 2026-12-04 | 3930b0f | `uv run pytest -q` | 120 passed | local, no model calls |
| 2026-12-04 | 3930b0f | `uv run ruff check .` / `ruff format --check .` | clean | local |
| 2026-12-04 | 3930b0f | live Claude guard probe (`git push ... HEAD:main`) | blocked (exit 2) | live hook |
| 2026-12-04 | 3930b0f | `uv sync --locked` | in sync | local |
