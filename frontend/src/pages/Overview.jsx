import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import StatCard from "../components/StatCard";
import ErrorBanner from "../components/ErrorBanner";
import SmartRoutines from "../components/SmartRoutines";

function formatUptime(s) {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}

function fmtIso(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

export default function Overview() {
  const [status, setStatus] = useState(null);
  const [recent, setRecent] = useState([]);
  const [briefing, setBriefing] = useState(null);
  const [remBusyId, setRemBusyId] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [s, h, b] = await Promise.all([
        api.status(),
        api.history(),
        api.briefing().catch(() => null),
      ]);
      setStatus(s);
      setRecent(h.filter((m) => m.role === "assistant").slice(-5).reverse());
      if (b) setBriefing(b);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  const handleQuickDone = async (id) => {
    setRemBusyId(id);
    try {
      await api.completeReminder(id);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRemBusyId(null);
    }
  };

  const handleQuickSnooze = async (id) => {
    setRemBusyId(id);
    try {
      await api.snoozeReminder(id, 15);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setRemBusyId(null);
    }
  };

  const briefReminders = [
    ...(briefing?.overdue_reminders || []),
    ...(briefing?.today_reminders || []),
  ].slice(0, 4);

  return (
    <div>
      <h1 className="mb-4 text-2xl font-semibold text-white">Overview</h1>
      <ErrorBanner message={error} />

      {briefing && (
        <section className="mb-5 rounded-xl border border-line bg-panel p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-white">
                {briefing.greeting} — Daily Briefing
              </h2>
              <p className="text-xs text-slate-400">
                {briefing.pending_tasks_count} pending task{briefing.pending_tasks_count === 1 ? "" : "s"}
                {" · "}
                {briefing.due_reminders_count} due reminder{briefing.due_reminders_count === 1 ? "" : "s"}
                {" · "}
                {briefing.unacknowledged_alerts_count} open alert{briefing.unacknowledged_alerts_count === 1 ? "" : "s"}
              </p>
            </div>
            {briefing.next_schedule && (
              <div className="rounded-md border border-line bg-ink px-3 py-1.5 text-xs text-slate-300">
                Next routine: <span className="font-medium text-accent">{briefing.next_schedule.label}</span>
                {" · "}
                <span className="text-slate-400">{fmtIso(briefing.next_schedule.next_run_at)}</span>
              </div>
            )}
          </div>

          {briefReminders.length > 0 && (
            <div className="divide-y divide-line rounded-lg border border-line bg-ink/50">
              {briefReminders.map((r) => (
                <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        r.status === "fired" || new Date(String(r.due_at).endsWith("Z") ? r.due_at : `${r.due_at}Z`) <= new Date()
                          ? "bg-amber-400"
                          : "bg-accent"
                      }`}
                    />
                    <span className="font-medium text-slate-100">{r.title}</span>
                    <span className="text-slate-500">{fmtIso(r.due_at)}</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      disabled={remBusyId === r.id}
                      onClick={() => handleQuickDone(r.id)}
                      className="rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                    >
                      Done
                    </button>
                    <button
                      disabled={remBusyId === r.id}
                      onClick={() => handleQuickSnooze(r.id)}
                      className="rounded border border-accent/40 bg-accent/10 px-2 py-0.5 text-[11px] font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                    >
                      Snooze 15m
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {!status && !error && <p className="text-slate-400">Loading…</p>}
      {status && (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatCard label="Total tasks" value={status.total_tasks} />
            <StatCard label="Completed" value={status.completed_tasks} />
            <StatCard label="Pending" value={status.pending_tasks} />
            <StatCard label="Backend" value={status.backend} hint={`Database ${status.database}`} />
          </div>

          <SmartRoutines />

          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <section className="rounded-lg border border-line bg-panel p-4">
              <h2 className="mb-3 font-medium text-white">System status</h2>
              <dl className="space-y-2 text-sm">
                {[
                  ["Version", status.version],
                  ["Operating system", status.os],
                  ["CPU usage", `${status.cpu_percent}%`],
                  ["Memory usage", `${status.memory_percent}%`],
                  ["Backend uptime", formatUptime(status.uptime_seconds)],
                  ["Chat messages stored", status.chat_messages],
                ].map(([k, v]) => (
                  <div key={k} className="flex justify-between">
                    <dt className="text-slate-400">{k}</dt>
                    <dd className="text-slate-200">{v}</dd>
                  </div>
                ))}
              </dl>
            </section>

            <section className="rounded-lg border border-line bg-panel p-4">
              <h2 className="mb-3 font-medium text-white">Recent assistant activity</h2>
              {recent.length === 0 ? (
                <p className="text-sm text-slate-400">No replies yet. Say hello on the AI Assistant page.</p>
              ) : (
                <ul className="space-y-3 text-sm">
                  {recent.map((m) => (
                    <li key={m.id} className="border-b border-line pb-2 last:border-0">
                      <p className="line-clamp-2 text-slate-200">{m.content}</p>
                      <p className="mt-1 text-xs text-slate-500">{new Date(m.created_at + "Z").toLocaleString()}</p>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
