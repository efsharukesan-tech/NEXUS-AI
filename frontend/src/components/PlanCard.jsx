/* Shared execution plan; used by the AI chat and by Smart Routines. */
function StepIcon({ status }) {
  const base = {
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round",
    strokeLinejoin: "round",
  };
  if (status === "completed")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-label="completed">
        <path d="M4 10.5l4 4 8-9" />
      </svg>
    );
  if (status === "waiting_confirmation")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-label="waiting for approval">
        <circle cx="10" cy="10" r="7" />
        <path d="M10 6v4l3 2" />
      </svg>
    );
  if (status === "cancelled")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-label="cancelled">
        <path d="M5 10h10" />
      </svg>
    );
  if (status === "pending")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" aria-label="pending">
        <circle cx="10" cy="10" r="7" strokeDasharray="2 3" />
      </svg>
    );
  if (status === "skipped")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-amber-500/70" aria-label="skipped">
        <path d="M4 10h8M14 10l2-2M14 10l2 2" />
      </svg>
    );
  return (
    <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-label={status}>
      <path d="M5 5l10 10M15 5L5 15" />
    </svg>
  );
}

export default function PlanCard({ plan }) {
  if (!plan?.length) return null;
  return (
    <div className="mt-3 rounded-md border border-line bg-ink/40 p-3">
      <div className="mb-2 text-xs font-medium text-slate-400">Execution plan · {plan.length} steps</div>
      <ol className="space-y-1.5">
        {plan.map((s) => (
          <li key={s.step} className="flex items-start gap-2">
            <StepIcon status={s.status} />
            <div className="min-w-0 text-xs text-slate-200">
              <span className="text-slate-500">{s.step}.</span> {s.summary}
              <span className="ml-1.5 rounded bg-line px-1 py-0.5 text-[10px] text-slate-400">
                {s.action.replace(/_/g, " ")}
              </span>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
