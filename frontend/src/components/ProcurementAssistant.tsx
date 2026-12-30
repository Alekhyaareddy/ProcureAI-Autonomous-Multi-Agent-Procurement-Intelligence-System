import { useRef, useState } from "react";
import { ArrowRight, Send, Sparkles } from "lucide-react";
import { post } from "../api";
import { useRequisition } from "./requisition";
import { Button, Card, Feedback, Json, money } from "./ui";
import type { PolicyAnswer } from "../types";

const prompts = [
  {text:"Which supplier does the review recommend?",topic:"decision"},
  {text:"What policy exceptions apply?",topic:"policy"},
  {text:"How far apart are eligible prices?",topic:"savings"},
] as const;
type Topic = "decision"|"suppliers"|"policy"|"risks"|"savings"|"rules";
type Turn = {question:string; text:string; source:string; evidence?:unknown; warning?:boolean};

export function ProcurementAssistant() {
  const req=useRequisition();
  const [topic,setTopic]=useState<Topic>("decision"),[input,setInput]=useState(""),[gemini,setGemini]=useState(false);
  const [turns,setTurns]=useState<Turn[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const pending=useRef(false);
  async function ask(text:string,scope:Topic){
    const question=text.trim();
    if(question.length<2||pending.current||(scope!=="rules"&&!req.id))return;
    pending.current=true;setBusy(true);setError("");
    const rid=req.id;
    try{
      let turn:Turn;
      if(scope==="rules"){
        const answer=await post<PolicyAnswer>("/policies/search",{question});
        turn={question,text:answer.answer,source:"Retrieved policy evidence / "+answer.embedding_backend,evidence:answer.sources,warning:answer.insufficient_context||answer.provider_fallback};
      }else{
        const answer=await post<{answer:string|null;provider:string;source:string;evidence:unknown}>("/assistant",{question,topic:scope,requisition_id:rid,explain_with_gemini:gemini});
        const facts=answer.evidence as {explanation?:string;eligible_quote_price_spread_paise?:number|null} | null;
        const summary=scope==="decision"&&facts?.explanation ? facts.explanation :
          scope==="savings"?facts?.eligible_quote_price_spread_paise!=null ? "Eligible quoted price spread "+money(facts.eligible_quote_price_spread_paise)+". Realized savings are unavailable." : "There are too few comparable eligible offers to show a price spread." :
          "Review the facts returned for this requisition and topic below.";
        turn={question,text:answer.answer||summary,source:rid+" / "+(answer.provider==="gemini"?"Gemini explanation based on procurement evidence":answer.source),evidence:answer.evidence,warning:gemini&&answer.provider!=="gemini"};
      }
      setTurns(current=>[...current.slice(-9),turn]);setInput("");
    }catch(err){setError((err as Error).message);}finally{pending.current=false;setBusy(false);}
  }
  return <Card className="dashboard-assistant" title="AI Procurement Assistant" action={<Sparkles size={17} className="assistant-icon"/>}>
    <p className="muted text-xs">Ask about your requisitions, suppliers, or policy evidence.</p>
    <div className="assistant-prompts">{prompts.map(prompt=><button key={prompt.topic} disabled={busy||!req.id} onClick={()=>{setTopic(prompt.topic);void ask(prompt.text,prompt.topic);}}>{prompt.text}<ArrowRight size={13}/></button>)}</div>
    <div className="assistant-thread" aria-live="polite">
      {turns.length===0&&<div className="assistant-welcome"><Sparkles size={19}/><div><strong>How can I help?</strong><p>Choose a requisition and topic to inspect the evidence.</p></div></div>}
      {turns.map((turn,index)=><div key={index}><div className="message user">{turn.question}</div><div className="message"><small className="muted">{turn.source}</small><p className={turn.warning?"notice":"mt-2"}>{turn.text}</p>{turn.evidence!=null&&<details><summary>Backend evidence</summary><Json value={turn.evidence}/></details>}</div></div>)}
      {busy&&<Feedback loading/>}
    </div>
    <Feedback error={error}/>
    <form className="assistant-form" onSubmit={e=>{e.preventDefault();void ask(input,topic);}}>
      <label className="field">Topic<select value={topic} disabled={busy} onChange={e=>setTopic(e.target.value as Topic)}>
        <option value="decision">Recommendation</option><option value="suppliers">Eligible suppliers</option><option value="policy">Policy exceptions</option><option value="risks">Price and supplier risk</option><option value="savings">Eligible price spread</option><option value="rules">Search policy rules</option>
      </select></label>
      {topic!=="rules"&&<>{req.field}<label className="inline muted text-xs"><input type="checkbox" checked={gemini} onChange={e=>setGemini(e.target.checked)}/> Explain with Gemini</label></>}
      <div className="assistant-input"><input className="search-input" aria-label="Ask a procurement question" placeholder="Ask a question..." maxLength={2000} value={input} onChange={e=>setInput(e.target.value)}/><Button type="submit" variant="primary" aria-label="Send question" disabled={busy||input.trim().length<2||(topic!=="rules"&&!req.id)}><Send size={16}/></Button></div>
    </form>
  </Card>;
}
