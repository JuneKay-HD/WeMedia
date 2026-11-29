import { useEffect, useState } from "react";

const fieldClass =
  "w-full rounded-xl border border-white/10 bg-slate-950/70 p-3 text-slate-100 outline-none focus:border-cyan-400";

export default function ContentResult({ task, onReview, onSave, onCompleteRevision, readOnly = false }) {
  const [draft, setDraft] = useState(task?.content ?? null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setDraft(task?.content ?? null);
  }, [task?.id, task?.content, task?.status]);

  if (!task?.content || !draft) return null;
  const canReview = !readOnly && ["WAITING_FOR_TEXT_REVIEW", "WAITING_FOR_REVIEW"].includes(task.status);
  const isEditing = !readOnly && task.status === "TEXT_REVISING";

  function updateField(field, value) {
    setDraft((current) => ({ ...current, [field]: value }));
  }

  function updateScene(index, field, value) {
    setDraft((current) => ({
      ...current,
      scenes: current.scenes.map((scene, sceneIndex) =>
        sceneIndex === index ? { ...scene, [field]: value } : scene,
      ),
    }));
  }

  function addScene() {
    setDraft((current) => ({
      ...current,
      scenes: [
        ...(current.scenes ?? []),
        {
          sequence: (current.scenes?.length ?? 0) + 1,
          narration: "新增分镜口播",
          subtitle: "新增分镜字幕",
          visual_prompt: "描述该分镜画面",
        },
      ],
    }));
  }

  function removeScene(index) {
    setDraft((current) => ({
      ...current,
      scenes: current.scenes
        .filter((_, sceneIndex) => sceneIndex !== index)
        .map((scene, sceneIndex) => ({ ...scene, sequence: sceneIndex + 1 })),
    }));
  }

  async function save() {
    setSaving(true);
    try {
      await onSave(draft);
    } finally {
      setSaving(false);
    }
  }

  async function complete() {
    setSaving(true);
    try {
      await onCompleteRevision(draft);
    } finally {
      setSaving(false);
    }
  }

  return (
    <article className="space-y-5 rounded-2xl border border-white/10 bg-white/5 p-6">
      <div>
        <p className="text-xs uppercase tracking-[0.2em] text-cyan-300">Generated draft</p>
        {isEditing ? (
          <input
            className={`${fieldClass} mt-3 text-xl font-semibold`}
            onChange={(event) => updateField("title", event.target.value)}
            value={draft.title}
          />
        ) : (
          <h2 className="mt-2 text-2xl font-semibold text-white">{draft.title}</h2>
        )}
        {isEditing ? (
          <textarea
            className={`${fieldClass} mt-3`}
            onChange={(event) => updateField("summary", event.target.value)}
            value={draft.summary}
          />
        ) : (
          <p className="mt-3 text-slate-300">{draft.summary}</p>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          {draft.tags?.map((tag) => (
            <span className="rounded-full bg-slate-800 px-3 py-1 text-xs text-slate-300" key={tag}>#{tag}</span>
          ))}
        </div>
      </div>

      <div className="rounded-xl bg-slate-950/70 p-4">
        <p className="mb-2 text-sm font-medium text-slate-400">正文</p>
        {isEditing ? (
          <textarea
            className={`${fieldClass} min-h-40`}
            onChange={(event) => updateField("body", event.target.value)}
            value={draft.body}
          />
        ) : (
          <p className="whitespace-pre-wrap leading-7 text-slate-200">{draft.body}</p>
        )}
      </div>

      <div className="rounded-xl bg-slate-950/70 p-4">
        <p className="mb-2 text-sm font-medium text-slate-400">口播稿</p>
        {isEditing ? (
          <textarea
            className={`${fieldClass} min-h-32`}
            onChange={(event) => updateField("narration", event.target.value)}
            value={draft.narration}
          />
        ) : (
          <p className="whitespace-pre-wrap leading-7 text-slate-200">{draft.narration}</p>
        )}
      </div>

      {draft.scenes?.length > 0 && (
        <div className="space-y-3">
          <p className="text-sm font-medium text-slate-400">视频分镜</p>
          {draft.scenes.map((scene, index) => (
            <div className="space-y-2 rounded-xl border border-white/10 p-4" key={scene.sequence}>
              <div className="flex items-center justify-between gap-3">
                <p className="text-sm font-semibold text-cyan-300">分镜 {scene.sequence}</p>
                {isEditing && (
                  <button className="text-xs text-rose-300" onClick={() => removeScene(index)} type="button">删除</button>
                )}
              </div>
              {isEditing ? (
                <>
                  <textarea
                    className={fieldClass}
                    onChange={(event) => updateScene(index, "narration", event.target.value)}
                    value={scene.narration}
                  />
                  <textarea
                    className={fieldClass}
                    onChange={(event) => updateScene(index, "subtitle", event.target.value)}
                    value={scene.subtitle}
                  />
                  <textarea
                    className={fieldClass}
                    onChange={(event) => updateScene(index, "visual_prompt", event.target.value)}
                    value={scene.visual_prompt}
                  />
                </>
              ) : (
                <>
                  <p className="text-slate-200">{scene.narration}</p>
                  <p className="text-sm text-slate-400">字幕：{scene.subtitle}</p>
                  <p className="text-sm text-slate-400">画面：{scene.visual_prompt}</p>
                </>
              )}
            </div>
          ))}
          {isEditing && (
            <button className="w-full rounded-xl border border-dashed border-cyan-400/40 px-4 py-3 text-cyan-300" onClick={addScene} type="button">
              新增分镜
            </button>
          )}
        </div>
      )}

      {canReview && (
        <div className="grid gap-3 sm:grid-cols-2">
          <button
            className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950 hover:bg-emerald-300"
            onClick={() => onReview("approve")}
            type="button"
          >
            文本审核通过
          </button>
          <button
            className="rounded-xl border border-rose-400/50 px-4 py-3 font-semibold text-rose-300 hover:bg-rose-400/10"
            onClick={() => onReview("reject")}
            type="button"
          >
            驳回并修改
          </button>
        </div>
      )}

      {isEditing && (
        <div className="grid gap-3 sm:grid-cols-2">
          <button
            className="rounded-xl border border-cyan-400/50 px-4 py-3 font-semibold text-cyan-300 disabled:opacity-50"
            disabled={saving}
            onClick={save}
            type="button"
          >
            保存修改
          </button>
          <button
            className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950 disabled:opacity-50"
            disabled={saving}
            onClick={complete}
            type="button"
          >
            完成修改并生成音视频
          </button>
        </div>
      )}
    </article>
  );
}
