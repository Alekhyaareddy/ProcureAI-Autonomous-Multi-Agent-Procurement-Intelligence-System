"""Run database checks and print representative synthetic requisitions."""

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from procureai.data.generate_requisitions import validate_requisition_rows

DB = ROOT / "data" / "generated" / "procureai_master.sqlite"


def main() -> None:
    conn = sqlite3.connect(DB)
    try:
        counts = validate_requisition_rows(conn, expected_count=48)
        dates = conn.execute(
            "SELECT MIN(created_at), MAX(created_at), MIN(required_by), MAX(required_by) "
            "FROM requisitions"
        ).fetchone()
        status_counts = conn.execute(
            "SELECT status, COUNT(*) FROM requisitions GROUP BY status ORDER BY status"
        ).fetchall()
        print("Requisition validation: passed")
        print(f"Counts: {counts}")
        print(f"Created date range: {dates[0]} through {dates[1]}")
        print(f"Required-by date range: {dates[2]} through {dates[3]}")
        print("Status counts:")
        for status, count in status_counts:
            print(f"  {status}: {count}")
        print("Sample requisition and lines:")
        for row in conn.execute("""
            SELECT r.requisition_id, r.created_at, r.requester_department, r.status,
                   l.line_id, l.sku, p.name, l.quantity, l.unit,
                   l.estimated_unit_price_paise
            FROM requisitions r
            JOIN requisition_lines l ON l.requisition_id = r.requisition_id
            JOIN products p ON p.sku = l.sku
            ORDER BY r.requisition_id, l.line_id LIMIT 5
        """):
            print(row)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
