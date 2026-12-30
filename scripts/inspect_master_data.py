"""Print the persisted master schema, compare snapshot records, and show samples."""

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procureai.data.generate_master_data import generate

DB = ROOT / "data" / "generated" / "procureai_master.sqlite"
SNAPSHOT = ROOT / "data" / "generated" / "master_data.json"


def main() -> None:
    data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    with sqlite3.connect(DB) as conn:
        conn.row_factory = sqlite3.Row
        print("TABLE SCHEMA")
        for row in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = ? ORDER BY name",
            ("table",),
        ):
            print(f"{row['name']}: {row['sql']}")

        table_keys = {
            "products": "products",
            "suppliers": "suppliers",
            "supplier_categories": "supplier_categories",
            "policy_rules": "policy_rules",
        }
        print("\nJSON / SQLITE ROW COUNTS")
        for table, key in table_keys.items():
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"{table}: JSON={len(data[key])}, SQLite={count}")

        # Compare every logical record, decoding JSON columns before comparison.
        json_columns = {
            "products": {"specification_json": "specification"},
            "suppliers": {"profile_json": "profile"},
            "policy_rules": {
                "condition_json": "condition",
                "threshold_json": "threshold",
                "action_json": "action",
            },
        }
        sort_keys = {
            "products": lambda item: item["sku"],
            "suppliers": lambda item: item["supplier_id"],
            "supplier_categories": lambda item: (item["supplier_id"], item["category"]),
            "policy_rules": lambda item: item["rule_id"],
        }
        for table, key in table_keys.items():
            columns = json_columns.get(table, {})
            db_records = []
            for source in conn.execute(f"SELECT * FROM {table} ORDER BY 1"):
                record = dict(source)
                for db_col, json_key in columns.items():
                    record[json_key] = json.loads(record.pop(db_col))
                for bool_col in ("active", "approved"):
                    if bool_col in record:
                        record[bool_col] = bool(record[bool_col])
                db_records.append(record)
            expected = sorted(data[key], key=sort_keys[table])
            if db_records != expected:
                for actual, wanted in zip(db_records, expected):
                    if actual != wanted:
                        raise AssertionError(
                            f"JSON and SQLite records differ for {table}: "
                            f"SQLite={actual!r}; JSON={wanted!r}"
                        )
                raise AssertionError(f"JSON and SQLite record counts differ for {table}")
        print("Full JSON/SQLite record comparison: passed")

        print("\nCOMPETITIVE QUOTE POLICY")
        row = conn.execute(
            "SELECT * FROM policy_rules WHERE rule_type = ?", ("competitive_quotes",)
        ).fetchone()
        print(dict(row))
        print("Decoded machine-readable threshold:")
        print(json.dumps(json.loads(row["threshold_json"]), indent=2))

        print("\nCATEGORY-SPECIFIC ELIGIBILITY SAMPLE")
        for row in conn.execute(
            "SELECT supplier_id, category, approved, default_lead_days "
            "FROM supplier_categories ORDER BY supplier_id LIMIT 5"
        ):
            print(dict(row))

    with tempfile.TemporaryDirectory(prefix="procureai-repro-") as temp_dir:
        repeated = generate(Path(temp_dir))
        repeated_json = repeated["json"].read_bytes()
        if repeated_json != SNAPSHOT.read_bytes():
            raise AssertionError("Same-seed JSON generation was not byte-identical")
        print("Same-seed JSON reproducibility: passed (byte-identical)")

        print("\nPRODUCT SAMPLE")
        for row in conn.execute(
            "SELECT sku, category, name, unit, baseline_unit_price_paise, currency "
            "FROM products ORDER BY sku LIMIT 2"
        ):
            print(dict(row))
        # sqlite3's connection context manager commits but does not close it.
        conn.close()


if __name__ == "__main__":
    main()
