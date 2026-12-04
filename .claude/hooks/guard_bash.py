#!/usr/bin/env python3
"""Claude Code PreToolUse guard for Bash commands.

Reads the hook payload (JSON) from stdin. If the command would break the repository's
Git/GitHub rules, prints the reason to stderr and exits 2, which blocks the tool call.

This is defence in depth on top of .githooks/ and settings.json deny rules. It parses
commands with shlex, so it can be evaded by deliberate obfuscation (eval, variables);
server-side branch protection remains the authoritative control. Standard library only.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator

PROTECTED_BRANCHES = frozenset({"main", "master"})
PUNCTUATION = "();<>|&`"
WRAPPERS = frozenset({"sudo", "env", "command", "exec", "nohup", "time"})
SHELLS = frozenset({"bash", "sh", "zsh"})
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Sensitive REST resources: reading is allowed, any write is blocked.
GH_API_SENSITIVE = re.compile(
    r"collaborators|invitations|/protection|rulesets|/merge\b|visibility|private=|"
    r"/teams|/keys|/hooks|/actions/secrets|refs/heads/(main|master)\b",
    re.IGNORECASE,
)
GH_GRAPHQL_MUTATION = re.compile(
    r"mergepullrequest|updaterepository|addcollaborator|deleteref|updateref|createref|"
    r"updatebranchprotectionrule|deletebranchprotectionrule|createbranchprotectionrule",
    re.IGNORECASE,
)
API_BODY_FLAGS = ("-f", "-F", "--field", "--raw-field", "--input")
PUSH_FORBIDDEN_FLAGS = (
    "--force",
    "--force-with-lease",
    "--force-if-includes",
    "--mirror",
    "--all",
    "--branches",
    "--delete",
    "--prune",
    "--no-verify",
)


class Blocked(Exception):
    """Raised with a human-readable reason when a command must be blocked."""


def _mask_unquoted_newlines(command: str) -> str:
    """Turn unquoted newlines into ';' so multi-line scripts split into commands."""
    out: list[str] = []
    quote: str | None = None
    escaped = False
    for ch in command:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
            out.append(ch)
            continue
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "\n":
            out.append(";")
            continue
        out.append(ch)
    return "".join(out)


def _tokens(command: str) -> list[str]:
    lexer = shlex.shlex(_mask_unquoted_newlines(command), posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # unbalanced quotes: fall back to a conservative split
        spaced = re.sub(r"([();<>|&`\n])", r" \1 ", command)
        return spaced.split()


def segments(command: str) -> Iterator[list[str]]:
    """Yield the word lists of each simple command inside a shell command string."""
    current: list[str] = []
    for token in _tokens(command):
        if token and all(ch in PUNCTUATION for ch in token):
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


def _strip_prefix(words: list[str]) -> list[str]:
    i = 0
    while i < len(words):
        word = words[i]
        if ASSIGNMENT.match(word) or word in WRAPPERS:
            i += 1
        elif word.startswith("-") and i > 0 and words[i - 1] in WRAPPERS:
            i += 1  # wrapper options such as `sudo -E`
        else:
            break
    return words[i:]


def _current_branch(cwd: str | None) -> str | None:
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def _short_flag_has(arg: str, letters: str) -> bool:
    return bool(re.fullmatch(r"-[A-Za-z]+", arg)) and any(c in arg[1:] for c in letters)


def _dest_branch(refspec: str, cwd: str | None) -> str | None:
    """Return the destination branch name of a push refspec ('' means deletion)."""
    spec = refspec.lstrip("+")
    if ":" in spec:
        src, dest = spec.rsplit(":", 1)
        if not src:
            return ""
    else:
        dest = spec
    if dest in ("HEAD", "@"):
        dest = _current_branch(cwd) or "HEAD"
    return dest.removeprefix("refs/heads/")


def check_git(args: list[str], cwd: str | None) -> None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        opt = args[i]
        if opt in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(args):
            value = args[i + 1]
            if opt == "-c" and value.lower().startswith("core.hookspath"):
                raise Blocked("overriding core.hooksPath bypasses the repository's Git hooks")
            if opt == "-C":
                cwd = value
            i += 2
            continue
        if opt.lower().startswith(("-ccore.hookspath", "--config-env")):
            raise Blocked("overriding Git configuration inline can bypass the repository's hooks")
        i += 1
    if i >= len(args):
        return
    sub, rest = args[i], args[i + 1 :]

    if "--no-verify" in rest:
        raise Blocked("--no-verify bypasses Git hooks")

    if sub == "commit" and any(_short_flag_has(a, "n") for a in rest):
        raise Blocked("`git commit -n` bypasses Git hooks")

    if sub == "push":
        _check_push(rest, cwd)
    elif sub == "config":
        lowered = [a.lower() for a in rest]
        reading = any(a in ("--get", "--get-all", "--list", "-l", "--show-origin") for a in rest)
        if "core.hookspath" in lowered and not reading:
            raise Blocked("changing core.hooksPath must be done by scripts/install-hooks.sh")
    elif sub == "reset" and "--hard" in rest:
        raise Blocked("`git reset --hard` can destroy uncommitted user work")
    elif sub == "clean" and any(a == "--force" or _short_flag_has(a, "f") for a in rest):
        raise Blocked("`git clean -f` permanently deletes untracked files")
    elif sub == "branch" and (
        "-D" in rest or ("--force" in rest and ("--delete" in rest or "-d" in rest))
    ):
        raise Blocked("force-deleting branches can lose unmerged work")
    elif sub in ("filter-branch", "filter-repo"):
        raise Blocked("history rewriting is forbidden")
    elif sub == "update-ref" and "-d" in rest:
        raise Blocked("deleting refs directly is forbidden")
    elif sub == "reflog" and rest[:1] in (["expire"], ["delete"]):
        raise Blocked("expiring the reflog destroys recovery points")


def _check_push(rest: list[str], cwd: str | None) -> None:
    positional: list[str] = []
    for arg in rest:
        if arg.startswith("--"):
            if arg.split("=", 1)[0] in PUSH_FORBIDDEN_FLAGS:
                raise Blocked(f"`git push {arg}` is forbidden (force/mirror/delete/bypass)")
        elif arg.startswith("-") and len(arg) > 1:
            if _short_flag_has(arg, "fd"):
                raise Blocked(f"`git push {arg}` is forbidden (force/delete)")
        else:
            positional.append(arg)

    refspecs = positional[1:]  # positional[0] is the remote
    if not refspecs:
        branch = _current_branch(cwd)
        if branch in PROTECTED_BRANCHES:
            raise Blocked(f"pushing while on '{branch}' would update a protected branch")
        return
    for refspec in refspecs:
        if refspec.startswith("+"):
            raise Blocked(f"'{refspec}' is a forced refspec")
        dest = _dest_branch(refspec, cwd)
        if dest == "":
            raise Blocked(f"'{refspec}' deletes a remote branch")
        if dest in PROTECTED_BRANCHES:
            raise Blocked(f"'{refspec}' pushes to protected branch '{dest}'; open a PR instead")


def check_gh(args: list[str]) -> None:
    if len(args) < 2:
        return
    group, action = args[0], args[1]
    if group == "pr" and action == "merge":
        raise Blocked("PRs are merged by the repository owner, never by the agent")
    if group == "repo" and action in ("edit", "delete", "rename", "archive", "unarchive"):
        raise Blocked(f"`gh repo {action}` changes repository settings; owner approval required")
    if group in ("secret", "variable") and action in ("set", "delete", "remove"):
        raise Blocked("changing repository secrets/variables requires owner approval")
    if group == "api":
        _check_gh_api(args[1:])


def _check_gh_api(args: list[str]) -> None:
    joined = " ".join(args)
    method = _api_method(args)
    has_body = any(
        a in API_BODY_FLAGS or a.startswith(tuple(f"{f}=" for f in API_BODY_FLAGS if f[1] == "-"))
        for a in args
    )
    # gh defaults to POST when fields are given without an explicit method.
    writing = (method is not None and method != "GET") or (method is None and has_body)
    if GH_GRAPHQL_MUTATION.search(joined):
        raise Blocked("this GraphQL mutation can change access, protection, refs or merges")
    if writing and GH_API_SENSITIVE.search(joined):
        raise Blocked("this GitHub API write can change access, visibility, protection or main")
    if method in ("PUT", "PATCH", "DELETE") and re.search(
        r"(^|\s)/?repos/[^/\s]+/[^/\s]+/?(\s|$)", joined
    ):
        raise Blocked("modifying the repository resource via the API requires owner approval")


def _api_method(args: list[str]) -> str | None:
    """Return the explicit HTTP method, or None when gh chooses it implicitly."""
    for i, arg in enumerate(args):
        if arg in ("-X", "--method") and i + 1 < len(args):
            return args[i + 1].upper()
        if arg.startswith("--method="):
            return arg.split("=", 1)[1].upper()
        if arg.startswith("-X") and len(arg) > 2:
            return arg[2:].upper()
    return None


def check_rm(args: list[str]) -> None:
    recursive = any(a.startswith("-") and ("r" in a.lower()) for a in args)
    targets = [a for a in args if not a.startswith("-")]
    if recursive and any(re.search(r"(^|/)\.git/?$", t) for t in targets):
        raise Blocked("deleting the .git directory destroys repository history")


def check_command(command: str, cwd: str | None = None, depth: int = 0) -> None:
    """Raise Blocked if any simple command inside `command` is forbidden."""
    for words in segments(command):
        words = _strip_prefix(words)
        if not words:
            continue
        program = words[0].rsplit("/", 1)[-1]
        if program == "cd" and len(words) > 1:
            cwd = words[1]
        elif program == "git":
            check_git(words[1:], cwd)
        elif program == "gh":
            check_gh(words[1:])
        elif program == "rm":
            check_rm(words[1:])
        elif program in SHELLS and "-c" in words and depth < 3:
            idx = words.index("-c")
            if idx + 1 < len(words):
                check_command(words[idx + 1], cwd, depth + 1)
        elif program == "eval" and depth < 3:
            check_command(" ".join(words[1:]), cwd, depth + 1)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(f"guard_bash: could not parse hook payload: {exc}", file=sys.stderr)
        return 1  # non-blocking error; settings.json deny rules still apply
    if payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    try:
        check_command(command, payload.get("cwd"))
    except Blocked as reason:
        print(f"Blocked by .claude/hooks/guard_bash.py: {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
