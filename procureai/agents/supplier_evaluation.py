"""Eligible supplier ranking using deterministic price/lead scoring and available history."""
from __future__ import annotations
import json, sqlite3
from datetime import date, timedelta

from procureai.data.generate_quotations import quotation_is_usable_for_comparison
from pathlib import Path


def eligible_quote_lines(db, requisition_id, lines):
    """Use the same comparison gate for price peers, coverage and policy counts."""
    by_id = {line["line_id"]: line for line in lines}
    rows = db.execute("""
        SELECT q.quote_id,q.supplier_id,q.valid_until,q.quote_date,q.currency AS quote_currency,
               q.comparison_date,l.*,p.currency AS catalog_currency,s.active AS supplier_active,
               sc.approved
        FROM quotes q JOIN quote_lines l USING(quote_id)
        JOIN products p ON p.sku=l.sku JOIN suppliers s ON s.supplier_id=q.supplier_id
        LEFT JOIN supplier_categories sc ON sc.supplier_id=q.supplier_id AND sc.category=p.category
        WHERE q.requisition_id=? ORDER BY l.quote_line_id
        """, (requisition_id,))
    for row in rows:
        line = by_id.get(row["requisition_line_id"])
        if (not line or row["quantity"] != line["quantity"] or row["unit_price_paise"] <= 0
                or row["quote_date"] > row["comparison_date"]
                or row["line_total_paise"] != row["quantity"] * row["unit_price_paise"]
                - row["discount_paise"] + row["tax_amount_paise"] + row["shipping_paise"]):
            continue
        try:
            required = {**dict(line), "specification": json.loads(line["required_spec_json"]),
                        "currency": row["catalog_currency"]}
            offered = {**dict(row), "specification": json.loads(row["quoted_spec_json"])}
            quote = {"currency": row["quote_currency"], "valid_until": row["valid_until"],
                     "supplier_eligible": bool(row["approved"] and row["supplier_active"])}
            if quotation_is_usable_for_comparison(required, offered, quote, row["comparison_date"]):
                yield row
        except (ValueError, TypeError, AttributeError):
            continue

class SupplierEvaluationAgent:
    name="supplier_evaluation"
    WEIGHTS={"price":0.40,"delivery":0.25,"quality":0.20,"reliability":0.15}
    def __init__(self,database:Path): self.database=Path(database)
    def execute(self,requisition_id:str):
        c=sqlite3.connect(f"file:{self.database.resolve().as_posix()}?mode=ro",uri=True); c.row_factory=sqlite3.Row
        try:
            req=c.execute("SELECT * FROM requisitions WHERE requisition_id=?",(requisition_id,)).fetchone()
            if not req: raise ValueError("Unknown requisition")
            lines=c.execute("SELECT * FROM requisition_lines WHERE requisition_id=?",(requisition_id,)).fetchall()
            candidates = {}
            prices_by_line = {}
            for row in eligible_quote_lines(c, requisition_id, lines):
                comparison_key = (row["requisition_line_id"], row["service_term_months"])
                prices_by_line.setdefault(comparison_key, []).append(row["line_total_paise"])
                candidate = candidates.setdefault(row["supplier_id"], [])
                candidate.append((row, comparison_key))
            supplier_names={r[0]:r[1] for r in c.execute("SELECT supplier_id,name FROM suppliers")}
            perf={r["supplier_id"]:r for r in c.execute("SELECT * FROM supplier_performance WHERE data_status='available'")}
            results = []
            for sid, matched in candidates.items():
                price_scores = []
                for row, key in matched:
                    peers = prices_by_line[key]
                    low, high = min(peers), max(peers)
                    price_scores.append(100.0 if high == low else
                                        100 * (high - row["line_total_paise"]) / (high - low))
                pscore = sum(price_scores) / len(price_scores)
                dscore = max(0.0, 100 - max(row["lead_days"] for row, _ in matched) * 2.0)
                late_quote_ids = sorted({row["quote_id"] for row, _ in matched
                    if date.fromisoformat(row["comparison_date"]) + timedelta(days=row["lead_days"])
                    > date.fromisoformat(req["required_by"])})
                historic=perf.get(sid); qscore=float(historic["quality_pass_rate"]*100) if historic and historic["quality_pass_rate"] is not None else None
                rscore=float(historic["reliability_score"]*100) if historic and historic["reliability_score"] is not None else None
                available={"price":pscore,"delivery":dscore,"quality":qscore,"reliability":rscore}
                denom=sum(w for k,w in self.WEIGHTS.items() if available[k] is not None)
                weighted=sum(self.WEIGHTS[k]*v for k,v in available.items() if v is not None)/denom if denom else None
                results.append({"supplier_id":sid,"supplier_name":supplier_names.get(sid,sid),"eligible":True,"price_score":round(pscore,2),"delivery_score":round(dscore,2),"quality_score":qscore,"reliability_score":rscore,"weighted_score":round(weighted,2) if weighted is not None else None,"score_coverage":round(denom,2),"quote_ids":sorted({row["quote_id"] for row, _ in matched}),"eligible_quote_line_ids": sorted(row["quote_line_id"] for row, _ in matched),"late_quote_ids":late_quote_ids,"quote_lines":[
                    {key: row[key] for key in ("quote_id", "quote_line_id", "requisition_line_id", "sku", "quantity",
                                               "unit_price_paise", "line_total_paise", "lead_days")}
                    for row, _ in matched],"warnings":[] if historic else ["No receipt-derived supplier performance history; score uses available price and lead data only"]})
            results.sort(key=lambda x: (x["weighted_score"] is None,-(x["weighted_score"] or 0),x["supplier_id"]))
            return {"requisition_id":requisition_id,"weight_config":self.WEIGHTS,"rankings":results,"recommended_supplier_id":results[0]["supplier_id"] if results else None,"human_review_required":True,"warnings":["Ranking is advisory and cannot authorize purchasing"]}
        finally:c.close()
