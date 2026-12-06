"""Load a local ``.env`` file into the process environment for the CLI, dashboard and API.

Variables already set in the environment always win. Values are never logged or returned;
only variable names are. A missing file is not an error: OFFLINE mode needs no ``.env``.
Set ``DUCO_ENV_FILE`` to use another file (the test suite points it at an empty file).
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path

from duco_agent.config.settings import Settings

ENV_FILE_VARIABLE = "DUCO_ENV_FILE"


def env_file_path(environ: MutableMapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    return Path(environ.get(ENV_FILE_VARIABLE) or Path.cwd() / ".env")


def _parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:  # inline comment on an unquoted value
            value = value.split(" #", 1)[0].rstrip()
        if name.isidentifier():
            values[name] = value
    return values


def load_dotenv(
    path: Path | None = None, environ: MutableMapping[str, str] | None = None
) -> list[str]:
    """Set variables from ``path`` that are not already set; return the names set."""
    environ = os.environ if environ is None else environ
    path = env_file_path(environ) if path is None else path
    if not path.is_file():
        return []
    loaded = []
    for name, value in _parse(path.read_text(encoding="utf-8")).items():
        if name not in environ and value:
            environ[name] = value
            loaded.append(name)
    return loaded


def load_settings(environ: MutableMapping[str, str] | None = None) -> Settings:
    """Entry-point configuration: ``.env`` (without overriding) then validated settings."""
    environ = os.environ if environ is None else environ
    load_dotenv(environ=environ)
    return Settings.from_env(environ)
