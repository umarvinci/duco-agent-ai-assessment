#!/usr/bin/env bash
# Installs the versioned Git hooks in .githooks/ for this clone.
#
# Usage:   scripts/install-hooks.sh
# Effect:  sets `git config --local core.hooksPath .githooks` and marks hooks executable.
# Safety:  refuses to overwrite a different, already-configured local core.hooksPath and
#          warns about active hooks in .git/hooks that would stop running.
# Verify:  git config --local --get core.hooksPath   # -> .githooks
# Undo:    git config --local --unset core.hooksPath
#
# Local hooks are a guardrail, not a security boundary: `--no-verify` skips them.
# Server-side branch protection would be authoritative but is unavailable on the
# current plan; see docs/DECISIONS.md D-005/D-006.
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

desired=".githooks"
current="$(git config --local --get core.hooksPath || true)"

if [[ -n "$current" && "$current" != "$desired" ]]; then
  echo "install-hooks: core.hooksPath is already '$current'; refusing to overwrite." >&2
  echo "install-hooks: merge those hooks into $desired or unset it manually, then re-run." >&2
  exit 1
fi

global="$(git config --global --get core.hooksPath || true)"
if [[ -n "$global" ]]; then
  echo "install-hooks: note: global core.hooksPath '$global' will be overridden locally."
fi

hooks_dir="$(git rev-parse --git-path hooks)"
shadowed="$(find "$hooks_dir" -maxdepth 1 -type f ! -name '*.sample' -perm -u+x 2>/dev/null || true)"
if [[ -n "$shadowed" ]]; then
  echo "install-hooks: warning: these existing hooks will no longer run:"
  printf '  %s\n' $shadowed
fi

chmod +x "$desired"/pre-commit "$desired"/pre-push "$desired"/commit-msg
git config --local core.hooksPath "$desired"
echo "install-hooks: core.hooksPath=$desired (pre-commit, commit-msg, pre-push active)"
