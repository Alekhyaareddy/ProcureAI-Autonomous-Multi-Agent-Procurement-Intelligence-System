"""Read searchable PDF text and tables with one-based page provenance."""

from __future__ import annotations

from pathlib import Path

import pdfplumber

from procureai.documents.evidence import ParsedDocument, TableEvidence


class PdfExtractor:
    def extract(self, path: Path, *, document_id: str, source_filename: str) -> ParsedDocument:
        result = ParsedDocument(document_id, source_filename, "pdf")
        try:
            with pdfplumber.open(path) as pdf:
                for page_number, page in enumerate(pdf.pages, start=1):
                    text = page.extract_text(use_text_flow=True) or ""
                    result.page_text[page_number] = text
                    if not text.strip():
                        result.warnings.append(f"PDF page {page_number} has no extractable text; OCR is not enabled")
                    for raw_table in page.extract_tables() or []:
                        rows = tuple(tuple("" if value is None else str(value).strip()
                                           for value in row) for row in raw_table)
                        if any(any(cell for cell in row) for row in rows):
                            result.tables.append(TableEvidence(page_number, rows))
        except Exception as exc:
            raise ValueError(f"Could not parse PDF document {document_id}") from exc
        if not result.page_text:
            raise ValueError(f"PDF document {document_id} contains no pages")
        return result
