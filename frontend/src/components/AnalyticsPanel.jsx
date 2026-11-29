import { useCallback, useEffect, useState } from "react";

import {
  confirmImport,
  fetchAudiences,
  fetchOverview,
  fetchPreferences,
  fetchReports,
  generateReport,
  previewImport,
  revertImport,
  savePreference,
  submitInsightFeedback,
} from "../api/analytics.js";

export default function AnalyticsPanel() {
  const [overview, setOverview] = useState(null);
  const [audiences, setAudiences] = useState(null);
  const [reports, setReports] = useState([]);
  const [batch, setBatch] = useState(null);
  const [sampleRows, setSampleRows] = useState([]);
  const [preference, setPreference] = useState("");
  const [modifiedText, setModifiedText] = useState({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [nextOverview, nextAudiences, nextReports, preferences] = await Promise.all([
        fetchOverview(),
        fetchAudiences(),
        fetchReports(),
        fetchPreferences(),
      ]);
      setOverview(nextOverview);
      setAudiences(nextAudiences);
      setReports(nextReports);
      setPreference(preferences.editorial_direction?.text ?? "");
      setError("");
    } catch (requestError) {
      setError(requestError.message);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  async function run(action, success) {
    setError("");
    setMessage("");
    try {
      await action();
      if (success) setMessage(success);
      await refresh();
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function handleFile(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setError("");
    try {
      const result = await previewImport(file);
      setBatch(result.batch);
      setSampleRows(result.sample_rows);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  return (
    <section className="mx-auto mt-12 max-w-6xl space-y-5 border-t border-white/10 pt-8">
      <div>
        <p className="text-sm font-semibold uppercase tracking-[0.2em] text-cyan-300">Analytics</p>
        <h2 className="mt-2 text-2xl font-bold">数据回收与下一轮建议</h2>
      </div>
      {error && <p className="rounded-xl bg-rose-400/10 p-3 text-rose-200">{error}</p>}
      {message && <p className="rounded-xl bg-emerald-400/10 p-3 text-emerald-200">{message}</p>}

      <div className="grid gap-5 md:grid-cols-2">
        <div className="rounded-2xl border border-white/10 bg-white/5 p-5">
          <h3 className="font-semibold">CSV 指标导入</h3>
          <p className="mt-2 text-sm leading-6 text-slate-400">
            必需列：account_external_id、external_post_id、metric、window、observed_at、value。
            空值保留为“不可用”，不会被当作 0。
          </p>
          <input className="mt-4 block w-full text-sm" type="file" accept=".csv,text/csv" onChange={handleFile} />
          {batch && (
            <div className="mt-4 space-y-3 text-sm">
              <p>批次 {batch.id.slice(0, 8)} · {batch.row_count} 行 · {batch.status}</p>
              {batch.warnings?.map((warning) => <p className="text-amber-200" key={warning}>{warning}</p>)}
              {sampleRows.length > 0 && (
                <pre className="max-h-48 overflow-auto rounded-lg bg-black/30 p-3 text-xs">
                  {JSON.stringify(sampleRows, null, 2)}
                </pre>
              )}
              <div className="flex gap-2">
                <button className="rounded-lg bg-cyan-500 px-3 py-2 text-slate-950" type="button"
                  onClick={() => run(() => confirmImport(batch.id), "导入已确认")}>确认导入</button>
                <button className="rounded-lg border border-white/20 px-3 py-2" type="button"
                  onClick={() => run(() => revertImport(batch.id), "批次已回滚")}>回滚</button>
              </div>
            </div>
          )}
        </div>

        <div className="rounded-2xl border border-white/10 bg-white/5 p-5">
          <h3 className="font-semibold">最新快照概览</h3>
          <p className="mt-2 text-xs text-slate-400">{overview?.note}</p>
          <div className="mt-4 grid grid-cols-2 gap-3 text-sm">
            {(overview?.groups??[]).map((group,index) => (
              <div className="rounded-lg bg-black/20 p-3" key={index}>
                <span className="text-slate-400">{group.platform??'未知平台'} / {group.content_kind??'未知类型'} / {group.metric} / {group.definition_version} / {group.window} / {group.unit} / {group.value_kind}</span>
                <strong className="mt-1 block text-xl">{group.value??'不可用'}</strong>
                <p>作品 {group.sample_size} · 缺失 {group.missing_count} · {group.availability_reason}</p>
              </div>
            ))}
          </div>
          {overview && <p className="mt-3 text-sm text-slate-400">{overview.snapshot_count} 个最新快照</p>}
          {Object.entries(overview?.missing_counts ?? {}).map(([metric, count]) => (
            <p className="mt-2 text-sm text-amber-200" key={metric}>{metric}：{count} 项不可用</p>
          ))}
          <p className="mt-4 text-sm text-slate-400">{audiences?.reason ?? "受众画像快照可用"}</p>
        </div>
      </div>

      <div className="rounded-2xl border border-white/10 bg-white/5 p-5">
        <label className="text-sm font-semibold" htmlFor="editorial-preference">创作偏好（与分析结论分开保存）</label>
        <div className="mt-3 flex gap-2">
          <input id="editorial-preference" className="min-w-0 flex-1 rounded-lg bg-black/30 p-2"
            value={preference} onChange={(event) => setPreference(event.target.value)} />
          <button className="rounded-lg border border-white/20 px-4" type="button"
            onClick={() => run(() => savePreference("editorial_direction", { text: preference }), "偏好已保存")}>保存</button>
        </div>
      </div>

      <div className="rounded-2xl border border-white/10 bg-white/5 p-5">
        <button className="rounded-lg bg-cyan-500 px-4 py-2 font-semibold text-slate-950" type="button"
          onClick={() => run(generateReport, "报告已生成")}>生成洞察报告</button>
        {reports.map((report) => (
          <article className="mt-5 border-t border-white/10 pt-4" key={report.id}>
            <h3 className="font-semibold">{report.title}</h3>
            <p className="mt-1 text-xs text-slate-400">
              {report.evidence.post_count} 篇作品 · {report.evidence.snapshot_count} 个快照 ·
              {report.data_sufficient ? " 达到样本门槛" : " 数据不足"}
            </p>
            {report.suggestions.map((suggestion) => (
              <div className="mt-4 rounded-xl bg-black/20 p-4" key={suggestion.suggestion_id}>
                <p>{suggestion.modified_text ?? suggestion.text}</p>
                <p className="mt-2 text-xs leading-5 text-slate-400">
                  样本 {suggestion.sample_size} · 窗口 {suggestion.window} · 覆盖率 {suggestion.coverage==null?'未知':suggestion.coverage}<br />
                  限制：{suggestion.limitations} · 反馈：{suggestion.feedback}
                </p>
                <textarea className="mt-3 w-full rounded-lg bg-black/30 p-2 text-sm" rows={2}
                  placeholder="修改后采纳的文本" value={modifiedText[suggestion.suggestion_id] ?? ""}
                  onChange={(event) => setModifiedText({ ...modifiedText, [suggestion.suggestion_id]: event.target.value })} />
                <div className="mt-2 flex flex-wrap gap-2 text-sm">
                  {["adopted", "modified", "rejected"].map((decision) => (
                    <button className="rounded-lg border border-white/20 px-3 py-1" type="button" key={decision}
                      onClick={() => run(() => submitInsightFeedback(report.id, suggestion.suggestion_id,
                        decision, modifiedText[suggestion.suggestion_id]), "反馈已保存")}>
                      {{ adopted: "采纳", modified: "修改后采纳", rejected: "驳回" }[decision]}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </article>
        ))}
      </div>
    </section>
  );
}
