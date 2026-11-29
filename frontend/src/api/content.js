import {request, API_BASE_URL} from "./client.js";
export {request,getToken,setToken} from "./client.js";
export function login(email, password) {
  return request("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function fetchMe() {
  return request("/auth/me");
}

export function logout() {
  return request("/auth/logout", { method: "POST" });
}

export function createTask(payload) {
  return request("/tasks", { method: "POST", body: JSON.stringify(payload) });
}

export function getTask(taskId, signal) {
  return request(`/tasks/${taskId}`, {signal});
}

export function reviewTask(taskId, decision, comment = "") {
  return request(`/tasks/${taskId}/review`, {
    method: "POST",
    body: JSON.stringify({ decision, comment }),
  });
}

export function updateTaskContent(taskId, content) {
  return request(`/tasks/${taskId}/content`, {
    method: "PUT",
    body: JSON.stringify(content),
  });
}

export function completeTaskRevision(taskId, comment = "人工修改完成") {
  return request(`/tasks/${taskId}/revision/complete`, {
    method: "POST",
    body: JSON.stringify({ comment }),
  });
}

export function retryTaskMedia(taskId) {
  return request(`/tasks/${taskId}/media/retry`, { method: "POST" });
}

export function getTaskWorkflow(taskId, signal) {
  return request(`/tasks/${taskId}/workflow`, { signal });
}

export function submitWorkflowReview(taskId, payload) {
  return request(`/tasks/${taskId}/workflow/reviews`, {
    method: "POST",
    body: payload,
  });
}

export function nextWorkflowStage(taskId, payload) {
  return request(`/tasks/${taskId}/workflow/next`, {
    method: "POST",
    body: payload,
  });
}

export function previousWorkflowStage(taskId, payload) {
  return request(`/tasks/${taskId}/workflow/previous`, {
    method: "POST",
    body: payload,
  });
}

export function retryWorkflowStage(taskId, payload) {
  return request(`/tasks/${taskId}/workflow/retry`, {
    method: "POST",
    body: payload,
  });
}

export function getTaskKnowledge(taskId, signal, revision) {
  const query = revision ? `?revision=${revision}` : "";
  return request(`/knowledge/tasks/${taskId}${query}`, { signal });
}

export function listTaskKnowledge(limit = 50, signal) {
  return request(`/knowledge/tasks?limit=${limit}`, { signal });
}

async function mediaToken(taskId, kind, signal, shotId) {
  const body = shotId ? { kind, shot_id: shotId } : { kind };
  const { token } = await request(`/tasks/${taskId}/media-token`, {
    method: "POST",
    body,
    signal,
  });
  return token;
}

export async function artifactUrl(taskId, kind, signal) {
  const token = await mediaToken(taskId, kind, signal);
  return `${API_BASE_URL}/tasks/${taskId}/${kind}?media_token=${encodeURIComponent(token)}`;
}

export async function shotArtifactUrl(taskId, kind, shotId, signal) {
  const token = await mediaToken(taskId, kind, signal, shotId);
  const suffix = kind === "shot_image" ? "image" : "clip";
  return `${API_BASE_URL}/tasks/${taskId}/shots/${encodeURIComponent(shotId)}/${suffix}?media_token=${encodeURIComponent(token)}`;
}

export async function silentPreviewUrl(taskId, signal) {
  const token = await mediaToken(taskId, "shots_preview", signal);
  return `${API_BASE_URL}/tasks/${taskId}/shots/preview?media_token=${encodeURIComponent(token)}`;
}
