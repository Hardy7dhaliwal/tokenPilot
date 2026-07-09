"use client";

import type { OverviewResponse } from "@/lib/api";
import { formatInt, formatPercent, formatUsd } from "@/lib/format";

/**
 * Top-row KPI cards. Computes the savings % = savings / baseline.
 * That ratio can exceed 1.0 in degenerate cases (free baseline) so we
 * clamp for display but keep the raw USD in the tooltip.
 */
export function KPICards({ data }: { data: OverviewResponse }) {
  const total = Number(data.total_cost_usd);
  const baseline = Number(data.total_baseline_usd);
  const savings = Number(data.total_savings_usd);
  const savingsPct =
    baseline > 0 ? Math.min(Math.max(savings / baseline, 0), 9.99) : 0;
  // Direction is judged on the raw (unclamped) figure — the clamp above
  // is display-only and would otherwise make this always true.
  const savingsUp = savings >= 0;

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <KpiCard
        title="Total cost"
        icon={<CoinsIcon />}
        value={formatUsd(total)}
        sub={`${formatInt(data.total_requests)} requests · ${data.days}d window`}
        accent="sky"
      />
      <KpiCard
        title="Total savings"
        icon={<ZapIcon />}
        value={formatUsd(savings)}
        sub={
          <span
            className={[
              "inline-flex items-center gap-1",
              savingsUp ? "text-emerald-400" : "text-rose-400",
            ].join(" ")}
          >
            {savingsUp ? <ArrowDownIcon /> : <ArrowUpIcon />}
            {formatPercent(savingsPct)} of baseline
          </span>
        }
        accent="emerald"
      />
      <KpiCard
        title="Requests"
        icon={<DatabaseIcon />}
        value={formatInt(data.total_requests)}
        sub={`${formatInt(data.total_input_tokens)} in · ${formatInt(
          data.total_output_tokens,
        )} out tokens`}
        accent="indigo"
      />
      <KpiCard
        title="Cache hit rate"
        icon={<GaugeIcon />}
        value={formatPercent(data.cache_hit_rate)}
        sub={`${formatInt(data.compression_applied_count)} compressions applied`}
        accent="amber"
      />
    </div>
  );
}

function KpiCard({
  title,
  icon,
  value,
  sub,
  accent,
}: {
  title: string;
  icon: React.ReactNode;
  value: string;
  sub: React.ReactNode;
  accent: "sky" | "emerald" | "indigo" | "amber";
}) {
  const accents: Record<typeof accent, string> = {
    sky: "from-sky-500/20 to-sky-500/0 text-sky-300",
    emerald: "from-emerald-500/20 to-emerald-500/0 text-emerald-300",
    indigo: "from-indigo-500/20 to-indigo-500/0 text-indigo-300",
    amber: "from-amber-500/20 to-amber-500/0 text-amber-300",
  };
  return (
    <div className="card relative overflow-hidden">
      <div
        className={[
          "pointer-events-none absolute inset-0 bg-gradient-to-br",
          accents[accent],
        ].join(" ")}
        aria-hidden
      />
      <div className="relative flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <span className="card-title">{title}</span>
          <span className="text-slate-400">{icon}</span>
        </div>
        <div className="stat-value">{value}</div>
        <div className="stat-sub">{sub}</div>
      </div>
    </div>
  );
}

function CoinsIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
      <ellipse cx="12" cy="6" rx="8" ry="3" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" stroke="currentColor" strokeWidth="1.6" />
    </svg>
  );
}

function ZapIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  );
}

function DatabaseIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
      <ellipse cx="12" cy="5" rx="8" ry="3" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" stroke="currentColor" strokeWidth="1.6" />
    </svg>
  );
}

function GaugeIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M4 14a8 8 0 1 1 16 0" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M12 14l4-3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="12" cy="14" r="1.2" fill="currentColor" />
    </svg>
  );
}

function ArrowDownIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M12 5v14M6 13l6 6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function ArrowUpIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M12 19V5M6 11l6-6 6 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
