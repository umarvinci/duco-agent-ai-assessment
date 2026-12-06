"""Audio briefing: spoken amounts, transcript content and honest provider handling.

Golden spoken amounts restate the reference case values derived independently in the COB
golden tests: total 4,80,000; Plan A 1,03,500; Plan B 3,50,000; household 26,500;
savings vs employee-first 3,100.
"""

from __future__ import annotations

import math
import os
import struct
import wave
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from case_helpers import reference_case
from pydantic import SecretStr

from duco_agent.config.settings import RunMode, Settings
from duco_agent.outputs.audio import (
    AUDIO_NAME,
    LocalTts,
    OpenAITts,
    TtsUnavailableError,
    audio_artifacts,
    build_transcript,
    default_providers,
    generate_audio,
    spoken_inr,
    wav_duration,
)
from duco_agent.schemas.case import CaseResult


@pytest.fixture(scope="module")
def case() -> CaseResult:
    return reference_case()


@pytest.mark.parametrize(
    ("amount", "spoken"),
    [
        ("0", "zero rupees"),
        ("0.00", "zero rupees"),
        ("1", "1 rupee"),
        ("999", "999 rupees"),
        ("5900", "5 thousand 900 rupees"),
        ("26500", "26 thousand 500 rupees"),
        ("103500", "1 lakh 3 thousand 500 rupees"),
        ("480000", "4 lakh 80 thousand rupees"),
        ("12345678.50", "1 crore 23 lakh 45 thousand 678 rupees and 50 paise"),
        ("0.75", "75 paise"),
        ("200000000", "20 crore rupees"),
    ],
)
def test_spoken_inr(amount: str, spoken: str) -> None:
    assert spoken_inr(Decimal(amount)) == spoken


def test_spoken_inr_rejects_negative() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        spoken_inr(Decimal("-1"))


def test_transcript_length_and_content(case: CaseResult) -> None:
    text = build_transcript(case)
    words = len(text.split())
    assert 150 <= words <= 210, words
    assert text.startswith("This summary is based on synthetic records.")
    assert "not a guarantee" in text
    for phrase in (
        "4 lakh 80 thousand rupees",  # total billed
        "1 lakh 3 thousand 500 rupees",  # Plan A
        "3 lakh 50 thousand rupees",  # Plan B
        "26 thousand 500 rupees",  # household out-of-pocket
        "3 thousand 100 rupees",  # savings vs employee-first
        "pre-authorisation",
        "Plan B pays first",
        "policyholder must confirm",
        "provisional",
        "Next steps",
    ):
        assert phrase in text, phrase
    assert "INR" not in text and "Decimal" not in text


def test_transcript_uses_case_values(case: CaseResult) -> None:
    text = build_transcript(case)
    best = case.optimization.best
    assert spoken_inr(best.patient_total) in text
    assert spoken_inr(case.optimization.savings) in text
    for pid in case.policies:
        assert spoken_inr(best.paid_by(pid)) in text


def _write_tone(path: Path, seconds: float = 1.5, rate: int = 8000) -> None:
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(seconds * rate))
    )
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames)


class ToneTts:
    name = "fake-tone"

    def synthesize(self, text: str, out_path: Path) -> None:
        _write_tone(out_path)


class EmptyTts:
    name = "fake-empty"

    def synthesize(self, text: str, out_path: Path) -> None:
        out_path.write_bytes(b"")


class ShortTts:
    name = "fake-short"

    def synthesize(self, text: str, out_path: Path) -> None:
        _write_tone(out_path, seconds=0.5)


class RaisingTts:
    name = "fake-raising"

    def synthesize(self, text: str, out_path: Path) -> None:
        raise TtsUnavailableError("engine exploded")


def test_generate_audio_with_valid_provider(case: CaseResult, tmp_path: Path) -> None:
    result = generate_audio(case, tmp_path, [ToneTts()])
    assert result.status == "generated"
    assert result.provider == "fake-tone"
    assert result.audio_path == tmp_path / AUDIO_NAME
    assert result.duration_seconds == pytest.approx(1.5)
    assert result.transcript_path.read_text(encoding="utf-8").strip() == build_transcript(case)
    kinds = [a.kind for a in audio_artifacts(result)]
    assert kinds == ["txt", "wav"]


def test_generate_audio_empty_file_fails_and_is_removed(case: CaseResult, tmp_path: Path) -> None:
    result = generate_audio(case, tmp_path, [EmptyTts()])
    assert result.status == "failed"
    assert result.audio_path is None
    assert not (tmp_path / AUDIO_NAME).exists()
    assert result.transcript_path.is_file()
    assert "fake-empty" in (result.error or "")
    assert [a.kind for a in audio_artifacts(result)] == ["txt"]


def test_generate_audio_too_short_fails(case: CaseResult, tmp_path: Path) -> None:
    result = generate_audio(case, tmp_path, [ShortTts()])
    assert result.status == "failed"
    assert "too short" in (result.error or "")
    assert not (tmp_path / AUDIO_NAME).exists()


def test_generate_audio_raising_provider_then_fallback(case: CaseResult, tmp_path: Path) -> None:
    failed = generate_audio(case, tmp_path, [RaisingTts()])
    assert failed.status == "failed"
    assert "engine exploded" in (failed.error or "")
    assert failed.transcript_path.is_file()

    recovered = generate_audio(case, tmp_path, [RaisingTts(), ToneTts()])
    assert recovered.status == "generated"
    assert recovered.provider == "fake-tone"


def test_generate_audio_without_providers(case: CaseResult, tmp_path: Path) -> None:
    result = generate_audio(case, tmp_path, [])
    assert result.status == "failed"
    assert result.error == "no speech providers configured"


def test_wav_duration_rejects_invalid(tmp_path: Path) -> None:
    bogus = tmp_path / "x.wav"
    bogus.write_bytes(b"not audio at all")
    with pytest.raises(ValueError):
        wav_duration(bogus)
    empty = tmp_path / "empty.wav"
    with wave.open(str(empty), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
    with pytest.raises(ValueError, match="no audio frames"):
        wav_duration(empty)


def test_local_tts_without_engine_is_unavailable(tmp_path: Path) -> None:
    tts = LocalTts(which=lambda _: None)
    with pytest.raises(TtsUnavailableError, match="no local speech engine"):
        tts.synthesize("hello", tmp_path / "out.wav")


def test_local_tts_builds_espeak_command(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def which(name: str) -> str | None:
        return "/usr/bin/espeak-ng" if name == "espeak-ng" else None

    def runner(cmd: list[str], **kwargs: object) -> None:
        calls.append(cmd)
        assert kwargs["check"] is True and kwargs["timeout"]

    tts = LocalTts(which=which, runner=runner)
    tts.synthesize("hello", tmp_path / "out.wav")
    assert tts.name == "local:espeak-ng"
    assert calls[0][:5] == ["/usr/bin/espeak-ng", "-s", "160", "-w", str(tmp_path / "out.wav")]


def _engine_available() -> bool:
    return LocalTts().name != "local"


@pytest.mark.skipif(
    not _engine_available() and os.environ.get("DUCO_REQUIRE_TTS") != "1",
    reason="no local speech engine (say/espeak-ng); set DUCO_REQUIRE_TTS=1 to require it",
)
def test_local_tts_real_synthesis(case: CaseResult, tmp_path: Path) -> None:
    result = generate_audio(case, tmp_path, [LocalTts()])
    assert result.status == "generated", result.error
    assert result.duration_seconds is not None
    assert 40 <= result.duration_seconds <= 110, result.duration_seconds
    print(f"local TTS ({result.provider}) duration: {result.duration_seconds:.1f}s")


def _live_settings(tts_model: str | None = "tts-test-model") -> Settings:
    return Settings(
        mode=RunMode.LIVE,
        openai_api_key=SecretStr("test-key-not-real"),
        vision_model="vision-test-model",
        allow_external_transmission=True,
        tts_model=tts_model,
    )


def test_openai_tts_wraps_raw_pcm_in_a_valid_wav(tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []
    pcm = b"\x01\x00" * 24_000 * 2  # two seconds of 16-bit mono at 24 kHz

    def create(**kwargs: object) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(content=pcm)

    client = SimpleNamespace(audio=SimpleNamespace(speech=SimpleNamespace(create=create)))
    tts = OpenAITts(_live_settings(), client=client)
    out = tmp_path / "live.wav"
    tts.synthesize("hello", out)
    assert wav_duration(out) == 2.0
    with wave.open(str(out), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24_000)
        assert wav.readframes(wav.getnframes()) == pcm
    assert calls == [
        {"model": "tts-test-model", "voice": "alloy", "input": "hello", "response_format": "pcm"}
    ]


def test_wav_with_placeholder_header_sizes_is_rejected(tmp_path: Path) -> None:
    """A streamed WAV whose header claims ~4 GB of audio must not pass validation."""
    out = tmp_path / "streamed.wav"
    with wave.open(str(out), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24_000)
        wav.writeframes(b"\x00\x00" * 24_000)
    data = bytearray(out.read_bytes())
    data[4:8] = data[40:44] = b"\xff\xff\xff\xff"  # RIFF and data chunk sizes
    out.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="more audio than the file contains"):
        wav_duration(out)


def test_openai_tts_requires_model_and_live_mode() -> None:
    with pytest.raises(TtsUnavailableError, match="DUCO_TTS_MODEL"):
        OpenAITts(_live_settings(tts_model=None), client=object())
    with pytest.raises(TtsUnavailableError):
        OpenAITts(Settings(tts_model="tts-test-model"), client=object())


def test_default_providers_offline_uses_local_only() -> None:
    providers = default_providers(Settings())
    assert len(providers) == 1
    assert isinstance(providers[0], LocalTts)
