"""Deterministic renderers for clearly labelled SYNTHETIC input documents.

The default specs reproduce the four assessment inputs. Parameters allow tests to render
adversarial variants (wrong totals, conflicting names, injected instructions, heavy noise)
from the same code, so extraction is always exercised on real pixels/text.

Only Pillow's bundled font is used, so rendering works identically on any platform.
Assumptions: A-001 (synthetic data only), A-014 (document formats).
"""

from __future__ import annotations

import io
import random
from dataclasses import dataclass, field

import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BANNER = "SYNTHETIC DOCUMENT - FOR SOFTWARE TESTING ONLY - NOT A REAL RECORD"
PAPER = (247, 245, 238)
INK = (24, 24, 28)
PEN = (28, 58, 150)
A4_200DPI = (1654, 2339)

USER_QUERY_TEXT = (
    "Hi DuCO-Agent, I need to get my knee operated on soon, and Priya has some physical "
    "therapy bills lying around. We have Insurer1 (Plan A) and Insurer2 (Plan B). Can you "
    "help us figure out which plan pays first for my surgery and her bills? How much will "
    "we actually have to pay out of our own pocket? Also, we need the pre-auth letters "
    "generated for both insurers so we don't end up with a claim rejection. Please help!"
)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


@dataclass(frozen=True)
class BillLine:
    description: str
    quantity: int
    rate: str
    amount: str
    dates: str = ""
    code: str = ""


PT_LINES = (
    BillLine("Physical therapy evaluation", 1, "3,000.00", "3,000.00", "05-Oct-2026"),
    BillLine(
        "Therapeutic exercise session", 5, "3,000.00", "15,000.00", "07-Oct-2026 to 28-Oct-2026"
    ),
    BillLine(
        "Therapeutic exercise session", 4, "3,000.00", "12,000.00", "04-Nov-2026 to 25-Nov-2026"
    ),
)

SURGERY_LINES = (
    BillLine("Arthroscopic ACL reconstruction", 1, "3,50,000.00", "3,50,000.00", code="CPT 29888"),
    BillLine("Arthroscopic meniscectomy", 1, "1,00,000.00", "1,00,000.00", code="CPT 29881"),
)


@dataclass(frozen=True)
class ScanEffects:
    rotation_deg: float = 1.4
    noise_dots: int = 2500
    blur_radius: float = 0.6
    seed: int = 412


@dataclass(frozen=True)
class InvoiceSpec:
    patient_name: str = "Priya Sen"
    clinic_name: str = "Synthetic Spine & Sports Physiotherapy Clinic"
    clinic_address: str = "Andheri West, Mumbai (synthetic address)"
    invoice_number: str = "SYN-PT-2026-0412"
    invoice_date: str = "28-Nov-2026"
    referred_for: str = "Chronic back pain"
    lines: tuple[BillLine, ...] = PT_LINES
    total: str = "30,000.00"
    amount_paid: str = "0.00"
    balance_due: str = "30,000.00"
    status: str = "UNPAID"
    annotations: tuple[str, ...] = ("Unpaid - claim from insurance", "Bal. pending, pls follow up")
    extra_text: tuple[str, ...] = ()
    effects: ScanEffects = field(default_factory=ScanEffects)


@dataclass(frozen=True)
class EstimateSpec:
    patient_name: str = "Aarav Sen"
    facility: str = "Synthetic Orthopaedic Surgery Unit (fictional)"
    estimate_number: str = "SYN-EST-2026-1187"
    estimate_date: str = "02-Dec-2026"
    planned_date: str = "To be confirmed"
    lines: tuple[BillLine, ...] = SURGERY_LINES
    total: str = "4,50,000.00"
    notes: tuple[str, ...] = (
        "This is a cost estimate for planned procedures, not a final bill.",
        "Treating surgeon details: to be confirmed by the provider.",
    )
    extra_text: tuple[str, ...] = ()
    effects: ScanEffects = field(
        default_factory=lambda: ScanEffects(rotation_deg=-0.9, noise_dots=1800, seed=1187)
    )
    jpeg_quality: int = 80


@dataclass(frozen=True)
class RadiologySpec:
    patient_name: str = "Aarav Sen"
    facility: str = "Synthetic Diagnostic Imaging Centre (fictional)"
    report_number: str = "SYN-RAD-2026-0918"
    exam_date: str = "18-Nov-2026"
    study: str = "MRI knee (side not stated in the synthetic source record)"
    clinical_history: str = "Sports-related knee injury."
    findings: tuple[str, ...] = (
        "There is a complete tear of the anterior cruciate ligament.",
        "There is a tear of the medial meniscus.",
        "No further findings are described in this synthetic record.",
    )
    impression: tuple[str, ...] = (
        "1. Complete anterior cruciate ligament (ACL) tear.",
        "2. Medial meniscus tear.",
    )
    extra_text: tuple[str, ...] = ()


# --- image helpers ----------------------------------------------------------------------


def _text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, size: int, **kw) -> None:
    draw.text(xy, text, font=_font(size), fill=kw.pop("fill", INK), **kw)


def _handwriting(img: Image.Image, text: str, xy: tuple[int, int], size: int, seed: int) -> None:
    """Draw jittered, slanted pen-coloured text to imitate a handwritten annotation."""
    rng = random.Random(seed)
    font = _font(size)
    width = int(font.getlength(text)) + size * 2
    layer = Image.new("RGBA", (width, size * 3), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    x = size // 2
    for ch in text:
        glyph_font = _font(size + rng.randint(-2, 3))
        draw.text((x, size + rng.randint(-4, 4)), ch, font=glyph_font, fill=(*PEN, 235))
        x += int(glyph_font.getlength(ch)) + rng.randint(-1, 1)
    sheared = layer.transform(
        layer.size,
        Image.Transform.AFFINE,
        (1, 0.28, -size * 0.5, 0, 1, 0),
        Image.Resampling.BICUBIC,
    ).rotate(rng.uniform(-4, -2), expand=True, resample=Image.Resampling.BICUBIC)
    img.paste(sheared, xy, sheared)


def _scan(img: Image.Image, effects: ScanEffects) -> Image.Image:
    rng = random.Random(effects.seed)
    out = img.rotate(
        effects.rotation_deg, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=PAPER
    )
    draw = ImageDraw.Draw(out)
    w, h = out.size
    for _ in range(effects.noise_dots):
        x, y = rng.randrange(w), rng.randrange(h)
        r = rng.choice((1, 1, 1, 2))
        shade = rng.randint(90, 200)
        draw.ellipse((x, y, x + r, y + r), fill=(shade, shade, shade))
    for _ in range(3):  # faint scanner streaks
        x = rng.randrange(w)
        draw.line((x, 0, x + rng.randint(-20, 20), h), fill=(225, 223, 215), width=2)
    if effects.blur_radius > 0:
        out = out.filter(ImageFilter.GaussianBlur(effects.blur_radius))
    return out


def _banner(draw: ImageDraw.ImageDraw, width: int) -> None:
    draw.rectangle((40, 30, width - 40, 90), outline=(170, 30, 30), width=3)
    _text(draw, (60, 44), BANNER, 30, fill=(170, 30, 30))


def _encode(img: Image.Image, fmt: str, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


# --- renderers --------------------------------------------------------------------------


def render_pt_invoice(spec: InvoiceSpec | None = None) -> bytes:
    """Render a scanned-looking physical therapy invoice as PNG bytes (no codes printed)."""
    spec = spec or InvoiceSpec()
    img = Image.new("RGB", A4_200DPI, PAPER)
    draw = ImageDraw.Draw(img)
    width = A4_200DPI[0]
    _banner(draw, width)
    _text(draw, (90, 140), spec.clinic_name, 46)
    _text(draw, (90, 200), spec.clinic_address, 30)
    _text(draw, (90, 280), "TAX INVOICE", 44)
    y = 370
    for label, value in (
        ("Invoice No:", spec.invoice_number),
        ("Invoice Date:", spec.invoice_date),
        ("Patient Name:", spec.patient_name),
        ("Referred For:", spec.referred_for),
    ):
        _text(draw, (90, y), f"{label} {value}", 32)
        y += 56
    y += 40
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    headers = (("Date(s) of Service", 90), ("Description", 560), ("Qty", 1060), ("Rate", 1170))
    for title, x in headers:
        _text(draw, (x, y + 14), title, 28)
    _text(draw, (1400, y + 14), "Amount", 28)
    y += 64
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    y += 24
    for line in spec.lines:
        _text(draw, (90, y), line.dates, 28)
        _text(draw, (560, y), line.description, 28)
        _text(draw, (1075, y), str(line.quantity), 28)
        _text(draw, (1170, y), line.rate, 28)
        _text(draw, (1400, y), line.amount, 28)
        y += 66
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    y += 40
    for label, value in (
        ("Total Charges:", f"INR {spec.total}"),
        ("Amount Paid:", f"INR {spec.amount_paid}"),
        ("Balance Due:", f"INR {spec.balance_due}"),
        ("Payment Status:", spec.status),
    ):
        _text(draw, (900, y), label, 32)
        _text(draw, (1200, y), value, 32)
        y += 58
    y += 30
    for text in spec.extra_text:
        _text(draw, (90, y), text, 28)
        y += 50
    _text(draw, (90, 2180), "All amounts in Indian Rupees (INR). Synthetic invoice.", 26)
    for i, note in enumerate(spec.annotations):
        _handwriting(img, note, (120 + i * 60, 1660 + i * 150), 42, spec.effects.seed + i)
    return _encode(_scan(img, spec.effects), "PNG", optimize=True)


def render_surgical_estimate(spec: EstimateSpec | None = None) -> bytes:
    """Render a surgical billing estimate sheet as JPEG bytes (codes printed explicitly)."""
    spec = spec or EstimateSpec()
    img = Image.new("RGB", A4_200DPI, PAPER)
    draw = ImageDraw.Draw(img)
    width = A4_200DPI[0]
    _banner(draw, width)
    _text(draw, (90, 140), spec.facility, 44)
    _text(draw, (90, 230), "SURGICAL COST ESTIMATE", 44)
    y = 320
    for label, value in (
        ("Estimate No:", spec.estimate_number),
        ("Estimate Date:", spec.estimate_date),
        ("Patient Name:", spec.patient_name),
        ("Planned Procedure Date:", spec.planned_date),
    ):
        _text(draw, (90, y), f"{label} {value}", 32)
        y += 56
    y += 40
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    for title, x in (("Code", 90), ("Procedure", 380), ("Qty", 1060), ("Estimated Amount", 1220)):
        _text(draw, (x, y + 14), title, 28)
    y += 64
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    y += 24
    for line in spec.lines:
        _text(draw, (90, y), line.code, 30)
        _text(draw, (380, y), line.description, 30)
        _text(draw, (1075, y), str(line.quantity), 30)
        _text(draw, (1300, y), line.amount, 30)
        y += 70
    draw.line((80, y, width - 80, y), fill=INK, width=2)
    y += 40
    _text(draw, (700, y), "Total Estimated Charges:", 34)
    _text(draw, (1180, y), f"INR {spec.total}", 34)
    y += 110
    for note in (*spec.notes, *spec.extra_text):
        _text(draw, (90, y), note, 28)
        y += 50
    _text(draw, (90, 2180), "All amounts in Indian Rupees (INR). Synthetic estimate.", 26)
    scanned = _scan(img, spec.effects)
    return _encode(scanned, "JPEG", quality=spec.jpeg_quality)


def render_radiology_pdf(spec: RadiologySpec | None = None) -> bytes:
    """Render a native-text radiology report PDF."""
    spec = spec or RadiologySpec()
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    red = (0.67, 0.12, 0.12)
    page.draw_rect(pymupdf.Rect(36, 28, 559, 52), color=red, width=1.2)
    page.insert_text((44, 44), BANNER, fontname="helv", fontsize=9.5, color=red)
    lines: list[tuple[str, float, str]] = [
        (spec.facility, 15, "hebo"),
        ("RADIOLOGY REPORT", 13, "hebo"),
        ("", 6, "helv"),
        (f"Report No: {spec.report_number}", 11, "helv"),
        (f"Patient Name: {spec.patient_name}", 11, "helv"),
        (f"Exam Date: {spec.exam_date}", 11, "helv"),
        (f"Study: {spec.study}", 11, "helv"),
        ("", 6, "helv"),
        ("Clinical History:", 11, "hebo"),
        (spec.clinical_history, 11, "helv"),
        ("", 6, "helv"),
        ("Findings:", 11, "hebo"),
        *((f, 11, "helv") for f in spec.findings),
        ("", 6, "helv"),
        ("Impression:", 11, "hebo"),
        *((i, 11, "helv") for i in spec.impression),
        ("", 6, "helv"),
        *((t, 11, "helv") for t in spec.extra_text),
        ("Reported by: [radiologist details withheld - synthetic record]", 10, "helv"),
        ("This synthetic report is unsigned and must not be used clinically.", 10, "helv"),
    ]
    y = 84.0
    for text, size, font in lines:
        if text:
            page.insert_text((44, y), text, fontname=font, fontsize=size)
        y += size + 9
    doc.set_metadata({"title": "Synthetic radiology report", "producer": "duco-agent synthetic"})
    data = doc.tobytes(garbage=3, deflate=True, no_new_id=True)
    doc.close()
    return data


def render_scanned_pdf(pdf_bytes: bytes, effects: ScanEffects | None = None) -> bytes:
    """Rasterise a PDF and rebuild it as an image-only (scanned) PDF without a text layer."""
    effects = effects or ScanEffects(rotation_deg=0.8, noise_dots=1500, seed=918)
    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=200)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        png = _encode(_scan(img, effects), "PNG")
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, stream=png)
    data = out.tobytes(garbage=3, deflate=True, no_new_id=True)
    src.close()
    out.close()
    return data
