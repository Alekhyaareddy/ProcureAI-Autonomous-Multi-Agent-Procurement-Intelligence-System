"""Deterministic validation of extracted quotation values against the database."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from procureai.data.generate_master_data import SUPPORTED_CURRENCIES
from procureai.documents.models import ExtractionIssue, FieldEvidence, QuoteLineExtraction
from procureai.documents.normalization import calculate_quote_line


def validate_financial_line(
    *, quantity: int, unit_price_paise: int, discount_paise: int,
    gst_rate_basis_points: int, gst_amount_paise: int, shipping_paise: int,
    line_total_paise: int,
) -> list[str]:
    issues: list[str] = []
    try:
        calculated = calculate_quote_line(
            quantity=quantity,
            unit_price_paise=unit_price_paise,
            discount_paise=discount_paise,
            gst_rate_basis_points=gst_rate_basis_points,
            shipping_paise=shipping_paise,
        )
    except ValueError as exc:
        return [str(exc)]
    if calculated["gst_amount_paise"] != gst_amount_paise:
        issues.append("GST amount does not match the deterministic calculation")
    if calculated["line_total_paise"] != line_total_paise:
        issues.append("Line total does not match the deterministic calculation")
    return issues


def validate_currency(currency: str) -> list[str]:
    normalized = currency.strip().upper()
    return [] if normalized in SUPPORTED_CURRENCIES else [
        f"Unsupported currency {normalized}; automated comparison is excluded and human review is required"
    ]


def validate_supplier_totals(
    summary: dict[str, FieldEvidence], total: FieldEvidence, lines: list[QuoteLineExtraction]
) -> list[ExtractionIssue]:
    """Reconcile printed merchandise amounts and document-level adjustments."""
    issues = []
    amounts = {**summary, "quotation_total": total}

    def check(name: str, expected: int, message: str) -> None:
        evidence = amounts.get(name)
        if evidence and evidence.validation_status == "valid" and evidence.validated_value != expected:
            evidence.validation_status = "invalid"
            evidence.review_status = "pending"
            evidence.review_reason = message
            issues.append(ExtractionIssue(code="QUOTATION_TOTAL_MISMATCH", message=message,
                severity="error", field_path=name, source_references=evidence.source_references))

    if not lines or any(line.line_total.validation_status != "valid" for line in lines):
        return issues
    if any(evidence.validation_status != "valid" for evidence in summary.values()):
        return issues
    subtotal = sum(line.line_total.validated_value for line in lines)
    values = {name: evidence.validated_value for name, evidence in summary.items()}
    discount = values.get("discount", 0)
    taxable = subtotal - discount
    gst = values.get("gst_amount", 0)
    check("subtotal", subtotal, "Printed subtotal differs from the sum of merchandise line totals")
    if discount > subtotal:
        check("discount", subtotal, "Printed discount exceeds the merchandise subtotal")
    check("taxable_amount", taxable, "Printed taxable amount differs from subtotal less discount")
    if "gst_rate_basis_points" in values:
        expected_gst = (taxable * values["gst_rate_basis_points"] + 5000) // 10000
        if "gst_amount" not in values:
            issues.append(ExtractionIssue(code="MISSING_HEADER_FIELD", message="GST rate is printed without a readable GST amount",
                severity="error", field_path="gst_amount"))
        else:
            check("gst_amount", expected_gst, "Printed GST amount differs from the stated rate")
    check("quotation_total", taxable + gst + values.get("shipping", 0),
          "Grand total differs from merchandise less discount plus GST and shipping")
    return issues


def compare_line_with_database(
    quote_line: dict[str, Any], requested_line: dict[str, Any], product: dict[str, Any]
) -> list[str]:
    issues: list[str] = []
    if quote_line.get("sku") != requested_line.get("sku"):
        issues.append("SKU does not match the requisition line")
    try:
        observed_spec = quote_line.get("specification")
        expected_spec = requested_line.get("required_specification", product.get("specification"))
        if isinstance(observed_spec, str):
            observed_spec = json.loads(observed_spec)
        if isinstance(expected_spec, str):
            expected_spec = json.loads(expected_spec)
        if observed_spec != expected_spec:
            issues.append("Specification does not match the requested specification")
    except (TypeError, json.JSONDecodeError):
        issues.append("Specification could not be normalized")
    for field in ("unit", "quantity", "currency"):
        if quote_line.get(field) != requested_line.get(field, product.get(field)):
            issues.append(f"{field} does not match the requisition")
    if quote_line.get("service_term_months") != product.get("service_term_months"):
        issues.append("Service term does not match the catalog term")
    return issues


def quotation_is_expired(valid_until: date, comparison_date: date) -> bool:
    return valid_until < comparison_date
