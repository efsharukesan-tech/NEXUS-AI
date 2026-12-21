import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "./ErrorBanner";

const EVENT_LABEL = {
  "watchdog.alert_triggered": "Watchdog Alert",
  "organizer.folder_threshold": "Folder Threshold",
  "reminder.due": "Reminder Due",
};

const ACTION_LABEL = {
  run_routine: "Run Routine",
  create_organizer_preview: "Organizer Dry-Run Preview",
  create_reminder: "Create Reminder",
  capture_process_snapshot: "Process Snapshot",
  notify_desktop: "Desktop Toast",
};

const STATUS_BADGE = {
  executed: "bg-emerald-500/15 text-emerald-300",
  awaiting_approval: "bg-amber-500/15 text-amber-300",
  skipped_cooldown: "bg-slate-500/20 text-slate-300",
  skipped_guard: "bg-purple-500/15 text-purple-300",
  blocked: "bg-red-500/20 text-red-300",
  error: "bg-red-500/15 text-red-300",
};

function fmtTime(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function summarizeCondition(chain) {
  const c = chain.condition || {};
  if (chain.event_type === "watchdog.alert_triggered") {
    const parts = [];
    if (c.metric) parts.push(c.metric.replace(/_/g, " "));
    if (c.severity) parts.push(c.severity);
    return parts.length ? parts.join(" · ") : "Any alert";
  }
  if (chain.event_type === "organizer.folder_threshold") {
    return `>= ${c.min_files || 1} files`;
  }
  if (chain.event_type === "reminder.due") {
    return c.title_contains ? `title contains "${c.title_contains}"` : "Any due reminder";
  }
  return "Always";
}

function syntheticPayload(chain) {
  const c = chain.condition || {};
  if (chain.event_type === "watchdog.alert_triggered") {
    return {
      metric: c.metric || "memory_percent",
      observed_value: 95,
      severity: c.severity || "warning",
    };
  }
  if (chain.event_type === "organizer.folder_threshold") {
    return {
      source_dir: c.source_dir || "",
      file_count: Number(c.min_files || 25),
    };
  }
  return { title: c.title_contains || "Sample reminder", repeat: c.repeat || "none" };
}

export default function EventTriggers() {
  const [chains, setChains] = useState([]);
  const [executions, setExecutions] = useState([]);
  const [showLog, setShowLog] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [evaluating, setEvaluating] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      const [c, e] = await Promise.all([api.triggers(), api.triggerExecutions({ limit: 30 })]);
      setChains(c);
      setExecutions(e);
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  const handleToggle = async (chain) => {
    setBusyId(chain.id);
    setError("");
    setNotice("");
    try {
      const updated = await api.updateTrigger(chain.id, { enabled: !chain.enabled });
      setNotice(`${updated.enabled ? "Enabled" : "Paused"} "${updated.name}".`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleSimulate = async (chain) => {
    setBusyId(chain.id);
    setError("");
    setNotice("");
    try {
      const res = await api.testFireTrigger(chain.id, {
        payload: syntheticPayload(chain),
        dry_run: true,
        confirm: false,
      });
      setNotice(`${chain.name} — ${res.message}`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleEvaluateFolders = async () => {
    setEvaluating(true);
    setError("");
    setNotice("");
    try {
      const res = await api.evaluateTriggerFolders();
      setNotice(
        `Checked ${res.checked_chains} enabled folder chain(s); logged ${res.triggered_executions.length} execution(s).`
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setEvaluating(false);
    }
  };

  const enabledCount = chains.filter((c) => c.enabled).length;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          Reactive &ldquo;When X Happens &rarr; Do Y&rdquo; pipelines with cooldown & recursion guards.
          Starter templates ship disabled until you opt in.
        </p>
        <div className="flex items-center gap-2">
          <span className="rounded-lg border border-line bg-panel px-3 py-1.5 text-xs text-slate-300">
            {enabledCount} enabled
          </span>
          <button
            onClick={handleEvaluateFolders}
            disabled={evaluating}
            className="rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
          >
            {evaluating ? "Scanning..." : "Evaluate Folders"}
          </button>
        </div>
      </div>

      <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {loading ? (
        <p className="text-sm text-slate-400">Loading trigger chains...</p>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {chains.map((chain) => (
            <div key={chain.id} className="rounded-xl border border-line bg-panel p-4 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-white">{chain.name}</h3>
                  {chain.description && (
                    <p className="mt-0.5 text-xs text-slate-400">{chain.description}</p>
                  )}
                </div>
                <button
                  disabled={busyId === chain.id}
                  onClick={() => handleToggle(chain)}
                  className={`shrink-0 rounded-md border px-2.5 py-1 text-xs font-medium transition disabled:opacity-50 ${
                    chain.enabled
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                      : "border-line bg-ink text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {chain.enabled ? "On" : "Off"}
                </button>
              </div>

              {/* Pipeline Badge Strip */}
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="rounded border border-line bg-ink px-2 py-0.5 text-accent">
                  {EVENT_LABEL[chain.event_type] || chain.event_type}
                </span>
                <span className="text-slate-500">&rarr;</span>
                <span className="rounded border border-line bg-ink px-2 py-0.5 text-slate-300">
                  {summarizeCondition(chain)}
                </span>
                <span className="text-slate-500">&rarr;</span>
                <span className="rounded border border-line bg-ink px-2 py-0.5 text-emerald-300">
                  {ACTION_LABEL[chain.action_type] || chain.action_type}
                </span>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs text-slate-400">
                <span>
                  Cooldown: <strong className="text-slate-200">{chain.cooldown_minutes}m</strong>
                  {chain.last_triggered_at && ` · Last: ${fmtTime(chain.last_triggered_at)}`}
                </span>
                <button
                  disabled={busyId === chain.id}
                  onClick={() => handleSimulate(chain)}
                  className="rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                >
                  Simulate (Dry-Run)
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Collapsible Execution Log */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <button
          onClick={() => setShowLog((v) => !v)}
          className="flex w-full items-center justify-between px-5 py-3.5 text-left text-sm font-semibold text-white hover:bg-ink/40"
        >
          <span>Execution Log ({executions.length})</span>
          <span className="text-xs text-slate-400">{showLog ? "Hide" : "Show"}</span>
        </button>

        {showLog && (
          <div className="divide-y divide-line border-t border-line">
            {executions.length === 0 ? (
              <div className="px-5 py-6 text-center text-xs text-slate-400">
                No trigger executions logged yet.
              </div>
            ) : (
              executions.map((ev) => (
                <div key={ev.id} className="space-y-1.5 px-5 py-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                          STATUS_BADGE[ev.status] || "bg-line text-slate-300"
                        }`}
                      >
                        {ev.status}
                      </span>
                      <span className="font-medium text-slate-100">
                        {ev.chain_name || `Chain #${ev.chain_id}`}
                      </span>
                      <span className="text-slate-500">{ev.event_type}</span>
                    </div>
                    <span className="text-slate-500">{fmtTime(ev.created_at)}</span>
                  </div>
                  {ev.error_message && <div className="text-red-400">{ev.error_message}</div>}
                  {ev.result && Object.keys(ev.result).length > 0 && (
                    <pre className="max-h-32 overflow-auto rounded border border-line bg-ink p-2 font-mono text-[10px] text-slate-300">
                      {JSON.stringify(ev.result, null, 2)}
                    </pre>
                  )}
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
}
