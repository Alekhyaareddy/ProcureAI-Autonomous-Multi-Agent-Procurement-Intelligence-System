CREATE TABLE IF NOT EXISTS supplier_quotation_references (
    quote_id TEXT PRIMARY KEY REFERENCES quotes(quote_id),
    supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
    quotation_number TEXT NOT NULL CHECK (length(trim(quotation_number)) BETWEEN 1 AND 255),
    UNIQUE (supplier_id, quotation_number)
);
