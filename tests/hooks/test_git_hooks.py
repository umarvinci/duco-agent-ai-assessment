"""Tests for the versioned Git hooks in .githooks/.

Each test uses a throwaway repository (and, for push tests, a local bare remote) whose
core.hooksPath points at this checkout's .githooks directory. No network access.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS = REPO_ROOT / ".githooks"
ZERO = "0" * 40
FB = "refs/heads/feature/test-branch"


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Hook Test")
    git(path, "config", "user.email", "hook-test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "config", "core.hooksPath", str(HOOKS))
    return path


def commit_file(repo: Path, name: str, content: str, message: str):
    (repo / name).write_text(content)
    git(repo, "add", name)
    return git(repo, "commit", "-q", "-m", message, check=False)


def on_feature_branch(repo: Path) -> Path:
    git(repo, "checkout", "-q", "-b", "feature/test-branch")
    return repo


# --- pre-commit -------------------------------------------------------------------------


def test_pre_commit_rejects_commit_on_main(repo: Path) -> None:
    result = commit_file(repo, "a.txt", "a", "feat: add a")
    assert result.returncode != 0
    assert "forbidden" in result.stderr
    assert git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0


def test_pre_commit_rejects_commit_on_master(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "master")
    assert commit_file(repo, "a.txt", "a", "feat: add a").returncode != 0


def test_pre_commit_allows_feature_branch(repo: Path) -> None:
    on_feature_branch(repo)
    result = commit_file(repo, "a.txt", "a", "feat(core): add a")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", [".env", ".env.production", "server.pem", "private.key"])
def test_pre_commit_rejects_secret_files(repo: Path, name: str) -> None:
    on_feature_branch(repo)
    result = commit_file(repo, name, "x=1", "chore: add config")
    assert result.returncode != 0
    assert "secret" in result.stderr


def test_pre_commit_allows_env_example(repo: Path) -> None:
    on_feature_branch(repo)
    result = commit_file(repo, ".env.example", "ANTHROPIC_API_KEY=\n", "chore: add env example")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "secret",
    [
        "AKIA" + "ABCDEFGHIJKLMNOP",  # built at runtime so this file holds no literal key
        "sk-" + "ant-" + "x" * 30,
        "-----BEGIN RSA " + "PRIVATE KEY-----",
    ],
)
def test_pre_commit_rejects_credential_patterns(repo: Path, secret: str) -> None:
    on_feature_branch(repo)
    result = commit_file(repo, "config.py", f'TOKEN = "{secret}"\n', "feat: add config")
    assert result.returncode != 0
    assert "credential" in result.stderr


# --- commit-msg -------------------------------------------------------------------------


def run_commit_msg(tmp_path: Path, message: str) -> subprocess.CompletedProcess[str]:
    msg = tmp_path / "COMMIT_EDITMSG"
    msg.write_text(message)
    return subprocess.run(
        [str(HOOKS / "commit-msg"), str(msg)], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    "message",
    [
        "feat(cob): add secondary payer adjudication",
        "fix: correct deductible accumulation",
        "refactor(extraction)!: replace OCR adapter",
        "docs(architecture): describe graph nodes\n\nLonger body text.",
        "# comment line\nchore(repo): configure hooks",
        "Merge branch 'feature/x'",
        'Revert "feat: add x"',
        "fixup! feat: add x",
    ],
)
def test_commit_msg_accepts_valid(tmp_path: Path, message: str) -> None:
    result = run_commit_msg(tmp_path, message)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "message",
    [
        "added stuff",
        "Feat: capitalised type",
        "feat(COB): uppercase scope",
        "feat:missing space",
        "feature: unknown type",
        "feat: ",
        "",
        "# only a comment\n",
        "feat: " + "x" * 100,
    ],
)
def test_commit_msg_rejects_invalid(tmp_path: Path, message: str) -> None:
    assert run_commit_msg(tmp_path, message).returncode != 0


def test_commit_msg_enforced_during_real_commit(repo: Path) -> None:
    on_feature_branch(repo)
    assert commit_file(repo, "a.txt", "a", "wip").returncode != 0
    assert commit_file(repo, "a.txt", "a", "test(hooks): add fixture").returncode == 0


# --- pre-push ---------------------------------------------------------------------------


def run_pre_push(repo: Path, line: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(HOOKS / "pre-push"), "origin", "file:///unused"],
        cwd=repo,
        input=line + "\n",
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def history(repo: Path) -> dict[str, str]:
    """Commits: base -> child, plus a sibling of child (diverged history)."""
    on_feature_branch(repo)
    assert commit_file(repo, "a.txt", "1", "feat: base").returncode == 0
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert commit_file(repo, "a.txt", "2", "feat: child").returncode == 0
    child = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "-b", "feature/sibling", base)
    assert commit_file(repo, "b.txt", "3", "feat: sibling").returncode == 0
    sibling = git(repo, "rev-parse", "HEAD").stdout.strip()
    return {"base": base, "child": child, "sibling": sibling}


@pytest.mark.parametrize("remote_ref", ["refs/heads/main", "refs/heads/master"])
def test_pre_push_rejects_protected_destination_from_any_source(
    repo: Path, history: dict[str, str], remote_ref: str
) -> None:
    line = f"{FB} {history['child']} {remote_ref} {ZERO}"
    result = run_pre_push(repo, line)
    assert result.returncode != 0
    assert "forbidden" in result.stderr


def test_pre_push_allows_feature_branch(repo: Path, history: dict[str, str]) -> None:
    line = f"{FB} {history['child']} {FB} {ZERO}"
    assert run_pre_push(repo, line).returncode == 0


def test_pre_push_allows_fast_forward(repo: Path, history: dict[str, str]) -> None:
    line = f"{FB} {history['child']} {FB} {history['base']}"
    assert run_pre_push(repo, line).returncode == 0


def test_pre_push_rejects_non_fast_forward(repo: Path, history: dict[str, str]) -> None:
    line = f"refs/heads/feature/sibling {history['sibling']} {FB} {history['child']}"
    result = run_pre_push(repo, line)
    assert result.returncode != 0
    assert "non-fast-forward" in result.stderr


def test_pre_push_rejects_unknown_remote_commit(repo: Path, history: dict[str, str]) -> None:
    line = f"{FB} {history['child']} {FB} {'a' * 40}"
    assert run_pre_push(repo, line).returncode != 0


def test_pre_push_rejects_remote_deletion(repo: Path, history: dict[str, str]) -> None:
    line = f"(delete) {ZERO} {FB} {history['child']}"
    result = run_pre_push(repo, line)
    assert result.returncode != 0
    assert "deleting" in result.stderr


@pytest.mark.parametrize("name", ["wip", "Feature/x", "feature/Upper", "hotfix/x"])
def test_pre_push_rejects_bad_branch_names(repo: Path, history: dict[str, str], name: str) -> None:
    line = f"{FB} {history['child']} refs/heads/{name} {ZERO}"
    assert run_pre_push(repo, line).returncode != 0


def test_pre_push_rejects_if_any_ref_is_protected(repo: Path, history: dict[str, str]) -> None:
    ok = f"{FB} {history['child']} {FB} {ZERO}"
    bad = f"{FB} {history['child']} refs/heads/main {ZERO}"
    assert run_pre_push(repo, f"{ok}\n{bad}").returncode != 0


def test_real_push_with_explicit_main_refspec_is_blocked(
    repo: Path, history: dict[str, str], tmp_path: Path
) -> None:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))

    for refspec in ("feature/test-branch:main", "HEAD:refs/heads/main"):
        result = git(repo, "push", "origin", refspec, check=False)
        assert result.returncode != 0, refspec
    assert git(remote, "rev-parse", "--verify", "refs/heads/main", check=False).returncode != 0

    pushed = git(repo, "push", "-q", "origin", "feature/sibling", check=False)
    assert pushed.returncode == 0, pushed.stderr
    assert git(remote, "rev-parse", "--verify", "refs/heads/feature/sibling").returncode == 0
