"""Streaming, bounded, non-overwriting PDF/XLSX document ingestion."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from .models import DocumentMetadata
from .safety import (
    UnsupportedDocumentError,
    expected_media_type,
    safe_source_filename,
    safe_storage_key,
    validate_declared_media_type,
)

PDF_MAX_TAIL_BYTES = 2048
ZIP_MAX_ENTRIES = 2500
ZIP_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
ZIP_MAX_COMPRESSION_RATIO = 100
XLSX_REQUIRED_ENTRIES = {"[Content_Types].xml", "xl/workbook.xml"}


class DocumentIngestionError(UnsupportedDocumentError):
    """Raised when a document fails safe ingestion checks."""


class DocumentTooLargeError(DocumentIngestionError):
    """Raised when the configured upload size limit is exceeded."""


class DocumentStorageError(DocumentIngestionError):
    """Raised when safe exclusive storage fails."""


class DocumentIngestor:
    """Validate and store supported documents with generated, exclusive names."""

    def __init__(
        self,
        storage_dir: Path,
        *,
        max_bytes: int = 20 * 1024 * 1024,
        max_uncompressed_bytes: int = ZIP_MAX_UNCOMPRESSED_BYTES,
        max_zip_entries: int = ZIP_MAX_ENTRIES,
        max_compression_ratio: int = ZIP_MAX_COMPRESSION_RATIO,
        chunk_bytes: int = 1024 * 1024,
    ) -> None:
        if min(max_bytes, max_uncompressed_bytes, max_zip_entries,
               max_compression_ratio, chunk_bytes) <= 0:
            raise ValueError("All ingestion limits must be positive")
        self.storage_dir = Path(storage_dir)
        self.max_bytes = max_bytes
        self.max_uncompressed_bytes = max_uncompressed_bytes
        self.max_zip_entries = max_zip_entries
        self.max_compression_ratio = max_compression_ratio
        self.chunk_bytes = chunk_bytes

    def ingest(
        self,
        stream: BinaryIO,
        source_filename: str,
        content_type: str | None = None,
        *,
        synthetic: bool = False,
    ) -> DocumentMetadata:
        """Validate a binary stream and persist it; the uploaded name never forms a path."""
        try:
            display_name = safe_source_filename(source_filename)
            suffix, expected_type = expected_media_type(display_name)
            validate_declared_media_type(content_type, expected_type)
        except UnsupportedDocumentError as exc:
            raise DocumentIngestionError(str(exc)) from exc
        document_id = str(uuid4())
        storage_key = safe_storage_key(document_id, suffix)
        self.storage_dir.mkdir(parents=True, exist_ok=True)

        fd, staged_name = tempfile.mkstemp(prefix=".procureai-stage-", suffix=".tmp",
                                          dir=self.storage_dir)
        staged_path = Path(staged_name)
        stored_path = self.storage_dir / storage_key
        digest = hashlib.sha256()
        size = 0
        prefix = bytearray()
        tail = bytearray()
        try:
            with os.fdopen(fd, "wb") as staged:
                while True:
                    chunk = stream.read(self.chunk_bytes)
                    if chunk in (b"", None):
                        break
                    if not isinstance(chunk, (bytes, bytearray)):
                        raise DocumentIngestionError("Upload stream must provide bytes")
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise DocumentTooLargeError(
                            f"Document exceeds the {self.max_bytes}-byte upload limit"
                        )
                    if len(prefix) < 16:
                        prefix.extend(chunk[:16 - len(prefix)])
                    tail.extend(chunk)
                    if len(tail) > PDF_MAX_TAIL_BYTES:
                        del tail[:-PDF_MAX_TAIL_BYTES]
                    digest.update(chunk)
                    staged.write(chunk)
                staged.flush()
                os.fsync(staged.fileno())

            if size == 0:
                raise DocumentIngestionError("Uploaded document is empty")
            if suffix == ".pdf":
                self._validate_pdf(bytes(prefix), bytes(tail))
            else:
                self._validate_xlsx(staged_path)

            try:
                with staged_path.open("rb") as source, stored_path.open("xb") as target:
                    shutil.copyfileobj(source, target, length=self.chunk_bytes)
                    target.flush()
                    os.fsync(target.fileno())
            except FileExistsError as exc:
                raise DocumentStorageError("Generated storage key already exists; refusing overwrite") from exc
            except OSError as exc:
                stored_path.unlink(missing_ok=True)
                raise DocumentStorageError("Could not store validated document") from exc

            return DocumentMetadata(
                document_id=document_id,
                source_filename=display_name,
                storage_key=storage_key,
                file_format="pdf" if suffix == ".pdf" else "xlsx",
                media_type=expected_type,
                size_bytes=size,
                sha256=digest.hexdigest(),
                synthetic=synthetic,
                ingested_at=datetime.now(timezone.utc),
            )
        finally:
            staged_path.unlink(missing_ok=True)

    @staticmethod
    def _validate_pdf(prefix: bytes, tail: bytes) -> None:
        if not prefix.startswith(b"%PDF-"):
            raise DocumentIngestionError("PDF signature is missing")
        if b"%%EOF" not in tail:
            raise DocumentIngestionError("PDF end marker is missing or file is truncated")

    def _validate_xlsx(self, path: Path) -> None:
        if not zipfile.is_zipfile(path):
            raise DocumentIngestionError("XLSX file is not a valid ZIP-based workbook")
        try:
            with zipfile.ZipFile(path, "r") as archive:
                entries = archive.infolist()
                if len(entries) > self.max_zip_entries:
                    raise DocumentIngestionError("XLSX contains too many archive entries")
                names = {entry.filename for entry in entries}
                if len(names) != len(entries):
                    raise DocumentIngestionError("XLSX contains duplicate archive entry names")
                if not XLSX_REQUIRED_ENTRIES.issubset(names):
                    raise DocumentIngestionError("XLSX workbook structure is incomplete")
                if any(".." in Path(name).parts or name.startswith(("/", "\\")) for name in names):
                    raise DocumentIngestionError("XLSX contains an unsafe archive path")
                if any("vbaProject.bin" in name or "externalLinks/" in name for name in names):
                    raise DocumentIngestionError("Macro-enabled or externally linked workbooks are rejected")

                total_uncompressed = 0
                for entry in entries:
                    if entry.flag_bits & 0x1:
                        raise DocumentIngestionError("Encrypted XLSX archive entries are not accepted")
                    unix_mode = entry.external_attr >> 16
                    if stat.S_ISLNK(unix_mode):
                        raise DocumentIngestionError("XLSX contains a symbolic link entry")
                    total_uncompressed += entry.file_size
                    if total_uncompressed > self.max_uncompressed_bytes:
                        raise DocumentIngestionError("XLSX expands beyond the configured safety limit")
                    if entry.file_size and not entry.compress_size:
                        raise DocumentIngestionError("XLSX contains a suspicious compressed entry")
                    if entry.compress_size and entry.file_size / entry.compress_size > self.max_compression_ratio:
                        raise DocumentIngestionError("XLSX compression ratio exceeds the configured limit")
                corrupt_entry = archive.testzip()
                if corrupt_entry is not None:
                    raise DocumentIngestionError("XLSX archive entry failed its CRC check")
        except zipfile.BadZipFile as exc:
            raise DocumentIngestionError("XLSX archive is corrupt") from exc

