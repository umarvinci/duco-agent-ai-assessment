"""Model-provider abstraction so orchestration never depends on a specific vendor SDK."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

M = TypeVar("M", bound=BaseModel)


class ModelError(RuntimeError):
    """Base class for model-provider failures."""


class ModelUnavailableError(ModelError):
    """Provider not configured, unreachable, rate limited or timed out (recoverable)."""


class ModelResponseError(ModelError):
    """Provider answered but the response was refused, malformed or failed validation."""


@dataclass(frozen=True)
class ImageInput:
    data: bytes
    media_type: str  # image/png or image/jpeg


@dataclass(frozen=True)
class ModelUsage:
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None  # None when the provider did not report usage
    output_tokens: int | None = None


class StructuredVisionModel(Protocol):
    """Extracts a Pydantic-validated structure from images (plus optional text context)."""

    provider: str

    def extract(
        self,
        *,
        instructions: str,
        images: Sequence[ImageInput],
        schema: type[M],
        text_context: str | None = None,
    ) -> tuple[M, ModelUsage]: ...
