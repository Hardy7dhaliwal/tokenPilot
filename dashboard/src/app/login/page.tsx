"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { TokenpilotLogo } from "@/components/TokenpilotLogo";
import { getApiBase, setApiKey, setApiBase } from "@/lib/api";

/**
 * Login page. The user pastes their ``tp_…`` API key and (optionally)
 * the gateway URL. Both are persisted to localStorage and the user is
 * sent to ``/``. We never POST the key anywhere — it stays client-side.
 */
export default function LoginPage() {
  const router = useRouter();
  const [key, setKey] = useState("");
  const [base, setBase] = useState(getApiBase());
  const [showKey, setShowKey] = useState(false);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = key.trim();
    if (!trimmed) return;
    setApiKey(trimmed);
    setApiBase(base);
    router.replace("/");
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-950">
      <div className="grid min-h-screen place-items-center px-4 py-10">
        <div className="w-full max-w-md">
          <div className="mb-8 flex justify-center">
            <TokenpilotLogo size={36} />
          </div>
          <div className="card">
            <h1 className="mb-1 text-lg font-semibold text-white">
              Sign in to your dashboard
            </h1>
            <p className="mb-5 text-sm text-slate-400">
              Paste a TokenPilot API key (prefixed with{" "}
              <code className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[12px] text-slate-200">
                tp_
              </code>
              ). It stays in your browser — we don't proxy it.
            </p>
            <form onSubmit={submit} className="space-y-4">
              <div>
                <label className="card-title mb-1.5 block">API key</label>
                <div className="relative">
                  <input
                    type={showKey ? "text" : "password"}
                    value={key}
                    onChange={(e) => setKey(e.target.value)}
                    placeholder="tp_…"
                    className="input pr-20 font-mono"
                    autoFocus
                    spellCheck={false}
                    autoComplete="off"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((s) => !s)}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-md px-2 py-1 text-xs text-slate-400 hover:text-slate-200"
                  >
                    {showKey ? "Hide" : "Show"}
                  </button>
                </div>
              </div>
              <div>
                <label className="card-title mb-1.5 block">Gateway URL</label>
                <input
                  type="url"
                  value={base}
                  onChange={(e) => setBase(e.target.value)}
                  className="input font-mono"
                  placeholder="http://localhost:8080"
                  spellCheck={false}
                />
                <p className="mt-1.5 text-[11px] text-slate-500">
                  For local dev:{" "}
                  <code className="text-slate-400">http://localhost:8080</code>.
                  In production, point this at your gateway's public URL.
                </p>
              </div>
              <button
                type="submit"
                disabled={!key.trim()}
                className="btn btn-primary w-full disabled:cursor-not-allowed disabled:opacity-50"
              >
                Continue
              </button>
            </form>
          </div>
          <p className="mt-6 text-center text-xs text-slate-500">
            Need a key? Run{" "}
            <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-300">
              tokenpilot keys create --name "my-dashboard"
            </code>{" "}
            in the gateway.
          </p>
        </div>
      </div>
    </div>
  );
}
