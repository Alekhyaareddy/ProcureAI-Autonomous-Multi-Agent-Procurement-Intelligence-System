"""Validate generated quotations and print records for review."""

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from procureai.data.generate_master_data import SEED
from procureai.data.generate_quotations import generate, validate_quote_rows

DB = ROOT / "data" / "generated" / "procureai_master.sqlite"


def table_rows(database: Path, table: str) -> list[tuple]:
    conn = sqlite3.connect(database)
    try:
        return conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
    finally:
        conn.close()


def main() -> None:
    with sqlite3.connect(DB) as conn:
        counts = validate_quote_rows(conn)
        req_total_count = conn.execute("SELECT COUNT(*) FROM requisitions").fetchone()[0]
        category_exceptions = conn.execute("""
            SELECT p.category, COUNT(*) FROM policy_exceptions e
            JOIN requisition_lines rl ON rl.line_id = e.requisition_line_id
            JOIN products p USING (sku)
            GROUP BY p.category ORDER BY p.category
        """).fetchall()
        sample_quote = conn.execute("""
            SELECT q.quote_id, q.requisition_id, s.name, q.quote_date, q.valid_until,
                   q.comparison_date, q.currency, ql.sku, p.name, ql.quantity, ql.unit,
                   ql.service_term_months, ql.unit_price_paise, ql.discount_paise,
                   ql.shipping_paise, ql.tax_amount_paise, ql.line_total_paise,
                   ql.lead_days
            FROM quotes q JOIN suppliers s USING (supplier_id)
            JOIN quote_lines ql USING (quote_id) JOIN products p USING (sku)
            ORDER BY q.quote_id, ql.quote_line_id LIMIT 1
        """).fetchone()
        sample_exception = conn.execute("""
            SELECT e.exception_id, e.requisition_id, e.requisition_line_id,
                   p.category, e.required_quote_count, e.eligible_supplier_count,
                   e.eligible_supplier_ids_json, e.available_quote_count,
                   e.human_review_required, e.status, e.reason
            FROM policy_exceptions e JOIN requisition_lines rl ON rl.line_id = e.requisition_line_id
            JOIN products p USING (sku) ORDER BY e.exception_id LIMIT 1
        """).fetchone()
        downstream_tables = conn.execute("""
            SELECT name FROM sqlite_master WHERE type = 'table' AND name IN
                ('purchase_orders', 'receipts', 'invoices', 'documents')
        """).fetchall()
    if downstream_tables:
        raise AssertionError(f"Unexpected downstream tables were created: {downstream_tables}")

    # Regenerate against a temporary copy and compare all quote and exception rows.
    with tempfile.TemporaryDirectory(prefix="procureai-quotes-") as temp_dir:
        temp_db = Path(temp_dir) / "quotes.sqlite"
        shutil.copy2(DB, temp_db)
        repeated_counts = generate(temp_db, seed=SEED, force=True)
        if repeated_counts != counts:
            raise AssertionError(f"Reproducible run changed counts: {repeated_counts} != {counts}")
        for table in ("quotes", "quote_lines", "policy_exceptions"):
            if table_rows(DB, table) != table_rows(temp_db, table):
                raise AssertionError(f"Same-seed generation differs in {table}")

    print("Quotation database validation: passed")
    print(f"Source requisitions: {req_total_count}")
    print(f"Persisted counts: {counts}")
    print("Same-seed SQLite records: byte-independent row comparison passed")
    print("Exception counts by category:")
    for category, count in category_exceptions:
        print(f"  {category}: {count}")
    print("Sample quote line:")
    print(sample_quote)
    print("Sample policy exception:")
    print(sample_exception)
    print("Purchase orders, receipts, invoices, and document tables: absent")


if __name__ == "__main__":
    main()
