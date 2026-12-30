"""Unit checks for policy bands, eligibility selection, and quote comparability."""

import random
import unittest

from procureai.data.generate_quotations import (
    quote_line_is_comparable,
    quotation_is_usable_for_comparison,
    required_quote_count,
    select_quote_suppliers,
    _quote_line_amounts,
)


POLICY = {"threshold": {"bands": [
    {"max_paise": 2_500_000, "minimum_quotes": 1},
    {"max_paise": 10_000_000, "minimum_quotes": 2},
    {"max_paise": None, "minimum_quotes": 3},
]}}


class QuoteGenerationTests(unittest.TestCase):
    def test_all_policy_band_boundaries(self) -> None:
        self.assertEqual(required_quote_count(2_500_000, POLICY), 1)
        self.assertEqual(required_quote_count(2_500_001, POLICY), 2)
        self.assertEqual(required_quote_count(10_000_000, POLICY), 2)
        self.assertEqual(required_quote_count(10_000_001, POLICY), 3)

    def test_supplier_selection_never_exceeds_eligibility(self) -> None:
        selected, shortage = select_quote_suppliers(["SUP-1", "SUP-2"], 3, random.Random(1))
        self.assertEqual(set(selected), {"SUP-1", "SUP-2"})
        self.assertTrue(shortage)

    def test_sufficient_competition_selects_required_count(self) -> None:
        selected, shortage = select_quote_suppliers(
            ["SUP-1", "SUP-2", "SUP-3", "SUP-4"], 3, random.Random(1)
        )
        self.assertEqual(len(selected), 3)
        self.assertFalse(shortage)

    def test_comparison_requires_exact_scope_and_currency(self) -> None:
        request = {"sku": "SW-ID-001", "specification": {"term_months": 12},
                   "unit": "seat-year", "currency": "INR"}
        quote_line = {"sku": "SW-ID-001", "specification": {"term_months": 12},
                      "unit": "seat-year", "currency": "INR", "service_term_months": 12}
        self.assertTrue(quote_line_is_comparable(request, quote_line))
        altered = dict(quote_line, currency="USD")
        self.assertFalse(quote_line_is_comparable(request, altered))
        altered = dict(quote_line, unit="device-year")
        self.assertFalse(quote_line_is_comparable(request, altered))
        altered = dict(quote_line, service_term_months=24)
        self.assertFalse(quote_line_is_comparable(request, altered))
        altered = dict(quote_line, sku="SW-SEC-001")
        self.assertFalse(quote_line_is_comparable(request, altered))
        altered = dict(quote_line, specification={"term_months": 24})
        self.assertFalse(quote_line_is_comparable(request, altered))

    def test_comparison_excludes_expired_unsupported_and_ineligible_quotes(self) -> None:
        request = {"sku": "SW-ID-001", "specification": {"term_months": 12},
                   "unit": "seat-year", "currency": "INR"}
        line = {"sku": "SW-ID-001", "specification": {"term_months": 12},
                "unit": "seat-year", "currency": "INR", "service_term_months": 12}
        quote = {"valid_until": "2026-02-01", "currency": "INR", "supplier_eligible": True}
        self.assertTrue(quotation_is_usable_for_comparison(request, line, quote, "2026-01-15"))
        self.assertFalse(quotation_is_usable_for_comparison(request, line, quote, "2026-02-02"))
        self.assertFalse(quotation_is_usable_for_comparison(
            request, dict(line, currency="USD"), dict(quote, currency="USD"), "2026-01-15"
        ))
        self.assertFalse(quotation_is_usable_for_comparison(
            request, line, dict(quote, supplier_eligible=False), "2026-01-15"
        ))
        self.assertFalse(quotation_is_usable_for_comparison(
            request, dict(line, specification={"term_months": 24}), quote, "2026-01-15"
        ))

    def test_gst_excludes_shipping_and_is_consistent(self) -> None:
        amounts = _quote_line_amounts(quantity=2, unit_price=1_000_000, category="IT hardware")
        merchandise_after_discount = 2_000_000 - amounts["discount"]
        self.assertEqual(amounts["tax"], (merchandise_after_discount * 1800 + 5000) // 10000)
        self.assertEqual(amounts["shipping"], 25_000)
        self.assertEqual(
            amounts["line_total"], merchandise_after_discount + amounts["tax"] + amounts["shipping"]
        )


if __name__ == "__main__":
    unittest.main()
