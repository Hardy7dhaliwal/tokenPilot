"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { TokenpilotLogo } from "@/components/TokenpilotLogo";
import { RangeSelector, type RangeValue } from "@/components/RangeSelector";
import { clearApiKey, getApiBase, setApiBase } from "@/lib/api";

/**
 * Sticky header with the gateway URL pill (click-to-edit), the
 * range selector, and a sign-out button. The URL pill edits
 * ``tokenpilot:api-base`` in localStorage so a developer can flip
 * between staging/prod gateways without rebuilding.
 */
export function Header({
  range,
  onRangeChange,
}: {
  range: RangeValue;
  onRangeChange: (next: RangeValue) => void;
}) {
  const router = useRouter();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(getApiBase());

  function commitBase() {
    setApiBase(draft);
    setEditing(false);
    window.location.reload();
  }

  function signOut() {
    clearApiKey();
    router.replace("/login");
  }

  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/80 backdrop-blur">
      <div className="mx-auto flex max-w-7xl items-center gap-3 px-4 py-3 sm:gap-6 sm:px-6">
        <Link href="/" className="flex items-center">
          <TokenpilotLogo />
        </Link>
        <div className="ml-2 hidden items-center gap-2 sm:flex">
          {editing ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                commitBase();
              }}
              className="flex items-center gap-1.5"
            >
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder="http://localhost:8080"
                className="input w-[280px] py-1 text-xs"
                autoFocus
              />
              <button type="submit" className="btn btn-primary px-2.5 py-1 text-xs">
                Save
              </button>
              <button
                type="button"
                className="btn px-2.5 py-1 text-xs"
                onClick={() => {
                  setDraft(getApiBase());
                  setEditing(false);
                }}
              >
                Cancel
              </button>
            </form>
          ) : (
            <button
              onClick={() => {
                setDraft(getApiBase());
                setEditing(true);
              }}
              className="pill hover:border-slate-700"
              title="Click to change the gateway URL"
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              <span className="font-mono text-[11px] text-slate-300">
                {getApiBase() || "same origin (/v1 proxy)"}
              </span>
            </button>
          )}
        </div>
        <div className="ml-auto flex items-center gap-2 sm:gap-3">
          <RangeSelector value={range} onChange={onRangeChange} />
          <button onClick={signOut} className="btn text-xs">
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}
