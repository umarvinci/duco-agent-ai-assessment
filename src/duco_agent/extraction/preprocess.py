"""Image preprocessing for OCR: orientation, grayscale, denoise, contrast and deskew."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from PIL import Image, ImageFilter, ImageOps


class PreprocessVariant(StrEnum):
    STANDARD = "standard"  # grayscale, denoise, contrast, deskew
    BINARIZED = "binarized"  # STANDARD + stronger denoise + global threshold
    RAW = "raw"  # orientation fix only


@dataclass(frozen=True)
class PreprocessResult:
    image: Image.Image
    steps: tuple[str, ...]
    skew_correction_deg: float


def estimate_skew(gray: Image.Image, max_angle: float = 5.0, step: float = 0.25) -> float:
    """Return the rotation (degrees, counter-clockwise) that best aligns text rows.

    Projection-profile method: text lines produce sharp peaks in row darkness when level,
    so the rotation maximising the variance of row means is chosen.
    """
    small = gray.copy()
    small.thumbnail((900, 900))
    inverted = ImageOps.invert(ImageOps.autocontrast(small))
    best_angle, best_score = 0.0, -1.0
    steps = round(max_angle / step)
    for i in range(-steps, steps + 1):
        angle = i * step
        rotated = inverted.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=0)
        rows = list(rotated.resize((1, rotated.height), Image.Resampling.BOX).get_flattened_data())
        mean = sum(rows) / len(rows)
        score = sum((r - mean) ** 2 for r in rows)
        if score > best_score + 1e-9:
            best_angle, best_score = angle, score
    return best_angle


def preprocess(image: Image.Image, variant: PreprocessVariant = PreprocessVariant.STANDARD):
    """Prepare an image for OCR. Returns the processed image and the steps applied."""
    steps: list[str] = ["exif_transpose"]
    img = ImageOps.exif_transpose(image) or image
    if variant is PreprocessVariant.RAW:
        return PreprocessResult(img.convert("RGB"), tuple(steps), 0.0)
    gray = img.convert("L")
    steps.append("grayscale")
    if gray.width < 1500:
        scale = 2000 / gray.width
        gray = gray.resize((2000, int(gray.height * scale)), Image.Resampling.LANCZOS)
        steps.append(f"upscale_x{scale:.2f}")
    gray = gray.filter(ImageFilter.MedianFilter(3 if variant is PreprocessVariant.STANDARD else 5))
    steps.append("median_denoise")
    gray = ImageOps.autocontrast(gray, cutoff=1)
    steps.append("autocontrast")
    angle = estimate_skew(gray)
    if angle:
        gray = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        steps.append(f"deskew_{angle:+.2f}deg")
    if variant is PreprocessVariant.BINARIZED:
        gray = gray.point(lambda v: 255 if v > 165 else 0)
        steps.append("threshold_165")
    return PreprocessResult(gray, tuple(steps), angle)
