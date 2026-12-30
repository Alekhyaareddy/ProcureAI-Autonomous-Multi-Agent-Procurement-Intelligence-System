"""Deterministic normalization for dates, currency amounts, percentages and totals."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


class NormalizationError(ValueError):
    """Raised when source text cannot be converted without ambiguity."""


def parse_money_to_paise(value: Any) -> int:
    """Parse a rupee amount to integer paise without binary floating arithmetic."""
    if isinstance(value, bool) or value is None:
        raise NormalizationError("Money value is missing or invalid")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    else:
        text = str(value).strip()
        negative = text.startswith("(") and text.endswith(")")
        text = text.strip("() ")
        text = re.sub(r"(?i)^(?:INR\b|Rs\.?\s*|Rupees?\b|\u20b9|\u00e2\u201a\u00b9)\s*", "", text)
        text = text.replace(",", "").replace(" ", "")
        if not re.fullmatch(r"[-+]?\d+(?:\.\d{1,6})?", text):
            raise NormalizationError(f"Ambiguous money value: {value!r}")
        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise NormalizationError(f"Invalid money value: {value!r}") from exc
        if negative:
            amount = -amount
    if not amount.is_finite():
        raise NormalizationError("Money value must be finite")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_percentage_to_basis_points(value: Any) -> int:
    if value is None or isinstance(value, bool):
        raise NormalizationError("Percentage value is missing or invalid")
    text = str(value).strip().replace("%", "")
    try:
        percent = Decimal(text)
    except InvalidOperation as exc:
        raise NormalizationError(f"Invalid percentage: {value!r}") from exc
    if not percent.is_finite() or percent < 0 or percent > 100:
        raise NormalizationError("Percentage must be between 0 and 100")
    return int((percent * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise NormalizationError(f"Unrecognized date: {value!r}")


def calculate_quote_line(
    *, quantity: int, unit_price_paise: int, discount_paise: int,
    gst_rate_basis_points: int, shipping_paise: int,
) -> dict[str, int]:
    """Calculate synthetic GST on discounted merchandise; shipping is excluded.

    The calculation follows the project simulation rule, not tax advice.
    """
    values = (quantity, unit_price_paise, discount_paise,
              gst_rate_basis_points, shipping_paise)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in values):
        raise NormalizationError("Financial inputs must be integer values")
    if quantity <= 0 or unit_price_paise < 0 or discount_paise < 0 or shipping_paise < 0:
        raise NormalizationError("Quantity and financial values are out of range")
    if gst_rate_basis_points < 0 or gst_rate_basis_points > 10000:
        raise NormalizationError("GST basis points must be between 0 and 10000")
    subtotal = quantity * unit_price_paise
    if discount_paise > subtotal:
        raise NormalizationError("Discount cannot exceed merchandise subtotal")
    taxable_merchandise = subtotal - discount_paise
    gst = (taxable_merchandise * gst_rate_basis_points + 5000) // 10000
    return {
        "merchandise_subtotal_paise": subtotal,
        "taxable_merchandise_paise": taxable_merchandise,
        "gst_amount_paise": gst,
        "shipping_paise": shipping_paise,
        "line_total_paise": taxable_merchandise + gst + shipping_paise,
    }
