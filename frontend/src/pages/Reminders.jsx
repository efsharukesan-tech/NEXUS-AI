import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const STATUS_BADGE = {
  pending: { label: "Pending", cls: "bg-slate-500/20 text-slate-300" },
  fired: { label: "Due Now", cls: "bg-amber-500/20 text-amber-300" },
  snoozed: { label: "Snoozed", cls: "bg-accent/15 text-accent" },
  done: { label: "Done", cls: "bg-emerald-500/15 text-emerald-300" },
};

const REPEAT_LABEL = {
  none: "One-time",
  daily: "Daily",
  weekdays: "Weekdays",
};

const PRESETS = [
  { label: "+15m", value: "+15m" },
  { label: "+1h", value: "+1h" },
  { label: "Tomorrow 9 AM", value: "tomorrow 09:00" },
];

const FILTERS = [
  { id: "open", label: "Open" },
  { id: "fired", label: "Due" },
  { id: "snoozed", label: "Snoozed" },
  { id: "done", label: "Done" },
];

function fmtTime(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

const fieldClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

export default function Reminders({ onCountChange }) {
  const [reminders, setReminders] = useState([]);
  const [dueCount, setDueCount] = useState(0);
  const [filter, setFilter] = useState("open");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Quick-add form
  const [title, setTitle] = useState("");
  const [notes, setNotes] = useState("");
  const [dueInput, setDueInput] = useState("+15m");
  const [customDateTime, setCustomDateTime] = useState("");
  const [repeat, setRepeat] = useState("none");
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    try {
      const opts =
        filter === "open"
          ? { includeDone: false }
          : filter === "done"
          ? { status: "done", includeDone: true }
          : { status: filter, includeDone: false };
      const res = await api.reminders(opts);
      setReminders(res.reminders || []);
      setDueCount(res.due_count || 0);
      if (onCountChange) onCountChange(res.due_count || 0);
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [filter, onCountChange]);

  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  const handleCreate = async (e) => {
    e.preventDefault();
    const cleanTitle = title.trim();
    const dueValue = customDateTime.trim() || dueInput.trim();
    if (!cleanTitle) {
      setError("Enter a reminder title.");
      return;
    }
    if (!dueValue) {
      setError("Choose a preset or enter a custom date/time.");
      return;
    }
    setCreating(true);
    setError("");
    setNotice("");
    try {
      const created = await api.createReminder({
        title: cleanTitle,
        notes: notes.trim() || null,
        due_at: dueValue,
        repeat,
      });
      setTitle("");
      setNotes("");
      setCustomDateTime("");
      setNotice(`Reminder set for ${fmtTime(created.due_at)}.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleComplete = async (id) => {
    setBusyId(id);
    setError("");
    try {
      await api.completeReminder(id);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleSnooze = async (id, minutes) => {
    setBusyId(id);
    setError("");
    try {
      await api.snoozeReminder(id, minutes);
      setNotice(`Snoozed for ${minutes} min.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (id) => {
    setBusyId(id);
    setError("");
    try {
      await api.deleteReminder(id);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">Smart Reminders</h1>
          <p className="mt-1 text-sm text-slate-400">
            One-time and recurring reminders with Windows toast notifications, quick snooze, and daily briefing integration.
          </p>
        </div>
        <div className="flex items-center gap-2 rounded-lg border border-line bg-panel px-3 py-2 text-xs text-slate-300">
          <span className={`h-2 w-2 rounded-full ${dueCount > 0 ? "bg-amber-400" : "bg-emerald-400"}`} />
          <span>{dueCount} due now</span>
        </div>
      </div>

      <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {/* Quick-Add Form */}
      <form onSubmit={handleCreate} className="rounded-xl border border-line bg-panel p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
            Quick Add Reminder
          </h2>
          <div className="flex flex-wrap gap-1.5">
            {PRESETS.map((p) => (
              <button
                type="button"
                key={p.value}
                onClick={() => {
                  setDueInput(p.value);
                  setCustomDateTime("");
                }}
                className={`rounded-md border px-2.5 py-1 text-xs transition ${
                  !customDateTime && dueInput === p.value
                    ? "border-accent/50 bg-accent/15 text-accent"
                    : "border-line bg-ink text-slate-300 hover:border-accent/40"
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <div className="md:col-span-2">
            <label className="mb-1 block text-xs text-slate-400">Title</label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Review sprint notes"
              maxLength={200}
              className={fieldClass}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-slate-400">Repeat</label>
            <select value={repeat} onChange={(e) => setRepeat(e.target.value)} className={fieldClass}>
              <option value="none">One-time</option>
              <option value="daily">Daily</option>
              <option value="weekdays">Weekdays (Mon–Fri)</option>
            </select>
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs text-slate-400">Custom Date & Time (optional)</label>
            <input
              type="datetime-local"
              value={customDateTime}
              onChange={(e) => setCustomDateTime(e.target.value)}
              className={fieldClass}
            />
          </div>
          <div className="md:col-span-2">
            <label className="mb-1 block text-xs text-slate-400">Notes (optional)</label>
            <input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Optional context shown in the toast notification"
              maxLength={1000}
              className={fieldClass}
            />
          </div>
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-slate-500">
            Scheduled for: <span className="font-mono text-slate-300">{customDateTime || dueInput}</span>
          </span>
          <button
            type="submit"
            disabled={creating}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
          >
            {creating ? "Saving..." : "Add Reminder"}
          </button>
        </div>
      </form>

      {/* Filter Chips + Reminders List */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div className="flex flex-wrap gap-1.5">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                className={`rounded-md border px-3 py-1 text-xs font-medium transition ${
                  filter === f.id
                    ? "border-accent/50 bg-accent/15 text-accent"
                    : "border-line bg-ink text-slate-400 hover:text-slate-200"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
          <button
            onClick={load}
            className="rounded-md border border-line bg-ink px-3 py-1 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            Refresh
          </button>
        </div>

        <div className="divide-y divide-line">
          {loading ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">Loading reminders...</div>
          ) : reminders.length === 0 ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">
              No reminders in this view.
            </div>
          ) : (
            reminders.map((r) => {
              const badge = STATUS_BADGE[r.status] || STATUS_BADGE.pending;
              return (
                <div key={r.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 hover:bg-ink/30">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${badge.cls}`}>
                        {badge.label}
                      </span>
                      <span className="text-sm font-medium text-slate-100">{r.title}</span>
                      {r.repeat !== "none" && (
                        <span className="rounded bg-ink px-1.5 py-0.5 text-[10px] text-slate-400 border border-line">
                          {REPEAT_LABEL[r.repeat] || r.repeat}
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-slate-400">
                      Due: {fmtTime(r.due_at)}
                      {r.notes ? ` · ${r.notes}` : ""}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {r.status !== "done" && (
                      <>
                        <button
                          disabled={busyId === r.id}
                          onClick={() => handleComplete(r.id)}
                          className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                        >
                          Done
                        </button>
                        <button
                          disabled={busyId === r.id}
                          onClick={() => handleSnooze(r.id, 15)}
                          className="rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                        >
                          Snooze 15m
                        </button>
                        <button
                          disabled={busyId === r.id}
                          onClick={() => handleSnooze(r.id, 60)}
                          className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs text-slate-300 hover:border-accent/40 disabled:opacity-50"
                        >
                          +1h
                        </button>
                      </>
                    )}
                    <button
                      disabled={busyId === r.id}
                      onClick={() => handleDelete(r.id)}
                      className="rounded-md border border-red-500/30 px-2.5 py-1 text-xs font-medium text-red-300 hover:bg-red-500/15 disabled:opacity-50"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
