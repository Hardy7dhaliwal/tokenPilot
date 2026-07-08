"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { TopModel } from "@/lib/api";
import { formatInt, formatUsd } from "@/lib/format";
import { ChartShell, EmptyChart, TOOLTIP_STYLE } from "@/components/chart/ChartShell";

/**
 * Horizontal bar chart: top-N models by total cost. The model name
 * lives on the Y axis (truncated if long), USD cost on the X axis.
 */
export function TopModelsChart({ data }: { data: TopModel[] }) {
  const points = data.slice(0, 8).map((m) => ({
    model: shorten(m.model),
    cost: Number(m.cost_total_usd),
    requests: m.requests,
    fullName: m.model,
  }));

  if (points.length === 0) {
    return (
      <ChartShell title="Top models" subtitle="No traffic in this window.">
        <EmptyChart />
      </ChartShell>
    );
  }

  return (
    <ChartShell
      title="Top models"
      subtitle="By total cost in the selected window."
    >
      <div aria-hidden="true">
        <ResponsiveContainer width="100%" height={Math.max(220, points.length * 36)}>
          <BarChart
            data={points}
            layout="vertical"
            margin={{ top: 4, right: 16, left: 4, bottom: 0 }}
          >
            <CartesianGrid stroke="rgba(148,163,184,0.12)" horizontal={false} />
            <XAxis
              type="number"
              tickFormatter={(v) => `$${Number(v).toFixed(3)}`}
              tickLine={false}
              axisLine={false}
              tick={{ fill: "#94a3b8", fontSize: 11 }}
            />
            <YAxis
              dataKey="model"
              type="category"
              tickLine={false}
              axisLine={false}
              width={130}
              tick={{ fill: "#cbd5e1", fontSize: 12 }}
            />
            <Tooltip
              contentStyle={TOOLTIP_STYLE}
              formatter={(value: number, _name, item) => {
                const p = item?.payload as { fullName: string; requests: number } | undefined;
                return [
                  `${formatUsd(value)} · ${formatInt(p?.requests ?? 0)} req`,
                  p?.fullName ?? "model",
                ];
              }}
              cursor={{ fill: "rgba(148,163,184,0.08)" }}
            />
            <Bar
              dataKey="cost"
              fill="#0ea5e9"
              radius={[0, 6, 6, 0]}
              background={{ fill: "rgba(148,163,184,0.06)", radius: 6 }}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <span className="sr-only">
        Horizontal bar chart ranking the top models by total cost in the selected window.
      </span>
    </ChartShell>
  );
}

function shorten(name: string): string {
  if (name.length <= 22) return name;
  return name.slice(0, 19) + "…";
}
