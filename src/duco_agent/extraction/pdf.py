"""PDF handling with PyMuPDF: native text first, rasterisation for scanned pages."""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf
from PIL import Image

MIN_NATIVE_CHARS = 40  # fewer characters than this on a page => treat the page as scanned


class PdfError(ValueError):
    """Raised for unreadable, encrypted or oversized PDFs."""


@dataclass(frozen=True)
class PdfPage:
    number: int  # 1-based
    native_text: str
    image: Image.Image | None  # set only when the page needs OCR

    @property
    def is_scanned(self) -> bool:
        return self.image is not None


def read_pdf(data: bytes, *, max_pages: int, dpi: int = 200) -> tuple[PdfPage, ...]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises several internal exception types
        raise PdfError(f"cannot open PDF: {exc}") from exc
    try:
        if doc.needs_pass:
            raise PdfError("encrypted PDFs are not supported")
        if doc.page_count > max_pages:
            raise PdfError(f"PDF has {doc.page_count} pages; limit is {max_pages}")
        pages = []
        for index, page in enumerate(doc, start=1):
            text = page.get_text("text").strip()
            image = None
            if len(text) < MIN_NATIVE_CHARS:
                pix = page.get_pixmap(dpi=dpi)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            pages.append(PdfPage(number=index, native_text=text, image=image))
        return tuple(pages)
    finally:
        doc.close()
