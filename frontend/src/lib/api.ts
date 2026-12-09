const pendingSaves=new Map<string,string>();
export async function api<T>(path:string,method='GET',body?:unknown):Promise<T>{
 const save=method==='POST'&&/\/transactions$/.test(path);const signature=path+JSON.stringify(body);if(save&&!pendingSaves.has(signature))pendingSaves.set(signature,crypto.randomUUID());
 const r=await fetch('/api'+path,{method,credentials:'same-origin',headers:{'Content-Type':'application/json','X-Penny-Request':'1',...(save?{'Idempotency-Key':pendingSaves.get(signature)!}:{})},body:body===undefined?undefined:JSON.stringify(body)});
 if(!r.ok){const data=await r.json().catch(()=>null);if(!data)throw new Error(r.status>=500?'The server is temporarily unavailable. Wait a moment and try again.':`Request failed (${r.status})`);const message=Array.isArray(data.detail)?data.detail.map((e:{msg:string;loc:string[]})=>`${e.loc.slice(1).join('.')}: ${e.msg}`).join('; '):data.detail; throw new Error(message||`Request failed (${r.status})`)}
 if(save)pendingSaves.delete(signature);
 return r.json();
}
