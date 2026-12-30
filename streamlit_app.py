"""Streamlit console for evidence, advisory decisions and human review."""
import json
import os

import pandas as pd
import requests
import streamlit as st

from procureai import workspace_ui as ui

st.set_page_config(page_title="ProcureAI", layout="wide")
API = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
st.markdown("""
<style>
[data-testid="stMainBlockContainer"] {max-width: 1440px; padding-top: 2.75rem; padding-bottom: 4rem;}
[data-testid="stSidebar"] {border-right: 1px solid #254155;}
[data-testid="stMetric"] {border: 1px solid rgba(113,135,157,.28); border-top: 3px solid #147d73;
    background: #fff; box-shadow: 0 3px 14px #112a3d0c;
    border-radius: .75rem; padding: .75rem .85rem; height: 100%;}
[data-testid="stMetric"] label p {white-space: normal; overflow-wrap: normal;}
.procure-summary {display: grid; grid-template-columns: repeat(auto-fit,minmax(130px,1fr)); gap: .8rem;}
.procure-summary > div {padding: .8rem .9rem; background: #fff; border: 1px solid #dce6ed; border-radius: .75rem;}
.procure-summary strong {display: block; font-size: .85rem; color: #2e5061;}
.procure-summary span {font-size: 1.35rem; font-weight: 650;}

h1 {letter-spacing: -.035em;}
</style>
""", unsafe_allow_html=True)
st.sidebar.title("ProcureAI")
st.sidebar.caption("Procurement workspace")
PAGES = {
    "Procurement Overview": "Track procurement volume, review workload and supplier activity.",
    "Requisitions": "Create purchase requests, record supplier quotations, and track approvals.",
    "Procurement Analytics": "Explore quoted value and activity across suppliers and categories.",
    "Reports & Exports": "Download procurement records and decisions as CSV or PDF.",
    "Audit Logs": "Monitor alerts and trace procurement changes and agent activity.",
    "Settings": "Inspect API health and policy provider configuration.",
    "Procurement Assistant": "Ask about a requisition using controlled procurement evidence.",
    "Document Management": "Upload supplier quotations and inspect their extracted evidence.",
    "AI Agent Activity": "Inspect actual execution states, sequence and stage outputs.",
    "Quotation Comparison": "Compare quoted costs, eligibility and delivery by requisition.",
    "Supplier Intelligence": "Explore supplier profiles, quotation history and performance.",
    "Anomaly Detection": "Screen unusual prices using Isolation Forest.",
    "Policy Intelligence": "Ask procurement questions and inspect the supporting policy passages.",
    "Procurement Recommendations": "Review the evidence behind each advisory recommendation.",
    "Human Review and Execution History": "Record decisions and trace the execution history.",
}
NAV = {
    "Procurement Overview": "Executive Overview",
    "Quotation Comparison": "Quotations",
    "AI Agent Activity": "AI Procurement Agents",
    "Policy Intelligence": "Policy Compliance",
    "Document Management": "Document Intelligence",
    "Human Review and Execution History": "Approvals",
}
ORDER = ["Procurement Overview", "Requisitions", "Quotation Comparison", "Supplier Intelligence",
         "AI Agent Activity", "Policy Intelligence", "Anomaly Detection", "Document Management",
         "Procurement Analytics", "Reports & Exports", "Audit Logs", "Settings", "Procurement Assistant",
         "Procurement Recommendations", "Human Review and Execution History"]
page = st.sidebar.radio("Workspace", ORDER, format_func=lambda value: NAV.get(value, value),
                        label_visibility="collapsed")
st.sidebar.divider()
st.sidebar.caption("Synthetic demonstration data")
st.title(NAV.get(page, page))
st.caption(PAGES[page])


def request(method, path, **kwargs):
    try:
        if method != "GET":
            with st.spinner("Processing request"):
                response = requests.request(method, API + path, timeout=120, **kwargs)
        else:
            response = requests.request(method, API + path, timeout=30, **kwargs)
        if not response.ok:
            detail = response.json().get("detail")
            if isinstance(detail, list):
                detail = " | ".join(f"{'.'.join(map(str, item['loc'][1:]))} - {item['msg']}" for item in detail)
            st.error(detail if isinstance(detail, str) else f"Request failed ({response.status_code}).")
            return None
        return True if response.status_code == 204 else response.json()
    except (requests.RequestException, ValueError):
        st.error("Could not reach the procurement API or read its response.")
        return None


def table(rows, empty):
    if rows:
        frame = pd.DataFrame(rows)
        for name in list(frame.columns):
            if name.endswith("_paise"):
                frame[name] = frame[name] / 100
        config = {key: st.column_config.NumberColumn(key.removesuffix("_paise").replace("_", " ").title() + " (INR)",
                  format="localized") for key in frame if key.endswith("_paise")}
        for key in frame:
            if key not in config:
                config[key] = key.replace("_", " ").title()
        st.dataframe(frame, column_config=config, hide_index=True, width="stretch")
    elif rows is not None:
        st.info(empty)


def requisition():
    rows = request("GET", "/requisitions")
    if rows:
        return st.selectbox("Requisition", [row["requisition_id"] for row in rows])
    return None


def document_label(item):
    return f"{item['source_filename']} · {item['status']} · {item['document_id'][:8]}"


def show_recommendations(limit):
    rows = request("GET", f"/recommendations?limit={limit}")
    for item in rows or []:
        label = f"{item['requisition_id']} · {item['outcome']} · {item['review_status']} · {item['created_at']}"
        with st.expander(label):
            details = item["details"]
            st.write(details.get("explanation", ""))
            st.markdown(f"**Selected supplier:** {details.get('selected_supplier_id') or 'No supplier selected'}")
            st.markdown(f"**Selected quotation:** {item.get('selected_quote_id') or '?'}")
            for warning in details.get("warnings", []):
                st.warning(warning)
            table([{k: v for k, v in row.items() if k in ("supplier_name", "weighted_score",
                    "price_score", "delivery_score", "late_quote_ids")}
                   for row in details.get("alternatives", [])], "No eligible alternatives.")
            with st.expander("Policy and quotation evidence"):
                st.write("Competitive quote rule", details.get("competitive_quote_rule_id") or "Unavailable")
                st.json(details.get("evidence", {}))
    if rows == []:
        st.info("No recommendations have been generated.")


def review_form(item_id, endpoint):
    approval = request("GET", f"/approvals/{item_id}") if endpoint.startswith("/reviews/") else None
    remaining = ([role for role in approval["roles"] if role not in {item["role"] for item in approval["signed"]}]
                 if approval and approval["managed"] else [])
    if remaining:
        st.caption("Required approval roles remaining | " + ", ".join(role.replace("_", " ").title() for role in remaining))
    with st.form(f"review-{item_id}"):
        reviewer = st.text_input("Reviewer name")
        action = st.selectbox("Decision", ["approved", "rejected", "needs_changes"],
                              format_func=lambda value: value.replace("_", " ").title())
        role = st.selectbox("Approval role", remaining, format_func=lambda value: value.replace("_", " ").title()) if remaining else None
        comments = st.text_area("Comments")
        if st.form_submit_button("Save decision"):
            result = request("POST", endpoint, json={"reviewer": reviewer, "action": action, "comments": comments, "role": role})
            if result:
                st.session_state["saved_review"] = "signoff recorded" if result.get("remaining_roles") else action
                st.rerun()


def execution_history(rows=None):
    if rows is None:
        workflow = st.text_input("Filter by workflow ID")
        params = {"workflow_id": workflow.strip()} if workflow.strip() else {}
        rows = request("GET", "/execution-logs", params=params)
    if rows:
        for index, row in enumerate(sorted(rows, key=lambda entry: entry["created_at"]), 1):
            status = {"started": "Running", "succeeded": "Completed", "failed": "Failed",
                      "skipped": "Skipped"}.get(row["status"], row["status"])
            name = AGENTS.get(row["agent_name"], row["agent_name"].replace("_", " ").title())
            with st.expander(f"{index}. {name} | {status} | {row['created_at']}"):
                if row["error_code"]:
                    st.warning(f"Recorded error: {row['error_code']}")
                st.json(row)
    elif rows == []:
        st.info("No execution records matched.")


AGENTS = {
    "document_intake": "Document ingestion", "document_extraction": "Document extraction",
    "financial_validation": "Financial validation", "supplier_evaluation": "Supplier evaluation",
    "price_anomaly": "Price anomaly detection", "policy_rag": "Policy intelligence",
    "requisition_analysis": "Requisition analysis", "quotation_analysis": "Quotation analysis",
    "procurement_decision": "Procurement recommendation", "human_review": "Human review",
}

if page == "Procurement Overview":
    counts = request("GET", "/overview")
    if counts:
        labels = {"requisitions": "Total requisitions", "suppliers": "Catalog suppliers",
                  "quotations": "Total quotations", "documents_processed": "Documents processed",
                  "pending_reviews": "Pending approvals", "anomalies": "Flagged quote lines"}
        for column, (key, label) in zip(st.columns(3) + st.columns(3), labels.items()):
            column.metric(label, counts[key])
    st.caption("Synthetic demonstration data. Recommendations require human authorization.")
    ui.dashboard_details(request, table)
    ui.analytics(request, table, filters=False)
    activity, performance = st.columns([1.15, 1])
    with activity:
        st.subheader("Recent requisitions")
        rows = request("GET", "/requisitions")
        table(sorted(rows, key=lambda row: row["created_at"], reverse=True)[:6] if rows is not None else None,
              "No requisitions recorded.")
    with performance:
        st.subheader("Supplier activity")
        directory = request("GET", "/supplier-directory")
        if directory:
            st.bar_chart(pd.DataFrame(directory), x="name", y="quotation_count",
                         x_label="Supplier", y_label="Historical quotations", horizontal=True, height=300)
        rows = request("GET", "/supplier-performance")
        measured = [row for row in rows or [] if row["data_status"] == "available"]
        if measured:
            st.bar_chart(pd.DataFrame(measured), x="supplier_name", y=["on_time_rate", "quality_pass_rate"],
                         x_label="Supplier", y_label="Measured rate")
        elif rows is not None:
            st.caption("Receipt-based performance measures are unavailable.")
    st.subheader("Recent recommendations")
    show_recommendations(5)
    st.subheader("Recent agent executions")
    logs = request("GET", "/execution-logs?limit=10")
    table([{key: value for key, value in row.items() if key != "output"} for row in logs]
          if logs is not None else None, "No agent executions recorded.")
elif page == "Requisitions":
    ui.requisitions(request, table)
elif page == "Procurement Analytics":
    ui.analytics(request, table)
elif page == "Reports & Exports":
    ui.reports(API)
elif page == "Audit Logs":
    st.subheader("Notifications")
    table(request("GET", "/notifications"), "No notifications.")
    st.subheader("Audit trail")
    table(request("GET", "/audit-logs"), "No audit events.")
    execution_history()
elif page == "Settings":
    st.subheader("Backend health")
    st.json(request("GET", "/health"))
    st.subheader("Language and embedding configuration")
    st.json(request("GET", "/policies/runtime"))
elif page == "Procurement Assistant":
    ui.assistant(request, requisition())
elif page == "Document Management":
    upload = st.file_uploader("Supplier quotation", type=["pdf", "xlsx"])
    synthetic = st.checkbox("Synthetic demonstration document")
    if upload and st.button("Validate and extract"):
        result = request("POST", "/documents/upload", params={"synthetic": synthetic},
                         files={"file": (upload.name, upload.getvalue(), upload.type)})
        if result:
            st.session_state["uploaded_extraction"] = result
    if st.session_state.get("uploaded_extraction"):
        st.info(f"Latest extraction status: {st.session_state['uploaded_extraction']['status']}")
    docs = request("GET", "/documents")
    table(docs, "No uploaded documents.")
    if docs:
        doc = st.selectbox("Extracted quotation", docs, format_func=document_label)
        detail = request("GET", f"/documents/{doc['document_id']}")
        extraction = request("GET", f"/documents/{doc['document_id']}/extraction")
        if detail and extraction:
            st.write(f"Extraction status · {extraction['status']}")
            table(extraction["issues"], "No extraction or financial validation issues recorded.")
            st.json(extraction["quotation"])
            with st.expander("Document provenance"):
                st.json(detail)
    elif docs == []:
        st.info("Upload a quotation to see extraction evidence.")
    st.divider()
    ui.knowledge(request, table)
elif page == "AI Agent Activity":
    if st.button("Refresh activity"):
        st.rerun()
    rows = request("GET", "/execution-logs", params={"limit": 500})
    if rows is not None:
        latest = {}
        for row in rows:
            latest.setdefault(row["agent_name"], row)
        table([{"agent": label, "latest_status": latest[key]["status"] if key in latest else "No recorded run",
                "timestamp": latest[key]["created_at"] if key in latest else None}
               for key, label in AGENTS.items()], "No agents configured.")
        execution_history(rows)
elif page == "Quotation Comparison":
    rid = requisition()
    ui.quotation_index(request, table, rid)
    if rid:
        result = request("GET", f"/requisitions/{rid}/suppliers")
        if result:
            rankings = result["rankings"]
            eligible = {line_id for row in rankings for line_id in row["eligible_quote_line_ids"]}
            if rankings:
                st.success(f"Top-ranked eligible supplier: {rankings[0]['supplier_name']}")
                st.caption("Ranking combines eligible pricing and delivery with available performance evidence.")
            offers = request("GET", f"/requisitions/{rid}/quotation-lines")
            if offers:
                names = sorted({row["supplier_name"] for row in offers})
                selected = st.multiselect("Suppliers to compare", names, default=names)
                chosen = [{**row, "eligibility": "Eligible" if row["quote_line_id"] in eligible else "Excluded"}
                          for row in offers if row["supplier_name"] in selected]
                if chosen:
                    prices = pd.DataFrame(chosen).assign(total_inr=lambda df: df.line_total_paise / 100)
                    st.bar_chart(prices.pivot_table(index="sku", columns="supplier_name",
                                                  values="total_inr", aggfunc="sum"), stack=False, y_label="Total INR")
                    table(chosen, "No quotations selected.")
                else:
                    st.info("Select a supplier to compare their quotation.")
elif page == "Supplier Intelligence":
    directory = request("GET", "/supplier-directory")
    if directory:
        profiles = {row["name"]: row for row in directory}
        name = st.selectbox("Supplier", list(profiles))
        profile = profiles[name]
        supplier_id = profile["supplier_id"]
        table([profile], "Supplier details unavailable.")
        history, metrics = st.columns([1.45, 1])
        with history:
            st.subheader("Quotation history")
            table(request("GET", f"/supplier-directory/{supplier_id}/quotations"), "No historical quotations.")
        with metrics:
            st.subheader("Performance")
            rows = request("GET", "/supplier-performance")
            table([row for row in rows if row["supplier_id"] == supplier_id] if rows is not None else None,
                  "No receipt-based performance recorded.")
    st.subheader("Rankings by requisition")
    rid = requisition()
    if rid:
        result = request("GET", f"/requisitions/{rid}/suppliers")
        if result:
            table([{key: row[key] for key in ("supplier_name", "weighted_score", "price_score",
                    "delivery_score", "quality_score", "reliability_score")}
                   for row in result["rankings"]], "No eligible suppliers.")
elif page == "Anomaly Detection":
    with st.expander("Model information"):
        st.json(request("GET", "/models/anomaly"))
    rid = requisition()
    if rid and st.button("Screen quotation prices"):
        result = request("POST", f"/requisitions/{rid}/anomaly-screening")
        if result:
            findings = result["findings"]
            if findings:
                st.bar_chart(pd.DataFrame(findings), x="quote_line_id", y="anomaly_score", height=240)
            table(findings, "No anomaly flags for this requisition.")
            offers = request("GET", f"/requisitions/{rid}/quotation-lines")
            if offers:
                ids = {row["quote_line_id"] for row in findings}
                table([{**row, "flagged": row["quote_line_id"] in ids} for row in offers],
                      "No quotation prices to compare.")
            st.caption(f"Screened {result['screened_count']} lines on {result['training_count']} training observations."
                       + (f" Model trained {result['trained_at']}." if result.get("trained_at") else ""))
            for warning in result["warnings"]:
                st.caption(warning)
elif page == "Policy Intelligence":
    with st.expander("Policy register and exceptions"):
        table(request("GET", "/policies"), "No policies recorded.")
        products = request("GET", "/products") or []
        category = ui.choose("Exception category", (row["category"] for row in products))
        req_id = st.text_input("Exception requisition ID")
        supplier_names = request("GET", "/supplier-directory") or []
        supplier = st.selectbox("Suppliers with an offer on the affected line", ["", *[row["supplier_id"] for row in supplier_names]],
                               format_func=lambda value: next((row["name"] for row in supplier_names if row["supplier_id"] == value), "All"))
        severity = ui.choose("Exception severity", ["medium", "high"])
        status = ui.choose("Exception status", ["open"])
        table(request("GET", "/policy-exceptions", params={"category": category, "requisition_id": req_id,
                                                            "supplier": supplier, "severity": severity, "status": status}),
              "No matching policy exceptions.")
    conversation = st.session_state.setdefault("policy_chat", [])
    question = st.chat_input("Ask about procurement policy", max_chars=2000)
    if question:
        result = request("POST", "/policies/search", json={"question": question})
        if result:
            conversation.append((question, result))
    if not conversation:
        st.info("Try asking how many quotations are required for a procurement request.")
    for prompt, result in conversation:
        with st.chat_message("user"):
            st.write(prompt)
        with st.chat_message("assistant"):
            st.markdown(result["answer"], unsafe_allow_html=False)
            st.caption(f"Provider: {result['provider']} | Embeddings: {result['embedding_backend']}")
            if result["provider_fallback"]:
                st.warning("Gemini was unavailable. The response uses retrieved policy evidence.")
            if result["insufficient_context"]:
                st.warning("The available passages may not fully answer this question.")
            for citation in result["sources"]:
                with st.expander(f"{citation['rule_id']} | Effective {citation['effective_from']}"):
                    st.text(citation["text"])
elif page == "Procurement Recommendations":
    rid = requisition()
    docs = request("GET", "/documents") or []
    doc_labels = {item["document_id"]: document_label(item) for item in docs}
    selected_docs = st.multiselect("Attach extracted quotations", list(doc_labels),
                                   format_func=doc_labels.get, max_selections=10)
    question = st.text_input("Policy question (optional)")
    if rid and st.button("Run analysis and submit for review"):
        result = request("POST", "/workflows/run", json={"requisition_id": rid,
                         "document_ids": selected_docs,
                         "policy_question": question or None})
        if result:
            st.success(f"Submitted recommendation {result['recommendation_id']} for human review.")
    show_recommendations(100)
elif page == "Human Review and Execution History":
    action = st.session_state.pop("saved_review", None)
    if action:
        st.success(f"Saved decision · {action.replace('_', ' ')}")
    st.subheader("Recommendations awaiting review")
    pending = request("GET", "/reviews")
    if pending == []:
        st.info("No recommendations awaiting review.")
    for item in pending or []:
        with st.expander(f"{item['requisition_id']} · {item['outcome']} · {item['created_at']}"):
            st.json(json.loads(item["details_json"]))
            review_form(item["recommendation_id"], f"/reviews/{item['recommendation_id']}")
    st.subheader("Quotation extractions awaiting review")
    for doc in request("GET", "/documents") or []:
        if doc["status"] == "needs_review":
            endpoint = f"/documents/{doc['document_id']}"
            with st.expander(document_label(doc)):
                result = request("GET", f"{endpoint}/extraction")
                if result:
                    st.json(result)
                    review_form(doc["document_id"], f"{endpoint}/review")
    st.subheader("Decision history")
    table(request("GET", "/review-history"), "No review decisions recorded.")
    st.subheader("Execution history")
    execution_history()
