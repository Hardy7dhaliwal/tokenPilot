"use client";

import { useEffect, useState } from "react";
import useSWR from "swr";
import { Header } from "@/components/Header";
import { AuthGate } from "@/components/AuthGate";
import { KPICards } from "@/components/KPICards";
import { TimeseriesChart } from "@/components/TimeseriesChart";
import { TopModelsChart } from "@/components/TopModelsChart";
import { RoutingTiersChart } from "@/components/RoutingTiersChart";
import { type RangeValue, RANGE_VALUES } from "@/components/RangeSelector";
import { api } from "@/lib/api";

/**
 * Main overview page. Five endpoints fetched in parallel via SWR.
 * The range selector lives in the URL hash so refreshes preserve the
 * selection.
 */
export default function Page() {
  return (
    <AuthGate>
      <Dashboard />
    </AuthGate>
  );
}

function Dashboard() {
  const [range, setRange] = useState<RangeValue>(7);

  // Sync range from the URL hash on mount AND on back/forward navigation.
  useEffect(() => {
    const readHash = () => {
      const h = parseInt(window.location.hash.replace("#", ""), 10);
      if (RANGE_VALUES.includes(h as RangeValue)) {
        setRange(h as RangeValue);
      }
    };
    readHash();
    window.addEventListener("hashchange", readHash);
    return () => window.removeEventListener("hashchange", readHash);
  }, []);

  function changeRange(next: RangeValue) {
    setRange(next);
    window.location.hash = String(next);
  }

  const swrKey = (path: string) => `range=${range}&${path}`;

  const overview = useSWR(swrKey("overview"), () => api.overview(range));
  const timeseries = useSWR(swrKey("timeseries"), () => api.timeseries(range));
  const topModels = useSWR(swrKey("top-models"), () => api.topModels(range));
  const tiers = useSWR(swrKey("tiers"), () => api.routerTiers(range));

  const isLoading =
    overview.isLoading ||
    timeseries.isLoading ||
    topModels.isLoading ||
    tiers.isLoading;
  const firstError =
    overview.error ?? timeseries.error ?? topModels.error ?? tiers.error;

  return (
    <div className="min-h-screen">
      <Header range={range} onRangeChange={changeRange} />
      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6 sm:py-8">
        {firstError ? (
          <ErrorBanner
            message={String(firstError)}
            onRetry={() => {
              void overview.mutate();
              void timeseries.mutate();
              void topModels.mutate();
              void tiers.mutate();
            }}
          />
        ) : null}
        {isLoading || !overview.data ? (
          <SkeletonGrid />
        ) : (
          <KPICards data={overview.data} />
        )}
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div className="xl:col-span-2">
            {timeseries.data ? (
              <TimeseriesChart data={timeseries.data} />
            ) : (
              <ChartSkeleton />
            )}
          </div>
          <div>
            {topModels.data ? (
              <TopModelsChart data={topModels.data} />
            ) : (
              <ChartSkeleton />
            )}
          </div>
        </div>
        <div className="grid grid-cols-1 gap-6">
          {tiers.data ? (
            <RoutingTiersChart data={tiers.data} />
          ) : (
            <ChartSkeleton />
          )}
        </div>
        <Footer />
      </main>
    </div>
  );
}

function SkeletonGrid() {
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="card">
          <div className="skeleton mb-3 h-3 w-20 rounded" />
          <div className="skeleton mb-2 h-7 w-32 rounded" />
          <div className="skeleton h-3 w-40 rounded" />
        </div>
      ))}
    </div>
  );
}

function ChartSkeleton() {
  return (
    <div className="card">
      <div className="skeleton mb-3 h-3 w-24 rounded" />
      <div className="skeleton h-[260px] w-full rounded-lg" />
    </div>
  );
}

function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
      <span>
        <strong className="font-semibold">Failed to load:</strong> {message}
      </span>
      <button onClick={onRetry} className="btn text-xs">
        Retry
      </button>
    </div>
  );
}

function Footer() {
  return (
    <footer className="pt-4 text-center text-xs text-slate-500">
      Built with Next.js · TokenPilot Gateway ·{" "}
      <a
        className="text-sky-300 hover:text-sky-200"
        href="https://github.com"
      >
        View source
      </a>
    </footer>
  );
}
