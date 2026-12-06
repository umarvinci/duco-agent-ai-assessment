"""Configuration loading: .env never overrides the environment, offline needs nothing,
and configuration errors never echo values (the test values below are fake)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from duco_agent.config.dotenv import env_file_path, load_dotenv, load_settings
from duco_agent.config.settings import ConfigurationError, RunMode, Settings

FAKE_KEY = "sk-test-not-a-real-key-0000"


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_suite_is_isolated_from_local_credentials() -> None:
    assert os.environ["DUCO_ENV_FILE"] == os.devnull
    assert "OPENAI_API_KEY" not in os.environ
    assert not Settings.from_env().live


def test_offline_without_env_file(tmp_path: Path) -> None:
    environ = {"DUCO_ENV_FILE": str(tmp_path / "missing.env")}
    settings = load_settings(environ)
    assert settings.mode is RunMode.OFFLINE and settings.openai_api_key is None


def test_env_file_loads_live_settings(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "# comment\nDUCO_MODE=live\nexport OPENAI_API_KEY='" + FAKE_KEY + "'\n"
        'DUCO_VISION_MODEL="gpt-test"  \nDUCO_ALLOW_EXTERNAL_TRANSMISSION=true # opt-in\n'
        "DUCO_TTS_MODEL=\nnot a line\n",
    )
    environ: dict[str, str] = {"DUCO_ENV_FILE": str(path)}
    settings = load_settings(environ)
    assert settings.live and settings.vision_model == "gpt-test"
    assert settings.openai_api_key.get_secret_value() == FAKE_KEY
    assert settings.allow_external_transmission and settings.tts_model is None
    assert "DUCO_TTS_MODEL" not in environ  # empty values are not set


def test_process_environment_takes_precedence(tmp_path: Path) -> None:
    path = _write(tmp_path, "DUCO_MODE=live\nDUCO_VISION_MODEL=from-file\n")
    environ = {"DUCO_MODE": "offline", "DUCO_VISION_MODEL": "from-shell"}
    loaded = load_dotenv(path, environ)
    assert loaded == []
    assert environ == {"DUCO_MODE": "offline", "DUCO_VISION_MODEL": "from-shell"}


def test_env_file_location_defaults_to_working_directory(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    assert env_file_path({}) == tmp_path / ".env"
    assert env_file_path({"DUCO_ENV_FILE": "/x/custom.env"}) == Path("/x/custom.env")


def test_configuration_errors_never_expose_credentials(tmp_path: Path) -> None:
    path = _write(tmp_path, f"DUCO_MODE=live\nOPENAI_API_KEY={FAKE_KEY}\n")
    environ = {"DUCO_ENV_FILE": str(path), "DUCO_MODEL_TIMEOUT_SECONDS": FAKE_KEY}
    with pytest.raises(ConfigurationError) as info:
        load_settings(environ)
    assert FAKE_KEY not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert FAKE_KEY not in repr(Settings.from_env({"OPENAI_API_KEY": FAKE_KEY}))
