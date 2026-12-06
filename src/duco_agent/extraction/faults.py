"""Deterministic OCR fault injection for resilience demos and tests (never used by default)."""

from __future__ import annotations

from PIL import Image

from duco_agent.extraction.ocr import OcrEngine, OcrError, OcrResult


class FaultyOcr:
    """Wraps a real OCR engine and fails its first ``failures`` calls with ``OcrError``.

    Simulates a transient OCR outage or an unreadable first pass, so the intake agent's
    fallback strategies and the validation agent's re-extraction loop can be exercised.
    """

    def __init__(self, inner: OcrEngine, failures: int) -> None:
        self._inner = inner
        self._remaining = failures
        self.injected = 0

    def recognize(self, image: Image.Image, *, psm: int = 6) -> OcrResult:
        if self._remaining > 0:
            self._remaining -= 1
            self.injected += 1
            raise OcrError("injected OCR fault (simulated engine failure)")
        return self._inner.recognize(image, psm=psm)
