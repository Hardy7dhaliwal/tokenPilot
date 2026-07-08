"use client";

import type { CSSProperties } from "react";

/**
 * Shared chrome for the dashboard's Recharts panels + the dark-mode
 * tooltip style. Lives in its own module so feature components
 * (``TimeseriesChart``, ``TopModelsChart``, ``RoutingTiersChart``)
 * don't have to import shared primitives from one of their siblings.
 */

export const TOOLTIP_STYLE: CSSProperties = {
  backgroundColor: "rgba(15, 23, 42, 0.95)",
  border: "1px solid rgba(148, 163, 184, 0.25)",
  borderRadius: 8,
  color: "#e2e8f0",
  fontSize: 12,
  padding: "8px 10px",
  boxShadow: "0 12px 32px rgba(0, 0, 0, 0.45)",
};

export function ChartShell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="card">
      <div className="mb-3 flex flex-col gap-1">
        <span className="card-title">{title}</span>
        {subtitle ? <span className="text-xs text-slate-500">{subtitle}</span> : null}
      </div>
      {children}
    </div>
  );
}

export function EmptyChart() {
  return (
    <div className="grid h-[280px] place-items-center text-sm text-slate-500">
      No data in this window.
    </div>
  );
}
