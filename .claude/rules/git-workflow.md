# Git Workflow (global, non-negotiable)

Enforced by `.githooks/` (install: `scripts/install-hooks.sh`), `.claude/hooks/guard_bash.py`
and `.claude/settings.json`. Hooks are guardrails; never try to get around them.

## Repository boundaries
- The repository is **private** and stays private. Never change visibility.
- Never invite collaborators, change permissions, secrets, rulesets or branch protection.
  Recommend such changes to the owner; do not perform them.
- Remote is `https://github.com/umarvinci/duco-agent-ai-assessment.git`. Before any push,
  confirm the remote URL and that `gh repo view --json visibility -q .visibility` is `PRIVATE`.
  If privacy cannot be verified, do not push.

## Branches
- Never commit to `main`. Never push to `main`/`master`, including via explicit refspecs
  (`x:main`, `HEAD:refs/heads/main`) or `--all`/`--mirror`.
- Branch names: `<type>/<kebab-case-summary>`, where type is one of
  `feature`, `fix`, `test`, `docs`, `chore`, `refactor`, `ci`, `build`, `perf`.
  Example: `feature/cob-secondary-payer`. Lowercase letters, digits, `.`, `_`, `-` only.
- Branch from up-to-date `main` once it exists. Do not rebase or rewrite pushed branches.

## Commits (Conventional Commits)
- Header: `<type>(<scope>): <imperative description>`, at most 100 chars, scope lowercase.
  Types: feat, fix, docs, style, refactor, perf, test, build, ci, chore, revert.
  Breaking change: `feat(api)!: ...` plus a `BREAKING CHANGE:` footer.
- Useful scopes: `agent`, `extraction`, `cob`, `clinical`, `outputs`, `api`, `ui`, `tests`,
  `hooks`, `claude`, `docs`, `ci`, `deps`.
- One logical change per commit; keep commits small and reviewable. No mixed refactor+feature.
- Stage explicit paths (`git add <paths>`), never blindly `git add -A` without reviewing.

## Mandatory checks
Before every commit:
1. `git status` and `git diff --staged`: only intended files, no secrets, no PHI, no `.env`.
2. Focused tests for the touched area, plus `uv run ruff check .` and
   `uv run ruff format --check .`.

Before every push (in addition):
3. Branch is a development branch, remote and privacy verified (see above).
4. `uv run pytest` (default offline suite) passes. Record real results; never claim
   unrun checks passed.

## Pull requests
- Every change reaches `main` only through a PR from a development branch.
- Create PRs with `gh pr create --base main` using `.github/pull_request_template.md`:
  summary, assessment criteria affected, validation actually run, invariants, risks.
- **Never merge PRs** (`gh pr merge` is blocked). The owner reviews and merges.
- Address review feedback with new commits on the same branch (no force-push).

## Forbidden operations
`--force`, `--force-with-lease`, `+refspec`, `--no-verify`, `git commit -n`,
`git -c core.hooksPath=...`, remote branch deletion, `git reset --hard`, `git clean -f`,
`git branch -D`, `filter-branch`/`filter-repo`, `reflog expire`, `gh repo edit|delete`,
`gh pr merge`, GitHub API calls that alter access, visibility, protection or merges.
If a task seems to require one, stop and ask the owner.

## Preserve user work
- Inspect `git status` before editing. Never discard, overwrite or stash-drop changes you
  did not make. If the working tree has unrelated changes, leave them unstaged and say so.
- Remote Git operations (push, PR creation) need explicit user intent; prefer the
  `/git-pr-workflow` skill.
