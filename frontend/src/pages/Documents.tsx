import { useRef, useState } from "react";
import { UploadCloud } from "lucide-react";
import { post, upload, useData } from "../api";
import { Badge, Button, Card, Empty, Feedback, formatTime, Modal, rowColumns, Table, titleCase } from "../components/ui";
import type { DocumentSummary, Extraction, FieldEvidence, Row } from "../types";

function fields(quotation: Extraction["quotation"]):Row[] {
  if (!quotation) return [];
  const format=(key:string, value:FieldEvidence):Row=>({field:titleCase(key),value:value.validated_value??value.original_value,
    status:value.validation_status,source:value.source_references?.map(ref=>ref.page_number? `Page ${ref.page_number}`:
      [ref.sheet_name,ref.cell_reference].filter(Boolean).join("!")).join(", ")});
  return Object.entries(quotation).flatMap(([key,value])=>!value?[]:Array.isArray(value)?
    value.flatMap((line,index)=>Object.entries(line).flatMap(([name,evidence])=>evidence?[format(`Line ${index+1}: ${name}`,evidence)]:[])):[format(key,value)]);
}
export function Documents({notify}:{notify:(message:string)=>void}) {
  const list=useData<DocumentSummary[]>("/documents");
  const [selected,setSelected]=useState<DocumentSummary>(),[file,setFile]=useState<File>(),[drag,setDrag]=useState(false);
  const [working,setWorking]=useState(false),[percent,setPercent]=useState(0),[synthetic,setSynthetic]=useState(false),[error,setError]=useState("");
  const picker=useRef<HTMLInputElement>(null);
  const extraction=useData<Extraction>(selected?`/documents/${selected.document_id}/extraction`:null);
  const [reprocessing,setReprocessing]=useState(false),[retryError,setRetryError]=useState("");
  async function reprocess() {
    if (!selected||reprocessing) return;
    setReprocessing(true);setRetryError("");
    try {
      const result=await post<Extraction>(`/documents/${selected.document_id}/reprocess`,{});
      setSelected({...selected,status:result.status==="complete"?"extracted":"needs_review"});
      await Promise.all([list.reload(),extraction.reload()]);
      notify("Quotation PDF reprocessed.");
    } catch(err) {setRetryError((err as Error).message);}
    finally {setReprocessing(false);}
  }
  function choose(candidate?:File) {
    if (!candidate) return;
    if (!/\.(pdf|xlsx)$/i.test(candidate.name)||!candidate.size) {setFile(undefined);setError("Choose a non-empty PDF or XLSX file.");return;}
    setFile(candidate);setError("");setPercent(0);
  }
  async function submit() {
    if (!file||working) return;
    setWorking(true);setError("");
    try {
      const result=await upload(file,synthetic,setPercent);
      setSelected(undefined);setFile(undefined);
      notify(result.status==="complete"?"Quotation extracted.":"Extraction saved for review.");
      await list.reload();
    } catch(err) {setError((err as Error).message);}
    finally {setWorking(false);}
  }
  return <>
    <Card title="Upload a quotation" subtitle="PDF and XLSX documents">
      <div className={`drop ${drag?"active":""}`} onDragOver={e=>{e.preventDefault();setDrag(true);}} onDragLeave={()=>setDrag(false)}
        onDrop={e=>{e.preventDefault();setDrag(false);if(!working)choose(e.dataTransfer.files[0]);}}>
        <UploadCloud size={29}/><strong>{file?.name||"Drag a quotation here"}</strong>
        <input hidden ref={picker} type="file" accept=".pdf,.xlsx" onChange={e=>{choose(e.target.files?.[0]);e.target.value="";}}/>
        <Button disabled={working} onClick={()=>picker.current?.click()}>Browse files</Button>
      </div>
      <div className="filter-bar mt-4"><label className="inline"><input type="checkbox" checked={synthetic} disabled={working} onChange={e=>setSynthetic(e.target.checked)}/> Synthetic document</label>
        <Button variant="primary" disabled={!file||working} onClick={()=>void submit()}>Upload and extract</Button></div>
      {working&&<div className="mt-3" role="status">{percent>=100?"Extracting and validating…":`Uploading ${percent}%`}<progress max={100} value={percent}/></div>}
      <Feedback error={error}/>
    </Card>
    <Card title="Document library" subtitle="Only uploaded documents appear here. Generated synthetic samples are separate until uploaded."><Feedback {...list}/>{list.data&&<Table rows={list.data} empty="Uploaded quotations appear here." onSelect={row=>{setRetryError("");setSelected(row);}}
      columns={[{key:"source_filename",label:"Document"},{key:"file_format",label:"Format"},{key:"status",label:"Document status",render:row=><Badge value={row.status}/>},{key:"synthetic",label:"Source",render:row=>row.synthetic?"Uploaded synthetic sample":"Uploaded quotation"},{key:"extraction_status",label:"Extraction"},{key:"review_status",label:"Review",render:row=>row.review_status||(row.status==="needs_review"?"Pending review":"No decision")},{key:"created_at",label:"Uploaded",render:row=>formatTime(row.created_at)}]}/>}</Card>
    <Modal open={!!selected} onClose={()=>setSelected(undefined)} title={selected?.source_filename||"Extraction"} drawer>
      {selected?.file_format==="pdf"&&selected?.status==="needs_review"&&
        <Button disabled={reprocessing} onClick={()=>void reprocess()}>{reprocessing?"Reprocessing...":"Reprocess PDF"}</Button>}
      <Feedback error={retryError}/>
      <Feedback {...extraction}/>{extraction.data&&<>
        <div className="toolbar"><span>Document <Badge value={selected?.status||"unknown"}/></span><span>Extraction <Badge value={extraction.data.status}/></span><span>Review <Badge value={selected?.review_status||(selected?.status==="needs_review"?"pending review":"no decision")}/></span></div><h3 className="font-semibold">Extracted fields and source evidence</h3>
        {(extraction.data.quotations?.length?extraction.data.quotations:[extraction.data.quotation]).map((quote,index)=>
          <section key={index} className="stack">{extraction.data?.quotations?.length
            ? <h4 className="font-semibold">Quotation {index+1}</h4> : null}
            <Table rows={fields(quote)} columns={rowColumns([["field","Field"],["value","Value"],["source","Source"],["status","Validation"]])}/>
          </section>)}
        <h3 className="font-semibold">Validation issues</h3>
        {extraction.data.issues.length?<Table rows={extraction.data.issues} columns={rowColumns([["code","Issue"],["message","Details"],["severity","Severity"]])}/>:<Empty message="No validation issues were recorded."/>}
      </>}
    </Modal>
  </>;
}
