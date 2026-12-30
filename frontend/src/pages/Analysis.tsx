import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { post, useData } from "../api";
import { useRequisition } from "../components/requisition";
import { Badge, Button, Card, Empty, Feedback, Json, Modal, money, rowColumns, Table, titleCase } from "../components/ui";
import type { Finding, QuoteLine, Ranking, Row } from "../types";

const quoteColumns = rowColumns([["supplier_name","Supplier"],["sku","Item"],["quote_id","Quotation"],["quantity","Qty"],
  ["unit_price_paise","Unit price"],["discount_paise","Discount"],["tax_amount_paise","GST"],["shipping_paise","Shipping"],
  ["line_total_paise","Line total"],["lead_days","Lead days"],["valid_until","Valid until"],["comparison_date","Historical comparison date"],["current_validity","Current validity"],["eligibility","Historical eligibility"]]);
function canonical(value: unknown):string {
  if(value && typeof value==="object" && !Array.isArray(value)) return JSON.stringify(Object.fromEntries(Object.entries(value).sort(([a],[b])=>a.localeCompare(b)).map(([key,entry])=>[key,canonical(entry)])));
  return JSON.stringify(value);
}
function sameSpec(row:QuoteLine) {
  try{return canonical(JSON.parse(String(row.quoted_spec_json)))===canonical(JSON.parse(String(row.required_spec_json)));}
  catch{return null;}
}
export function Quotations() {
  const req=useRequisition();
  const quoteQuery=useData<QuoteLine[]>(req.id?`/requisitions/${req.id}/quotation-lines`:null);
  const rank=useData<Ranking>(req.id?`/requisitions/${req.id}/suppliers`:null);
  const [search,setSearch]=useState(""),[eligibleOnly,setEligibleOnly]=useState(false),[detail,setDetail]=useState<Row>();
  const comparison=useData<{offers:Row[];lowest_eligible:Row|null;lowest_listed:Row|null;eligible_price_spread_paise:number|null; decision:{warnings:string[]}}>(req.id?"/comparisons/"+req.id:null);
  const exceptions=useData<Row[]>(req.id?"/policy-exceptions?requisition_id="+req.id:null);
  const quoteOffers=(comparison.data?.offers||[]).filter(row=>(!eligibleOnly||row.eligible_full_scope)&&String(row.supplier_name+" "+row.quote_id).toLowerCase().includes(search.toLowerCase()));
  const eligible=new Set(rank.data?.rankings.flatMap(item=>item.eligible_quote_line_ids)||[]);
  const offers=(quoteQuery.data||[]).map(row=>({...row,eligibility:rank.data?(eligible.has(row.quote_line_id)?"Eligible":"Excluded"):"Unavailable",specification_match:sameSpec(row)}))
    .filter(row=>(!eligibleOnly||row.eligibility==="Eligible")&&`${row.supplier_name} ${row.sku} ${row.quote_id}`.toLowerCase().includes(search.toLowerCase()));
  return <>
    <Card title="Compare supplier offers" subtitle="Historical simulation uses the recorded comparison date. Current validity is shown separately."><div className="filter-bar">{req.field}<label className="field">Filter offers<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Supplier, item or quote"/></label>
      <label className="inline"><input type="checkbox" checked={eligibleOnly} onChange={e=>setEligibleOnly(e.target.checked)}/> Historically eligible only</label></div></Card>
    <Feedback error={rank.error||quoteQuery.error} loading={rank.loading||quoteQuery.loading}/>
    {rank.data&&<div className="metric-list">{rank.data.rankings.slice(0,3).map((item,index)=><Card key={item.supplier_id} title={item.supplier_name} subtitle={index===0?"Top-ranked at historical comparison":"Historical alternative"}>
      <strong className="text-2xl">{item.weighted_score}</strong><p className="muted">Weighted score</p><p>Price {item.price_score} · Delivery {item.delivery_score}</p></Card>)}</div>}
    <Card title="Side-by-side offer evaluation" subtitle="Full-scope eligibility and assessed costs from the procurement engine.">
      <Feedback {...comparison}/>
      {comparison.data?.lowest_eligible&&<p className="notice mb-3">Lowest eligible offer <strong>{String(comparison.data.lowest_eligible.supplier_name)} ? {money(Number(comparison.data.lowest_eligible.evaluated_paise))}</strong>{comparison.data.eligible_price_spread_paise!=null&&<> ? Eligible price spread {money(comparison.data.eligible_price_spread_paise)}</>}</p>}
      {quoteOffers.length>0?<div className="table-scroll"><table className="offer-matrix"><thead><tr><th>Comparison</th>{quoteOffers.map(row=><th key={String(row.quote_id)}>{String(row.supplier_name)}<small className="block">{String(row.quote_id)}</small></th>)}</tr></thead><tbody>
      {[["subtotal_paise","Subtotal"],["discount_paise","Discount"],["gst_paise","GST"],["shipping_paise","Shipping"],["evaluated_paise","Evaluated total"],["lead_days","Lead days"],["payment_terms_days","Payment days"],["eligible_full_scope","Eligibility"],["flags","Flags"]].map(([key,label])=><tr key={key}><td>{label}</td>{quoteOffers.map(row=><td key={String(row.quote_id)}>{key.endsWith("_paise") ? money(Number(row[key])) : key==="eligible_full_scope" ? <Badge value={row[key]?"eligible":"excluded"}/> : Array.isArray(row[key]) ? (row[key] as string[]).join(" ")||"?" : String(row[key]??"Unavailable")}</td>)}</tr>)}
      </tbody></table></div>:!comparison.loading&&<Empty message="No offers match this selection."/>}
      {comparison.data?.decision.warnings.map(warning=><p className="notice mt-2" key={warning}>{warning}</p>)}
    </Card>
    <Card title="Recorded policy exceptions"><Feedback {...exceptions}/>{exceptions.data&&<Table rows={exceptions.data} columns={rowColumns([["rule_id","Rule"],["severity","Severity"],["reason","Reason"],["corrective_action","Corrective action"]])}/>}</Card>
    <Card title="Line-by-line comparison"><Table<Row> rows={offers} columns={[...quoteColumns,...rowColumns([["specification_match","Specification match"]])]} onSelect={setDetail} empty="No quotation lines match your filters."/></Card>
    <Modal open={!!detail} drawer title={String(detail?.quote_id||"Quotation")} onClose={()=>setDetail(undefined)}><Json value={detail}/></Modal>
  </>;
}
export function Suppliers() {
  const directory=useData<Row[]>("/supplier-directory");
  const performance=useData<Row[]>("/supplier-performance");
  const [supplier,setSupplier]=useState<Row>(),[search,setSearch]=useState("");
  const req=useRequisition();
  const ranks=useData<Ranking>(req.id?`/requisitions/${req.id}/suppliers`:null);
  const selectedId=new URLSearchParams(location.hash.split("?")[1]).get("supplier");
  const [dismissed,dismiss]=useState(false);
  const activeSupplier=supplier||(!dismissed&&selectedId?directory.data?.find(row=>row.supplier_id===selectedId):undefined);
  const id=activeSupplier?.supplier_id;
  const history=useData<Row[]>(id?`/supplier-directory/${id}/quotations`:null);
  const scores=ranks.data?.rankings.find(item=>item.supplier_id===id);
  return <>
    <Card title="Supplier directory" action={<input className="search-input" aria-label="Search suppliers" placeholder="Search suppliers" value={search} onChange={e=>setSearch(e.target.value)}/>}>
      <Feedback {...directory}/>{directory.data&&<Table rows={directory.data.filter(row=>JSON.stringify(row).toLowerCase().includes(search.toLowerCase()))}
        columns={rowColumns([["name","Supplier"],["supplier_id","ID"],["active","Active"],["approved_categories","Approved categories"],["quotation_count","Quotations"]])} onSelect={setSupplier}/>}
    </Card>
    <Card title="Price and delivery competitiveness" subtitle="Historical quote-based competitiveness. Receipt quality and delivery performance are shown separately when available.">{req.field}<Feedback {...ranks}/>
      {ranks.data&&<Table rows={ranks.data.rankings} columns={[{key:"supplier_name",label:"Supplier"},{key:"weighted_score",label:"Rank score"},{key:"price_score",label:"Price"},{key:"delivery_score",label:"Quoted delivery"},{key:"quality_score",label:"Receipt quality"}]}
        onSelect={row=>setSupplier(directory.data?.find(value=>value.supplier_id===row.supplier_id))}/>}</Card>
    <Modal drawer open={!!activeSupplier} title={String(activeSupplier?.name||"Supplier")} onClose={()=>{setSupplier(undefined);dismiss(true);}}>
      {activeSupplier&&<dl className="stack">{Object.entries(activeSupplier).map(([key,value])=><div className="list-item" key={key}><dt className="muted">{key.replaceAll("_"," ")}</dt><dd>{typeof value==="boolean"?(value?"Yes":"No"):String(value??"—")}</dd></div>)}</dl>}
      {scores&&<p className="notice">Requisition score {scores.weighted_score} · Price {scores.price_score} · Quoted delivery score {scores.delivery_score}</p>}
      <h3 className="font-semibold">Receipt performance</h3><Feedback {...performance}/>
      {performance.data&&<Table rows={performance.data.filter(row=>row.supplier_id===id)}
        columns={rowColumns([["data_status","Status"],["on_time_rate","On-time rate"],["quality_pass_rate","Quality pass rate"]])} empty="No receipt-based performance is available."/>}
      <h3 className="font-semibold">Quotation history</h3><Feedback {...history}/>{history.data&&<p className="notice">{history.data.length} historical quotations with line records</p>}{history.data&&<Table rows={history.data} columns={rowColumns([["quote_id","Quotation"],["quote_date","Date"],["total_paise","Total"],["lead_days","Lead days"]])}/>}
    </Modal>
  </>;
}
export function Anomalies() {
  const req=useRequisition();
  type Screening = {model_version:string;screened_count:number;training_count:number;findings:Finding[]};
  const path=req.id?`/requisitions/${req.id}/anomaly-screening`:null;
  const saved=useData<Screening|null>(path);
  const [detail,setDetail]=useState<Finding>(),[error,setError]=useState(""),[loading,setLoading]=useState(false);
  const offers=useData<QuoteLine[]>(req.id?`/requisitions/${req.id}/quotation-lines`:null);
  const result=saved.data;
  const findings=result?.findings;
  const rules=useData<Row[]>("/policy-exceptions");
  const model=useData<Row>("/models/anomaly");
  const [severity,setSeverity]=useState("");
  const match=(id:string)=>offers.data?.find(row=>row.quote_line_id===id);
  async function scan(){
    if (!path) return;
    setLoading(true);setError("");
    try{await post<Screening>(path, {}); await saved.reload();}
    catch(err){setError((err as Error).message);}finally{setLoading(false);}
  }
  const flaggedRows=(findings||[]).filter(row=>!severity||row.severity===severity).map(finding=>{ const quote=match(finding.quote_line_id); return {...finding,supplier:quote?.supplier_name,item:quote?.sku,quotation:quote?.quote_id}; });
  const line=detail&&match(detail.quote_line_id);
  const feature=detail?.features.log_relative_unit_price;
  const median=line&&feature&&feature>0?line.unit_price_paise/Math.expm1(feature):null;
  return <>
    <Card title="Price screening" subtitle="Isolation Forest flags patterns for analyst review."><div className="filter-bar">{req.field}
      <Button variant="primary" disabled={!req.id||loading} onClick={()=>void scan()}>{loading?"Screening…":"Run price screening"}</Button></div></Card>
    <Feedback error={error||saved.error||offers.error} loading={loading||saved.loading}/>
    {findings&&<Card title="Flagged quotation lines" subtitle={`${result?.model_version} | ${result?.screened_count} lines screened | ${findings.length} anomalies detected`}>{findings.length>0&&<div className="chart"><ResponsiveContainer><BarChart data={findings}>
      <CartesianGrid className="chart-grid" strokeDasharray="4 4"/><XAxis dataKey="quote_line_id" hide/><YAxis domain={[0,1]}/><Tooltip/><Bar dataKey="anomaly_score" name="Isolation Forest score" fill="#7863e8"/></BarChart></ResponsiveContainer></div>}
      <label className="field mb-3">Severity<select value={severity} onChange={e=>setSeverity(e.target.value)}><option value="">All severities</option>{[...new Set(findings.map(row=>row.severity))].map(value=><option key={value} value={value}>{titleCase(value)}</option>)}</select></label><Table rows={flaggedRows} onSelect={setDetail} empty={result?.screened_count ? "No anomalies detected in the screened quote lines." : "No lines were screened for this requisition."} columns={[
        {key:"supplier",label:"Supplier"},{key:"item",label:"Item"},{key:"quotation",label:"Quotation"},{key:"quote_line_id",label:"Quote line"},{key:"anomaly_score",label:"Score",render:row=>row.anomaly_score.toFixed(3)},
        {key:"severity",label:"Severity",render:row=><Badge value={row.severity}/>},{key:"explanation",label:"Reason"}]}/>
    </Card>}
    {findings&&offers.data&&<Card title="Quoted price comparison"><Table<Row> rows={offers.data} columns={quoteColumns.filter(col=>col.key!=="eligibility")}/></Card>}
    <div className="grid-2 grid-equal"><Card title="Policy and sourcing risk"><Feedback {...rules}/>{rules.data&&<Table rows={rules.data.filter(row=>!req.id||row.requisition_id===req.id)} columns={rowColumns([["rule_id","Rule"],["severity","Severity"],["status","Status"],["reason","Evidence"]])}/>}</Card><Card title="Model information"><Feedback {...model}/>{model.data&&<><div className="list-item">Algorithm <strong>{String(model.data.algorithm)}</strong></div><div className="list-item">Training observations <strong>{String(model.data.training_rows)}</strong></div><p className="muted">Flags are investigation signals. Review the model sample and feature evidence before acting.</p><details className="evidence"><summary>Evaluation details</summary><Json value={model.data.evaluation}/></details></>}</Card></div>
    <Modal drawer open={!!detail} title={detail?.quote_line_id||"Anomaly"} onClose={()=>setDetail(undefined)}>
      {detail&&<><Badge value={detail.severity}/><p>{detail.explanation}</p><p className="muted">Review signal · analyst inspection required</p>
        {line&&<><h3>{line.supplier_name} · {line.sku}</h3><div className="list-item">Quoted unit price <b>{money(line.unit_price_paise)}</b></div>
          {median!==null&&<><div className="list-item">Model peer median <b>{money(median)}</b></div><div className="list-item">Price deviation <b>{((line.unit_price_paise/median-1)*100).toFixed(1)}%</b></div></>}</>}
        <Json value={detail.features}/></>}
    </Modal>
  </>;
}
