"""OpenAI implementation of StructuredVisionModel (Responses API with structured output).

Only constructed in LIVE mode. The model identifier always comes from configuration.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Sequence
from typing import Any

from duco_agent.config.settings import ConfigurationError, Settings
from duco_agent.providers.base import (
    ImageInput,
    M,
    ModelResponseError,
    ModelUnavailableError,
    ModelUsage,
)


class OpenAIVisionModel:
    provider = "openai"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        if not settings.vision_model:
            raise ConfigurationError("DUCO_VISION_MODEL is not configured")
        self._model = settings.vision_model
        if client is None:
            if settings.openai_api_key is None:
                raise ConfigurationError("OPENAI_API_KEY is not configured")
            from openai import OpenAI  # imported lazily: OFFLINE mode never needs it

            client = OpenAI(
                api_key=settings.openai_api_key.get_secret_value(),
                base_url=settings.openai_base_url,
                timeout=settings.model_timeout_seconds,
                max_retries=settings.model_max_retries,
            )
        self._client = client

    def extract(
        self,
        *,
        instructions: str,
        images: Sequence[ImageInput],
        schema: type[M],
        text_context: str | None = None,
    ) -> tuple[M, ModelUsage]:
        import openai

        content: list[dict[str, str]] = []
        if text_context:
            content.append({"type": "input_text", "text": text_context})
        for image in images:
            encoded = base64.b64encode(image.data).decode("ascii")
            content.append(
                {"type": "input_image", "image_url": f"data:{image.media_type};base64,{encoded}"}
            )
        started = time.perf_counter()
        try:
            response = self._client.responses.parse(
                model=self._model,
                instructions=instructions,
                input=[{"role": "user", "content": content}],
                text_format=schema,
            )
        except (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError) as exc:
            raise ModelUnavailableError(
                f"{type(exc).__name__}: model temporarily unavailable"
            ) from exc
        except openai.APIStatusError as exc:
            raise ModelResponseError(
                f"model request rejected with status {exc.status_code}"
            ) from exc
        except ValueError as exc:  # SDK raises on output that fails schema validation
            raise ModelResponseError(f"malformed structured output: {exc}") from exc
        parsed = getattr(response, "output_parsed", None)
        if parsed is None:
            raise ModelResponseError("model returned no structured output (refusal or empty)")
        usage = getattr(response, "usage", None)
        return parsed, ModelUsage(
            provider=self.provider,
            model=self._model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )
