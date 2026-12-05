"""LangGraph checkpointers (SQLite for the demo, in-memory for tests) with an explicit
deserialisation allow-list of this project's own models."""

from __future__ import annotations

import enum
import importlib
import pkgutil
import sqlite3
from functools import cache
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel

import duco_agent

_SKIP = ("duco_agent.outputs", "duco_agent.api", "duco_agent.insurance.api")


@cache
def project_types() -> tuple[tuple[str, str], ...]:
    """Every Pydantic model and enum defined in the package (exact symbols, no prefixes)."""
    found: set[tuple[str, str]] = set()
    for info in pkgutil.walk_packages(duco_agent.__path__, "duco_agent."):
        if info.name.startswith(_SKIP):
            continue
        module = importlib.import_module(info.name)
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and value.__module__ == info.name
                and issubclass(value, BaseModel | enum.Enum)
            ):
                found.add((value.__module__, value.__qualname__))
                # Parametrised generics (e.g. ``Extracted[UserIntent]``) are subclasses
                # created when field annotations are evaluated at import time.
                stack = list(value.__subclasses__())
                while stack:
                    sub = stack.pop()
                    if sub.__module__.startswith("duco_agent."):
                        found.add((sub.__module__, sub.__qualname__))
                    stack.extend(sub.__subclasses__())
    return tuple(sorted(found))


def serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=list(project_types()))


def memory_checkpointer() -> InMemorySaver:
    return InMemorySaver(serde=serializer())


def sqlite_checkpointer(path: Path) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    return SqliteSaver(conn, serde=serializer())
