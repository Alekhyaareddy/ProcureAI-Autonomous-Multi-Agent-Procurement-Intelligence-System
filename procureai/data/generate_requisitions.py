"""Generate deterministic fictional historical requisitions and line items.

This milestone appends two tables to the existing master SQLite database. It
does not create quotes or downstream purchasing records. All records are
synthetic. Run from the repository root:

    python -m procureai.data.generate_requisitions
    python -m procureai.data.generate_requisitions --count 48 --force
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Sequence

from .generate_master_data import SEED

LOG = logging.getLogger("procureai.requisitions")
DEFAULT_COUNT = 48
DATE_START = date(2024, 1, 1)
DATE_END = date(2025, 12, 31)
DEPARTMENTS = (
    ("Engineering", "CC-ENG-01"),
    ("IT Operations", "CC-ITO-01"),
    ("People Operations", "CC-PEO-01"),
    ("Facilities", "CC-FAC-01"),
    ("Finance", "CC-FIN-01"),
)
STATUS_WEIGHTS = (("fulfilled", 55), ("in_review", 15), ("submitted", 15),
                  ("approved", 10), ("cancelled", 5))


def quantity_range(sku: str) -> tuple[int, int]:
    """Return a plausible inclusive order quantity range for a catalog item."""
    return {
        "HW-LAP-001": (1, 5),
        "HW-MON-001": (1, 8),
        "HW-DOCK-001": (1, 5),
        "HW-SSD-001": (1, 10),
        "SW-ID-001": (5, 50),
        "SW-SEC-001": (10, 100),
        "OF-PAP-001": (10, 100),
        "SV-IMPL-001": (3, 20),
    }.get(sku, (1, 5))


def _scaled_price(base_paise: int, rng: random.Random) -> int:
    """Apply an integer-only 95%-110% estimated-price factor."""
    factor_basis_points = rng.randint(9500, 11000)
    return (base_paise * factor_basis_points + 5000) // 10000


def build_requisitions(
    products: Sequence[dict[str, Any]], count: int = DEFAULT_COUNT, seed: int = SEED
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build stable requisition and line dictionaries without touching SQLite."""
    if count <= 0:
        raise ValueError("count must be positive")
    if not products:
        raise ValueError("At least one product is required")
    rng = random.Random(seed)
    catalog = sorted(products, key=lambda p: p["sku"])
    offsets = (DATE_END - DATE_START).days
    generated: list[tuple[date, str, str, str, str]] = []
    status_names = [name for name, _ in STATUS_WEIGHTS]
    status_weights = [weight for _, weight in STATUS_WEIGHTS]
    for _ in range(count):
        created = DATE_START + timedelta(days=rng.randint(0, offsets))
        required_by = created + timedelta(days=rng.randint(7, 30))
        department, cost_center = rng.choice(DEPARTMENTS)
        status = rng.choices(status_names, weights=status_weights, k=1)[0]
        generated.append((created, department, cost_center, status, required_by.isoformat()))
    generated.sort(key=lambda row: (row[0], row[1], row[2]))

    requisitions: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    for index, (created, department, cost_center, status, required_by) in enumerate(generated, 1):
        req_id = f"REQ-{index:05d}"
        requisitions.append({
            "requisition_id": req_id,
            "created_at": created.isoformat(),
            "requester_department": department,
            "cost_center": cost_center,
            "required_by": required_by,
            "status": status,
            "synthetic_seed": seed,
        })
        line_count = rng.choices((1, 2, 3), weights=(55, 35, 10), k=1)[0]
        selected = rng.sample(catalog, k=min(line_count, len(catalog)))
        for line_index, product in enumerate(selected, 1):
            low, high = quantity_range(product["sku"])
            lines.append({
                "line_id": f"{req_id}-L{line_index:02d}",
                "requisition_id": req_id,
                "sku": product["sku"],
                "quantity": rng.randint(low, high),
                "required_spec_json": json.dumps(product["specification"], sort_keys=True),
                "unit": product["unit"],
                "estimated_unit_price_paise": _scaled_price(
                    product["baseline_unit_price_paise"], rng
                ),
            })
    return requisitions, lines


def create_schema(conn: sqlite3.Connection) -> None:
    """Create additive requisition tables, preserving the approved master tables."""
    conn.executescript("""
    PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS requisitions (
        requisition_id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        requester_department TEXT NOT NULL,
        cost_center TEXT NOT NULL,
        required_by TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('fulfilled', 'in_review', 'submitted', 'approved', 'cancelled')),
        synthetic_seed INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS requisition_lines (
        line_id TEXT PRIMARY KEY,
        requisition_id TEXT NOT NULL REFERENCES requisitions(requisition_id),
        sku TEXT NOT NULL REFERENCES products(sku),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        required_spec_json TEXT NOT NULL,
        unit TEXT NOT NULL,
        estimated_unit_price_paise INTEGER NOT NULL CHECK (estimated_unit_price_paise > 0)
    );
    CREATE INDEX IF NOT EXISTS idx_requisition_lines_req ON requisition_lines(requisition_id);
    """)


def validate_requisition_rows(
    conn: sqlite3.Connection, expected_count: int | None = None
) -> dict[str, int]:
    """Validate stored requisitions, line references, dates, units, and amounts."""
    req_count = conn.execute("SELECT COUNT(*) FROM requisitions").fetchone()[0]
    line_count = conn.execute("SELECT COUNT(*) FROM requisition_lines").fetchone()[0]
    if req_count == 0 or line_count < req_count:
        raise ValueError("Expected requisitions with at least one line per requisition")
    if expected_count is not None and req_count != expected_count:
        raise ValueError(f"Expected {expected_count} requisitions, found {req_count}")
    missing_lines = conn.execute("""
        SELECT r.requisition_id FROM requisitions r
        LEFT JOIN requisition_lines l ON l.requisition_id = r.requisition_id
        GROUP BY r.requisition_id HAVING COUNT(l.line_id) = 0
    """).fetchall()
    if missing_lines:
        raise ValueError(f"Requisitions without lines: {missing_lines}")
    bad_dates = conn.execute(
        "SELECT requisition_id FROM requisitions WHERE required_by < created_at"
    ).fetchall()
    if bad_dates:
        raise ValueError(f"Required-by date precedes creation: {bad_dates}")
    bad_units = conn.execute("""
        SELECT l.line_id FROM requisition_lines l JOIN products p ON p.sku = l.sku
        WHERE l.unit != p.unit OR l.estimated_unit_price_paise <= 0 OR l.quantity <= 0
    """).fetchall()
    if bad_units:
        raise ValueError(f"Invalid unit, price, or quantity in lines: {bad_units}")
    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_errors:
        raise ValueError(f"Foreign key validation failed: {fk_errors}")
    return {"requisitions": req_count, "requisition_lines": line_count}


def generate(database: Path, count: int = DEFAULT_COUNT, seed: int = SEED,
             force: bool = False) -> dict[str, int]:
    """Insert deterministic requisitions; fail rather than replace records silently."""
    database.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(database)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        has_rows = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='requisitions')"
        ).fetchone()[0]
        if has_rows and not force:
            raise FileExistsError("Requisition table already exists; use --force to regenerate its rows.")
        if has_rows and force:
            conn.execute("DROP TABLE IF EXISTS requisition_lines")
            conn.execute("DROP TABLE IF EXISTS requisitions")
        create_schema(conn)
        products = [dict(zip(("sku", "category", "name", "specification", "unit",
                              "baseline_unit_price_paise", "currency", "active"), row))
                    for row in conn.execute("""
                        SELECT sku, category, name, specification_json, unit,
                               baseline_unit_price_paise, currency, active FROM products
                    """)]
        for product in products:
            product["specification"] = json.loads(product["specification"])
        requisitions, lines = build_requisitions(products, count, seed)
        conn.executemany("INSERT INTO requisitions VALUES (?, ?, ?, ?, ?, ?, ?)", [
            (r["requisition_id"], r["created_at"], r["requester_department"], r["cost_center"],
             r["required_by"], r["status"], r["synthetic_seed"]) for r in requisitions
        ])
        conn.executemany("INSERT INTO requisition_lines VALUES (?, ?, ?, ?, ?, ?, ?)", [
            (line["line_id"], line["requisition_id"], line["sku"], line["quantity"],
             line["required_spec_json"], line["unit"], line["estimated_unit_price_paise"])
            for line in lines
        ])
        conn.commit()
        counts = validate_requisition_rows(conn, count)
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("data/generated/procureai_master.sqlite"))
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--force", action="store_true", help="replace requisition tables and rows")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        counts = generate(args.database, args.count, args.seed, args.force)
        print("Synthetic requisition generation succeeded.")
        print(f"Seed: {args.seed}; date range: {DATE_START} through {DATE_END}")
        for name, value in counts.items():
            print(f"{name}: {value}")
        return 0
    except Exception as exc:
        LOG.error("Requisition generation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
