"""Extract independently numbered supplier quotations with page evidence."""
import re

HEADER = re.compile(r"^SUPPLIER QUOTATION\s+(\d+)\s+OF\s+(\d+)\s*$", re.I | re.M)
MONEY = r"(?:INR\s*|Rs\.?\s*|\u20b9\s*|n(?=\d))?\d[\d,]*(?:\.\d{1,2})?"
ITEM = re.compile(rf"^(?P<sku>[\w-]+)\s+(?P<description>.+?)\s+(?P<quantity>\S+)\s+(?P<price>{MONEY})\s+(?P<subtotal>{MONEY})$", re.I)
ALIASES = {
    "quotation_number": r"Quotation\s+(?:No\.?|number|#)",
    "quotation_date": r"(?:Quotation\s+)?Date",
    "valid_until": r"Valid\s+until|Quote\s+validity",
    "payment_terms": r"Payment\s+terms",
    "delivery": r"Delivery",
    "warranty": r"Warranty",
    "quotation_total": r"Grand\s+total|Quotation\s+total",
    "currency": r"Currency",
}

def quotation_pack(parsed):
    """Return one parsing input per numbered section, or None for legacy layouts."""
    starts = [(page, match) for page,text in parsed.page_text.items() for match in HEADER.finditer(text)]
    if not starts:
        return None
    counts = {int(match[2]) for _, match in starts}
    ordinals = [int(match[1]) for _, match in starts]
    if counts != {len(starts)} or ordinals != list(range(1, len(starts)+1)):
        parsed.warnings.append("Numbered quotation sections are missing, duplicated, or out of order")
    cover_currency = next(
        ((match[1], parsed.source_for_page(page, match[0]))
         for page,text in parsed.page_text.items() if page < starts[0][0]
         for match in re.finditer(r"^Synthetic procurement documents[^\n]*\b(INR)\s*$", text, re.I | re.M)),
        None,
    )
    sections = []
    for i, (page, heading) in enumerate(starts):
        next_page, next_offset = (starts[i+1][0], starts[i+1][1].start()) if i+1<len(starts) else (max(parsed.page_text), None)
        header, items, totals = {}, [], {}
        company = parsed.page_text[page][heading.end():].lstrip("\n\r ").split("\n",1)[0].strip()
        if company and not re.match(r"Quotation\b|Date\b", company, re.I):
            header["supplier_name"] = (company, parsed.source_for_page(page, company))
        if cover_currency:
            header["currency"] = cover_currency
        for number in range(page, next_page+1):
            text = parsed.page_text.get(number, "")
            text = text[:next_offset] if number == next_page else text
            text = text[heading.end():] if number == page else text
            for raw in text.splitlines():
                line = raw.strip()
                if not line:
                    continue
                ref = parsed.source_for_page(number, line)
                for fragment in line.split("|"):
                    for key, label in ALIASES.items():
                        match = re.fullmatch(rf"(?:{label})(?:\s*:\s*|\s+)(.+)", fragment.strip(), re.I)
                        if match and (key != "valid_until" or key not in header):
                            header[key] = (match[1].strip(), ref)
                item = ITEM.fullmatch(line)
                if item and re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)+",item["sku"]):
                    items.append(({"sku":item["sku"],"description":item["description"],"quantity":item["quantity"],
                                   "unit price":item["price"],"merchandise subtotal":item["subtotal"]}, ref))
                discount = re.fullmatch(rf"Discount\s*\(([^)]+)\)\s*[-\u2212]?\s*({MONEY})", line, re.I)
                gst = re.fullmatch(rf"GST\s*\(([\d.]+\s*%)[^)]*\)\s*({MONEY})", line, re.I) if line.upper().startswith("GST ") else None
                shipping = re.fullmatch(rf"Shipping(?:\s*\([^)]*\))?\s+({MONEY})",line,re.I)
                if discount:
                    totals["discount"] = (discount[2], ref)
                if gst:
                    totals.update({"gst rate": (gst[1],ref), "gst amount": (gst[2], ref)})
                if shipping:
                    totals["shipping"] = (shipping[1], ref)
        # Document-level charges describe the line only when exactly one item is present.
        if len(items) == 1:
            items[0][0].update(totals)
            if "quotation_total" in header:
                items[0][0]["line total"] = header["quotation_total"]
        sections.append((header,items))
    return sections

