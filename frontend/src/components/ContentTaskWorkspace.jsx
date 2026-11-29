import {useEffect,useMemo,useRef,useState} from "react";
import {contentCurrentKey,contentNodes,selectionAfterRefresh} from "../api/workflowDisplay.js";
import ContentResult from "./ContentResult.jsx";
import MediaResult from "./MediaResult.jsx";
import TaskWorkspaceShell from "./TaskWorkspaceShell.jsx";

export default function ContentTaskWorkspace({
  task,
  error,
  busy,
  onReview,
  onSave,
  onCompleteRevision,
  onRetryMedia,
  publishPanel,
}) {
  const currentKey=contentCurrentKey(task);
  const [selectedKey,setSelectedKey]=useState(currentKey);
  const followCurrent=useRef(true);
  useEffect(()=>{followCurrent.current=true;setSelectedKey(currentKey);},[task?.id]);
  useEffect(()=>{const next=selectionAfterRefresh(selectedKey,currentKey,followCurrent.current);if(next!==selectedKey)setSelectedKey(next);},[currentKey]);

  const nodes=useMemo(()=>contentNodes(task),[task]);
  const publishReady=task?.status==="READY_TO_PUBLISH";
  const isCurrent=selectedKey===currentKey;
  const hasMedia=nodes.some(node=>node.key==="media");

  function selectNode(key){
    followCurrent.current=key===currentKey;
    setSelectedKey(key);
  }

  if(!task)return null;
  return <TaskWorkspaceShell canOperate={!busy} currentKey={currentKey} nodes={nodes} onSelect={selectNode} selectedKey={selectedKey} task={task}>
    {error&&<div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-4 text-sm text-rose-200">{error}</div>}
    {!isCurrent&&selectedKey!=="publish"&&<p className="rounded-xl border border-amber-400/20 bg-amber-400/10 p-3 text-xs text-amber-100">正在查看历史节点，内容只读。操作请回到当前阶段「{nodes.find(node=>node.key===currentKey)?.label??currentKey}」。</p>}

    <div className={selectedKey==="text"?"":"hidden"}>
      <ContentResult
        onCompleteRevision={onCompleteRevision}
        onReview={onReview}
        onSave={onSave}
        readOnly={!isCurrent}
        task={task}
      />
    </div>
    {hasMedia&&<div className={selectedKey==="media"?"":"hidden"}>
      <MediaResult onRetry={onRetryMedia} onReview={onReview} readOnly={!isCurrent} task={task}/>
    </div>}
    <div className={selectedKey==="publish"?"":"hidden"}>
      {publishReady&&publishPanel?publishPanel:<article className="rounded-2xl border border-dashed border-white/15 bg-white/5 p-6">
        <h3 className="text-lg font-semibold">发布确认</h3>
        <p className="mt-2 text-sm text-slate-400">任务进入“成品已确认，可发布”后才能进入发布确认。</p>
      </article>}
    </div>
  </TaskWorkspaceShell>;
}
