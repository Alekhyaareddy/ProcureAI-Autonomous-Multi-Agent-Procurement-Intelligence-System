"""Turn retrieved procurement records into user-facing policy evidence."""
from decimal import Decimal
import re

TOPICS = {
    "approval_thresholds": r"approv|sign.off|authori[sz]|who signs",
    "competitive_quotes": r"quotation|quotes? (?:are|required|needed)|bids|competitive|how many|minimum quotes",
    "human_control": r"automat|can procureai|human (?:control|review)|final supplier selection",
    "currency_support": r"currenc|usd|eur|gbp|inr|dollars?|exchange rate|convert",
    "supplier_eligibility": r"eligib|inactive supplier|expired|specification",
    "delivery_constraint": r"deliver|late quote",
    "financial_calculation": r"arithmet|calculat|tax stor|rounding|minor units",
}
AMOUNT = re.compile(r"(?:₹\s*|\bINR\s*|\bRs\.?\s*)([\d,]+(?:\.\d+)?)\s*(lakh[s]?|lac[s]?|crore[s]?)?|\b([\d,]+(?:\.\d+)?)\s*(lakh[s]?|lac[s]?|crore[s]?)", re.I)

def topics(question):
    found = [key for key, pattern in TOPICS.items() if re.search(pattern, question, re.I)]
    if "human_control" in found and re.search(r"automat|can procureai", question, re.I):
        found = [key for key in found if key != "approval_thresholds"]
    if "currency_support" in found and len(found) > 1 and not re.search(
            r"currenc|usd|eur|gbp|dollars?|exchange rate|convert", question, re.I):
        found.remove("currency_support")
    return found

def amount_paise(question):
    match = AMOUNT.search(question)
    if not match:
        return None
    number, unit = (match[1], match[2]) if match[1] else (match[3], match[4])
    scale = 10_000_000 if (unit or "").lower().startswith("crore") else 100_000 if unit else 1
    return int(Decimal(number.replace(",", "")) * scale * 100)

def money(paise):
    whole, fraction = divmod(paise, 100)
    digits = str(whole)
    if len(digits) > 3:
        digits = re.sub(r"(?<=\d)(?=(?:\d{2})+$)", ",", digits[:-3]) + "," + digits[-3:]
    return "\u20b9" + digits + (f".{fraction:02d}" if fraction else "")

def roles(names):
    return " + ".join({"department_manager": "Department manager", "procurement": "Procurement",
                       "finance": "Finance"}.get(name, name.replace("_", " ").title()) for name in names)

def band_rows(threshold, values):
    previous = None
    rows = []
    for band, requirement in zip(threshold["bands"], values, strict=True):
        upper = band["max_paise"]
        label = (f"Up to {money(upper)}" if previous is None else
                 f"Over {money(previous)}" + (f" through {money(upper)}" if upper is not None else ""))
        rows.append((upper, label, requirement))
        previous = upper
    return rows

def explain(kind, threshold, action, amount, question):
    """Return answer, rule explanation, optional interpretation and table."""
    if kind in {"approval_thresholds", "competitive_quotes"}:
        approval = kind == "approval_thresholds"
        requirements = ([roles(band) for band in action["bands"]] if approval else
                        [str(band["minimum_quotes"]) for band in threshold["bands"]])
        rows = band_rows(threshold, requirements)
        rule = ("Approvers are determined by the pre-tax requisition total." if approval else
                "Count only valid, comparable supplier quotations. If the minimum is unmet, document an exception and obtain human review.")
        answer = ("Every listed purchase band requires human approval. The amount determines who must approve." if approval else
                  "The minimum number of supplier quotations depends on the pre-tax requisition total.")
        interpretation = None
        if amount is not None:
            _, label, requirement = next(row for row in rows if row[0] is None or amount <= row[0])
            answer = (f"A {money(amount)} pre-tax purchase requires approval from: {requirement}." if approval else
                      f"A {money(amount)} pre-tax requisition requires at least {requirement} valid, comparable supplier quotations.")
            interpretation = f"Assuming the amount is the pre-tax total, {money(amount)} falls in the {label.lower()} band."
        table = {"title": "Approval thresholds" if approval else "Competitive quotation thresholds",
                 "columns": ["Pre-tax requisition total", "Required approvers" if approval else "Minimum quotations"],
                 "rows": [[label, value] for _, label, value in rows]}
        return answer, rule, interpretation, table
    if kind == "currency_support":
        supported = ", ".join(threshold["supported_currencies"])
        foreign = re.search(r"\b(USD|EUR|GBP|JPY|AUD|CAD|SGD|AED|CNY)\b", question, re.I)
        interpretation = (f"{foreign[0].upper()} is outside the supported list, so that quotation needs human review."
                          if foreign and foreign[0].upper() not in threshold["supported_currencies"] else None)
        return (f"Only {supported} quotations are supported for automated comparison. Keep unsupported quotations in their original currency and send them for human review.",
                "The currency rule prohibits implicit conversion and excludes unsupported currencies from automated comparison.", interpretation, None)
    rules = {
        "human_control": ("ProcureAI can recommend a supplier, but authorization requires a human decision.",
                          "Human review is required for ambiguous extractions, policy exceptions, and final supplier selection. ProcureAI cannot authorize, order, or pay."),
        "supplier_eligibility": ("Only active suppliers approved for the requested category qualify for automated comparison.",
                                 "A quotation must be current, match the specification, and have clear pricing. Ambiguity requires human review."),
        "delivery_constraint": ("The estimated delivery date must meet the requisition deadline.",
                                "A quotation with an estimated delivery date after the required date is non-compliant for that request."),
        "financial_calculation": ("Financial totals use integer minor units, such as paise for INR.",
                                  "Line subtotal is quantity multiplied by unit price. Prices exclude tax, which is recorded separately."),
    }
    answer, rule = rules[kind]
    return answer, rule, None, None
