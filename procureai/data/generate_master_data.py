"""Generate deterministic fictional ProcureAI master data.

This milestone creates products, suppliers, supplier-category eligibility, and
fictional policy rules. It uses only the Python standard library. Currency
values are integer minor units (paise for INR); prices are simulation inputs,
not representations of actual market prices.

Run from the repository root:
    python -m procureai.data.generate_master_data
    python -m procureai.data.generate_master_data --output-dir data/generated --force
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SEED = 20261127
SUPPORTED_CURRENCIES = ("INR",)
SCHEMA_VERSION = "1.0"
LOG = logging.getLogger("procureai.master_data")


@dataclass(frozen=True)
class Product:
    sku: str
    category: str
    name: str
    specification: dict[str, Any]
    unit: str
    baseline_unit_price_paise: int
    currency: str = "INR"
    active: bool = True


@dataclass(frozen=True)
class Supplier:
    supplier_id: str
    name: str
    location: str
    payment_terms_days: int
    active: bool
    profile: dict[str, Any]


@dataclass(frozen=True)
class Eligibility:
    supplier_id: str
    category: str
    approved: bool
    default_lead_days: int


@dataclass(frozen=True)
class PolicyRule:
    rule_id: str
    rule_type: str
    condition: dict[str, Any]
    threshold: dict[str, Any]
    action: dict[str, Any]
    description: str
    effective_from: str = "2026-01-01"


PRODUCTS = (
    Product("HW-LAP-001", "IT hardware", "Developer laptop",
            {"screen_inches": 14, "ram_gb": 16, "storage_gb": 512,
             "storage_type": "SSD", "warranty_years": 3}, "each", 12500000),
    Product("HW-MON-001", "IT hardware", "QHD monitor",
            {"screen_inches": 27, "resolution": "QHD", "panel": "IPS",
             "stand": "height-adjustable"}, "each", 2200000),
    Product("HW-DOCK-001", "IT hardware", "USB-C dock",
            {"power_delivery_w": 90, "dual_display": True}, "each", 1450000),
    Product("HW-SSD-001", "IT hardware", "External SSD",
            {"capacity_tb": 1, "interface": "USB 3.2", "encryption": "hardware"},
            "each", 850000),
    Product("SW-ID-001", "Software", "Identity subscription",
            {"tier": "Business", "billing_unit": "named user", "term_months": 12},
            "seat-year", 720000),
    Product("SW-SEC-001", "Software", "Endpoint security subscription",
            {"plan": "Managed endpoint", "billing_unit": "device", "term_months": 12},
            "device-year", 540000),
    Product("OF-PAP-001", "Office supplies", "Copier paper",
            {"size": "A4", "gsm": 80, "sheets_per_pack": 500}, "ream", 45000),
    Product("SV-IMPL-001", "Professional services", "Cloud migration support",
            {"seniority": "Senior engineer", "delivery": "remote"}, "engineer-day", 950000),
)

SUPPLIERS = (
    Supplier("SUP-001", "Bengaluru ByteWorks", "Bengaluru, Karnataka", 30, True,
             {"specialty": "local hardware reseller", "price_position": "mid-range"}),
    Supplier("SUP-002", "Deccan Digital Systems", "Hyderabad, Telangana", 45, True,
             {"specialty": "regional IT distributor", "price_position": "mid-range"}),
    Supplier("SUP-003", "Orion Office Technologies", "Pune, Maharashtra", 30, True,
             {"specialty": "peripherals specialist", "price_position": "mid-range"}),
    Supplier("SUP-004", "Nimbus Cloud Partners", "Bengaluru, Karnataka", 30, True,
             {"specialty": "software reseller", "price_position": "mid-range"}),
    Supplier("SUP-005", "SecureSphere India", "Chennai, Tamil Nadu", 45, True,
             {"specialty": "security subscriptions", "price_position": "premium"}),
    Supplier("SUP-006", "PaperTrail Business Supplies", "Bengaluru, Karnataka", 15, True,
             {"specialty": "local office supplier", "price_position": "value"}),
    Supplier("SUP-007", "GreenLeaf Office Mart", "Mysuru, Karnataka", 30, True,
             {"specialty": "sustainability-focused office supplier", "price_position": "mid-range"}),
    Supplier("SUP-008", "Vertex Migration Services", "Bengaluru, Karnataka", 30, True,
             {"specialty": "cloud migration services", "price_position": "premium"}),
    Supplier("SUP-009", "BluePeak Consulting", "Hyderabad, Telangana", 45, True,
             {"specialty": "cloud implementation services", "price_position": "mid-range"}),
    Supplier("SUP-010", "National Tech Distribution", "Mumbai, Maharashtra", 60, True,
             {"specialty": "national IT distributor", "price_position": "value"}),
)

_HARDWARE = "IT hardware"
ELIGIBILITY = (
    Eligibility("SUP-001", _HARDWARE, True, 7),
    Eligibility("SUP-002", _HARDWARE, True, 10),
    Eligibility("SUP-003", _HARDWARE, True, 8),
    Eligibility("SUP-004", "Software", True, 5),
    Eligibility("SUP-005", "Software", True, 6),
    Eligibility("SUP-006", "Office supplies", True, 4),
    Eligibility("SUP-007", "Office supplies", True, 5),
    Eligibility("SUP-008", "Professional services", True, 14),
    Eligibility("SUP-009", "Professional services", True, 12),
    Eligibility("SUP-010", _HARDWARE, True, 14),
)

POLICY_RULES = (
    PolicyRule("POL-APPROVAL-001", "approval_thresholds",
               {"field": "pretax_requisition_total_paise", "operator": "in_band"},
               {"currency": "INR", "bands": [{"max_paise": 5000000},
                          {"max_paise": 25000000}, {"max_paise": None}]},
               {"bands": [["department_manager"],
                          ["department_manager", "procurement"],
                          ["department_manager", "procurement", "finance"]]},
               "Approval bands apply to the pre-tax requisition total."),
    PolicyRule("POL-QUOTES-001", "competitive_quotes",
               {"field": "pretax_requisition_total_paise", "operator": "in_band"},
               {"currency": "INR", "bands": [{"max_paise": 2500000, "minimum_quotes": 1},
                          {"max_paise": 10000000, "minimum_quotes": 2},
                          {"max_paise": None, "minimum_quotes": 3}]},
               {"comparable_quote_count": "at_least_minimum_quotes",
                "insufficient_quotes": "document_exception_and_require_human_review"},
               "Count only valid, comparable supplier quotes; otherwise require a documented exception and human review."),
    PolicyRule("POL-SUPPLIER-001", "supplier_eligibility",
               {"fields": ["supplier.active", "supplier_category.approved",
                           "quote.expired", "quote.specification_match", "quote.price_clear"]},
               {"supplier.active": True, "supplier_category.approved": True,
                "quote.expired": False, "quote.specification_match": True,
                "quote.price_clear": True},
               {"ineligible": "exclude_from_automated_comparison",
                "ambiguous_quote": "require_human_review"},
               "Supplier and quote eligibility are deterministic checks."),
    PolicyRule("POL-DELIVERY-001", "delivery_constraint",
               {"field": "estimated_delivery_date", "operator": "on_or_before"},
               {"compare_to": "requisition.required_by", "weekends_and_holidays_modeled": False},
               {"late_quote": "mark_non_compliant_for_request"},
               "A quote whose delivery estimate misses the requested date is non-compliant for that request."),
    PolicyRule("POL-CURRENCY-001", "currency_support",
               {"field": "quote.currency", "operator": "not_in"},
               {"supported_currencies": list(SUPPORTED_CURRENCIES), "comparison_currency": "INR"},
               {"unsupported": "reject_automated_comparison_and_require_human_review",
                "conversion": "never_implicit"},
               "Do not silently convert unsupported currencies; retain source currency and require review."),
    PolicyRule("POL-HUMAN-001", "human_control",
               {"conditions": ["ambiguous_extraction", "policy_exception", "final_supplier_selection"]},
               {"review_required": True},
               {"require_human_review": True, "automatic_ordering": False,
                "automatic_payment": False},
               "The system may recommend but cannot authorize, order, or pay."),
    PolicyRule("POL-TAX-001", "financial_calculation",
               {"operation": "calculate_line_and_order_totals"},
               {"prices_exclusive_of_tax": True, "tax_stored_separately": True,
                "money_storage": "integer_minor_units", "currency": "INR"},
               {"line_subtotal": "quantity_times_unit_price", "use_binary_float": False},
               "Use deterministic integer arithmetic for financial totals."),
)


class UnsupportedCurrencyError(ValueError):
    """Raised when a value uses a currency unsupported for automated comparison."""


def validate_currency(code: str) -> str:
    """Return a normalized supported ISO-style code or fail explicitly."""
    normalized = code.strip().upper() if isinstance(code, str) else ""
    if not re.fullmatch(r"[A-Z]{3}", normalized):
        raise ValueError(f"Invalid currency code: {code!r}")
    if normalized not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrencyError(
            f"Currency {normalized} is unsupported for automated comparison; "
            "retain the source amount and require human review."
        )
    return normalized


def validate_master_data() -> None:
    """Check uniqueness, references, ranges, categories, and currency assumptions."""
    if len({p.sku for p in PRODUCTS}) != len(PRODUCTS):
        raise ValueError("Duplicate product SKU")
    if len({s.supplier_id for s in SUPPLIERS}) != len(SUPPLIERS):
        raise ValueError("Duplicate supplier ID")
    if len({r.rule_id for r in POLICY_RULES}) != len(POLICY_RULES):
        raise ValueError("Duplicate policy rule ID")
    supplier_ids = {s.supplier_id for s in SUPPLIERS}
    categories = {p.category for p in PRODUCTS}
    for product in PRODUCTS:
        validate_currency(product.currency)
        if product.baseline_unit_price_paise <= 0:
            raise ValueError(f"Non-positive baseline price for {product.sku}")
    for supplier in SUPPLIERS:
        if supplier.payment_terms_days < 0:
            raise ValueError(f"Negative payment terms for {supplier.supplier_id}")
    seen: set[tuple[str, str]] = set()
    for row in ELIGIBILITY:
        if row.supplier_id not in supplier_ids or row.category not in categories:
            raise ValueError(f"Invalid eligibility reference: {row}")
        if row.default_lead_days <= 0:
            raise ValueError(f"Invalid lead time for {row.supplier_id}/{row.category}")
        key = (row.supplier_id, row.category)
        if key in seen:
            raise ValueError(f"Duplicate supplier/category eligibility: {key}")
        seen.add(key)
    for category in categories:
        if not any(row.category == category and row.approved for row in ELIGIBILITY):
            raise ValueError(f"No approved supplier for category {category}")


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    PRAGMA foreign_keys = ON;
    CREATE TABLE products (
        sku TEXT PRIMARY KEY, category TEXT NOT NULL, name TEXT NOT NULL,
        specification_json TEXT NOT NULL, unit TEXT NOT NULL,
        baseline_unit_price_paise INTEGER NOT NULL CHECK (baseline_unit_price_paise > 0),
        currency TEXT NOT NULL CHECK (length(currency) = 3), active INTEGER NOT NULL
    );
    CREATE TABLE suppliers (
        supplier_id TEXT PRIMARY KEY, name TEXT NOT NULL, location TEXT NOT NULL,
        payment_terms_days INTEGER NOT NULL CHECK (payment_terms_days >= 0),
        active INTEGER NOT NULL, profile_json TEXT NOT NULL
    );
    CREATE TABLE supplier_categories (
        supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
        category TEXT NOT NULL, approved INTEGER NOT NULL,
        default_lead_days INTEGER NOT NULL CHECK (default_lead_days > 0),
        PRIMARY KEY (supplier_id, category)
    );
    CREATE TABLE policy_rules (
        rule_id TEXT PRIMARY KEY, rule_type TEXT NOT NULL,
        condition_json TEXT NOT NULL, threshold_json TEXT NOT NULL,
        action_json TEXT NOT NULL, description TEXT NOT NULL,
        effective_from TEXT NOT NULL
    );
    CREATE TABLE generation_metadata (
        key TEXT PRIMARY KEY, value TEXT NOT NULL
    );
    """)


def generate(output_dir: Path, force: bool = False) -> dict[str, Path]:
    """Validate and write the SQLite master database and JSON snapshot."""
    validate_master_data()
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "procureai_master.sqlite"
    json_path = output_dir / "master_data.json"
    existing = [p for p in (db_path, json_path) if p.exists()]
    if existing and not force:
        raise FileExistsError(
            "Refusing to overwrite existing output(s): "
            + ", ".join(str(p) for p in existing)
            + ". Re-run with --force to replace them."
        )
    if force:
        for path in existing:
            path.unlink()

    payload = {
        "metadata": {"schema_version": SCHEMA_VERSION, "seed": SEED,
                     "synthetic": True, "currency_policy": {
                         "supported": list(SUPPORTED_CURRENCIES),
                         "unsupported_action": "human_review"}},
        "products": [asdict(x) for x in PRODUCTS],
        "suppliers": [asdict(x) for x in SUPPLIERS],
        "supplier_categories": [asdict(x) for x in ELIGIBILITY],
        "policy_rules": [asdict(x) for x in POLICY_RULES],
    }
    try:
        with sqlite3.connect(db_path) as conn:
            _create_schema(conn)
            conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                (p.sku, p.category, p.name, json.dumps(p.specification, sort_keys=True),
                 p.unit, p.baseline_unit_price_paise, p.currency, int(p.active)) for p in PRODUCTS
            ])
            conn.executemany("INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?)", [
                (s.supplier_id, s.name, s.location, s.payment_terms_days,
                 int(s.active), json.dumps(s.profile, sort_keys=True)) for s in SUPPLIERS
            ])
            conn.executemany("INSERT INTO supplier_categories VALUES (?, ?, ?, ?)", [
                (e.supplier_id, e.category, int(e.approved), e.default_lead_days) for e in ELIGIBILITY
            ])
            conn.executemany("INSERT INTO policy_rules VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (r.rule_id, r.rule_type, json.dumps(r.condition, sort_keys=True),
                 json.dumps(r.threshold, sort_keys=True), json.dumps(r.action, sort_keys=True),
                 r.description, r.effective_from) for r in POLICY_RULES
            ])
            metadata = {"schema_version": SCHEMA_VERSION, "seed": str(SEED),
                        "synthetic": "true", "supported_currencies": ",".join(SUPPORTED_CURRENCIES)}
            conn.executemany("INSERT INTO generation_metadata VALUES (?, ?)", metadata.items())
            conn.commit()
            counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                      for table in ("products", "suppliers", "supplier_categories", "policy_rules")}
            fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise ValueError(f"SQLite foreign key validation failed: {fk_errors}")
        # sqlite3's connection context manager commits but does not close it.
        conn.close()
        json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except Exception:
        for path in (db_path, json_path):
            if path.exists():
                path.unlink()
        raise
    LOG.info("Generated fictional master data: %s", counts)
    return {"sqlite": db_path, "json": json_path}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("data/generated"),
                        help="directory for generated database and JSON")
    parser.add_argument("--force", action="store_true", help="replace existing generated outputs")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        paths = generate(args.output_dir, args.force)
        with sqlite3.connect(paths["sqlite"]) as conn:
            counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("products", "suppliers", "supplier_categories", "policy_rules")}
        print("Master data generation succeeded (synthetic fictional data).")
        print(f"Seed: {SEED}; supported automated-comparison currency: {', '.join(SUPPORTED_CURRENCIES)}")
        for name, count in counts.items():
            print(f"{name}: {count}")
        print(f"SQLite: {paths['sqlite']}")
        print(f"JSON:   {paths['json']}")
        return 0
    except Exception as exc:
        LOG.error("Master data generation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

