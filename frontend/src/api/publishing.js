import { request } from "./content.js";

export function getCapabilities() {
  return request("/publishing/platforms/capabilities");
}

export function getAccounts() {
  return request("/publishing/platform-accounts");
}

export function createAccount(payload) {
  return request("/publishing/platform-accounts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getVariants(taskId) {
  return request(`/publishing/tasks/${taskId}/variants`);
}

export function createVariant(taskId, payload) {
  return request(`/publishing/tasks/${taskId}/variants`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function approveVariant(variantId, payload) {
  return request(`/publishing/variants/${variantId}/approvals`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getPublishPreview(taskId, {visibility, aiDisclosure} = {}) {
  const params = new URLSearchParams();
  if (visibility) params.set("visibility", visibility);
  if (typeof aiDisclosure === "boolean") {
    params.set("ai_disclosure", String(aiDisclosure));
  }
  const query = params.toString();
  return request(`/publishing/tasks/${taskId}/publish-preview${query?`?${query}`:""}`);
}

export function ensurePublishAssets(taskId) {
  return request(`/publishing/tasks/${taskId}/publish-assets/ensure`, {
    method: "POST",
  });
}

export function createPublishBundle(taskId, payload, idempotencyKey) {
  return request(`/publishing/tasks/${taskId}/publish-bundle`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export function createPlan(payload, idempotencyKey, dryRun = false) {
  return request(`/publishing/publish-plans?dry_run=${dryRun}`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export function getPlan(planId) {
  return request(`/publishing/publish-plans/${planId}`);
}

export function deletePlan(planId) {
  return request(`/publishing/publish-plans/${planId}`, {method: "DELETE"});
}

export function repeatPlan(planId) {
  return request(`/publishing/publish-plans/${planId}/repeat`, {method: "POST"});
}

export function cancelJob(jobId) {
  return request(`/publishing/publish-jobs/${jobId}/cancel`, { method: "POST" });
}

export function retryJob(jobId) {
  return request(`/publishing/publish-jobs/${jobId}/retry`, { method: "POST" });
}

export function getLocalRunners() {
  return request("/publishing/local-runners");
}

export function registerLocalRunner(payload) {
  return request("/publishing/local-runners", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function revokeLocalRunner(runnerId) {
  return request(`/publishing/local-runners/${runnerId}/revoke`, {
    method: "POST",
  });
}

export function fallbackJobToAssisted(jobId) {
  return request(`/publishing/publish-jobs/${jobId}/fallback-to-assisted`, {
    method: "POST",
  });
}

export function manualReportJob(jobId, payload) {
  return request(`/publishing/publish-jobs/${jobId}/manual-report`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
