import { useState } from "react";
import { BookOpen, Send, Sparkles, UserRound } from "lucide-react";
import { post, useData } from "../api";
import { Button, Card, Feedback, rowColumns, Table } from "../components/ui";
import type { PolicyAnswer, PolicyRuntime, Row } from "../types";

const suggestions = ["When does a purchase require human approval?", "How many supplier quotations are required for INR 8 lakh?", "What happens if a supplier quotes in USD?"];
const historyKey = "procureai-policy-v2";

function UserBubble({question}:{question:string}) {
  return <div className="flex justify-end gap-2 items-start"><div className="message user">{question}</div><span className="avatar mt-2 shrink-0" aria-label="You"><UserRound size={16}/></span></div>;
}
export function Policy() {
  const [messages,setMessages]=useState<{question:string;answer:PolicyAnswer}[]>(()=>{
    try{return JSON.parse(sessionStorage.getItem(historyKey)||"[]");}catch{return [];}
  });
  const rules=useData<Row[]>("/policies");
  const exceptions=useData<Row[]>("/policy-exceptions");
  const selected=new URLSearchParams(location.hash.split("?")[1]).get("rule");
  const health=useData<PolicyRuntime>("/policies/runtime");
  const [input,setInput]=useState(""),[pending,setPending]=useState(""),[error,setError]=useState("");
  async function ask(message:string) {
    const question=message.trim();
    if(!question||pending)return;
    setPending(question);setError("");
    try{
      const answer=await post<PolicyAnswer>("/policies/search",{question,history:messages.slice(-8).map(turn=>turn.question)});
      const next=[...messages,{question,answer}].slice(-30);
      setMessages(next);sessionStorage.setItem(historyKey,JSON.stringify(next));setInput("");
    }catch(err){setError((err as Error).message);}finally{setPending("");}
  }
  return <><Card title="Policy register"><Feedback {...rules}/>{rules.data&&<Table rows={selected?rules.data.filter(row=>row.rule_id===selected):rules.data} columns={rowColumns([["rule_id","Rule"],["description","Description"],["effective_from","Effective from"]])}/>} {selected&&<Button asChild><a href="#policy">Show all rules</a></Button>}</Card>
  <Card title="Recorded policy exceptions"><Feedback {...exceptions}/>{exceptions.data&&<Table rows={exceptions.data} columns={rowColumns([["requisition_id","Requisition"],["rule_id","Policy"],["severity","Severity"],["reason","Reason"],["corrective_action","Corrective action"]])}/>}</Card>
  <Card className="chat-card" title="Policy conversation" subtitle={health.data ? `Configured mode: ${health.data.configured_provider === "mock" ? "Mock (offline)" : health.data.configured_provider === "gemini" ? "Gemini" : health.data.configured_provider}` : "Answers cite retrieved procurement rules."}
    action={messages.length>0&&<Button disabled={!!pending} onClick={()=>{setMessages([]);sessionStorage.removeItem(historyKey);}}>Clear history</Button>}>
    {!messages.length&&!pending&&<div className="drop"><Sparkles size={26}/><strong>Ask about a procurement rule</strong>
      <div className="toolbar justify-center">{suggestions.map(question=><Button key={question} onClick={()=>void ask(question)}>{question}</Button>)}</div></div>}
    <div aria-live="polite">{messages.map(({question,answer},index)=><div key={index}>
      <UserBubble question={question}/><div className="message"><strong className="inline"><Sparkles size={16}/> Policy Assistant</strong><p className="my-2">{answer.answer}</p>
        {answer.tables.map(table=><div className="my-3" key={table.rule_id}>
          <h3 className="font-semibold mb-2">{table.title} <small className="muted">{table.rule_id}</small></h3>
          <div className="table-scroll"><table><thead><tr>{table.columns.map(column=><th scope="col" key={column}>{column}</th>)}</tr></thead>
          <tbody>{table.rows.map((row,i)=><tr key={i}>{row.map((value,j)=><td key={j}>{value}</td>)}</tr>)}</tbody></table></div>
        </div>)}
        <p className="muted">{answer.provider} · {answer.embedding_backend}</p>
        {answer.provider_fallback&&<p className="notice mt-2">Gemini was unavailable. The answer uses retrieved policy evidence.</p>}
        {answer.insufficient_context&&<p className="notice mt-2">The retrieved evidence may be insufficient to answer this question.</p>}
        {answer.sources.map(source=><details key={source.rule_id}><summary><BookOpen size={14} className="inline-block mr-2"/>{source.rule_id} · Effective {source.effective_from}</summary><p className="mt-2">{source.text}</p></details>)}
      </div>
    </div>)}
    {pending&&<><UserBubble question={pending}/><div className="message" role="status">Checking policy evidence<Feedback loading/></div></>}</div>
    <Feedback error={error}/>
    <form className="inline mt-4" onSubmit={e=>{e.preventDefault();void ask(input);}}>
      <input className="search-input flex-1" aria-label="Procurement question" placeholder="Ask about your procurement policy…" maxLength={2000} value={input} onChange={e=>setInput(e.target.value)}/>
      <Button type="submit" variant="primary" disabled={!input.trim()||!!pending}><Send size={15}/> Send</Button>
    </form>
  </Card></>;
}
