# Decisions

Lightweight ADR log. Status: `accepted`, `proposed`, `superseded`.

## D-001 Python 3.12 with uv and Ruff (accepted)
Reproducible environments via `uv.lock`; Ruff for lint and format; pytest for tests.

## D-002 LangGraph for orchestration (proposed)
Typed state, conditional edges, checkpointing and `interrupt()` support the agentic
criteria (routing, repair loops, human review) directly. Confirm in Phase 2.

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
