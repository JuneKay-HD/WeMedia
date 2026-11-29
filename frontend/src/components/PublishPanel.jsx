import {useEffect,useMemo,useState} from "react";
import {
  createAccount,
  createPublishBundle,
  ensurePublishAssets,
  getAccounts,
  getLocalRunners,
  getPlan,
  getPublishPreview,
  registerLocalRunner,
  repeatPlan,
  revokeLocalRunner,
} from "../api/publishing.js";
import {
  checkLocalAccount,
  getAgentHealth,
  pairAgent,
  unpairAgent,
} from "../api/localAgent.js";
import {
  MODE_TEXT,
  jobErrorText,
  jobStatusLabel,
  planStatusLabel,
  routeDecisionFor,
  routeDetail,
  routeLabel as routeLabelText,
  shouldPollJobs,
} from "../api/publishDisplay.js";
import {immediateDouyinTarget,stableBundleKey} from "../api/publishIntent.js";

const PLATFORMS = {
  douyin: "抖音",
  bilibili: "B 站",
  xiaohongshu: "小红书",
  weibo: "微博",
  zhihu: "知乎",
  kuaishou: "快手",
};

const AI_OPTIONS = [
  {value: "", label: "请选择（必选）"},
  {value: "true", label: "是，作品包含 AI 生成内容"},
  {value: "false", label: "否，未使用 AI 生成内容"},
];

function platformLabel(platform) {
  return PLATFORMS[platform] ?? platform ?? "未知平台";
}

function agentBlockText(agent, paired) {
  if (agent.state !== "online") {
    return "未检测到本机发布器 agent。请先在桌面运行 run-local-publisher.ps1 -Agent，并保持窗口打开。";
  }
  if (!paired) {
    return "本机 agent 已启动但尚未配对；登记发布器后在下方输入终端显示的配对码。";
  }
  return "";
}

export default function PublishPanel({task,onOpenPlans}) {
  const [accounts,setAccounts]=useState([]);
  const [runners,setRunners]=useState([]);
  const [runnerName,setRunnerName]=useState("");
  const [pilotConfirmed,setPilotConfirmed]=useState(false);
  const [pendingPairToken,setPendingPairToken]=useState("");
  const [manualToken,setManualToken]=useState("");
  const [registeredRunnerId,setRegisteredRunnerId]=useState("");
  const [controlToken,setControlToken]=useState("");
  const [agent,setAgent]=useState({state:"checking",paired:false,running:false,last_error:""});
  const [pairCode,setPairCode]=useState("");
  const [pairing,setPairing]=useState(false);
  const [agentMessage,setAgentMessage]=useState("");
  const [preview,setPreview]=useState(null);
  const [selected,setSelected]=useState([]);
  const [visibility,setVisibility]=useState("public");
  const [ai,setAI]=useState(null);
  const [externalId,setExternalId]=useState("");
  const [nickname,setNickname]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [message,setMessage]=useState("");
  const [plan,setPlan]=useState(null);
  const [precheck,setPrecheck]=useState({status:"idle",diagnostics:[]});

  const douyinVideo = task.content_kind === "short_video";

  async function load() {
    setError("");
    try {
      await ensurePublishAssets(task.id);
    } catch (requestError) {
      if (requestError.status !== 409) setError(requestError.message);
    }
    try {
      const [accountList,previewData,runnerList]=await Promise.all([
        getAccounts(),
        getPublishPreview(task.id,{visibility,aiDisclosure:ai===true}),
        getLocalRunners(),
      ]);
      setAccounts(accountList);
      setPreview(previewData);
      setRunners((runnerList||[]).filter(runner=>runner.status!=="revoked"));
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  useEffect(()=>{load();},[task.id]);

  useEffect(()=>{
    let cancelled=false;
    getPublishPreview(task.id,{visibility,aiDisclosure:ai===true})
      .then(previewData=>{
        if(cancelled) return;
        setPreview(current=>current?{...current,account_routes:previewData.account_routes}:previewData);
      })
      .catch(requestError=>{if(!cancelled)setError(requestError.message);});
    return ()=>{cancelled=true;};
  },[task.id,visibility,ai]);

  useEffect(()=>{
    let cancelled=false;
    let timer;
    async function probe() {
      try {
        const health=await getAgentHealth();
        if(!cancelled) setAgent({state:"online",...health});
      } catch {
        if(!cancelled) setAgent({state:"offline",paired:false,running:false,last_error:""});
      }
      if(!cancelled) timer=window.setTimeout(probe,4000);
    }
    probe();
    return ()=>{cancelled=true;window.clearTimeout(timer);};
  },[]);

  useEffect(()=>{
    if (agent.state==="online" && !agent.paired && manualToken) {
      setPendingPairToken(manualToken);
      setManualToken("");
      setAgentMessage("检测到本机 agent。请输入终端显示的配对码完成配对；令牌不会显示或保存到页面。");
    }
  },[agent.state,agent.paired,manualToken]);

  useEffect(()=>{
    const id=plan?.plan?.id;
    if(!id) return undefined;
    let cancelled=false;
    let timer;
    async function tick() {
      try {
        const data=await getPlan(id);
        if(cancelled) return;
        setPlan(data);
        if(shouldPollJobs(data.jobs)) timer=window.setTimeout(tick,3000);
      } catch {
        // Keep the last known state; a manual page action can retry.
      }
    }
    tick();
    return ()=>{cancelled=true;window.clearTimeout(timer);};
  },[plan?.plan?.id]);

  const account = useMemo(
    ()=>accounts.find(item=>selected.includes(item.id)) ?? null,
    [accounts,selected],
  );
  useEffect(()=>{
    if (account && agent.state==="online" && agent.paired && precheck.status==="idle") {
      reconnect();
    }
  },[account?.id,agent.state,agent.paired,precheck.status]);

  function accountRoute(item) {
    return preview?.account_routes?.find(route=>route.account_id===item.id) ?? null;
  }

  function accountSelectBlocker(item) {
    if (item.status !== "active") return "账号未激活";
    if (!douyinVideo || item.platform !== "douyin") {
      return "暂不支持一键发布（当前仅抖音视频）";
    }
    return "";
  }

  function accountPublishBlocker(item) {
    const route=accountRoute(item);
    if (!route?.executable) return routeDetail(route) || "本机发布器不可用";
    return "";
  }

  function toggleAccount(item) {
    if (accountSelectBlocker(item)) return;
    setSelected(current=>current.includes(item.id)?[]:[item.id]);
    setPrecheck({status:"idle",diagnostics:[]});
    setPlan(null);
    setMessage("");
  }

  async function reconnect() {
    if (!account || account.platform!=="douyin") return;
    if (agent.state!=="online" || !agent.paired) {
      setPrecheck({status:"unavailable",diagnostics:[agentBlockText(agent,agent.paired)]});
      return;
    }
    setPrecheck({status:"loading",diagnostics:["正在运行 sau douyin check…"]});
    try {
      const result=await checkLocalAccount({
        platform:"douyin",
        externalAccountId:account.external_account_id,
      });
      setPrecheck(result);
    } catch (requestError) {
      setPrecheck({status:"error",diagnostics:[requestError.message]});
    }
  }

  async function connect(event) {
    event.preventDefault();
    if (!externalId.trim() || !nickname.trim()) return;
    setBusy(true);setError("");setMessage("");
    try {
      const created=await createAccount({
        platform:"douyin",
        external_account_id:externalId.trim(),
        nickname:nickname.trim(),
        auth_type:"manual",
      });
      setExternalId("");setNickname("");
      await load();
      setSelected([created.id]);
      setMessage("已登记抖音账号。请选择它并完成会话预检。");
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  async function registerRunner(event) {
    event.preventDefault();
    if (!account) {
      setError("先选择一个抖音账号");
      return;
    }
    if (!pilotConfirmed) {
      setError("登记本机自动能力前，请确认已在目标账号完成真实试点");
      return;
    }
    if (agent.state==="online" && agent.paired) {
      setError("本机 agent 已配对并运行；请先在 agent 窗口按 Ctrl+C 停止并重新启动，再登记/配对新的发布器。");
      return;
    }
    setBusy(true);setError("");setMessage("");setManualToken("");setPendingPairToken("");
    try {
      const result=await registerLocalRunner({
        name:runnerName.trim() || `本机发布器-${crypto.randomUUID().slice(0,6)}`,
        capabilities:[{
          platform:"douyin",
          content_kind:"short_video",
          external_account_id:account.external_account_id,
          verified_at:new Date().toISOString(),
          evidence:"operator confirmed pilot in publish confirmation",
        }],
      });
      setRegisteredRunnerId(result.id);
      setRunnerName("");
      await load();
      if (agent.state==="online" && !agent.paired) {
        setPendingPairToken(result.token);
        setAgentMessage("发布器已登记。请输入 agent 终端显示的配对码，配对后自动启动领取循环；令牌不会显示或保存到页面。");
      } else {
        setManualToken(result.token);
        setAgentMessage(
          agent.state==="online" && agent.paired
            ? "agent 已配对另一个发布器；请先停止它后再登记。"
            : "未检测到本机 agent；可先运行 run-local-publisher.ps1 -Agent，或使用下方手动令牌手动启动 runner（本页一键仍需 agent 配对）。",
        );
      }
      await reconnect();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  async function pair() {
    if (!pendingPairToken || !pairCode.trim()) return;
    setPairing(true);setError("");setAgentMessage("");
    try {
      const result=await pairAgent({pairCode:pairCode.trim(),token:pendingPairToken});
      setControlToken(result.control_token);
      setPendingPairToken("");
      setManualToken("");
      setPairCode("");
      setAgentMessage(`已配对：${result.runner_name||"本机发布器"}，领取循环已启动。`);
      const health=await getAgentHealth();
      setAgent({state:"online",...health});
      await load();
      await reconnect();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setPairing(false);
    }
  }

  async function stopAgent() {
    if (!controlToken) {
      setError("页面已丢失配对控制令牌；请在 agent 窗口按 Ctrl+C 后重新配对");
      return;
    }
    setBusy(true);setError("");
    try {
      await unpairAgent(controlToken);
      setControlToken("");
      setAgentMessage("本机发布器已停止并解除配对。");
      setAgent({state:"online",paired:false,running:false,last_error:""});
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  async function revokeRunner(runnerId) {
    setBusy(true);setError("");
    try {
      await revokeLocalRunner(runnerId);
      if (controlToken && runnerId===registeredRunnerId) {
        await unpairAgent(controlToken).catch(()=>{});
        setControlToken("");
      }
      setRunners(current=>current.filter(runner=>runner.id!==runnerId));
      await load();
      setMessage("发布器已撤销，令牌立即失效。");
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  const missingMedia=preview?.blocked_reason ?? "";
  const route=account?accountRoute(account):null;
  const routeBlocked=account?accountPublishBlocker(account):"";
  const precheckBlocker=!account
    ? ""
    : agent.state!=="online"
      ? agentBlockText(agent,agent.paired)
      : !agent.paired
        ? agentBlockText(agent,false)
        : precheck.status==="valid"
          ? ""
          : precheck.status==="loading"
            ? "正在执行抖音会话预检…"
            : precheck.status==="idle"
              ? "请先执行抖音会话预检"
              : (precheck.diagnostics?.[0] || "抖音会话预检未通过");
  const canSubmit=Boolean(
    douyinVideo
    && account
    && route?.mode==="local_browser"
    && route?.executable
    && !routeBlocked
    && agent.state==="online"
    && agent.paired
    && precheck.status==="valid"
    && ai!==null
    && !missingMedia
    && !busy
  );

  async function submit() {
    if (!account) {setError("请选择一个抖音账号");return;}
    if (ai===null) {setError("请先按实际内容选择 AI 声明");return;}
    if (routeBlocked) {setError(routeBlocked);return;}
    if (precheckBlocker) {setError(precheckBlocker);return;}
    setBusy(true);setError("");setMessage("");setPlan(null);
    try {
      const targets=[immediateDouyinTarget(account.id,{
        visibility,
        aiDisclosure:ai===true,
      })];
      const key=await stableBundleKey({
        task:task.id,
        content:task.content,
        assets:preview?.approved_asset_ids ?? [],
        targets,
        visibility,
        ai_disclosure:ai===true,
        scheduled_at:null,
      });
      const result=await createPublishBundle(task.id,{targets},key);
      setPlan(result);
      setMessage("抖音立即发布任务已创建，等待本机发布器领取。");
      if (!result.created) setMessage("该发布意图已有计划；如需再投一条作品，请在下方明确选择‘再次发布’。");
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="space-y-5 rounded-2xl border border-cyan-400/20 bg-white/5 p-6">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <p className="text-xs uppercase tracking-[0.2em] text-cyan-300">Douyin one-click publish</p>
        <h2 className="mt-2 text-xl font-semibold">发布确认 · 抖音一键发布</h2>
        <p className="mt-1 text-sm text-slate-400">发布摘要凝练，不是正文全文。当前仅支持抖音视频；其他平台/内容类型显示为暂不支持。</p>
      </div>
      <span className="rounded-full bg-emerald-400/10 px-3 py-1 text-xs text-emerald-200">本机发布器</span>
    </div>

    {!douyinVideo&&<div className="rounded-xl border border-amber-400/40 bg-amber-400/10 p-3 text-sm text-amber-100">当前内容类型暂不支持一键发布；本页只提供抖音视频的一键发布。</div>}
    {missingMedia&&<div className="rounded-xl border border-amber-400/40 bg-amber-400/10 p-3 text-sm text-amber-100">{missingMedia}</div>}
    {error&&<div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-3 text-sm text-rose-200" role="alert">{error}</div>}

    <div className="rounded-2xl border border-white/10 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">1. 选择抖音账号</h3>
        <span className="text-xs text-slate-500">每个账号需先完成本机会话预检。</span>
      </div>
      {accounts.length===0?<p className="mt-3 text-sm text-slate-500">还没有平台账号。请先登记一个抖音账号。</p>:
        <div className="mt-3 grid gap-2 md:grid-cols-2">
          {accounts.map(item=>{
            const reason=accountSelectBlocker(item);
            return <label className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 ${reason?"cursor-not-allowed border-white/5 opacity-60":"border-white/10 hover:border-cyan-400/40"}`} key={item.id}>
              <input
                checked={selected.includes(item.id)}
                disabled={Boolean(reason)}
                onChange={()=>toggleAccount(item)}
                type="checkbox"
              />
              <span className="min-w-0">
                <span className="block text-sm font-semibold">{platformLabel(item.platform)} · {item.nickname}</span>
                <span className="block break-all text-xs text-slate-500">ID {item.external_account_id} · {item.status} · {item.auth_type}</span>
                <span className={`mt-1 inline-block rounded-full px-2 py-0.5 text-xs ${accountRoute(item)?.mode==="local_browser"&&accountRoute(item)?.executable?"bg-emerald-400/10 text-emerald-300":"bg-slate-800 text-slate-400"}`}>{routeLabelText(accountRoute(item))}</span>
                {reason&&<span className="mt-1 block text-xs text-amber-200">{reason}</span>}
              </span>
            </label>;
          })}
        </div>}
    </div>

    <div className="rounded-2xl border border-white/10 p-4">
      <h3 className="font-semibold">连接抖音账号</h3>
      <p className="mt-1 text-xs text-slate-500">这里只登记账号外部 ID；登录、扫码和验证码必须在本机官方页面完成。</p>
      <form className="mt-3 grid gap-2 md:grid-cols-3" onSubmit={connect}>
        <input className="rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" onChange={event=>setExternalId(event.target.value)} placeholder="抖音官方账号 ID" required value={externalId}/>
        <input className="rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" onChange={event=>setNickname(event.target.value)} placeholder="账号昵称" required value={nickname}/>
        <button className="rounded-lg bg-cyan-400 px-4 py-2 text-sm font-semibold text-slate-950 disabled:opacity-40" disabled={busy} type="submit">登记抖音账号</button>
      </form>
    </div>

    <div className="rounded-2xl border border-white/10 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">2. 本机发布器连接</h3>
        <span className={`rounded-full px-2 py-0.5 text-xs ${agent.state==="online"&&agent.paired?"bg-emerald-400/10 text-emerald-300":"bg-amber-400/10 text-amber-200"}`}>
          {agent.state!=="online"?"agent 未运行":agent.paired?"已配对并运行":"agent 已启动，未配对"}
        </span>
      </div>
      {agentMessage&&<p className="mt-2 text-xs text-cyan-200">{agentMessage}</p>}
      {agent.state!=="online"&&<div className="mt-2 rounded-lg bg-amber-400/10 p-2 text-xs text-amber-100">
        在桌面终端运行：
        <code className="mx-1 break-all">powershell -NoProfile -ExecutionPolicy Bypass -File ..\scripts\run-local-publisher.ps1 -Agent</code>
        然后保持窗口打开；终端会显示一次性配对码。
      </div>}
      {agent.last_error&&<p className="mt-2 text-xs text-rose-200">{agent.last_error}</p>}

      <div className="mt-3 flex flex-wrap gap-2">
        <button className="rounded-lg border border-white/15 px-3 py-1.5 text-xs text-slate-300 disabled:opacity-40" disabled={busy} onClick={async()=>{try{const health=await getAgentHealth();setAgent({state:"online",...health});}catch{setAgent({state:"offline",paired:false,running:false});}}} type="button">重新检测 agent</button>
        {agent.state==="online"&&agent.paired&&controlToken&&<button className="rounded-lg border border-rose-400/40 px-3 py-1.5 text-xs text-rose-300 disabled:opacity-40" disabled={busy} onClick={stopAgent} type="button">停止本机发布器</button>}
      </div>

      <form className="mt-3 space-y-2" onSubmit={registerRunner}>
        <div className="flex flex-wrap gap-2">
          <input className="min-w-48 flex-1 rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" onChange={event=>setRunnerName(event.target.value)} placeholder="发布器名称（可选）" value={runnerName}/>
          <button className="rounded-lg border border-cyan-400/50 px-4 py-2 text-sm text-cyan-300 disabled:opacity-40" disabled={busy||!account||!pilotConfirmed} type="submit">用已选抖音账号登记发布器</button>
        </div>
        <label className="flex items-start gap-2 text-xs text-slate-400">
          <input checked={pilotConfirmed} onChange={event=>setPilotConfirmed(event.target.checked)} type="checkbox"/>
          我已在当前抖音账号完成真实试点（登录检查、素材上传、草稿预览、实际提交、原作品查询）。
        </label>
      </form>

      {pendingPairToken&&<form className="mt-3 flex flex-wrap items-end gap-2 rounded-xl border border-emerald-400/30 bg-emerald-400/10 p-3" onSubmit={event=>{event.preventDefault();pair();}}>
        <label className="text-xs text-emerald-100">配对码（agent 终端显示）
          <input className="mt-1 block rounded-lg border border-white/10 bg-slate-950/70 p-2 text-sm" onChange={event=>setPairCode(event.target.value)} placeholder="6 位配对码" value={pairCode}/>
        </label>
        <button className="rounded-lg bg-emerald-400 px-4 py-2 text-sm font-semibold text-emerald-950 disabled:opacity-40" disabled={pairing||!pairCode.trim()} type="submit">{pairing?"正在配对…":"确认配对并启动"}</button>
        <p className="w-full text-xs text-emerald-100">令牌只在内存中交给本机 agent；配对后立即从页面清除，不写入 URL、日志或长期存储。</p>
      </form>}

      {manualToken&&<div className="mt-3 rounded-xl border border-amber-400/30 bg-amber-400/10 p-3">
        <p className="text-xs text-amber-100">手动兼容路径：令牌只显示一次。设置 APP_LOCAL_RUNNER_TOKEN 后运行 run-local-publisher.ps1 -Loop。本页一键提交仍要求 agent 配对和会话预检。</p>
        <pre className="mt-1 break-all whitespace-pre-wrap text-xs text-amber-200">{manualToken}</pre>
      </div>}

      {runners.length===0?<p className="mt-3 text-sm text-slate-500">还没有在线发布器。先启动 agent 并完成配对。</p>:
        <div className="mt-3 space-y-2">
          {runners.map(runner=><div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 p-3" key={runner.id}>
            <div>
              <p className="text-sm font-semibold">{runner.name}</p>
              <p className="text-xs text-slate-500">{runner.online?"在线":"离线"} · 已登记 {runner.capabilities?.length??0} 个账号/内容类型 · {runner.status}</p>
            </div>
            {runner.status==="active"&&<button className="rounded-lg border border-rose-400/40 px-3 py-1 text-xs text-rose-300 disabled:opacity-40" disabled={busy} onClick={()=>revokeRunner(runner.id)} type="button">撤销</button>}
          </div>)}
        </div>}
    </div>

    <div className="rounded-2xl border border-white/10 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">3. 抖音会话预检</h3>
        <button className="rounded-lg border border-cyan-400/50 px-3 py-1 text-xs text-cyan-300 disabled:opacity-40" disabled={!account||agent.state!=="online"||!agent.paired||precheck.status==="loading"} onClick={reconnect} type="button">重新预检</button>
      </div>
      {!account?<p className="mt-2 text-sm text-slate-500">选择抖音账号后执行 sau douyin check。</p>:
        <div className="mt-2 space-y-1 text-xs">
          <p className={precheck.status==="valid"?"text-emerald-300":precheck.status==="loading"?"text-cyan-200":"text-amber-200"}>
            状态：{precheck.status==="valid"?"会话有效":precheck.status==="loading"?"检查中":precheck.status==="idle"?"尚未检查":precheck.status==="unavailable"?"agent 不可用":"检查未通过"}
          </p>
          {precheck.account_alias&&<p className="text-slate-400">上游别名：{precheck.account_alias} · 会话文件：{precheck.session_file_exists?"存在":"不存在"}</p>}
          {precheck.session_file&&<p className="break-all text-slate-500">{precheck.session_file}</p>}
          {(precheck.diagnostics||[]).map(item=><p className="text-slate-300" key={item}>· {item}</p>)}
          {precheck.output_tail&&<pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950/70 p-2 text-[11px] text-slate-400">{precheck.output_tail}</pre>}
          {agent.state!=="online"&&<p className="text-amber-200">{agentBlockText(agent,agent.paired)}</p>}
        </div>}
    </div>

    <div className="rounded-2xl border border-white/10 p-4">
      <h3 className="font-semibold">4. 摘要与发布设置</h3>
      {account?<div className="mt-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="font-semibold">抖音 · 最终发布方式</p>
          <span className={`rounded-full px-2 py-0.5 text-xs ${route?.mode==="local_browser"&&route?.executable?"bg-emerald-400/10 text-emerald-300":"bg-slate-800 text-slate-400"}`}>{routeLabelText(route)}</span>
        </div>
        {routeDetail(route)&&<p className="mt-1 rounded-lg bg-slate-950/60 p-2 text-xs text-amber-200">{routeDetail(route)}</p>}
        <p className="mt-2 text-sm font-semibold text-slate-100">{preview?.targets?.find(item=>item.platform==="douyin")?.payload?.title}</p>
        <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-slate-300">{preview?.targets?.find(item=>item.platform==="douyin")?.payload?.body}</p>
        <p className="mt-2 text-xs text-slate-500">平台限制：标题与摘要会按抖音长度裁剪；完整正文仍保留在任务中。</p>
      </div>:<p className="mt-2 text-sm text-slate-500">选择抖音账号后显示摘要。</p>}

      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <label className="text-sm text-slate-300">可见性
          <select className="mt-1 w-full rounded-lg border border-white/10 bg-slate-950/70 p-2" onChange={event=>setVisibility(event.target.value)} value={visibility}>
            {["public","unlisted","private"].map(value=><option key={value}>{value}</option>)}
          </select>
        </label>
        <label className="text-sm text-slate-300">AI 声明（必选）
          <select className="mt-1 w-full rounded-lg border border-white/10 bg-slate-950/70 p-2" onChange={event=>setAI(event.target.value===""?null:event.target.value==="true")} value={ai===null?"":String(ai)}>
            {AI_OPTIONS.map(option=><option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
          <span className="mt-1 block text-xs text-slate-500">不会为了自动发布清除真实声明；抖音视频通过上游 --declaration 提交。</span>
        </label>
        <div className="rounded-lg border border-emerald-400/20 bg-emerald-400/5 p-3 text-sm text-emerald-100">
          <p className="font-semibold">发布方式：立即发布</p>
          <p className="mt-1 text-xs text-slate-400">抖音一键发布不支持排期；确认后由本机发布器立即提交。需要改时间请取消后重新创建计划。</p>
        </div>
      </div>

      {precheckBlocker&&account&&<p className="mt-3 rounded-lg bg-amber-400/10 p-2 text-xs text-amber-100">{precheckBlocker}</p>}
      {routeBlocked&&<p className="mt-3 rounded-lg bg-amber-400/10 p-2 text-xs text-amber-100">{routeBlocked}</p>}
      <button className="mt-3 w-full rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950 disabled:opacity-40" disabled={!canSubmit} onClick={submit} type="button">
        {busy?"正在准备…":"确认并一键发布到抖音"}
      </button>
      {message&&<p className="mt-2 text-sm text-emerald-200" role="status">{message}</p>}
      {plan&&<div className="mt-3 space-y-2 rounded-xl bg-slate-950/70 p-3 text-sm">
        <p className="font-mono text-xs text-slate-400">计划 {plan.plan.id} · {planStatusLabel(plan.plan,plan.jobs)}</p>
        {plan.jobs.map(job=>{
          const reason=routeDecisionFor(plan.plan,job)?.fallback_reason;
          return <p className="text-xs text-slate-300" key={job.id}>
            抖音 · {MODE_TEXT[job.mode]??job.mode} · {jobStatusLabel(job)}
            {job.attempt_count>0?` · 尝试 ${job.attempt_count} 次`:""}
            {reason?` · 回退原因：${reason}`:""}
            {job.blocked_reason?` · ${job.blocked_reason}`:""}
            {jobErrorText(job)?` · ${jobErrorText(job)}`:""}
            {job.external_post_id?` · 作品 ID ${job.external_post_id}`:""}
          </p>;
        })}
        {plan.jobs.length===1&&["CANCELLED","PUBLISHED"].includes(plan.jobs[0].status)&&<button className="rounded-lg border border-amber-400/50 px-3 py-1.5 text-amber-200 disabled:opacity-40" disabled={busy} onClick={async()=>{
          if(!window.confirm("再次向抖音发布此内容？这会创建新的计划并可能产生第二条作品。请先核对原作品。"))return;
          setBusy(true);
          try{const next=await repeatPlan(plan.plan.id);setPlan(next);setMessage("新的抖音发布计划已创建，请查看 Job 状态。");setError("");}
          catch(requestError){setError(requestError.message);}
          finally{setBusy(false);}
        }} type="button">再次发布</button>}
        {onOpenPlans&&<button className="rounded-lg border border-cyan-400/50 px-3 py-1.5 text-cyan-300" onClick={onOpenPlans} type="button">去发布计划核查状态</button>}
      </div>}
    </div>
  </section>;
}
