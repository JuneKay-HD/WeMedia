export const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";
const TOKEN_KEY="aca.session.token", SPACE_KEY="aca.session.workspace";
export const getToken=()=>window.localStorage.getItem(TOKEN_KEY);
export function setToken(token){if(token)window.localStorage.setItem(TOKEN_KEY,token);else window.localStorage.removeItem(TOKEN_KEY);}
export const getWorkspace=()=>window.localStorage.getItem(SPACE_KEY);
export function setWorkspace(id){if(id)window.localStorage.setItem(SPACE_KEY,id);else window.localStorage.removeItem(SPACE_KEY);}
export class ApiError extends Error {
 constructor(message,{code,status,traceId}){super(message);Object.assign(this,{code,status,traceId});}
}
export async function request(path,{body,headers:customHeaders,...options}={}){
 const headers=new Headers(customHeaders);
 if(body!=null && !(body instanceof FormData)){
  headers.set('Content-Type','application/json');
  if(typeof body!=='string')body=JSON.stringify(body);
 }
 if(body instanceof FormData)headers.delete('Content-Type');
 const token=getToken(); if(token)headers.set('Authorization',`Bearer ${token}`);
 const url=new URL(`${API_BASE_URL}${path}`);
 const space=getWorkspace();if(space)url.searchParams.set('workspace_id',space);
 const response=await fetch(url.toString(),{...options,body,headers});
 if(getToken()!==token||getWorkspace()!==space||options.signal?.aborted)throw new DOMException('会话或空间已变化','AbortError');
 if(!response.ok){
  const payload=await response.json().catch(()=>({}));const detail=payload.detail;
  if(response.status===401){setToken(null);window.dispatchEvent(new Event('session-expired'));}
  throw new ApiError(typeof detail==='string'?detail:detail?.message??`请求失败：${response.status}`,{code:detail?.code??payload.code,status:response.status,traceId:response.headers.get('X-Trace-Id')??payload.trace_id});
 }
 return response.status===204?null:response.json();
}
