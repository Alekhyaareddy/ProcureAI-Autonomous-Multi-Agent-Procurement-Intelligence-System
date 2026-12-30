import { useState } from "react";
import { useData } from "../api";
import type { Requisition } from "../types";
import { Feedback } from "./ui";
export function useRequisition() {
  const query=useData<Requisition[]>("/requisitions");
  const [selected,setSelected]=useState("");
  const link = new URLSearchParams(location.hash.split("?")[1]).get("requisition");
  const id=selected||query.data?.find(item=>item.requisition_id===link)?.requisition_id||query.data?.[0]?.requisition_id||"";
  const field=<><Feedback {...query}/><label className="field compact">Requisition<select value={id} onChange={e=>setSelected(e.target.value)}>{query.data?.map(item=><option key={item.requisition_id} value={item.requisition_id}>{item.requisition_id} · {item.requester_department}</option>)}</select></label></>;
  return {id,field};
}
