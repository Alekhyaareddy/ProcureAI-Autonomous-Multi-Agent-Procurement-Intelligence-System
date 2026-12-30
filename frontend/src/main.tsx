import { useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { Activity, BarChart3, Bell, BrainCircuit, Building2, ChevronRight, ClipboardCheck, FileStack, Gauge, History as HistoryIcon, Layers3, ListChecks, Menu, PanelLeftClose, PanelLeftOpen, Moon, ScanSearch, Search, Settings as SettingsIcon, ShieldAlert, Sparkles, Sun, X } from "lucide-react";
import { motion, useReducedMotion } from "framer-motion";
import { base, useData } from "./api";
import { Badge, Button, Card, Empty, Feedback, formatTime, Modal } from "./components/ui";
import { Overview } from "./pages/Overview";
import { DocumentCenter } from "./pages/DocumentCenter";
import { Requisitions } from "./pages/Requisitions";
import { Analytics, Audit } from "./pages/Reporting";
import { Studio } from "./pages/Studio";
import { Anomalies, Quotations, Suppliers } from "./pages/Analysis";
import { Approvals, History, Recommendations } from "./pages/Decisions";
import { Policy } from "./pages/Policy";
import type { PolicyRuntime, Requisition, Row } from "./types";
import "./styles.css";

const nav=[
  ["overview","Executive Overview",Gauge,"Workspace"],["requisitions","Requisitions",ListChecks,"Workspace"],
  ["suppliers","Supplier Intelligence",Building2,"Workspace"],["quotations","Quote Comparison",Layers3,"Workspace"],
  ["studio","AI Agent Operations",BrainCircuit,"Intelligence"],["documents","Document Intelligence",FileStack,"Intelligence"],
  ["anomalies","Risk & Anomaly Detection",ShieldAlert,"Intelligence"],["policy","Policy Assistant",Sparkles,"Intelligence"],
  ["recommendations","Recommendations",ScanSearch,"Intelligence"],
  ["analytics","Analytics & Reports",BarChart3,"Governance"],["approvals","Approval Center",ClipboardCheck,"Governance"],
  ["history","Audit Trail",HistoryIcon,"Governance"],["settings","Settings",SettingsIcon,"Governance"],
] as const;
type Route=typeof nav[number][0];
const copy:Record<Route,string>={
  overview:"",requisitions:"Create requests, manage sourcing, and track approvals.",
  documents:"Index procurement PDFs or validate supplier quotation evidence.",studio:"Run the sequential procurement workflow and inspect recorded stage results.",
  quotations:"Compare supplier eligibility, scope, and evaluated costs.",suppliers:"Explore supplier eligibility, quotation history, and measured performance.",
  anomalies:"Investigate price anomalies, sourcing exceptions, and model evidence.",policy:"Ask about procurement rules and inspect the cited evidence.",
  recommendations:"Review the proposed suppliers and evidence behind each recommendation.",analytics:"Explore quoted values and download procurement reports.",
  approvals:"Inspect evidence and record required human signoffs.",history:"Trace procurement actions, reviewer decisions, and workflow events.",
  settings:"Manage your local reviewer profile and workspace preferences.",
};
function currentRoute():Route {
  const hash=location.hash.slice(1).split("?")[0];
  return nav.find(([route])=>route===hash)?.[0]||"overview";
}
function Settings({reviewer,save,theme,toggle}:{reviewer:string;save:(name:string)=>void;theme:string;toggle:()=>void}) {
  const [name,setName]=useState(reviewer);
  const health=useData<PolicyRuntime>("/policies/runtime");
  return <div className="grid-2 grid-equal"><Card title="Reviewer profile">
    <form className="stack" onSubmit={e=>{e.preventDefault();save(name.trim());}}>
      <label className="field">Display name<input maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>
      <Button type="submit" variant="primary">Save profile</Button>
    </form></Card>
    <Card title="Workspace preferences"><div className="list-item"><span>Appearance</span><Button onClick={toggle}>Switch to {theme==="dark"?"light":"dark"}</Button></div>
    <Feedback {...health}/>{health.data&&<div className="list-item"><span>Configured provider</span><span>{health.data.configured_provider} {health.data.configured_model && <small>{health.data.configured_model}</small>}</span></div>}
    {health.data&&<div className="list-item"><span>Last policy answer</span><span>{health.data.last_run ? `${health.data.last_run.provider}${health.data.last_run.provider_fallback ? " (fallback)" : ""} / ${health.data.last_run.embedding_backend}` : "No policy request observed since startup"}</span></div>}
    <div className="list-item"><span>API documentation</span><Button asChild><a href={base+"/docs"} target="_blank" rel="noreferrer">Open Swagger</a></Button></div></Card></div>;
}
function App() {
  const [hash,setHash]=useState(location.hash),[mobile,setMobile]=useState(false);
  const route=currentRoute();
  const [collapsed,setCollapsed]=useState(localStorage.getItem("procureai-sidebar")==="collapsed");
  useEffect(()=>{localStorage.setItem("procureai-sidebar",collapsed?"collapsed":"expanded");},[collapsed]);
  const [theme,setTheme]=useState(localStorage.getItem("procureai-theme-v3")||"light");
  const [reviewer,setReviewer]=useState(localStorage.getItem("procureai-reviewer")||"");
  const [modal,setModal]=useState<"search"|"events">(),[search,setSearch]=useState(""),[toast,notify]=useState("");
  const health=useData<{status:string}>("/health",30000);
  const events=useData<{type:string;id:string;detail:string;created_at:string}[]>("/notifications",20000);
  const requisitions=useData<Requisition[]>(modal==="search"?"/requisitions":null);
  const suppliers=useData<Row[]>(modal==="search"?"/supplier-directory":null);
  const rules=useData<Row[]>(modal==="search"?"/policies":null);
  const matches=(value:unknown)=>String(value??"").toLowerCase().includes(search.trim().toLowerCase());
  const reduce=useReducedMotion();
  const toggle=()=>setTheme(theme==="dark"?"light":"dark");
  useEffect(()=>{document.documentElement.dataset.theme=theme;localStorage.setItem("procureai-theme-v3",theme);},[theme]);
  useEffect(()=>{
    const changed=()=>{setHash(location.hash);setMobile(false);setModal(undefined);window.scrollTo(0,0);};
    const shortcut=(e:KeyboardEvent)=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="k"){e.preventDefault();setModal("search");}};
    window.addEventListener("hashchange",changed);window.addEventListener("keydown",shortcut);
    return()=>{window.removeEventListener("hashchange",changed);window.removeEventListener("keydown",shortcut);};
  },[]);
  useEffect(()=>{if(!toast)return;const timer=setTimeout(()=>notify(""),3600);return()=>clearTimeout(timer);},[toast]);
  const pages:Record<Route,ReactNode>={
    overview:<Overview reviewer={reviewer}/>,requisitions:<Requisitions notify={notify}/>,documents:<DocumentCenter notify={notify}/>,studio:<Studio notify={notify}/>,
    quotations:<Quotations/>,suppliers:<Suppliers/>,anomalies:<Anomalies/>,policy:<Policy/>,
    recommendations:<Recommendations/>,approvals:<Approvals notify={notify} reviewer={reviewer}/>,history:<><Audit/><History/></>,analytics:<Analytics/>,
    settings:<Settings reviewer={reviewer} save={name=>{setReviewer(name);localStorage.setItem("procureai-reviewer",name);notify("Reviewer profile saved on this device.");}} theme={theme} toggle={toggle}/>,
  };
  return <div className={`shell ${collapsed?"is-collapsed":""}`}>
    {mobile&&<button className="mobile-backdrop" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}
    <aside className={`sidebar ${mobile?"open":""}`}><a className="brand" href="#overview" onClick={()=>setMobile(false)}>
      <span className="brand-icon"><Layers3 size={22}/></span><span className="brand-word"><strong>ProcureAI</strong><small>Procurement intelligence</small></span></a>
      <details className="workspace-switch"><summary><Building2 size={16}/> TechNova Solutions <ChevronRight size={14}/></summary><p>TechNova Solutions ? Local workspace</p></details>
      <nav aria-label="Main navigation" className="overflow-y-auto">{["Workspace","Intelligence","Governance"].map(group=><section key={group}>
        <div className="nav-group">{group}</div>{nav.filter(item=>item[3]===group).map(([id,label,Icon])=><a className={`nav-link ${route===id?"active":""}`}
          aria-label={label} title={label} aria-current={route===id?"page":undefined} key={id} href={`#${id}`} onClick={()=>setMobile(false)}><Icon size={16}/><span className="nav-label">{label}</span></a>)}</section>)}</nav>
      <div className="sidebar-campus"><strong>TechNova Solutions</strong><small>Bengaluru, India</small></div>
      <div className="sidebar-foot"><span className={`status-dot ${health.data&&!health.error?"":"offline"}`}/><div><strong>Local workspace</strong><small>{health.data&&!health.error?"API connected":"Checking API availability"}</small></div></div>
    </aside>
    <div className="min-w-0"><header className="topbar">
      <div className="crumb"><button className="icon-btn mobile-menu" aria-label="Open navigation" onClick={()=>setMobile(true)}><Menu size={17}/></button><button className="icon-btn collapse-toggle" aria-label={collapsed?"Expand sidebar":"Collapse sidebar"} onClick={()=>setCollapsed(!collapsed)}>{collapsed?<PanelLeftOpen size={17}/>:<PanelLeftClose size={17}/>}</button><span>Workspace</span><ChevronRight size={14}/><strong>{nav.find(item=>item[0]===route)?.[1]}</strong></div>
      <div className="top-actions">
        <Button className="search-trigger" aria-label="Search workspace" onClick={()=>{setSearch("");setModal("search");}}><Search size={15}/><span>Search requisitions, suppliers, policies...</span><kbd>Ctrl K</kbd></Button>
        <button className="icon-btn" aria-label="Notifications" title="Workspace notifications" onClick={()=>setModal("events")}><Bell size={16}/>{!!events.data?.length&&<i className="counter"/>}</button>
        <button className="icon-btn" aria-label="Toggle theme" title="Toggle light or dark mode" onClick={toggle}>{theme==="dark"?<Sun size={16}/>:<Moon size={16}/>}</button>
        <a className="account-link" href="#settings" aria-label="Reviewer profile" title={reviewer||"Reviewer profile"}><span className="avatar">{reviewer?reviewer.split(/\s+/).map(value=>value[0]).slice(0,2).join("").toUpperCase():"R"}</span><strong>{reviewer||"Reviewer profile"}</strong><ChevronRight size={14}/></a>
      </div>
    </header>
    <motion.main key={hash} initial={reduce?false:{opacity:0,y:5}} animate={{opacity:1,y:0}} transition={{duration:.2}}>
      {route!=="overview"&&<div className="page-head"><div><h1>{nav.find(item=>item[0]===route)?.[1]}</h1><p>{copy[route]}</p></div></div>}
      {pages[route]}
    </motion.main></div>
    <Modal open={modal==="search"} onClose={()=>setModal(undefined)} title="Search workspace" description="Find a page, requisition, supplier, or policy.">
      <input autoFocus className="search-input" aria-label="Search query" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Requisition ID, supplier, or policy"/>
      {nav.filter(item=>item[1].toLowerCase().includes(search.toLowerCase())).map(([id,label,Icon])=><a className="list-item" key={id} href={`#${id}`} onClick={()=>setModal(undefined)}><span className="inline"><Icon size={17}/>{label}</span><ChevronRight size={15}/></a>)}
      {search.trim()&&<><Feedback {...requisitions}/>{requisitions.data?.filter(row=>`${row.requisition_id} ${row.requester_department}`.toLowerCase().includes(search.toLowerCase())).slice(0,7).map(row=>
        <a className="list-item" key={row.requisition_id} href={`#requisitions?requisition=${encodeURIComponent(row.requisition_id)}`} onClick={()=>setModal(undefined)}>
          <span>{row.requisition_id}<small>{row.requester_department}</small></span><Badge value={row.status}/></a>)}</>}
      {search.trim()&&<>
        <Feedback error={suppliers.error||rules.error} loading={suppliers.loading||rules.loading}/>
        {suppliers.data?.filter(row=>matches(row.name)||matches(row.supplier_id)).slice(0,5).map(row=><a className="list-item" key={String(row.supplier_id)} href={"#suppliers?supplier="+encodeURIComponent(String(row.supplier_id))}><span>{String(row.name)}<small>Supplier</small></span><ChevronRight size={15}/></a>)}
        {rules.data?.filter(row=>matches(row.rule_id)||matches(row.description)).slice(0,5).map(row=><a className="list-item" key={String(row.rule_id)} href={"#policy?rule="+encodeURIComponent(String(row.rule_id))}><span>{String(row.rule_id)}<small>{String(row.description)}</small></span><ChevronRight size={15}/></a>)}
      </>}
    </Modal>
    <Modal drawer open={modal==="events"} onClose={()=>setModal(undefined)} title="Notifications" description="Recent events recorded by ProcureAI."><Feedback {...events}/>
      {events.data?.map(row=><div className="list-item" key={row.type+row.id+row.created_at}><span>{row.type}<small>{row.detail}</small></span><small>{formatTime(row.created_at)}</small></div>)}
      {events.data?.length===0&&<Empty message="No application events have been recorded."/>}
      <Button asChild><a href="#history" onClick={()=>setModal(undefined)}><Activity size={15}/> Open execution history</a></Button>
    </Modal>
    {toast&&<div className="toast" role="status">{toast}<button aria-label="Dismiss message" onClick={()=>notify("")}><X size={16}/></button></div>}
  </div>;
}
createRoot(document.getElementById("root")!).render(<App/>);
