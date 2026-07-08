"use client";

import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import type { RouterTierBucket } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { ChartShell, EmptyChart, TOOLTIP_STYLE } from "@/components/chart/ChartShell";

const TIER_LABELS: Record<number, string> = {
  0: "Bypass",
  1: "Tier 1",
  2: "Tier 2",
  3: "Tier 3",
};

const TIER_COLORS: Record<number, string> = {
  0: "#94a3b8",
  1: "#34d399",
  2: "#0ea5e9",
  3: "#a78bfa",
};

export function RoutingTiersChart({ data }: { data: RouterTierBucket[] }) {
  const total = data.reduce((sum, b) => sum + b.requests, 0);
  const points = data.map((b) => ({
    name: TIER_LABELS[b.tier] ?? `Tier ${b.tier}`,
    value: b.requests,
    color: TIER_COLORS[b.tier] ?? "#64748b",
    tier: b.tier,
  }));

  if (total === 0) {
    return (
      <ChartShell title="Router tier mix" subtitle="No traffic in this window.">
        <EmptyChart />
      </ChartShell>
    );
  }

  return (
    <ChartShell
      title="Router tier mix"
      subtitle="Where your requests were served from."
    >
      <div className="flex flex-col items-center gap-4 sm:flex-row sm:items-stretch">
        <div className="h-[220px] w-full sm:w-1/2" aria-hidden="true">
          <ResponsiveContainer width="100%" height="100%">
            <PieChart>
              <Pie
                data={points}
                dataKey="value"
                nameKey="name"
                innerRadius={55}
                outerRadius={85}
                paddingAngle={3}
                stroke="rgba(15, 23, 42, 0.9)"
                strokeWidth={2}
              >
                {points.map((entry) => (
                  <Cell key={entry.tier} fill={entry.color} />
                ))}
              </Pie>
              <Tooltip
                contentStyle={TOOLTIP_STYLE}
                formatter={(value: number, name: string) => [
                  `${formatInt(value)} (${((value / total) * 100).toFixed(1)}%)`,
                  name,
                ]}
              />
            </PieChart>
          </ResponsiveContainer>
        </div>
        <ul className="flex w-full flex-col gap-2 sm:w-1/2">
          {points.map((p) => (
            <li
              key={p.tier}
              className="flex items-center justify-between rounded-lg border border-slate-800/80 bg-slate-950/40 px-3 py-2"
            >
              <span className="flex items-center gap-2 text-sm text-slate-200">
                <span
                  className="inline-block h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: p.color }}
                />
                {p.name}
              </span>
              <span className="text-sm text-slate-400 tabular-nums">
                {formatInt(p.value)} ·{" "}
                <span className="text-slate-200">
                  {((p.value / total) * 100).toFixed(1)}%
                </span>
              </span>
            </li>
          ))}
        </ul>
      </div>
    </ChartShell>
  );
}
