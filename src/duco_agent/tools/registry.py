"""Typed tool registry: the only way agents invoke deterministic capabilities.

Arguments are validated against a Pydantic model before execution, unknown tools are
rejected, and results are cached by an idempotency key (tool + arguments + inputs digest)
so repeated invocations within a run do not recompute.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from duco_agent.observability.trace import ToolCallRecord


class ToolError(RuntimeError):
    """A tool call was rejected (unknown tool, invalid arguments) or failed."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    fn: Callable[..., Any]


@dataclass
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)
    _cache: dict[str, Any] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        self.tools[spec.name] = spec

    def catalog(self) -> list[dict[str, Any]]:
        return [
            {"name": t.name, "description": t.description, "args": t.args_model.model_json_schema()}
            for t in self.tools.values()
        ]

    def invoke(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        context: Any,
        inputs_digest: str,
        chosen_by: str,
    ) -> tuple[Any, ToolCallRecord]:
        started = time.perf_counter()
        key = hashlib.sha256(
            json.dumps([name, arguments, inputs_digest], sort_keys=True, default=str).encode()
        ).hexdigest()[:16]

        def record(outcome: str, detail: str = "") -> ToolCallRecord:
            return ToolCallRecord(
                tool=name,
                arguments=arguments,
                idempotency_key=key,
                outcome=outcome,
                duration_ms=int((time.perf_counter() - started) * 1000),
                chosen_by=chosen_by,
                detail=detail[:300],
            )

        spec = self.tools.get(name)
        if spec is None:
            raise ToolError(f"unknown tool '{name}'")
        try:
            args = spec.args_model.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError(f"invalid arguments for {name}: {exc.error_count()} error(s)") from exc
        if key in self._cache:
            return self._cache[key], record("cached")
        result = spec.fn(context, args)
        self._cache[key] = result
        return result, record("ok")
