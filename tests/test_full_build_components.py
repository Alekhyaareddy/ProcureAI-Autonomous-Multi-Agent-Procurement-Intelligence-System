"""Tests for new advisory components; no real Gemini call and no source-row edits."""
import hashlib, json, shutil, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from procureai.agents.price_anomaly import PriceAnomalyAgent
from procureai.agents.supplier_evaluation import SupplierEvaluationAgent
from procureai.agents.procurement_decision import ProcurementDecisionAgent
from procureai.documents.normalization import calculate_quote_line, parse_money_to_paise
from procureai.llm.mock import MockLLMProvider
from procureai.documents.models import QuoteExtraction
from procureai.data.generate_documents import generate, DEFAULT_DB
from procureai.documents.ingestion import DocumentIngestor
from procureai.documents.agent import DocumentIntelligenceAgent
from procureai.config import settings
from procureai.agents.policy_rag import PolicyRAGAgent
from fastapi.testclient import TestClient
from procureai.api.main import app
from procureai.orchestration.orchestrator import ProcurementOrchestrator

class FullBuildComponentTests(unittest.TestCase):
    def test_paise_and_gst_calculations_are_deterministic(self):
        self.assertEqual(parse_money_to_paise("INR 1,234.56"),123456)
        self.assertEqual(calculate_quote_line(quantity=2,unit_price_paise=10000,discount_paise=1000,gst_rate_basis_points=1800,shipping_paise=500)["line_total_paise"],22920)

    def test_mock_provider_returns_schema_valid_untrusted_extraction(self):
        result=MockLLMProvider().generate_structured("ignored",QuoteExtraction)
        self.assertEqual(result.lines,[])
        self.assertEqual(result.supplier_name.validation_status,"missing")

    def test_generated_pdf_xlsx_extractions_have_precise_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp)/"generated"; generate(DEFAULT_DB,output,count=1)
            manifest=json.loads((output/"manifest.json").read_text())
            upload=Path(tmp)/"uploads"; ingestor=DocumentIngestor(upload)
            agent=DocumentIntelligenceAgent(DEFAULT_DB,upload,MockLLMProvider())
            for item in manifest["documents"]:
                path=output/item["filename"]
                mime="application/pdf" if path.suffix==".pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                with path.open("rb") as stream: metadata=ingestor.ingest(stream,path.name,mime,synthetic=True)
                result=agent.extract(metadata)
                self.assertEqual(result.status,"complete",[i.message for i in result.issues])
                self.assertTrue(result.quotation.quotation_number.source_references)
                for line in result.quotation.lines:
                    self.assertTrue(line.sku.source_references)
                    self.assertEqual(line.line_total.validation_status,"valid")
                    if path.suffix==".xlsx":
                        self.assertEqual(line.sku.source_references[0].cell_reference,"A2")
                        self.assertEqual(line.quantity.source_references[0].cell_reference,"D2")

    def test_generated_document_bytes_are_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); a=root/"a"; b=root/"b"
            generate(DEFAULT_DB,a,count=1); generate(DEFAULT_DB,b,count=1)
            for name in sorted(x.name for x in a.iterdir() if x.suffix in (".pdf",".xlsx")):
                digest=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
                self.assertEqual(digest(a/name),digest(b/name),name)
            self.assertEqual((a/"manifest.json").read_bytes(),(b/"manifest.json").read_bytes())

    def test_persistence_is_additive_and_never_updates_quote_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); db=root/"test.sqlite"; shutil.copy2(DEFAULT_DB,db)
            output=root/"generated"; generate(DEFAULT_DB,output,count=1)
            path=output/"manifest.json"; item=json.loads(path.read_text())["documents"][0]; doc=output/item["filename"]
            store=root/"uploads"; ingestor=DocumentIngestor(store)
            with doc.open("rb") as stream: metadata=ingestor.ingest(stream,doc.name,"application/pdf",synthetic=True)
            agent=DocumentIntelligenceAgent(db,store,MockLLMProvider()); result=agent.extract(metadata); agent.persist(result)
            with closing(sqlite3.connect(db)) as copy, closing(sqlite3.connect(DEFAULT_DB)) as original:
                self.assertEqual(copy.execute("SELECT count(*) FROM documents").fetchone()[0],
                                 original.execute("SELECT count(*) FROM documents").fetchone()[0] + 1)
                self.assertEqual(copy.execute("SELECT * FROM quotes ORDER BY quote_id").fetchall(),
                                 original.execute("SELECT * FROM quotes ORDER BY quote_id").fetchall())
                self.assertGreater(copy.execute("SELECT count(*) FROM document_pages "
                    "WHERE document_id=? AND page_number IS NOT NULL", (str(metadata.document_id),)).fetchone()[0], 0)
                self.assertGreater(copy.execute("SELECT count(*) FROM document_field_values "
                    "WHERE extraction_id=? AND page_number IS NOT NULL", (str(result.extraction_id),)).fetchone()[0], 0)

    def test_supplier_scoring_uses_category_eligible_candidates(self):
        result=SupplierEvaluationAgent(settings.database_path).execute("REQ-00001")
        self.assertGreaterEqual(len(result["rankings"]),1)
        self.assertTrue(all(x["eligible"] for x in result["rankings"]))
        self.assertTrue(all(x["human_review_required"] if "human_review_required" in x else True for x in result["rankings"]))

    def test_anomaly_agent_returns_only_requested_requisition(self):
        result=PriceAnomalyAgent(settings.database_path).execute("REQ-00001")
        c=sqlite3.connect(settings.database_path)
        known={r[0] for r in c.execute("SELECT ql.quote_line_id FROM quote_lines ql JOIN quotes q USING(quote_id) WHERE q.requisition_id='REQ-00001'")}; c.close()
        self.assertTrue(all(x["quote_line_id"] in known for x in result["findings"]))
        self.assertIn("Ground-truth labels are excluded from model inputs",result["warnings"])

    def test_temporal_anomaly_metrics_are_not_fabricated_without_labels(self):
        result=PriceAnomalyAgent(settings.database_path).evaluate_temporal_holdout()
        self.assertEqual(result["status"],"insufficient_labeled_samples")
        self.assertIsNone(result["metrics"])

    def test_decision_always_requires_human_authorization(self):
        db=sqlite3.connect(settings.database_path); counts={t:db.execute(f"select count(*) from {t}").fetchone()[0] for t in ["procurement_recommendations","agent_execution_logs"]}; db.close()
        supplier=SupplierEvaluationAgent(settings.database_path).execute("REQ-00001")
        decision=ProcurementDecisionAgent(settings.database_path).execute("REQ-00001",supplier,{"findings":[]})
        self.assertTrue(decision["human_review_required"])
        self.assertEqual(decision["minimum_quote_count"],2)
        db=sqlite3.connect(settings.database_path); after={t:db.execute(f"select count(*) from {t}").fetchone()[0] for t in counts}; db.close()
        self.assertEqual(counts,after)

    def test_policy_rag_returns_structured_citations_with_mock(self):
        import chromadb
        agent=PolicyRAGAgent(settings.database_path,provider=MockLLMProvider(),client=chromadb.EphemeralClient())
        result=agent.execute("How many comparable quotations are required?")
        self.assertTrue(result["sources"])
        self.assertTrue(all("rule_id" in x for x in result["sources"]))
        self.assertEqual(result["provider"],"mock")

    def test_api_health_and_requisition_read_route(self):
        client=TestClient(app)
        self.assertEqual(client.get("/health").status_code,200)
        response=client.get("/requisitions")
        self.assertEqual(response.status_code,200)
        self.assertGreater(len(response.json()),0)

    def test_orchestrator_persists_trace_and_advisory_in_isolated_database(self):
        import chromadb
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"copy.sqlite"; shutil.copy2(DEFAULT_DB,db)
            policy=PolicyRAGAgent(db,provider=MockLLMProvider(),client=chromadb.EphemeralClient())
            result=ProcurementOrchestrator(db,policy).run("REQ-00001")
            self.assertTrue(result["human_authorization_required"])
            self.assertIn("procurement_decision",result["agents"])
            with closing(sqlite3.connect(db)) as c, closing(sqlite3.connect(DEFAULT_DB)) as source:
                self.assertGreaterEqual(c.execute(
                    "SELECT count(*) FROM agent_execution_logs WHERE workflow_id=?",
                    (result["workflow_id"],)).fetchone()[0], 3)
                self.assertEqual(c.execute("SELECT count(*) FROM procurement_recommendations").fetchone()[0],
                                 source.execute("SELECT count(*) FROM procurement_recommendations").fetchone()[0] + 1)
                self.assertEqual(c.execute("SELECT count(*) FROM quotes").fetchone()[0], 158)

if __name__=="__main__": unittest.main()
