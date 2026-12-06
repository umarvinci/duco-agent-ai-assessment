"""Runtime settings loaded from environment variables.

OFFLINE mode (default) never contacts a model provider. LIVE mode requires an API key,
an explicitly configured model identifier and an explicit opt-in to transmit document
content to the external provider.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator


class RunMode(StrEnum):
    OFFLINE = "offline"
    LIVE = "live"


class ConfigurationError(ValueError):
    """Raised when settings are missing or inconsistent for the selected mode."""


_TRUE = {"1", "true", "yes", "on"}


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: RunMode = RunMode.OFFLINE
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    vision_model: str | None = None
    allow_external_transmission: bool = False
    model_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    model_max_retries: int = Field(default=2, ge=0, le=5)

    max_upload_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    max_pdf_pages: int = Field(default=20, gt=0)
    max_image_pixels: int = Field(default=40_000_000, gt=0)

    tesseract_cmd: str = "tesseract"
    ocr_timeout_seconds: float = Field(default=60.0, gt=0)
    min_field_confidence: float = Field(default=0.70, ge=0, le=1)
    max_extraction_attempts: int = Field(default=3, ge=1, le=5)

    artifacts_dir: Path = Path("outputs")

    # LIVE-only model roles (text decisions reuse the configured multimodal model).
    reasoning_model: str | None = None  # DUCO_REASONING_MODEL; defaults to vision_model
    tts_model: str | None = None  # DUCO_TTS_MODEL; offline local speech is used otherwise
    tts_voice: str = "alloy"

    # Mock insurer services: in-process unless URLs are configured (docker compose).
    insurer1_url: str | None = None
    insurer2_url: str | None = None
    insurer_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    insurer_max_attempts: int = Field(default=3, ge=1, le=6)

    # Workflow bounds.
    max_graph_steps: int = Field(default=60, ge=10, le=200)
    max_node_retries: int = Field(default=2, ge=0, le=5)
    workflow_timeout_seconds: float = Field(default=300.0, gt=0)

    @model_validator(mode="after")
    def _check_live_requirements(self) -> Settings:
        if self.mode is RunMode.LIVE:
            missing = [
                name
                for name, value in (
                    ("OPENAI_API_KEY", self.openai_api_key),
                    ("DUCO_VISION_MODEL", self.vision_model),
                )
                if not value
            ]
            if missing:
                raise ConfigurationError(f"LIVE mode requires: {', '.join(missing)}")
            if not self.allow_external_transmission:
                raise ConfigurationError(
                    "LIVE mode sends document content to an external model provider; "
                    "set DUCO_ALLOW_EXTERNAL_TRANSMISSION=true to confirm this is permitted"
                )
        return self

    @property
    def live(self) -> bool:
        return self.mode is RunMode.LIVE

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = env.get(name, "").strip()
            return value or None

        values: dict[str, object] = {
            "mode": get("DUCO_MODE") or RunMode.OFFLINE,
            "openai_api_key": get("OPENAI_API_KEY"),
            "openai_base_url": get("OPENAI_BASE_URL"),
            "vision_model": get("DUCO_VISION_MODEL"),
            "allow_external_transmission": (get("DUCO_ALLOW_EXTERNAL_TRANSMISSION") or "")
            .lower()
            .strip()
            in _TRUE,
        }
        optional = {
            "model_timeout_seconds": "DUCO_MODEL_TIMEOUT_SECONDS",
            "max_upload_bytes": "DUCO_MAX_UPLOAD_BYTES",
            "tesseract_cmd": "DUCO_TESSERACT_CMD",
            "min_field_confidence": "DUCO_MIN_FIELD_CONFIDENCE",
            "artifacts_dir": "DUCO_ARTIFACTS_DIR",
            "reasoning_model": "DUCO_REASONING_MODEL",
            "tts_model": "DUCO_TTS_MODEL",
            "tts_voice": "DUCO_TTS_VOICE",
            "insurer1_url": "DUCO_INSURER1_URL",
            "insurer2_url": "DUCO_INSURER2_URL",
            "max_graph_steps": "DUCO_MAX_GRAPH_STEPS",
        }
        for field, name in optional.items():
            if (value := get(name)) is not None:
                values[field] = value
        try:
            return cls.model_validate(values)
        except ValidationError as err:  # one error type for callers, field names kept
            detail = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in err.errors()
            )
            # from None: the original error repr includes input values (possibly secrets)
            raise ConfigurationError(f"Invalid configuration: {detail}") from None
