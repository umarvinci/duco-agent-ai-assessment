---
name: git-pr-workflow
description: Commit, push a development branch and open a structured pull request for DuCO-Agent after verifying branch, remote, repository privacy, diff and checks. Never merges. User-invoked only.
disable-model-invocation: true
argument-hint: "[optional PR title or scope]"
---

# Git PR Workflow (user-invoked only)

Remote operations happen only when the user runs `/git-pr-workflow`. Follow
`.claude/rules/git-workflow.md`. Stop and report at the first failed step.

## Trigger conditions
- The user explicitly invokes this skill to commit/push/open a PR.

## Required inputs
- Completed, tested change set in the working tree.
- Optional PR title/scope from the arguments.

## Procedure
1. **Inspect:** `git status --short --branch`, `git branch --show-current`, `git remote -v`.
   - Abort if on `main`/`master` or detached HEAD. Offer to create a correctly named branch.
   - Abort if `origin` is not `https://github.com/umarvinci/duco-agent-ai-assessment.git`.
2. **Verify privacy:** `gh repo view umarvinci/duco-agent-ai-assessment --json visibility
   -q .visibility` must print `PRIVATE`. If it cannot be verified, do not push.
3. **Review diff:** `git diff` and `git diff --staged`. Identify unrelated user changes and
   leave them unstaged. Scan for secrets, PHI, `.env`, large binaries, debug code.
4. **Checks:** focused tests for touched areas, then `uv run ruff check .`,
   `uv run ruff format --check .`, `uv run pytest`. Record actual results.
5. **Commit:** stage explicit paths; split into logical Conventional Commits
   (`type(scope): description`). Let hooks run; if a hook fails, fix the cause.
6. **Push:** `git push -u origin <current-branch>` only. Never `main`, never force.
7. **PR:** if none exists for the branch (`gh pr list --head <branch>`), run
   `gh pr create --base main --head <branch> --title "<conventional title>"
   --body-file <tmp file>` with the template sections: Summary; Assessment criteria
   affected; Validation actually run (commands + results, simulated vs live);
   Financial invariants/compliance; Risks, assumptions, follow-ups.
   If one exists, push new commits and summarise them instead.
8. **Do not merge.** Report the PR URL and wait for the owner.

## Validation criteria
- Branch name matches `^(feature|fix|test|docs|chore|refactor|ci|build|perf)/[a-z0-9][a-z0-9._-]*$`.
- Hooks executed (no `--no-verify`); privacy verified immediately before push.
- PR body lists only checks that actually ran.

## Expected outputs
- Commit hashes and messages, pushed branch, PR URL (or the exact blocker).
- Updated `docs/PROJECT_STATE.md` if the PR changes project status.
