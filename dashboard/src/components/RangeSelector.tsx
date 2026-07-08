"use client";

/**
 * 7d / 30d / 90d range selector. Pushed to URL hash so the back/forward
 * buttons work and the selection is shareable.
 */
const RANGES = [
  { label: "7d", value: 7 },
  { label: "30d", value: 30 },
  { label: "90d", value: 90 },
] as const satisfies readonly { label: string; value: number }[];

export type RangeValue = (typeof RANGES)[number]["value"];

export const RANGE_VALUES: readonly RangeValue[] = RANGES.map(
  (r) => r.value,
) as readonly RangeValue[];

export function RangeSelector({
  value,
  onChange,
}: {
  value: RangeValue;
  onChange: (next: RangeValue) => void;
}) {
  return (
    <div className="inline-flex items-center rounded-full border border-slate-800 bg-slate-900/70 p-1">
      {RANGES.map((r) => {
        const active = r.value === value;
        return (
          <button
            key={r.value}
            type="button"
            onClick={() => onChange(r.value)}
            className={[
              "rounded-full px-3.5 py-1 text-xs font-semibold transition",
              active
                ? "bg-sky-500/20 text-sky-100 shadow-[0_0_0_1px_rgba(56,189,248,0.4)_inset]"
                : "text-slate-400 hover:text-slate-200",
            ].join(" ")}
          >
            {r.label}
          </button>
        );
      })}
    </div>
  );
}


