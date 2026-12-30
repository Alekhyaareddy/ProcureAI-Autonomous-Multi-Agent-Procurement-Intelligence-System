"""Unit checks for deterministic synthetic requisition construction."""

import json
import sqlite3
import unittest
from pathlib import Path

from procureai.data.generate_requisitions import build_requisitions, quantity_range

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "generated" / "procureai_master.sqlite"


def load_products() -> list[dict]:
    with sqlite3.connect(DB) as conn:
        products = []
        for row in conn.execute("""
            SELECT sku, category, name, specification_json, unit,
                   baseline_unit_price_paise FROM products ORDER BY sku
        """):
            products.append({
                "sku": row[0], "category": row[1], "name": row[2],
                "specification": json.loads(row[3]), "unit": row[4],
                "baseline_unit_price_paise": row[5],
            })
        return products


class RequisitionGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.products = load_products()

    def test_same_seed_produces_identical_records(self) -> None:
        first = build_requisitions(self.products, count=20, seed=9876)
        second = build_requisitions(self.products, count=20, seed=9876)
        self.assertEqual(first, second)

    def test_lines_reference_requisitions_and_catalog_products(self) -> None:
        requisitions, lines = build_requisitions(self.products, count=24, seed=2026)
        req_ids = {row["requisition_id"] for row in requisitions}
        skus = {row["sku"] for row in self.products}
        self.assertTrue(all(line["requisition_id"] in req_ids for line in lines))
        self.assertTrue(all(line["sku"] in skus for line in lines))
        self.assertTrue(all(line["quantity"] > 0 for line in lines))
        self.assertTrue(all(line["estimated_unit_price_paise"] > 0 for line in lines))

    def test_quantity_ranges_are_positive(self) -> None:
        for product in self.products:
            low, high = quantity_range(product["sku"])
            self.assertGreater(low, 0)
            self.assertGreaterEqual(high, low)

    def test_nonpositive_request_count_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_requisitions(self.products, count=0)


if __name__ == "__main__":
    unittest.main()
