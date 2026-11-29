import {STATE_CLASS, STATE_LABEL, statusLabel} from "../api/workflowDisplay.js";

function NodeBadge({node}) {
  const text = node.statusLabel ?? STATE_LABEL[node.state] ?? node.state;
  const tone = STATE_CLASS[node.state] ?? STATE_CLASS.pending;
  return <span className={`rounded-full px-2 py-0.5 text-[11px] ${tone}`}>{text}</span>;
}

function NodeButton({node, selected, current, onSelect}) {
  return <button
    aria-current={current ? "step" : undefined}
    aria-pressed={selected}
    className={`group w-full rounded-xl border p-3 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300 disabled:cursor-not-allowed disabled:opacity-55 ${selected ? "border-cyan-400/60 bg-cyan-400/10" : current ? "border-white/20 bg-white/[0.04]" : "border-white/10 hover:border-white/25"}`}
    disabled={node.disabled}
    onClick={() => onSelect(node.key)}
    title={node.disabledReason || node.progressText || ""}
    type="button"
  >
    <span className="flex items-center justify-between gap-2">
      <span className="flex min-w-0 items-center gap-2">
        <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] ${selected ? "bg-cyan-400 text-slate-950" : "bg-slate-800 text-slate-300"}`}>{node.index}</span>
        <span className="truncate text-sm font-medium text-slate-100">{node.label}</span>
      </span>
      <NodeBadge node={node}/>
    </span>
    <span className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-slate-500">
      <span className="truncate">{node.progressText || node.disabledReason || ""}</span>
      {current && <span className="shrink-0 text-cyan-300">当前</span>}
    </span>
  </button>;
}

export default function TaskWorkspaceShell({
  task,
  workflow,
  nodes,
  selectedKey,
  onSelect,
  currentKey,
  canOperate,
  children,
}) {
  const selectedNode = nodes.find(node => node.key === selectedKey) ?? nodes[0];
  const currentStatus = workflow?.status ?? task?.status;
  return <section className="space-y-4">
    <header className="rounded-2xl border border-white/10 bg-white/5 p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-[0.2em] text-cyan-300">任务工作台</p>
          <p className="mt-1 break-all font-mono text-xs text-slate-500">{task?.id}</p>
          <h1 className="mt-2 break-words text-xl font-semibold sm:text-2xl">{task?.topic || "未命名任务"}</h1>
          <p className="mt-1 text-xs text-slate-500">
            {task?.content_kind === "short_video" ? "短视频五阶段审核" : task?.content_kind === "image_post" ? "图文任务" : "文章任务"}
            {workflow?.state_version ? ` · 版本 ${workflow.state_version}` : ""}
          </p>
        </div>
        <div className="text-right">
          <p className="rounded-full bg-cyan-400/10 px-3 py-1 text-sm text-cyan-200">{statusLabel(currentStatus)}</p>
          <p className="mt-2 text-xs text-slate-500">{canOperate ? "可操作" : "暂不可操作"}</p>
        </div>
      </div>
      <p aria-live="polite" className="mt-4 rounded-xl bg-slate-950/60 px-3 py-2 text-xs text-slate-400">
        当前查看：<strong className="text-slate-200">{selectedNode?.label}</strong>
        {selectedNode && selectedNode.key !== currentKey && selectedNode.key !== "publish"
          ? ` · 历史节点只读；操作请回到当前阶段「${nodes.find(node => node.key === currentKey)?.label ?? currentKey}」`
          : selectedNode?.key === "publish" ? " · 发布操作在右侧内容区完成" : ""}
      </p>
    </header>

    <div className="grid min-w-0 gap-4 lg:grid-cols-[250px_minmax(0,1fr)] lg:items-start">
      <aside className="hidden lg:block">
        <nav aria-label="任务工作节点" className="sticky top-6 space-y-2 rounded-2xl border border-white/10 bg-slate-950/50 p-3">
          <p className="px-1 pb-1 text-[11px] uppercase tracking-[0.18em] text-slate-500">工作节点</p>
          {nodes.map(node => <NodeButton
            current={node.key === currentKey}
            key={node.key}
            node={node}
            onSelect={onSelect}
            selected={node.key === selectedKey}
          />)}
        </nav>
      </aside>

      <div className="min-w-0 space-y-4">
        <div className="rounded-2xl border border-white/10 bg-slate-950/50 p-3 lg:hidden">
          <label className="text-xs font-medium text-slate-400" htmlFor="task-node-select">工作节点</label>
          <select
            className="mt-1 w-full rounded-xl border border-white/10 bg-slate-950/80 p-2.5 text-sm text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300"
            id="task-node-select"
            onChange={event => onSelect(event.target.value)}
            value={selectedKey}
          >
            {nodes.map(node => <option disabled={node.disabled} key={node.key} value={node.key}>
              {node.index}. {node.label} · {node.statusLabel ?? STATE_LABEL[node.state] ?? node.state}
            </option>)}
          </select>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-400">
            <NodeBadge node={selectedNode}/>
            <span>{selectedNode?.progressText || selectedNode?.disabledReason || ""}</span>
          </div>
        </div>
        {children}
      </div>
    </div>
  </section>;
}
