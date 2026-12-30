import { useCallback, useEffect, useRef, useState } from "react";
import type { Extraction } from "./types";

export const base = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(base + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const fields = Array.isArray(body?.detail) ? body.detail.map((entry:{loc:(string|number)[];msg:string})=>entry.loc.slice(1).join(".")+": "+entry.msg).join(" ? ") : "";
    throw new Error(typeof body?.detail === "string" ? body.detail : fields || `Request failed (HTTP ${response.status})`);
  }
  return response.status===204 ? undefined as T : response.json();
}
export const write = <T,>(method: "POST"|"PUT", path: string, data: object) => api<T>(path, {
  method, headers: {"Content-Type":"application/json"}, body: JSON.stringify(data),
});
export const post = <T,>(path:string,data:object) => write<T>("POST",path,data);
export function useData<T>(path: string | null, interval = 0) {
  type Result = {path:string|null;data?:T;error:string;loading:boolean};
  const [result,setResult]=useState<Result>({path,error:"",loading:!!path});
  const active=useRef<{path:string|null;ticket:number}>({path,ticket:0});
  const reload=useCallback(async (signal?:AbortSignal)=>{
    if(!path||active.current.path!==path||signal?.aborted)return;
    const ticket=++active.current.ticket;
    const current=()=>!signal?.aborted&&active.current.path===path&&active.current.ticket===ticket;
    try{
      const data=await api<T>(path,{signal});
      if(current())setResult({path,data,error:"",loading:false});
    }catch(err){
      if(current())setResult(previous=>({path,data:previous.path===path?previous.data:undefined,error:(err as Error).message,loading:false}));
    }
  },[path]);
  useEffect(()=>{
    active.current={path,ticket:active.current.ticket+1};
    const controller=new AbortController();
    setResult({path,error:"",loading:!!path});
    void reload(controller.signal);
    const timer=interval&&window.setInterval(()=>void reload(controller.signal),interval);
    return()=>{active.current.ticket++;controller.abort();if(timer)window.clearInterval(timer);};
  },[reload,interval,path]);
  return result.path===path?{...result,reload}:{data:undefined,error:"",loading:!!path,reload};
}

export function upload(file: File, synthetic: boolean, progress: (percent: number) => void) {
  return new Promise<Extraction>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `${base}/documents/upload?synthetic=${synthetic}`);
    request.timeout = 120000;
    request.responseType = "json";
    request.upload.onprogress = event => { if (event.lengthComputable) progress(Math.round(event.loaded / event.total * 100)); };
    request.onload = () => request.status < 300 && request.status >= 200 ? resolve(request.response) :
      reject(new Error(request.response?.detail || `Upload failed (HTTP ${request.status})`));
    request.onerror = () => reject(new Error("Could not reach the procurement API."));
    request.ontimeout = () => reject(new Error("Processing timed out. Refresh the document list before retrying."));
    const body = new FormData(); body.append("file",file); request.send(body);
  });
}
