"use client";

import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { TimeseriesDay } from "@/lib/api";
import { formatShortDate, formatUsd } from "@/lib/format";
import { ChartShell, EmptyChart, TOOLTIP_STYLE } from "@/components/chart/ChartShell";

/**
 * Per-day cost vs savings. Stacked area in two complementary tones so
 * the gap between them is visually obvious — that gap is "what you
 * would have spent without TokenPilot's optimisations".
 */
export function TimeseriesChart({ data }: { data: TimeseriesDay[] }) {
  const points = data.map((d) => ({
    date: d.date,
    label: formatShortDate(d.date),
    cost: Number(d.cost_total_usd),
    savings: Number(d.savings_total_usd),
    requests: d.requests,
  }));

  if (points.length === 0) {
    return (
      <ChartShell title="Cost vs savings" subtitle="No traffic in this window.">
        <EmptyChart />
      </ChartShell>
    );
  }

  return (
    <ChartShell title="Cost vs savings" subtitle="Daily totals in the selected window.">
      <div aria-hidden="true">
        <ResponsiveContainer width="100%" height={280}>
          <AreaChart data={points} margin={{ top: 4, right: 12, left: 4, bottom: 0 }}>
            <defs>
              <linearGradient id="fillCost" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#0ea5e9" stopOpacity={0.5} />
                <stop offset="100%" stopColor="#0ea5e9" stopOpacity={0.02} />
              </linearGradient>
              <linearGradient id="fillSavings" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#34d399" stopOpacity={0.5} />
                <stop offset="100%" stopColor="#34d399" stopOpacity={0.02} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
            <XAxis
              dataKey="label"
              tickLine={false}
              axisLine={false}
              tick={{ fill: "#94a3b8", fontSize: 11 }}
            />
            <YAxis
              tickFormatter={(v) => `$${Number(v).toFixed(2)}`}
              tickLine={false}
              axisLine={false}
              tick={{ fill: "#94a3b8", fontSize: 11 }}
              width={50}
            />
            <Tooltip
              contentStyle={TOOLTIP_STYLE}
              formatter={(value: number, name: string) => [formatUsd(value), labelOf(name)]}
              labelFormatter={(label) => `Day: ${label}`}
            />
            <Legend
              verticalAlign="top"
              align="right"
              iconType="circle"
              wrapperStyle={{ color: "#cbd5e1", fontSize: 12, paddingBottom: 8 }}
            />
            <Area
              type="monotone"
              dataKey="cost"
              name="cost"
              stroke="#0ea5e9"
              strokeWidth={2}
              fill="url(#fillCost)"
              stackId="1"
            />
            <Area
              type="monotone"
              dataKey="savings"
              name="savings"
              stroke="#34d399"
              strokeWidth={2}
              fill="url(#fillSavings)"
              stackId="1"
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>
      <span className="sr-only">
        Area chart showing daily cost and savings for the selected window.
      </span>
    </ChartShell>
  );
}

function labelOf(name: string) {
  if (name === "cost") return "Cost (USD)";
  if (name === "savings") return "Savings (USD)";
  return name;
}
