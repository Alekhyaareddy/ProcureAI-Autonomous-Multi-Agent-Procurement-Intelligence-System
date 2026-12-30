# ProcureAI

ProcureAI is TechNova Solutions' autonomous multi-agent procurement intelligence system. The fictional Bengaluru IT company and the bundled requisitions, suppliers, quotations, and source documents are synthetic.

## Start with Docker

From the project root, with Docker Desktop running:

```powershell
docker compose up --build
```

Open the workspace at [localhost:8501](http://localhost:8501) and the API documentation at [localhost:8000/docs](http://localhost:8000/docs). Compose binds both ports to loopback and checks API health before starting the React workspace. Nginx serves the production build and proxies /api to FastAPI. The Streamlit console is available on port 8502 with docker compose --profile streamlit up --build. It applies additive migrations with verified SQLite backups. The existing `./data` directory is mounted for backend persistence, including SQLite, uploaded quotations, indexed PDFs, ChromaDB, and trained model artifacts. Set `PROCUREAI_API_PORT` or `PROCUREAI_UI_PORT` when a local service already uses either port.

## Run locally on Windows

Use Python 3.11 and Node.js 22.12 or later. From the project root:

```powershell
if (-not (Test-Path .venv)) { py -3.11 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m procureai.db.migrations.runner
.\.venv\Scripts\python.exe -m uvicorn procureai.api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev -- --host localhost --port 5173
```

Open the [React workspace](http://localhost:5173). The Windows launcher `start_procureai.ps1` can also start both services after dependencies and migrations are installed.

## Configure Gemini and embeddings

Create a local `.env` from `.env.example` if one is missing. Set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` to a valid key, and `GEMINI_MODEL` to an accessible model. Restart the API. For Compose, restart with `docker compose up -d` to apply environment changes. The API uses the Google Gen AI SDK and keeps credentials in the backend. Use `LLM_PROVIDER=mock` for an offline demo. The procurement assistant and PDF library can return evidence without a generation call. Opt in to Gemini in each view to send selected evidence for explanation.

Local semantic embeddings use Sentence Transformers with `sentence-transformers/all-MiniLM-L6-v2`. Download it once and place it at `data/models/sentence-transformers--all-MiniLM-L6-v2`:

```powershell
.\.venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2').save('data/models/sentence-transformers--all-MiniLM-L6-v2')"
```

Restart the API. In Compose, set `INSTALL_SENTENCE_TRANSFORMERS=true` in `.env` and rebuild for semantic embeddings. The default offline configuration uses labeled scikit-learn hashing embeddings. Persisted PDF documents are reindexed on first retrieval when the embedding backend changes. Use Settings and query-result metadata to check the active provider or embedding backend.

## Demonstrate the full workflow

1. In **Requisitions**, create a draft with a department, cost center, future delivery date, and one or more catalog lines. For a simple example, use one unit of an office-supplies product and a delivery date at least 30 days out. Open the new requisition by its returned ID. Edit or submit the draft.
2. Find an active supplier whose approved categories cover the selected product in **Supplier Intelligence**. On the submitted requisition, record one or more valid quotations with unit prices and lead times. Use the competitive quotation rule in **Policy Compliance** to determine the required number of offers.
3. Open **Quotations** and select the requisition ID. Compare eligible full-scope offers, quoted unit prices, discount, GST, shipping, delivery, and payment terms. Listed totals can include partial or ineligible offers.
4. Return to **Requisitions** and run the workflow. Inspect the recommendation and its citations in **Procurement Recommendations**. Open **AI Procurement Agents** or **Audit Logs** for executed stages and their evidence. Use **Anomaly Detection** to run and save a standalone screening.
5. In **Approvals**, enter a reviewer and select a required role. Provide a reason when approving a flagged recommendation. For multiple required roles, record each with a distinct reviewer. After approval, mark the requisition complete in **Requisitions**.
6. In **Document Intelligence**, index a searchable procurement policy PDF. Ask about a phrase or policy in the PDF and open the cited passage and page. The Gemini option sends the question and up to three retrieved excerpts. Supplier quotation extraction is also available on this page using PDF or XLSX evidence. Try `data/documents/generated/QTE-REQ-00004-SUP-004.pdf` with the historical sample requisition.
7. Use **Procurement Assistant** to inspect decision, eligibility, policy, risk, or savings evidence. Filter **Procurement Analytics** to explore quotation activity. Generate and download CSV and PDF files in **Reports & Exports**.

## Architecture and accounting

| Layer | Implementation |
| --- | --- |
| Workspace | React, TypeScript, Vite, Radix, Lucide, Recharts and Plotly. All business operations go through FastAPI. The original Streamlit console is available through a Compose profile. |
| API and storage | FastAPI and Pydantic with parameterized SQLite queries. Additive lifecycle, audit, library and signoff tables sit alongside the original catalog. Review and requisition updates use SQLite transactions. |
| Agents | Explicit Python stages for requisition analysis, quotation analysis, supplier evaluation, price anomalies, policy retrieval, and decision. Durable stage logs record status, elapsed time, errors, and results. Extra stages record attached evidence. |
| Policy and approval | Existing deterministic checks gate scope, active category-eligible suppliers, dates, and comparable prices. The approval amount uses the higher of the requisition estimate and selected quote. Signoffs use the stored policy bands. |
| ML | Scikit-learn Isolation Forest uses log SKU-relative price, tax rate, and shipping share. A fingerprinted model and training timestamp are stored alongside the database. Flags are investigation signals. |
| Retrieval | PyPDF extracts text by page. ChromaDB stores embeddings and page references. PDFs are stored in SQLite so the index can be rebuilt. Gemini explanations are optional. |
| Reports | CSV and ReportLab PDF generated from stored data, with report generation recorded in the audit trail. |

Supplier scoring weights price 40%, quoted lead time 25%, recorded quality 20%, and recorded reliability 15%. The score is the weighted average of available factors with weights renormalized. The price score uses min–max normalization against eligible offers for the same line scope. The delivery score decreases by two points per quoted lead day from 100, floored at zero. Receipt-derived performance is absent in the bundled dataset.

Amounts are stored in integer paise. The fictional pricing simulation applies a 1% discount to the line subtotal, computes 18% GST on the discounted subtotal, then adds shipping. Quoted value includes all offers. Authorized value comes from approved selected quotes. Recorded spending and realized savings are unavailable because the project contains no receipts, invoices, or payment records. The eligible quotation price spread for a requisition shows the difference between the highest and lowest comparable full-scope offers.

The API exposes `/products`, `/workspace/requisitions`, `/quotations`, `/comparisons/{requisition_id}`, `/workflows/run`, `/execution-logs`, `/policies`, `/policy-exceptions`, `/models/anomaly`, `/knowledge/documents`, `/knowledge/query`, `/assistant`, `/approvals/{recommendation_id}`, `/reviews`, `/analytics`, `/reports/{report}`, `/audit-logs`, and `/notifications`. See Swagger for schemas and operations.

## Verification

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$env:LLM_PROVIDER = 'mock'
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m scripts.validate_full_build
```

If a local `py.py` in the Windows Python installation shadows Pytest's compatibility module, set `$env:PYTHONPATH = (Resolve-Path '.venv/Lib/site-packages').Path` before running Pytest. Tests use isolated SQLite copies and stubbed Gemini responses.

## Operating limits

The workspace is a local enterprise demo. Reviewer names and roles are self-reported. A shared deployment requires identity, role-based authorization, and stronger tenant and upload isolation. Treat the model artifact directory as trusted local storage. PDF indexing requires searchable text. The engine does not issue purchase orders or payments. Historical synthetic quotations use their recorded comparison dates. The anomaly dataset has no labeled holdout for accuracy claims.
