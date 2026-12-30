"""Exercise the workspace against an isolated seed copy and local retrieval."""
import io
import json
import sqlite3
from datetime import date, timedelta
from statistics import median
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from procureai.api import knowledge, main, workspace
from procureai.agents import policy_rag
from procureai.config import settings
from procureai.data.generate_documents import DEFAULT_DB, read_quote_records, write_pdf
from procureai.db.connection import connection
from procureai.db.migrations.runner import apply_migrations
from procureai.llm import factory


@pytest.fixture
def client(tmp_path, monkeypatch):
    from dataclasses import replace

    database = tmp_path / "workspace.sqlite"
    with connection(DEFAULT_DB, readonly=True) as original, sqlite3.connect(database) as target:
        original.backup(target)
    apply_migrations(database)
    isolated = replace(settings, database_path=database, chroma_path=tmp_path / "chroma",
                       model_path=tmp_path / "models", llm_provider="mock")
    for module in (main, workspace, knowledge, policy_rag):
        monkeypatch.setattr(module, "settings", isolated)
    return TestClient(main.app)


@pytest.mark.parametrize("scenario,expected_outcome", [
    ("competitive", "RECOMMENDED"),
    ("sole_supplier", "POLICY_EXCEPTION"),
    ("unapproved_category", "POLICY_EXCEPTION"),
])
def test_document_backed_full_scope_recommendation(client, tmp_path, monkeypatch, scenario, expected_outcome):
    from dataclasses import replace

    config = replace(workspace.settings, document_storage_path=tmp_path / "uploads")
    monkeypatch.setattr(main, "settings", config)
    monkeypatch.setattr(factory, "settings", config)
    identifiers = iter(UUID(hex=f"{value:012x}" + "0" * 20) for value in range(0xF510, 0xF514))
    monkeypatch.setattr(workspace, "uuid4", lambda: next(identifiers))

    def historical_records(db):
        return [db.execute(query).fetchall() for query in (
            "SELECT * FROM requisitions WHERE requisition_id='REQ-00001'",
            "SELECT * FROM requisition_lines WHERE requisition_id='REQ-00001' ORDER BY line_id",
            "SELECT * FROM quotes WHERE requisition_id='REQ-00001' ORDER BY quote_id",
            "SELECT l.* FROM quote_lines l JOIN quotes q USING(quote_id) "
            "WHERE q.requisition_id='REQ-00001' ORDER BY l.quote_line_id",
            "SELECT s.* FROM suppliers s JOIN quotes q USING(supplier_id) "
            "WHERE q.requisition_id='REQ-00001' ORDER BY s.supplier_id",
            "SELECT * FROM procurement_recommendations WHERE requisition_id='REQ-00001' ORDER BY recommendation_id",
        )]

    supplier = "SUP-TEST-FULL"
    dock_peer, service_peer = "SUP-TEST-DOCK", "SUP-TEST-SERVICE"
    with connection(config.database_path) as db:
        original = historical_records(db)
        reference = db.execute("""SELECT l.*,p.category FROM requisition_lines l JOIN products p USING(sku)
            WHERE requisition_id='REQ-00001' ORDER BY line_id""").fetchall()
        assert [(row["sku"], row["quantity"], row["unit"]) for row in reference] == [
            ("HW-DOCK-001", 2, "each"), ("SV-IMPL-001", 4, "engineer-day"),
        ]
        assert [json.loads(row["required_spec_json"]) for row in reference] == [
            {"dual_display": True, "power_delivery_w": 90},
            {"delivery": "remote", "seniority": "Senior engineer"},
        ]
        prices = [int(median([item[0] for item in db.execute(
            "SELECT unit_price_paise FROM quote_lines WHERE sku=?", (row["sku"],))])) for row in reference]
        for supplier_id, approvals in (
            (supplier, [(reference[0]["category"], True),
                        (reference[1]["category"], scenario != "unapproved_category")]),
            (dock_peer, [(reference[0]["category"], True)]),
            (service_peer, [(reference[1]["category"], True)]),
        ):
            db.execute("""INSERT INTO suppliers(supplier_id,name,location,payment_terms_days,active,profile_json)
                VALUES (?,?,?,30,1,?)""", (supplier_id, supplier_id, "Synthetic test location", '{"synthetic":true}'))
            db.executemany("""INSERT INTO supplier_categories(supplier_id,category,approved,default_lead_days)
                VALUES (?,?,?,7)""", [(supplier_id, category, approved) for category, approved in approvals])

    today = date.today()
    response = client.post("/requisitions", json={
        "requester_department": "Engineering", "cost_center": "TEST-FULL-SCOPE",
        "requirements": "Isolated full-scope recommendation fixture",
        "required_by": (today + timedelta(days=30)).isoformat(), "submit": True,
        "lines": [{"sku": row["sku"], "quantity": row["quantity"],
                   "specifications": json.loads(row["required_spec_json"])} for row in reference],
    })
    assert response.status_code == 201, response.text
    requisition = response.json()
    rid = requisition["requisition"]["requisition_id"]
    assert rid != "REQ-00001"
    line_ids = [row["line_id"] for row in requisition["lines"]]

    def record_quote(supplier_id, indices, lead_days, premium=0):
        response = client.post(f"/requisitions/{rid}/quotations", json={
            "supplier_id": supplier_id, "quote_date": today.isoformat(),
            "valid_until": (today + timedelta(days=21)).isoformat(),
            "lines": [{"requisition_line_id": line_ids[index],
                       "unit_price_paise": prices[index] + premium, "lead_days": lead_days}
                      for index in indices],
        })
        assert response.status_code == 201, response.text
        return response.json()["quote_id"]

    quote_id = record_quote(supplier, (0, 1), lead_days=7)
    partial_ids = set()
    if scenario != "sole_supplier":
        partial_ids = {record_quote(dock_peer, (0,), lead_days=5, premium=100),
                       record_quote(service_peer, (1,), lead_days=5, premium=100)}

    record = next(row for row in read_quote_records(config.database_path) if row["quote_id"] == quote_id)
    pdf_path = tmp_path / "synthetic-full-scope-quote.pdf"
    write_pdf(record, pdf_path)
    upload = client.post("/documents/upload?synthetic=true", files={
        "file": (pdf_path.name, pdf_path.read_bytes(), "application/pdf"),
    })
    assert upload.status_code == 201, upload.text
    extraction = upload.json()
    assert extraction["status"] == "complete", extraction["issues"]
    quote = extraction["quotation"]
    assert len(quote["lines"]) == 2
    assert quote["supplier_identifier"]["validated_value"] == supplier
    assert quote["currency"]["validated_value"] == "INR"
    assert record["payment_terms_days"] == 30
    assert quote["payment_terms"]["validated_value"].split(" Synthetic status", 1)[0] == "30 days"
    assert quote["quotation_date"]["validated_value"] == record["quote_date"]
    assert quote["valid_until"]["validated_value"] == record["valid_until"]
    for line, stored in zip(quote["lines"], record["lines"], strict=True):
        for source, target in (
            ("sku", "sku"), ("quantity", "quantity"), ("unit", "unit"),
            ("unit_price", "unit_price_paise"), ("line_total", "line_total_paise"),
            ("gst_amount", "tax_amount_paise"), ("discount", "discount_paise"), ("shipping", "shipping_paise"),
        ):
            assert line[source]["validated_value"] == stored[target]
        assert json.loads(line["specification"]["validated_value"]) == json.loads(stored["quoted_spec_json"])
        assert line["line_total"]["source_references"][0]["page_number"] >= 1
    assert quote["quotation_total"]["validated_value"] == sum(row["line_total_paise"] for row in record["lines"])
    doc_id = extraction["document"]["document_id"]
    inspected = client.get(f"/documents/{doc_id}").json()
    assert [(link["quote_id"], link["match_status"]) for link in inspected["quote_links"]] == [
        (quote_id, "confirmed"),
    ]

    comparison = client.get(f"/comparisons/{rid}").json()
    eligible_full_scope = {offer["quote_id"] for offer in comparison["offers"] if offer["eligible_full_scope"]}
    assert eligible_full_scope == ({quote_id} if scenario != "unapproved_category" else set())
    assert not eligible_full_scope & partial_ids
    reply = client.post("/workflows/run", json={"requisition_id": rid, "document_id": doc_id})
    assert reply.status_code == 200, reply.text
    workflow = reply.json()
    agents = workflow["agents"]
    decision = agents["procurement_decision"]
    assert decision["outcome"] == expected_outcome, decision["warnings"]
    evaluation = agents["supplier_evaluation"]
    assert evaluation["weight_config"] == {"price": .40, "delivery": .25, "quality": .20, "reliability": .15}
    score = next(row for row in evaluation["rankings"] if row["supplier_id"] == supplier)
    assert score["eligible"] and not score["late_quote_ids"]
    matched_lines = [(row["requisition_line_id"], row["sku"]) for row in score["quote_lines"]]
    expected_matches = list(zip(line_ids, (row["sku"] for row in reference), strict=True))
    assert matched_lines == (expected_matches[:1] if scenario == "unapproved_category" else expected_matches)
    assert score["price_score"] == 100 and score["delivery_score"] == 86
    assert score["quality_score"] is None and score["reliability_score"] is None
    assert score["score_coverage"] == .65 and score["weighted_score"] == 94.62
    assert decision["minimum_quote_count"] == 2
    assert decision["competitive_quote_rule_id"] == "POL-QUOTES-001"
    counts = {"competitive": (2, 2), "sole_supplier": (1, 1), "unapproved_category": (2, 1)}
    assert decision["line_quote_counts"] == dict(zip(line_ids, counts[scenario], strict=True))
    assert agents["price_anomaly"]["screened_count"] == 2 + len(partial_ids)
    if scenario == "competitive":
        assert not agents["price_anomaly"]["findings"] and not decision["warnings"]
    else:
        assert f"Line {line_ids[1]} has fewer than 2 eligible comparable quotes" in decision["warnings"]
    assert "POL-QUOTES-001" in {source["rule_id"] for source in agents["policy_rag"]["sources"]}
    assert not agents["quotation_analysis"]["invalid_totals"]
    assert decision["evidence"]["documents"][0]["match_status"] == "confirmed"
    assert decision["selected_quote_id"] == (None if scenario == "unapproved_category" else quote_id)
    assert decision["selected_supplier_id"] == (None if scenario == "unapproved_category" else supplier)
    assert workflow["human_authorization_required"] and decision["human_review_required"]
    approval = client.get(f"/approvals/{workflow['recommendation_id']}").json()
    assert approval["managed"] and approval["roles"] and not approval["signed"]
    assert client.post(f"/requisitions/{rid}/complete").status_code == 409
    with connection(config.database_path, readonly=True) as db:
        assert all(row["lead_days"] == 7 for row in record["lines"])
        pages = db.execute("SELECT text_content FROM document_pages WHERE document_id=?", (doc_id,)).fetchall()
        assert any("Delivery lead time: 7 days" in row[0] for row in pages)
        assert db.execute("SELECT review_status FROM procurement_recommendations WHERE recommendation_id=?",
                          (workflow["recommendation_id"],)).fetchone()[0] == "pending"
        assert historical_records(db) == original
    with connection(DEFAULT_DB, readonly=True) as db:
        assert historical_records(db) == original
    print(f"{scenario}: {rid}, {supplier}, {quote_id}, total {quote['quotation_total']['validated_value']} paise, "
          f"score {score['weighted_score']}, outcome {decision['outcome']}, approvals {approval['roles']}")


def test_requisition_to_completed(client):
    catalog = client.get("/products").json()
    product = catalog[0]
    supplier = next(row["supplier_id"] for row in client.get("/supplier-directory").json()
                    if row["active"] and product["category"] in (row["approved_categories"] or "").split(", "))
    today = date.today()
    body = {"requester_department": "Engineering", "cost_center": "ENG", "requirements": "Test workflow",
            "required_by": str(today + timedelta(days=30)), "lines": [{"sku": product["sku"], "quantity": 2}]}
    invalid = {**body, "lines": [{"sku": product["sku"], "quantity": 0}]}
    assert client.post("/requisitions", json=invalid).status_code == 422
    draft = client.post("/requisitions", json=body)
    assert draft.status_code == 201, draft.text
    rid = draft.json()["requisition"]["requisition_id"]
    assert client.post("/workflows/run", json={"requisition_id": rid}).status_code == 409
    submitted = client.put(f"/requisitions/{rid}", json={**body, "submit": True}).json()
    assert submitted["requisition"]["estimate_paise"] == 2 * product["baseline_unit_price_paise"]
    offer = client.post(f"/requisitions/{rid}/quotations", json={
        "supplier_id": supplier, "quote_date": str(today), "valid_until": str(today + timedelta(days=15)),
        "quotation_number": "  TEST/WORKSPACE/001  ",
        "lines": [{"requisition_line_id": submitted["lines"][0]["line_id"],
                   "unit_price_paise": 10000, "lead_days": 7}],
    })
    assert offer.status_code == 201, offer.text
    with sqlite3.connect(workspace.settings.database_path) as db:
        assert db.execute("SELECT quotation_number FROM supplier_quotation_references WHERE quote_id=?",
                          (offer.json()["quote_id"],)).fetchone() == ("TEST/WORKSPACE/001",)
    line = client.get(f"/requisitions/{rid}/quotation-lines").json()[0]
    assert line["discount_paise"] == 200
    assert line["tax_amount_paise"] == 3564
    assert line["line_total_paise"] == 23364 + line["shipping_paise"]
    comparison = client.get(f"/comparisons/{rid}").json()
    assert comparison["lowest_eligible"]["quote_id"] == offer.json()["quote_id"]
    run = client.post("/workflows/run", json={"requisition_id": rid})
    assert run.status_code == 200, run.text
    assert len(run.json()["agents"]) == 6
    assert client.get(f"/requisitions/{rid}").json()["requisition"]["workflow_status"] == "under_review"
    recommendation = run.json()["recommendation_id"]
    required = client.get(f"/approvals/{recommendation}").json()["roles"]
    assert required
    for index, role in enumerate(required):
        response = client.post(f"/reviews/{recommendation}", json={"reviewer": f"Reviewer {index + 1}",
                               "action": "approved", "role": role, "comments": "Reviewed documented exception."})
        assert response.status_code == 200, response.text
    assert response.json()["review_status"] == "approved"
    assert client.post(f"/requisitions/{rid}/complete").json()["requisition"]["workflow_status"] == "completed"
    assert any(event["entity_id"] == rid for event in client.get("/audit-logs").json())
    assert client.get("/workspace/summary").json()["recorded_spend_paise"] is None


def test_knowledge_retrieval_and_deletion(client, monkeypatch):
    class Provider:
        name = "gemini"

        def generate_text(self, prompt):
            assert "maintenance window" in prompt
            return "The maintenance window is Friday. [1]"

    monkeypatch.setattr(knowledge, "get_provider", Provider)
    output = io.BytesIO()
    pdf = canvas.Canvas(output)
    pdf.drawString(72, 720, "The supplier agreement sets the maintenance window to Friday.")
    pdf.showPage()
    pdf.save()
    files = {"file": ("agreement.pdf", output.getvalue(), "application/pdf")}
    uploaded = client.post("/knowledge/documents", files=files)
    assert uploaded.status_code == 201, uploaded.text
    assert client.post("/knowledge/documents", files=files).status_code == 409
    source_url = "/knowledge/documents/" + uploaded.json()["document_id"] + "/content"
    source = client.get(source_url)
    assert source.status_code == 200 and source.content == output.getvalue()
    assert source.headers["content-type"] == "application/pdf"
    assert source.headers["cache-control"] == "no-store"

    found = client.post("/knowledge/query", json={"question": "supplier agreement maintenance window", "generate": True})
    assert found.json()["sources"][0]["page"] == 1
    assert found.json()["provider"] == "gemini"
    assert client.post("/knowledge/query", json={"question": "banana elephant ice cream"}).json()["sources"] == []
    assert client.delete(f"/knowledge/documents/{uploaded.json()['document_id']}").status_code == 204
    assert client.get("/knowledge/documents").json() == []
    assert client.get(source_url).status_code == 404


@pytest.mark.parametrize("report", ["requisitions", "quotations", "suppliers", "policy-exceptions",
                                    "anomalies", "analytics", "decisions"])
def test_exports(client, report):
    csv = client.get(f"/reports/{report}")
    pdf = client.get(f"/reports/{report}", params={"format": "pdf"})
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert pdf.content.startswith(b"%PDF-")
