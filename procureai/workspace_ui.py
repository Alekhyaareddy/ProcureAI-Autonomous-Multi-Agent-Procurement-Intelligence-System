"""Streamlit views for procurement operations and reporting."""
import json
from datetime import date, timedelta
from decimal import Decimal
from html import escape

import pandas as pd
import plotly.express as px
import requests
import streamlit as st


def money(paise):
    return f"INR {paise / 100:,.2f}" if paise is not None else "Unavailable"


def choose(label, values, key=None):
    return st.selectbox(label, ["", *sorted({item for item in values if item})],
                        format_func=lambda value: value or "All", key=key)


def requisitions(request, table):
    products = request("GET", "/products") or []
    filters = st.columns(4)
    search = filters[0].text_input("Requisition ID")
    with filters[1]:
        category = choose("Category", (product["category"] for product in products))
    with filters[2]:
        status = choose("Status", ["draft", "submitted", "under_review", "approved",
                                   "rejected", "completed", "fulfilled", "in_review", "cancelled"])
    budget = filters[3].number_input("Maximum estimated budget (INR)", min_value=0.0)
    records = request("GET", "/workspace/requisitions", params={
        "search": search, "category": category, "status": status, "limit": 500,
        **({"max_budget_paise": int(Decimal(str(budget)) * 100)} if budget else {})})
    table([{key: value for key, value in row.items() if key not in ("synthetic_seed", "status", "requirements")}
           for row in records] if records is not None else None, "No matching requisitions.")
    with st.expander("Create a requisition"):
        requisition_form(request, products)
    if not records:
        return
    rid = st.selectbox("Open requisition", [row["requisition_id"] for row in records])
    detail = request("GET", f"/requisitions/{rid}")
    if detail:
        header = detail["requisition"]
        st.subheader(rid)
        st.caption(f"{header['workflow_status'].replace('_', ' ').title()} | Estimated cost {money(header['estimate_paise'])}")
        if header["requirements"]:
            st.write(header["requirements"])
        table(detail["lines"], "No product lines.")
        st.subheader("Associated quotations")
        table(detail["quotations"], "No quotations received.")
        if header["workflow_status"] == "draft":
            with st.expander("Edit or submit draft"):
                requisition_form(request, products, detail)
        if header["workflow_status"] == "submitted" and rid.startswith("REQ-APP-"):
            quote_form(request, detail)
            if st.button("Run workflow and submit for review", key=f"run-{rid}"):
                result = request("POST", "/workflows/run", json={"requisition_id": rid})
                if result:
                    st.success(f"Submitted for human review. Workflow {result['workflow_id']}")
        if header["workflow_status"] == "approved" and rid.startswith("REQ-APP-"):
            if st.button("Mark requisition complete", key=f"complete-{rid}"):
                if request("POST", f"/requisitions/{rid}/complete"):
                    st.success("Completion recorded.")


def requisition_form(request, products, detail=None):
    if not products:
        st.info("No active products are available.")
        return
    catalog = {row["sku"]: row for row in products}
    header = detail["requisition"] if detail else {}
    rid = header.get("requisition_id", "create")
    defaults = detail["lines"] if detail else []
    count = st.number_input("Product lines", 1, 50, max(len(defaults), 1), key=f"count-{rid}")
    pricing = 0
    line_items = []
    valid = True
    for index in range(count):
        existing = defaults[index] if index < len(defaults) else {}
        left, middle, right = st.columns([2, 1, 2])
        sku = left.selectbox(f"Product {index + 1}", list(catalog),
                             index=list(catalog).index(existing["sku"]) if existing.get("sku") in catalog else 0,
                             format_func=lambda key: f"{catalog[key]['name']} ({key})", key=f"sku-{rid}-{index}")
        quantity = middle.number_input(f"Quantity {index + 1}", 1, 100000, existing.get("quantity", 1),
                                       key=f"qty-{rid}-{index}")
        spec = right.text_input(f"Specifications {index + 1} (JSON)",
                                existing.get("required_spec_json", "") if existing.get("sku") == sku else "",
                                placeholder="Uses catalog specifications", key=f"spec-{rid}-{index}")
        try:
            parsed = json.loads(spec) if spec.strip() else None
            if parsed is not None and not isinstance(parsed, dict):
                raise ValueError()
        except ValueError:
            right.error("Enter a JSON object.")
            parsed, valid = None, False
        pricing += catalog[sku]["baseline_unit_price_paise"] * quantity
        line_items.append({"sku": sku, "quantity": quantity, "specifications": parsed})
    st.caption(f"Estimated line cost at catalog prices {money(pricing)}")
    with st.form(f"request-{rid}"):
        dept = st.text_input("Requesting department", header.get("requester_department", ""))
        cost = st.text_input("Cost center", header.get("cost_center", ""))
        delivery = st.date_input("Required delivery", max(date.today(), date.fromisoformat(header["required_by"]))
                                 if header else date.today() + timedelta(days=30))
        requirements = st.text_area("Requirements", header.get("requirements") or "")
        draft = st.form_submit_button("Save draft", disabled=not valid)
        submit = st.form_submit_button("Submit requisition", disabled=not valid, type="primary")
        if draft or submit:
            method, path = ("PUT", f"/requisitions/{rid}") if detail else ("POST", "/requisitions")
            result = request(method, path, json={"requester_department": dept, "cost_center": cost,
                             "required_by": delivery.isoformat(), "requirements": requirements,
                             "lines": line_items, "submit": submit})
            if result:
                st.success(f"Saved {result['requisition']['requisition_id']}. Use the ID filter to open it.")


def quote_form(request, detail):
    rid = detail["requisition"]["requisition_id"]
    with st.expander("Record a supplier quotation"):
        directory = request("GET", "/supplier-directory") or []
        if not directory:
            return
        names = {item["supplier_id"]: item["name"] for item in directory}
        with st.form(f"quote-{rid}"):
            supplier = st.selectbox("Supplier", list(names), format_func=names.get)
            issue = st.date_input("Quote issued", date.today())
            expiry = st.date_input("Valid through", date.today() + timedelta(days=30))
            st.caption("Quoted unit prices exclude GST. The recorded offer uses the selected requisition line's scope and unit.")
            lines = []
            for line in detail["lines"]:
                checked, price, days = st.columns([2, 1, 1])
                line_id = line["line_id"]
                if checked.checkbox(f"{line['sku']} / {line['quantity']} {line['unit']}", True, key=f"quote-{line_id}"):
                    amount = price.number_input("Unit price (INR)", .01, 10_000_000.0,
                                                float(line["estimated_unit_price_paise"]) / 100,
                                                key=f"amount-{line_id}")
                    lead = days.number_input("Lead days", 1, 3650, 7, key=f"days-{line_id}")
                    lines.append({"requisition_line_id": line_id, "lead_days": lead,
                                  "unit_price_paise": int(Decimal(str(amount)) * 100)})
            if st.form_submit_button("Save quotation", type="primary"):
                result = request("POST", f"/requisitions/{rid}/quotations", json={
                    "supplier_id": supplier, "quote_date": issue.isoformat(), "valid_until": expiry.isoformat(),
                    "lines": lines})
                if result:
                    st.success(f"Recorded {result['quote_id']}.")


def quotation_index(request, table, rid):
    fields = st.columns(3)
    search = fields[0].text_input("Quotation ID")
    suppliers = request("GET", "/supplier-directory") or []
    names = {item["supplier_id"]: item["name"] for item in suppliers}
    supplier = fields[1].selectbox("Filter by supplier", ["", *names],
                                    format_func=lambda value: names.get(value, "All"))
    products = request("GET", "/products") or []
    with fields[2]:
        category = choose("Category", (item["category"] for item in products))
    table(request("GET", "/quotations", params={"search": search, "supplier": supplier, "category": category,
                                               "requisition": rid or "", "limit": 500}),
          "No matching quotations.")
    if not rid:
        return
    comparison = request("GET", f"/comparisons/{rid}")
    if comparison:
        for column, label, offer in zip(st.columns(3), ("Lowest listed total", "Lowest eligible full scope",
                                                         "Best ranked eligible full scope"),
            (comparison["lowest_listed"], comparison["lowest_eligible"],
             next((offer for offer in comparison["offers"]
                   if offer["quote_id"] == comparison["decision"]["selected_quote_id"]), None))):
            column.metric(label, money(offer["evaluated_paise"]) if offer else "Unavailable")
            if offer:
                column.caption(offer["supplier_name"])
        st.caption("Listed totals may cover different quantities or scope. Eligible totals use matching requisition lines.")
        if comparison["eligible_price_spread_paise"] is not None:
            st.caption(f"Eligible price range {money(comparison['eligible_price_spread_paise'])}.")
        with st.expander("Supplier eligibility and scope checks"):
            table([{key: offer[key] for key in ("quote_id", "supplier_name", "eligible_full_scope", "flags")}
                   for offer in comparison["offers"]], "No offers to evaluate.")
        for warning in comparison["decision"]["warnings"]:
            st.warning(warning)


def dashboard_details(request, table):
    summary = request("GET", "/workspace/summary")
    if summary:
        labels = ("Recorded spend", "Policy exceptions", "High-risk quotations", "Estimated savings")
        values = (money(summary["recorded_spend_paise"]), summary["policy_exceptions"],
                  summary["high_risk_quotes"], money(summary["estimated_savings_paise"]))
        cards = "".join(f"<div><strong>{label}</strong><span>{escape(str(value))}</span></div>"
                        for label, value in zip(labels, values))
        st.markdown(f'<div class="procure-summary">{cards}</div>', unsafe_allow_html=True)
        st.caption(f"{summary['active_suppliers']} active suppliers | Authorized quote value {money(summary['authorized_value_paise'])}. "
                   "Spend and realized savings require invoice or payment data.")
    with st.expander("Notifications and pending approvals"):
        table(request("GET", "/notifications"), "No alerts to review.")


def analytics(request, table, filters=True):
    params = {}
    if filters:
        columns = st.columns(4)
        dates = columns[0].date_input("Quotation date range", value=())
        if len(dates) == 2:
            params.update(start=dates[0].isoformat(), end=dates[1].isoformat())
        products = request("GET", "/products") or []
        suppliers = request("GET", "/supplier-directory") or []
        with columns[1]:
            params["category"] = choose("Category", (item["category"] for item in products))
        with columns[2]:
            params["supplier"] = choose("Supplier ID", (item["supplier_id"] for item in suppliers))
        with columns[3]:
            params["status"] = choose("Status", ["submitted", "in_review", "approved", "fulfilled",
                                                "cancelled", "under_review", "completed", "rejected"])
    result = request("GET", "/analytics", params=params)
    if not result or not result["quoted"]:
        st.info("No quoted activity matches these filters.")
        return
    frame = pd.DataFrame(result["quoted"])
    inr = frame[frame["currency"] == "INR"].copy()
    if not inr.empty:
        inr["value_inr"] = inr["quoted_paise"] / 100
        trend = inr.groupby(["month", "category"], as_index=False)["value_inr"].sum()
        figures = [
            px.line(trend, x="month", y="value_inr", color="category", markers=True, title="Monthly quoted value"),
            px.bar(inr.groupby("category", as_index=False)["value_inr"].sum(), x="category", y="value_inr",
                   title="Quoted value by category", color_discrete_sequence=["#147d73"]),
            px.bar(inr.groupby("supplier", as_index=False)["value_inr"].sum().sort_values("value_inr"),
                   x="value_inr", y="supplier", orientation="h", title="Quoted value by supplier",
                   color_discrete_sequence=["#295b8d"]),
            px.pie(inr.groupby("requisition_status", as_index=False)["quote_lines"].sum(),
                   names="requisition_status", values="quote_lines", hole=.56, title="Quote lines by requisition status"),
        ]
        for column, figure in zip(st.columns(2) * 2, figures):
            figure.update_layout(height=315, margin=dict(l=16, r=16, t=54, b=16))
            figure.update_xaxes(title_text=None)
            figure.update_yaxes(title_text=None)
            column.plotly_chart(figure, width="stretch")
    st.caption("Quoted value includes multiple offers for the same request.")
    policy, anomaly = st.columns(2)
    if result["policy_exceptions"]:
        exception_frame = pd.DataFrame(result["policy_exceptions"])
        exception_frame = exception_frame.groupby(["category", "severity"], as_index=False).size()
        policy.plotly_chart(px.bar(exception_frame, x="category", y="size", color="severity",
                                   title="Policy exceptions by category"), width="stretch")
    else:
        policy.info("No stored policy exceptions match these filters.")
    if result["anomalies"]:
        anomaly.plotly_chart(px.bar(result["anomalies"], x="severity", y="flagged_lines",
                                   title="Persisted anomaly flags"), width="stretch")
    else:
        anomaly.info("No persisted anomaly flags match these filters.")
    if filters:
        table(result["quoted"], "No analytics data.")


def knowledge(request, table):
    st.subheader("Procurement PDF library")
    upload = st.file_uploader("Policy, agreement, guideline or contract", type=["pdf"], key="knowledge-upload")
    if upload and st.button("Index searchable PDF"):
        result = request("POST", "/knowledge/documents", files={"file": (upload.name, upload.getvalue(), "application/pdf")})
        if result:
            st.success(f"Indexed {result['chunks']} passages from {result['pages']} pages.")
    search = st.text_input("Search indexed filenames")
    documents = request("GET", "/knowledge/documents", params={"search": search})
    table(documents, "No indexed documents match.")
    if documents:
        doc = st.selectbox("Document to remove", documents, format_func=lambda row: row["filename"])
        if st.checkbox("Confirm removal of selected PDF and its indexed passages"):
            if st.button("Remove document") and request("DELETE", f"/knowledge/documents/{doc['document_id']}"):
                st.rerun()
    generate = st.checkbox("Send the question and up to three relevant excerpts to Gemini")
    question = st.text_input("Ask about the indexed PDFs")
    if st.button("Search passages", disabled=not question.strip()):
        result = request("POST", "/knowledge/query", json={"question": question, "generate": generate})
        if result:
            st.session_state["library_answer"] = result
    if "library_answer" in st.session_state:
        result = st.session_state["library_answer"]
        st.write(result["answer"])
        st.caption(f"Answer source {result['provider']}")
        for source in result["sources"]:
            with st.expander(f"[{source['source']}] {source['filename']} / page {source['page']}"):
                st.text(source["text"])


def assistant(request, rid):
    if not rid:
        return
    topic = st.selectbox("Evidence to consult", ["decision", "suppliers", "policy", "risks", "savings"])
    gemini = st.checkbox("Send selected requisition findings to Gemini for explanation")
    history = st.session_state.setdefault(f"assistant-{rid}", [])
    prompt = st.chat_input("Ask about this requisition")
    if prompt:
        result = request("POST", "/assistant", json={"question": prompt, "topic": topic,
                                                    "requisition_id": rid, "explain_with_gemini": gemini})
        if result:
            history.append((prompt, result))
    for question, result in history:
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant"):
            st.caption(f"{result['source']} | {result['provider']}")
            if result["answer"]:
                st.write(result["answer"])
            st.json(result["evidence"], expanded=False)


def reports(api):
    report = st.selectbox("Report", ["requisitions", "quotations", "suppliers", "policy-exceptions",
                                     "anomalies", "analytics", "decisions"])
    fmt = st.radio("File format", ["CSV", "PDF"], horizontal=True).lower()
    if st.button("Generate report", type="primary"):
        try:
            with st.spinner("Generating report"):
                response = requests.get(f"{api}/reports/{report}", params={"format": fmt}, timeout=30)
                response.raise_for_status()
            st.download_button("Download report", response.content, file_name=f"procureai-{report}.{fmt}",
                               mime=response.headers["Content-Type"])
        except requests.RequestException:
            st.error("The report could not be generated.")
