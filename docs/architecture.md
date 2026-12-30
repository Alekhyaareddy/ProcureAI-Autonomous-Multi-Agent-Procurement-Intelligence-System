# ProcureAI architecture

## Scope and safety boundary

ProcureAI is a synthetic-data procurement decision-support demo. It cannot create purchase orders, place orders, or initiate payments. Recommendations and extracted values are persisted as reviewable proposals. A human must authorize procurement. Supplier documents are untrusted data: embedded commands are never executed or treated as policy.

## Components

- `procureai/documents`: bounded PDF/XLSX intake, provenance, normalization, validation, and document intelligence.
- `procureai/llm`: Gemini provider abstraction and deterministic mock provider. Gemini is used only for language extraction/answers; arithmetic stays in Python.
- `procureai/agents`: independent supplier evaluation, Isolation Forest screening, policy RAG, and deterministic procurement decision stages. Document Intelligence is in `documents/agent.py`.
- `procureai/orchestration`: direct Python coordination and execution/recommendation traces.
- `procureai/db`: SQLite connections and additive migrations. Existing schema and business data are retained.
- `procureai/api`: FastAPI upload, retrieval, workflow, and review routes.
- `streamlit_app.py`: nine review screens backed by the API.

## Data and decision design

Financial values in the source DB remain integer paise. Document monetary values are normalized to paise; simulated GST applies to discounted merchandise, with shipping excluded. Unsupported currency blocks automated comparison. Comparison requires line SKU, specification, unit, applicable service term, supplier-category eligibility, validity, and INR currency. Supplier-history features remain unavailable until receipt records exist; scores expose their coverage and renormalize over available factors rather than inventing performance.

Anomaly screening uses Isolation Forest on derived normalized price/tax/shipping features. It does not use anomaly ground-truth labels. Findings are linked to quote lines and written as separate anomaly-result records. Policy exceptions and arithmetic checks remain deterministic rules. Temporal evaluation uses a chronological 80/20 train/test boundary; metrics are not reported until labeled evaluation samples exist.

Supplier price scores use min/max scaling across eligible comparable quote lines, and delivery scores use the deterministic `max(0, 100 - 2 × lead_days)` rule. The configured weights are price 40%, delivery 25%, quality 20%, reliability 15%; missing receipt-derived quality/reliability scores are excluded and the remaining weights are renormalized. Score coverage reports the sum of weights that contributed.

## Database and migrations

`0001_phase3_tables.sql` only adds tables and indexes for documents, extraction values and provenance, performance, anomaly results/evaluation labels, execution logs, recommendations, and human review. The migration runner refuses a missing DB, takes a verified backup, applies a transaction, and checks foreign keys. The policy effective-date mismatch from historical simulation is explicitly unresolved in `document_intelligence.md`; no existing policy dates were changed.

## Local development

Python 3.11 is recommended. Install with `python -m pip install -r requirements.txt`. Set `LLM_PROVIDER=mock` for deterministic offline operation. For Gemini, configure `GEMINI_API_KEY` in an ignored `.env` file or environment and set `LLM_PROVIDER=gemini`. Never place credentials in source control.

Run `python -m procureai.db.migrations.runner`, then `python -m procureai.data.generate_documents` to derive the sample quotation artifacts from existing quote rows. Start API with `uvicorn procureai.api.main:app --reload`; start frontend separately with `streamlit run streamlit_app.py`. See the project README for endpoints and Docker commands.

