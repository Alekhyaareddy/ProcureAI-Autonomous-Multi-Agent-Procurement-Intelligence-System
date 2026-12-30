import { useState } from "react";
import { post, useData } from "../api";
import { Badge, Button, Card, Empty, Feedback, formatTime, Json, Modal, money, rowColumns, Table, titleCase } from "../components/ui";
import type { Decision, Execution, Pending, Recommendation, Row } from "../types";

function Evidence({details,quote}:{details:Decision;quote?:string}) {
  const [tab,setTab]=useState("Summary");
  return <><div className="tabs" role="tablist" aria-label="Recommendation evidence">{["Summary","Alternatives","Evidence"].map(name=><Button role="tab" aria-selected={tab===name}
    key={name} variant={tab===name?"primary":"ghost"} onClick={()=>setTab(name)}>{name}</Button>)}</div>
    {tab==="Summary"&&<div className="stack"><p>{details.explanation}</p>
      <div className="list-item">Selected supplier <b>{details.alternatives?.find(item=>item.supplier_id===details.selected_supplier_id)?.supplier_name||details.selected_supplier_id||"None selected"}</b></div>
      <div className="list-item">Selected quote <b>{quote||"None selected"}</b></div>
      <div className="list-item">Competitive quote rule <b>{details.competitive_quote_rule_id||"Unavailable"}</b></div>
      {details.warnings?.map(message=><p className="notice" key={message}>{message}</p>)}</div>}
    {tab==="Alternatives"&&<><Table rows={details.alternatives||[]} empty="No eligible alternatives recorded." columns={[
      {key:"supplier_name",label:"Eligible supplier"},{key:"weighted_score",label:"Score"},{key:"price_score",label:"Price"},{key:"delivery_score",label:"Delivery"}]}/>
      {(details.alternatives||[]).map(item=><details className="evidence" key={item.supplier_id}><summary>{item.supplier_name} Â· Financial evidence</summary>
        {item.late_quote_ids?.length>0&&<p className="notice">Delivery exceeds the requisition deadline for {item.late_quote_ids.join(", ")}.</p>}
        <Table rows={item.quote_lines||[]} columns={rowColumns([["quote_id","Quote"],["sku","Item"],["unit_price_paise","Unit price"],["line_total_paise","Total"],["lead_days","Lead days"]])}/>
      </details>)}</>}
    {tab==="Evidence"&&<>
      {details.evidence?.workflow_id&&<p>Workflow: <code>{details.evidence.workflow_id}</code></p>}
      <h3 className="font-semibold">Policy citations</h3>
      {details.evidence?.policy_sources?.map(source=><details className="evidence" key={source.rule_id}><summary>{source.rule_id} Â· {source.effective_from}</summary><p>{source.text}</p></details>)}
      {!details.evidence?.policy_sources?.length&&<Empty message="No rule passages were stored for this recommendation."/>}
      <h3 className="font-semibold">Anomaly findings</h3><Table rows={details.evidence?.anomaly_findings||[]} columns={rowColumns([["quote_line_id","Quote line"],["anomaly_score","Score"],["explanation","Explanation"]])}/>
      <h3 className="font-semibold">Attached documents</h3><Table rows={details.evidence?.documents||[]} columns={rowColumns([["document_id","Document"],["quote_id","Quote"],["match_status","Match"],["match_reasons","Details"]])}/>
    </>}
  </>;
}
export function Recommendations() {
  const query=useData<Recommendation[]>("/recommendations");
  const [selected,setSelected]=useState<Recommendation>(),[search,setSearch]=useState("");
  return <><Card title="Recommendation register" action={<Button asChild variant="primary"><a href="#studio">Run new analysis</a></Button>}>
    <input className="search-input mb-3" aria-label="Filter recommendations" placeholder="Filter by requisition or outcome" value={search} onChange={e=>setSearch(e.target.value)}/>
    <Feedback {...query}/>{query.data&&<Table rows={query.data.filter(row=>`${row.requisition_id} ${row.outcome} ${row.review_status}`.toLowerCase().includes(search.toLowerCase()))} onSelect={setSelected}
      columns={[{key:"requisition_id",label:"Requisition"},{key:"outcome",label:"Outcome",render:row=><Badge value={row.outcome}/>},{key:"review_status",label:"Review",render:row=><Badge value={row.review_status}/>},{key:"selected_quote_id",label:"Selected quote"},{key:"created_at",label:"Created",render:row=>formatTime(row.created_at)}]}/>}
    </Card><Modal drawer open={!!selected} title={selected?.requisition_id||"Recommendation"} onClose={()=>setSelected(undefined)}>
      {selected&&<><Badge value={selected.outcome}/><Evidence details={selected.details} quote={selected.selected_quote_id}/></>}
    </Modal></>;
}
export function Approvals({notify,reviewer}:{notify:(message:string)=>void;reviewer:string}) {
  const queue=useData<Pending[]>("/reviews");
  const history=useData<Row[]>("/review-history");
  const docs=useData<Row[]>("/documents");
  const [selected,setSelected]=useState<Pending>(),[doc,setDoc]=useState<Row>(),[name,setName]=useState(reviewer),[comments,setComments]=useState("");
  const [action,setAction]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const extraction=useData<Row>(doc?`/documents/${doc.document_id}/extraction`:null);
  const signoffs=useData<{managed:boolean;amount_paise?:number;roles:string[];signed:{role:string;reviewer:string;created_at:string}[]}>(selected?"/approvals/"+selected.recommendation_id:null);
  const request=useData<{requisition:Row;lines:Row[]}>(selected?"/requisitions/"+selected.requisition_id:null);
  const [role,setRole]=useState("");
  const remaining=signoffs.data?.roles.filter(item=>!signoffs.data?.signed.some(signed=>signed.role===item))||[];
  function close(){setRole("");if(busy)return;setSelected(undefined);setDoc(undefined);setComments("");setAction("");setError("");}
  async function submit(){
    if ((!selected&&!doc)||!name.trim()||!action||busy)return;
    setBusy(true);setError("");
    try{
      const result=await post<{remaining_roles?:string[]}>(selected?`/reviews/${selected.recommendation_id}`:`/documents/${doc?.document_id}/review`,{reviewer:name.trim(),action,comments:comments.trim(),role:selected&&action==="approved"&&role?role:null});
      notify(result.remaining_roles?.length?"Signoff recorded. Additional roles remain.":"Reviewer decision recorded.");setRole("");
      setSelected(undefined);setDoc(undefined);setAction("");setComments("");
      await Promise.all([queue.reload(),history.reload(),docs.reload()]);
    }catch(err){setError((err as Error).message);}finally{setBusy(false);}
  }
  return <>
    <Card title="Pending recommendations" subtitle="Each decision is recorded with the reviewer and comments."><Feedback {...queue}/>
      {queue.data&&<Table rows={queue.data} onSelect={setSelected} empty="No recommendations await a decision." columns={[
        {key:"requisition_id",label:"Requisition"},{key:"outcome",label:"Outcome",render:row=><Badge value={row.outcome}/>},{key:"selected_quote_id",label:"Quotation"},{key:"created_at",label:"Submitted",render:row=>formatTime(row.created_at)}]}/>}</Card>
    <Card title="Document exceptions"><Feedback {...docs}/>{docs.data&&<Table rows={docs.data.filter(row=>row.status==="needs_review")} onSelect={setDoc}
      columns={rowColumns([["source_filename","Document"],["status","Status"],["created_at","Created"]])} empty="No extractions require review."/>}</Card>
    <Card title="Decision history"><Feedback {...history}/>{history.data&&<Table rows={history.data} columns={rowColumns([["action","Decision"],["reviewer","Reviewer"],["comments","Comments"],["created_at","Date"],["recommendation_id","Recommendation"]])}/>}</Card>
    <Modal drawer open={!!selected||!!doc} title={selected?.requisition_id||String(doc?.source_filename||"Review")} onClose={close}>
      {selected&&<>
        <Feedback error={signoffs.error||request.error} loading={signoffs.loading||request.loading}/>
        {request.data&&<details className="evidence"><summary>Requisition details</summary><div className="list-item">{String(request.data.requisition.requester_department)} <Badge value={String(request.data.requisition.workflow_status)}/></div><Table rows={request.data.lines} columns={rowColumns([["sku","Product"],["quantity","Qty"],["estimated_unit_price_paise","Estimated price"]])}/></details>}
        {signoffs.data?.managed&&<div className="notice stack"><strong>Approval thresholds</strong><p>Review amount {money(signoffs.data.amount_paise||0)} ? Required roles {signoffs.data.roles.map(titleCase).join(", ")||"Unavailable"}</p>{signoffs.data.signed.map(item=><small key={item.role}>{titleCase(item.role)} ? {item.reviewer} ? {formatTime(item.created_at)}</small>)}</div>}
        <Evidence details={JSON.parse(selected.details_json) as Decision} quote={selected.selected_quote_id}/>
      </>}
      {doc&&<><Feedback {...extraction}/>{extraction.data&&<Json value={extraction.data}/>}</>}
      <form className="stack" onSubmit={e=>{e.preventDefault();void submit();}}>
        <label className="field">Reviewer name<input required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>
        <label className="field">Decision<select required value={action} onChange={e=>setAction(e.target.value)}><option value="">Choose a decision</option><option value="approved">Approve</option><option value="rejected">Reject</option><option value="needs_changes">Request changes</option></select></label>
        {action==="approved"&&signoffs.data?.managed&&<label className="field">Approval role<select required value={role} onChange={e=>setRole(e.target.value)}><option value="">Select a required role</option>{remaining.map(item=><option key={item} value={item}>{titleCase(item)}</option>)}</select></label>}
        <label className="field">Comments<textarea rows={3} maxLength={2000} value={comments} onChange={e=>setComments(e.target.value)}/></label>
        <Feedback error={error}/><Button type="submit" variant="primary" disabled={busy||!name.trim()||!action||!!(selected&&signoffs.loading)||!!(action==="approved"&&signoffs.data?.managed&&!role)}>{busy?"Savingâ€¦":"Record decision"}</Button>
      </form>
    </Modal>
  </>;
}
export function History() {
  const logs=useData<Execution[]>("/execution-logs?limit=500");
  const reviews=useData<Row[]>("/review-history");
  const recommendations=useData<Recommendation[]>("/recommendations");
  const [search,setSearch]=useState(""),[status,setStatus]=useState(""),[detail,setDetail]=useState<Execution>();
  const rows=(logs.data||[]).filter(row=>(!status||row.status===status)&&`${row.workflow_id} ${row.agent_name} ${row.error_code||""}`.toLowerCase().includes(search.toLowerCase()));
  const related=recommendations.data?.find(row=>row.details.evidence?.workflow_id===detail?.workflow_id);
  return <><Card title="Execution register" subtitle="Search the most recent 500 recorded events.">
    <div className="toolbar mb-3"><input className="search-input" aria-label="Search executions" placeholder="Workflow, agent or error" value={search} onChange={e=>setSearch(e.target.value)}/>
      <label className="field">Status<select value={status} onChange={e=>setStatus(e.target.value)}><option value="">All states</option><option value="started">Running</option><option value="succeeded">Completed</option><option value="failed">Failed</option><option value="skipped">Skipped</option></select></label><Button onClick={()=>void logs.reload()}>Refresh</Button></div>
    <Feedback {...logs}/>{logs.data&&<Table rows={rows} onSelect={setDetail} columns={[
      {key:"workflow_id",label:"Workflow ID"},{key:"agent_name",label:"Agent"},{key:"status",label:"Status",render:row=><Badge value={row.status}/>},{key:"created_at",label:"Started",render:row=>formatTime(row.created_at)},{key:"duration_ms",label:"Duration (ms)"},{key:"error_code",label:"Error"}]}/>}
    </Card>
    <Modal drawer title={detail?.agent_name.replaceAll("_"," ")||"Execution"} open={!!detail} onClose={()=>setDetail(undefined)}>
      {detail&&<><Badge value={detail.status}/><p>Workflow: {detail.workflow_id}</p><p>Started: {formatTime(detail.created_at)}</p>
        {detail.duration_ms!==null&&<p>Completed: {formatTime(new Date(new Date(detail.created_at).getTime()+detail.duration_ms).toISOString())} Â· {detail.duration_ms} ms</p>}
        {detail.error_code&&<Feedback error={detail.error_code}/>}<h3 className="font-semibold">Recorded output</h3><Json value={detail.output}/>
        {related&&<><h3 className="font-semibold">Related recommendation</h3><p>{related.requisition_id} Â· {related.outcome}</p>
          <Table rows={(reviews.data||[]).filter(row=>row.recommendation_id===related.recommendation_id)} columns={rowColumns([["action","Decision"],["reviewer","Reviewer"],["comments","Comments"]])}/></>}
      </>}
    </Modal>
  </>;
}
