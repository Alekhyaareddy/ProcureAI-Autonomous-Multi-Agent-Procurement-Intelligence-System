"""Print category-level eligible supplier coverage from the master database."""

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "generated" / "procureai_master.sqlite"


def main() -> None:
    with sqlite3.connect(DB) as conn:
        categories = [row[0] for row in conn.execute(
            "SELECT DISTINCT category FROM products ORDER BY category"
        )]
        coverage: dict[str, list[tuple[str, str]]] = {}
        for category in categories:
            coverage[category] = conn.execute(
                "SELECT s.supplier_id, s.name FROM supplier_categories AS sc "
                "JOIN suppliers AS s ON s.supplier_id = sc.supplier_id "
                "WHERE sc.category = ? AND sc.approved = 1 AND s.active = 1 "
                "ORDER BY s.supplier_id",
                (category,),
            ).fetchall()

    print("Supplier eligibility coverage matrix (fictional synthetic master data)")
    print(f"{'Category':<24} {'Count':>5}  Eligible suppliers")
    print("-" * 100)
    for category, suppliers in coverage.items():
        names = ", ".join(f"{name} ({supplier_id})" for supplier_id, name in suppliers)
        print(f"{category:<24} {len(suppliers):>5}  {names or '(none)'}")

    shortages = [(category, suppliers) for category, suppliers in coverage.items()
                 if len(suppliers) < 3]
    print("\nCategories with fewer than three eligible suppliers:")
    for category, suppliers in shortages:
        print(f"- {category}: {len(suppliers)} eligible")

    # The quotation generator must never make up competition using ineligible suppliers.
    for category, suppliers in shortages:
        if suppliers and any(not supplier_id for supplier_id, _ in suppliers):
            raise AssertionError(f"Invalid supplier ID in eligibility result for {category}")
    print("\nQuote-stage handling: enforce the policy quote-count threshold; if eligible "
          "supplier coverage is insufficient, create a procurement exception requiring "
          "human review. Do not create quotes from ineligible suppliers.")


if __name__ == "__main__":
    main()
