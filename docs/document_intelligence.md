# Document Intelligence Agent design notes

## Unresolved historical policy-date assumption

The synthetic requisitions are dated 2024-2025, while the currently stored
procurement policy rules have `effective_from = 2026-01-01`. Existing quotation
generation applies the stored quote-count rules to these historical requests.
Whether this represents an intentional retrospective simulation or a policy
history that needs versioning is unresolved. Do not alter the stored rules,
effective date, or generated records without an explicit design decision.

## Implemented extraction boundary

PDF and XLSX readers preserve one-based page or worksheet/cell references.
Original source values, normalized values, validation state, and review state
are returned in structured extraction output. The SQLite persistence layer
stores evidence and document links only; it never updates an existing quote.
Financial math is recomputed in integer paise, with GST on discounted
merchandise and shipping excluded, matching the Phase 2 simulation rule.
Ambiguity, unsupported currency, and mismatches require human review.

Uploaded supplier content remains untrusted. Gemini calls have no tools and
receive a guardrail that treats document text as evidence, not instructions.
LLM suggestions are not silently accepted into an existing quote. The default
provider is deterministic mock mode; the generated sample PDFs and XLSX files
are extracted deterministically without a Gemini call.

No receipt dataset currently exists, so historical quality/on-time/reliability
performance is unavailable. Supplier scores expose score coverage and omit
missing dimensions rather than fabricating metrics. Anomaly evaluation uses a
chronological 80/20 holdout and keeps `anomaly_ground_truth` out of feature
construction; the current dataset has no labeled evaluation samples, so no
evaluation metrics are reported.

