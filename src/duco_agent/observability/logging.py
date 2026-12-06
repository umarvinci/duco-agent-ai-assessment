"""Logging with redaction of secrets and personal data (names supplied per run)."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9_-]{8,}"), "[REDACTED_KEY]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?i)(patient name\s*[:\-]\s*)([^\n,;]+)"), r"\1[REDACTED_NAME]"),
    (re.compile(r"\b\d{10}\b"), "[REDACTED_NUMBER]"),
)


def redact(text: str, names: Iterable[str] = ()) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    for name in names:
        if name:
            text = re.sub(re.escape(name), "[REDACTED_NAME]", text, flags=re.IGNORECASE)
    return text


class RedactingFilter(logging.Filter):
    def __init__(self, names: Iterable[str] = ()) -> None:
        super().__init__()
        self.names = tuple(names)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage(), self.names)
        record.args = ()
        return True


def get_logger(name: str = "duco_agent", names: Iterable[str] = ()) -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter(names))
    return logger
