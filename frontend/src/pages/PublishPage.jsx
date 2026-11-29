import {useEffect,useState} from "react";
import {request} from "../api/client.js";

const KIND_LABEL = {
  article: "文章",
  image_post: "图文",
  short_video: "短视频",
};

export default function PublishPage({onSelect}) {
  const [data,setData]=useState({items:[],total:0});
  const [offset,setOffset]=useState(0);
  const [error,setError]=useState("");

  useEffect(()=>{
    const controller=new AbortController();
    request(`/tasks?limit=50&offset=${offset}`,{signal:controller.signal})
      .then(result=>{
        if(controller.signal.aborted)return;
        setData({
          items:result.items.filter(task=>task.status==="READY_TO_PUBLISH"),
          total:result.total,
        });
      })
      .catch(requestError=>{
        if(!controller.signal.aborted)setError(requestError.message);
      });
    return ()=>controller.abort();
  },[offset]);

  return <section className="space-y-4">
    <div>
      <h2 className="text-2xl font-semibold">发布确认</h2>
      <p className="mt-1 text-sm text-slate-400">选择已通过最终成品审核的任务，生成摘要凝练并创建多平台辅助发布任务。平台服务端 API 尚未激活，辅助发布仍需在官方创作平台完成并回填作品 ID。</p>
    </div>
    {error&&<p className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-3 text-sm text-rose-200">{error}</p>}
    {data.items.length===0?<div className="grid min-h-48 place-items-center rounded-2xl border border-dashed border-white/10 text-sm text-slate-500">当前页没有已就绪的发布任务。先完成任务的最终成品审核。</div>:
      <div className="grid gap-3 md:grid-cols-2">
        {data.items.map(task=><article className="rounded-2xl border border-white/10 bg-white/5 p-5" key={task.id}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-cyan-300">{KIND_LABEL[task.content_kind]??task.content_kind}</span>
            <span className="rounded-full bg-emerald-400/10 px-2 py-0.5 text-xs text-emerald-300">成品已确认</span>
          </div>
          <h3 className="mt-2 text-lg font-semibold">{task.topic}</h3>
          <p className="mt-1 break-all font-mono text-xs text-slate-500">{task.id}</p>
          <button className="mt-4 rounded-xl bg-cyan-400 px-4 py-2 font-semibold text-slate-950" onClick={()=>onSelect(task.id)} type="button">打开发布确认</button>
        </article>)}
      </div>}
    <div className="flex gap-2">
      <button className="rounded-lg border border-white/15 px-3 py-1.5 disabled:opacity-40" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-50))} type="button">上一页</button>
      <button className="rounded-lg border border-white/15 px-3 py-1.5 disabled:opacity-40" disabled={offset+50>=data.total} onClick={()=>setOffset(offset+50)} type="button">下一页</button>
    </div>
  </section>;
}
