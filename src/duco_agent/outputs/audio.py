"""Patient-friendly audio briefing: a templated transcript plus real speech synthesis.

The transcript is filled only from canonical CaseResult values (spoken with
``spoken_inr``); no amount is computed here. Speech comes from injected providers:
OpenAI TTS in LIVE mode when a TTS model is configured, otherwise a local offline
synthesizer (macOS ``say`` or ``espeak-ng``/``espeak`` on Linux). The transcript is always
written first and kept; a missing, empty or invalid WAV is deleted and reported as a
failure, never presented as audio.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import wave
from collections.abc import Callable, Sequence
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from duco_agent.config.settings import Settings
from duco_agent.domain.claims import ClaimStatus
from duco_agent.domain.money import PAISA, ZERO
from duco_agent.domain.scenarios import PriorityMode
from duco_agent.schemas.case import Artifact, AuthorizationStatus, CaseResult

TRANSCRIPT_NAME = "transcript.txt"
AUDIO_NAME = "briefing.wav"
MIN_AUDIO_SECONDS = 1.0
LOCAL_TTS_TIMEOUT_SECONDS = 180.0

_CRORE = 10_000_000
_LAKH = 100_000
_THOUSAND = 1_000


def spoken_inr(amount: Decimal) -> str:
    """Indian-system words for TTS, e.g. ``480000`` -> ``"4 lakh 80 thousand rupees"``.

    Digits are kept for each group so every engine reads them naturally; paise are spoken
    only when non-zero.
    """
    if amount < 0:
        raise ValueError("spoken amounts must be non-negative")
    value = amount.quantize(PAISA, rounding=ROUND_HALF_UP)
    whole = int(value)
    paise = int((value - whole) * 100)
    rest = whole
    parts = []
    for size, word in ((_CRORE, "crore"), (_LAKH, "lakh"), (_THOUSAND, "thousand")):
        count, rest = divmod(rest, size)
        if count:
            parts.append(f"{count} {word}")
    if rest:
        parts.append(str(rest))
    if not parts and not paise:
        return "zero rupees"
    rupee_text = f"{' '.join(parts)} {'rupee' if whole == 1 else 'rupees'}" if parts else ""
    paise_text = f"{paise} {'paisa' if paise == 1 else 'paise'}" if paise else ""
    return " and ".join(t for t in (rupee_text, paise_text) if t)


def _plan(case: CaseResult, policy_id: str) -> str:
    return case.policies[policy_id].terms.plan_name.split(" - ")[0]


def _short_document(name: str) -> str:
    """First clause of a required-document name, lower-cased for speech."""
    short = name.split("(")[0].split(",")[0].strip()
    if short[1:2].isupper():  # keep acronyms such as "MRI"
        return short
    return short[:1].lower() + short[1:]


def _documents_sentence(case: CaseResult, claim_id: str, patient: str) -> str:
    docs = list(
        dict.fromkeys(
            d for a in case.authorizations if a.claim_id == claim_id for d in a.required_documents
        )
    )
    if not docs:
        return ""
    named = [_short_document(d) for d in docs[:2]]
    extra = len(docs) - len(named)
    if extra:
        named.append(f"{extra} more in your written summary")
    listed = ", ".join(named[:-1]) + f", and {named[-1]}" if len(named) > 1 else named[0]
    return f"{patient} needs the {listed}."


def build_transcript(case: CaseResult) -> str:
    """Plain-language script of about 60 to 90 seconds, built from canonical values only."""
    scenario = case.selected
    baseline = case.optimization.baseline
    kinds = {c.claim.claim_id: c.kind for c in case.claims}
    sentences = [
        "This summary is based on synthetic records. It is an estimate, "
        "not a guarantee of payment or approval.",
        f"Total expenses are {spoken_inr(scenario.billed)}.",
    ]
    changed = False
    for result in scenario.claims:
        cid = result.claim.claim_id
        patient = result.claim.patient_name
        what = (
            "completed treatment"
            if kinds.get(cid, result.claim.status) is ClaimStatus.ACTUAL
            else "planned procedure"
        )
        order = [_plan(case, pid) for pid in result.order]
        then = ", then ".join(order[1:])
        tail = f", then {then}" if then else ""
        sentences.append(f"For {patient}'s {what}, {order[0]} pays first{tail}.")
        changed = changed or result.order != baseline.claim(cid).order
    if changed:
        sentences.append(
            "This order differs from the employee-first rule, so the policyholder must "
            "confirm it and the insurers must accept it."
        )
    payments = ", and ".join(
        f"{_plan(case, pid)} pays about {spoken_inr(scenario.paid_by(pid))}"
        for pid in case.policies
    )
    sentences.append(f"Overall, {payments}.")
    sentences.append(f"Your family would pay about {spoken_inr(scenario.patient_total)}.")
    savings = case.optimization.savings
    if savings > ZERO and case.selected_mode is PriorityMode.POLICYHOLDER_CHOICE:
        sentences.append(f"That is {spoken_inr(savings)} less than the employee-first order.")
    elif savings > ZERO:
        sentences.append(
            f"A different payer order, if allowed, could save about {spoken_inr(savings)}."
        )
    preauth = sorted(
        {
            claim.claim.patient_name
            for a in case.authorizations
            if a.status is AuthorizationStatus.REQUIRED_NOT_REQUESTED
            for claim in scenario.claims
            if claim.claim.claim_id == a.claim_id
        }
    )
    if any(k is ClaimStatus.PROJECTED for k in kinds.values()):
        sentences.append("Amounts for planned care are estimates.")
    for patient in preauth:
        sentences.append(
            f"{patient}'s procedure needs pre-authorisation first, and approval is not guaranteed."
        )
    if case.provisional:
        sentences.append("Some items are still under review, so figures are provisional.")
    for result in scenario.claims:
        doc = _documents_sentence(case, result.claim.claim_id, result.claim.patient_name)
        if doc:
            sentences.append(doc)
    steps = ["confirm the payer order with the policyholder", "send each claim to its insurers"]
    if preauth:
        steps.append("ask the hospital to request pre-authorisation")
    sentences.append(f"Next steps: {', '.join(steps[:-1])}, and {steps[-1]}.")
    return " ".join(sentences)


class TtsUnavailableError(RuntimeError):
    """No speech engine is available, or synthesis failed."""


class TtsProvider(Protocol):
    name: str

    def synthesize(self, text: str, out_path: Path) -> None:
        """Write ``text`` as speech to ``out_path`` (WAV)."""
        ...


Runner = Callable[..., subprocess.CompletedProcess[bytes]]


class LocalTts:
    """Offline speech: macOS ``say``, else ``espeak-ng``/``espeak`` (Linux)."""

    def __init__(
        self,
        which: Callable[[str], str | None] = shutil.which,
        runner: Runner = subprocess.run,
        timeout_seconds: float = LOCAL_TTS_TIMEOUT_SECONDS,
    ) -> None:
        self._which = which
        self._runner = runner
        self._timeout = timeout_seconds
        self._engine = self._detect()
        self.name = f"local:{Path(self._engine).name}" if self._engine else "local"

    def _detect(self) -> str | None:
        for candidate in ("say", "espeak-ng", "espeak"):
            if path := self._which(candidate):
                return path
        return None

    def _command(self, engine: str, text_file: Path, out_path: Path) -> list[str]:
        if Path(engine).name == "say":
            return [
                engine,
                "-r",
                "170",
                "-o",
                str(out_path),
                "--file-format=WAVE",
                "--data-format=LEI16@22050",
                "-f",
                str(text_file),
            ]
        return [engine, "-s", "160", "-w", str(out_path), "-f", str(text_file)]

    def synthesize(self, text: str, out_path: Path) -> None:
        if self._engine is None:
            raise TtsUnavailableError("no local speech engine found (say, espeak-ng, espeak)")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp:
            text_file = Path(tmp) / "speech.txt"
            text_file.write_text(text, encoding="utf-8")
            try:
                # Fixed argument list from an absolute path resolved by shutil.which; the
                # transcript travels in a file, never through a shell.
                self._runner(
                    self._command(self._engine, text_file, out_path),
                    check=True,
                    capture_output=True,
                    timeout=self._timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise TtsUnavailableError(f"{self.name} timed out after {self._timeout}s") from exc
            except subprocess.CalledProcessError as exc:
                raise TtsUnavailableError(
                    f"{self.name} exited with status {exc.returncode}"
                ) from exc
            except OSError as exc:
                raise TtsUnavailableError(f"{self.name} could not run: {exc}") from exc


OPENAI_PCM_RATE = 24_000  # Hz; the provider's documented raw PCM format


class OpenAITts:
    """LIVE speech via the OpenAI audio API. Only used when explicitly configured."""

    name = "openai"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        if not settings.live or not settings.tts_model:
            raise TtsUnavailableError("OpenAI TTS needs LIVE mode and DUCO_TTS_MODEL")
        self._model = settings.tts_model
        self._voice = settings.tts_voice
        if client is None:
            if settings.openai_api_key is None:
                raise TtsUnavailableError("OPENAI_API_KEY is not set")
            from openai import OpenAI  # imported lazily: OFFLINE mode never needs it

            client = OpenAI(
                api_key=settings.openai_api_key.get_secret_value(),
                base_url=settings.openai_base_url,
                timeout=settings.model_timeout_seconds,
                max_retries=settings.model_max_retries,
            )
        self._client = client

    def synthesize(self, text: str, out_path: Path) -> None:
        """Request raw PCM and write the WAV header locally.

        The provider's streamed WAV carries placeholder sizes in its header, which makes
        the duration unreadable; raw PCM (24 kHz, 16-bit, mono) avoids that.
        """
        import openai

        try:
            response = self._client.audio.speech.create(
                model=self._model, voice=self._voice, input=text, response_format="pcm"
            )
        except openai.OpenAIError as exc:
            raise TtsUnavailableError(f"OpenAI TTS failed: {type(exc).__name__}") from exc
        content = getattr(response, "content", None)
        if isinstance(content, bytes | bytearray):
            pcm = bytes(content)
        elif callable(getattr(response, "read", None)):
            pcm = response.read()
        else:
            raise TtsUnavailableError("OpenAI TTS response contained no audio bytes")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(OPENAI_PCM_RATE)
            wav.writeframes(pcm)


class AudioResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["generated", "failed"]
    provider: str | None
    audio_path: Path | None
    duration_seconds: float | None
    transcript_path: Path
    error: str | None


def wav_duration(path: Path) -> float:
    """Duration in seconds of a PCM WAV file; ``ValueError`` if it is not a usable WAV."""
    try:
        with wave.open(str(path), "rb") as wav:
            frames, rate = wav.getnframes(), wav.getframerate()
            frame_bytes = wav.getsampwidth() * wav.getnchannels()
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError(f"not a readable WAV file: {exc}") from exc
    if rate <= 0 or frames <= 0:
        raise ValueError("WAV file contains no audio frames")
    if frames * frame_bytes > path.stat().st_size:
        raise ValueError("WAV header declares more audio than the file contains")
    return frames / rate


def _validated_duration(path: Path) -> float:
    if not path.is_file() or path.stat().st_size <= 44:
        raise ValueError("audio file is missing or empty")
    with path.open("rb") as handle:
        header = handle.read(12)
    if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        raise ValueError("audio file is not a RIFF/WAVE container")
    duration = wav_duration(path)
    if duration <= MIN_AUDIO_SECONDS:
        raise ValueError(f"audio is too short ({duration:.2f}s)")
    return duration


def default_providers(settings: Settings) -> list[TtsProvider]:
    providers: list[TtsProvider] = []
    if settings.live and settings.tts_model:
        providers.append(OpenAITts(settings))
    providers.append(LocalTts())
    return providers


def generate_audio(
    case: CaseResult, out_dir: Path, providers: Sequence[TtsProvider]
) -> AudioResult:
    """Write the transcript, then try each provider until one yields a valid WAV."""
    out_dir.mkdir(parents=True, exist_ok=True)
    transcript = build_transcript(case)
    transcript_path = out_dir / TRANSCRIPT_NAME
    transcript_path.write_text(transcript + "\n", encoding="utf-8")
    audio_path = out_dir / AUDIO_NAME
    errors: list[str] = []
    for provider in providers:
        audio_path.unlink(missing_ok=True)
        try:
            provider.synthesize(transcript, audio_path)
            duration = _validated_duration(audio_path)
        except Exception as exc:  # provider boundary: record every failure, try the next one
            audio_path.unlink(missing_ok=True)
            errors.append(f"{provider.name}: {exc}")
            continue
        return AudioResult(
            status="generated",
            provider=provider.name,
            audio_path=audio_path,
            duration_seconds=duration,
            transcript_path=transcript_path,
            error=None,
        )
    return AudioResult(
        status="failed",
        provider=None,
        audio_path=None,
        duration_seconds=None,
        transcript_path=transcript_path,
        error="; ".join(errors) or "no speech providers configured",
    )


def _artifact(path: Path, kind: str, description: str) -> Artifact:
    return Artifact(
        name=path.name,
        kind=kind,
        path=path,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        size_bytes=path.stat().st_size,
        description=description,
    )


def audio_artifacts(result: AudioResult) -> list[Artifact]:
    artifacts = [_artifact(result.transcript_path, "txt", "Audio briefing transcript")]
    if result.status == "generated" and result.audio_path is not None:
        artifacts.append(
            _artifact(
                result.audio_path,
                "wav",
                f"Patient audio briefing ({result.duration_seconds:.0f}s, {result.provider})",
            )
        )
    return artifacts
