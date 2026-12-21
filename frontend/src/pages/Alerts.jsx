import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const METRIC_LABELS = {
  cpu_percent: "CPU Usage",
  memory_percent: "Memory Usage",
  disk_percent: "Disk Usage",
  battery_percent: "Battery Level",
};

const SEVERITY_BADGE = {
  critical: "bg-red-500/20 text-red-300 border-red-500/30",
  warning: "bg-amber-500/15 text-amber-300 border-amber-500/30",
};

function fmtTime(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function SnapshotCard({ label, value, sub }) {
  return (
    <div className="rounded-xl border border-line bg-panel px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-white">{value}</div>
      {sub && <div className="text-[11px] text-slate-400">{sub}</div>}
    </div>
  );
}

function RuleRow({ rule, busy, onSave }) {
  const [threshold, setThreshold] = useState(String(rule.threshold));
  const [cooldown, setCooldown] = useState(String(rule.cooldown_minutes));
  const [severity, setSeverity] = useState(rule.severity);

  useEffect(() => {
    setThreshold(String(rule.threshold));
    setCooldown(String(rule.cooldown_minutes));
    setSeverity(rule.severity);
  }, [rule]);

  const dirty =
    Number(threshold) !== rule.threshold ||
    Number(cooldown) !== rule.cooldown_minutes ||
    severity !== rule.severity;

  return (
    <tr className="hover:bg-ink/30">
      <td className="px-5 py-3">
        <div className="font-medium text-slate-100">{METRIC_LABELS[rule.metric] || rule.metric}</div>
        <div className="text-[11px] text-slate-500">
          {rule.metric === "battery_percent" ? "Triggers when discharging" : `Operator: ${rule.operator}`}
        </div>
      </td>
      <td className="px-5 py-3">
        <div className="flex items-center gap-1.5">
          <span className="font-mono text-xs text-slate-400">{rule.operator}</span>
          <input
            type="number"
            min={1}
            max={100}
            step={1}
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            className="w-20 rounded-md border border-line bg-ink px-2 py-1 text-xs text-slate-200 outline-none focus:border-accent"
          />
          <span className="text-xs text-slate-400">%</span>
        </div>
      </td>
      <td className="px-5 py-3">
        <div className="flex items-center gap-1.5">
          <input
            type="number"
            min={1}
            max={1440}
            value={cooldown}
            onChange={(e) => setCooldown(e.target.value)}
            className="w-20 rounded-md border border-line bg-ink px-2 py-1 text-xs text-slate-200 outline-none focus:border-accent"
          />
          <span className="text-xs text-slate-400">min</span>
        </div>
      </td>
      <td className="px-5 py-3">
        <select
          value={severity}
          onChange={(e) => setSeverity(e.target.value)}
          className="rounded-md border border-line bg-ink px-2 py-1 text-xs text-slate-200 outline-none focus:border-accent"
        >
          <option value="warning">Warning</option>
          <option value="critical">Critical</option>
        </select>
      </td>
      <td className="px-5 py-3">
        <button
          disabled={busy}
          onClick={() => onSave(rule.id, { desktop_notify: !rule.desktop_notify })}
          className={`rounded-md border px-2.5 py-1 text-xs font-medium transition disabled:opacity-50 ${
            rule.desktop_notify
              ? "border-accent/40 bg-accent/10 text-accent"
              : "border-line bg-ink text-slate-400"
          }`}
        >
          {rule.desktop_notify ? "Toast On" : "Toast Off"}
        </button>
      </td>
      <td className="px-5 py-3">
        <div className="flex items-center justify-end gap-2">
          {dirty && (
            <button
              disabled={busy}
              onClick={() =>
                onSave(rule.id, {
                  threshold: Number(threshold),
                  cooldown_minutes: Number(cooldown),
                  severity,
                })
              }
              className="rounded-md bg-accent px-2.5 py-1 text-xs font-semibold text-ink hover:opacity-90 disabled:opacity-50"
            >
              Save
            </button>
          )}
          <button
            disabled={busy}
            onClick={() => onSave(rule.id, { enabled: !rule.enabled })}
            className={`rounded-md border px-2.5 py-1 text-xs font-medium transition disabled:opacity-50 ${
              rule.enabled
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                : "border-line bg-ink text-slate-400"
            }`}
          >
            {rule.enabled ? "On" : "Off"}
          </button>
        </div>
      </td>
    </tr>
  );
}

export default function Alerts({ onCountChange }) {
  const [rules, setRules] = useState([]);
  const [events, setEvents] = useState([]);
  const [unackCount, setUnackCount] = useState(0);
  const [snapshot, setSnapshot] = useState(null);
  const [unackOnly, setUnackOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      const [rulesRes, eventsRes, sysRes] = await Promise.all([
        api.alertRules(),
        api.alertEvents({ unacknowledgedOnly: unackOnly, limit: 50 }),
        api.status().catch(() => null),
      ]);
      setRules(rulesRes);
      setEvents(eventsRes.events || []);
      setUnackCount(eventsRes.unacknowledged_count || 0);
      if (onCountChange) onCountChange(eventsRes.unacknowledged_count || 0);
      if (sysRes) {
        setSnapshot((prev) =>
          prev
            ? {
                ...prev,
                cpu_percent: sysRes.cpu_percent,
                memory_percent: sysRes.memory_percent,
              }
            : {
                cpu_percent: sysRes.cpu_percent,
                memory_percent: sysRes.memory_percent,
                disk_percent: null,
                battery_percent: null,
                battery_plugged: null,
              }
        );
      }
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [unackOnly, onCountChange]);

  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  const handleCheckNow = async () => {
    setChecking(true);
    setError("");
    setNotice("");
    try {
      const res = await api.checkAlertsNow();
      setSnapshot(res.snapshot);
      setUnackCount(res.unacknowledged_count || 0);
      if (onCountChange) onCountChange(res.unacknowledged_count || 0);
      setNotice(
        res.new_alerts.length > 0
          ? `Watchdog triggered ${res.new_alerts.length} new alert(s).`
          : "All system metrics are within thresholds (or in cooldown)."
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setChecking(false);
    }
  };

  const handleSaveRule = async (ruleId, patch) => {
    setBusyId(`rule_${ruleId}`);
    setError("");
    setNotice("");
    try {
      await api.updateAlertRule(ruleId, patch);
      setNotice("Alert rule updated.");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleAck = async (eventId) => {
    setBusyId(`ev_${eventId}`);
    setError("");
    try {
      await api.acknowledgeAlert(eventId);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleAckAll = async () => {
    setBusyId("ack_all");
    setError("");
    setNotice("");
    try {
      const res = await api.acknowledgeAllAlerts();
      setNotice(`Acknowledged ${res.acknowledged_count} alert(s).`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const batteryVal =
    snapshot?.battery_percent != null ? `${Math.round(snapshot.battery_percent)}%` : "—";
  const batterySub =
    snapshot?.battery_percent != null
      ? snapshot.battery_plugged
        ? "Charging / AC"
        : "Discharging"
      : "Click Check Now";

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">System Alerts & Watchdog</h1>
          <p className="mt-1 text-sm text-slate-400">
            Proactive threshold monitoring with cooldown deduplication, Windows toast alerts, and acknowledgment tracking.
          </p>
        </div>
        <button
          onClick={handleCheckNow}
          disabled={checking}
          className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
        >
          {checking ? "Checking..." : "Check Now"}
        </button>
      </div>

      <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {/* Health Snapshot Strip */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <SnapshotCard
          label="CPU"
          value={snapshot?.cpu_percent != null ? `${Math.round(snapshot.cpu_percent)}%` : "—"}
        />
        <SnapshotCard
          label="Memory"
          value={snapshot?.memory_percent != null ? `${Math.round(snapshot.memory_percent)}%` : "—"}
        />
        <SnapshotCard
          label="Disk"
          value={snapshot?.disk_percent != null ? `${Math.round(snapshot.disk_percent)}%` : "—"}
          sub={snapshot?.disk_percent == null ? "Click Check Now" : "Primary drive"}
        />
        <SnapshotCard label="Battery" value={batteryVal} sub={batterySub} />
      </div>

      {/* Alert Events List */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-white">Alert Events</h2>
            {unackCount > 0 && (
              <span className="rounded-full bg-red-500/20 px-2 py-0.5 text-xs font-medium text-red-300">
                {unackCount} open
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setUnackOnly((v) => !v)}
              className={`rounded-md border px-3 py-1.5 text-xs transition ${
                unackOnly
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-line bg-ink text-slate-300 hover:text-white"
              }`}
            >
              {unackOnly ? "Open Only" : "Show All"}
            </button>
            <button
              onClick={handleAckAll}
              disabled={busyId === "ack_all" || unackCount === 0}
              className="rounded-md border border-line bg-ink px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-emerald-500/40 hover:text-emerald-300 disabled:opacity-40"
            >
              Acknowledge All
            </button>
          </div>
        </div>

        <div className="divide-y divide-line">
          {loading ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">Loading alerts...</div>
          ) : events.length === 0 ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">
              {unackOnly ? "No unacknowledged alerts." : "No alert events recorded yet."}
            </div>
          ) : (
            events.map((ev) => (
              <div key={ev.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 hover:bg-ink/30">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                        SEVERITY_BADGE[ev.severity] || SEVERITY_BADGE.warning
                      }`}
                    >
                      {ev.severity}
                    </span>
                    <span className="text-sm font-medium text-slate-100">{ev.message}</span>
                    {ev.acknowledged && (
                      <span className="rounded bg-slate-600/25 px-1.5 py-0.5 text-[10px] text-slate-400">
                        Acknowledged
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {fmtTime(ev.created_at)} · Observed {ev.observed_value.toFixed(1)}%
                    {ev.notified_desktop ? " · Desktop toast sent" : ""}
                  </div>
                </div>
                {!ev.acknowledged && (
                  <button
                    disabled={busyId === `ev_${ev.id}`}
                    onClick={() => handleAck(ev.id)}
                    className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                  >
                    Acknowledge
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Threshold Rules Table */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="border-b border-line px-5 py-4">
          <h2 className="text-base font-semibold text-white">Threshold Rules</h2>
          <p className="text-xs text-slate-400">
            Polled every 60 seconds in the background. Cooldown prevents repeated notifications during sustained spikes.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line bg-ink/60 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-5 py-3">Metric</th>
                <th className="px-5 py-3">Threshold</th>
                <th className="px-5 py-3">Cooldown</th>
                <th className="px-5 py-3">Severity</th>
                <th className="px-5 py-3">Desktop Toast</th>
                <th className="px-5 py-3 text-right">Status / Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rules.map((r) => (
                <RuleRow
                  key={r.id}
                  rule={r}
                  busy={busyId === `rule_${r.id}`}
                  onSave={handleSaveRule}
                />
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
