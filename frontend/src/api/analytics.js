import {request} from "./client.js";
export async function previewImport(file) {
  const body = new FormData();
  body.append("file", file);
  return request('/analytics/imports/preview',{method:'POST',body});
}

export const confirmImport = (batchId) =>
  request(`/analytics/imports/${batchId}/confirm`, { method: "POST" });
export const revertImport = (batchId) =>
  request(`/analytics/imports/${batchId}/revert`, { method: "POST" });
export const fetchOverview = () => request("/analytics/overview");
export const fetchAudiences = () => request("/analytics/audiences");
export const fetchReports = () => request("/insights/reports");
export const generateReport = () => request("/insights/reports", { method: "POST" });
export const submitInsightFeedback = (reportId, suggestionId, decision, modifiedText) =>
  request(`/insights/reports/${reportId}/suggestions/${suggestionId}/feedback`, {
    method: "POST",
    body: JSON.stringify({ decision, modified_text: modifiedText || null }),
  });
export const fetchPreferences = () => request("/insights/preferences");
export const savePreference = (key, value) =>
  request(`/insights/preferences/${encodeURIComponent(key)}`, {
    method: "PUT",
    body: JSON.stringify({ value }),
  });
