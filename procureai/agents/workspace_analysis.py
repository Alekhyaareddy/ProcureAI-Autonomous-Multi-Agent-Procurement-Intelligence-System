"""Structured completeness and financial evidence stages."""
from procureai.db.connection import connection


class RequisitionAnalysisAgent:
    def __init__(self, database):
        self.database = database

    def execute(self, requisition_id):
        with connection(self.database, readonly=True) as db:
            requisition = dict(db.execute("""SELECT r.*,l.requirements FROM requisitions r
                LEFT JOIN requisition_lifecycle l USING(requisition_id) WHERE requisition_id=?""",
                (requisition_id,)).fetchone())
            lines = [dict(row) for row in db.execute("""SELECT l.*,p.category FROM requisition_lines l
                JOIN products p USING(sku) WHERE requisition_id=? ORDER BY line_id""", (requisition_id,))]
        missing = [field for field in ("requester_department", "cost_center", "required_by")
                   if not requisition[field]]
        if not lines:
            missing.append("line_items")
        return {"requisition": requisition, "lines": lines, "missing": missing,
                "estimated_paise": sum(line["quantity"] * line["estimated_unit_price_paise"] for line in lines)}


class QuotationAnalysisAgent:
    def __init__(self, database):
        self.database = database

    def execute(self, requisition_id):
        with connection(self.database, readonly=True) as db:
            offers = [dict(row) for row in db.execute("""SELECT q.quote_id,q.supplier_id,q.currency,
                q.payment_terms_days,sum(l.quantity*l.unit_price_paise) AS subtotal_paise,
                sum(l.discount_paise) AS discount_paise,sum(l.tax_amount_paise) AS tax_paise,
                sum(l.shipping_paise) AS shipping_paise,sum(l.line_total_paise) AS evaluated_paise,
                max(l.lead_days) AS lead_days,count(l.quote_line_id) AS line_count
                FROM quotes q LEFT JOIN quote_lines l USING(quote_id)
                WHERE q.requisition_id=? GROUP BY q.quote_id ORDER BY q.quote_id""", (requisition_id,))]
        mismatches = [offer["quote_id"] for offer in offers if not offer["line_count"] or
                      offer["subtotal_paise"] - offer["discount_paise"] + offer["tax_paise"]
                      + offer["shipping_paise"] != offer["evaluated_paise"]]
        return {"requisition_id": requisition_id, "offers": offers, "invalid_totals": mismatches}
