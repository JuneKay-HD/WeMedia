import {API_BASE_URL} from "./client.js";

export const AGENT_BASE_URL =
  import.meta.env?.VITE_LOCAL_AGENT_URL ?? "http://127.0.0.1:8765";

async function agentRequest(path, {method = "GET", body, headers = {}, timeout = 5000} = {}) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(`${AGENT_BASE_URL}${path}`, {
      method,
      headers: body ? {"Content-Type": "application/json", ...headers} : headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.detail || payload.error || `本机发布器请求失败：${response.status}`);
    }
    return payload;
  } finally {
    window.clearTimeout(timer);
  }
}

export function getAgentHealth() {
  return agentRequest("/health", {timeout: 2500});
}

export function getAgentStatus() {
  return agentRequest("/status", {timeout: 2500});
}

export function pairAgent({pairCode, token}) {
  return agentRequest("/pair", {
    method: "POST",
    body: {pair_code: pairCode, token, api_base_url: API_BASE_URL},
    timeout: 15000,
  });
}

export function unpairAgent(controlToken) {
  return agentRequest("/unpair", {
    method: "POST",
    headers: {"X-Agent-Control": controlToken},
    timeout: 10000,
  });
}

export function checkLocalAccount({platform, externalAccountId}) {
  return agentRequest("/check", {
    method: "POST",
    body: {platform, external_account_id: externalAccountId},
    timeout: 130000,
  });
}
