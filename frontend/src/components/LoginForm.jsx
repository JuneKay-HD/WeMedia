import { useState } from "react";

import { login } from "../api/content.js";

export default function LoginForm({ onLogin }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await login(email.trim(), password);
      onLogin(result.token);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center px-5 text-slate-100">
      <form
        className="w-full max-w-sm space-y-4 rounded-3xl border border-white/10 bg-white/5 p-8 shadow-2xl"
        onSubmit={handleSubmit}
      >
        <h1 className="text-2xl font-bold">登录 AI Content Agent</h1>
        <p className="text-sm text-slate-400">
          使用工作区账号登录。首次部署可通过 CLI 创建 owner 账号。
        </p>
        {error && (
          <div className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-3 text-sm text-rose-200">
            {error}
          </div>
        )}
        <label className="block text-sm font-medium text-slate-200" htmlFor="email">
          邮箱
          <input
            id="email"
            autoComplete="username"
            className="mt-1 w-full rounded-xl border border-white/10 bg-slate-950/70 p-3 outline-none focus:border-cyan-400"
            onChange={(event) => setEmail(event.target.value)}
            required
            type="email"
            value={email}
          />
        </label>
        <label className="block text-sm font-medium text-slate-200" htmlFor="password">
          密码
          <input
            id="password"
            autoComplete="current-password"
            className="mt-1 w-full rounded-xl border border-white/10 bg-slate-950/70 p-3 outline-none focus:border-cyan-400"
            onChange={(event) => setPassword(event.target.value)}
            required
            type="password"
            value={password}
          />
        </label>
        <button
          className="w-full rounded-xl bg-cyan-400 px-5 py-3 font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:opacity-50"
          disabled={busy}
          type="submit"
        >
          {busy ? "登录中…" : "登录"}
        </button>
      </form>
    </main>
  );
}
