import { useRef, useState } from "react";
import { ArrowUpRight, FileText, Search, Send, Upload } from "lucide-react";
import { api, base, post, useData } from "../api";
import { Badge, Button, Card, Empty, Feedback, formatTime, Modal, Table } from "../components/ui";
import { Documents } from "./Documents";

interface Document {document_id:string;filename:string;pages:number;chunks:number;created_at:string}
interface Passage {document_id:string;filename:string;page:number;source:number;text:string}
interface Answer {answer:string;provider:string;embedding_backend?:string;sources:Passage[]}
const pdfUrl=(id:string,page=1)=>base+"/knowledge/documents/"+encodeURIComponent(id)+"/content#page="+page;

export function DocumentCenter({notify}:{notify:(message:string)=>void}) {
  const [tab,setTab]=useState("library");
  return <>
    <div className="tabs" aria-label="Document tools"><Button variant={tab==="library"?"primary":"ghost"} onClick={()=>setTab("library")}>Knowledge library</Button>
      <Button variant={tab==="extract"?"primary":"ghost"} onClick={()=>setTab("extract")}>Quotation extraction</Button></div>
    <div hidden={tab!=="library"} className="stack"><KnowledgeLibrary notify={notify}/></div>
    {tab==="extract"&&<Documents notify={notify}/>}
  </>;
}
function KnowledgeLibrary({notify}:{notify:(message:string)=>void}) {
  const library=useData<Document[]>("/knowledge/documents");
  const [file,setFile]=useState<File>(),[drag,setDrag]=useState(false),[query,setQuery]=useState(""),[gemini,setGemini]=useState(false);
  const [search,setSearch]=useState(""),[busy,setBusy]=useState(""),[error,setError]=useState(""),[answerError,setAnswerError]=useState("");
  const [turns,setTurns]=useState<{question:string;result:Answer}[]>([]);
  const [remove,setRemove]=useState<Document>(),[source,setSource]=useState<Passage>();
  const picker=useRef<HTMLInputElement>(null);
  const choose=(picked?:File)=>{setError("");if(!picked)return;if(!/\.pdf$/i.test(picked.name)){setError("Select a PDF file.");return;}setFile(picked);};
  async function submitFile(){
    if(!file)return;
    setBusy("upload");setError("");
    try{const data=new FormData();data.append("file",file);await api("/knowledge/documents",{method:"POST",body:data});setFile(undefined);if(picker.current)picker.current.value="";await library.reload();notify("PDF indexed.");}
    catch(err){setError((err as Error).message);}finally{setBusy("");}
  }
  async function ask(){
    setBusy("ask");setAnswerError("");
    try{const result=await post<Answer>("/knowledge/query",{question:query.trim(),generate:gemini});setTurns([...turns,{question:query,result}]);setQuery("");}
    catch(err){setAnswerError((err as Error).message);}finally{setBusy("");}
  }
  return <>
    <div className="grid-2 grid-equal">
      <Card title="Ask your documents" subtitle="Search procurement policies, agreements, and contracts.">
        <div className="document-thread" aria-live="polite">
          {!turns.length&&<Empty message="Ask a question to see supporting passages from the library."/>}
          {turns.map(({question,result},index)=><div key={index}><div className="message user">{question}</div><div className="message">
            <div className="toolbar"><Badge value={result.provider==="gemini"?"Gemini explanation":"Retrieved evidence"}/>{result.embedding_backend&&<small className="muted">{result.embedding_backend}</small>}</div>
            <p className="mt-2">{result.answer}</p>
            {result.sources.map(passage=><details className="evidence" key={passage.source}><summary>[{passage.source}] {passage.filename} · page {passage.page}</summary><p className="mt-2">{passage.text}</p><Button variant="ghost" onClick={()=>setSource(passage)}>Inspect source <ArrowUpRight size={14}/></Button></details>)}
          </div></div>)}
        </div>
        <form className="stack" onSubmit={e=>{e.preventDefault();void ask();}}>
          <label className="field">Question<textarea required rows={2} maxLength={2000} value={query} onChange={e=>setQuery(e.target.value)} placeholder="What approval threshold applies under this agreement?"/></label>
          <div className="filter-bar"><label className="inline muted"><input type="checkbox" checked={gemini} onChange={e=>setGemini(e.target.checked)}/> Explain with Gemini</label><Button type="submit" variant="primary" disabled={!!busy||query.trim().length<2}><Send size={15}/> {busy==="ask"?"Searching…":"Ask library"}</Button></div>
        </form>
        <Feedback error={answerError}/>{gemini&&<p className="muted text-xs mt-2">Sends the question and up to three retrieved passages to Gemini.</p>}
      </Card>
      <Card title="Index a document" subtitle="Upload a searchable PDF to the procurement library.">
        <div className={"drop "+(drag?"active":"")} onDragOver={e=>{e.preventDefault();setDrag(true);}} onDragLeave={()=>setDrag(false)} onDrop={e=>{e.preventDefault();setDrag(false);if(!busy)choose(e.dataTransfer.files[0]);}}>
          <Upload size={24}/><b>{file?.name||"Drop a PDF here"}</b><Button disabled={!!busy} onClick={()=>picker.current?.click()}>Browse files</Button>
          <input hidden type="file" accept=".pdf,application/pdf" ref={picker} onChange={e=>choose(e.target.files?.[0])}/>
        </div>
        <div className="toolbar mt-3"><Button variant="primary" disabled={!file||!!busy} onClick={()=>void submitFile()}>{busy==="upload"?"Indexing…":"Index PDF"}</Button></div><Feedback error={error}/>
      </Card>
    </div>
    <Card title="Indexed documents" action={<div className="inline"><Search size={15}/><input className="search-input" aria-label="Search indexed documents" placeholder="Filename" value={search} onChange={e=>setSearch(e.target.value)}/></div>}>
      <Feedback {...library}/>{library.data&&<Table rows={library.data.filter(doc=>doc.filename.toLowerCase().includes(search.toLowerCase()))} columns={[
        {key:"filename",label:"Document",render:doc=><a className="data-link inline" href={pdfUrl(doc.document_id)} target="_blank" rel="noreferrer"><FileText size={14}/>{doc.filename}</a>},{key:"pages",label:"Pages"},{key:"chunks",label:"Passages"},{key:"created_at",label:"Indexed",render:doc=>formatTime(doc.created_at)},
        {key:"document_id",label:"Actions",render:doc=><Button variant="ghost" onClick={()=>{setRemove(doc);setError("");}}>Remove</Button>}]}/>}
    </Card>
    <Modal open={!!remove} title="Remove indexed PDF" description="Remove the PDF and its search passages from this library." onClose={()=>{if(!busy)setRemove(undefined);}}>
      <p>{remove?.filename}</p><Feedback error={error}/><Button disabled={!!busy} variant="primary" onClick={async()=>{if(!remove)return;setBusy("remove");try{await api("/knowledge/documents/"+remove.document_id,{method:"DELETE"});setTurns(current=>current.filter(turn=>!turn.result.sources.some(passage=>passage.document_id===remove.document_id)));setRemove(undefined);await library.reload();notify("PDF removed.");}catch(err){setError((err as Error).message);}finally{setBusy("");}}}>Confirm removal</Button>
    </Modal>
    <Modal drawer open={!!source} title={source?.filename||"Source document"} description={source?"Retrieved passage · page "+source.page:undefined} onClose={()=>setSource(undefined)}>
      {source&&<><p>{source.text}</p><Button asChild><a href={pdfUrl(source.document_id,source.page)} target="_blank" rel="noreferrer">Open PDF at page {source.page}<ArrowUpRight size={14}/></a></Button><iframe className="pdf-frame" title="PDF source page" src={pdfUrl(source.document_id,source.page)}/></>}
    </Modal>
  </>;
}
