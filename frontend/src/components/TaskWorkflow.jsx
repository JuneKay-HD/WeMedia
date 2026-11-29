import {useEffect,useMemo,useRef,useState} from "react";
import {artifactUrl,shotArtifactUrl,silentPreviewUrl} from "../api/content.js";
import {STATE_CLASS, STATE_LABEL, selectionAfterRefresh, workflowNodes} from "../api/workflowDisplay.js";
import TaskWorkspaceShell from "./TaskWorkspaceShell.jsx";

const fieldClass="w-full rounded-xl border border-white/10 bg-slate-950/70 p-3 text-slate-100 outline-none focus:border-cyan-400";

function Badge({node}){
  const text=node?.statusLabel??STATE_LABEL[node?.state]??node?.state??"未开始";
  const tone=STATE_CLASS[node?.state]??STATE_CLASS.pending;
  return <span className={`rounded-full px-2.5 py-0.5 text-xs ${tone}`}>{text}</span>;
}

function StageHeader({children,node}){
  return <div className="flex flex-wrap items-center justify-between gap-2">
    <h3 className="text-lg font-semibold">{children}</h3>
    <Badge node={node}/>
  </div>;
}

function HistoryNote({currentLabel}){
  return <p className="rounded-xl border border-amber-400/20 bg-amber-400/10 p-3 text-xs text-amber-100">
    正在查看历史节点，内容与当时的审核结果只读。操作请回到当前阶段「{currentLabel}」。
  </p>;
}

function TextStage({draft,editing,isCurrent,canOperate,node,workflow,saving,onEdit,onUpdateField,onUpdateScene,onSave,onComplete,onPrevious}){
  return <article className="space-y-4 rounded-2xl border border-white/10 bg-white/5 p-6">
    <StageHeader node={node}>1. 文案与分镜</StageHeader>
    {draft&&(<>
      {editing?<input className={`${fieldClass} text-xl font-semibold`} name="title" onChange={onUpdateField} value={draft.title}/>:<h4 className="text-2xl font-semibold">{draft.title}</h4>}
      {editing?<textarea className={fieldClass} name="summary" onChange={onUpdateField} value={draft.summary}/>:<p className="text-slate-300">{draft.summary}</p>}
      <div className="rounded-xl bg-slate-950/70 p-4">
        <p className="mb-2 text-sm text-slate-400">正文</p>
        {editing?<textarea className={`${fieldClass} min-h-36`} name="body" onChange={onUpdateField} value={draft.body}/>:<p className="whitespace-pre-wrap leading-7 text-slate-200">{draft.body}</p>}
      </div>
      <div className="rounded-xl bg-slate-950/70 p-4">
        <p className="mb-2 text-sm text-slate-400">口播稿</p>
        {editing?<textarea className={`${fieldClass} min-h-28`} name="narration" onChange={onUpdateField} value={draft.narration}/>:<p className="whitespace-pre-wrap leading-7 text-slate-200">{draft.narration}</p>}
      </div>
      {draft.scenes?.length>0&&<div className="space-y-2">
        <p className="text-sm text-slate-400">分镜（顺序即生成顺序）</p>
        {draft.scenes.map((scene,index)=>(
          <div className="space-y-2 rounded-xl border border-white/10 p-4" key={`${scene.sequence}-${index}`}>
            <p className="text-sm font-semibold text-cyan-300">分镜 {scene.sequence}</p>
            {editing?<>
              <textarea className={fieldClass} onChange={event=>onUpdateScene(index,"narration",event.target.value)} value={scene.narration}/>
              <textarea className={fieldClass} onChange={event=>onUpdateScene(index,"subtitle",event.target.value)} value={scene.subtitle}/>
              <textarea className={fieldClass} onChange={event=>onUpdateScene(index,"visual_prompt",event.target.value)} value={scene.visual_prompt}/>
            </>:<>
              <p className="text-slate-200">{scene.narration}</p>
              <p className="text-sm text-slate-400">字幕：{scene.subtitle}</p>
              <p className="text-sm text-slate-400">画面：{scene.visual_prompt}</p>
            </>}
          </div>
        ))}
      </div>}
      {editing&&<div className="grid gap-3 sm:grid-cols-2">
        <button className="rounded-xl border border-cyan-400/50 px-4 py-3 font-semibold text-cyan-300 disabled:opacity-50" disabled={saving} onClick={onSave} type="button">保存修改</button>
        <button className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950 disabled:opacity-50" disabled={saving} onClick={onComplete} type="button">完成修改并重新生成</button>
      </div>}
      {!editing&&isCurrent&&canOperate&&["WAITING_FOR_TEXT_REVIEW","WAITING_FOR_REVIEW"].includes(workflow.status)&&<button className="rounded-xl border border-white/10 px-4 py-2 text-sm text-slate-300" onClick={onEdit} type="button">编辑文案/分镜</button>}
      {isCurrent&&canOperate&&workflow.status==="WAITING_FOR_SHOT_REVIEW"&&<button className="rounded-xl border border-white/10 px-4 py-2 text-sm text-slate-300" onClick={()=>onPrevious("shots")} type="button">返回文案审核</button>}
    </>)}
  </article>;
}

function ShotsStage({shots,urls,progress,node,workflow,canOperate,isCurrent,comment,onShotDecision}){
  return <article className="space-y-4 rounded-2xl border border-white/10 bg-white/5 p-6">
    <StageHeader node={node}>2. 镜头首帧</StageHeader>
    {shots.length===0&&<p className="text-sm text-slate-500">等待分镜与首帧生成。完成后每个镜头需逐张审核通过，才能进入图生视频。</p>}
    <div className="grid gap-4 md:grid-cols-2">
      {shots.map(shot=>(
        <div className="space-y-2 rounded-xl border border-white/10 p-4" key={shot.scene_id}>
          <div className="flex items-center justify-between gap-2">
            <p className="font-mono text-xs text-slate-400">{shot.scene_id} · 镜头 {shot.sequence}</p>
            <span className={`rounded-full px-2 py-0.5 text-xs ${shot.image_status==="ready"?"bg-emerald-400/10 text-emerald-300":shot.image_status==="rejected"?"bg-rose-400/10 text-rose-300":"bg-slate-800 text-slate-400"}`}>{shot.image_status}</span>
          </div>
          {urls[`shot:${shot.scene_id}`]?<img alt={`${shot.scene_id} 首帧`} className="aspect-video w-full rounded-lg bg-black object-cover" src={urls[`shot:${shot.scene_id}`]}/>:<div className="grid aspect-video place-items-center rounded-lg border border-dashed border-white/10 text-xs text-slate-500">暂无首帧</div>}
          <p className="text-sm text-slate-200">{shot.narration}</p>
          <p className="text-xs text-slate-400">首帧提示：{shot.image_prompt}</p>
          <p className="text-xs text-slate-400">运动提示：{shot.motion_prompt}</p>
          {shot.review_decision&&<p className={`text-xs ${shot.review_decision==="approve"?"text-emerald-300":"text-rose-300"}`}>审核：{shot.review_decision}{shot.review_comment?` · ${shot.review_comment}`:""}</p>}
          {shot.error&&<p className="rounded-lg bg-rose-400/10 p-2 text-xs text-rose-200">生成失败{shot.error_code?`（${shot.error_code}）`:""}：{shot.error}{shot.next_retry_at?` · 下次可重试 ${new Date(shot.next_retry_at).toLocaleString()}`:""}</p>}
          {isCurrent&&canOperate&&workflow.status==="WAITING_FOR_SHOT_REVIEW"&&shot.image_status==="ready"&&(
            <div className="grid grid-cols-2 gap-2">
              <button className="rounded-lg bg-emerald-400 px-3 py-2 text-sm font-semibold text-emerald-950" onClick={()=>onShotDecision(shot.scene_id,"approve",comment)} type="button">通过本张</button>
              <button className="rounded-lg border border-rose-400/50 px-3 py-2 text-sm text-rose-300" onClick={()=>onShotDecision(shot.scene_id,"reject",comment)} type="button">驳回重画</button>
            </div>
          )}
        </div>
      ))}
    </div>
    {shots.length>0&&<p className="text-sm text-slate-400">已通过 {progress.approved}/{progress.total} 张。全部通过后，用下方“下一步”排队逐镜头图生视频；未通过或未处理的首帧不会生成视频片段。</p>}
  </article>;
}

function VideoStage({shots,urls,node}){
  return <article className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-6">
    <StageHeader node={node}>3. 视频画面</StageHeader>
    {urls.preview?<video className="w-full rounded-xl bg-black" controls src={urls.preview}/>:<p className="text-sm text-slate-500">首帧全部通过后生成按序拼接的无声预览。</p>}
    {shots.some(shot=>shot.clip_status==="ready")&&<div className="grid gap-2 sm:grid-cols-3">
      {shots.map(shot=>urls[`clip:${shot.scene_id}`]&&<video className="w-full rounded-lg bg-black" controls key={shot.scene_id} src={urls[`clip:${shot.scene_id}`]}/>)}
    </div>}
  </article>;
}

function AudioStage({urls,node}){
  return <article className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-6">
    <StageHeader node={node}>4. 配音</StageHeader>
    {urls.audio?<audio className="w-full" controls src={urls.audio}/>:<p className="text-sm text-slate-500">配音尚未完成。</p>}
    {urls.subtitles&&<a className="inline-block text-sm text-cyan-300" href={urls.subtitles}>下载字幕</a>}
    <p className="text-sm text-slate-400">请检查声音内容、音色、音量与画面时序；可同时播放上方无声画面与这里独立的配音做同步核对。配音通过后才会合成最终成片。</p>
  </article>;
}

function FinalStage({task,urls,node,publishReady,onSelectPublish}){
  return <article className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-6">
    <StageHeader node={node}>5. 成品与发布确认</StageHeader>
    {urls.video?<video className="w-full rounded-xl bg-black" controls src={urls.video}>{urls.subtitles&&<track default kind="subtitles" label="中文" src={urls.subtitles} srcLang="zh"/>}</video>:<p className="text-sm text-slate-500">配音通过后合成含配音与字幕的最终成片。</p>}
    <p className="text-sm text-slate-400">目标平台：{task.target_platforms?.join("、")||"未设置"}。成品确认不会绕开发布审批；真正发布仍受平台能力与发布前检查约束。</p>
    {publishReady&&<button className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950" onClick={onSelectPublish} type="button">去发布确认</button>}
  </article>;
}

function PublishStage({publishReady}){
  if(publishReady) return null;
  return <article className="rounded-2xl border border-dashed border-white/15 bg-white/5 p-6">
    <h3 className="text-lg font-semibold">发布确认</h3>
    <p className="mt-2 text-sm text-slate-400">完成并确认最终成品后才能进入发布确认。发布仍受账号会话预检、审批、素材校验和防重复提交约束。</p>
  </article>;
}

function ActionPanel({stage,comment,editing,busy,canOperate,onComment,onNext,onPrevious,onReject,onRetry}){
  const nextAction=stage?.actions?.next;
  const previousAction=stage?.actions?.previous;
  const rejectAction=stage?.actions?.reject;
  const retryAction=stage?.actions?.retry;
  return <div className="rounded-2xl border border-cyan-400/20 bg-cyan-400/5 p-5">
    <p className="text-sm text-slate-300">当前阶段：<strong>{stage.label}</strong>（{STATE_LABEL[stage.state]??stage.state}）</p>
    <textarea className="mt-3 min-h-20 w-full rounded-xl border border-white/10 bg-slate-950/70 p-3 text-sm text-slate-100" onChange={event=>onComment(event.target.value)} placeholder="审核备注（可选）" value={comment}/>
    <div className="mt-3 grid gap-2 sm:grid-cols-4">
      <button className="rounded-xl border border-white/15 px-4 py-3 text-sm font-semibold text-slate-300 disabled:opacity-40" disabled={busy||!canOperate||!previousAction?.enabled} onClick={()=>onPrevious(stage.key)} title={previousAction?.reason??""} type="button">上一步</button>
      <button className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950 disabled:opacity-40" disabled={busy||!canOperate||editing||!nextAction?.enabled} onClick={()=>onNext(stage.key,comment)} title={editing?"请先保存或完成文案修改":nextAction?.reason??""} type="button">{stage.key==="shots"?"全部通过并下一步":"下一步 / 通过"}</button>
      <button className="rounded-xl border border-rose-400/50 px-4 py-3 text-sm font-semibold text-rose-300 disabled:opacity-40" disabled={busy||!canOperate||!rejectAction?.enabled} onClick={()=>onReject(stage.key,comment)} title={rejectAction?.reason??""} type="button">驳回并重做</button>
      <button className="rounded-xl border border-violet-400/50 px-4 py-3 text-sm font-semibold text-violet-300 disabled:opacity-40" disabled={busy||!canOperate||!retryAction?.enabled} onClick={()=>onRetry(stage.key)} title={retryAction?.reason??""} type="button">重试当前阶段</button>
    </div>
    {nextAction&&!nextAction.enabled&&nextAction.reason&&<p className="mt-2 text-xs text-slate-500">{nextAction.reason}</p>}
  </div>;
}

export default function TaskWorkflow({workflow,task,busy,error,onNext,onReject,onPrevious,onRetry,onShotDecision,onSaveContent,onCompleteRevision,onReload,publishPanel}){
  const [comment,setComment]=useState(""),[draft,setDraft]=useState(task?.content??null),[editing,setEditing]=useState(false),[urls,setUrls]=useState({}),[saving,setSaving]=useState(false);
  const currentKey=workflow?.current_stage??"text";
  const [selectedKey,setSelectedKey]=useState(currentKey);
  const followCurrent=useRef(true);

  useEffect(()=>{setDraft(task?.content??null);setEditing(task?.status==="TEXT_REVISING");},[task?.id,task?.content,task?.status]);
  useEffect(()=>{followCurrent.current=true;setSelectedKey(currentKey);},[task?.id]);
  useEffect(()=>{const next=selectionAfterRefresh(selectedKey,currentKey,followCurrent.current);if(next!==selectedKey)setSelectedKey(next);},[currentKey]);

  const shots=workflow?.shots??[];
  const nodes=useMemo(()=>workflowNodes(workflow,task),[workflow,task]);
  const currentStage=workflow?.stages?.find(stage=>stage.key===currentKey)??null;
  const canOperate=Boolean(workflow?.can_operate);
  const isCurrent=selectedKey===currentKey;
  const publishReady=Boolean(task?.status==="READY_TO_PUBLISH"||workflow?.status==="READY_TO_PUBLISH");

  useEffect(()=>{
    if(!task?.id){setUrls({});return;}
    const controller=new AbortController();
    async function load(){
      try{
        const entries=[];
        if(task.audio_asset)entries.push(["audio",()=>artifactUrl(task.id,"audio",controller.signal)]);
        if(task.audio_asset)entries.push(["subtitles",()=>artifactUrl(task.id,"subtitles",controller.signal)]);
        if(task.video_asset)entries.push(["video",()=>artifactUrl(task.id,"video",controller.signal)]);
        if(task.video_source_asset)entries.push(["preview",()=>silentPreviewUrl(task.id,controller.signal)]);
        for(const shot of shots){
          if(shot.image_status!=="missing")entries.push([`shot:${shot.scene_id}`,()=>shotArtifactUrl(task.id,"shot_image",shot.scene_id,controller.signal)]);
          if(shot.clip_status==="ready")entries.push([`clip:${shot.scene_id}`,()=>shotArtifactUrl(task.id,"shot_clip",shot.scene_id,controller.signal)]);
        }
        const settled=await Promise.allSettled(entries.map(async([key,load])=>[key,await load()]));
        if(controller.signal.aborted)return;
        const next={};
        for(const item of settled)if(item.status==="fulfilled")next[item.value[0]]=item.value[1];
        setUrls(next);
      }catch{}
    }
    load();const timer=setInterval(load,240000);
    return()=>{controller.abort();clearInterval(timer);};
  },[task?.id,task?.status,workflow?.state_version,Boolean(task?.audio_asset),Boolean(task?.video_asset),Boolean(task?.video_source_asset),shots.map(shot=>`${shot.scene_id}:${shot.image_hash}:${shot.clip_hash}`).join("|")]);

  const progress=useMemo(()=>({total:shots.length,approved:shots.filter(shot=>shot.review_decision==="approve").length}),[shots]);

  function updateField(event){setDraft(current=>({...current,[event.target.name]:event.target.value}));}
  function updateScene(index,field,value){setDraft(current=>({...current,scenes:current.scenes.map((scene,sceneIndex)=>sceneIndex===index?{...scene,[field]:value}:scene)}));}
  async function save(){setSaving(true);try{await onSaveContent(draft);}finally{setSaving(false);}}
  async function complete(){setSaving(true);try{await onCompleteRevision(draft);}finally{setSaving(false);}}

  function selectNode(key){
    followCurrent.current=key===currentKey;
    setSelectedKey(key);
  }

  if(!workflow)return error?<div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-4 text-sm text-rose-200"><p>{error}</p>{onReload&&<button className="mt-2 rounded-lg border border-rose-300/40 px-3 py-1 text-xs" onClick={onReload} type="button">重新加载</button>}</div>:null;

  const nodeFor=key=>nodes.find(node=>node.key===key);
  let content=null;
  if(selectedKey==="publish")content=<PublishStage publishReady={publishReady}/>;
  else if(selectedKey==="text")content=<TextStage canOperate={canOperate} draft={draft} editing={editing} isCurrent={isCurrent} node={nodeFor("text")} onComplete={complete} onEdit={()=>setEditing(true)} onPrevious={onPrevious} onSave={save} onUpdateField={updateField} onUpdateScene={updateScene} saving={saving} workflow={workflow}/>;
  else if(selectedKey==="shots")content=<ShotsStage canOperate={canOperate} comment={comment} isCurrent={isCurrent} node={nodeFor("shots")} onShotDecision={onShotDecision} progress={progress} shots={shots} urls={urls} workflow={workflow}/>;
  else if(selectedKey==="video")content=<VideoStage node={nodeFor("video")} shots={shots} urls={urls}/>;
  else if(selectedKey==="audio")content=<AudioStage node={nodeFor("audio")} urls={urls}/>;
  else if(selectedKey==="final")content=<FinalStage node={nodeFor("final")} onSelectPublish={()=>selectNode("publish")} publishReady={publishReady} task={task} urls={urls}/>;

  return <TaskWorkspaceShell canOperate={canOperate} currentKey={currentKey} nodes={nodes} onSelect={selectNode} selectedKey={selectedKey} task={task} workflow={workflow}>
    {error&&<div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-4 text-sm text-rose-200"><p>{error}</p>{onReload&&<button className="mt-2 rounded-lg border border-rose-300/40 px-3 py-1 text-xs" onClick={onReload} type="button">重新加载</button>}</div>}
    {!canOperate&&<p className="text-xs text-slate-500">当前为只读权限，可预览但不能审核或推进工作流。</p>}
    {!isCurrent&&selectedKey!=="publish"&&<HistoryNote currentLabel={currentStage?.label??currentKey}/>}
    {content}
    {publishReady&&publishPanel&&<div className={selectedKey==="publish"?"":"hidden"}>{publishPanel}</div>}

    {isCurrent&&currentStage&&selectedKey!=="publish"&&<ActionPanel busy={busy} canOperate={canOperate} comment={comment} editing={editing} onComment={setComment} onNext={onNext} onPrevious={onPrevious} onReject={onReject} onRetry={onRetry} stage={currentStage}/>}

    {selectedKey!=="publish"&&workflow.review_history?.length>0&&<div className="rounded-2xl border border-white/10 bg-white/5 p-5">
      <h3 className="text-sm font-semibold text-slate-300">审核记录</h3>
      <ul className="mt-3 space-y-2 text-sm">
        {workflow.review_history.slice().reverse().map(review=>(
          <li className="flex flex-wrap items-center justify-between gap-2 border-b border-white/5 pb-2" key={review.id}>
            <span className={review.decision==="approve"?"text-emerald-300":review.decision==="reject"?"text-rose-300":"text-slate-400"}>{review.stage==="action"?"操作":review.stage}{review.shot_id?` · ${review.shot_id}`:""} · {review.decision}</span>
            <span className="text-xs text-slate-500">{new Date(review.reviewed_at).toLocaleString()}{review.comment?` · ${review.comment}`:""}</span>
          </li>
        ))}
      </ul>
    </div>}

    {selectedKey!=="publish"&&workflow.errors?.length>0&&<div className="rounded-2xl border border-amber-400/30 bg-amber-400/10 p-5 text-sm text-amber-100">
      <p className="font-semibold">最近错误</p>
      {workflow.errors.slice(-3).map((item,index)=><p className="mt-1" key={index}>{item.occurred_at} · {item.node}：{item.message}</p>)}
    </div>}
  </TaskWorkspaceShell>;
}
