"""Read XLSX workbook cells while preserving worksheet and cell references."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from procureai.documents.evidence import CellEvidence, ParsedDocument


class XlsxExtractor:
    def extract(self, path: Path, *, document_id: str, source_filename: str) -> ParsedDocument:
        result = ParsedDocument(document_id, source_filename, "xlsx")
        workbook = None
        try:
            workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
            for sheet in workbook.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.value is None:
                            continue
                        is_formula = cell.data_type == "f"
                        value = str(cell.value)
                        result.cells.append(CellEvidence(
                            sheet_name=sheet.title,
                            cell_reference=cell.coordinate,
                            value=value,
                            is_formula=is_formula,
                        ))
                        if is_formula:
                            result.warnings.append(
                                f"Formula at {sheet.title}!{cell.coordinate} was not evaluated"
                            )
        except Exception as exc:
            raise ValueError(f"Could not parse XLSX document {document_id}") from exc
        finally:
            if workbook is not None:
                workbook.close()
        if not result.cells:
            result.warnings.append("Workbook contains no non-empty cells")
        return result
