import { useEffect, useRef, useState } from "react";
import { Download, Filter, RefreshCw } from "lucide-react";
import { base, useData } from "../api";
import { Badge, Button, Card, Empty, Feedback, formatTime, Json, Modal, money, rowColumns, Table, titleCase } from "../components/ui";
import type { Recommendation, Row } from "../types";
import { type AnalyticsData, totalBy } from "./Overview";

function Plot({series,category=false}:{series:{name:string;value:number}[];category?:boolean}) {
  const node=useRef<HTMLDivElement>(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    const element=node.current;
    if(!element||!series.length)return;
    let cancelled=false,purge:(node:HTMLDivElement)=>void;
    void import("plotly.js-basic-dist-min").then(async ({default:Plotly})=>{
      if(cancelled)return;
      purge=Plotly.purge;
      const theme=getComputedStyle(element), ink=theme.getPropertyValue("--muted").trim(), line=theme.getPropertyValue("--line").trim();
      const values=series.map(row=>row.value/100),names=series.map(row=>row.name);
      const trace=category?{type:"bar",x:names,y:values,marker:{color:"#807df4"}}:
        {type:"scatter",mode:"lines+markers",x:names,y:values,fill:"tozeroy",fillcolor:"rgba(93,130,250,.15)",line:{color:"#7097ff",width:3},marker:{size:5}};
      await Plotly.react(element,[{...trace,hovertemplate:"%{x}<br>INR %{y:,.2f}<extra></extra>"}],
        {autosize:true,height:285,margin:{t:12,r:12,b:62,l:65},paper_bgcolor:"transparent",plot_bgcolor:"transparent",
          font:{color:ink,size:11,family:"Inter, Segoe UI, sans-serif"},xaxis:{showgrid:false,automargin:true},
          yaxis:{gridcolor:line,zeroline:false,title:{text:"INR"}}},{responsive:true,displayModeBar:false});
    }).catch(()=>{if(!cancelled)setError("Unable to render this chart.");});
    return()=>{cancelled=true;purge?.(element);};
  },[series,category]);
  return series.length?<><Feedback error={error}/><div ref={node} className="plot-chart" aria-label={category?"Quoted value by category":"Monthly quoted value"}/></>:<Empty message="No INR quotations in this selection."/>;
}
const reports=["requisitions","quotations","suppliers","policy-exceptions","anomalies","analytics","decisions"];

export function Analytics() {
  const [category,setCategory]=useState(""),[supplier,setSupplier]=useState(""),[status,setStatus]=useState(""),[start,setStart]=useState(""),[end,setEnd]=useState("");
  const [report,setReport]=useState("analytics"),[format,setFormat]=useState("csv"),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const products=useData<Row[]>("/products"), suppliers=useData<Row[]>("/supplier-directory");
  const decisions=useData<Recommendation[]>("/recommendations?limit=500");
  const params=new URLSearchParams({category,supplier,status});
  if(start)params.set("start",start);
  if(end)params.set("end",end);
  const data=useData<AnalyticsData>("/analytics?"+params.toString());
  const points=(data.data?.quoted||[]).filter(row=>row.currency==="INR");
  const total=points.reduce((sum,row)=>sum+row.quoted_paise,0);
  const monthly=totalBy(points,row=>row.month,row=>row.quoted_paise).sort((a,b)=>a.name.localeCompare(b.name));
  const categories=totalBy(points,row=>titleCase(row.category),row=>row.quoted_paise);
  const bySupplier=totalBy(points,row=>row.supplier,row=>row.quoted_paise).sort((a,b)=>b.value-a.value);
  async function download(){
    setBusy(true);setError("");
    try{
      const response=await fetch(base+"/reports/"+report+"?format="+format);
      if(!response.ok)throw new Error("Report generation failed (HTTP "+response.status+").");
      const link=document.createElement("a");link.href=URL.createObjectURL(await response.blob());link.download="procureai-"+report+"."+format;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }catch(err){setError((err as Error).message);}finally{setBusy(false);}
  }
  return <>
    <Card title="Analysis filters" action={<Button variant="ghost" onClick={()=>{setCategory("");setSupplier("");setStatus("");setStart("");setEnd("");}}><RefreshCw size={14}/> Reset</Button>}>
      <div className="toolbar"><Filter size={16} className="muted"/>
        <label className="field">From<input type="date" max={end||undefined} value={start} onChange={e=>setStart(e.target.value)}/></label>
        <label className="field">To<input type="date" min={start||undefined} value={end} onChange={e=>setEnd(e.target.value)}/></label>
        <label className="field">Category<select value={category} onChange={e=>setCategory(e.target.value)}><option value="">All categories</option>{[...new Set(products.data?.map(row=>String(row.category)))].map(value=><option key={value} value={value}>{titleCase(value)}</option>)}</select></label>
        <label className="field">Supplier<select value={supplier} onChange={e=>setSupplier(e.target.value)}><option value="">All suppliers</option>{suppliers.data?.map(row=><option key={String(row.supplier_id)} value={String(row.supplier_id)}>{String(row.name)}</option>)}</select></label>
        <label className="field">Requisition status<select value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statuses</option>{["draft","submitted","in_review","under_review","approved","fulfilled","completed","cancelled","rejected"].map(value=><option key={value} value={value}>{titleCase(value)}</option>)}</select></label>
      </div><Feedback error={products.error||suppliers.error}/>
    </Card>
    <Feedback {...data}/>
    {data.data&&<>
      <div className="metric-list"><Card title="Quoted value"><strong className="text-xl">{money(total)}</strong><p className="muted">Sum of INR offers in this selection</p></Card>
        <Card title="Recorded spend"><strong className="text-xl">{data.data.recorded_spend_paise==null?"Unavailable":money(data.data.recorded_spend_paise)}</strong><p className="muted">Invoice and payment records</p></Card>
        <Card title="Policy exceptions"><strong className="text-xl">{data.data.policy_exceptions.length}</strong><p className="muted">Stored exceptions in this selection</p></Card></div>
      <div className="grid-2"><Card title="Monthly quoted value"><Plot series={monthly}/></Card><Card title="Category comparison"><Plot category series={categories}/></Card></div>
      <div className="grid-2 grid-equal"><Card title="Supplier totals"><Table rows={bySupplier} columns={[{key:"name",label:"Supplier"},{key:"value",label:"Quoted value",render:row=>money(row.value)}]}/></Card>
        <Card title="Policy exceptions"><Table rows={data.data.policy_exceptions} columns={rowColumns([["requisition_id","Requisition"],["category","Category"],["severity","Severity"],["available_quote_count","Offers found"]])}/></Card></div>
    </>}
    <div className="grid-2 grid-equal"><Card title="Recommendation outcomes" subtitle="Latest registry entries across all requisitions"><Feedback {...decisions}/>{decisions.data&&<Table rows={totalBy(decisions.data,row=>row.outcome,()=>1)} columns={[{key:"name",label:"Outcome",render:r=><Badge value={r.name}/>},{key:"value",label:"Decisions"}]}/>}</Card>
      <Card title="Report exports" subtitle="Download a complete report from the current workspace."><div className="toolbar"><label className="field">Report<select value={report} onChange={e=>setReport(e.target.value)}>{reports.map(value=><option key={value} value={value}>{titleCase(value.replaceAll("-"," "))}</option>)}</select></label>
        <label className="field">Format<select value={format} onChange={e=>setFormat(e.target.value)}><option value="csv">CSV</option><option value="pdf">PDF</option></select></label></div>
        <Button className="mt-3" variant="primary" disabled={busy} onClick={()=>void download()}><Download size={15}/> {busy?"Generating…":"Download report"}</Button><Feedback error={error}/></Card></div>
  </>;
}
export function Audit() {
  const audit=useData<Row[]>("/audit-logs?limit=500");
  const [search,setSearch]=useState(""),[action,setAction]=useState(""),[record,setRecord]=useState<Row>();
  const actions=[...new Set(audit.data?.map(row=>String(row.action)))].sort();
  const rows=(audit.data||[]).filter(row=>(!action||row.action===action)&&JSON.stringify(row).toLowerCase().includes(search.trim().toLowerCase()));
  return <><Card title="Workspace activity" subtitle="Search the latest 500 recorded events." action={<Button onClick={()=>void audit.reload()}><RefreshCw size={15}/> Refresh</Button>}>
    <div className="toolbar mb-3"><input aria-label="Search audit trail" className="search-input" placeholder="Action, identifier or detail" value={search} onChange={e=>setSearch(e.target.value)}/>
    <select aria-label="Filter activity" className="search-input" value={action} onChange={e=>setAction(e.target.value)}><option value="">All activity</option>{actions.map(value=><option value={value} key={value}>{titleCase(value)}</option>)}</select></div>
    <Feedback {...audit}/>{audit.data&&<Table rows={rows} onSelect={setRecord} columns={[
      {key:"action",label:"Activity",render:row=>titleCase(String(row.action))},{key:"entity_id",label:"Entity or workflow"},{key:"details",label:"Actor or event details"},
      {key:"created_at",label:"Timestamp",render:row=>formatTime(String(row.created_at))}]}/>}
  </Card><Modal title="Audit record" drawer open={!!record} onClose={()=>setRecord(undefined)}>{record&&<Json value={record}/>}</Modal></>;
}
