"""Unit tests: INR parsing, dates, upload validation, safe filenames and settings."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from duco_agent.config.settings import ConfigurationError, RunMode, Settings
from duco_agent.extraction.files import (
    FileValidationError,
    UploadedFile,
    safe_filename,
    sniff_kind,
    validate_upload,
)
from duco_agent.extraction.text import money_tokens, parse_dates, parse_inr
from duco_agent.schemas.documents import FileKind


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("3,50,000.00", "350000.00"),  # Indian lakh grouping
        ("350,000", "350000.00"),  # Western grouping
        ("1,00,000", "100000.00"),
        ("INR 30,000.00", "30000.00"),
        ("Rs. 3,000.00", "3000.00"),
        ("0.00", "0.00"),
        ("12000.5", "12000.50"),
    ],
)
def test_parse_inr_valid(token: str, expected: str) -> None:
    assert parse_inr(token) == Decimal(expected)


@pytest.mark.parametrize(
    "token", ["3,5,000", "35,00,00", "12,3456", "1.234", "abc", "", "3,000.0.0"]
)
def test_parse_inr_rejects_ambiguous_grouping(token: str) -> None:
    assert parse_inr(token) is None


@given(st.integers(min_value=0, max_value=10**9), st.integers(min_value=0, max_value=99))
def test_parse_inr_round_trips_indian_format(rupees: int, paise: int) -> None:
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    formatted = ",".join([*groups, tail]) if groups else tail
    assert parse_inr(f"{formatted}.{paise:02d}") == Decimal(f"{rupees}.{paise:02d}")


def test_money_tokens_ignore_dates_and_quantities() -> None:
    tokens = money_tokens("07-Oct-2026 Therapeutic exercise session 5 3,000.00 15,000.00")
    assert [v for v, _ in tokens] == [Decimal("3000.00"), Decimal("15000.00")]


def test_parse_dates_skips_ocr_garbage() -> None:
    assert parse_dates("96-Oct-2026 and 05-Oct-2026") == [date(2026, 10, 5)]


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"\x89PNG\r\n\x1a\n" + b"0" * 10, FileKind.PNG),
        (b"\xff\xd8\xff\xe0" + b"0" * 10, FileKind.JPEG),
        (b"%PDF-1.7\n", FileKind.PDF),
        ("plain text ₹".encode(), FileKind.TEXT),
        (b"\x00\x01\x02binary", None),
        (b"\xff\xfe\xfa", None),
    ],
)
def test_sniff_kind_uses_content(data: bytes, kind: FileKind | None) -> None:
    assert sniff_kind(data) is kind


def test_validate_upload_rejects_extension_mismatch() -> None:
    with pytest.raises(FileValidationError, match="does not match"):
        validate_upload(UploadedFile("invoice.png", b"%PDF-1.7\n"), max_bytes=100, document_id="d")


@pytest.mark.parametrize(
    ("data", "message"), [(b"", "empty"), (b"x" * 101, "limit"), (b"\x00\x00", "unsupported")]
)
def test_validate_upload_rejects_bad_files(data: bytes, message: str) -> None:
    with pytest.raises(FileValidationError, match=message):
        validate_upload(UploadedFile("a.txt", data), max_bytes=100, document_id="d")


def test_validate_upload_metadata() -> None:
    meta = validate_upload(
        UploadedFile("../../etc/My Bill.TXT", b"hello"), max_bytes=100, document_id="d1"
    )
    assert meta.safe_filename == "My_Bill.txt"
    assert meta.file_kind is FileKind.TEXT
    assert meta.size_bytes == 5
    assert len(meta.sha256) == 64


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("../../secret.pdf", "secret.pdf"),
        ("C:\\Users\\x\\scan.JPG", "scan.jpg"),
        ("..", "upload"),
        ("rëport (1).png", "report_1_.png"),
        (".hidden", "hidden"),
    ],
)
def test_safe_filename(name: str, expected: str) -> None:
    assert safe_filename(name) == expected


def test_settings_default_offline() -> None:
    settings = Settings.from_env({})
    assert settings.mode is RunMode.OFFLINE
    assert not settings.live


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"DUCO_MODE": "live"}, "OPENAI_API_KEY"),
        ({"DUCO_MODE": "live", "OPENAI_API_KEY": "k"}, "DUCO_VISION_MODEL"),
        ({"DUCO_MODE": "live", "OPENAI_API_KEY": "k", "DUCO_VISION_MODEL": "m"}, "EXTERNAL"),
    ],
)
def test_live_mode_requires_key_model_and_transmission_opt_in(env: dict, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        Settings.from_env(env)


def test_live_mode_valid_and_key_hidden() -> None:
    settings = Settings.from_env(
        {
            "DUCO_MODE": "live",
            "OPENAI_API_KEY": "sk-test-not-real",
            "DUCO_VISION_MODEL": "configured-model",
            "DUCO_ALLOW_EXTERNAL_TRANSMISSION": "true",
        }
    )
    assert settings.live
    assert "sk-test-not-real" not in repr(settings)
