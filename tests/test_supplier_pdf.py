"""Supplier PDF parsing and review behavior with real PDF inputs."""
from io import BytesIO

from reportlab.pdfgen import canvas

from procureai.documents.agent import DocumentIntelligenceAgent
from procureai.documents.ingestion import DocumentIngestor
from procureai.llm.mock import MockLLMProvider


def render_quote(rows):
    content = BytesIO()
    pdf = canvas.Canvas(content)
    text = pdf.beginText(40, 780)
    for row in rows:
        text.textLine(row)
    pdf.drawText(text)
    pdf.showPage()
    pdf.save()
    content.seek(0)
    return content


def extract(tmp_path, rows):
    metadata = DocumentIngestor(tmp_path).ingest(render_quote(rows), "quote.pdf", "application/pdf")
    return DocumentIntelligenceAgent(tmp_path / "unused.sqlite", tmp_path, MockLLMProvider()).extract(metadata)


def test_supplier_pdf_text_with_wrapped_rows_and_document_adjustments(tmp_path):
    result = extract(tmp_path, [
        "Supplier Name: Example Industries",
        "GSTIN: 00EXAMPLE0000X1Z1",
        "Quotation No. Q/345 Quotation Date 01-Dec-2026",
        "Valid Until 15-Dec-2026 Currency INR",
        "Payment Terms: Net 30 days from delivery",
        "SKU Product Description Qty Unit Unit Price (Rs.) Line Total (Rs.)",
        "KIT-1 Bracket and mounting hardware",
        "with stainless screws 2 Each Rs. 100.10 Rs. 200.20",
        "KIT-2 Wall plate 1 Each 50.00 50.00",
        "Subtotal Rs. 250.20",
        "Discount Rs. 10.20",
        "Taxable Amount Rs. 240.00",
        "GST (18%) Rs. 43.20",
        "Shipping Rs. 10",
        "Grand Total Rs. 293.20",
    ])
    assert result.status == "complete", result.issues
    quote = result.quotation
    assert quote.supplier_name.validated_value == "Example Industries"
    assert quote.quotation_number.validated_value == "Q/345"
    assert quote.quotation_date.validated_value == "2026-12-01"
    assert quote.payment_terms.validated_value == "Net 30 days"
    assert [line.sku.validated_value for line in quote.lines] == ["KIT-1", "KIT-2"]
    first = quote.lines[0]
    assert first.description.validated_value == "Bracket and mounting hardware with stainless screws"
    assert first.description.source_references[0].page_number == 1
    assert "\n" in first.description.source_references[0].excerpt
    assert first.discount.validation_status == "missing"
    assert first.line_total.validated_value == 20020
    assert quote.quotation_total.validated_value == 29320
    assert quote.gst_amount.validated_value == 4320


def test_supplier_pdf_financial_mismatch_and_missing_evidence_require_review(tmp_path):
    result = extract(tmp_path, [
        "Quotation No.: Q-102",
        "Currency: INR",
        "SKU Description Qty Unit Unit Price Line Total",
        "KIT-2 Wall plate 2 Each 50.00 100.00",
        "Grand Total 105.00",
    ])
    assert result.human_review_required
    issue_fields = {(issue.code, issue.field_path) for issue in result.issues}
    assert ("QUOTATION_TOTAL_MISMATCH", "quotation_total") in issue_fields
    assert ("MISSING_HEADER_FIELD", "supplier_name") in issue_fields
    assert result.quotation.quotation_total.validation_status == "invalid"


def test_pdf_without_searchable_text_requires_review(tmp_path):
    result = extract(tmp_path, [])
    assert result.human_review_required
    assert {issue.code for issue in result.issues} >= {"SOURCE_PARSER_WARNING", "NO_LINES"}
