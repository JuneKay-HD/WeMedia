export const STATE_LABEL = {
  pending: "未开始",
  generating: "处理中",
  waiting: "等待审核",
  ready: "待审核",
  approved: "已通过",
  rejected: "已驳回",
  blocked: "受阻",
  publishable: "可发布",
};

export const STATE_CLASS = {
  pending: "bg-slate-800 text-slate-400",
  generating: "bg-cyan-400/10 text-cyan-300",
  waiting: "bg-amber-400/10 text-amber-200",
  ready: "bg-amber-400/10 text-amber-200",
  approved: "bg-emerald-400/10 text-emerald-300",
  rejected: "bg-rose-400/10 text-rose-300",
  blocked: "bg-rose-400/10 text-rose-300",
  publishable: "bg-emerald-400/10 text-emerald-300",
};

export const STATUS_LABEL = {
  PENDING: "等待执行",
  PLANNING: "内容规划",
  RETRIEVING: "知识检索",
  WRITING: "文本生成",
  WAITING_FOR_TEXT_REVIEW: "等待文案与分镜审核",
  TEXT_REVISING: "文案修改中",
  AUDIO_QUEUED: "音视频任务已排队",
  GENERATING_AUDIO: "正在生成配音",
  GENERATING_FIRST_FRAMES: "正在逐镜头生成首帧",
  WAITING_FOR_SHOT_REVIEW: "等待镜头首帧审核",
  GENERATING_VIDEO: "正在生成视频画面",
  WAITING_FOR_VIDEO_REVIEW: "等待视频画面审核",
  WAITING_FOR_AUDIO_REVIEW: "等待配音审核",
  GENERATING_FINAL: "正在合成最终成片",
  WAITING_FOR_FINAL_REVIEW: "等待成品确认",
  WAITING_FOR_MEDIA_REVIEW: "等待成片审核",
  READY_TO_PUBLISH: "成品已确认，可发布",
  PUBLISHED: "已发布",
  FAILED: "执行失败",
  WAITING_FOR_ASSETS: "等待图片素材",
  MEDIA_REVISION_REQUIRED: "视频需要修改",
};

export function statusLabel(status) {
  return STATUS_LABEL[status] ?? status ?? "未知状态";
}

export function isPublishReady(task, workflow) {
  return task?.status === "READY_TO_PUBLISH" || workflow?.status === "READY_TO_PUBLISH";
}

export function publishNode(task, workflow, index) {
  const ready = isPublishReady(task, workflow);
  return {
    key: "publish",
    label: "发布确认",
    index,
    state: ready ? "publishable" : "pending",
    statusLabel: ready ? "可发布" : "未就绪",
    progressText: "抖音一键发布",
    disabled: !ready,
    disabledReason: ready ? "" : "完成并确认最终成品后才能发布",
  };
}

export function workflowNodes(workflow, task) {
  const stages = (workflow?.stages ?? []).map(stage => ({
    key: stage.key,
    label: stage.label,
    index: stage.index,
    state: stage.state,
    progressText:
      stage.key === "shots"
        ? `首帧 ${stage.progress?.approved ?? 0}/${stage.progress?.total ?? 0} 已通过`
        : "",
    disabled: false,
  }));
  return [...stages, publishNode(task, workflow, stages.length + 1)];
}

function contentNodeState(task, kind) {
  if (!task) return "pending";
  if (task.status === "FAILED") return "blocked";
  if (kind === "text") {
    if (["READY_TO_PUBLISH", "PUBLISHED"].includes(task.status)) return "approved";
    if (task.status === "TEXT_REVISING") return "generating";
    if (["WAITING_FOR_TEXT_REVIEW", "WAITING_FOR_REVIEW"].includes(task.status)) return "waiting";
    return task.status === "PENDING" ? "pending" : "generating";
  }
  if (task.status === "MEDIA_REVISION_REQUIRED") return "rejected";
  if (task.status === "WAITING_FOR_ASSETS") return "waiting";
  if (["READY_TO_PUBLISH", "PUBLISHED"].includes(task.status)) return "approved";
  if (task.audio_asset || task.video_asset) return "approved";
  return "pending";
}

export function contentNodes(task) {
  const nodes = [{
    key: "text",
    label: "文案与审核",
    index: 1,
    state: contentNodeState(task, "text"),
    progressText: task?.content?.summary ? "文案已生成" : "等待生成",
    disabled: false,
  }];
  if (task?.content_kind !== "article") {
    nodes.push({
      key: "media",
      label: task?.content_kind === "image_post" ? "图片素材" : "音视频产物",
      index: nodes.length + 1,
      state: contentNodeState(task, "media"),
      progressText: task?.audio_asset || task?.video_asset ? "素材已生成" : "等待生成",
      disabled: false,
    });
  }
  nodes.push(publishNode(task, null, nodes.length + 1));
  return nodes;
}

export function contentCurrentKey(task) {
  if (!task) return "text";
  if (isPublishReady(task, null)) return "publish";
  if (
    task.content_kind !== "article"
    && ["WAITING_FOR_ASSETS", "MEDIA_REVISION_REQUIRED", "WAITING_FOR_MEDIA_REVIEW", "AUDIO_QUEUED", "GENERATING_AUDIO"].includes(task.status)
  ) {
    return "media";
  }
  return "text";
}

export function selectionAfterRefresh(selectedKey, currentKey, followCurrent) {
  return followCurrent ? currentKey : selectedKey;
}

export function currentStageHint(nodes, currentKey) {
  const node = nodes.find(item => item.key === currentKey);
  return node ? `当前阶段：${node.label}（${node.statusLabel ?? STATE_LABEL[node.state] ?? node.state}）` : "";
}
