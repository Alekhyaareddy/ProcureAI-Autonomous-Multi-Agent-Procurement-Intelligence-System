"""Safe filename handling and accepted document type policy."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
OCTET_STREAM = "application/octet-stream"


class UnsupportedDocumentError(ValueError):
    """Raised when the filename or declared media type is unsupported."""


def safe_source_filename(filename: str) -> str:
    """Keep a display/provenance basename; never use it as a storage path."""
    if not isinstance(filename, str) or not filename.strip():
        raise UnsupportedDocumentError("A non-empty filename is required")
    normalized = filename.replace("\\", "/")
    basename = PurePosixPath(normalized).name
    basename = "".join(ch for ch in basename if ch >= " " and ch != "\x7f").strip()
    if not basename or basename in {".", ".."}:
        raise UnsupportedDocumentError("Filename does not contain a safe basename")
    if len(basename) > 255:
        raise UnsupportedDocumentError("Filename exceeds 255 characters")
    return basename


def expected_media_type(filename: str) -> tuple[str, str]:
    """Return normalized extension and allowlisted MIME type."""
    suffix = PurePosixPath(filename).suffix.lower()
    media_type = ALLOWED_TYPES.get(suffix)
    if media_type is None:
        raise UnsupportedDocumentError("Only PDF and XLSX files are accepted")
    return suffix, media_type


def validate_declared_media_type(declared: str | None, expected: str) -> None:
    """Reject mismatched declarations while allowing generic browser MIME types."""
    if declared is None or not declared.strip():
        return
    normalized = declared.split(";", 1)[0].strip().lower()
    if normalized not in {expected, OCTET_STREAM}:
        raise UnsupportedDocumentError("Declared content type does not match the file extension")


def safe_storage_key(document_id: str, suffix: str) -> str:
    """Build an internal storage name independent of untrusted filename content."""
    if suffix not in {".pdf", ".xlsx"} or not re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        document_id,
    ):
        raise ValueError("Invalid internal document identifier or suffix")
    return f"{document_id}{suffix}"

