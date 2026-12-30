"""Direct Python coordination of evidence, evaluation and advisory decisions."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from procureai.agents.workspace_analysis import RequisitionAnalysisAgent, QuotationAnalysisAgent
from procureai.agents.policy_rag import PolicyRAGAgent
from procureai.agents.price_anomaly import PriceAnomalyAgent, persist_findings
from procureai.agents.procurement_decision import ProcurementDecisionAgent
from procureai.agents.supplier_evaluation import SupplierEvaluationAgent
from procureai.db.connection import connection
from procureai.documents.matching import match_quotation

DEFAULT_POLICY_QUESTION = "How many comparable supplier quotations and approvals are required?"


class ProcurementOrchestrator:
    def __init__(self, database: Path, policy_agent=None):
        self.database = Path(database)
        self.supplier = SupplierEvaluationAgent(database)
        self.anomaly = PriceAnomalyAgent(database)
        self.decision = ProcurementDecisionAgent(database)
        self.policy = policy_agent

    def lookup_policy(self, question):
        return (self.policy or PolicyRAGAgent(self.database)).execute(question)

    def run(self, requisition_id: str, question: str | None = None,
            document_id: str | None = None, document_ids: list[str] | None = None,
            workflow_id: str | None = None):
        workflow_id, recommendation_id = workflow_id or str(uuid4()), str(uuid4())
        outputs = {}
        attachments = list(dict.fromkeys([*([document_id] if document_id else []), *(document_ids or [])]))
        evidence = []
        with connection(self.database, readonly=True) as db:
            if not db.execute("SELECT 1 FROM requisitions WHERE requisition_id=?", (requisition_id,)).fetchone():
                raise ValueError("Unknown requisition")
            lifecycle = db.execute("SELECT status FROM requisition_lifecycle WHERE requisition_id=?",
                                   (requisition_id,)).fetchone()
            if lifecycle and lifecycle["status"] != "submitted":
                raise ValueError("Workflow requires a submitted application requisition")
            quote_count = db.execute("SELECT count(*) FROM quotes WHERE requisition_id=?", (requisition_id,)).fetchone()[0]
            for attachment in attachments:
                record = db.execute("""
                    SELECT e.output_json, e.extraction_id, e.status AS extraction_status,
                           d.status, l.quote_id, l.match_status, q.requisition_id
                    FROM documents d JOIN document_extractions e USING(document_id)
                    LEFT JOIN document_quote_links l USING(extraction_id)
                    LEFT JOIN quotes q USING(quote_id)
                    WHERE d.document_id=? ORDER BY e.created_at DESC,e.rowid DESC LIMIT 1
                """, (attachment,)).fetchone()
                if not record:
                    raise ValueError("Document extraction not found")
                record = dict(record)
                if (record["match_status"] == "confirmed" and record["requisition_id"]
                        and record["requisition_id"] != requisition_id):
                    raise ValueError("Document belongs to a different requisition")
                extraction = json.loads(record["output_json"])
                if record["match_status"] == "rejected":
                    record["match_reasons"] = ["Document link was rejected during review"]
                elif extraction.get("quotation"):
                    record.update(match_quotation(
                        db, extraction["quotation"], record["extraction_status"], requisition_id))
                else:
                    record["match_reasons"] = ["Quotation pack has no verified match to a catalog quotation"]
                evidence.append(record)

        def stage(name, execute):
            started = datetime.now(timezone.utc).isoformat()
            tick = perf_counter()
            execution_id = str(uuid4())
            with connection(self.database) as db:
                db.execute("INSERT INTO agent_execution_logs VALUES (?,?,?,?,?,?,?,?)",
                           (execution_id, workflow_id, name, "started", None, None, "{}", started))
            try:
                result, status, error = execute(), "succeeded", None
            except Exception as exc:
                result, status, error = {"error": f"{name} unavailable"}, "failed", type(exc).__name__
            outputs[name] = result
            with connection(self.database) as db:
                db.execute("UPDATE agent_execution_logs SET status=?, duration_ms=?, error_code=?, "
                           "output_summary_json=? WHERE execution_id=?",
                           (status, int((perf_counter() - tick) * 1000), error, json.dumps(result), execution_id))
            return result

        if evidence:
            stage("document_intelligence", lambda: json.loads(evidence[0]["output_json"]))
            if len(evidence) > 1:
                stage("additional_document_evidence", lambda: {
                    "extractions": [json.loads(record["output_json"]) for record in evidence[1:]]
                })
        requirement = stage("requisition_analysis", lambda: RequisitionAnalysisAgent(self.database).execute(requisition_id))
        quotation = stage("quotation_analysis", lambda: QuotationAnalysisAgent(self.database).execute(requisition_id))
        supplier = stage("supplier_evaluation", lambda: self.supplier.execute(requisition_id))
        anomaly = stage("price_anomaly", lambda: self.anomaly.execute(requisition_id))
        policy = stage("policy_rag", lambda: self.lookup_policy(question or DEFAULT_POLICY_QUESTION))

        def recommend():
            decision = self.decision.execute(requisition_id, supplier, anomaly)
            blockers = []
            for attachment, record in zip(attachments, evidence):
                if record["status"] != "extracted" or record["match_status"] != "confirmed":
                    detail = ". ".join(record["match_reasons"]) or "Document requires review"
                    blockers.append(f"Attached document {attachment}: {detail}")
            if "error" in policy or policy.get("insufficient_context"):
                blockers.append("Policy retrieval requires manual verification")
            if requirement.get("missing") or "error" in requirement or "error" in quotation or quotation.get("invalid_totals"):
                blockers.append("Requisition or quotation evidence requires manual verification")
            if "error" in anomaly:
                blockers.append("Anomaly screening requires manual verification")
            if "error" in supplier:
                decision["outcome"] = "INSUFFICIENT_DATA"
                decision["explanation"] = "Supplier evaluation was unavailable."
            if blockers and decision["outcome"] == "RECOMMENDED":
                decision["outcome"] = "NEEDS_HUMAN_REVIEW"
            decision["warnings"].extend(blockers)
            decision["evidence"] = {
                "workflow_id": workflow_id,
                "document_id": attachments[0] if attachments else None,
                "extraction_id": evidence[0]["extraction_id"] if evidence else None,
                "document_quote_id": evidence[0]["quote_id"] if evidence else None,
                "documents": [{"document_id": attachment, "extraction_id": record["extraction_id"],
                               "quote_id": record["quote_id"], "match_status": record["match_status"],
                               "match_reasons": record["match_reasons"]}
                              for attachment, record in zip(attachments, evidence)],
                "policy_sources": policy.get("sources", []),
                "anomaly_findings": anomaly.get("findings", []),
            }
            return decision

        decision = stage("procurement_decision", recommend)
        with connection(self.database) as db:
            now = datetime.now(timezone.utc).isoformat()
            db.execute("BEGIN IMMEDIATE")
            if lifecycle:
                updated = db.execute("""UPDATE requisition_lifecycle SET status='under_review',updated_at=?
                    WHERE requisition_id=? AND status='submitted'""", (now, requisition_id))
                current_count = db.execute("SELECT count(*) FROM quotes WHERE requisition_id=?", (requisition_id,)).fetchone()[0]
                if not updated.rowcount or current_count != quote_count:
                    raise ValueError("Requisition or quotations changed during analysis")
                if "outcome" in decision:
                    db.execute("UPDATE requisitions SET status='in_review' WHERE requisition_id=?", (requisition_id,))
                else:
                    db.rollback()
                    raise RuntimeError("Recommendation stage failed")
            persist_findings(db, anomaly, workflow_id=workflow_id)
            if "outcome" in decision:
                db.execute("INSERT INTO procurement_recommendations VALUES (?,?,?,?,?,?,?,?)", (
                    recommendation_id, requisition_id, decision["outcome"],
                    decision.get("selected_quote_id"), json.dumps(decision), 1, "pending", now))
        if "outcome" not in decision:
            raise RuntimeError("Recommendation stage failed")
        return {"workflow_id": workflow_id, "recommendation_id": recommendation_id,
                "requisition_id": requisition_id, "agents": outputs,
                "human_authorization_required": True}
