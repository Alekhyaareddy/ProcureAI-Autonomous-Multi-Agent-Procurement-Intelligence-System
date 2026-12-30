"""Acceptance tests against generated quotations and an isolated database."""
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import chromadb
import requests
import uvicorn
from openpyxl import load_workbook
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from procureai.agents.policy_rag import PolicyRAGAgent
from procureai.config import settings
from procureai.data.generate_documents import DEFAULT_DB, DEFAULT_OUTPUT
from procureai.db.connection import connection
from procureai.db.migrations.runner import apply_migrations
from procureai.llm.gemini import GeminiProvider
from procureai.llm.provider import ProviderUnavailable
from procureai.documents.validation import validate_financial_line
from procureai.api.main import app


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(temp)
        self.database = root / "acceptance.sqlite"
        with connection(DEFAULT_DB, readonly=True) as source, sqlite3.connect(self.database) as target:
            source.backup(target)
        target.close()
        self.storage = root / "uploads"
        config = replace(settings, database_path=self.database, document_storage_path=self.storage,
                         chroma_path=root / "chroma", llm_provider="mock", gemini_api_key=None)
        for module in ("procureai.api.main", "procureai.agents.policy_rag", "procureai.llm.factory"):
            self.enterContext(patch(f"{module}.settings", config))
        vector_client = chromadb.EphemeralClient()
        self.enterContext(patch("procureai.agents.policy_rag.chromadb.PersistentClient",
                                return_value=vector_client))
        self.client = self.enterContext(TestClient(app))
        manifest = json.loads((DEFAULT_OUTPUT / "manifest.json").read_text())
        self.requisition_id = "REQ-00005"
        documents = [item for item in manifest["documents"]
                     if item["requisition_id"] == self.requisition_id]
        self.samples = [next(item for item in documents if item["format"] == fmt) for fmt in ("pdf", "xlsx")]

    def upload(self, item):
        path = DEFAULT_OUTPUT / item["filename"]
        return self.client.post("/documents/upload?synthetic=true", files={"file": (path.name, path.read_bytes())})

    def start_server(self):
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(setattr, server, "should_exit", True)
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(requests.get(f"{base_url}/health", timeout=5).status_code, 200)
        self.enterContext(patch.dict(os.environ, {"API_BASE_URL": base_url}))

    def test_api_and_streamlit_acceptance(self):
        self.start_server()
        ui = AppTest.from_file("streamlit_app.py", default_timeout=30).run()
        self.assertEqual(len(ui.metric), 6)
        ui.sidebar.radio[0].set_value("Document Management").run()
        self.assertEqual(self.client.get("/docs").status_code, 200)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.post("/documents/upload", files={"file": ("bad.pdf", b"invalid")}).status_code, 400)
        uploaded = []
        for item in self.samples:
            path = DEFAULT_OUTPUT / item["filename"]
            mime = ("application/pdf" if path.suffix == ".pdf" else
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            ui.file_uploader[0].set_value((path.name, path.read_bytes(), mime))
            ui.checkbox[0].set_value(True)
            ui.run()
            ui.button[0].click().run()
            self.assertFalse(ui.error)
            self.assertFalse(ui.exception)
            result = ui.session_state["uploaded_extraction"]
            self.assertEqual(result["status"], "complete", result["issues"])
            self.assertTrue(result["document"]["synthetic"])
            uploaded.append(result["document"]["document_id"])
            details = self.client.get(f"/documents/{uploaded[-1]}").json()
            self.assertEqual(details["quote_links"][0]["quote_id"], item["quote_id"])
            evidence = self.client.get(f"/documents/{uploaded[-1]}/extraction").json()
            self.assertEqual(evidence["extraction_id"], result["extraction_id"])
            field = evidence["quotation"]["lines"][0]["line_total"]
            self.assertIsInstance(field["validated_value"], int)
            self.assertTrue(field["source_references"])
            total = evidence["quotation"]["quotation_total"]
            self.assertEqual(total["validation_status"], "valid")
            self.assertTrue(total["source_references"])
        self.assertEqual(self.upload(self.samples[0]).status_code, 409)
        self.assertEqual(len(list(self.storage.iterdir())), 2)
        self.assertEqual(self.client.post("/workflows/run", json={"requisition_id": "missing"}).status_code, 404)
        prefix = f"/requisitions/{self.requisition_id}"
        self.assertTrue(self.client.get(prefix + "/suppliers").json()["rankings"])
        self.assertEqual(self.client.get(prefix + "/anomalies").json()["model_version"], "isolation-forest-v1")
        self.assertEqual(self.client.get("/supplier-performance").status_code, 200)
        self.assertTrue(self.client.post("/policies/search", json={"question": "Competitive quotations"}).json()["sources"])
        self.assertEqual(self.client.post("/policies/search", json={"question": " "}).status_code, 422)

        for page in ("Document Management", "Quotation Comparison", "Supplier Intelligence",
                     "Anomaly Detection", "Policy Intelligence", "AI Agent Activity"):
            ui.sidebar.radio[0].set_value(page).run()
            self.assertFalse(ui.exception, page)
            if page == "Anomaly Detection":
                ui.button[0].click().run()
            if page == "Policy Intelligence":
                ui.chat_input[0].set_value("Competitive quotations").run()
                self.assertEqual(len(ui.chat_message), 2)
            self.assertFalse(ui.error, page)
        for page in ("Requisitions", "Procurement Analytics", "Reports & Exports", "Audit Logs",
                     "Settings", "Procurement Assistant"):
            ui.sidebar.radio[0].set_value(page).run()
            self.assertFalse(ui.exception, page)
            self.assertFalse(ui.error, page)
        ui.sidebar.radio[0].set_value("Procurement Recommendations").run()
        ui.selectbox[0].set_value(self.requisition_id)
        ui.multiselect[0].set_value(uploaded)
        ui.button[0].click().run()
        self.assertTrue(ui.success, ui.error)
        recommendation = self.client.get("/recommendations?limit=1").json()[0]
        evidence = recommendation["details"]["evidence"]
        self.assertEqual([doc["document_id"] for doc in evidence["documents"]], uploaded)
        self.assertTrue(all(doc["match_status"] == "confirmed" for doc in evidence["documents"]), evidence)
        self.assertTrue(evidence["policy_sources"])
        self.assertTrue(evidence["anomaly_findings"])
        self.assertEqual(recommendation["review_status"], "pending")
        recommendation_id = recommendation["recommendation_id"]
        review_url = f"/reviews/{recommendation_id}"
        self.assertEqual(self.client.post(review_url, json={"reviewer": "   ", "action": "approved"}).status_code, 422)
        self.assertEqual(self.client.post(review_url,
            json={"reviewer": "Acceptance reviewer", "action": "needs_changes"}).status_code, 200)
        ui.sidebar.radio[0].set_value("Human Review and Execution History").run()
        ui.text_input[0].set_value("Acceptance reviewer")
        ui.text_area[0].set_value("Reviewed source evidence")
        ui.button[0].click().run()
        self.assertTrue(ui.success, ui.error)
        ui.sidebar.radio[0].set_value("Human Review and Execution History").run()
        ui.text_input[-1].set_value(evidence["workflow_id"]).run()
        for name in ("Requisition analysis", "Quotation analysis", "Supplier evaluation",
                     "Price anomaly detection", "Policy intelligence", "Procurement recommendation"):
            self.assertTrue(any(name in entry.label and "Completed" in entry.label for entry in ui.expander), name)
        self.assertFalse(ui.exception)

        self.assertEqual(self.client.post(review_url, json={"reviewer": "Reviewer", "action": "rejected"}).status_code, 409)
        history = self.client.get("/review-history").json()
        self.assertEqual([row["action"] for row in history[:2]], ["approved", "needs_changes"])
        logs = self.client.get("/execution-logs", params={"workflow_id": evidence["workflow_id"]}).json()
        self.assertTrue(all(row["status"] == "succeeded" for row in logs), logs)
        with connection(self.database, readonly=True) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            persisted_findings = db.execute(
                "SELECT count(*) FROM anomaly_results WHERE json_extract(explanation_json, '$.workflow_id')=?",
                (evidence["workflow_id"],)).fetchone()[0]
            self.assertEqual(persisted_findings, len(evidence["anomaly_findings"]))
            self.assertEqual(db.execute("SELECT review_status FROM procurement_recommendations "
                                        "WHERE recommendation_id=?", (recommendation_id,)).fetchone()[0], "approved")
            self.assertEqual(db.execute("SELECT count(*) FROM quotes").fetchone()[0], 158)
        self.assertEqual(apply_migrations(self.database), [])
        self.assertEqual(apply_migrations(self.database), [])

    def test_malformed_workbook_is_reviewable_without_overwriting_quotes(self):
        sample = next(item for item in self.samples if item["format"] == "xlsx")
        workbook = load_workbook(DEFAULT_OUTPUT / sample["filename"])
        workbook["Quote Lines"]["D2"] = "not a quantity"
        workbook["Quote Lines"]["L2"] = None
        payload = BytesIO()
        workbook.save(payload)
        workbook.close()
        upload = self.client.post("/documents/upload", files={"file": (sample["filename"], payload.getvalue())})
        self.assertEqual(upload.status_code, 201, upload.text)
        result = upload.json()
        self.assertEqual(result["status"], "needs_review")
        quantity = result["quotation"]["lines"][0]["quantity"]
        self.assertEqual(quantity["source_references"][0]["cell_reference"], "D2")
        self.assertEqual(quantity["validation_status"], "ambiguous")
        self.assertIn("MISSING_LINE_FIELD", {issue["code"] for issue in result["issues"]})
        document_id = result["document"]["document_id"]
        decision = {"reviewer": "Acceptance reviewer", "action": "rejected"}
        response = self.client.post(f"/documents/{document_id}/review", json=decision)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get(f"/documents/{document_id}").json()["status"], "rejected")
        self.assertEqual(self.client.get("/review-history").json()[0]["action"], "rejected")
        with connection(self.database, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM quotes").fetchone()[0], 158)

    def test_malformed_numbered_quotation_remains_reviewable_without_gemini(self):
        from procureai.documents.agent import DocumentIntelligenceAgent
        from procureai.documents.evidence import ParsedDocument
        from procureai.documents.ingestion import DocumentIngestor
        from procureai.documents.normalization import parse_money_to_paise
        from test_document_ingestion import valid_pdf_bytes

        metadata = DocumentIngestor(self.storage).ingest(
            BytesIO(valid_pdf_bytes()), "malformed.pdf", "application/pdf")
        parsed = ParsedDocument(str(metadata.document_id), "malformed.pdf", "pdf")
        parsed.page_text[1] = (
            "SUPPLIER QUOTATION 1 OF 2\nSample Supplier\nQuotation No.: QA-001 | Date: invalid\n"
            "Currency: INR\nTEST-LAP-014 Laptop several Rs.62,000.00 Rs.310,000.00\n"
            "Payment terms: Net 30 days\n"
        )
        with patch("procureai.documents.agent.PdfExtractor.extract", return_value=parsed), patch(
                "procureai.documents.agent.get_provider", side_effect=ProviderUnavailable("offline")) as provider:
            result = DocumentIntelligenceAgent(self.database, self.storage).extract(metadata)
        provider.assert_not_called()
        self.assertEqual(result.status, "needs_review")
        self.assertEqual(result.quotation.payment_terms.validated_value, "Net 30 days")
        self.assertEqual(result.quotation.lines[0].quantity.validation_status, "ambiguous")
        self.assertEqual(result.quotation.quotation_date.validation_status, "ambiguous")
        self.assertIn("SOURCE_PARSER_WARNING", {issue.code for issue in result.issues})
        self.assertEqual(parse_money_to_paise("Rs. 62,000"), 6200000)
        self.assertEqual(parse_money_to_paise("\u20b962,000"), 6200000)

    def test_original_supplier_pdf_reprocesses_and_persists_structured_lines(self):
        with connection(self.database, readonly=True) as db:
            document = db.execute("SELECT document_id,storage_key FROM documents WHERE "
                                  "source_filename='ProcureAI_Test_Supplier_Quotation.pdf'").fetchone()
        if not document:
            self.skipTest("Original supplier quotation is not registered in this checkout")
        source = settings.document_storage_path / document["storage_key"]
        self.storage.mkdir(exist_ok=True)
        (self.storage / source.name).write_bytes(source.read_bytes())
        doc_id = document["document_id"]
        with connection(self.database) as db:
            db.execute("UPDATE documents SET status='needs_review' WHERE document_id=?", (doc_id,))

        response = self.client.post(f"/documents/{doc_id}/reprocess")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "complete", result["issues"])
        self.assertEqual(self.client.get(f"/documents/{doc_id}/extraction").json(), result)
        self.assertEqual(self.client.post(f"/documents/{doc_id}/reprocess").status_code, 409)
        expected = {
            "supplier_name": "NORTHSTAR TECHNOLOGIES", "supplier_identifier": "29AABCN4821K1Z7",
            "quotation_number": "NST/QTN/2026/118", "quotation_date": "2026-11-29",
            "valid_until": "2026-12-15", "currency": "INR", "payment_terms": "Net 30 days",
            "subtotal": 57750000, "discount": 577500, "taxable_amount": 57172500,
            "gst_amount": 10291050, "shipping": 200000, "quotation_total": 67663550,
        }
        quote = result["quotation"]
        for key, value in expected.items():
            self.assertEqual(quote[key]["validated_value"], value, key)
            self.assertEqual(quote[key]["source_references"][0]["page_number"], 1)
        keys = ("sku", "description", "quantity", "unit", "unit_price", "line_total")
        self.assertEqual([tuple(line[key]["validated_value"] for key in keys) for line in quote["lines"]], [
            ("HW-LAP-014", "Business Laptop, Intel Core i5, 16 GB RAM, 512 GB SSD, 14-inch display",
             10, "Each", 5200000, 52000000),
            ("HW-MON-022", "LED Monitor, 24-inch, Full HD, HDMI connectivity", 5, "Each", 1150000, 5750000),
        ])
        with connection(self.database, readonly=True) as db:
            extraction_id = result["extraction_id"]
            fields = dict(db.execute("SELECT field_path,validated_value_json FROM document_field_values "
                                     "WHERE extraction_id=?", (extraction_id,)))
            self.assertEqual(json.loads(fields["lines[0].line_total"]), 52000000)
            self.assertEqual(json.loads(fields["quotation_total"]), 67663550)
            link = db.execute("SELECT extracted_quotation_number,match_status FROM document_quote_links "
                              "WHERE extraction_id=?", (extraction_id,)).fetchone()
            self.assertEqual(tuple(link), ("NST/QTN/2026/118", "unmatched"))
        workflow = self.client.post("/workflows/run", json={"requisition_id": "REQ-00001", "document_id": doc_id})
        self.assertEqual(workflow.status_code, 200, workflow.text)
        decision = workflow.json()["agents"]["procurement_decision"]
        self.assertEqual(decision["outcome"], "NEEDS_HUMAN_REVIEW")
        self.assertIsNone(decision["selected_quote_id"])
        self.assertIsNone(decision["selected_supplier_id"])
        self.assertTrue(decision["human_review_required"])
        self.assertEqual(decision["line_quote_counts"], {"REQ-00001-L01": 2, "REQ-00001-L02": 2})
        self.assertEqual(decision["minimum_quote_count"], 2)
        self.assertEqual([item["weighted_score"] for item in decision["alternatives"]], [93.85, 90.77, 33.08, 27.69])
        evidence = decision["evidence"]["documents"][0]
        self.assertEqual(evidence["match_status"], "unmatched")
        self.assertIsNone(evidence["quote_id"])
        self.assertIn("SKUs outside REQ-00001: HW-LAP-014, HW-MON-022", evidence["match_reasons"])

    def test_registered_supplier_reference_verifies_exact_document_lines(self):
        from procureai.documents.matching import match_quotation

        response = self.upload(self.samples[0])
        self.assertEqual(response.status_code, 201, response.text)
        quote = response.json()["quotation"]
        supplier = quote["supplier_identifier"]["validated_value"]
        quote_id = quote["quotation_number"]["validated_value"]
        reference = "TEST/EXTERNAL/001"
        gstin = "29AAAAA0000A1Z1"
        with connection(self.database) as db:
            db.execute("UPDATE suppliers SET profile_json=json_set(profile_json,'$.gstin',?) WHERE supplier_id=?",
                       (gstin, supplier))
            db.execute("INSERT INTO supplier_quotation_references VALUES (?,?,?)", (quote_id, supplier, reference))
            quote["supplier_identifier"]["validated_value"] = "GSTIN: " + gstin
            quote["quotation_number"]["validated_value"] = reference
            matched = match_quotation(db, quote, "complete", self.requisition_id)
            self.assertEqual((matched["quote_id"], matched["match_status"]), (quote_id, "confirmed"))
            line = quote["lines"][0]
            for field, incompatible in (("sku", "UNRELATED-001"), ("specification", "{}"),
                                        ("quantity", 10001), ("unit", "pallet"), ("unit_price", 1)):
                with self.subTest(field=field):
                    original = line[field]["validated_value"]
                    line[field]["validated_value"] = incompatible
                    self.assertEqual(match_quotation(db, quote, "complete", self.requisition_id)["match_status"],
                                     "candidate")
                    line[field]["validated_value"] = original
            quote["currency"]["validated_value"] = "USD"
            self.assertEqual(match_quotation(db, quote, "complete", self.requisition_id)["match_status"], "candidate")
            quote["currency"]["validated_value"] = "INR"
            db.execute("UPDATE suppliers SET profile_json=json_set(profile_json,'$.gstin',?) WHERE supplier_id!=?",
                       (gstin, supplier))
            self.assertEqual(match_quotation(db, quote, "complete", self.requisition_id)["match_status"], "unmatched")

    def test_recommendation_uses_performance_and_excludes_late_full_scope_offer(self):
        from procureai.agents.procurement_decision import ProcurementDecisionAgent
        from procureai.agents.supplier_evaluation import SupplierEvaluationAgent

        requisition = "REQ-00008"
        with connection(self.database) as db:
            db.execute("DELETE FROM supplier_performance WHERE supplier_id IN ('SUP-001','SUP-003')")
            db.execute("""INSERT INTO supplier_performance
                (performance_id,supplier_id,quality_pass_rate,reliability_score,data_status,created_at)
                VALUES ('test-performance','SUP-001',0.90,0.80,'available','2024-05-01')""")
            db.execute("UPDATE quote_lines SET lead_days=30 WHERE quote_id='QTE-REQ-00008-SUP-001'")
        ranking = SupplierEvaluationAgent(self.database).execute(requisition)
        best, other = ranking["rankings"]
        self.assertEqual(ranking["weight_config"], {"price": .40, "delivery": .25, "quality": .20, "reliability": .15})
        self.assertEqual((best["supplier_id"], best["weighted_score"], best["score_coverage"]), ("SUP-001", 80.0, 1.0))
        self.assertEqual((other["supplier_id"], other["weighted_score"], other["score_coverage"]), ("SUP-003", 32.31, .65))
        decision = ProcurementDecisionAgent(self.database).execute(requisition, ranking)
        self.assertEqual(decision["selected_quote_id"], "QTE-REQ-00008-SUP-003")
        self.assertTrue(decision["human_review_required"])

    def test_original_pdf_pack_reprocesses_and_attaches_independent_quotations(self):
        from procureai.documents.normalization import calculate_quote_line
        from procureai.config import settings as original_settings
        with connection(self.database, readonly=True) as db:
            document = db.execute("SELECT document_id,storage_key,status FROM documents "
                                  "WHERE source_filename='ProcureAI_Test_Quotations.pdf'").fetchone()
        if not document:
            self.skipTest("Original user-supplied quotation pack is not registered in this checkout")
        source = original_settings.document_storage_path / document["storage_key"]
        self.assertTrue(source.is_file())
        doc_id = document["document_id"]
        self.storage.mkdir(exist_ok=True)
        (self.storage / source.name).write_bytes(source.read_bytes())
        with connection(self.database) as db:
            before = db.execute("SELECT count(*) FROM document_extractions WHERE document_id=?", (doc_id,)).fetchone()[0]
            db.execute("UPDATE documents SET status='needs_review' WHERE document_id=?", (doc_id,))
        with patch("procureai.documents.agent.get_provider", side_effect=ProviderUnavailable("offline")):
            reply = self.client.post(f"/documents/{doc_id}/reprocess")
        self.assertEqual(reply.status_code, 200, reply.text)
        result = reply.json()
        self.assertEqual(result["status"], "complete", result["issues"])
        self.assertIsNone(result["quotation"])
        quotes = result["quotations"]
        self.assertEqual(len(quotes), 3)
        expected = [
            ("Aster Office Technologies Pvt. Ltd.", "AOT/2026/118", "2026-12-15", "Net 30 days",
             "7 business days", "3 years onsite", 6200000, 310000, 5524200, 150000, 36364200),
            ("BluePeak Systems India Pvt. Ltd.", "BPS/QUO/2641", "2026-12-12", "50% advance, 50% on delivery",
             "5 business days", "3 years carry-in", 6450000, 322500, 5746950, 0, 37674450),
            ("Cedarwave Infotech Pvt. Ltd.", "CWI/2026-27/077", "2026-12-20", "Net 15 days",
             "12 business days", "1 year onsite", 5980000, 299000, 5328180, 250000, 35179180),
        ]
        def values(data, fields):
            return tuple(data[key]["validated_value"] for key in fields)
        for page, (quote, row) in enumerate(zip(quotes, expected, strict=True), start=2):
            self.assertEqual(values(quote, ("supplier_name","quotation_number","valid_until","payment_terms",
                                            "delivery","warranty")), row[:6])
            self.assertEqual(values(quote, ("quotation_date","currency","quotation_total")), ("2026-11-27","INR",row[-1]))
            self.assertEqual(len(quote["lines"]), 1)
            line = quote["lines"][0]
            self.assertEqual(values(line, ("sku","quantity","gst_rate_basis_points")), ("TEST-LAP-014",5,1800))
            self.assertEqual(values(line, ("unit_price","discount","gst_amount","shipping","line_total")), row[6:])
            self.assertEqual(calculate_quote_line(quantity=5, unit_price_paise=row[6], discount_paise=row[7],
                                                  gst_rate_basis_points=1800, shipping_paise=row[9])["line_total_paise"], row[-1])
            self.assertEqual(line["unit_price"]["source_references"][0]["page_number"], page)
            self.assertEqual(line["gst_amount"]["source_references"][0]["page_number"], page)
        self.assertEqual(self.client.get(f"/documents/{doc_id}/extraction").json()["extraction_id"], result["extraction_id"])
        self.assertEqual(self.client.post(f"/documents/{doc_id}/reprocess").status_code, 409)
        with connection(self.database, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM document_extractions WHERE document_id=?", (doc_id,)).fetchone()[0], before+1)
            self.assertEqual(db.execute("SELECT count(*) FROM quotes").fetchone()[0], 158)
        studio = self.client.post("/workflows/run", json={"requisition_id": self.requisition_id, "document_ids":[doc_id]})
        self.assertEqual(studio.status_code, 200, studio.text)
        self.assertEqual(len(studio.json()["agents"]["document_intelligence"]["quotations"]), 3)
        self.assertIn("no verified match", " ".join(studio.json()["agents"]["procurement_decision"]["warnings"]))

    def test_standalone_anomaly_screening_persists_and_deduplicates(self):
        path = f"/requisitions/{self.requisition_id}/anomaly-screening"
        first = self.client.post(path)
        self.assertEqual(first.status_code, 200, first.text)
        result = first.json()
        self.assertGreater(result["screened_count"], 0)
        self.assertTrue(result["findings"])
        self.assertEqual(self.client.get(path).json(), result)
        self.assertEqual(self.client.post(path).json(), result)
        with connection(self.database, readonly=True) as db:
            rows = db.execute("SELECT anomaly_score,severity,explanation_json FROM anomaly_results "
                              "WHERE json_extract(explanation_json, '$.screening_id') IS NOT NULL").fetchall()
            self.assertEqual(len(rows), len(result["findings"]))
            details = json.loads(rows[0]["explanation_json"])
            self.assertEqual(details["screened_count"], result["screened_count"])
            self.assertTrue(all(details[key] for key in ("quote_id", "supplier_id", "sku", "explanation")))
            self.assertEqual(self.client.get("/overview").json()["anomalies"], db.execute(
                "SELECT count(DISTINCT quote_line_id) FROM anomaly_results WHERE is_anomaly=1").fetchone()[0])

    def test_standalone_anomaly_screening_rolls_back_when_save_fails(self):
        from procureai.agents.price_anomaly import persist_findings

        def fail_after_insert(db, result, **kwargs):
            persist_findings(db, result, **kwargs)
            raise RuntimeError("Simulated storage failure")

        with patch("procureai.api.main.persist_findings", side_effect=fail_after_insert):
            client = TestClient(app, raise_server_exceptions=False)
            path = f"/requisitions/{self.requisition_id}/anomaly-screening"
            self.assertEqual(client.post(path).status_code, 500)
            self.assertIsNone(client.get(path).json())
        with connection(self.database, readonly=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM anomaly_results WHERE "
                "json_extract(explanation_json, '$.screening_id') IS NOT NULL").fetchone()[0], 0)

    def test_gemini_success_policy_answer_keeps_citation(self):
        from types import SimpleNamespace
        with patch("google.genai.Client") as sdk:
            sdk.return_value.models.generate_content.return_value = SimpleNamespace(
                text="Here is what the policy requires.")
            provider = GeminiProvider(api_key="unit-test-placeholder", model_name="test-model")
            result = PolicyRAGAgent(self.database, provider=provider, client=chromadb.EphemeralClient()).execute(
                "When is approval required?")
        self.assertEqual(result["provider"], "gemini")
        self.assertFalse(result["provider_fallback"])
        self.assertIn("[POL-APPROVAL-001]", result["answer"])
        self.assertTrue(result["answer"].startswith("Here is what the policy requires."))
        self.assertEqual(sdk.return_value.models.generate_content.call_args.kwargs["model"], "test-model")
        self.assertEqual(sdk.call_args.kwargs["http_options"]["retry_options"]["attempts"], 2)

    def test_dashboard_reconciles_counts_and_historical_validity(self):
        summary = self.client.get("/overview").json()
        analytics = self.client.get("/overview/analytics").json()
        directory = self.client.get("/supplier-directory").json()
        with connection(self.database, readonly=True) as db:
            for key, table in (("requisitions", "requisitions"), ("suppliers", "suppliers"),
                               ("quotations", "quotes"), ("quotation_lines", "quote_lines")):
                self.assertEqual(summary[key], db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
            self.assertEqual(summary["documents_processed"], db.execute(
                "SELECT count(DISTINCT document_id) FROM document_extractions "
                "WHERE status IN ('complete','partial','needs_review')").fetchone()[0])
            self.assertEqual(summary["anomalies"], db.execute(
                "SELECT count(DISTINCT quote_line_id) FROM anomaly_results WHERE is_anomaly=1").fetchone()[0])
        self.assertEqual(len(directory), 10)
        self.assertEqual(sum(row["quotation_count"] for row in directory), summary["quotations"])
        for supplier in directory:
            supplier_id = supplier["supplier_id"]
            self.assertEqual(len(self.client.get(f"/supplier-directory/{supplier_id}/quotations").json()),
                             supplier["quotation_count"])
        self.assertEqual(sum(row["quotation_lines"] for row in analytics["activity"]), summary["quotation_lines"])
        self.assertEqual(sum(row["total"] for row in analytics["completion"]), summary["requisitions"])
        self.assertEqual(len(self.client.get("/reviews").json()), summary["pending_reviews"])
        prefix = f"/requisitions/{self.requisition_id}"
        lines = self.client.get(prefix + "/quotation-lines").json()
        self.assertTrue(lines)
        self.assertTrue(all(row["current_validity"] == "expired" for row in lines))
        screened = self.client.get(prefix + "/anomalies").json()
        self.assertEqual(screened["screened_count"], len(lines))
        self.assertTrue(screened["findings"])
        self.assertTrue(all(row["quote_line_id"] in {line["quote_line_id"] for line in lines}
                            for row in screened["findings"]))

    def test_recommendation_rejection_survives_reload(self):
        result = self.client.post("/workflows/run", json={"requisition_id": self.requisition_id})
        self.assertEqual(result.status_code, 200, result.text)
        recommendation = result.json()["recommendation_id"]
        response = self.client.post(f"/reviews/{recommendation}", json={
            "reviewer": "Audit reviewer", "action": "rejected", "comments": "Historical quote expired"})
        self.assertEqual(response.status_code, 200)
        history = self.client.get("/review-history").json()
        entry = next(row for row in history if row["recommendation_id"] == recommendation)
        self.assertEqual((entry["reviewer"], entry["action"], entry["comments"]),
                         ("Audit reviewer", "rejected", "Historical quote expired"))
        self.assertTrue(entry["created_at"])
        self.assertNotIn(recommendation, {row["recommendation_id"] for row in self.client.get("/reviews").json()})
        with connection(self.database, readonly=True) as db:
            self.assertEqual(db.execute("SELECT action,reviewer,comments,created_at FROM human_review_records "
                "WHERE review_id=?", (entry["review_id"],)).fetchone()[:],
                (entry["action"], entry["reviewer"], entry["comments"], entry["created_at"]))

    def test_policy_chat_answers_against_stored_rules(self):
        cases = [
            ("When does a purchase require human approval?", "POL-APPROVAL-001", "Every listed purchase band", []),
            ("What approval is needed for a purchase of \u20b92 lakh?", "POL-APPROVAL-001", "Department manager + Procurement", []),
            ("How many supplier quotations are required for \u20b98 lakh?", "POL-QUOTES-001", "at least 3", []),
            ("What happens if a supplier quotes in USD?", "POL-CURRENCY-001", "USD is outside", []),
            ("Can ProcureAI automatically approve a purchase?", "POL-HUMAN-001", "authorization requires a human decision", []),
            ("What about \u20b98 lakh?", "POL-QUOTES-001", "at least 3", ["How many supplier quotations are required?"]),
        ]
        for question, rule, phrase, history in cases:
            with self.subTest(question=question):
                response = self.client.post("/policies/search", json={"question": question, "history": history})
                self.assertEqual(response.status_code, 200, response.text)
                answer = response.json()
                self.assertFalse(answer["insufficient_context"])
                self.assertIn(phrase, answer["answer"])
                self.assertEqual([source["rule_id"] for source in answer["sources"]], [rule])
                self.assertIn(f"[{rule}]", answer["answer"])
                self.assertIn("Explicit rule:", answer["answer"])
                self.assertNotIn("{", answer["answer"] + answer["sources"][0]["text"])
                if rule == "POL-APPROVAL-001":
                    self.assertEqual(answer["tables"][0]["rows"][1][1], "Department manager + Procurement")
        greeting = self.client.post("/policies/search", json={"question": "Hi"}).json()
        self.assertTrue(greeting["answer"].startswith("Hi!"))
        self.assertEqual(greeting["sources"], [])
        unknown = self.client.post("/policies/search", json={"question": "What is the capital of France?"}).json()
        self.assertTrue(unknown["insufficient_context"])
        self.assertEqual(unknown["sources"], [])

    def test_gemini_error_is_redacted_and_policy_falls_back(self):
        with patch("google.genai.Client") as sdk:
            sdk.return_value.models.generate_content.side_effect = TimeoutError("private request context")
            provider = GeminiProvider(api_key="test-placeholder-key", model_name="test-model")
            with self.assertRaisesRegex(ProviderUnavailable, "^Gemini text request failed$"):
                provider.generate_text("Test policy")
            self.assertEqual(sdk.return_value.models.generate_content.call_args.kwargs["model"], "test-model")
            agent = PolicyRAGAgent(self.database, provider=provider, client=chromadb.EphemeralClient())
            result = agent.execute("Competitive quotations")
            self.assertEqual(result["provider"], "mock")
            self.assertTrue(result["provider_fallback"])
            self.assertTrue(result["sources"])
            self.assertNotIn("private request context", json.dumps(result))

    def test_mismatched_financial_values_are_flagged(self):
        issues = validate_financial_line(quantity=2, unit_price_paise=10000, discount_paise=1000,
            gst_rate_basis_points=1800, gst_amount_paise=1, shipping_paise=500, line_total_paise=1)
        self.assertEqual(len(issues), 2)

