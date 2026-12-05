"""Trace events and run metrics. Events carry identifiers and decisions, never document
text or patient names, and never model chain-of-thought (only structured decisions)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventKind(StrEnum):
    ROUTE = "route"  # supervisor decision
    AGENT = "agent"  # an agent node ran
    TOOL = "tool"  # deterministic tool invocation
    VALIDATION = "validation"
    CORRECTION = "correction"  # reflection produced a correction instruction
    RETRY = "retry"
    REVIEW = "review"  # human-review checkpoint
    LLM = "llm"
    STATUS = "status"
    ERROR = "error"


class TraceEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str  # correlation id shared with insurer calls and artifacts
    timestamp: datetime
    node: str
    kind: EventKind
    summary: str
    outcome: str = "ok"
    duration_ms: int = 0
    detail: dict[str, Any] = Field(default_factory=dict)


def event(
    run_id: str,
    node: str,
    kind: EventKind,
    summary: str,
    *,
    outcome: str = "ok",
    started: float | None = None,
    **detail: Any,
) -> TraceEvent:
    duration = int((time.perf_counter() - started) * 1000) if started is not None else 0
    return TraceEvent(
        run_id=run_id,
        timestamp=datetime.now(UTC),
        node=node,
        kind=kind,
        summary=summary,
        outcome=outcome,
        duration_ms=duration,
        detail=detail,
    )


class ToolCallRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: str
    arguments: dict[str, Any]
    idempotency_key: str
    outcome: str  # ok | error | cached | rejected
    duration_ms: int
    chosen_by: str  # "rules" (offline policy) or "llm"
    detail: str = ""
