"""Describe a generated file as an ``Artifact`` (hash and size taken from disk)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from duco_agent.schemas.case import Artifact


def file_artifact(path: Path, kind: str, description: str) -> Artifact:
    data = path.read_bytes()
    return Artifact(
        name=path.name,
        kind=kind,
        path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        description=description,
    )
