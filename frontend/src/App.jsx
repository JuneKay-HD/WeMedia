import {useEffect,useState} from 'react';
import {useSession} from './hooks/useSession.js';
import {useTaskPolling} from './hooks/useTaskPolling.js';
import {activeStatuses} from './hooks/polling.js';
import TasksPage from './pages/TasksPage.jsx';
import KnowledgePage from './pages/KnowledgePage.jsx';
import AssetsPage from './pages/AssetsPage.jsx';
import AccountsPage from './pages/AccountsPage.jsx';
import PlansPage from './pages/PlansPage.jsx';
import PublishPage from './pages/PublishPage.jsx';
import {
  completeTaskRevision,
  createTask,
  getTask,
  getTaskWorkflow,
  nextWorkflowStage,
  previousWorkflowStage,
  retryTaskMedia,
  retryWorkflowStage,
  reviewTask,
  submitWorkflowReview,
  updateTaskContent,
} from './api/content.js';
import AnalyticsPanel from './components/AnalyticsPanel.jsx';
import ContentTaskWorkspace from './components/ContentTaskWorkspace.jsx';
import LoginForm from './components/LoginForm.jsx';
import PublishPanel from './components/PublishPanel.jsx';
import TaskWorkflow from './components/TaskWorkflow.jsx';
import TopicInput from './components/TopicInput.jsx';

const recentKey = workspace => workspace ? `aca.recentTask.${workspace}` : null;
const newKey = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;

export default function App() {
  const session = useSession();
  const authenticated = session.loading ? null : Boolean(session.session);
  const [task,setTask]=useState(null);
  const [workflow,setWorkflow]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [page,setPage]=useState('detail');
  const handleLogin=session.login;

  function applyDetail(detail){
    setWorkflow(detail);
    setTask(detail.task);
    setBusy(activeStatuses.has(detail.status));
  }

  function forgetTask(){
    setTask(null);setWorkflow(null);setBusy(false);
    const key=recentKey(session.workspace);
    if(key)window.localStorage.removeItem(key);
  }

  function rememberTask(taskId){
    const key=recentKey(session.workspace);
    if(key&&taskId)window.localStorage.setItem(key,taskId);
  }

  async function openTask(taskId){
    if(!taskId){forgetTask();return;}
    setError('');
    try{
      const detail=await getTaskWorkflow(taskId);
      applyDetail(detail);
      rememberTask(taskId);
      setPage('detail');
    }catch(requestError){
      if(requestError.status===404||requestError.status===403){forgetTask();return;}
      setError(requestError.message);
    }
  }

  async function refreshWorkflow(){
    if(!task?.id)return null;
    try{
      const detail=await getTaskWorkflow(task.id);
      applyDetail(detail);
      return detail;
    }catch(requestError){
      if(requestError.status===404||requestError.status===403){forgetTask();return null;}
      setError(requestError.message);return null;
    }
  }

  function handleLogout(){session.logout();forgetTask();}

  useEffect(()=>{
    setTask(null);setWorkflow(null);setError('');
    if(!authenticated||!session.workspace)return;
    const key=recentKey(session.workspace);
    const taskId=key?window.localStorage.getItem(key):null;
    if(taskId)openTask(taskId);
  },[authenticated,session.workspace]);

  useEffect(()=>{
    if(task&&activeStatuses.has(task.status))setBusy(true);
    else setBusy(false);
  },[task]);

  useTaskPolling(task?.id,{
    enabled:authenticated&&page==='detail'&&activeStatuses.has(task?.status),
    load:signal=>getTaskWorkflow(task.id,signal),
    onData:detail=>{applyDetail(detail);setError('');},
    onError:e=>setError(e.message),
  });

  async function handleCreate(topic,contentKind){
    setBusy(true);setError('');
    try{
      const created=await createTask({
        topic,
        content_kind:contentKind,
        target_platforms:['bilibili'],
        target_length:800,
        style:'科技趋势解读',
      });
      setTask(created);setWorkflow(null);rememberTask(created.id);setPage('detail');
      if(created.content_kind==='short_video')await refreshWorkflowFrom(created.id);
    }catch(requestError){
      setError(requestError.message);setBusy(false);
    }
  }

  async function refreshWorkflowFrom(taskId){
    try{applyDetail(await getTaskWorkflow(taskId));}
    catch(requestError){setError(requestError.message);}
  }

  function idempotencyKey(){return newKey();}

  async function runDetail(action){
    setError('');setBusy(true);
    try{
      const detail=await action();
      applyDetail(detail);
      return detail;
    }catch(requestError){
      setError(requestError.message);
      setBusy(false);
      if(requestError.status===409)await refreshWorkflow();
      return null;
    }
  }

  function handleNext(stage,comment){
    const detail=workflow;
    return runDetail(()=>nextWorkflowStage(task.id,{
      stage,comment,expected_version:detail?.state_version,idempotency_key:idempotencyKey(),
    }));
  }

  function handleReject(stage,comment){
    const detail=workflow;
    return runDetail(()=>submitWorkflowReview(task.id,{
      stage,decision:'reject',comment,expected_version:detail?.state_version,idempotency_key:idempotencyKey(),
    }));
  }

  function handlePrevious(stage){
    const detail=workflow;
    return runDetail(()=>previousWorkflowStage(task.id,{
      stage,expected_version:detail?.state_version,idempotency_key:idempotencyKey(),
    }));
  }

  function handleRetry(stage){
    return runDetail(()=>retryWorkflowStage(task.id,{
      stage,idempotency_key:idempotencyKey(),expected_version:workflow?.state_version,
    }));
  }

  function handleShotDecision(shotId,decision,comment){
    const detail=workflow;
    return runDetail(()=>submitWorkflowReview(task.id,{
      stage:'shots',decision,shot_id:shotId,comment,
      expected_version:detail?.state_version,idempotency_key:idempotencyKey(),
    }));
  }

  async function handleReview(decision){
    setError('');
    try{
      const updated=await reviewTask(task.id,decision,'页面审核操作');
      setTask(updated);
      if(updated.content_kind==='short_video')await refreshWorkflowFrom(updated.id);
    }catch(requestError){
      setError(requestError.message);
    }
  }

  async function handleSaveContent(content){
    setError('');
    try{
      const updated=await updateTaskContent(task.id,content);
      setTask(updated);
      if(updated.content_kind==='short_video')await refreshWorkflowFrom(updated.id);
      return updated;
    }catch(requestError){
      setError(requestError.message);throw requestError;
    }
  }

  async function handleCompleteRevision(content){
    setError('');
    try{
      await updateTaskContent(task.id,content);
      const updated=await completeTaskRevision(task.id);
      setTask(updated);
      if(updated.content_kind==='short_video')await refreshWorkflowFrom(updated.id);
    }catch(requestError){
      setError(requestError.message);
    }
  }

  async function handleRetryMedia(){
    setError('');
    try{
      const updated=await retryTaskMedia(task.id);
      setTask(updated);
      if(updated.content_kind==='short_video')await refreshWorkflowFrom(updated.id);
    }catch(requestError){
      setError(requestError.message);
    }
  }

  if(authenticated===null){
    return <main className="grid min-h-screen place-items-center text-slate-400">正在检查登录状态…</main>;
  }

  if(!authenticated)return <LoginForm onLogin={handleLogin}/>;

  const isVideo=task?.content_kind==='short_video';

  return(
    <main className="min-h-screen px-5 py-10 text-slate-100 sm:px-8">
      <div className="mx-auto max-w-6xl">
        <div className="mb-6 flex justify-end">
          <button className="rounded-lg border border-white/10 px-3 py-1 text-sm text-slate-300 hover:border-white/30" onClick={handleLogout} type="button">退出登录</button>
        </div>
      </div>
      <nav className="mx-auto mb-6 flex max-w-6xl flex-wrap gap-4">
        <select aria-label="工作空间" value={session.workspace??''} onChange={e=>session.selectWorkspace(e.target.value)}>{session.session.memberships.map(m=><option key={m.workspace_id} value={m.workspace_id}>{m.workspace_id} / {m.role}</option>)}</select>
        {Object.entries({detail:'创作与详情',tasks:'任务',publish:'发布确认',knowledge:'知识',assets:'素材',accounts:'账号',plans:'发布计划',analytics:'分析'}).map(([id,label])=><button key={id} onClick={()=>setPage(id)} aria-current={page===id?'page':undefined}>{label}</button>)}
      </nav>
      <div key={session.workspace} className="mx-auto max-w-6xl">
        {page==='tasks'&&<TasksPage onSelect={t=>openTask(t.id)}/>}
        {page==='publish'&&<PublishPage onSelect={openTask}/>}
        {page==='knowledge'&&<KnowledgePage onOpenTask={openTask}/>}
        {page==='assets'&&<AssetsPage task={task} onRefresh={()=>task&&getTask(task.id).then(updated=>{setTask(updated);if(updated.content_kind==='short_video')refreshWorkflow();})}/>}
        {page==='accounts'&&<AccountsPage/>}
        {page==='plans'&&<PlansPage/>}
        {page==='analytics'&&<AnalyticsPanel/>}
      </div>
      {page==='detail'&&(task?<div className="mx-auto max-w-7xl space-y-4">
        <details className="rounded-2xl border border-white/10 bg-white/5 p-4">
          <summary className="cursor-pointer text-sm font-medium text-slate-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300">开始新的创作主题</summary>
          <div className="mt-4 max-w-2xl"><TopicInput disabled={busy} onSubmit={handleCreate}/></div>
        </details>
        {isVideo?<TaskWorkflow
          busy={busy}
          error={error}
          key={task.id}
          onCompleteRevision={handleCompleteRevision}
          onNext={handleNext}
          onPrevious={handlePrevious}
          onReject={handleReject}
          onReload={refreshWorkflow}
          onRetry={handleRetry}
          onSaveContent={handleSaveContent}
          onShotDecision={handleShotDecision}
          publishPanel={<PublishPanel key={task.id} onOpenPlans={()=>setPage('plans')} task={task}/>}
          task={task}
          workflow={workflow}
        />:<ContentTaskWorkspace
          busy={busy}
          error={error}
          key={task.id}
          onCompleteRevision={handleCompleteRevision}
          onReview={handleReview}
          onRetryMedia={handleRetryMedia}
          onSave={handleSaveContent}
          publishPanel={<PublishPanel key={task.id} onOpenPlans={()=>setPage('plans')} task={task}/>}
          task={task}
        />}
      </div>:<div className="mx-auto grid max-w-6xl gap-8 lg:grid-cols-[0.85fr_1.15fr]">
        <section>
          <p className="text-sm font-semibold uppercase tracking-[0.25em] text-cyan-300">Multi-Agent MVP</p>
          <h1 className="mt-4 text-4xl font-bold leading-tight sm:text-5xl">从一个主题开始，验证内容工作流。</h1>
          <p className="mt-5 max-w-xl leading-7 text-slate-400">当前版本支持真实大模型、Embedding 知识检索和 SQLite 持久化；未配置的 Provider 显示为已禁用，可到配置中启用。</p>
          <div className="mt-8 rounded-3xl border border-white/10 bg-white/5 p-6 shadow-2xl shadow-cyan-950/20">
            <TopicInput disabled={busy} onSubmit={handleCreate}/>
          </div>
        </section>
        <section className="min-w-0 space-y-5">
          {error&&<div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-4 text-rose-200">{error}</div>}
          <div className="grid min-h-80 place-items-center rounded-3xl border border-dashed border-white/10 text-center text-slate-500">创建任务后，这里将展示工作流状态与内容结果。</div>
        </section>
      </div>)}
    </main>
  );
}
