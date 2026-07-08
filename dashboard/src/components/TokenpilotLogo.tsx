/**
 * Small inline SVG logo + wordmark. Inline so we don't need a
 * build-time asset pipeline for the MVP.
 */
export function TokenpilotLogo({ size = 28 }: { size?: number }) {
  return (
    <div className="flex items-center gap-2.5">
      <div
        className="grid place-items-center rounded-xl bg-gradient-to-br from-sky-400 to-indigo-500 shadow-[0_8px_24px_rgba(56,189,248,0.35)]"
        style={{ width: size, height: size }}
        aria-hidden
      >
        <svg
          width={size * 0.6}
          height={size * 0.6}
          viewBox="0 0 24 24"
          fill="none"
        >
          <path
            d="M4 17L9 11L13 14L20 6"
            stroke="white"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx="9" cy="11" r="1.6" fill="white" />
          <circle cx="13" cy="14" r="1.6" fill="white" />
          <circle cx="20" cy="6" r="2.2" fill="white" />
        </svg>
      </div>
      <div className="flex flex-col leading-none">
        <span className="text-[15px] font-semibold tracking-tight text-white">
          TokenPilot
        </span>
        <span className="text-[10px] font-medium uppercase tracking-[0.18em] text-slate-500">
          Gateway analytics
        </span>
      </div>
    </div>
  );
}
