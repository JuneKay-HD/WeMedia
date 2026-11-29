import {useEffect,useState} from "react";
import {request} from "../api/client.js";
import {
  cancelJob,
  deletePlan,
  fallbackJobToAssisted,
  getPlan,
  manualReportJob,
  retryJob,
  repeatPlan,
} from "../api/publishing.js";
import {
  MODE_TEXT,
  fallbackReasonFor,
  canCancelJob,
  HANDED_OFF_JOB_STATUSES,
  jobErrorText,
  jobStatusLabel,
  planStatusLabel,
  routeDecisionFor,
  shouldPollJobs,
} from "../api/publishDisplay.js";

const FALLBACK_STATUSES = new Set([
  "QUEUED",
  "AUTH_REQUIRED",
  "NEEDS_MANUAL_ACTION",
  "BLOCKED",
  "FAILED",
]);

export default function PlansPage() {
  const [data,setData]=useState({items:[],total:0});
  const [offset,setOffset]=useState(0);
  const [detail,setDetail]=useState(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);

  async function run(action) {
    setBusy(true);
    try {
      await action();
      setError("");
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  async function refreshPlan(planId=detail?.plan?.id) {
    if (!planId) return;
    setDetail(await getPlan(planId));
  }

  async function deleteCurrentPlan() {
    const planId=detail?.plan?.id;
    if(!planId||!window.confirm("从列表删除此已结束的发布计划？历史审计记录会保留。"))return;
    await run(async()=>{
      await deletePlan(planId);
      setDetail(null);
      const updated=await request(`/publishing/publish-plans?offset=${offset}&limit=20`);
      if(offset>0&&updated.items.length===0){setOffset(Math.max(0,offset-20));return;}
      setData(updated);
    });
  }

  async function repeatCurrentPlan() {
    const planId=detail?.plan?.id;
    if(!planId||!window.confirm("再次向抖音发布此内容？这会创建新的计划并可能产生第二条作品。请先核对原作品。"))return;
    await run(async()=>{
      const result=await repeatPlan(planId);
      setDetail(result);
      setOffset(0);
      setData(await request("/publishing/publish-plans?offset=0&limit=20"));
    });
  }

  useEffect(()=>{
    run(async()=>setData(await request(`/publishing/publish-plans?offset=${offset}&limit=20`)));
  },[offset]);

  const jobStatusKey=(detail?.jobs??[]).map(job=>job.status).join("|");
  useEffect(()=>{
    const id=detail?.plan?.id;
    if(!id||!shouldPollJobs(detail?.jobs)) return undefined;
    let cancelled=false;
    let timer;
    async function tick(){
      try{
        const updated=await getPlan(id);
        if(cancelled)return;
        setDetail(updated);
        if(shouldPollJobs(updated.jobs))timer=window.setTimeout(tick,3000);
      }catch(requestError){
        if(!cancelled)setError(requestError.message);
      }
    }
    timer=window.setTimeout(tick,3000);
    return()=>{cancelled=true;window.clearTimeout(timer);};
  },[detail?.plan?.id,jobStatusKey]);

  return <section className="space-y-4">
    <div>
      <h2 className="text-2xl font-semibold">发布计划与 Job</h2>
      <p className="mt-1 text-sm text-slate-400">当前仅抖音视频走本机一键发布；结果未知时先核查原作品，不自动重投。列表显示计划及其 Job ID，点击计划查看详情和人工回填入口。</p>
    </div>
    {error&&<p className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-3 text-sm text-rose-200" role="alert">{error}</p>}
    <div className="grid gap-2 md:grid-cols-2">
      {data.items.map(plan=><button className="rounded-xl border border-white/10 bg-white/5 p-3 text-left text-sm hover:border-cyan-400/40" key={plan.id} onClick={()=>run(async()=>setDetail(await getPlan(plan.id)))}>
        <span className="block break-all font-mono text-xs text-slate-400">计划 {plan.id}</span>
        <span className="mt-1 block">{planStatusLabel(plan, plan.jobs)} · 目标 {plan.summary?.target_count??"-"}</span>
        {(plan.jobs??[]).map(job=><span className="mt-1 block break-all text-[11px] text-slate-500" key={job.id}>Job {job.id} · {jobStatusLabel(job)}</span>)}
      </button>)}
    </div>
    <div className="flex gap-2">
      <button className="rounded-lg border border-white/15 px-3 py-1.5 text-sm disabled:opacity-40" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))} type="button">上一页</button>
      <button className="rounded-lg border border-white/15 px-3 py-1.5 text-sm disabled:opacity-40" disabled={offset+20>=data.total} onClick={()=>setOffset(offset+20)} type="button">下一页</button>
    </div>

    {detail&&<div className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="break-all font-mono text-xs text-slate-400">计划 {detail.plan.id}</p>
          <p className="mt-1 text-sm text-slate-300">计划状态：{planStatusLabel(detail.plan,detail.jobs)} · 任务 {detail.plan.task_id}</p>
        </div>
        <div className="flex gap-2">
          {detail.jobs.length===1&&["CANCELLED","PUBLISHED"].includes(detail.jobs[0].status)&&<button className="rounded-lg border border-cyan-400/40 px-3 py-1.5 text-sm text-cyan-300 disabled:opacity-40" disabled={busy} onClick={repeatCurrentPlan} type="button">再次发布</button>}
          {detail.jobs.length>0&&detail.jobs.every(job=>["CANCELLED","PUBLISHED"].includes(job.status))&&<button className="rounded-lg border border-rose-400/40 px-3 py-1.5 text-sm text-rose-300 disabled:opacity-40" disabled={busy} onClick={deleteCurrentPlan} type="button">从列表删除</button>}
        </div>
      </div>

      {detail.jobs.map(job=><article className="space-y-2 rounded-xl border border-white/10 p-4" key={job.id}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="break-all font-mono text-xs text-slate-400">{job.id}</p>
          <span className="rounded-full bg-slate-800 px-2 py-0.5 text-xs text-slate-300">{MODE_TEXT[job.mode]??job.mode} · {jobStatusLabel(job)}</span>
        </div>
        {job.scheduled_at&&<p className="text-xs text-slate-500">排期 {new Date(job.scheduled_at).toLocaleString()}</p>}
        <p className="text-xs text-slate-500">尝试 {job.attempt_count??0} 次 · 最近更新 {new Date(job.updated_at).toLocaleString()}</p>
        {fallbackReasonFor(detail.plan,job)&&<p className="text-xs text-amber-200">回退原因：{fallbackReasonFor(detail.plan,job)}</p>}
        {job.mode==="local_browser"&&job.status==="QUEUED"&&routeDecisionFor(detail.plan,job)?.runner_online===false&&<p className="text-xs text-amber-200">本机发布器当前不在线；任务会保留排队，启动 runner 后领取，不会改走自动提交。</p>}
        {job.external_post_id&&<p className="text-xs text-emerald-300">平台作品 ID {job.external_post_id}</p>}
        {jobErrorText(job)&&<p className="text-xs text-amber-200">{jobErrorText(job)}</p>}
        {job.status==="RECONCILING"&&<p className="text-xs text-amber-200">结果未知：请先在官方平台核查原作品；此状态不提供立即重投。</p>}

        <div className="flex flex-wrap gap-2">
          {canCancelJob(job)&&<button className="rounded-lg border border-white/15 px-3 py-1 text-xs text-slate-300 disabled:opacity-40" disabled={busy} onClick={()=>run(async()=>{await cancelJob(job.id);await refreshPlan();})} type="button">取消</button>}
          {HANDED_OFF_JOB_STATUSES.has(job.status)&&<p className="text-xs text-amber-200">已交给平台，不能取消；请等待提交结果，结果未知时先核对原作品。</p>}
          {["FAILED","BLOCKED","RETRY_WAIT","AUTH_REQUIRED"].includes(job.status)&&job.mode!=="mock"&&!(job.mode==="local_browser"&&job.scheduled_at)&&<button className="rounded-lg border border-cyan-400/40 px-3 py-1 text-xs text-cyan-300 disabled:opacity-40" disabled={busy} onClick={()=>run(async()=>{await retryJob(job.id);await refreshPlan();})} type="button">重试</button>}
          {job.mode==="local_browser"&&job.scheduled_at&&<p className="text-xs text-amber-200">历史排期任务不可重试；请核对原作品后重新确认生成新的立即发布计划。</p>}
          {job.mode==="local_browser"&&!job.external_post_id&&FALLBACK_STATUSES.has(job.status)&&<button className="rounded-lg border border-amber-400/50 px-3 py-1 text-xs text-amber-200 disabled:opacity-40" disabled={busy} onClick={()=>run(async()=>{await fallbackJobToAssisted(job.id);await refreshPlan();})} type="button">回退为辅助发布</button>}
        </div>

        {["NEEDS_MANUAL_ACTION","RECONCILING"].includes(job.status)&&<form className="flex flex-wrap gap-2" onSubmit={event=>{event.preventDefault();const body=Object.fromEntries(new FormData(event.currentTarget));run(async()=>{await manualReportJob(job.id,body);await refreshPlan();});}}>
          <input className="rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" name="external_post_id" placeholder="官方作品 ID" required/>
          <input className="rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" name="external_url" placeholder="官方作品链接"/>
          <button className="rounded-lg bg-emerald-400 px-3 py-2 text-sm font-semibold text-emerald-950 disabled:opacity-40" disabled={busy} type="submit">回填人工发布结果</button>
          {job.status==="RECONCILING"&&<p className="w-full text-xs text-amber-200">先到官方创作中心核对原作品：找到作品则回填 ID；确认没有作品则取消该 Job，再重试新的发布任务。</p>}
        </form>}
      </article>)}
    </div>}
  </section>;
}
