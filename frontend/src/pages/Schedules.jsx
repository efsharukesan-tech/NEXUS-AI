import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";
import EventTriggers from "../components/EventTriggers";

const STATUS_BADGE = {
  pending: { label: "Pending", cls: "bg-slate-500/20 text-slate-300" },
  success: { label: "Success", cls: "bg-emerald-500/15 text-emerald-300" },
  awaiting_approval: { label: "Awaiting Approval", cls: "bg-amber-500/15 text-amber-300" },
  error: { label: "Error", cls: "bg-red-500/15 text-red-300" },
};

function StatusBadge({ status }) {
  const info = STATUS_BADGE[status] || STATUS_BADGE.pending;
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${info.cls}`}>
      {info.label}
    </span>
  );
}

function fmtTime(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function fmtCadence(schedule) {
  if (schedule.schedule_type === "daily") {
    return `Daily at ${schedule.time_of_day}`;
  }
  if (schedule.schedule_type === "weekdays") {
    return `Weekdays at ${schedule.time_of_day}`;
  }
  return `Every ${schedule.interval_minutes} min`;
}

const fieldClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

export default function Schedules() {
  const [routines, setRoutines] = useState([]);
  const [schedules, setSchedules] = useState([]);
  const [tab, setTab] = useState("schedules");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Create form state
  const [routineId, setRoutineId] = useState("");
  const [label, setLabel] = useState("");
  const [scheduleType, setScheduleType] = useState("daily");
  const [timeOfDay, setTimeOfDay] = useState("09:00");
  const [intervalMinutes, setIntervalMinutes] = useState("30");
  const [creating, setCreating] = useState(false);

  // Per-row action states
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    try {
      const [routineList, scheduleList] = await Promise.all([
        api.routines(),
        api.schedules(),
      ]);
      setRoutines(routineList);
      setSchedules(scheduleList);
      setRoutineId((prev) => prev || (routineList[0] ? String(routineList[0].id) : ""));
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

  const selectedRoutine = routines.find((r) => String(r.id) === String(routineId));

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!routineId) {
      setError("Select a Smart Routine to schedule.");
      return;
    }
    setCreating(true);
    setError("");
    setNotice("");
    try {
      const payload = {
        routine_id: Number(routineId),
        label: label.trim() || undefined,
        schedule_type: scheduleType,
        time_of_day: scheduleType === "interval" ? null : timeOfDay,
        interval_minutes: scheduleType === "interval" ? Number(intervalMinutes) : null,
        enabled: true,
      };
      const created = await api.createSchedule(payload);
      setNotice(`Scheduled "${created.label}" (${fmtCadence(created)}).`);
      setLabel("");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleToggle = async (schedule) => {
    setBusyId(schedule.id);
    setError("");
    setNotice("");
    try {
      const updated = await api.updateSchedule(schedule.id, { enabled: !schedule.enabled });
      setNotice(
        updated.enabled
          ? `Enabled "${updated.label}". Next run: ${fmtTime(updated.next_run_at)}.`
          : `Paused "${updated.label}".`
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (schedule) => {
    setBusyId(schedule.id);
    setError("");
    setNotice("");
    try {
      const res = await api.runScheduleNow(schedule.id);
      const status = res.schedule?.last_status;
      setNotice(
        status === "awaiting_approval"
          ? `"${schedule.label}" paused for approval (Level 2 safety gate). Approve it in Observability.`
          : `"${schedule.label}" finished with status: ${status}.`
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (schedule) => {
    setBusyId(schedule.id);
    setError("");
    setNotice("");
    try {
      await api.deleteSchedule(schedule.id);
      setNotice(`Deleted schedule "${schedule.label}".`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const activeCount = schedules.filter((s) => s.enabled).length;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">
            {tab === "schedules" ? "Automated Schedules" : "Event Triggers"}
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            {tab === "schedules"
              ? "Run Smart Routines automatically on a daily, weekday, or interval cadence. Unattended Level 2 steps always pause for your approval."
              : "Connect watchdog alerts, folder thresholds, and reminders to safety-gated actions."}
          </p>
        </div>
        <div className="flex items-center gap-1 rounded-lg border border-line bg-panel p-1">
          <button
            onClick={() => setTab("schedules")}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
              tab === "schedules" ? "bg-accent/15 text-accent" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Time Schedules
          </button>
          <button
            onClick={() => setTab("triggers")}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
              tab === "triggers" ? "bg-accent/15 text-accent" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Event Triggers
          </button>
        </div>
      </div>

      {tab === "triggers" ? (
        <EventTriggers />
      ) : (
        <>
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <span className={`h-2 w-2 rounded-full ${activeCount > 0 ? "bg-emerald-400" : "bg-slate-500"}`} />
            <span>{activeCount} active schedule{activeCount === 1 ? "" : "s"}</span>
          </div>

          <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {/* Create Schedule Form */}
      <form onSubmit={handleCreate} className="rounded-xl border border-line bg-panel p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
            Create Schedule
          </h2>
          <span className="rounded bg-accent/15 px-2 py-0.5 text-[11px] font-medium text-accent">
            Zero-Cost Asyncio
          </span>
        </div>

        <div className="grid gap-4 md:grid-cols-4">
          <div>
            <label className="mb-1 block text-xs text-slate-400">Smart Routine</label>
            <select
              value={routineId}
              onChange={(e) => setRoutineId(e.target.value)}
              className={fieldClass}
            >
              {routines.length === 0 ? (
                <option value="">No routines available</option>
              ) : (
                routines.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))
              )}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs text-slate-400">Label (optional)</label>
            <input
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder={selectedRoutine ? selectedRoutine.name : "Morning check"}
              maxLength={80}
              className={fieldClass}
            />
          </div>

          <div>
            <label className="mb-1 block text-xs text-slate-400">Cadence</label>
            <select
              value={scheduleType}
              onChange={(e) => setScheduleType(e.target.value)}
              className={fieldClass}
            >
              <option value="daily">Daily</option>
              <option value="weekdays">Weekdays (Mon–Fri)</option>
              <option value="interval">Every N min</option>
            </select>
          </div>

          <div>
            {scheduleType === "interval" ? (
              <>
                <label className="mb-1 block text-xs text-slate-400">Interval (minutes)</label>
                <input
                  type="number"
                  min={1}
                  max={10080}
                  value={intervalMinutes}
                  onChange={(e) => setIntervalMinutes(e.target.value)}
                  className={fieldClass}
                />
              </>
            ) : (
              <>
                <label className="mb-1 block text-xs text-slate-400">Time (local HH:MM)</label>
                <input
                  type="time"
                  value={timeOfDay}
                  onChange={(e) => setTimeOfDay(e.target.value)}
                  className={fieldClass}
                />
              </>
            )}
          </div>
        </div>

        {selectedRoutine?.level === "LEVEL_2_CONFIRMATION" && (
          <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
            This routine includes a Level 2 confirmation step. Scheduled runs will pause with status{" "}
            <strong>Awaiting Approval</strong> and never auto-approve unattended.
          </p>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={creating || !routineId}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
          >
            {creating ? "Creating..." : "Create Schedule"}
          </button>
        </div>
      </form>

      {/* Schedules List */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-white">Configured Schedules</h2>
            <p className="text-xs text-slate-400">
              Polled every 30 seconds by the FastAPI background loop with duplicate-run protection.
            </p>
          </div>
          <button
            onClick={load}
            className="rounded-md border border-line bg-ink px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            Refresh
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line bg-ink/60 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-5 py-3">Schedule</th>
                <th className="px-5 py-3">Routine</th>
                <th className="px-5 py-3">Cadence</th>
                <th className="px-5 py-3">Next Run</th>
                <th className="px-5 py-3">Last Status</th>
                <th className="px-5 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-sm text-slate-400">
                    Loading schedules...
                  </td>
                </tr>
              ) : schedules.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-sm text-slate-400">
                    No scheduled routines yet. Create one above.
                  </td>
                </tr>
              ) : (
                schedules.map((s) => (
                  <tr key={s.id} className="hover:bg-ink/30">
                    <td className="px-5 py-3">
                      <div className="font-medium text-slate-100">{s.label}</div>
                      {s.last_error && (
                        <div className="mt-0.5 max-w-xs truncate text-[11px] text-red-400" title={s.last_error}>
                          {s.last_error}
                        </div>
                      )}
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-300">{s.routine_name}</td>
                    <td className="px-5 py-3 text-xs text-slate-300">{fmtCadence(s)}</td>
                    <td className="px-5 py-3 text-xs text-slate-400">
                      {s.enabled ? fmtTime(s.next_run_at) : "Paused"}
                    </td>
                    <td className="px-5 py-3">
                      <StatusBadge status={s.last_status} />
                      {s.last_run_at && (
                        <div className="mt-0.5 text-[10px] text-slate-500">{fmtTime(s.last_run_at)}</div>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      <div className="flex items-center justify-end gap-2">
                        <button
                          onClick={() => handleToggle(s)}
                          disabled={busyId === s.id}
                          className={`rounded-md border px-2.5 py-1 text-xs font-medium transition disabled:opacity-50 ${
                            s.enabled
                              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                              : "border-line bg-ink text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          {s.enabled ? "On" : "Off"}
                        </button>
                        <button
                          onClick={() => handleRunNow(s)}
                          disabled={busyId === s.id}
                          className="rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent transition hover:bg-accent/20 disabled:opacity-50"
                        >
                          Run Now
                        </button>
                        <button
                          onClick={() => handleDelete(s)}
                          disabled={busyId === s.id}
                          className="rounded-md border border-red-500/30 px-2.5 py-1 text-xs font-medium text-red-300 transition hover:bg-red-500/15 disabled:opacity-50"
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
        </>
      )}
    </div>
  );
}
