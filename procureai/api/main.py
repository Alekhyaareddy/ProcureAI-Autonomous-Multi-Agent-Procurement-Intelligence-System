"""FastAPI interface for quotation evidence and procurement decisions."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from procureai.agents.models import AnomalyDetectionResult, PolicyAnswer, SupplierEvaluationResult
from procureai.agents.policy_rag import PolicyRAGAgent
from procureai.agents.price_anomaly import PriceAnomalyAgent, persist_findings
from procureai.agents.supplier_evaluation import SupplierEvaluationAgent
from procureai.config import settings
from procureai.api import knowledge, workspace
from procureai.db.connection import connection
from procureai.documents.agent import DocumentIntelligenceAgent
from procureai.documents.ingestion import DocumentIngestionError, DocumentIngestor, DocumentStorageError, DocumentTooLargeError
from procureai.documents.models import DocumentMetadata, ExtractionResult
from procureai.llm.mock import MockLLMProvider
from procureai.orchestration.orchestrator import ProcurementOrchestrator

log = logging.getLogger(__name__)
last_policy_run: dict | None = None
app = FastAPI(title="ProcureAI", version="1.0.0", description="Synthetic procurement decision support.")
app.add_middleware(CORSMiddleware, allow_origins=[*settings.allowed_origins, "http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])


app.include_router(workspace.router)
app.include_router(knowledge.router)


class WorkflowRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    requisition_id: str = Field(min_length=1, max_length=100)
    policy_question: str | None = Field(default=None, max_length=2000)
    document_id: UUID | None = None
    workflow_id: UUID | None = None
    document_ids: list[UUID] = Field(default_factory=list, max_length=10)


class PolicyRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    history: list[str] = Field(default_factory=list, max_length=8)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reviewer: str = Field(min_length=1, max_length=120)
    action: Literal["approved", "rejected", "needs_changes"]
    comments: str | None = Field(default=None, max_length=2000)
    role: Literal["department_manager", "procurement", "finance"] | None = None


class WorkflowResponse(BaseModel):
    workflow_id: UUID
    recommendation_id: UUID
    requisition_id: str
    agents: dict[str, dict]
    human_authorization_required: Literal[True]


class Overview(BaseModel):
    requisitions: int
    suppliers: int
    quotations: int
    documents_processed: int
    pending_reviews: int
    anomalies: int
    quotation_lines: int
    document_exceptions: int



class DocumentSummary(BaseModel):
    document_id: UUID
    source_filename: str
    file_format: Literal["pdf", "xlsx"]
    size_bytes: int
    synthetic: bool
    extraction_status: str | None = None
    review_status: str | None = None
    status: str
    created_at: str


class DocumentQuoteLink(BaseModel):
    extraction_id: UUID
    quote_id: str | None
    extracted_quotation_number: str | None
    match_status: str


class DocumentDetails(DocumentSummary):
    sha256: str
    media_type: str
    quote_links: list[DocumentQuoteLink]


class Recommendation(BaseModel):
    recommendation_id: UUID
    requisition_id: str
    selected_quote_id: str | None
    outcome: str
    details: dict
    human_review_required: Literal[True]
    review_status: Literal["pending", "approved", "rejected"]
    created_at: str


class ReviewDecision(BaseModel):
    recommendation_id: UUID | None = None
    document_id: UUID | None = None
    extraction_id: UUID | None = None
    remaining_roles: list[str] | None = None
    review_status: Literal["approved", "rejected", "needs_changes", "pending"]


class ReviewRecord(BaseModel):
    review_id: UUID
    recommendation_id: UUID | None
    extraction_id: UUID | None
    action: Literal["approved", "rejected", "needs_changes"]
    reviewer: str
    comments: str | None
    created_at: str


class ExecutionRecord(BaseModel):
    execution_id: UUID
    workflow_id: UUID
    agent_name: str
    status: Literal["started", "succeeded", "failed", "skipped"]
    duration_ms: int | None
    error_code: str | None
    output: dict
    created_at: str


def read_rows(sql, parameters=()):
    with connection(settings.database_path, readonly=True) as db:
        return [dict(row) for row in db.execute(sql, parameters)]


def require_requisition(requisition_id):
    if not read_rows("SELECT 1 FROM requisitions WHERE requisition_id=?", (requisition_id,)):
        raise HTTPException(404, "Unknown requisition")


@app.get("/")
def root():
    return health()


@contextmanager
def activity(name, workflow_id):
    execution_id = str(uuid4())
    start = perf_counter()
    with connection(settings.database_path) as db:
        db.execute("INSERT INTO agent_execution_logs VALUES (?,?,?,?,?,?,?,?)",
                   (execution_id, workflow_id, name, "started", None, None, "{}",
                    datetime.now(timezone.utc).isoformat()))
    output = {}
    status, error = "succeeded", None
    try:
        yield output
    except Exception as exc:
        status, error = "failed", type(exc).__name__
        if isinstance(exc, HTTPException):
            output["error"] = exc.detail
        raise
    finally:
        with connection(settings.database_path) as db:
            db.execute("UPDATE agent_execution_logs SET status=?, duration_ms=?, error_code=?, "
                       "output_summary_json=? WHERE execution_id=?",
                       (status, int((perf_counter() - start) * 1000), error,
                        json.dumps(output), execution_id))


@app.get("/health")
def health():
    try:
        read_rows("SELECT 1 FROM procurement_recommendations LIMIT 1")
        read_rows("SELECT 1 FROM documents LIMIT 1")
    except sqlite3.Error:
        raise HTTPException(503, "Procurement database unavailable") from None
    return {"status": "ok", "synthetic_data": True, "llm_provider": settings.llm_provider}


@app.get("/policies/runtime")
def policy_runtime():
    return {"configured_provider": settings.llm_provider,
            "configured_model": settings.gemini_model if settings.llm_provider == "gemini" else None,
            "last_run": last_policy_run}


@app.get("/overview", response_model=Overview)
def overview():
    return read_rows("""
        SELECT (SELECT count(*) FROM requisitions) AS requisitions,
               (SELECT count(*) FROM suppliers) AS suppliers,
               (SELECT count(*) FROM quotes) AS quotations,
               (SELECT count(DISTINCT document_id) FROM document_extractions WHERE status IN ('complete','partial','needs_review')) AS documents_processed,
               (SELECT count(*) FROM procurement_recommendations WHERE review_status='pending')
               AS pending_reviews,
               (SELECT count(*) FROM documents WHERE status='needs_review') AS document_exceptions,
               (SELECT count(*) FROM quote_lines) AS quotation_lines,
               (SELECT count(DISTINCT quote_line_id) FROM anomaly_results WHERE is_anomaly=1) AS anomalies
    """)[0]


@app.get("/overview/analytics")
def overview_analytics():
    return {
        "activity": read_rows("""
            SELECT substr(q.quote_date,1,7) AS month, p.category, count(*) AS quotation_lines
            FROM quotes q JOIN quote_lines ql USING(quote_id) JOIN products p USING(sku)
            GROUP BY month, p.category ORDER BY month
        """),
        "completion": read_rows("SELECT status, count(*) AS total FROM requisitions GROUP BY status"),
    }


@app.get("/requisitions")
def requisitions():
    return read_rows("SELECT requisition_id,created_at,requester_department,cost_center,required_by,status "
                     "FROM requisitions ORDER BY requisition_id")


@app.post("/documents/upload", response_model=ExtractionResult, status_code=201)
def upload_document(file: UploadFile = File(...), synthetic: bool = False):
    metadata = None
    accepted = False
    try:
        ingestor = DocumentIngestor(settings.document_storage_path, max_bytes=settings.max_upload_bytes)
        intake_id = str(uuid4())
        with activity("document_intake", intake_id) as output:
            metadata = ingestor.ingest(file.file, file.filename or "", file.content_type, synthetic=synthetic)
            output.update(document_id=str(metadata.document_id), format=metadata.file_format, bytes=metadata.size_bytes)
        if read_rows("SELECT 1 FROM documents WHERE sha256=?", (metadata.sha256,)):
            raise HTTPException(409, "Document already uploaded")
        agent = DocumentIntelligenceAgent(settings.database_path, settings.document_storage_path)
        try:
            with activity("document_extraction", intake_id) as output:
                result = agent.extract(metadata)
                output.update(document_id=str(metadata.document_id), extraction_id=str(result.extraction_id),
                              lines=sum(len(q.lines) for q in (result.quotations or ([result.quotation] if result.quotation else []))))
        except ValueError:
            raise HTTPException(422, "Document content could not be parsed") from None
        with activity("financial_validation", intake_id) as output:
            agent.persist(result)
            output.update(document_id=str(metadata.document_id), status=result.status,
                          issues=[item.model_dump(mode="json") for item in result.issues])
        accepted = True
        return result
    except DocumentTooLargeError as exc:
        raise HTTPException(413, "Document exceeds the upload size limit") from exc
    except DocumentStorageError as exc:
        raise HTTPException(500, "Document storage unavailable") from exc
    except DocumentIngestionError as exc:
        raise HTTPException(400, "Document failed file validation") from exc
    except HTTPException:
        raise
    except sqlite3.IntegrityError:
        if metadata and read_rows("SELECT 1 FROM documents WHERE sha256=?", (metadata.sha256,)):
            raise HTTPException(409, "Document already uploaded") from None
        raise HTTPException(500, "Could not save document evidence") from None
    except Exception as exc:
        log.warning("Document intake failed (%s)", type(exc).__name__)
        raise HTTPException(500, "Document processing failed") from None
    finally:
        file.file.close()
        if metadata and not accepted:
            (settings.document_storage_path / metadata.storage_key).unlink(missing_ok=True)


@app.post("/workflows/run", response_model=WorkflowResponse)
def run_workflow(request: WorkflowRequest):
    try:
        return ProcurementOrchestrator(settings.database_path).run(
            request.requisition_id, request.policy_question,
            str(request.document_id) if request.document_id else None,
            [str(document_id) for document_id in request.document_ids],
            str(request.workflow_id) if request.workflow_id else None)
    except ValueError as exc:
        status = (409 if str(exc).startswith(("Workflow requires", "Requisition or quotations"))
                  else 422 if str(exc) == "Document belongs to a different requisition" else 404)
        raise HTTPException(status, str(exc)) from exc
    except Exception as exc:
        log.error("Workflow failed (%s)", type(exc).__name__)
        raise HTTPException(500, "Workflow execution failed") from None


DOCUMENT_COLUMNS = """
    d.document_id,d.source_filename,d.file_format,d.size_bytes,d.synthetic,d.status,d.created_at,
    (SELECT e.status FROM document_extractions e WHERE e.document_id=d.document_id
        ORDER BY e.created_at DESC, e.rowid DESC LIMIT 1) AS extraction_status,
    (SELECT r.action FROM human_review_records r JOIN document_extractions e USING(extraction_id)
        WHERE e.document_id=d.document_id ORDER BY e.created_at DESC, r.created_at DESC, r.rowid DESC
        LIMIT 1) AS review_status
"""


@app.get("/documents", response_model=list[DocumentSummary])
def documents():
    return read_rows(f"SELECT {DOCUMENT_COLUMNS} FROM documents d ORDER BY d.created_at DESC")


@app.get("/documents/{document_id}", response_model=DocumentDetails)
def document_details(document_id: UUID):
    rows = read_rows(f"SELECT {DOCUMENT_COLUMNS},sha256,media_type FROM documents d WHERE d.document_id=?",
                     (str(document_id),))
    if not rows:
        raise HTTPException(404, "Document not found")
    result = rows[0]
    result["quote_links"] = read_rows(
        "SELECT extraction_id,quote_id,extracted_quotation_number,match_status "
        "FROM document_quote_links WHERE document_id=?", (str(document_id),))
    return result


@app.get("/documents/{document_id}/extraction", response_model=ExtractionResult)
def document_extraction(document_id: UUID):
    rows = read_rows("SELECT output_json FROM document_extractions WHERE document_id=? "
                     "ORDER BY created_at DESC, rowid DESC LIMIT 1", (str(document_id),))
    if not rows:
        raise HTTPException(404, "Extraction not found")
    return json.loads(rows[0]["output_json"])


@app.post("/documents/{document_id}/reprocess", response_model=ExtractionResult)
def reprocess_document(document_id: UUID):
    rows = read_rows(
        "SELECT document_id,source_filename,storage_key,file_format,media_type,size_bytes,sha256,"
        "synthetic,created_at AS ingested_at,status,"
        "(SELECT extraction_id FROM document_extractions e WHERE e.document_id=documents.document_id "
        "ORDER BY created_at DESC,rowid DESC LIMIT 1) AS latest_extraction_id "
        "FROM documents WHERE document_id=?", (str(document_id),))
    if not rows:
        raise HTTPException(404, "Document not found")
    row = rows[0]
    latest_extraction_id = row.pop("latest_extraction_id")
    if row.pop("status") != "needs_review" or row["file_format"] != "pdf" or not latest_extraction_id:
        raise HTTPException(409, "Only PDFs awaiting review can be reprocessed")
    metadata = DocumentMetadata.model_validate(row)
    agent = DocumentIntelligenceAgent(settings.database_path, settings.document_storage_path, MockLLMProvider())
    try:
        with activity("document_extraction", str(uuid4())) as output:
            result = agent.extract(metadata)
            if not result.quotations and not (result.quotation and result.quotation.lines):
                raise HTTPException(422, "No quotation lines were found")
            agent.persist(result, supersedes=latest_extraction_id)
            output.update(document_id=str(document_id), extraction_id=str(result.extraction_id),
                          quotations=len(result.quotations) or 1, status=result.status)
        return result
    except ValueError:
        raise HTTPException(409, "PDF could not be reprocessed in its current state") from None


@app.get("/requisitions/{requisition_id}/suppliers", response_model=SupplierEvaluationResult)
def suppliers(requisition_id: str):
    require_requisition(requisition_id)
    return SupplierEvaluationAgent(settings.database_path).execute(requisition_id)


@app.get("/requisitions/{requisition_id}/quotation-lines")
def quotation_lines(requisition_id: str):
    require_requisition(requisition_id)
    return read_rows("""
        SELECT q.quote_id, q.supplier_id, s.name AS supplier_name, q.valid_until, q.comparison_date, q.quote_date, rl.requisition_id,
               ? AS current_as_of,
               CASE WHEN q.valid_until IS NULL OR q.quote_date IS NULL THEN 'unknown'
                    WHEN q.valid_until < ? THEN 'expired'
                    WHEN q.quote_date > ? THEN 'not_yet_issued'
                    ELSE 'within_validity_window' END AS current_validity,
               q.currency, q.payment_terms_days, ql.unit, ql.service_term_months, ql.tax_rate_basis_points, ql.quote_line_id, ql.sku, ql.quantity, ql.unit_price_paise,
               ql.discount_paise, ql.tax_amount_paise, ql.shipping_paise, ql.line_total_paise, ql.lead_days, p.category,
               ql.quoted_spec_json, rl.required_spec_json
        FROM quotes q JOIN quote_lines ql USING(quote_id) JOIN suppliers s USING(supplier_id)
        JOIN products p USING(sku) JOIN requisition_lines rl ON rl.line_id=ql.requisition_line_id
        WHERE q.requisition_id=? ORDER BY ql.sku, s.name
    """, (date.today().isoformat(), date.today().isoformat(), date.today().isoformat(), requisition_id))


@app.get("/supplier-directory")
def supplier_directory():
    return read_rows("""
        SELECT s.*, (SELECT count(*) FROM quotes q WHERE q.supplier_id=s.supplier_id) AS quotation_count,
               (SELECT group_concat(category, ', ') FROM supplier_categories c
                WHERE c.supplier_id=s.supplier_id AND c.approved=1) AS approved_categories
        FROM suppliers s ORDER BY s.name
    """)


@app.get("/supplier-directory/{supplier_id}/quotations")
def supplier_quotations(supplier_id: str):
    return read_rows("""
        SELECT q.quote_id, q.requisition_id, q.quote_date, q.valid_until, q.currency,
               sum(ql.line_total_paise) AS total_paise, max(ql.lead_days) AS lead_days
        FROM quotes q JOIN quote_lines ql USING(quote_id)
        WHERE q.supplier_id=? GROUP BY q.quote_id ORDER BY q.quote_date DESC
    """, (supplier_id,))


@app.get("/supplier-performance")
def supplier_performance():
    return read_rows("SELECT s.name AS supplier_name,p.* FROM supplier_performance p "
                     "JOIN suppliers s USING(supplier_id) ORDER BY period_end DESC")


@app.get("/requisitions/{requisition_id}/anomalies", response_model=AnomalyDetectionResult)
def anomalies(requisition_id: str):
    require_requisition(requisition_id)
    return PriceAnomalyAgent(settings.database_path).execute(requisition_id)


@app.get("/requisitions/{requisition_id}/anomaly-screening", response_model=AnomalyDetectionResult | None)
def latest_anomaly_screening(requisition_id: str):
    require_requisition(requisition_id)
    rows = read_rows("""
        SELECT output_summary_json FROM agent_execution_logs
        WHERE agent_name='standalone_price_screening' AND status='succeeded'
          AND json_extract(output_summary_json, '$.requisition_id')=?
        ORDER BY created_at DESC, rowid DESC LIMIT 1
    """, (requisition_id,))
    return json.loads(rows[0]["output_summary_json"]) if rows else None


@app.post("/requisitions/{requisition_id}/anomaly-screening", response_model=AnomalyDetectionResult)
def save_anomaly_screening(requisition_id: str):
    require_requisition(requisition_id)
    tick = perf_counter()
    result = PriceAnomalyAgent(settings.database_path).execute(requisition_id)
    payload = json.dumps(result, sort_keys=True)
    screening_id = str(uuid5(NAMESPACE_URL, "procureai:anomaly-screening:" + payload))
    with connection(settings.database_path) as db:
        persist_findings(db, result, screening_id=screening_id)
        db.execute("""
            INSERT INTO agent_execution_logs VALUES (?,?,'standalone_price_screening','succeeded',?,NULL,?,?)
            ON CONFLICT(execution_id) DO UPDATE SET created_at=excluded.created_at,
                duration_ms=excluded.duration_ms
        """, (screening_id, screening_id, int((perf_counter() - tick) * 1000), payload,
              datetime.now(timezone.utc).isoformat()))
    return result


@app.post("/policies/search", response_model=PolicyAnswer)
def policy_search(request: PolicyRequest):
    global last_policy_run
    try:
        result = PolicyRAGAgent(settings.database_path).execute(request.question, [turn[:2000] for turn in request.history])
        if result["provider"] != "none":
            last_policy_run = {"provider": result["provider"], "embedding_backend": result["embedding_backend"],
                               "provider_fallback": result.get("provider_fallback", False),
                               "model": settings.gemini_model if result["provider"] == "gemini" else None}
        return result
    except Exception as exc:
        log.warning("Policy search failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Policy evidence unavailable") from None


def recommendation_rows(pending=False, limit=100):
    predicate = "WHERE review_status='pending'" if pending else ""
    return read_rows(f"SELECT * FROM procurement_recommendations {predicate} "
                     "ORDER BY created_at DESC LIMIT ?", (limit,))


@app.get("/recommendations", response_model=list[Recommendation])
def recommendations(limit: int = Query(default=100, ge=1, le=500)):
    rows = recommendation_rows(limit=limit)
    for row in rows:
        row["details"] = json.loads(row.pop("details_json"))
    return rows


@app.get("/reviews")
def reviews():
    return read_rows("SELECT * FROM procurement_recommendations WHERE review_status='pending' ORDER BY created_at DESC")


@app.get("/review-history", response_model=list[ReviewRecord])
def review_history(limit: int = Query(default=100, ge=1, le=500)):
    return read_rows("SELECT * FROM human_review_records ORDER BY created_at DESC LIMIT ?", (limit,))


@app.get("/execution-logs", response_model=list[ExecutionRecord])
def execution_logs(workflow_id: UUID | None = None, limit: int = Query(default=100, ge=1, le=500)):
    rows = read_rows("SELECT * FROM agent_execution_logs WHERE (? IS NULL OR workflow_id=?) "
                     "ORDER BY created_at DESC LIMIT ?", (str(workflow_id) if workflow_id else None,
                                                         str(workflow_id), limit))
    for row in rows:
        raw = row.pop("output_summary_json")
        try:
            row["output"] = json.loads(raw)
        except json.JSONDecodeError:
            row["output"] = {"legacy_summary": raw}
    return rows


@app.post("/documents/{document_id}/review", response_model=ReviewDecision, response_model_exclude_none=True)
def review_extraction(document_id: UUID, request: ReviewRequest):
    with connection(settings.database_path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT extraction_id, d.status FROM document_extractions e JOIN documents d USING(document_id)
            WHERE e.document_id=? ORDER BY e.created_at DESC LIMIT 1
        """, (str(document_id),)).fetchone()
        if not row:
            raise HTTPException(404, "Extraction not found")
        if row["status"] == "rejected":
            raise HTTPException(409, "Document was already rejected")
        status = {"approved": "extracted", "rejected": "rejected", "needs_changes": "needs_review"}
        db.execute("UPDATE documents SET status=? WHERE document_id=?", (status[request.action], str(document_id)))
        save_review(db, request, extraction_id=row["extraction_id"])
    return {"document_id": document_id, "extraction_id": row["extraction_id"], "review_status": request.action}


def save_review(db, request, recommendation_id=None, extraction_id=None):
    created = datetime.now(timezone.utc).isoformat()
    db.execute("INSERT INTO agent_execution_logs VALUES (?,?,?,?,?,?,?,?)",
               (str(uuid4()), str(uuid4()), "human_review", "succeeded", None, None,
                json.dumps({"recommendation_id": recommendation_id, "extraction_id": extraction_id,
                            "decision": request.action}), created))
    db.execute("INSERT INTO human_review_records VALUES (?,?,?,?,?,?,?)",
               (str(uuid4()), recommendation_id, extraction_id, request.action, request.reviewer,
                request.comments, datetime.now(timezone.utc).isoformat()))


@app.post("/reviews/{recommendation_id}", response_model=ReviewDecision, response_model_exclude_none=True)
def review(recommendation_id: UUID, request: ReviewRequest):
    with connection(settings.database_path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT review_status,requisition_id,selected_quote_id,outcome FROM procurement_recommendations WHERE recommendation_id=?",
                         (str(recommendation_id),)).fetchone()
        if not row:
            raise HTTPException(404, "Recommendation not found")
        if row["review_status"] != "pending":
            raise HTTPException(409, "Recommendation already has a final decision")
        lifecycle = db.execute("SELECT status FROM requisition_lifecycle WHERE requisition_id=?",
                               (row["requisition_id"],)).fetchone()
        if lifecycle:
            if lifecycle["status"] != "under_review":
                raise HTTPException(409, "Requisition is no longer under review")
            if request.action == "approved" and not row["selected_quote_id"]:
                raise HTTPException(422, "Approval requires a full-scope eligible quotation")
            if request.action == "approved" and row["outcome"] != "RECOMMENDED" and not (request.comments or "").strip():
                raise HTTPException(422, "Explain why the flagged recommendation is being approved")
            if request.action == "approved":
                selected = db.execute("SELECT valid_until FROM quotes WHERE quote_id=?",
                                      (row["selected_quote_id"],)).fetchone()
                if not selected or selected["valid_until"] < date.today().isoformat():
                    raise HTTPException(409, "The selected quotation has expired")
                requirements = workspace.required_approval_roles(db, row["requisition_id"], row["selected_quote_id"])
                signed = db.execute("SELECT role,reviewer FROM recommendation_signoffs WHERE recommendation_id=?",
                                    (str(recommendation_id),)).fetchall()
                remaining = [role for role in requirements["roles"] if role not in {item["role"] for item in signed}]
                if request.role not in remaining:
                    raise HTTPException(422, "Select a required approval role that has not signed off")
                if any(item["reviewer"].casefold() == request.reviewer.casefold() for item in signed):
                    raise HTTPException(409, "Each approval role requires a different reviewer")
                db.execute("INSERT INTO recommendation_signoffs VALUES (?,?,?,?)",
                           (str(recommendation_id), request.role, request.reviewer, workspace.utc_now()))
                workspace.audit(db, "approval_signoff", str(recommendation_id), request.role)
                remaining.remove(request.role)
                if remaining:
                    save_review(db, request, recommendation_id=str(recommendation_id))
                    return {"recommendation_id": recommendation_id, "review_status": "pending",
                            "remaining_roles": remaining}
            status = "submitted" if request.action == "needs_changes" else request.action
            legacy = {"submitted": "submitted", "approved": "approved", "rejected": "cancelled"}[status]
            db.execute("UPDATE requisition_lifecycle SET status=?,updated_at=? WHERE requisition_id=?",
                       (status, workspace.utc_now(), row["requisition_id"]))
            db.execute("UPDATE requisitions SET status=? WHERE requisition_id=?", (legacy, row["requisition_id"]))
            if request.action == "needs_changes":
                db.execute("UPDATE procurement_recommendations SET review_status='rejected' WHERE recommendation_id=?",
                           (str(recommendation_id),))
        if request.action != "needs_changes":
            db.execute("UPDATE procurement_recommendations SET review_status=? WHERE recommendation_id=?",
                       (request.action, str(recommendation_id)))
        save_review(db, request, recommendation_id=str(recommendation_id))
    return {"recommendation_id": recommendation_id, "review_status": request.action}
