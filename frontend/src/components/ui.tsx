import * as Dialog from "@radix-ui/react-dialog";
import { Slot } from "@radix-ui/react-slot";
import { cva } from "class-variance-authority";
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Inbox, X } from "lucide-react";
import { useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { Row } from "../types";

const button = cva("btn", {variants:{variant:{primary:"btn-primary", outline:"btn-outline", ghost:"btn-ghost"}},defaultVariants:{variant:"outline"}});
export function Button({variant,asChild,className="",...props}: ButtonHTMLAttributes<HTMLButtonElement>&{variant?:"primary"|"outline"|"ghost";asChild?:boolean}) {
  const Component = asChild ? Slot : "button";
  return <Component className={button({variant,className})} {...props}/>;
}
export function Modal({title,description,open,onClose,children,drawer=false}:{title:string;description?:string;open:boolean;onClose:()=>void;children:ReactNode;drawer?:boolean}) {
  return <Dialog.Root open={open} onOpenChange={value=>!value&&onClose()}><Dialog.Portal>
    <Dialog.Overlay className="overlay"/><Dialog.Content className={drawer?"dialog drawer":"dialog"}>
      <div className="dialog-head"><div><Dialog.Title>{title}</Dialog.Title><Dialog.Description>{description||"ProcureAI records and evidence"}</Dialog.Description></div>
        <Dialog.Close asChild><Button variant="ghost" aria-label="Close"><X size={18}/></Button></Dialog.Close></div>
      <div className="dialog-body">{children}</div>
    </Dialog.Content></Dialog.Portal></Dialog.Root>;
}
export const titleCase = (value: string) => value.replaceAll("_"," ").replace(/\b\w/g, char=>char.toUpperCase());
export const formatTime = (value?: string) => value ? new Date(value).toLocaleString([], {dateStyle:"medium",timeStyle:"short"}) : "—";
export const money = (paise: number) => new Intl.NumberFormat("en-IN",{style:"currency",currency:"INR",maximumFractionDigits:2}).format(paise / 100);
export function Badge({value}:{value:string}) {
  const color = /fail|reject|exclude|high/i.test(value) ? "red" : /pending|started|review|medium|changes/i.test(value) ? "amber" : /success|approved|eligible|complete|extracted/i.test(value) ? "green" : "indigo";
  return <span className={`badge badge-${color}`}>{titleCase(value==="started"?"running":value==="succeeded"?"completed":value)}</span>;
}
export function Card({title,subtitle,action,children,className=""}:{title?:string;subtitle?:string;action?:ReactNode;children:ReactNode;className?:string}) {
  return <section className={`panel ${className}`}>{title&&<div className="panel-head"><div><h2>{title}</h2>{subtitle&&<p>{subtitle}</p>}</div>{action}</div>}{children}</section>;
}
export function Empty({message}:{message:string}) {return <div className="empty"><Inbox size={24}/><p>{message}</p></div>;}
export function Feedback({error,loading}:{error?:string;loading?:boolean}) {
  if (error) return <p className="alert" role="alert">{error}</p>;
  if (loading) return <div className="skeleton" aria-label="Loading" role="status"><i/><i/><i/></div>;
  return null;
}
export interface Column<T> {key: keyof T & string; label: string; render?:(row:T)=>ReactNode;}
export function Table<T extends object>({rows,columns,onSelect,empty="No matching records.",pageSize=8}:{rows:T[];columns:Column<T>[];onSelect?:(row:T)=>void;empty?:string;pageSize?:number}) {
  const [sort,setSort]=useState<{key:keyof T;desc:boolean}>();
  const [page,setPage]=useState(0);
  const ordered = sort ? [...rows].sort((a,b)=>{
    const x=a[sort.key], y=b[sort.key];
    const order=typeof x==="number"&&typeof y==="number"?x-y:String(x??"").localeCompare(String(y??""),undefined,{numeric:true});
    return order*(sort.desc?-1:1);
  }) : rows;
  const pages=Math.max(1,Math.ceil(rows.length/pageSize)), current=Math.min(page,pages-1);
  if (!rows.length) return <Empty message={empty}/>;
  return <><div className="table-scroll"><table><thead><tr>{columns.map(col=><th key={col.key}>
    <button onClick={()=>{setSort({key:col.key,desc:sort?.key===col.key&&!sort.desc});setPage(0);}}>{col.label}{sort?.key===col.key&&(sort.desc?<ArrowDown size={12}/>:<ArrowUp size={12}/>)}</button>
    </th>)}{onSelect&&<th>Details</th>}</tr></thead><tbody>
    {ordered.slice(current*pageSize,(current+1)*pageSize).map((row,index)=><tr key={index}>{columns.map(col=><td key={col.key}>{col.render?col.render(row):display(row[col.key])}</td>)}
      {onSelect&&<td><Button variant="ghost" onClick={()=>onSelect(row)}>Inspect</Button></td>}</tr>)}</tbody></table></div>
    {pages>1&&<div className="pagination"><span>{current*pageSize+1}–{Math.min((current+1)*pageSize,rows.length)} of {rows.length}</span><Button aria-label="Previous page" disabled={!current} onClick={()=>setPage(current-1)}><ChevronLeft size={15}/></Button><Button aria-label="Next page" disabled={current+1>=pages} onClick={()=>setPage(current+1)}><ChevronRight size={15}/></Button></div>}</>;
}
export function display(value:unknown): string {
  if (value==null||value==="") return "—";
  if (typeof value==="boolean") return value?"Yes":"No";
  if (typeof value==="object") return JSON.stringify(value);
  return String(value);
}
export const Json = ({value}:{value:unknown}) => <pre className="json">{JSON.stringify(value,null,2)}</pre>;
export const rowColumns = (pairs: [string,string][]):Column<Row>[] => pairs.map(([key,label])=>({key,label,render:row=>key.endsWith("_paise")&&typeof row[key]==="number"?money(row[key]):display(row[key])}));
