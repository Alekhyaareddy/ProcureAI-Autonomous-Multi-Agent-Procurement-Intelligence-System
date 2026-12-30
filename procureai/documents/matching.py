"""Verify extracted quotations against registered supplier and quotation records."""
from __future__ import annotations

from collections import Counter
import json
import re
import sqlite3


def _value(record, field):
    evidence = record.get(field) or {}
    return evidence.get("validated_value") if evidence.get("validation_status") == "valid" else None


def resolve_supplier(db, identifier):
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    identifier = identifier.strip()
    direct = db.execute("SELECT supplier_id FROM suppliers WHERE supplier_id=?", (identifier,)).fetchone()
    if direct:
        return direct[0]
    gstin = re.sub(r"^GSTIN\s*:?\s*", "", identifier.upper())
    if not re.fullmatch(r"\d{2}[A-Z0-9]{13}", gstin):
        return None
    candidates = [row[0] for row in db.execute(
        "SELECT supplier_id FROM suppliers WHERE json_valid(profile_json) "
        "AND upper(trim(json_extract(profile_json,'$.gstin')))=?", (gstin,))]
    return candidates[0] if len(candidates) == 1 else None


def _specification(value):
    try:
        decoded = json.loads(value)
    except (ValueError, TypeError):
        return None
    return json.dumps(decoded, sort_keys=True) if isinstance(decoded, dict) else None


def match_quotation(db, quote, extraction_status, requisition_id=None):
    """Return current match evidence. Only existing, exact catalog quotes can be confirmed."""
    quote = quote or {}
    reference = _value(quote, "quotation_number")
    supplier_id = resolve_supplier(db, _value(quote, "supplier_identifier"))
    registered = None
    reference_found = False
    if reference:
        legacy = db.execute("SELECT quote_id,supplier_id,requisition_id,currency FROM quotes WHERE quote_id=?",
                            (reference,)).fetchone()
        external = db.execute(
            """SELECT q.quote_id,q.supplier_id,q.requisition_id,q.currency
               FROM supplier_quotation_references r JOIN quotes q
               ON q.quote_id=r.quote_id AND q.supplier_id=r.supplier_id
               WHERE r.quotation_number=?""", (reference,)).fetchall()
        candidates = {row[0]: row for row in ([legacy] if legacy else []) + external
                      if row[1] == supplier_id}
        if len(candidates) == 1:
            registered = next(iter(candidates.values()))
        reference_found = bool(legacy or external)
    quote_id = registered[0] if registered and registered[1] == supplier_id else None
    reasons = []
    if extraction_status != "complete":
        reasons.append("Extraction requires review")
    if not supplier_id:
        reasons.append("Supplier identifier has no unique match in the supplier master")
    if not reference:
        reasons.append("Quotation number is missing or invalid")
    elif not reference_found:
        reasons.append(f"Quotation {reference} is absent from the quotation register")
    elif not quote_id:
        reasons.append("Quotation number has no unique registration for the verified supplier")
    extracted_lines = quote.get("lines", [])
    if requisition_id:
        requested = {row[0] for row in db.execute(
            "SELECT sku FROM requisition_lines WHERE requisition_id=?", (requisition_id,))}
        unrelated = sorted({_value(line, "sku") for line in extracted_lines} - requested - {None})
        if unrelated:
            reasons.append(f"SKUs outside {requisition_id}: {', '.join(unrelated)}")
        if registered and quote_id and registered[2] != requisition_id:
            reasons.append(f"Registered quotation belongs to {registered[2]}")
    if quote_id:
        if _value(quote, "currency") != registered[3]:
            reasons.append("Document currency differs from the registered quotation")
        cursor = db.cursor()
        cursor.row_factory = sqlite3.Row
        stored = cursor.execute(
            """SELECT l.sku,l.quoted_spec_json,l.unit,l.quantity,l.service_term_months,l.unit_price_paise,
                      l.discount_paise,l.tax_rate_basis_points,l.tax_amount_paise,l.shipping_paise,
                      l.line_total_paise,l.currency,
                      r.requisition_id,r.sku AS requested_sku,r.required_spec_json,
                      r.unit AS requested_unit,r.quantity AS requested_quantity,p.currency AS catalog_currency
                 FROM quote_lines l JOIN requisition_lines r ON r.line_id=l.requisition_line_id
                 JOIN products p ON p.sku=r.sku WHERE l.quote_id=?""", (quote_id,)).fetchall()
        fields = ("sku", "specification", "unit", "quantity", "service_term_months", "unit_price",
                  "discount", "gst_rate_basis_points", "gst_amount", "shipping", "line_total")
        extracted = []
        for line in extracted_lines:
            sku, spec, unit, *values = (_value(line, key) for key in fields)
            extracted.append((sku, _specification(spec), unit.casefold() if isinstance(unit, str) else None, *values))
        stored_values = Counter((row["sku"], _specification(row["quoted_spec_json"]), row["unit"].casefold(),
                                 *row[3:11]) for row in stored)
        if (not stored or any(not row[1] for row in extracted)
                or Counter(extracted) != stored_values):
            reasons.append("Extracted lines lack verified specifications or differ from registered quotation lines")
        elif any(row["currency"] != registered[3] or row["catalog_currency"] != registered[3]
                 or row["requisition_id"] != registered[2] or row["sku"] != row["requested_sku"]
                 or _specification(row["quoted_spec_json"]) != _specification(row["required_spec_json"])
                 or row["unit"] != row["requested_unit"] or row["quantity"] != row["requested_quantity"]
                 for row in stored):
            reasons.append("Registered quotation lines do not match their requisition lines")
        if _value(quote, "quotation_total") != sum(row["line_total_paise"] for row in stored):
            reasons.append("Extracted grand total differs from the registered quotation")
    return {"quote_id": quote_id, "supplier_id": supplier_id,
            "match_status": "unmatched" if not quote_id else "candidate" if reasons else "confirmed",
            "match_reasons": reasons}
