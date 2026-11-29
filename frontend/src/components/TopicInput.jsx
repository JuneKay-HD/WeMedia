import { useState } from "react";

const CONTENT_KINDS = [
  { value: "short_video", label: "短视频" },
  { value: "article", label: "图文长文" },
  { value: "image_post", label: "图文笔记" },
];

export default function TopicInput({ disabled, onSubmit }) {
  const [topic, setTopic] = useState("AI Coding 工具正在如何改变开发方式");
  const [contentKind, setContentKind] = useState("short_video");

  function handleSubmit(event) {
    event.preventDefault();
    const normalizedTopic = topic.trim();
    if (normalizedTopic) onSubmit(normalizedTopic, contentKind);
  }

  return (
    <form className="space-y-4" onSubmit={handleSubmit}>
      <label className="block text-sm font-medium text-slate-200" htmlFor="topic">
        内容主题
      </label>
      <textarea
        id="topic"
        className="min-h-32 w-full rounded-2xl border border-white/10 bg-slate-950/70 p-4 text-slate-100 outline-none transition focus:border-cyan-400"
        disabled={disabled}
        maxLength={500}
        minLength={2}
        onChange={(event) => setTopic(event.target.value)}
        placeholder="输入希望创作的主题"
        required
        value={topic}
      />
      <fieldset>
        <legend className="text-sm font-medium text-slate-200">内容形态</legend>
        <div className="mt-2 grid grid-cols-3 gap-2">
          {CONTENT_KINDS.map((kind) => (
            <button
              key={kind.value}
              className={`rounded-xl border px-3 py-2 text-sm transition ${
                contentKind === kind.value
                  ? "border-cyan-400 bg-cyan-400/10 text-cyan-200"
                  : "border-white/10 bg-slate-950/70 text-slate-300 hover:border-white/30"
              }`}
              disabled={disabled}
              onClick={() => setContentKind(kind.value)}
              type="button"
            >
              {kind.label}
            </button>
          ))}
        </div>
      </fieldset>
      <button
        className="w-full rounded-xl bg-cyan-400 px-5 py-3 font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:cursor-not-allowed disabled:opacity-50"
        disabled={disabled}
        type="submit"
      >
        {disabled ? "工作流执行中…" : "创建内容任务"}
      </button>
    </form>
  );
}
