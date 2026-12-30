"""Safe-ingestion and document schema tests using temporary files only."""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from procureai.documents.ingestion import (
    DocumentIngestor,
    DocumentIngestionError,
    DocumentStorageError,
    DocumentTooLargeError,
)
from procureai.documents.models import (
    DocumentMetadata,
    FieldEvidence,
    SourceReference,
)


def valid_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def xlsx_bytes(*, extra_entries: dict[str, bytes] | None = None) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        for name, value in (extra_entries or {}).items():
            archive.writestr(name, value)
    return stream.getvalue()


class DocumentSchemaTests(unittest.TestCase):
    def test_pdf_and_workbook_locations_are_supported(self) -> None:
        pdf_ref = SourceReference(page_number=2, excerpt="Quote total")
        cell_ref = SourceReference(sheet_name="Quote Lines", cell_reference="F8")
        self.assertEqual(pdf_ref.page_number, 2)
        self.assertEqual(cell_ref.cell_reference, "F8")

    def test_source_reference_requires_one_complete_location(self) -> None:
        with self.assertRaises(ValidationError):
            SourceReference()
        with self.assertRaises(ValidationError):
            SourceReference(sheet_name="Sheet1")
        with self.assertRaises(ValidationError):
            SourceReference(page_number=1, sheet_name="Sheet1", cell_reference="A1")

    def test_evidence_confidence_and_extra_fields_are_validated(self) -> None:
        evidence = FieldEvidence(original_value="₹1,234.50", validated_value=123450,
                                 confidence=0.95, validation_status="valid",
                                 source_references=[SourceReference(page_number=1)])
        self.assertEqual(evidence.validated_value, 123450)
        with self.assertRaises(ValidationError):
            FieldEvidence(confidence=1.2)
        with self.assertRaises(ValidationError):
            FieldEvidence(unexpected="not allowed")


class SafeDocumentIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="procureai-ingestion-test-")
        self.addCleanup(self.temp_dir.cleanup)
        self.storage = Path(self.temp_dir.name) / "stored"

    def test_valid_pdf_is_hashed_and_stored_under_generated_key(self) -> None:
        content = valid_pdf_bytes()
        result = DocumentIngestor(self.storage).ingest(
            io.BytesIO(content), "supplier_quote.pdf", "application/pdf", synthetic=True
        )
        stored = self.storage / result.storage_key
        self.assertTrue(stored.is_file())
        self.assertEqual(stored.read_bytes(), content)
        self.assertEqual(result.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(result.file_format, "pdf")
        self.assertTrue(result.synthetic)

    def test_valid_xlsx_is_stored_and_path_like_name_is_reduced_to_basename(self) -> None:
        content = xlsx_bytes()
        result = DocumentIngestor(self.storage).ingest(
            io.BytesIO(content), r"..\uploads\supplier.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertEqual(result.source_filename, "supplier.xlsx")
        self.assertEqual((self.storage / result.storage_key).read_bytes(), content)

    def test_unsupported_extension_and_mismatched_mime_are_rejected(self) -> None:
        ingestor = DocumentIngestor(self.storage)
        with self.assertRaises(DocumentIngestionError):
            ingestor.ingest(io.BytesIO(b"anything"), "quote.xls")
        with self.assertRaises(DocumentIngestionError):
            ingestor.ingest(io.BytesIO(valid_pdf_bytes()), "quote.pdf", "text/plain")
        self.assertFalse(self.storage.exists())

    def test_invalid_pdf_signature_is_rejected_and_staging_removed(self) -> None:
        with self.assertRaises(DocumentIngestionError):
            DocumentIngestor(self.storage).ingest(
                io.BytesIO(b"not a pdf %%EOF"), "fake.pdf", "application/pdf"
            )
        self.assertEqual(list(self.storage.iterdir()), [])

    def test_upload_size_limit_is_enforced_without_partial_file(self) -> None:
        ingestor = DocumentIngestor(self.storage, max_bytes=16, chunk_bytes=4)
        with self.assertRaises(DocumentTooLargeError):
            ingestor.ingest(io.BytesIO(valid_pdf_bytes()), "large.pdf")
        self.assertEqual(list(self.storage.iterdir()), [])

    def test_xlsx_path_traversal_and_macro_entries_are_rejected(self) -> None:
        ingestor = DocumentIngestor(self.storage)
        unsafe_path = xlsx_bytes(extra_entries={"../escape.txt": b"bad"})
        with self.assertRaises(DocumentIngestionError):
            ingestor.ingest(io.BytesIO(unsafe_path), "unsafe.xlsx")
        macro_book = xlsx_bytes(extra_entries={"xl/vbaProject.bin": b"macro"})
        with self.assertRaises(DocumentIngestionError):
            ingestor.ingest(io.BytesIO(macro_book), "macro.xlsx")
        self.assertEqual(list(self.storage.iterdir()), [])

    def test_xlsx_compression_ratio_is_bounded(self) -> None:
        compressed = xlsx_bytes(extra_entries={"xl/sharedStrings.xml": b"A" * 5000})
        ingestor = DocumentIngestor(self.storage, max_compression_ratio=2)
        with self.assertRaises(DocumentIngestionError):
            ingestor.ingest(io.BytesIO(compressed), "bomb.xlsx")
        self.assertEqual(list(self.storage.iterdir()), [])

    def test_storage_never_overwrites_a_generated_key(self) -> None:
        ingestor = DocumentIngestor(self.storage)
        stable_id = "12345678-1234-1234-1234-123456789abc"
        with patch("procureai.documents.ingestion.uuid4", return_value=stable_id):
            first = ingestor.ingest(io.BytesIO(valid_pdf_bytes()), "first.pdf")
            with self.assertRaises(DocumentStorageError):
                ingestor.ingest(io.BytesIO(valid_pdf_bytes()), "second.pdf")
        self.assertEqual((self.storage / first.storage_key).read_bytes(), valid_pdf_bytes())
        self.assertEqual(len(list(self.storage.iterdir())), 1)

    def test_document_metadata_requires_sha_and_timezone(self) -> None:
        with self.assertRaises(ValidationError):
            DocumentMetadata(
                document_id="12345678-1234-1234-1234-123456789abc",
                source_filename="a.pdf", storage_key="12345678-1234-1234-1234-123456789abc.pdf",
                file_format="pdf", media_type="application/pdf", size_bytes=1,
                sha256="bad", ingested_at=datetime.now(timezone.utc),
            )


if __name__ == "__main__":
    unittest.main()
