"""Audit requisition amount bands and date ordering from persisted line items."""

import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "generated" / "procureai_master.sqlite"


def main() -> None:
    with sqlite3.connect(DB) as conn:
        requisitions = conn.execute("""
            SELECT requisition_id, created_at, required_by
            FROM requisitions ORDER BY requisition_id
        """).fetchall()
        lines = conn.execute("""
            SELECT requisition_id, quantity, estimated_unit_price_paise
            FROM requisition_lines ORDER BY requisition_id, line_id
        """).fetchall()
        sql_totals = dict(conn.execute("""
            SELECT requisition_id, SUM(quantity * estimated_unit_price_paise)
            FROM requisition_lines GROUP BY requisition_id
        """))

    python_totals: Counter[str] = Counter()
    for req_id, quantity, unit_price in lines:
        python_totals[req_id] += quantity * unit_price

    if set(python_totals) != {row[0] for row in requisitions}:
        raise AssertionError("Each requisition must have at least one line")
    if dict(python_totals) != sql_totals:
        raise AssertionError("Python and SQL requisition totals differ")
    if any(created > required for _, created, required in requisitions):
        raise AssertionError("A requisition is created after its required delivery date")

    bands = Counter()
    for req_id, total in python_totals.items():
        if total <= 2_500_000:
            bands["up_to_25000"] += 1
        elif total <= 10_000_000:
            bands["25001_to_100000"] += 1
        else:
            bands["above_100000"] += 1

    print("Requisition pre-tax total audit: passed")
    print("Totals are sum(quantity * estimated_unit_price_paise) for all lines.")
    print(f"Requisitions audited: {len(requisitions)}")
    print(f"Band up to INR 25,000: {bands['up_to_25000']}")
    print(f"Band INR 25,001-100,000: {bands['25001_to_100000']}")
    print(f"Band above INR 100,000: {bands['above_100000']}")
    print(f"All {len(requisitions)} created_at dates are on/before required_by.")
    print("All 3 quote-count bands exercised:", all(
        bands[key] > 0 for key in ("up_to_25000", "25001_to_100000", "above_100000")
    ))


if __name__ == "__main__":
    main()
