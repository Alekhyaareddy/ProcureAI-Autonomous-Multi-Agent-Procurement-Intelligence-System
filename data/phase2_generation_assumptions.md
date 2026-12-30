# Phase 2 synthetic generation assumptions

All records and supplier names are fictional. Historical requisition creation
dates are generated from 2024-01-01 through 2025-12-31; required delivery dates
are 7-30 days after creation. Requisition totals are pre-tax integer paise and
equal the sum of each line's quantity multiplied by its estimated unit price.

Quotation generation uses the structured `POL-QUOTES-001` policy bands. It
selects active suppliers whose approved category matches each requested line.
The selected supplier set is shared among lines in the same category within a
requisition. A supplier quote can contain only those eligible requested lines.
If fewer eligible suppliers are available than the policy requires, quotations
are emitted only from the available eligible suppliers and an open
`policy_exceptions` row requiring human review is recorded per affected line.

Quote comparison requires exact SKU, canonical specification, unit, currency,
quantity, and subscription term when present. Automated comparison supports
INR only; unsupported currencies are excluded from comparison and are never
implicitly converted. Comparison is evaluated on the latest quotation date for
that requisition. Quotes whose `valid_until` precedes that date are excluded.
Supplier eligibility is checked per requested product category and line.

The monetary fields use this explicit fictional GST calculation:

1. `merchandise_subtotal = quantity * unit_price`
2. `discount = floor(merchandise_subtotal * 1%)`
3. `GST = round_half_up((merchandise_subtotal - discount) * 18%)`
4. `line_total = merchandise_subtotal - discount + GST + shipping`

Shipping is **excluded from the GST base** in this synthetic simulation and is
added after GST. The 18% rate and shipping treatment are simplifying project
assumptions only, not claims about applicable tax law. The same integer-paise
formula is applied and validated for every generated quote line. Simulated unit
prices use the product baseline, supplier profile position, and seeded bounded
variation. Quote lead times use approved supplier-category lead times. The
quote generator does not create order, receipt, invoice, or document records.
