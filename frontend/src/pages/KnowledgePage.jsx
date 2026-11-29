import {useEffect,useState} from 'react';
import {request} from '../api/client.js';
import {getTaskKnowledge,listTaskKnowledge} from '../api/content.js';

function SnapshotView({snapshot,onOpenTask}){
 if(!snapshot)return null;
 return <article className="space-y-4 rounded-2xl border border-white/10 bg-white/5 p-5">
  <div className="flex flex-wrap items-start justify-between gap-3">
   <div>
    <p className="text-xs uppercase tracking-[0.2em] text-cyan-300">任务检索快照</p>
    <h3 className="mt-1 break-all font-mono text-sm text-slate-100">{snapshot.title}</h3>
    <p className="mt-1 text-xs text-slate-500">第 {snapshot.retrieval_revision} 次检索 · {new Date(snapshot.created_at).toLocaleString()} · 索引模型 {snapshot.embedding_model??'未记录'}</p>
   </div>
   <div className="flex gap-2">
    {onOpenTask&&<button className="rounded-lg bg-cyan-400 px-3 py-1.5 text-sm font-semibold text-slate-950" onClick={()=>onOpenTask(snapshot.task_id)} type="button">返回对应任务</button>}
   </div>
  </div>
  <div className="rounded-xl bg-slate-950/70 p-4">
   <p className="text-sm text-slate-400">检索词</p>
   <div className="mt-2 flex flex-wrap gap-2">{(snapshot.queries??[]).map((query,index)=><span className="rounded-full bg-slate-800 px-3 py-1 text-xs text-slate-300" key={`${query}-${index}`}>{query}</span>)}</div>
  </div>
  {snapshot.is_empty?<div className="rounded-xl border border-dashed border-amber-400/30 bg-amber-400/5 p-4 text-sm text-amber-100">本次检索没有召回任何知识片段。空快照已被记录，避免把“未检索到”误认为“从未检索”。</div>:
   <div className="space-y-3">
    <p className="text-sm text-slate-400">命中 {snapshot.hits.length} 条，按相关分数排序；原始片段与来源保持原样，未被模型改写。</p>
    {snapshot.hits.map(hit=>(
     <div className="space-y-1 rounded-xl border border-white/10 p-4" key={`${hit.rank}-${hit.chunk_id}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
       <p className="font-semibold text-slate-100">#{hit.rank} {hit.title||'(无标题)'}</p>
       <span className="rounded-full bg-cyan-400/10 px-2 py-0.5 text-xs text-cyan-300">score {hit.score??'-'}</span>
      </div>
      <p className="break-all text-xs text-slate-500">来源：{hit.source}</p>
      <p className="whitespace-pre-wrap text-sm leading-6 text-slate-200">{hit.content}</p>
      <p className="break-all text-xs text-slate-600">document_id={hit.document_id??'-'} · chunk_id={hit.chunk_id??'-'}</p>
      {hit.metadata&&Object.keys(hit.metadata).length>0&&<pre className="overflow-auto rounded bg-slate-950/70 p-2 text-xs text-slate-400">{JSON.stringify(hit.metadata,null,2)}</pre>}
     </div>
    ))}
   </div>}
 </article>;
}

export default function KnowledgePage({onOpenTask}){
 const [stats,setStats]=useState(null);
 const [searchResult,setSearchResult]=useState(null);
 const [snapshot,setSnapshot]=useState(null);
 const [history,setHistory]=useState([]);
 const [recent,setRecent]=useState([]);
 const [taskId,setTaskId]=useState('');
 const [error,setError]=useState('');
 const [busy,setBusy]=useState(false);

 async function run(action){try{setBusy(true);const data=await action();setError('');return data;}catch(requestError){setError(requestError.message);return null;}finally{setBusy(false);}}

 async function loadStats(){const data=await run(()=>request('/knowledge/stats'));if(data)setStats(data);}
 async function loadRecent(){const data=await run(()=>listTaskKnowledge(20));if(data)setRecent(data);}

 useEffect(()=>{loadStats();loadRecent();},[]);

 async function loadTaskSnapshot(value=taskId){
  const id=(value??'').trim();
  if(!id){setError('请输入任务 ID');return;}
  setBusy(true);
  try{
   const latest=await getTaskKnowledge(id);
   setSnapshot(latest);setTaskId(id);setError('');
   const items=await request(`/knowledge/tasks/${encodeURIComponent(id)}/history`);
   setHistory(items.items??[]);
  }catch(requestError){
   setSnapshot(null);setHistory([]);setError(requestError.message);
  }finally{setBusy(false);}
 }

 return <section className="space-y-6">
  <div className="flex flex-wrap items-center justify-between gap-3">
   <div>
    <h2 className="text-2xl font-semibold">知识库</h2>
    <p className="mt-1 text-sm text-slate-400">全局知识用于检索；每个任务的实际召回证据单独归档，不写回全局向量索引。</p>
   </div>
   <button className="rounded-lg border border-white/15 px-3 py-1.5 text-sm text-slate-300" disabled={busy} onClick={loadStats} type="button">刷新统计</button>
  </div>
  {error&&<p className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-3 text-sm text-rose-200" role="alert">{error}</p>}

  {stats&&<div className="grid gap-3 sm:grid-cols-3">
   <div className="rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-slate-400">文档</p><p className="mt-1 text-2xl font-semibold">{stats.documents}</p></div>
   <div className="rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-slate-400">片段</p><p className="mt-1 text-2xl font-semibold">{stats.chunks}</p></div>
   <div className="rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-slate-400">Embedding 模型</p><p className="mt-1 text-sm text-slate-200">{stats.embedding_models?.join('、')||'无'}</p></div>
  </div>}

  <div className="rounded-2xl border border-cyan-400/20 bg-cyan-400/5 p-5">
   <h3 className="text-lg font-semibold">按任务 ID 查看 RAG 召回快照</h3>
   <form className="mt-3 flex flex-wrap gap-2" onSubmit={event=>{event.preventDefault();loadTaskSnapshot();}}>
    <input className="min-w-64 flex-1 rounded-xl border border-white/10 bg-slate-950/70 px-3 py-2 font-mono text-sm text-slate-100" onChange={event=>setTaskId(event.target.value)} placeholder="输入任务 ID" value={taskId}/>
    <button className="rounded-xl bg-cyan-400 px-4 py-2 font-semibold text-slate-950 disabled:opacity-50" disabled={busy} type="submit">查询</button>
   </form>
   {recent.length>0&&<div className="mt-3 flex flex-wrap gap-2">
    <span className="text-xs text-slate-500">最近快照：</span>
    {recent.map(item=><button className="rounded-full border border-white/10 px-3 py-1 font-mono text-xs text-slate-300 hover:border-cyan-400/50" key={item.id} onClick={()=>loadTaskSnapshot(item.task_id)} type="button">{item.task_id} · rev {item.retrieval_revision}</button>)}
   </div>}
   {history.length>1&&<div className="mt-3 flex flex-wrap items-center gap-2">
    <span className="text-xs text-slate-500">历史版本：</span>
    {history.map(item=><button className={`rounded-full px-3 py-1 text-xs ${snapshot?.id===item.id?'bg-cyan-400 text-slate-950':'border border-white/10 text-slate-300'}`} key={item.id} onClick={async()=>{const latest=await run(()=>getTaskKnowledge(item.task_id,undefined,item.retrieval_revision));if(latest)setSnapshot(latest);}} type="button">rev {item.retrieval_revision}</button>)}
   </div>}
  </div>

  <SnapshotView onOpenTask={onOpenTask} snapshot={snapshot}/>

  <div className="grid gap-5 lg:grid-cols-2">
   <form className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-5" onSubmit={event=>{event.preventDefault();const data=Object.fromEntries(new FormData(event.currentTarget));run(()=>request('/knowledge/documents',{method:'POST',body:data}));}}>
    <h3 className="text-lg font-semibold">导入知识文档</h3>
    <input className="w-full rounded-xl border border-white/10 bg-slate-950/70 p-3" name="title" placeholder="标题" required/>
    <input className="w-full rounded-xl border border-white/10 bg-slate-950/70 p-3" name="source" placeholder="来源（唯一）" required/>
    <textarea className="min-h-40 w-full rounded-xl border border-white/10 bg-slate-950/70 p-3" name="content" placeholder="文档全文" required/>
    <button className="rounded-xl bg-emerald-400 px-4 py-2 font-semibold text-emerald-950 disabled:opacity-50" disabled={busy} type="submit">导入</button>
   </form>

   <div className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-5">
    <h3 className="text-lg font-semibold">检索全局知识</h3>
    <form className="flex gap-2" onSubmit={event=>{event.preventDefault();const query=new FormData(event.currentTarget).get('query');run(async()=>{const result=await request('/knowledge/search',{method:'POST',body:{query}});setSearchResult(result);return result;});}}>
     <input className="min-w-0 flex-1 rounded-xl border border-white/10 bg-slate-950/70 p-3" name="query" placeholder="检索问题" required/>
     <button className="rounded-xl border border-cyan-400/50 px-4 py-2 text-cyan-300" disabled={busy} type="submit">检索</button>
    </form>
    {searchResult&&<div className="space-y-2">
     <p className="text-xs text-slate-500">模型 {searchResult.embedding_model} · {searchResult.hits.length} 条命中</p>
     {searchResult.hits.map(hit=><div className="rounded-xl border border-white/10 p-3" key={hit.chunk_id}>
      <p className="text-sm font-semibold">{hit.title}</p>
      <p className="break-all text-xs text-slate-500">{hit.source} · score {hit.score}</p>
      <p className="mt-1 whitespace-pre-wrap text-sm text-slate-300">{hit.content}</p>
     </div>)}
    </div>}
   </div>
  </div>
 </section>;
}
