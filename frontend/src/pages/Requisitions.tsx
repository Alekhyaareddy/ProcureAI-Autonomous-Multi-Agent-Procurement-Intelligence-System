import { useState } from "react";
import { ArrowRight, Plus, Trash2 } from "lucide-react";
import { post, useData, write } from "../api";
import { Badge, Button, Card, Feedback, formatTime, money, Modal, rowColumns, Table, titleCase } from "../components/ui";
import type { Row } from "../types";

interface RequestRow { requisition_id:string; requester_department:string; cost_center:string; required_by:string; created_at:string; workflow_status:string; categories:string; estimate_paise:number; requirements:string|null }
interface Item { sku:string; name:string; category:string; baseline_unit_price_paise:number }
interface Line extends Row {line_id:string; sku:string; quantity:number; required_spec_json:string; estimated_unit_price_paise:number}
interface Detail {requisition:RequestRow; lines:Line[]; quotations:Row[]}
function exactPaise(value:string) {
  const match=/^(\d+)(?:\.(\d{1,2}))?$/.exec(value);
  if(!match)throw new Error("Enter a unit price with at most two decimal places.");
  const paise=Number(match[1])*100+Number((match[2]||"").padEnd(2,"0"));
  if(!Number.isSafeInteger(paise)||paise<1||paise>1_000_000_000)throw new Error("Unit price must be between INR 0.01 and INR 10,000,000.");
  return paise;
}
function specifications(value:string) {
  if(!value.trim())return null;
  const parsed:unknown=JSON.parse(value);
  if(parsed===null||typeof parsed!=="object"||Array.isArray(parsed))throw new Error("Specification overrides must be a JSON object.");
  return parsed;
}
const localDate = () => new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Kolkata"});
export function Requisitions({notify}:{notify:(message:string)=>void}) {
  const args=new URLSearchParams(location.hash.split("?")[1]);
  const [search,setSearch]=useState(""), [category,setCategory]=useState(""), [status,setStatus]=useState("");
  const [selected,select]=useState(args.get("requisition")||""), [editing,edit]=useState(args.has("new")?"new":""), [quoting,quote]=useState(false);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false),[complete,confirmComplete]=useState(false);
  const products=useData<Item[]>("/products");
  const all=useData<RequestRow[]>("/workspace/requisitions?limit=500");
  const detail=useData<Detail>(selected?"/requisitions/"+encodeURIComponent(selected):null);
  const audit=useData<Row[]>(selected?"/audit-logs?limit=500":null);
  const quotes=useData<Row[]>(quoting?"/supplier-directory":null);
  const records=(all.data||[]).filter(row=>(!category||row.categories?.split(",").includes(category))&&(!status||row.workflow_status===status)&&[row.requisition_id,row.requester_department,row.cost_center].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const saved=async (id:string,message:string)=>{edit("");quote(false);select(id);notify(message);await Promise.all([all.reload(),detail.reload(),audit.reload()]);};
  async function finish(){
    if(busy)return;
    setBusy(true);setError("");
    try {await post("/requisitions/"+selected+"/complete",{});confirmComplete(false);await saved(selected,"Requisition completed.");}
    catch(err){setError((err as Error).message);}
    finally {setBusy(false);}
  }
  const record=detail.data;
  return <>
    <Card title="Requisition register" subtitle="Filter by department, category, or workflow status." action={<Button variant="primary" onClick={()=>edit("new")}><Plus size={16}/> New requisition</Button>}>
      <div className="toolbar mb-4">
        <input className="search-input" aria-label="Search requisitions" placeholder="ID, department, or cost center" value={search} onChange={e=>setSearch(e.target.value)}/>
        <select className="search-input" aria-label="Filter by status" value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statuses</option>{[...new Set(all.data?.map(row=>row.workflow_status))].sort().map(value=><option value={value} key={value}>{titleCase(value)}</option>)}</select>
        <select className="search-input" aria-label="Filter by category" value={category} onChange={e=>setCategory(e.target.value)}><option value="">All categories</option>{[...new Set(products.data?.map(item=>item.category))].sort().map(value=><option key={value} value={value}>{titleCase(value)}</option>)}</select>
      </div>
      <Feedback {...all}/>{all.data&&<Table rows={records} onSelect={row=>{select(row.requisition_id);setError("");}} columns={[
        {key:"requisition_id",label:"Requisition",render:r=><strong>{r.requisition_id}</strong>},{key:"requester_department",label:"Department"},
        {key:"categories",label:"Category"},{key:"estimate_paise",label:"Estimate",render:r=>r.estimate_paise==null?"—":money(r.estimate_paise)},
        {key:"required_by",label:"Required by"},{key:"workflow_status",label:"Status",render:r=><Badge value={r.workflow_status}/>}]}/>}
    </Card>
    <Modal drawer title={selected||"Requisition"} description="Request details, quotation evidence, and recorded activity." open={!!selected&&!editing&&!quoting} onClose={()=>{if(!busy){select("");confirmComplete(false);}}}>
      <Feedback {...detail}/>{record&&<>
        <div className="toolbar"><Badge value={record.requisition.workflow_status}/><b>{record.requisition.requester_department}</b><span className="muted">{record.requisition.cost_center}</span></div>
        <div className="list-item">Required delivery <b>{record.requisition.required_by}</b></div>
        {record.requisition.requirements&&<p>{record.requisition.requirements}</p>}
        <h3>Requested items</h3><Table<Row> rows={record.lines} columns={rowColumns([["sku","Item"],["quantity","Qty"],["unit","UOM"],["estimated_unit_price_paise","Est. unit price"],["required_spec_json","Specifications"]])}/>
        <h3>Recorded quotations</h3><Table rows={record.quotations} columns={rowColumns([["supplier_name","Supplier"],["quote_id","Quotation"],["evaluated_paise","Evaluated value"]])}/>
        <div className="toolbar">
          {record.requisition.workflow_status==="draft"&&<Button variant="primary" onClick={()=>edit(selected)}>Edit or submit draft</Button>}
          {selected.startsWith("REQ-APP-")&&record.requisition.workflow_status==="submitted"&&<Button variant="primary" onClick={()=>quote(true)}>Record quotation</Button>}
          {selected.startsWith("REQ-APP-")&&record.requisition.workflow_status==="approved"&&<Button onClick={()=>confirmComplete(true)}>Mark complete</Button>}
          <Button asChild><a href={"#quotations?requisition="+selected}>Compare quotes <ArrowRight size={14}/></a></Button>
          <Button asChild><a href={"#studio?requisition="+selected}>Open agent operations <ArrowRight size={14}/></a></Button>
        </div>
        {complete&&<div className="notice stack"><p>Confirm completion of this approved requisition.</p><div className="toolbar"><Button variant="primary" disabled={busy} onClick={()=>void finish()}>Confirm completion</Button><Button disabled={busy} onClick={()=>confirmComplete(false)}>Cancel</Button></div></div>}
        <Feedback error={error}/><h3>Activity timeline</h3>
        <div className="list-item">Requisition recorded <small>{formatTime(record.requisition.created_at)}</small></div>
        <Feedback {...audit}/>{audit.data?.filter(row=>row.entity_id===selected||row.details===selected).map((row,index)=><div className="list-item" key={index}><span>{titleCase(String(row.action))}</span><small>{formatTime(String(row.created_at))}</small></div>)}
      </>}
    </Modal>
    <Modal drawer title={editing==="new"?"New requisition":"Edit requisition"} description="Add catalog products and review the estimated value before submission." open={!!editing} onClose={()=>edit("")}>
      <Feedback {...products}/>{products.data?.length&&<RequestForm key={editing} products={products.data} current={editing==="new"?undefined:record} saved={saved}/>}
    </Modal>
    <Modal drawer title="Record supplier quotation" description="Record a valid supplier offer for the selected scope." open={quoting} onClose={()=>quote(false)}>
      <Feedback {...quotes}/>{record&&quotes.data?.length&&<QuoteForm record={record} suppliers={quotes.data} saved={saved}/>}
    </Modal>
  </>;
}
function RequestForm({products,current,saved}:{products:Item[];current?:Detail;saved:(id:string,message:string)=>Promise<void>}) {
  const [department,setDepartment]=useState(current?.requisition.requester_department||""),[center,setCenter]=useState(current?.requisition.cost_center||"");
  const [date,setDate]=useState(current?.requisition.required_by||localDate()),[requirements,setRequirements]=useState(current?.requisition.requirements||"");
  const [lines,setLines]=useState(()=>current?.lines.map((line,index)=>({key:index,sku:line.sku,quantity:line.quantity,spec:line.required_spec_json}))||[{key:0,sku:products[0].sku,quantity:1,spec:""}]);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const price=(sku:string)=>products.find(item=>item.sku===sku)?.baseline_unit_price_paise||0;
  async function submit(submit:boolean) {
    if(busy)return;
    setBusy(true);setError("");
    try{
      const payload={requester_department:department,cost_center:center,required_by:date,requirements,submit,lines:lines.map(line=>({sku:line.sku,quantity:line.quantity,specifications:specifications(line.spec)}))};
      const result=current?await write<Detail>("PUT","/requisitions/"+current.requisition.requisition_id,payload):await post<Detail>("/requisitions",payload);
      await saved(result.requisition.requisition_id,submit?"Requisition submitted.":"Draft saved.");
    }catch(err){setError((err as Error).message);}finally{setBusy(false);}
  }
  return <form className="stack" onSubmit={e=>{e.preventDefault();void submit((e.nativeEvent as SubmitEvent).submitter?.getAttribute("value")==="submit");}}>
    <div className="form-grid"><label className="field">Department<input required maxLength={100} value={department} onChange={e=>setDepartment(e.target.value)}/></label>
      <label className="field">Cost center<input required maxLength={100} value={center} onChange={e=>setCenter(e.target.value)}/></label>
      <label className="field">Required delivery<input type="date" required min={localDate()} value={date} onChange={e=>setDate(e.target.value)}/></label></div>
    <label className="field">Requirements<textarea rows={3} maxLength={5000} value={requirements} onChange={e=>setRequirements(e.target.value)}/></label>
    {lines.map((line,index)=>{
      const change=(next:Partial<typeof line>)=>setLines(lines.map(item=>item.key===line.key?{...item,...next}:item));
      return <div key={line.key}><div className="line-editor">
        <label className="field">Product {index+1}<select value={line.sku} onChange={e=>change({sku:e.target.value,spec:""})}>{products.map(item=><option value={item.sku} key={item.sku}>{item.name}</option>)}</select></label>
        <label className="field">Quantity<input required min={1} max={100000} type="number" value={line.quantity||""} onChange={e=>change({quantity:Number(e.target.value)})}/></label>
        <div className="line-estimate muted">{money(price(line.sku)*line.quantity)}</div>
        <Button type="button" variant="ghost" disabled={lines.length===1} aria-label={"Remove line "+(index+1)} onClick={()=>setLines(lines.filter(item=>item.key!==line.key))}><Trash2 size={15}/></Button>
      </div><details className="evidence"><summary>Specifications</summary><label className="field">Specification overrides (JSON)<textarea rows={2} maxLength={5000} placeholder="Use catalog specifications" value={line.spec} onChange={e=>change({spec:e.target.value})}/></label></details></div>;
    })}
    <div className="list-item"><Button type="button" disabled={lines.length>=50} onClick={()=>setLines([...lines,{key:Math.max(...lines.map(line=>line.key))+1,sku:products[0].sku,quantity:1,spec:""}])}><Plus size={15}/> Add product</Button><b>{money(lines.reduce((sum,line)=>sum+price(line.sku)*line.quantity,0))}</b></div>
    <Feedback error={error}/><div className="toolbar"><Button type="submit" disabled={busy}>Save draft</Button><Button type="submit" disabled={busy} value="submit" variant="primary">{busy?"Saving…":"Submit requisition"}</Button></div>
  </form>;
}
function QuoteForm({record,suppliers,saved}:{record:Detail;suppliers:Row[];saved:(id:string,message:string)=>Promise<void>}) {
  const [supplier,setSupplier]=useState(String(suppliers[0].supplier_id)),[issued,issue]=useState(localDate()),[valid,expiry]=useState(localDate());
  const [quotationNumber,setQuotationNumber]=useState("");
  const [lines,setLines]=useState(record.lines.map(line=>({id:line.line_id,sku:line.sku,included:true,price:String(line.estimated_unit_price_paise/100),lead:7})));
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  return <form className="stack" onSubmit={async e=>{e.preventDefault();if(busy)return;setBusy(true);setError("");
    try{await post("/requisitions/"+record.requisition.requisition_id+"/quotations",{supplier_id:supplier,quotation_number:quotationNumber.trim()||null,quote_date:issued,valid_until:valid,lines:lines.filter(line=>line.included).map(line=>({requisition_line_id:line.id,unit_price_paise:exactPaise(line.price),lead_days:line.lead}))});await saved(record.requisition.requisition_id,"Quotation recorded.");}
    catch(err){setError((err as Error).message);}finally{setBusy(false);}
  }}>
    <label className="field">Supplier<select value={supplier} onChange={e=>setSupplier(e.target.value)}>{suppliers.map(row=><option key={String(row.supplier_id)} value={String(row.supplier_id)}>{String(row.name)}</option>)}</select></label>
    <label className="field">Supplier quotation number (optional)<input value={quotationNumber} maxLength={255} onChange={e=>setQuotationNumber(e.target.value)}/></label>
    <div className="form-grid"><label className="field">Issued<input type="date" required value={issued} onChange={e=>issue(e.target.value)}/></label><label className="field">Valid until<input type="date" required value={valid} onChange={e=>expiry(e.target.value)}/></label></div>
    {lines.map(line=>{
      const change=(next:Partial<typeof line>)=>setLines(lines.map(item=>item.id===line.id?{...item,...next}:item));
      return <div key={line.id} className="evidence stack"><label className="inline"><input type="checkbox" checked={line.included} onChange={e=>change({included:e.target.checked})}/>{line.sku}</label>
        {line.included&&<div className="form-grid"><label className="field">Unit price before GST (INR)<input type="number" required min=".01" max={10000000} step=".01" value={line.price} onChange={e=>change({price:e.target.value})}/></label><label className="field">Lead days<input type="number" required min={1} max={3650} value={line.lead||""} onChange={e=>change({lead:Number(e.target.value)})}/></label></div>}</div>;
    })}
    <Feedback error={error}/><Button type="submit" variant="primary" disabled={busy||!lines.some(line=>line.included)}>{busy?"Recording…":"Save quotation"}</Button>
  </form>;
}
