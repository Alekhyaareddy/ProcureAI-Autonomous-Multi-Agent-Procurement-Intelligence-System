import { ArrowDownRight, ArrowRight, ArrowUpRight, CalendarDays, CircleDollarSign, FileText, Layers3, ShieldAlert, Handshake } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useState } from "react";
import { ProcurementAssistant } from "../components/ProcurementAssistant";
import { useData } from "../api";
import { Badge, Button, Card, Empty, Feedback, formatTime, money, Table, titleCase } from "../components/ui";
import type { Execution, Overview as Metrics, Pending, Recommendation, Row } from "../types";

export interface QuotePoint { month:string; category:string; supplier:string; currency:string; quote_lines:number; quoted_paise:number }
export interface AnalyticsData { quoted:QuotePoint[]; policy_exceptions:Row[]; anomalies:Row[]; recorded_spend_paise:number|null }
export const palette = ["#648dff","#42d9bd","#a486ff","#f0aa68","#5cbef8","#ed83aa"];
export function totalBy<T>(rows:T[], label:(row:T)=>string, value:(row:T)=>number) {
  const sums = new Map<string,number>();
  for (const row of rows) sums.set(label(row),(sums.get(label(row))||0)+value(row));
  return [...sums].map(([name,value])=>({name,value}));
}
const compact = new Intl.NumberFormat("en-IN",{notation:"compact",maximumFractionDigits:1});
const month = (value:string) => new Intl.DateTimeFormat("en-IN",{month:"short",year:"2-digit",timeZone:"UTC"}).format(new Date(value+"-01T00:00:00Z"));

export function ValueChart({points}:{points:QuotePoint[]}) {
  const data = totalBy(points.filter(row=>row.currency==="INR"), row=>row.month,row=>row.quoted_paise).sort((a,b)=>a.name.localeCompare(b.name));
  if (!data.length) return <Empty message="No INR quotations in this selection."/>;
  return <div className="chart value-chart"><ResponsiveContainer><BarChart data={data} margin={{left:0,right:7,top:12,bottom:0}}>
    <defs><linearGradient id="value-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#8c58f6"/><stop offset="100%" stopColor="#5535d4"/></linearGradient></defs>
    <CartesianGrid vertical={false} className="chart-grid"/>
    <XAxis dataKey="name" tickFormatter={month} axisLine={false} tickLine={false} tickMargin={8} tick={{fontSize:10}} minTickGap={10}/>
    <YAxis width={42} tickFormatter={v=>compact.format(v/100)} axisLine={false} tickLine={false} tick={{fontSize:10}}/>
    <Tooltip formatter={v=>[money(Number(v)),"Quoted value"]} labelFormatter={v=>month(String(v))}/>
    <Bar dataKey="value" fill="url(#value-fill)" radius={[5,5,0,0]} maxBarSize={34}/>
  </BarChart></ResponsiveContainer></div>;
}

export function Overview({reviewer}:{reviewer:string}) {
  const metrics=useData<Metrics>("/overview",30000);
  const workspace=useData<{active_suppliers:number;policy_exceptions:number;high_risk_quotes:number;estimated_savings_paise:number|null;authorized_value_paise:number|null}>("/workspace/summary",30000);
  const analytics=useData<AnalyticsData>("/analytics");
  const trends=useData<{completion:{status:string;total:number}[]}>("/overview/analytics");
  const req=useData<{estimate_paise:number|null;workflow_status:string;requisition_id:string;categories:string;created_at:string}[]>("/workspace/requisitions?limit=500");
  const recs=useData<Recommendation[]>("/recommendations?limit=5");
  const pending=useData<Pending[]>("/reviews");
  const events=useData<Execution[]>("/execution-logs?limit=5",20000);
  const alerts=useData<{type:string;id:string;detail:string;created_at:string}[]>("/notifications",30000);
  const supplier=useData<Row[]>("/supplier-directory");
  const [range,setRange]=useState("6");
  const points=analytics.data?.quoted||[];
  const months=[...new Set(points.map(row=>row.month))].sort();
  const visible=range==="all"?months:months.slice(-Number(range));
  const series=points.filter(row=>visible.includes(row.month));
  const quoted=points.filter(row=>row.currency==="INR").reduce((sum,row)=>sum+row.quoted_paise,0);
  const categories=totalBy((supplier.data||[]).filter(row=>Boolean(row.active)).flatMap(row=>String(row.approved_categories||"").split(",").map(value=>value.trim()).filter(Boolean)),value=>value,()=>1);
  const assignments=categories.reduce((sum,row)=>sum+row.value,0);
  const affected=new Set(analytics.data?.policy_exceptions.map(row=>row.requisition_id)).size;
  const figures=[
    {label:"Total requisitions",value:metrics.data?.requisitions,note:"All stored requests",icon:Layers3,tone:"violet"},
    {label:"Total quotations",value:metrics.data?.quotations,note:"Supplier offers received",icon:Handshake,tone:"teal"},
    {label:"Quoted value",value:analytics.data?money(quoted):undefined,note:"Evaluated INR offers",icon:CircleDollarSign,tone:"amber"},
    {label:"Potential savings",value:workspace.data?.estimated_savings_paise!=null?money(workspace.data.estimated_savings_paise):undefined,note:"Aggregate estimate unavailable",icon:ShieldAlert,tone:"blue"},
  ];
  const date=new Intl.DateTimeFormat("en-IN",{weekday:"long",month:"long",day:"numeric",year:"numeric",timeZone:"Asia/Kolkata"}).format(new Date());
  return <>
    <section className="dashboard-hero">
      <div className="dashboard-hero-copy"><div className="overview-date"><CalendarDays size={14}/>{date}</div>
      <h1>{reviewer.trim()?"Welcome back, "+reviewer.trim().split(/\s+/)[0]:"Procurement overview"}</h1>
      <p>Monitor sourcing activity and decisions across TechNova Solutions.</p>
      <Button variant="primary" asChild><a href="#requisitions?new=1"><FileText size={15}/> New requisition <ArrowRight size={14}/></a></Button></div>
    </section>
    <Feedback error={req.error||metrics.error||workspace.error}/>
    <div className="overview-metrics">{figures.map(({label,value,note,icon:Icon,tone})=><article className={"kpi executive-kpi "+tone} key={label}>
      <i><Icon size={20}/></i><div><span>{label}</span><strong>{value??"Unavailable"}</strong><small>{note}</small></div>
    </article>)}</div>
    <div className="dashboard-body">
      <div className="dashboard-data">
        <div className="dashboard-charts">
          <Card title="Procurement trends" action={<select aria-label="Quotation period" className="period-picker" value={range} onChange={e=>setRange(e.target.value)}><option value="6">Latest 6 months</option><option value="12">Latest 12 months</option><option value="all">All months</option></select>}>
            <Feedback {...analytics}/>{analytics.data&&<ValueChart points={series}/>}
            <div className="chart-foot"><i/><span>Evaluated quotation value</span></div>
          </Card>
          <Card title="Supplier distribution" subtitle="Active supplier category assignments">
            <Feedback {...supplier}/>{categories.length>0&&<><div className="chart donut-chart"><ResponsiveContainer><PieChart>
              <Pie data={categories} dataKey="value" nameKey="name" innerRadius="66%" outerRadius="90%" paddingAngle={3} stroke="none">{categories.map((item,index)=><Cell key={item.name} fill={palette[index%palette.length]}/>)}</Pie><Tooltip/>
            </PieChart></ResponsiveContainer><div className="donut-label"><strong>{workspace.data?.active_suppliers??"?"}</strong><span>Active suppliers</span></div></div>
            {categories.map(({name,value},index)=><div className="legend-row" key={name}><i className="legend-dot" style={{background:palette[index%palette.length]}}/>{name}<strong>{(value/assignments*100).toFixed(0)}%</strong></div>)}</>}
            {supplier.data&&!categories.length&&<Empty message="No active supplier categories recorded."/>}
          </Card>
          <Card title="Compliance overview" subtitle="Recorded policy exceptions">
            <Feedback {...analytics}/>
            {analytics.data&&<div className="compliance-figure"><ShieldAlert size={24}/><strong>{analytics.data.policy_exceptions.length}</strong><small>Exceptions recorded</small></div>}
            <div className="list-item"><span>Requisitions affected</span><b>{analytics.data?affected:"?"}</b></div>
            <div className="list-item"><span>Pending approvals</span><b>{metrics.data?.pending_reviews??"?"}</b></div>
            <Button variant="ghost" asChild><a href="#policy">View policy evidence <ArrowUpRight size={14}/></a></Button>
          </Card>
        </div>
        <div className="grid-2 grid-equal">
          <Card title="Recent requisitions" action={<Button asChild variant="ghost"><a href="#requisitions">View all <ArrowRight size={14}/></a></Button>}>
            <Feedback {...req}/>{req.data&&<Table rows={req.data.slice(0,5)} columns={[{key:"requisition_id",label:"ID",render:r=><a className="data-link" href={"#requisitions?requisition="+r.requisition_id}>{r.requisition_id}</a>},{key:"workflow_status",label:"Status",render:r=><Badge value={r.workflow_status}/>},{key:"estimate_paise",label:"Estimate",render:r=>r.estimate_paise==null?"?":money(r.estimate_paise)}]}/>}
          </Card>
          <Card title="Sourcing opportunities" action={<Button asChild variant="ghost"><a href="#quotations">Compare <ArrowRight size={14}/></a></Button>}>
            <p className="notice">Compare eligible offers by requisition to see verified price differences.</p>
            <Feedback {...recs}/>{recs.data?.slice(0,3).map(row=><a className="list-item" href={"#quotations?requisition="+row.requisition_id} key={row.recommendation_id}><span>{row.requisition_id}</span><Badge value={row.outcome}/></a>)}
            {recs.data?.length===0&&<Empty message="No recommendations recorded yet."/>}
          </Card>
        </div>
      </div>
      <ProcurementAssistant/>
    </div>
    <div className="grid-2 grid-equal">
      <Card title="Approval queue" subtitle="Decisions awaiting human review" action={<Button variant="ghost" asChild><a href="#approvals">Open queue <ArrowRight size={15}/></a></Button>}><Feedback {...pending}/>
        {pending.data&&<Table rows={pending.data.slice(0,5)} columns={[{key:"requisition_id",label:"Requisition",render:r=><a className="data-link" href={"#requisitions?requisition="+r.requisition_id}>{r.requisition_id}</a>},{key:"outcome",label:"Outcome",render:r=><Badge value={r.outcome}/>},{key:"created_at",label:"Received",render:r=>formatTime(r.created_at)}]}/>}</Card>
      <Card title="AI operations" subtitle="Latest recorded agent activity" action={<Button variant="ghost" asChild><a href="#studio">Operations <ArrowRight size={15}/></a></Button>}>
        <Feedback {...events}/>{events.data?.map(row=><div className="list-item" key={row.execution_id}><span>{titleCase(row.agent_name)}<small>{formatTime(row.created_at)}</small></span><Badge value={row.status}/></div>)}
        {events.data?.length===0&&<Empty message="Run an analysis to see agent activity."/>}
      </Card>
      <Card title="Requisition status"><Feedback {...trends}/>{trends.data?.completion.map(row=><div key={row.status} className="list-item"><Badge value={row.status}/><strong>{row.total}</strong></div>)}</Card>
      <Card title="Supplier distribution" subtitle="Historical quotation count"><Feedback {...supplier}/>{supplier.data?.slice().sort((a,b)=>Number(b.quotation_count)-Number(a.quotation_count)).slice(0,5).map(row=><div className="list-item" key={String(row.supplier_id)}><span>{String(row.name)}</span><b>{String(row.quotation_count)}</b></div>)}</Card>
      <Card title="Decision activity"><Feedback {...recs}/>{recs.data?.map(row=><a href="#recommendations" className="list-item" key={row.recommendation_id}><span>{row.requisition_id}<small>{formatTime(row.created_at)}</small></span><Badge value={row.outcome}/></a>)}{recs.data?.length===0&&<Empty message="No decisions are recorded."/>}</Card>
      <Card title="Risk and notifications" subtitle={workspace.data?workspace.data.policy_exceptions+" policy exceptions · "+workspace.data.high_risk_quotes+" high-risk quotations":undefined} action={<Button variant="ghost" asChild><a href="#anomalies"><ShieldAlert size={15}/> Risk center</a></Button>}>
        <Feedback {...alerts}/>{alerts.data?.slice(0,5).map(row=><div className="list-item" key={row.type+row.id+row.created_at}><span>{row.type}<small className="line-clamp-1">{row.detail}</small></span><ArrowDownRight size={14}/></div>)}{alerts.data?.length===0&&<Empty message="No notifications recorded."/>}
      </Card>
    </div>
  </>;
}
