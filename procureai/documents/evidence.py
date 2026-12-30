"""Document evidence structures shared by PDF and workbook extractors."""

from __future__ import annotations

from dataclasses import dataclass, field

from procureai.documents.models import SourceReference


@dataclass(frozen=True)
class TableEvidence:
    page_number: int
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class CellEvidence:
    sheet_name: str
    cell_reference: str
    value: str
    is_formula: bool = False


@dataclass
class ParsedDocument:
    document_id: str
    source_filename: str
    file_format: str
    page_text: dict[int, str] = field(default_factory=dict)
    tables: list[TableEvidence] = field(default_factory=list)
    cells: list[CellEvidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def source_for_page(self, page_number: int, excerpt: str | None = None) -> SourceReference:
        return SourceReference(page_number=page_number, excerpt=(excerpt or "")[:2000] or None)

    def source_for_cell(self, cell: CellEvidence) -> SourceReference:
        return SourceReference(sheet_name=cell.sheet_name,
                               cell_reference=cell.cell_reference,
                               excerpt=cell.value[:2000] or None)
