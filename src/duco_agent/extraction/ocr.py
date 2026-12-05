"""OCR engine interface and a Tesseract CLI implementation (TSV output with confidences)."""

from __future__ import annotations

import io
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

from PIL import Image


class OcrError(RuntimeError):
    """Raised when OCR cannot run or produces unusable output."""


@dataclass(frozen=True)
class OcrLine:
    text: str
    confidence: float  # 0..1, mean of word confidences


@dataclass(frozen=True)
class OcrResult:
    lines: tuple[OcrLine, ...]
    engine: str

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def mean_confidence(self) -> float:
        weighted = [(line.confidence, len(line.text)) for line in self.lines if line.text]
        total = sum(w for _, w in weighted)
        return sum(c * w for c, w in weighted) / total if total else 0.0


class OcrEngine(Protocol):
    def recognize(self, image: Image.Image, *, psm: int = 6) -> OcrResult: ...


def parse_tsv(tsv: str) -> tuple[OcrLine, ...]:
    """Group Tesseract TSV word rows into lines with mean word confidence."""
    groups: dict[tuple[str, str, str, str], list[tuple[str, float]]] = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        word, conf = cols[11].strip(), float(cols[10])
        if not word or conf < 0:
            continue
        groups.setdefault((cols[1], cols[2], cols[3], cols[4]), []).append((word, conf))
    lines = []
    for words in groups.values():
        text = " ".join(w for w, _ in words)
        conf = sum(c for _, c in words) / len(words) / 100
        lines.append(OcrLine(text=text, confidence=round(min(max(conf, 0.0), 1.0), 4)))
    return tuple(lines)


class TesseractOcr:
    """Runs the Tesseract CLI (no Python wrapper dependency)."""

    def __init__(self, cmd: str = "tesseract", timeout_seconds: float = 60.0, lang: str = "eng"):
        self._cmd = cmd
        self._timeout = timeout_seconds
        self._lang = lang

    def available(self) -> bool:
        return shutil.which(self._cmd) is not None

    def recognize(self, image: Image.Image, *, psm: int = 6) -> OcrResult:
        exe = shutil.which(self._cmd)
        if exe is None:
            raise OcrError(f"Tesseract executable '{self._cmd}' not found")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        try:
            proc = subprocess.run(
                [exe, "stdin", "stdout", "--psm", str(psm), "-l", self._lang, "tsv"],
                input=buf.getvalue(),
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OcrError(f"Tesseract timed out after {self._timeout}s") from exc
        if proc.returncode != 0:
            raise OcrError(f"Tesseract failed: {proc.stderr.decode(errors='replace')[:200]}")
        return OcrResult(
            lines=parse_tsv(proc.stdout.decode("utf-8", errors="replace")), engine="tesseract"
        )
