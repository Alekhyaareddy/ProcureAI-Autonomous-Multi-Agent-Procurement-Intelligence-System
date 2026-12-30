"""Read supplier quotation tables and their document-level totals."""
from __future__ import annotations

import re

from procureai.documents.evidence import ParsedDocument

_HEADERS = {
    "supplier_name": r"supplier(?: name)?|vendor(?: name)?",
    "supplier_identifier": r"supplier (?:id|identifier)|gstin",
    "quotation_number": r"(?:quotation|quote) (?:number|no\.?)",
    "quotation_date": r"(?:quotation|quote) date",
    "valid_until": r"valid until|valid through",
    "currency": r"currency",
    "payment_terms": r"payment(?: terms)?",
    "delivery": r"delivery",
    "warranty": r"warranty",
}
_TOTALS = {
    "subtotal": r"sub[ -]?total",
    "discount": r"(?:total )?discount",
    "taxable_amount": r"taxable (?:amount|value)",
    "gst_amount": r"(?:total )?gst(?:\s*\((?P<rate>\d+(?:\.\d+)?%)\))?",
    "shipping": r"shipping(?: charges)?|freight",
    "quotation_total": r"grand total|quotation total|total payable",
}
_AMOUNT = r"(?:INR\b|Rs\.?|\u20b9|\u00e2\u201a\u00b9|n(?=\s*\d))?\s*\d[\d,]*(?:\.\d{1,2})?"
_ROW = re.compile(
    rf"^(?P<sku>[\w./-]+)\s+(?P<description>.+?)\s+(?P<quantity>\d+)\s+"
    rf"(?P<unit>[A-Za-z][A-Za-z0-9./-]*)\s+(?P<price>{_AMOUNT})\s+(?P<total>{_AMOUNT})$"
)
_LABEL = re.compile(
    r"(?<!\S)(?:" + "|".join(f"(?P<{key}>{label})" for key, label in _HEADERS.items())
    + r")(?:\s*:\s*|\s+)", re.I,
)
_COLUMNS = {
    "sku": r"sku|item code|product code",
    "description": r"(?:product |item )?description(?: / specification)?|product",
    "quantity": r"qty\.?|quantity",
    "unit": r"unit|uom",
    "unit price": r"unit price|rate",
    "line total": r"line total|amount",
}


def _table_heading(text: str) -> bool:
    return bool(re.search(
        r"^(?:sku|item code|product code)\s+.*(?:qty\.?|quantity)\s+(?:unit|uom)\s+"
        r"(?:unit price|rate).*?(?:line total|amount)\b", text, re.I
    ))


def _table_rows(parsed, page, text_rows):
    rows = []
    used_text_rows = set()
    for table in parsed.tables:
        if table.page_number != page:
            continue
        columns = {}
        for row in table.rows:
            names = {
                key: index for index, cell in enumerate(row) for key, label in _COLUMNS.items()
                if re.fullmatch(label, re.sub(r"\s*\([^)]*\)$", "", " ".join(cell.split())), re.I)
            }
            if len(names) == len(_COLUMNS):
                columns = names
                continue
            if not columns or len(row) <= max(columns.values()):
                continue
            values = {key: " ".join(row[index].split()) for key, index in columns.items()}
            sku = values["sku"]
            if sku in text_rows:
                if sku not in used_text_rows:
                    rows.append(text_rows[sku])
                    used_text_rows.add(sku)
            elif (re.fullmatch(r"[\w./-]+", sku) and values["description"]
                  and values["quantity"].isdigit() and values["unit"]
                  and all(re.fullmatch(_AMOUNT, values[key], re.I) for key in ("unit price", "line total"))):
                rows.append((values, parsed.source_for_page(page, " | ".join(row))))
            elif sku:
                parsed.warnings.append(f"Could not read quotation table row on PDF page {page}: {sku[:100]}")
    return rows


def supplier_quotation(parsed: ParsedDocument):
    header = {}
    lines = []
    for page, text in parsed.page_text.items():
        in_items = False
        pending = []
        text_rows = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if _table_heading(line):
                in_items = True
                continue
            total = next(((key, match) for key, label in _TOTALS.items()
                          if (match := re.fullmatch(
                              rf"(?:{label})\s*:?\s*(?P<amount>{_AMOUNT})", line, re.I))), None)
            if total or re.match(r"^(?:commercial terms|terms and conditions)\b", line, re.I):
                in_items = False
                if pending:
                    parsed.warnings.append(f"Could not read quotation item text on PDF page {page}")
                    pending.clear()
            if total:
                key, match = total
                source = parsed.source_for_page(page, line)
                header[key] = (match["amount"].strip(), source)
                if match.groupdict().get("rate"):
                    header["gst_rate_basis_points"] = (match["rate"], source)
                continue
            if in_items:
                pending.append(line)
                match = _ROW.fullmatch(" ".join(pending))
                if match:
                    values = match.groupdict()
                    values["unit price"] = values.pop("price")
                    values["line total"] = values.pop("total")
                    text_rows.append((values, parsed.source_for_page(page, "\n".join(pending))))
                    pending.clear()
                continue
            content = re.sub(r"^\d+[.)]\s+", "", line)
            labels = list(_LABEL.finditer(content))
            if labels and labels[0].start() == 0:
                first_key = labels[0].lastgroup
                adjacent_key = {"quotation_number": "quotation_date", "valid_until": "currency"}.get(first_key)
                labels = [labels[0], *(label for label in labels[1:]
                                      if label.lastgroup == adjacent_key or ":" in label[0])]
                for index, label in enumerate(labels):
                    end = labels[index + 1].start() if index + 1 < len(labels) else len(content)
                    value = content[label.end():end].split("|", 1)[0].strip()
                    if not value:
                        continue
                    key = label.lastgroup
                    if key == "currency":
                        value = re.sub(r"\s*\([^)]*\)$", "", value)
                    elif key == "payment_terms":
                        net = re.match(r"net\s+\d+\s+days?\b", value, re.I)
                        if net:
                            value = net[0]
                    header.setdefault(key, (value, parsed.source_for_page(page, line)))
            signed = re.fullmatch(r"(?:for|on behalf of)\s+(.+)", line, re.I)
            if signed:
                name = signed[1]
                title = next((item.strip() for item in text.splitlines()
                              if item.strip().casefold() == name.casefold()), name)
                source = parsed.source_for_page(page, f"{title}\n{line}" if title != name else line)
                header.setdefault("supplier_name", (title, source))
        if pending:
            parsed.warnings.append(f"Could not read quotation item text on PDF page {page}")
        # Prefer a complete text row over damaged table cells when a description crosses a grid boundary.
        by_sku = {}
        for data, source in text_rows:
            by_sku.setdefault(data["sku"], []).append((data, source))
        unique = {sku: matches[0] for sku, matches in by_sku.items() if len(matches) == 1}
        table_rows = _table_rows(parsed, page, unique)
        table_skus = {data["sku"] for data, _ in table_rows}
        lines.extend(table_rows)
        lines.extend((data, source) for data, source in text_rows
                     if data["sku"] not in table_skus or len(by_sku[data["sku"]]) > 1 and
                     not any(existing == data for existing, _ in table_rows))
    return header, lines
