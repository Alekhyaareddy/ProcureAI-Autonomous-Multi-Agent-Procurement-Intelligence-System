"""Create synthetic PDF/XLSX quotations from existing SQLite quote records only."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab import rl_config
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "generated" / "procureai_master.sqlite"
DEFAULT_OUTPUT = ROOT / "data" / "documents" / "generated"
LINE_COLUMNS = [
    "SKU", "Description", "Specification JSON", "Quantity", "Unit",
    "Service Term Months", "Unit Price INR", "Discount INR", "GST Rate Percent",
    "GST INR", "Shipping INR", "Line Total INR", "Lead Days", "Warranty Months",
]


def _rupees(paise: int) -> Decimal:
    return (Decimal(int(paise)) / Decimal(100)).quantize(Decimal("0.01"))


def read_quote_records(database: Path) -> list[dict[str, Any]]:
    """Read joined data without writing to SQLite."""
    conn = sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        headers = conn.execute("""
            SELECT q.quote_id, q.requisition_id, q.supplier_id, s.name AS supplier_name,
                   s.location, q.quote_date, q.valid_until, q.currency,
                   q.payment_terms_days, q.synthetic_seed
            FROM quotes q JOIN suppliers s USING (supplier_id)
            ORDER BY q.quote_id
        """).fetchall()
        result: list[dict[str, Any]] = []
        for header in headers:
            lines = conn.execute("""
                SELECT ql.sku, p.name AS description, ql.quoted_spec_json,
                       ql.quantity, ql.unit, ql.service_term_months,
                       ql.unit_price_paise, ql.discount_paise,
                       ql.tax_rate_basis_points, ql.tax_amount_paise,
                       ql.shipping_paise, ql.line_total_paise, ql.lead_days,
                       ql.warranty_months
                FROM quote_lines ql JOIN products p USING (sku)
                WHERE ql.quote_id = ? ORDER BY ql.quote_line_id
            """, (header["quote_id"],)).fetchall()
            if not lines:
                continue
            record = dict(header)
            record["lines"] = [dict(row) for row in lines]
            result.append(record)
        return result
    finally:
        conn.close()


def _pdf_money(paise: int) -> str:
    return f"INR { _rupees(paise):,.2f}"


def write_pdf(record: dict[str, Any], path: Path) -> None:
    rl_config.invariant = 1
    styles = getSampleStyleSheet()
    title = ParagraphStyle("ProcureTitle", parent=styles["Title"], alignment=TA_CENTER,
                           textColor=colors.HexColor("#16324F"), fontSize=19, leading=24)
    small = ParagraphStyle("Small", parent=styles["BodyText"], fontSize=8, leading=10)
    doc = SimpleDocTemplate(str(path), pagesize=letter, rightMargin=0.55 * inch,
                            leftMargin=0.55 * inch, topMargin=0.55 * inch, bottomMargin=0.55 * inch)
    story = [Paragraph("TECHNOVA SOLUTIONS", title),
             Paragraph("FICTIONAL SUPPLIER QUOTATION - SYNTHETIC DATA", styles["Heading2"]),
             Spacer(1, 8)]
    header_rows = [
        ["Supplier", record["supplier_name"], "Supplier ID", record["supplier_id"]],
        ["Supplier address", record["location"], "Quotation number", record["quote_id"]],
        ["Requisition", record["requisition_id"], "Quotation date", record["quote_date"]],
        ["Valid until", record["valid_until"], "Currency", record["currency"]],
        ["Payment terms", f"{record['payment_terms_days']} days", "Synthetic status", "Fictional offer"],
    ]
    header_table = Table(header_rows, colWidths=[1.1*inch, 2.2*inch, 1.1*inch, 1.95*inch])
    header_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#E7EEF4")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#E7EEF4")),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#B8C7D3")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.extend([header_table, Spacer(1, 14), Paragraph("Quoted line items", styles["Heading2"])])
    label_style = ParagraphStyle("QuoteLabel", parent=styles["BodyText"], fontSize=8, leading=10)
    for index, line in enumerate(record["lines"], 1):
        story.append(Paragraph(f"Line item {index}", styles["Heading3"]))
        fields = [
            ("SKU", line["sku"]), ("Description", line["description"]),
            ("Specification", line["quoted_spec_json"]), ("Quantity", line["quantity"]),
            ("Unit", line["unit"]), ("Service term months", line["service_term_months"] or ""),
            ("Unit price INR", _pdf_money(line["unit_price_paise"])),
            ("Discount INR", _pdf_money(line["discount_paise"])),
            ("GST rate percent", f"{line['tax_rate_basis_points'] / 100:.2f}%"),
            ("GST INR", _pdf_money(line["tax_amount_paise"])),
            ("Shipping INR", _pdf_money(line["shipping_paise"])),
            ("Line total INR", _pdf_money(line["line_total_paise"])),
        ]
        for label, value in fields:
            safe = str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            story.append(Paragraph(f"<b>{label}:</b> {safe}", label_style))
        story.append(Spacer(1, 5))
    total = sum(line["line_total_paise"] for line in record["lines"])
    story.extend([Spacer(1, 10), Paragraph(f"Quotation total: <b>{_pdf_money(total)}</b>", styles["Heading3"])])
    terms = "; ".join(sorted({
        f"Delivery lead time: {line['lead_days']} days" for line in record["lines"]
    }))
    story.extend([Paragraph(terms, styles["BodyText"]), Spacer(1, 14),
                  Paragraph("Synthetic portfolio data only. This quotation is fictional and is not a real offer.", small)])

    def page_footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#5C6F7F"))
        canvas.drawString(0.55 * inch, 0.32 * inch, "SYNTHETIC - NOT A REAL SUPPLIER OFFER")
        canvas.drawRightString(7.95 * inch, 0.32 * inch, f"Page {_doc.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=page_footer, onLaterPages=page_footer)


def write_xlsx(record: dict[str, Any], path: Path) -> None:
    wb = Workbook()
    wb.properties.created = datetime(2024, 1, 1)
    wb.properties.modified = datetime(2024, 1, 1)
    wb.properties.creator = "ProcureAI synthetic document generator"
    wb.properties.lastModifiedBy = "ProcureAI synthetic document generator"
    header = wb.active
    header.title = "Quote Header"
    header.append(["Field", "Value"])
    values = [
        ("Synthetic notice", "FICTIONAL SYNTHETIC QUOTATION - NOT A REAL OFFER"),
        ("Supplier", record["supplier_name"]),
        ("Supplier ID", record["supplier_id"]),
        ("Supplier address", record["location"]),
        ("Quotation number", record["quote_id"]),
        ("Requisition reference", record["requisition_id"]),
        ("Quotation date", record["quote_date"]),
        ("Valid until", record["valid_until"]),
        ("Currency", record["currency"]),
        ("Payment terms days", record["payment_terms_days"]),
    ]
    for row in values:
        header.append(list(row))
    lines_sheet = wb.create_sheet("Quote Lines")
    lines_sheet.append(LINE_COLUMNS)
    for line in record["lines"]:
        lines_sheet.append([
            line["sku"], line["description"], line["quoted_spec_json"], line["quantity"],
            line["unit"], line["service_term_months"], float(_rupees(line["unit_price_paise"])),
            float(_rupees(line["discount_paise"])), line["tax_rate_basis_points"] / 100,
            float(_rupees(line["tax_amount_paise"])), float(_rupees(line["shipping_paise"])),
            float(_rupees(line["line_total_paise"])), line["lead_days"], line["warranty_months"],
        ])
    total_row = lines_sheet.max_row + 2
    lines_sheet.cell(total_row, 1, "Quotation total INR")
    lines_sheet.cell(total_row, 2, float(_rupees(sum(x["line_total_paise"] for x in record["lines"]))))
    for sheet in wb.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="16324F")
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for column in sheet.columns:
            letter = column[0].column_letter
            max_len = min(48, max(len(str(cell.value or "")) for cell in column) + 2)
            sheet.column_dimensions[letter].width = max(12, max_len)
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(path)


def generate(database: Path = DEFAULT_DB, output_dir: Path = DEFAULT_OUTPUT,
             force: bool = False, count: int = 20) -> dict[str, Any]:
    if count <= 0:
        raise ValueError("count must be positive")
    if output_dir.exists():
        existing_files = list(output_dir.iterdir())
        if existing_files and not force:
            raise FileExistsError(f"Refusing to overwrite existing generated documents: {output_dir}")
        if existing_files and force:
            for item in existing_files:
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    item.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)
    records = read_quote_records(database)
    if len(records) < count * 2:
        raise ValueError(f"Need {count * 2} unique quotes for {count} PDFs and XLSX files")
    pdf_records, xlsx_records = records[:count], records[count:count * 2]
    manifest: list[dict[str, Any]] = []
    for file_format, selected in (("pdf", pdf_records), ("xlsx", xlsx_records)):
        for record in selected:
            filename = f"{record['quote_id']}.{file_format}"
            path = output_dir / filename
            if path.exists():
                raise FileExistsError(f"Refusing to overwrite {path}")
            if file_format == "pdf":
                write_pdf(record, path)
            else:
                write_xlsx(record, path)
            manifest.append({
                "filename": filename,
                "format": file_format,
                "quote_id": record["quote_id"],
                "requisition_id": record["requisition_id"],
                "supplier_id": record["supplier_id"],
                "synthetic": True,
            })
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        raise FileExistsError(f"Refusing to overwrite {manifest_path}")
    manifest_path.write_text(json.dumps({
        "generation_profile": "deterministic_from_existing_synthetic_quote_rows",
        "synthetic": True,
        "source_database": str(database),
        "documents": manifest,
    }, indent=2) + "\n", encoding="utf-8")
    return {"pdf": len(pdf_records), "xlsx": len(xlsx_records), "manifest": manifest_path}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--count-per-format", type=int, default=20)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    counts = generate(args.database, args.output_dir, args.force, args.count_per_format)
    print(f"Generated PDFs: {counts['pdf']}; XLSX: {counts['xlsx']}")
    print(f"Manifest: {counts['manifest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
