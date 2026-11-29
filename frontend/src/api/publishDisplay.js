export const MODE_TEXT = {
  assisted: "手工交接（历史）",
  local_browser: "本机一键",
  server: "官方 API",
  mock: "历史模拟（不可执行）",
};

const STATUS_TEXT = {
  DRAFT: "草稿",
  APPROVED: "已批准",
  SCHEDULED: "已排期",
  QUEUED: "已排队",
  VALIDATING: "校验中",
  SUBMITTING: "提交中",
  SUBMITTED: "平台已受理",
  PROCESSING: "平台处理中",
  PUBLISHED: "平台已核验",
  RECONCILING: "结果待核查",
  AUTH_REQUIRED: "需要重新登录",
  NEEDS_MANUAL_ACTION: "等待人工发布并回填",
  MANUAL_REPORTED: "已回填人工发布",
  BLOCKED: "受阻",
  FAILED: "失败",
  RETRY_WAIT: "等待重试",
  CANCELLED: "已取消",
  REJECTED: "平台拒绝",
};

export const ACTIVE_JOB_STATUSES = new Set([
  "VALIDATING",
  "UPLOADING",
  "SUBMITTING",
  "SUBMITTED",
  "PROCESSING",
]);

export const QUEUED_JOB_STATUSES = new Set([
  "APPROVED",
  "SCHEDULED",
  "QUEUED",
  "RETRY_WAIT",
]);

export const HUMAN_JOB_STATUSES = new Set([
  "AUTH_REQUIRED",
  "NEEDS_MANUAL_ACTION",
  "BLOCKED",
  "RECONCILING",
]);

export function shouldPollJobs(jobs) {
  return (jobs || []).some(
    job => ACTIVE_JOB_STATUSES.has(job.status) || QUEUED_JOB_STATUSES.has(job.status),
  );
}

export function planStatusLabel(plan, jobs) {
  let statuses = [];
  if (Array.isArray(jobs) && jobs.length) {
    statuses = jobs.map(job => job.status);
  } else {
    const counts = plan?.summary?.by_status || {};
    statuses = Object.entries(counts).flatMap(([status, count]) =>
      Array.from({length:Number(count) || 0}, () => status),
    );
  }
  if (!statuses.length) return "已创建";
  if (statuses.some(status => ACTIVE_JOB_STATUSES.has(status))) return "执行中";
  if (statuses.some(status => QUEUED_JOB_STATUSES.has(status))) return "等待执行";
  if (statuses.some(status => HUMAN_JOB_STATUSES.has(status))) return "等待人工处理";
  return "全部结束";
}

export function routeLabel(route) {
  if (!route) return "未解析";
  if (route.mode === "assisted" && route.fallback_reason) {
    return "手工交接（已回退）";
  }
  if (!route.executable) {
    if (route.fallback_reason) return "手工交接（已回退）";
    return route.mode === "local_browser" ? "本机一键不可用" : "不可发布";
  }
  if (route.mode === "local_browser") {
    const base = route.runner_name ? `本机一键 · ${route.runner_name}` : "本机一键";
    return route.runner_online === false ? `${base}（等待上线）` : base;
  }
  return MODE_TEXT[route.mode] ?? route.mode;
}

export function routeDetail(route) {
  if (!route) return "";
  if (route.fallback_reason) return route.fallback_reason;
  if (route.mode === "local_browser" && route.runner_online === false) {
    return "本机发布器已登记但当前离线；任务会排队等待其上线，不会改走自动提交。";
  }
  return route.reason || "";
}

const FINISHED_JOB_STATUSES = new Set([
  "PUBLISHED",
  "SIMULATED",
  "CANCELLED",
  "MANUAL_REPORTED",
  "FAILED",
  "REJECTED",
]);

export const HANDED_OFF_JOB_STATUSES = new Set([
  "SUBMITTING",
  "SUBMITTED",
  "PROCESSING",
]);

export function canCancelJob(job) {
  if (!job) return false;
  return (
    !FINISHED_JOB_STATUSES.has(job.status)
    && !HANDED_OFF_JOB_STATUSES.has(job.status)
  );
}

export const ERROR_JOB_STATUSES = new Set([
  "BLOCKED",
  "FAILED",
  "AUTH_REQUIRED",
  "RECONCILING",
  "NEEDS_MANUAL_ACTION",
  "RETRY_WAIT",
]);

export function jobErrorText(job) {
  if (!job || !ERROR_JOB_STATUSES.has(job.status)) return "";
  return job.blocked_reason || job.last_error || "";
}

export function jobStatusLabel(job) {
  if (job.mode === "assisted" && job.status === "QUEUED") {
    return "等待人工发布";
  }
  if (job.mode === "local_browser" && job.status === "QUEUED") {
    return "已排队，等待本机发布器领取";
  }
  return STATUS_TEXT[job.status] ?? job.status;
}

export function fallbackReasonFor(plan, job) {
  return plan?.summary?.route_decisions?.[job.account_id]?.fallback_reason ?? "";
}

export function routeDecisionFor(plan, job) {
  return plan?.summary?.route_decisions?.[job.account_id] ?? null;
}
