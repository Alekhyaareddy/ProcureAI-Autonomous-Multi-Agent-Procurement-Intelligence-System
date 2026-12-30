"""Deterministic quotation extraction with page/cell provenance and review flags."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from procureai.documents.evidence import CellEvidence, ParsedDocument
from procureai.documents.extractors.pdf import PdfExtractor
from procureai.documents.extractors.quotation_pack import quotation_pack
from procureai.documents.extractors.supplier_pdf import supplier_quotation
from procureai.documents.extractors.xlsx import XlsxExtractor
from procureai.documents.matching import match_quotation
from procureai.documents.models import (DocumentMetadata, ExtractionIssue, ExtractionResult, ExtractionSuggestions,
    FieldEvidence, QuoteExtraction, QuoteLineExtraction)
from procureai.documents.normalization import (NormalizationError, parse_money_to_paise,
    parse_percentage_to_basis_points, parse_date)
from procureai.documents.validation import validate_currency, validate_financial_line, validate_supplier_totals
from procureai.llm.provider import ProviderUnavailable
from procureai.llm.factory import get_provider

_FIELDS = {"supplier_name": "Supplier", "supplier_identifier": "Supplier ID",
           "quotation_number": "Quotation number", "quotation_date": "Quotation date",
           "valid_until": "Valid until", "currency": "Currency",
           "payment_terms": "Payment terms days"}

def _evidence(value: str | None, source, *, validated=None, status="valid", reason=None) -> FieldEvidence:
    if isinstance(validated, (date, datetime)):
        validated = validated.isoformat()
    return FieldEvidence(original_value=value, validated_value=validated if validated is not None else value,
        source_references=[source] if source else [], confidence=1.0 if value else 0.0,
        validation_status=status if value else "missing", review_status="not_required" if value and status == "valid" else "pending",
        review_reason=reason)

def _read_fields(parsed: ParsedDocument):
    values = {}
    if parsed.file_format == "xlsx":
        by_sheet_row = {}
        for cell in parsed.cells:
            col = re.match(r"([A-Z]+)(\d+)", cell.cell_reference)
            if col: by_sheet_row.setdefault((cell.sheet_name, int(col.group(2))), {})[col.group(1)] = cell
        field_cells = {pair.get("A").value.strip().lower(): pair.get("B")
                       for (sheet, row), pair in by_sheet_row.items()
                       if sheet == "Quote Header" and pair.get("A") and pair.get("B")}
        aliases = {label.lower(): key for key, label in _FIELDS.items()}
        aliases["payment terms"] = "payment_terms"
        for label, key in aliases.items():
            cell = field_cells.get(label)
            if cell:
                values[key] = (cell.value, parsed.source_for_cell(cell))
        sheet_by_name = {}
        for cell in parsed.cells:
            if cell.sheet_name == "Quote Lines": sheet_by_name.setdefault(cell.cell_reference[1:], {})[cell.cell_reference[:1]] = cell
        for (_, columns) in by_sheet_row.items():
            label, cell = columns.get("A"), columns.get("B")
            if label and cell and label.sheet_name == "Quote Lines" and label.value == "Quotation total INR":
                values["quotation_total"] = (cell.value, parsed.source_for_cell(cell))
        rows=[]
        for rownum, cols in sheet_by_name.items():
            if rownum.isdigit() and int(rownum) >= 2 and "A" in cols:
                rows.append((int(rownum), cols))
        headers = {c.value.strip().lower(): c.cell_reference[0] for c in parsed.cells
                   if c.sheet_name == "Quote Lines" and re.fullmatch(r"[A-Z]1", c.cell_reference)}
        lines=[]
        for n, cols in sorted(rows):
            line={name: cols.get(col) for name,col in headers.items()}
            if line.get("sku") and re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)+", line["sku"].value.strip()):
                lines.append((line, parsed.source_for_cell(line["sku"])))
        return values, lines
    # PDF text is parsed by anchored field labels. Each captured field retains its page.
    full = "\n".join(f"PAGE:{n}\n{text}" for n,text in parsed.page_text.items())
    labels={"supplier_name":r"Supplier\s+([^\n]+?)\s+Supplier ID", "supplier_identifier":r"Supplier ID\s+([^\n]+?)\s+Supplier address",
            "quotation_number":r"Quotation number\s+([^\n]+?)\s+Requisition", "quotation_date":r"Quotation date\s+([^\n]+?)\s+Valid until",
            "valid_until":r"Valid until\s+([^\n]+?)\s+Currency", "currency":r"Currency\s+([^\n]+?)\s+Payment terms",
            "payment_terms":r"Payment terms[ \t]*:?[ \t]+([^\n]+)"}
    for key, pattern in labels.items():
        m=re.search(pattern,full,re.I)
        if m:
            page_markers = re.findall(r"(?m)^PAGE:(\d+)$", full[:m.start()])
            page = int(page_markers[-1]) if page_markers else 1
            values[key]=(m.group(1).strip(),parsed.source_for_page(page,m.group(0)))
    # Line values use explicit key/value labels in generated quotations.
    lines=[]
    for page,text in parsed.page_text.items():
        total = re.search(r"(?m)^Quotation total:\s*([^\n]+)", text)
        if total:
            values["quotation_total"] = (total.group(1).strip(), parsed.source_for_page(page, total.group(0)))
        blocks=re.split(r"(?=Line item\s+\d+)",text)
        for block in blocks:
            if not re.search(r"Line item\s+\d+",block): continue
            line={}
            for key in ("SKU","Description","Specification","Quantity","Unit","Service term months","Unit price INR","Discount INR","GST rate percent","GST INR","Shipping INR","Line total INR"):
                match=re.search(rf"{re.escape(key)}[ \t]*:[ \t]*([^\n]*)",block,re.I)
                if match: line[key.lower()]=match.group(1).strip()
            if line.get("sku"): lines.append((line,parsed.source_for_page(page,block[:1000])))
    return values,lines

class DocumentIntelligenceAgent:
    name="document_intelligence"
    def __init__(self, database: Path, storage: Path, provider=None):
        self.database, self.storage = Path(database), Path(storage)
        self.provider = provider
        self._parsed_documents = {}

    def extract(self, metadata: DocumentMetadata) -> ExtractionResult:
        path=self.storage / metadata.storage_key
        parsed=PdfExtractor().extract(path, document_id=str(metadata.document_id), source_filename=metadata.source_filename) if metadata.file_format=="pdf" else XlsxExtractor().extract(path,document_id=str(metadata.document_id),source_filename=metadata.source_filename)
        self._parsed_documents[str(metadata.document_id)] = parsed
        pack = quotation_pack(parsed) if metadata.file_format == "pdf" else None
        supplier_pdf = False
        sections = pack
        if sections is None:
            header, lines = _read_fields(parsed)
            if metadata.file_format == "pdf" and not lines:
                supplier_header, supplier_lines = supplier_quotation(parsed)
                supplier_pdf = bool(supplier_header or supplier_lines)
                header.update(supplier_header)
                lines = supplier_lines
            sections = [(header, lines)]
        quotes = []
        issues = [ExtractionIssue(code="SOURCE_PARSER_WARNING", message=warning, severity="warning")
                  for warning in parsed.warnings]
        for index, (header, raw_lines) in enumerate(sections):
            quote, section_issues = self._normalize_quote(parsed, header, raw_lines, pack is not None, supplier_pdf)
            quotes.append(quote)
            if pack is not None:
                for issue in section_issues:
                    issue.field_path = f"quotations[{index}]" + (f".{issue.field_path}" if issue.field_path else "")
            issues.extend(section_issues)
        provider_name, model = "deterministic", None
        if issues and pack is None:
            try:
                provider = self.provider or get_provider()
                if provider.name != "mock":
                    evidence = json.dumps({"source_filename": metadata.source_filename,
                        "pages": parsed.page_text, "cells": [c.__dict__ for c in parsed.cells]},
                        ensure_ascii=False)[:80000]
                    suggestion = provider.generate_structured(evidence, ExtractionSuggestions)
                    provider_name, model = provider.name, provider.model_name
                    if suggestion.lines:
                        issues.append(ExtractionIssue(code="ADDITIONAL_EVIDENCE_REVIEW",
                            message="Provider suggested additional lines. Verify the source document before use.",
                            severity="warning"))
            except ProviderUnavailable:
                issues.append(ExtractionIssue(code="LLM_ASSISTANCE_UNAVAILABLE",
                    message="Optional extraction assistance unavailable. Human review remains required.",
                    severity="warning"))
        status = "needs_review" if issues else "complete"
        return ExtractionResult(extraction_id=uuid4(), document=metadata, provider=provider_name,
            model=model, status=status, quotation=quotes[0] if len(quotes)==1 else None,
            quotations=quotes if pack is not None and len(quotes)>1 else [],
            issues=issues, human_review_required=status!="complete", created_at=datetime.now(timezone.utc))

    def _normalize_quote(self, parsed, header, raw_lines, is_pack, supplier_pdf=False):
        issues = []
        def money(value):
            # In this PDF layout a substituted ZapfDingbats glyph appears as "n".
            # Interpret it as a rupee marker only when document currency is established.
            if (is_pack or supplier_pdf) and currency.validated_value == "INR":
                value = re.sub(r"^n\s*(?=\d)", "", value)
            return parse_money_to_paise(value)

        def field(name, convert=None):
            item=header.get(name)
            if not item: return _evidence(None,None,status="missing",reason="Required field was not found")
            value,ref=item
            try: normalized=convert(value) if convert else value
            except (ValueError,NormalizationError) as exc:
                issues.append(ExtractionIssue(code="FIELD_NORMALIZATION",message=str(exc),severity="error",field_path=name,source_references=[ref]))
                return _evidence(value,ref,status="ambiguous",reason=str(exc))
            return _evidence(value,ref,validated=normalized)
        supplier=field("supplier_name"); supplier_id=field("supplier_identifier")
        quote_no=field("quotation_number"); qdate=field("quotation_date",parse_date); valid=field("valid_until",parse_date)
        currency=field("currency", lambda value: "INR" if value.strip().lower().rstrip(".") in
                       {"inr", "rs", "\u20b9", "\u00e2\u201a\u00b9", "rupees", "indian rupees"} else value.strip().upper())
        payment = field("payment_terms")
        if currency.validated_value: 
            for issue in validate_currency(str(currency.validated_value)):
                issues.append(ExtractionIssue(code="UNSUPPORTED_CURRENCY",message=issue,severity="error",field_path="currency",source_references=currency.source_references))
                currency.review_status="pending"; currency.validation_status="invalid"; currency.review_reason=issue
        extracted_lines=[]
        for idx,(data,ref) in enumerate(raw_lines):
            def get(*keys):
                for k in keys:
                    val=data.get(k.lower())
                    if isinstance(val, tuple): return val[0]
                    if val is not None:return (val.value if isinstance(val, CellEvidence) else str(val)).strip() or None
                return None
            def make(val, conv=None, status="valid", cell_key=None):
                cell = data.get(cell_key) if cell_key else None
                if isinstance(cell, tuple):
                    _, source = cell
                    cell = None
                else:
                    source = ref if val is not None else None
                if not isinstance(cell, CellEvidence): cell = None
                source = parsed.source_for_cell(cell) if cell else source
                try:return _evidence(val,source,validated=conv(val) if val is not None and conv else val,status=status)
                except ValueError as exc:
                    issues.append(ExtractionIssue(code="LINE_NORMALIZATION",message=str(exc),severity="error",field_path=f"lines[{idx}]",source_references=[source] if source else []))
                    return _evidence(val,source,status="ambiguous",reason=str(exc))
            sku=make(get("sku"),cell_key="sku"); description=make(get("description"),cell_key="description"); spec=make(get("specification","specification json"),cell_key="specification json")
            qty=make(get("quantity"),int,cell_key="quantity"); unit=make(get("unit"),cell_key="unit"); term=make(get("service term months"),lambda x:int(x) if x else None,cell_key="service term months")
            price=make(get("unit price inr","unit price"),money,cell_key="unit price" if is_pack else "unit price inr"); discount=make(get("discount inr","discount"),money,cell_key="discount" if is_pack else "discount inr")
            rate=make(get("gst rate percent","gst rate"),parse_percentage_to_basis_points,cell_key="gst rate" if is_pack else "gst rate percent"); gst=make(get("gst inr","gst amount"),money,cell_key="gst amount" if is_pack else "gst inr")
            shipping=make(get("shipping inr","shipping"),money,cell_key="shipping" if is_pack else "shipping inr"); total=make(get("line total inr","line total"),money,cell_key="line total" if is_pack else "line total inr")
            required = {"sku": sku, "unit": unit, "quantity": qty, "unit_price": price,
                        "discount": discount, "gst_rate_basis_points": rate, "gst_amount": gst,
                        "shipping": shipping, "line_total": total}
            if is_pack:
                required.pop("unit")  # Quantity is stated; the unit of measure is not.
            if supplier_pdf:
                required = {"sku": sku, "description": description, "unit": unit, "quantity": qty,
                            "unit_price": price, "line_total": total}
            subtotal_value = get("merchandise subtotal")
            subtotal = make(subtotal_value, money) if subtotal_value is not None else None
            if subtotal and subtotal.validation_status == qty.validation_status == price.validation_status == "valid":
                if subtotal.validated_value != qty.validated_value * price.validated_value:
                    subtotal.validation_status = "invalid"
                    subtotal.review_status = "pending"
                    issues.append(ExtractionIssue(code="SUBTOTAL_MISMATCH", message="Printed subtotal differs from quantity times unit price",
                                                  severity="error", field_path=f"lines[{idx}].merchandise_subtotal", source_references=[ref]))
            for name, evidence in required.items():
                if evidence.validation_status == "missing":
                    issues.append(ExtractionIssue(code="MISSING_LINE_FIELD", message=f"Missing {name}",
                                                  severity="error", field_path=f"lines[{idx}].{name}"))
            if supplier_pdf and all(item.validation_status == "valid" for item in (qty, price, total)):
                if qty.validated_value <= 0 or total.validated_value != qty.validated_value * price.validated_value:
                    total.validation_status = "invalid"
                    total.review_status = "pending"
                    total.review_reason = "Line total requires a positive quantity and must equal quantity times unit price"
                    issues.append(ExtractionIssue(code="FINANCIAL_MISMATCH", message=total.review_reason,
                        severity="error", field_path=f"lines[{idx}].line_total", source_references=[ref]))
            if not supplier_pdf and all(evidence.validation_status == "valid" for evidence in required.values()):
                errs=validate_financial_line(quantity=qty.validated_value,unit_price_paise=price.validated_value,discount_paise=discount.validated_value,gst_rate_basis_points=rate.validated_value,gst_amount_paise=gst.validated_value,shipping_paise=shipping.validated_value,line_total_paise=total.validated_value)
                for err in errs: issues.append(ExtractionIssue(code="FINANCIAL_MISMATCH",message=err,severity="error",field_path=f"lines[{idx}]",source_references=[ref]))
                if errs:
                    for x in (gst,total): x.validation_status="invalid"; x.review_status="pending"; x.review_reason="; ".join(errs)
            extracted_lines.append(QuoteLineExtraction(sku=sku,description=description,specification=spec,quantity=qty,unit=unit,service_term_months=term,unit_price=price,discount=discount,gst_rate_basis_points=rate,gst_amount=gst,shipping=shipping,line_total=total,merchandise_subtotal=subtotal))
        quotation_total = field("quotation_total", money)
        if not supplier_pdf and quotation_total.validation_status == "valid" and extracted_lines and all(
                line.line_total.validation_status == "valid" for line in extracted_lines):
            if quotation_total.validated_value != sum(line.line_total.validated_value for line in extracted_lines):
                quotation_total.validation_status = "invalid"
                quotation_total.review_status = "pending"
                quotation_total.review_reason = "Quotation total differs from the sum of line totals"
                issues.append(ExtractionIssue(code="QUOTATION_TOTAL_MISMATCH",
                    message=quotation_total.review_reason, severity="error", field_path="quotation_total",
                    source_references=quotation_total.source_references))
        summary = {}
        if supplier_pdf:
            for name in ("subtotal", "discount", "taxable_amount", "gst_rate_basis_points", "gst_amount", "shipping"):
                if name in header:
                    convert = parse_percentage_to_basis_points if name == "gst_rate_basis_points" else money
                    summary[name] = field(name, convert)
            issues.extend(validate_supplier_totals(summary, quotation_total, extracted_lines))
        quote=QuoteExtraction(quotation_total=quotation_total,supplier_name=supplier,supplier_identifier=supplier_id,quotation_number=quote_no,quotation_date=qdate,valid_until=valid,currency=currency,payment_terms=payment,delivery=field("delivery") if "delivery" in header else None,
                             warranty=field("warranty") if "warranty" in header else None,lines=extracted_lines, **summary)
        missing=[name for name,obj in [("supplier_name",supplier),("quotation_number",quote_no),("quotation_date",qdate),("currency",currency),("quotation_total",quotation_total)] if obj.validation_status!="valid"]
        if supplier_pdf:
            missing.extend(name for name in ("supplier_identifier", "valid_until", "payment_terms")
                           if getattr(quote, name).validation_status == "missing")
        if not raw_lines: issues.append(ExtractionIssue(code="NO_LINES",message="No quotation lines extracted",severity="error"))
        for name in missing:
            if getattr(quote, name).validation_status == "missing":
                issues.append(ExtractionIssue(code="MISSING_HEADER_FIELD", message=f"Missing {name}",
                                              severity="error", field_path=name))
        return quote, issues

    def persist(self, result: ExtractionResult, *, supersedes: str | None = None) -> None:
        """Persist extraction evidence only. Existing quote rows are never updated."""
        conn=sqlite3.connect(self.database); conn.execute("PRAGMA foreign_keys=ON")
        try:
            doc=result.document
            if supersedes is not None:
                conn.execute("BEGIN IMMEDIATE")
                updated = conn.execute(
                    "UPDATE documents SET status=? WHERE document_id=? AND status='needs_review' "
                    "AND ?=(SELECT e.extraction_id FROM document_extractions e WHERE e.document_id=documents.document_id "
                    "ORDER BY e.created_at DESC,e.rowid DESC LIMIT 1) "
                    "AND NOT EXISTS (SELECT 1 FROM human_review_records h JOIN document_extractions e USING(extraction_id) "
                    "WHERE e.document_id=documents.document_id AND h.action IN ('approved','rejected'))",
                    ("extracted" if result.status=="complete" else "needs_review", str(doc.document_id), supersedes))
                if updated.rowcount != 1:
                    raise ValueError("Document is no longer eligible for reprocessing")
            else:
                conn.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?)",(str(doc.document_id),doc.source_filename,doc.storage_key,doc.file_format,doc.media_type,doc.size_bytes,doc.sha256,int(doc.synthetic),"extracted" if result.status=="complete" else "needs_review",doc.ingested_at.isoformat()))
            parsed=self._parsed_documents.get(str(doc.document_id))
            if parsed and supersedes is None:
                for page,text in parsed.page_text.items():
                    conn.execute("INSERT INTO document_pages(document_id,page_number,text_content) VALUES (?,?,?)",(str(doc.document_id),page,text))
                for cell in parsed.cells:
                    conn.execute("INSERT INTO document_pages(document_id,sheet_name,cell_reference,text_content) VALUES (?,?,?,?)",(str(doc.document_id),cell.sheet_name,cell.cell_reference,cell.value))
            output=result.model_dump(mode="json")
            conn.execute("INSERT INTO document_extractions VALUES (?,?,?,?,?,?,?,?,?,?)",(str(result.extraction_id),str(doc.document_id),result.provider,result.model,"1.0",result.status,json.dumps(output),json.dumps([x.model_dump(mode="json") for x in result.issues]),int(result.human_review_required),result.created_at.isoformat()))
            quotes = result.quotations or ([result.quotation] if result.quotation else [])
            for index, quote in enumerate(quotes):
                prefix = f"quotations[{index}]." if result.quotations else ""
                self._persist_quote_fields(conn, result, quote, prefix)
                if result.quotations:
                    conn.execute("INSERT INTO document_quote_links VALUES (?,?,?,?,?,?,?)",
                        (str(uuid4()), str(doc.document_id), str(result.extraction_id), None,
                         quote.quotation_number.original_value or "", "unmatched", result.created_at.isoformat()))
            q = result.quotation
            if q is None:
                conn.commit()
                return
            match = match_quotation(conn, q.model_dump(mode="json"), result.status)
            conn.execute(
                "INSERT INTO document_quote_links VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(document_id,quote_id) DO UPDATE SET extraction_id=excluded.extraction_id, "
                "extracted_quotation_number=excluded.extracted_quotation_number, "
                "match_status=excluded.match_status, created_at=excluded.created_at",
                (str(uuid4()), str(doc.document_id), str(result.extraction_id), match["quote_id"],
                 str(q.quotation_number.original_value or ""), match["match_status"], result.created_at.isoformat()))
            conn.commit()
        except Exception:
            conn.rollback(); raise
        finally: conn.close()

    def _persist_quote_fields(self, conn, result, quote, prefix):
        for name in QuoteExtraction.model_fields:
            if name == "lines":
                continue
            evidence = getattr(quote, name)
            if evidence is not None:
                self._persist_field(conn, result, prefix + name, evidence)
        for index, line in enumerate(quote.lines):
            for name in QuoteLineExtraction.model_fields:
                evidence = getattr(line, name)
                if evidence is not None:
                    self._persist_field(conn, result, f"{prefix}lines[{index}].{name}", evidence)

    @staticmethod
    def _persist_field(conn,result,path,obj):
        ref=obj.source_references[0] if obj.source_references else None
        conn.execute("INSERT INTO document_field_values VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(str(uuid4()),str(result.extraction_id),path,obj.original_value,json.dumps(obj.validated_value,default=str),ref.page_number if ref else None,ref.sheet_name if ref else None,ref.cell_reference if ref else None,obj.confidence,obj.validation_status,obj.review_status,obj.review_reason))
