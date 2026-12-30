"""Rule-first quote selection with mandatory human authorization boundary."""
from __future__ import annotations
import json, sqlite3
from pathlib import Path

from procureai.agents.supplier_evaluation import eligible_quote_lines
from procureai.data.generate_quotations import required_quote_count

class ProcurementDecisionAgent:
    name="procurement_decision"
    def __init__(self,database:Path):self.database=Path(database)
    def execute(self,requisition_id:str,supplier_evaluation:dict,anomaly_result:dict|None=None):
        c=sqlite3.connect(f"file:{self.database.resolve().as_posix()}?mode=ro",uri=True); c.row_factory=sqlite3.Row
        try:
            req=c.execute("SELECT * FROM requisitions WHERE requisition_id=?",(requisition_id,)).fetchone()
            if not req:raise ValueError("Unknown requisition")
            lines=c.execute("SELECT * FROM requisition_lines WHERE requisition_id=?",(requisition_id,)).fetchall()
            total=sum(int(line["quantity"])*int(line["estimated_unit_price_paise"]) for line in lines)
            rules=c.execute("SELECT threshold_json,rule_id FROM policy_rules WHERE rule_type='competitive_quotes'").fetchone()
            minimum = required_quote_count(total, {"threshold": json.loads(rules[0])}) if rules else 1
            comparable = list(eligible_quote_lines(c, requisition_id, lines))
            reasons = []
            if not rules:
                reasons.append("Competitive quotation policy is unavailable")
            per_line = {
                line["line_id"]: len({quote["supplier_id"] for quote in comparable
                                     if quote["requisition_line_id"] == line["line_id"]})
                for line in lines
            }
            for line_id, count in per_line.items():
                if count < minimum:
                    reasons.append(f"Line {line_id} has fewer than {minimum} eligible comparable quotes")
            exceptions=c.execute("SELECT COUNT(*) FROM policy_exceptions WHERE requisition_id=?",(requisition_id,)).fetchone()[0]
            if exceptions:reasons.append("Existing policy exception requires human review")
            anomalies=(anomaly_result or {}).get("findings",[])
            if anomalies:reasons.append("Price anomaly flag requires human review")
            rankings=supplier_evaluation.get("rankings",[])
            expected_line_ids = {line["line_id"] for line in lines}
            quote_counts = dict(c.execute("""SELECT q.quote_id,count(l.quote_line_id)
                FROM quotes q LEFT JOIN quote_lines l USING(quote_id)
                WHERE q.requisition_id=? GROUP BY q.quote_id""", (requisition_id,)))
            full_cover = []
            for candidate in rankings:
                quote_groups = {}
                for quote in comparable:
                    if quote["supplier_id"] == candidate["supplier_id"]:
                        quote_groups.setdefault(quote["quote_id"], []).append(quote)
                for quote_id, group in quote_groups.items():
                    if ({quote["requisition_line_id"] for quote in group} == expected_line_ids
                            and len(group) == quote_counts[quote_id]):
                        full_cover.append((candidate, quote_id, sum(quote["line_total_paise"] for quote in group)))
            on_time = [pair for pair in full_cover if pair[1] not in pair[0]["late_quote_ids"]]
            selected = min(on_time, key=lambda pair: (
                -(pair[0]["weighted_score"] or 0), pair[2], pair[1]), default=None)
            if not rankings:
                outcome = "NO_ELIGIBLE_SUPPLIER"
                explanation = "No supplier quotation lines passed the eligibility and comparability checks."
            else:
                if not full_cover:
                    reasons.append("No single eligible supplier quote covers every requested line; award requires human review")
                elif not on_time:
                    reasons.append("No eligible full-scope quotation meets the requisition delivery date")
                outcome = ("POLICY_EXCEPTION" if exceptions or any(count < minimum for count in per_line.values())
                           else "NEEDS_HUMAN_REVIEW" if reasons else "RECOMMENDED")
                if selected:
                    explanation = "The advisory recommendation uses supplier scores among full-scope quotations that meet the delivery date."
                elif full_cover:
                    explanation = "No full-scope quotation meets the delivery date, so no supplier or quotation was selected."
                else:
                    explanation = "Eligible quotations cover individual lines only, so no supplier or quotation was selected."
            return {
                "requisition_id": requisition_id, "outcome": outcome,
                "selected_quote_id": selected[1] if selected else None,
                "selected_supplier_id": selected[0]["supplier_id"] if selected else None,
                "explanation": explanation + " Human approval is required.",
                "alternatives": rankings, "warnings": reasons, "line_quote_counts": per_line,
                "minimum_quote_count": minimum,
                "competitive_quote_rule_id": rules["rule_id"] if rules else None,
                "human_review_required": True,
            }
        finally:c.close()

