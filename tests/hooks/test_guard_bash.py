"""Tests for the Claude Code PreToolUse guard (.claude/hooks/guard_bash.py)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARD_PATH = REPO_ROOT / ".claude" / "hooks" / "guard_bash.py"


def _load_guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("guard_bash", GUARD_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load_guard()


def make_repo(path: Path, branch: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=path, check=True)
    return path


@pytest.fixture
def feature_repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "feature", "feature/work")


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "main", "main")


BLOCKED = [
    "git push origin main",
    "git push origin feature/x:main",
    "git push origin HEAD:refs/heads/main",
    "git push origin +feature/x",
    "git push origin :feature/x",
    "git push --force origin feature/x",
    "git push -f origin feature/x",
    "git push -uf origin feature/x",
    "git push --force-with-lease=feature/x origin feature/x",
    "git push --mirror origin",
    "git push --all origin",
    "git push --delete origin feature/x",
    "git push --no-verify origin feature/x",
    "git -C . push origin master",
    "cd /tmp && git push origin main",
    "git status; git push origin main",
    "echo ok\ngit push origin main",
    "bash -c 'git push origin main'",
    'sh -c "git push --force origin feature/x"',
    "FOO=1 git push origin main",
    "sudo git push origin main",
    "/usr/bin/git push origin main",
    "echo $(git push origin main)",
    "git commit --no-verify -m 'feat: x'",
    "git commit -n -m 'feat: x'",
    "git commit -anm 'feat: x'",
    "git -c core.hooksPath=/dev/null commit -m 'feat: x'",
    "git config core.hooksPath /dev/null",
    "git config --unset core.hooksPath",
    "git reset --hard HEAD~1",
    "git clean -fd",
    "git branch -D feature/x",
    "git filter-branch --tree-filter true",
    "git reflog expire --expire=now --all",
    "rm -rf .git",
    "gh pr merge 12 --squash",
    "gh repo edit --visibility public",
    "gh repo delete umarvinci/duco-agent-ai-assessment --yes",
    "gh api repos/o/r/collaborators/someone -X PUT",
    "gh api -X PATCH repos/o/r -f private=false",
    "gh api repos/o/r/branches/main/protection -X DELETE",
    "gh api -X DELETE repos/o/r",
    "gh secret set API_KEY",
    "gh api repos/o/r/collaborators/x -f permission=admin",
    "gh api repos/o/r/git/refs -f ref=refs/heads/main -f sha=abc123",
    "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
    "gh api repos/o/r/rulesets --method POST --input rules.json",
]

ALLOWED = [
    "git status",
    "git push -u origin feature/project-foundation",
    "git push origin feature/x",
    "git push --set-upstream origin docs/readme",
    "git push --dry-run origin feature/x",
    "git commit -m 'feat(cob): add deductible handling'",
    "git commit -m 'docs: mention main branch protection'",
    "git log --oneline -n 5",
    "git config --get core.hooksPath",
    "git branch -d feature/merged",
    "git diff --cached",
    "gh pr create --base main --head feature/x --title 'feat: x' --body-file pr.md",
    "gh pr view 3",
    "gh repo view --json visibility",
    "gh api repos/o/r/pulls",
    "gh api repos/o/r/branches/main/protection",
    "gh api repos/o/r/rulesets",
    "gh api -X GET repos/o/r/collaborators -f per_page=100",
    "gh api repos/o/r/git/refs -f ref=refs/heads/feature/x -f sha=abc123",
    "rm -rf build/",
    "uv run pytest tests/hooks",
    "echo 'git push origin main is forbidden'",
]


@pytest.mark.parametrize("command", BLOCKED)
def test_blocks_forbidden_commands(command: str, feature_repo: Path) -> None:
    with pytest.raises(guard.Blocked):
        guard.check_command(command, str(feature_repo))


@pytest.mark.parametrize("command", ALLOWED)
def test_allows_safe_commands(command: str, feature_repo: Path) -> None:
    guard.check_command(command, str(feature_repo))


@pytest.mark.parametrize("command", ["git push", "git push origin", "git push origin HEAD"])
def test_implicit_push_from_main_is_blocked(command: str, main_repo: Path) -> None:
    with pytest.raises(guard.Blocked):
        guard.check_command(command, str(main_repo))


@pytest.mark.parametrize("command", ["git push", "git push origin HEAD"])
def test_implicit_push_from_feature_is_allowed(command: str, feature_repo: Path) -> None:
    guard.check_command(command, str(feature_repo))


def run_hook(payload: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GUARD_PATH)],
        input=payload if isinstance(payload, str) else json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )


def test_hook_process_exit_2_blocks(feature_repo: Path) -> None:
    result = run_hook(
        {
            "tool_name": "Bash",
            "tool_input": {"command": "git push origin main"},
            "cwd": str(feature_repo),
        }
    )
    assert result.returncode == 2
    assert "protected branch" in result.stderr


def test_hook_process_exit_0_allows(feature_repo: Path) -> None:
    result = run_hook(
        {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(feature_repo)}
    )
    assert result.returncode == 0, result.stderr


def test_hook_ignores_other_tools() -> None:
    assert run_hook({"tool_name": "Read", "tool_input": {"file_path": "x"}}).returncode == 0


def test_hook_malformed_payload_is_non_blocking_error() -> None:
    result = run_hook("not json")
    assert result.returncode == 1
    assert "could not parse" in result.stderr
