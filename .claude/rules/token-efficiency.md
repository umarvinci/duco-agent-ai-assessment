# Token Efficiency (global)

Efficiency never outranks financial correctness, security, compliance or test coverage.

## Reading
- Start from `docs/PROJECT_STATE.md`, then read only files relevant to the current task.
- Prefer targeted search (`grep -n`, `rg`, glob) over listing or reading whole trees.
- Read large files in ranges; do not re-read files that have not changed since last read.
- Load a skill only when its trigger conditions match the task.

## Tool output
- Keep command output short: `-q` for pytest, `--oneline` for git log, `| tail`/`| head`
  for long logs, `--output-format concise` for ruff.
- Run focused tests while iterating; run the full suite once at PR boundaries or after
  cross-cutting changes, not after every edit.

## Reasoning
- Use detailed step-by-step reasoning where correctness needs it: COB math, invariants,
  routing logic, security-relevant changes. Be brief elsewhere.
- Do not restate plans or file contents back to the user; summarise decisions and results.

## Checkpoints
- Keep `docs/PROJECT_STATE.md` short (well under 100 lines): current phase, active branch,
  done/next, failing tests, blockers, open decisions. Update it at the end of each task.
- Long-lived decisions go to `docs/DECISIONS.md`; assumptions to `docs/ASSUMPTIONS.md`.
  Do not duplicate them in PROJECT_STATE.
