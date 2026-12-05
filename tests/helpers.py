"""Test helpers shared across suites (importable because pytest adds tests/ to sys.path)."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image

from duco_agent.extraction.files import UploadedFile
from duco_agent.extraction.ocr import OcrLine, OcrResult
from duco_agent.extraction.text import SourceLine
from duco_agent.extraction.vision import VField, VisionBilling, VLine
from duco_agent.schemas.evidence import ExtractionMethod

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "fixtures" / "inputs"

# Skipped locally without Tesseract; CI sets DUCO_REQUIRE_TESSERACT=1 so these tests fail
# instead of silently skipping if the OCR engine is missing there.
requires_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None and os.environ.get("DUCO_REQUIRE_TESSERACT") != "1",
    reason="Tesseract OCR is not installed",
)


def upload(name: str, *, as_name: str | None = None) -> UploadedFile:
    return UploadedFile(as_name or name, (INPUTS / name).read_bytes())


def lines(*texts: str, confidence: float = 0.95, doc_id: str = "doc-test") -> list[SourceLine]:
    return [SourceLine(t, confidence, 1, ExtractionMethod.OCR, doc_id) for t in texts]


class ScriptedOcr:
    """Deterministic OCR fake: returns the next scripted page per call (or raises)."""

    def __init__(self, pages: Sequence[Sequence[str] | Exception], confidence: float = 0.95):
        self._pages = list(pages)
        self._confidence = confidence
        self.calls = 0

    def recognize(self, image: Image.Image, *, psm: int = 6) -> OcrResult:
        page = self._pages[min(self.calls, len(self._pages) - 1)]
        self.calls += 1
        if isinstance(page, Exception):
            raise page
        return OcrResult(tuple(OcrLine(t, self._confidence) for t in page), engine="scripted")


def vision_bill(  # shared by unit and integration vision tests
    total_quote: str = "Total Charges: INR 30,000.00",
) -> VisionBilling:
    none = VField(value=None, quote=None)
    return VisionBilling(
        document_kind="invoice",
        patient_name=VField(value="Priya Sen", quote="Patient Name: Priya Sen"),
        provider_name=none,
        document_number=none,
        document_date=VField(value="28-Nov-2026", quote="Invoice Date: 28-Nov-2026"),
        stated_diagnosis=none,
        line_items=[
            VLine(
                description="Physical therapy evaluation",
                service_dates="05-Oct-2026",
                quantity="1",
                unit_rate="3,000.00",
                amount="30,000.00",
                printed_code=None,
                quote="05-Oct-2026 Physical therapy evaluation 1 3,000.00 30,000.00",
            ),
            VLine(
                description="bad amount",
                service_dates=None,
                quantity=None,
                unit_rate=None,
                amount="about thirty",
                printed_code=None,
                quote="x",
            ),
        ],
        total=VField(value="30,000.00", quote=total_quote),
        amount_paid=none,
        balance_due=none,
        payment_status=VField(value="unpaid", quote="Payment Status: UNPAID"),
        suspicious_instructions=[],
    )
