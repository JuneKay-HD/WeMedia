import {useEffect,useState} from "react";
import { artifactUrl } from "../api/content.js";

export default function MediaResult({ task, onReview, onRetry, readOnly = false }) {
  const [urls,setUrls]=useState({});
  useEffect(()=>{
    setUrls({});if(!task?.id)return;
    const controller=new AbortController();
    async function refresh(){try{const pairs=await Promise.all(['audio','video','subtitles'].map(async kind=>[kind,await artifactUrl(task.id,kind,controller.signal)]));if(!controller.signal.aborted)setUrls(Object.fromEntries(pairs));}catch{}}
    refresh();const timer=setInterval(refresh,240000);return ()=>{controller.abort();clearInterval(timer);};
  },[task?.id,Boolean(task?.audio_asset),Boolean(task?.video_asset)]);
  if (!task?.audio_asset && !task?.video_asset) return null;
  const canReview = !readOnly && task.status === "WAITING_FOR_MEDIA_REVIEW";
  const canRetry = !readOnly && (task.status === "MEDIA_REVISION_REQUIRED" || (
    task.status === "FAILED" && ["media", "tts", "video"].includes(task.current_node)
  ));
  const playableVideo = task.video_asset?.mime_type?.startsWith("video/");

  return (
    <section className="space-y-5 rounded-2xl border border-white/10 bg-white/5 p-6">
      <div>
        <p className="text-xs uppercase tracking-[0.2em] text-violet-300">Media output</p>
        <h2 className="mt-2 text-xl font-semibold">音视频产物</h2>
      </div>

      {task.audio_asset && (
        <div>
          <p className="mb-2 text-sm text-slate-400">配音 · {task.audio_asset.provider}</p>
          <audio className="w-full" controls src={urls.audio} />
          <a className="mt-2 inline-block text-sm text-cyan-300" href={urls.subtitles}>下载字幕</a>
        </div>
      )}

      {task.video_asset && playableVideo && (
        <video className="w-full rounded-xl bg-black" controls src={urls.video}>
          <track default kind="subtitles" label="中文" src={urls.subtitles} srcLang="zh" />
        </video>
      )}

      {task.video_asset && !playableVideo && (
        <div className="rounded-xl border border-dashed border-violet-400/30 p-4 text-sm text-slate-400">
          当前视频资产不是可播放的 MP4 成片。历史模拟清单仅作记录，不参与发布审批。
        </div>
      )}

      {canReview && (
        <div className="grid gap-3 sm:grid-cols-2">
          <button className="rounded-xl bg-emerald-400 px-4 py-3 font-semibold text-emerald-950" onClick={() => onReview("approve")} type="button">
            成片审核通过
          </button>
          <button className="rounded-xl border border-rose-400/50 px-4 py-3 font-semibold text-rose-300" onClick={() => onReview("reject")} type="button">
            驳回成片
          </button>
        </div>
      )}

      {canRetry && (
        <button className="w-full rounded-xl bg-violet-400 px-4 py-3 font-semibold text-slate-950" onClick={onRetry} type="button">
          重新生成音视频
        </button>
      )}
    </section>
  );
}
