"""Generate synthetic historical supplier quotations for stored requisitions.

Quotes are generated only for active suppliers approved for each requested
product category. Each quote line exactly matches the requested SKU, canonical
specification, unit, currency, and applicable subscription term. If eligible
supplier coverage is below the policy quote count, the generator emits quotes
only from eligible suppliers and records an open human-review exception.

Run from the repository root:
    python -m procureai.data.generate_quotations
    python -m procureai.data.generate_quotations --force

No purchase orders, receipts, invoices, or quotation documents are created here.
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

from .generate_master_data import SEED, SUPPORTED_CURRENCIES

LOG = logging.getLogger("procureai.quotations")
SYNTHETIC_GST_RATE_BPS = 1800  # Fictional 18% simulation rate, not tax guidance.
SHIPPING_PAISE_BY_CATEGORY = {
    "IT hardware": 25000,
    "Office supplies": 10000,
    "Software": 0,
    "Professional services": 0,
}


def required_quote_count(total_paise: int, policy: dict[str, Any]) -> int:
    """Apply the structured pre-tax requisition amount bands from SQLite policy."""
    if total_paise < 0:
        raise ValueError("Requisition total cannot be negative")
    bands = policy["threshold"]["bands"]
    for band in bands:
        maximum = band["max_paise"]
        if maximum is None or total_paise <= maximum:
            return int(band["minimum_quotes"])
    raise ValueError("Quote-count policy has no open-ended final band")


def select_quote_suppliers(
    eligible_supplier_ids: Sequence[str], required_count: int, rng: random.Random
) -> tuple[list[str], bool]:
    """Select only eligible suppliers and signal if policy competition is unmet."""
    eligible = sorted(set(eligible_supplier_ids))
    if required_count <= 0:
        raise ValueError("required_count must be positive")
    count = min(len(eligible), required_count)
    chosen = sorted(rng.sample(eligible, count)) if count else []
    return chosen, len(eligible) < required_count


def service_term(specification: dict[str, Any]) -> int | None:
    """Return an explicit subscription term where the catalog defines one."""
    value = specification.get("term_months")
    return int(value) if value is not None else None


def quote_line_is_comparable(request: dict[str, Any], quote_line: dict[str, Any]) -> bool:
    """Strict comparison gate; no cross-SKU/spec/unit/currency/term comparison."""
    return (
        request["sku"] == quote_line["sku"]
        and request["specification"] == quote_line["specification"]
        and request["unit"] == quote_line["unit"]
        and request["currency"] == quote_line["currency"]
        and service_term(request["specification"]) == quote_line["service_term_months"]
    )


def quotation_is_usable_for_comparison(
    request: dict[str, Any], quote_line: dict[str, Any], quote: dict[str, Any],
    comparison_date: str,
) -> bool:
    """Exclude expired, unsupported-currency, ineligible, or mismatched quotes."""
    return (
        quote["valid_until"] >= comparison_date
        and quote["currency"] in SUPPORTED_CURRENCIES
        and quote["supplier_eligible"] is True
        and quote_line["currency"] == quote["currency"]
        and quote_line_is_comparable(request, quote_line)
    )


def create_schema(conn: sqlite3.Connection) -> None:
    """Add quote and policy-exception tables to the existing SQLite database."""
    conn.executescript("""
    PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS quotes (
        quote_id TEXT PRIMARY KEY,
        requisition_id TEXT NOT NULL REFERENCES requisitions(requisition_id),
        supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
        quote_date TEXT NOT NULL,
        valid_until TEXT NOT NULL,
        comparison_date TEXT NOT NULL,
        currency TEXT NOT NULL CHECK (length(currency) = 3),
        payment_terms_days INTEGER NOT NULL CHECK (payment_terms_days >= 0),
        status TEXT NOT NULL CHECK (status = 'received'),
        synthetic_seed INTEGER NOT NULL,
        UNIQUE (requisition_id, supplier_id)
    );
    CREATE TABLE IF NOT EXISTS quote_lines (
        quote_line_id TEXT PRIMARY KEY,
        quote_id TEXT NOT NULL REFERENCES quotes(quote_id),
        requisition_line_id TEXT NOT NULL REFERENCES requisition_lines(line_id),
        sku TEXT NOT NULL REFERENCES products(sku),
        quoted_spec_json TEXT NOT NULL,
        unit TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        currency TEXT NOT NULL CHECK (length(currency) = 3),
        service_term_months INTEGER,
        unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise > 0),
        discount_paise INTEGER NOT NULL CHECK (discount_paise >= 0),
        shipping_paise INTEGER NOT NULL CHECK (shipping_paise >= 0),
        tax_rate_basis_points INTEGER NOT NULL CHECK (tax_rate_basis_points >= 0),
        tax_amount_paise INTEGER NOT NULL CHECK (tax_amount_paise >= 0),
        line_total_paise INTEGER NOT NULL CHECK (line_total_paise >= 0),
        lead_days INTEGER NOT NULL CHECK (lead_days > 0),
        warranty_months INTEGER,
        UNIQUE (quote_id, requisition_line_id)
    );
    CREATE TABLE IF NOT EXISTS policy_exceptions (
        exception_id TEXT PRIMARY KEY,
        requisition_id TEXT NOT NULL REFERENCES requisitions(requisition_id),
        requisition_line_id TEXT NOT NULL REFERENCES requisition_lines(line_id),
        rule_id TEXT NOT NULL REFERENCES policy_rules(rule_id),
        exception_type TEXT NOT NULL,
        required_quote_count INTEGER NOT NULL,
        eligible_supplier_count INTEGER NOT NULL,
        eligible_supplier_ids_json TEXT NOT NULL,
        available_quote_count INTEGER NOT NULL,
        reason TEXT NOT NULL,
        human_review_required INTEGER NOT NULL CHECK (human_review_required = 1),
        status TEXT NOT NULL CHECK (status = 'open'),
        UNIQUE (requisition_line_id, rule_id)
    );
    CREATE INDEX IF NOT EXISTS idx_quotes_req ON quotes(requisition_id);
    CREATE INDEX IF NOT EXISTS idx_quote_lines_req_line ON quote_lines(requisition_line_id);
    """)


def _load_policy(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        "SELECT condition_json, threshold_json, action_json FROM policy_rules "
        "WHERE rule_id = ? AND rule_type = ?",
        ("POL-QUOTES-001", "competitive_quotes"),
    ).fetchone()
    if not row:
        raise ValueError("Missing POL-QUOTES-001 competitive quote policy")
    policy = {"condition": json.loads(row[0]), "threshold": json.loads(row[1]),
              "action": json.loads(row[2])}
    if policy["condition"].get("field") != "pretax_requisition_total_paise":
        raise ValueError("Unsupported quote policy condition")
    if policy["action"].get("insufficient_quotes") != "document_exception_and_require_human_review":
        raise ValueError("Quote policy does not define the expected insufficient-competition action")
    return policy


def _price_for_supplier(base_paise: int, position: str, rng: random.Random) -> int:
    position_factor = {"value": 9500, "mid-range": 10000, "premium": 10500}[position]
    quote_factor = rng.randint(9700, 10300)
    return max(1, (base_paise * position_factor * quote_factor + 50_000_000) // 100_000_000)


def _quote_line_amounts(quantity: int, unit_price: int, category: str) -> dict[str, int]:
    """Quote prices exclude GST; GST applies to merchandise net of discount.

    The synthetic simulation treats shipping as non-taxable and adds it after
    GST. This is a project assumption only, not a statement of tax rules.
    """
    subtotal = quantity * unit_price
    discount = subtotal * 100 // 10000  # 1% fictional line discount.
    taxable = subtotal - discount
    tax = (taxable * SYNTHETIC_GST_RATE_BPS + 5000) // 10000
    shipping = SHIPPING_PAISE_BY_CATEGORY.get(category, 0)
    return {"discount": discount, "shipping": shipping, "tax": tax,
            "line_total": taxable + tax + shipping}


def validate_quote_rows(conn: sqlite3.Connection) -> dict[str, int]:
    """Validate quote amounts, eligibility, comparability, policy counts, and exceptions."""
    policy = _load_policy(conn)
    req_totals = dict(conn.execute("""
        SELECT r.requisition_id, SUM(rl.quantity * rl.estimated_unit_price_paise)
        FROM requisitions r JOIN requisition_lines rl USING (requisition_id)
        GROUP BY r.requisition_id
    """))
    requested_lines = conn.execute("""
        SELECT rl.line_id, rl.requisition_id, rl.sku, rl.quantity, rl.unit,
               rl.required_spec_json, p.category, p.currency, p.specification_json,
               p.baseline_unit_price_paise
        FROM requisition_lines rl JOIN products p USING (sku)
    """).fetchall()
    req_by_line = {row[0]: {"requisition_line_id": row[0], "requisition_id": row[1],
                            "sku": row[2], "quantity": row[3], "unit": row[4],
                            "specification": json.loads(row[5]), "category": row[6],
                            "currency": row[7], "baseline": row[9]}
                   for row in requested_lines}

    line_counts: dict[str, int] = {}
    exception_rows = {row[2]: row for row in conn.execute(
        "SELECT exception_id, requisition_id, requisition_line_id, rule_id, exception_type, "
        "required_quote_count, eligible_supplier_count, eligible_supplier_ids_json, "
        "available_quote_count, reason, human_review_required, status FROM policy_exceptions"
    )}
    for req_id, max_quote_date, comparison_dates in conn.execute("""
        SELECT requisition_id, MAX(quote_date), COUNT(DISTINCT comparison_date)
        FROM quotes GROUP BY requisition_id
    """):
        recorded_comparison_date = conn.execute(
            "SELECT comparison_date FROM quotes WHERE requisition_id = ? LIMIT 1", (req_id,)
        ).fetchone()[0]
        if comparison_dates != 1 or recorded_comparison_date != max_quote_date:
            raise ValueError(f"Invalid quote comparison date for {req_id}")
    quote_lines = conn.execute("""
        SELECT ql.quote_line_id, ql.quote_id, q.requisition_id, q.supplier_id,
               ql.requisition_line_id, ql.sku, ql.quoted_spec_json, ql.unit,
               ql.quantity, ql.currency, ql.service_term_months, ql.unit_price_paise,
               ql.discount_paise, ql.shipping_paise, ql.tax_rate_basis_points,
               ql.tax_amount_paise, ql.line_total_paise, ql.lead_days,
               p.category, p.baseline_unit_price_paise, p.specification_json,
               q.currency AS quote_currency, q.quote_date, q.valid_until,
               q.comparison_date, ql.warranty_months, q.payment_terms_days,
               s.active AS supplier_active, sc.approved AS category_approved
        FROM quote_lines ql JOIN quotes q USING (quote_id)
        JOIN products p USING (sku) JOIN suppliers s USING (supplier_id)
        LEFT JOIN supplier_categories sc ON sc.supplier_id = q.supplier_id AND sc.category = p.category
    """).fetchall()
    for row in quote_lines:
        (line_id, quote_id, req_id, supplier_id, req_line_id, sku, spec_json, unit,
         quantity, currency, term, unit_price, discount, shipping, tax_bps, tax,
         line_total, lead, category, _, _, quote_currency, quote_date, valid_until,
         comparison_date, warranty_months, payment_terms_days, supplier_active,
         category_approved) = row
        requested = req_by_line[req_line_id]
        quoted = {"sku": sku, "specification": json.loads(spec_json), "unit": unit,
                  "currency": currency, "service_term_months": term}
        if quantity != requested["quantity"] or req_id != requested["requisition_id"]:
            raise ValueError(f"Quote line does not match requested quantity/requisition: {line_id}")
        if quote_date > comparison_date or valid_until < quote_date:
            raise ValueError(f"Invalid quotation validity dates on {line_id}")
        if tax_bps != SYNTHETIC_GST_RATE_BPS:
            raise ValueError(f"Inconsistent synthetic GST rate on {line_id}")
        if discount > quantity * unit_price or tax != (
            (quantity * unit_price - discount) * tax_bps + 5000
        ) // 10000:
            raise ValueError(f"Invalid discount/tax arithmetic on {line_id}")
        if line_total != quantity * unit_price - discount + tax + shipping:
            raise ValueError(f"Invalid quote line total on {line_id}")
        quote_metadata = {"valid_until": valid_until, "currency": quote_currency,
                          "supplier_eligible": bool(supplier_active and category_approved)}
        if quotation_is_usable_for_comparison(requested, quoted, quote_metadata, comparison_date):
            line_counts[req_line_id] = line_counts.get(req_line_id, 0) + 1

    for req_line_id, requested in req_by_line.items():
        required = required_quote_count(req_totals[requested["requisition_id"]], policy)
        eligible_count = conn.execute("""
            SELECT COUNT(*) FROM supplier_categories sc JOIN suppliers s USING (supplier_id)
            WHERE sc.category = ? AND sc.approved = 1 AND s.active = 1
        """, (requested["category"],)).fetchone()[0]
        eligible_ids = [row[0] for row in conn.execute("""
            SELECT sc.supplier_id FROM supplier_categories sc JOIN suppliers s USING (supplier_id)
            WHERE sc.category = ? AND sc.approved = 1 AND s.active = 1 ORDER BY sc.supplier_id
        """, (requested["category"],))]
        actual = line_counts.get(req_line_id, 0)
        if actual != min(required, eligible_count):
            raise ValueError(f"Expected {min(required, eligible_count)} quote lines for {req_line_id}; got {actual}")
        exception = exception_rows.get(req_line_id)
        if eligible_count < required:
            if not exception:
                raise ValueError(f"Missing policy exception for {req_line_id}")
            (exception_id, exception_req_id, exception_line_id, rule_id, exception_type,
             exception_required, exception_eligible_count, exception_supplier_ids,
             exception_available, reason, review_required, status) = exception
            expected_fields = (requested["requisition_id"], req_line_id, "POL-QUOTES-001",
                               "insufficient_eligible_supplier_competition", required,
                               eligible_count, json.dumps(eligible_ids), actual)
            observed_fields = (exception_req_id, exception_line_id, rule_id, exception_type,
                               exception_required, exception_eligible_count,
                               exception_supplier_ids, exception_available)
            if observed_fields != expected_fields or not exception_id:
                raise ValueError(f"Incorrect policy exception values for {req_line_id}: {exception}")
            if not reason or review_required != 1 or status != "open":
                raise ValueError(f"Policy exception lacks required review information: {req_line_id}")
        elif exception:
            raise ValueError(f"Unexpected policy exception for {req_line_id}")

    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_errors:
        raise ValueError(f"Foreign key validation failed: {fk_errors}")
    return {"quotes": conn.execute("SELECT COUNT(*) FROM quotes").fetchone()[0],
            "quote_lines": len(quote_lines), "policy_exceptions": len(exception_rows)}


def generate(database: Path, seed: int = SEED, force: bool = False) -> dict[str, int]:
    """Generate quote rows and review exceptions without downstream records."""
    conn = sqlite3.connect(database)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        exists = conn.execute("""
            SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='quotes')
        """).fetchone()[0]
        if exists and not force:
            raise FileExistsError("Quote table already exists; use --force to regenerate quote rows.")
        if exists and force:
            for table in ("policy_exceptions", "quote_lines", "quotes"):
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        create_schema(conn)
        policy = _load_policy(conn)
        rng = random.Random(seed)
        requisitions = conn.execute("""
            SELECT requisition_id, created_at FROM requisitions ORDER BY requisition_id
        """).fetchall()
        if not requisitions:
            raise ValueError("No requisitions found; generate and review requisitions first")
        req_totals = dict(conn.execute("""
            SELECT requisition_id, SUM(quantity * estimated_unit_price_paise)
            FROM requisition_lines GROUP BY requisition_id
        """))
        suppliers = {row[0]: {"name": row[1], "payment_terms_days": row[2],
                              "profile": json.loads(row[3])}
                     for row in conn.execute(
                         "SELECT supplier_id, name, payment_terms_days, profile_json FROM suppliers WHERE active = 1"
                     )}
        product_info = {row[0]: {"category": row[1], "specification": json.loads(row[2]),
                                 "unit": row[3], "currency": row[4], "base_paise": row[5],
                                 "warranty_months": 36 if row[1] == "IT hardware" else None}
                        for row in conn.execute("""
                            SELECT sku, category, specification_json, unit, currency,
                                   baseline_unit_price_paise FROM products
                        """)}
        req_lines: dict[str, list[dict[str, Any]]] = {}
        for row in conn.execute("""
            SELECT line_id, requisition_id, sku, quantity, required_spec_json, unit,
                   estimated_unit_price_paise FROM requisition_lines
            ORDER BY requisition_id, line_id
        """):
            req_lines.setdefault(row[1], []).append({
                "line_id": row[0], "requisition_id": row[1], "sku": row[2],
                "quantity": row[3], "specification": json.loads(row[4]), "unit": row[5],
                "estimated_unit_price_paise": row[6],
            })

        quote_rows: dict[str, tuple[Any, ...]] = {}
        quote_line_rows: list[tuple[Any, ...]] = []
        exception_rows: list[tuple[Any, ...]] = []
        for req_id, created_at in requisitions:
            total = req_totals[req_id]
            required_count = required_quote_count(total, policy)
            category_lines: dict[str, list[dict[str, Any]]] = {}
            for line in req_lines[req_id]:
                category = product_info[line["sku"]]["category"]
                category_lines.setdefault(category, []).append(line)

            chosen_by_category: dict[str, list[str]] = {}
            for category, lines in category_lines.items():
                eligible_ids = [row[0] for row in conn.execute("""
                    SELECT sc.supplier_id FROM supplier_categories sc
                    JOIN suppliers s USING (supplier_id)
                    WHERE sc.category = ? AND sc.approved = 1 AND s.active = 1
                    ORDER BY sc.supplier_id
                """, (category,))]
                chosen, shortage = select_quote_suppliers(eligible_ids, required_count, rng)
                chosen_by_category[category] = chosen
                for line in lines:
                    if shortage:
                        exception_id = f"EXC-{line['line_id']}-POL-QUOTES-001"
                        exception_rows.append((
                            exception_id, req_id, line["line_id"], "POL-QUOTES-001",
                            "insufficient_eligible_supplier_competition", required_count,
                            len(eligible_ids), json.dumps(eligible_ids), len(chosen),
                            f"Policy requires {required_count} comparable quotes; only "
                            f"{len(eligible_ids)} active approved suppliers cover {category}.",
                            1, "open",
                        ))

            # A supplier submits one requisition-level quote covering only the lines
            # for which it is explicitly eligible.
            supplier_lines: dict[str, list[dict[str, Any]]] = {}
            for category, lines in category_lines.items():
                for supplier_id in chosen_by_category[category]:
                    supplier_lines.setdefault(supplier_id, []).extend(lines)
            quote_dates: dict[str, date] = {}
            for supplier_id in supplier_lines:
                quote_dates[supplier_id] = date.fromisoformat(created_at) + timedelta(days=rng.randint(1, 5))
            comparison_date = max(quote_dates.values()).isoformat()
            for supplier_id, lines in supplier_lines.items():
                quote_id = f"QTE-{req_id}-{supplier_id}"
                quote_date = quote_dates[supplier_id]
                quote_rows[quote_id] = (
                    quote_id, req_id, supplier_id, quote_date.isoformat(),
                    (quote_date + timedelta(days=30)).isoformat(), comparison_date, "INR",
                    suppliers[supplier_id]["payment_terms_days"], "received", seed,
                )
                for line_index, line in enumerate(sorted(lines, key=lambda item: item["line_id"]), 1):
                    product = product_info[line["sku"]]
                    # The quote must exactly mirror the requested product, scope, and unit.
                    if line["specification"] != product["specification"] or line["unit"] != product["unit"]:
                        raise ValueError(f"Requisition specification mismatch: {line['line_id']}")
                    currency = product["currency"].upper()
                    if currency not in SUPPORTED_CURRENCIES:
                        raise ValueError(f"Unsupported quote currency {currency} for {line['line_id']}")
                    profile = suppliers[supplier_id]["profile"]
                    price = _price_for_supplier(
                        product["base_paise"], profile["price_position"], rng
                    )
                    amounts = _quote_line_amounts(line["quantity"], price, product["category"])
                    eligible = conn.execute("""
                        SELECT 1 FROM supplier_categories
                        WHERE supplier_id = ? AND category = ? AND approved = 1
                    """, (supplier_id, product["category"])).fetchone()
                    if not eligible:
                        raise ValueError(f"Supplier {supplier_id} is ineligible for {product['category']}")
                    lead_days = conn.execute("""
                        SELECT default_lead_days FROM supplier_categories
                        WHERE supplier_id = ? AND category = ?
                    """, (supplier_id, product["category"])).fetchone()[0]
                    quote_line_id = f"QTL-{req_id}-{supplier_id}-{line_index:02d}"
                    quote_line_rows.append((
                        quote_line_id, quote_id, line["line_id"], line["sku"],
                        json.dumps(product["specification"], sort_keys=True), product["unit"],
                        line["quantity"], currency, service_term(product["specification"]),
                        price, amounts["discount"], amounts["shipping"],
                        SYNTHETIC_GST_RATE_BPS, amounts["tax"], amounts["line_total"],
                        lead_days, product["warranty_months"],
                    ))

        conn.executemany("INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", quote_rows.values())
        conn.executemany("INSERT INTO quote_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         quote_line_rows)
        conn.executemany("INSERT INTO policy_exceptions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         exception_rows)
        conn.commit()
        result = validate_quote_rows(conn)
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("data/generated/procureai_master.sqlite"))
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--force", action="store_true", help="replace quote and exception tables")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        counts = generate(args.database, args.seed, args.force)
        print("Synthetic quotation generation succeeded.")
        print(f"Seed: {args.seed}; GST assumption: {SYNTHETIC_GST_RATE_BPS / 100:.0f}% simulation rate; shipping excluded from GST base")
        for name, value in counts.items():
            print(f"{name}: {value}")
        print("No purchase orders, receipts, invoices, or quotation files were generated.")
        return 0
    except Exception as exc:
        LOG.error("Quotation generation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
