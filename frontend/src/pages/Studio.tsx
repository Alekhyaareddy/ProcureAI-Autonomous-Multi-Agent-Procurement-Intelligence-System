import { useMemo, useState } from "react";
import { ArrowRight, BrainCircuit, Calculator, FileSearch, ShieldAlert, Sparkles, UsersRound } from "lucide-react";
import { motion, useReducedMotion } from "framer-motion";
import { post, useData } from "../api";
import { useRequisition } from "../components/requisition";
import { Badge, Button, Card, Empty, Feedback, formatTime, Json, Modal, Table, titleCase } from "../components/ui";
import type { DocumentSummary, Execution } from "../types";

const agents = [
  ["requisition_analysis","Requisition analysis",FileSearch,"Validate requested scope and required fields."],
  ["quotation_analysis","Quotation analysis",Calculator,"Verify costs and compare recorded offers."],
  ["supplier_evaluation","Supplier evaluation",UsersRound,"Rank suppliers that meet eligibility checks."],
  ["price_anomaly","Anomaly screening",ShieldAlert,"Flag unusual quotation line prices."],
  ["policy_rag","Policy retrieval",BrainCircuit,"Retrieve policy rules and evidence."],
  ["procurement_decision","Recommendation",Sparkles,"Combine the results for human review."],
] as const;
export function Studio({notify}:{notify:(message:string)=>void}) {
  const req=useRequisition();
  const documents=useData<DocumentSummary[]>("/documents");
  const history=useData<Execution[]>("/execution-logs?limit=180",2500);
  const [selected,setSelected]=useState<string[]>([]),[workflow,setWorkflow]=useState(""),[running,setRunning]=useState(false);
  const [inspect,setInspect]=useState<string>(),[error,setError]=useState(""),[recId,setRecId]=useState("");
  const [runInputs,setRunInputs]=useState<{workflow:string;requisition_id:string;document_ids:string[]}>();
  const live=useData<Execution[]>(workflow?`/execution-logs?workflow_id=${workflow}`:null,running?750:0);
  const reduce=useReducedMotion();
  const runs=useMemo(()=>[...new Set((history.data||[]).map(row=>row.workflow_id))],[history.data]);
  const associated=(history.data||[]).filter(row=>workflow && (
    (runInputs?.workflow===workflow && runInputs.document_ids.includes(String(row.output.document_id))) ||
    (recId && row.output.recommendation_id===recId)));
  const rows=workflow?[...(live.data||[]),...associated]:history.data||[];
  const events=rows.filter(row=>row.agent_name===inspect);
  async function run() {
    if (!req.id||running) return;
    const id=crypto.randomUUID();
    setWorkflow(id);setError("");setRecId("");setRunning(true);
    setRunInputs({workflow:id,requisition_id:req.id,document_ids:selected});
    try {
      const result=await post<{workflow_id:string;recommendation_id:string}>("/workflows/run",{requisition_id:req.id,document_ids:selected,workflow_id:id});
      setRecId(result.recommendation_id);
      notify("Recommendation saved for human review.");
    } catch(err) {setError((err as Error).message);}
    finally {setRunning(false);void history.reload();}
  }
  return <>
    <Card title="Run procurement analysis" subtitle="Choose a requisition and optionally attach extracted quotations.">
      <div className="filter-bar">{req.field}<Button variant="primary" disabled={running||!req.id} onClick={()=>void run()}><Sparkles size={15}/>{running?"Analysis running…":"Run analysis"}</Button></div>
      <details className="evidence"><summary>Attach documents ({selected.length})</summary><Feedback {...documents}/>
        {documents.data?.length===0&&<p className="muted mt-2">Upload a quotation in Documents to attach it here.</p>}
        {documents.data?.map(doc=><label className="inline mt-2" key={doc.document_id}><input type="checkbox" disabled={running||(!selected.includes(doc.document_id)&&selected.length>=10)} checked={selected.includes(doc.document_id)}
          onChange={e=>setSelected(e.target.checked?[...selected,doc.document_id]:selected.filter(id=>id!==doc.document_id))}/>{doc.source_filename}</label>)}</details>
      <Feedback error={error}/>
      {recId&&<Button asChild variant="ghost"><a href="#recommendations">Inspect generated recommendation <ArrowRight size={14}/></a></Button>}
    </Card>
    <Card title="Agent execution map" subtitle={workflow?"Selected workflow · SQLite execution events":"Latest recorded activity per agent"}
      action={<label className="field"><span className="sr-only">Workflow</span><select disabled={running} value={workflow} onChange={e=>{setWorkflow(e.target.value);setRecId("");}}>
        <option value="">Latest agent activity</option>{[...new Set([...(workflow?[workflow]:[]),...runs])].map(id=><option key={id} value={id}>{id.slice(0,8)}…</option>)}
      </select></label>}>
      <Feedback error={live.error||history.error} loading={workflow?live.loading:history.loading}/>
      <div className="agent-grid">{agents.map(([key,label,Icon,purpose],index)=>{
        const latest=rows.find(row=>row.agent_name===key);
        return <motion.button key={key} className="agent" whileHover={reduce?undefined:{y:-3}} onClick={()=>setInspect(key)}>
          <span className="agent-top"><Icon size={19}/><span>{String(index+1).padStart(2,"0")}</span></span>
          <span className="agent-title">{label}</span><span className="muted text-xs">{purpose}</span>
          <Badge value={latest?.status||(running?"pending":"no recorded run")}/>
          <span className="agent-time">{latest?formatTime(latest.created_at):"?"}</span>
          {(index+1)%3!==0&&<ArrowRight className="connector" size={14}/>}
        </motion.button>;
      })}</div>
    </Card>
    <Card title="Execution sequence"><Table rows={[...rows].sort((a,b)=>a.created_at.localeCompare(b.created_at))}
      empty="Run analysis or upload a document to create execution events."
      columns={[{key:"agent_name",label:"Agent",render:row=>titleCase(row.agent_name)},{key:"status",label:"State",render:row=><Badge value={row.status}/>},
        {key:"created_at",label:"Started",render:row=>formatTime(row.created_at)},{key:"duration_ms",label:"Duration (ms)"},{key:"execution_id",label:"Ended",render:row=>row.duration_ms==null?"?":formatTime(new Date(new Date(row.created_at).getTime()+row.duration_ms).toISOString())},{key:"error_code",label:"Error"}]}
      onSelect={row=>setInspect(row.agent_name)}/></Card>
    <Modal drawer open={!!inspect} onClose={()=>setInspect(undefined)} title={agents.find(([key])=>key===inspect)?.[1]||titleCase(inspect||"Execution")}>
      {runInputs?.workflow===workflow&&<><h3 className="font-semibold">Workflow inputs</h3><Json value={runInputs}/></>}
      {events.length?events.map(row=><details className="evidence" key={row.execution_id} open={events.length===1}>
        <summary>{formatTime(row.created_at)} · {titleCase(row.status)}</summary>
        <p className="muted my-2">Execution {row.execution_id}</p>
        {row.error_code&&<Feedback error={row.error_code}/>}<h3 className="font-semibold">Recorded output and evidence</h3><Json value={row.output}/>
      </details>):<Empty message="No execution is recorded for this agent in the selected scope."/>}
    </Modal>
  </>;
}
