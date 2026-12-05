"""Upload validation: size limits, content sniffing and safe filenames."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePath

from duco_agent.schemas.documents import DocumentMetadata, FileKind


class FileValidationError(ValueError):
    """Raised when an uploaded file is rejected before any parsing."""


_EXTENSIONS: dict[FileKind, tuple[str, ...]] = {
    FileKind.PNG: (".png",),
    FileKind.JPEG: (".jpg", ".jpeg"),
    FileKind.PDF: (".pdf",),
    FileKind.TEXT: (".txt",),
}
_MEDIA_TYPES = {
    FileKind.PNG: "image/png",
    FileKind.JPEG: "image/jpeg",
    FileKind.PDF: "application/pdf",
    FileKind.TEXT: "text/plain",
}
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class UploadedFile:
    filename: str
    data: bytes


def safe_filename(name: str, max_length: int = 100) -> str:
    """Return a filesystem-safe basename (no directories, control or exotic characters)."""
    base = PurePath(name.replace("\\", "/")).name
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    base = _UNSAFE.sub("_", base).strip("._") or "upload"
    stem, dot, ext = base.rpartition(".")
    if dot and len(ext) <= 5:
        return f"{stem[: max_length - len(ext) - 1]}.{ext.lower()}"
    return base[:max_length]


def sniff_kind(data: bytes) -> FileKind | None:
    """Identify the file type from its content (magic bytes), never from its name."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return FileKind.PNG
    if data.startswith(b"\xff\xd8\xff"):
        return FileKind.JPEG
    if data.lstrip()[:5] == b"%PDF-":
        return FileKind.PDF
    if b"\x00" not in data[:4096]:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return FileKind.TEXT
    return None


def validate_upload(upload: UploadedFile, *, max_bytes: int, document_id: str) -> DocumentMetadata:
    """Validate size, content type and extension agreement; return document metadata."""
    size = len(upload.data)
    if size == 0:
        raise FileValidationError("file is empty")
    if size > max_bytes:
        raise FileValidationError(f"file is {size:,} bytes; limit is {max_bytes:,}")
    kind = sniff_kind(upload.data)
    if kind is None:
        raise FileValidationError("unsupported or unrecognised file content")
    safe = safe_filename(upload.filename)
    ext = PurePath(safe).suffix.lower()
    if ext not in _EXTENSIONS[kind]:
        raise FileValidationError(
            f"file extension '{ext or '(none)'}' does not match detected content type '{kind}'"
        )
    return DocumentMetadata(
        document_id=document_id,
        original_filename=upload.filename[:255],
        safe_filename=safe,
        file_kind=kind,
        media_type=_MEDIA_TYPES[kind],
        size_bytes=size,
        sha256=hashlib.sha256(upload.data).hexdigest(),
    )
