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

const CLIP_KIND_LABELS = {
  python_traceback: "Python Traceback",
  js_error: "JS Error",
  powershell_error: "PowerShell Error",
  sql_error: "SQL Error",
  json_invalid: "Invalid JSON",
  json_valid: "Valid JSON",
  shell_command: "Shell Command",
  url: "URL",
  plain_text: "Plain Text",
};

const CLIP_KIND_BADGE = {
  python_traceback: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  js_error: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  powershell_error: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  sql_error: "bg-red-500/15 text-red-300 border-red-500/30",
  json_invalid: "bg-red-500/15 text-red-300 border-red-500/30",
  json_valid: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  shell_command: "bg-purple-500/15 text-purple-300 border-purple-500/30",
  url: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  plain_text: "bg-slate-500/20 text-slate-300 border-slate-500/30",
};

function clipboardDiagnosticsLine(ev) {
  const d = ev?.diagnostics || {};
  if (ev?.secret_detected || ev?.status === "blocked_secret") {
    return "Blocked & not stored — sensitive credential pattern detected";
  }
  const parts = [];
  if (d.file) parts.push(`File: ${d.file}`);
  if (d.line != null) parts.push(`Line: ${d.line}`);
  if (d.column != null) parts.push(`Col: ${d.column}`);
  if (d.kind === "json_invalid" && d.line != null && d.column != null) {
    parts.push(`Syntax error at ${d.line}:${d.column}`);
  }
  if (d.kind === "json_valid") parts.push(`Valid JSON ${d.json_type || ""} (${d.item_count ?? 0} item(s))`);
  if (d.warning) parts.push(d.warning);
  if (Array.isArray(d.risk_flags) && d.risk_flags.length > 0) {
    parts.push(`Risk: ${d.risk_flags.join(", ")}`);
  }
  if (d.hint) parts.push(d.hint);
  if (d.exception_type) parts.push(`Exception: ${d.exception_type}`);
  return parts.join(" · ");
}

function ClipboardWatchman() {
  const [settings, setSettings] = useState(null);
  const [events, setEvents] = useState([]);
  const [counts, setCounts] = useState({ pending: 0, blocked: 0 });
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [kindFilter, setKindFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [includeDismissed, setIncludeDismissed] = useState(false);

  const [pasteText, setPasteText] = useState("");
  const [saveOnAnalyze, setSaveOnAnalyze] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeResult, setAnalyzeResult] = useState(null);

  const [diagnoses, setDiagnoses] = useState({});
  const [formatted, setFormatted] = useState({});

  const loadEvents = useCallback(async () => {
    const res = await api.clipboardEvents({
      kind: kindFilter,
      status: statusFilter,
      includeDismissed,
      limit: 75,
    });
    setEvents(res.events || []);
    setCounts({
      pending: res.pending_count || 0,
      blocked: res.blocked_secret_count || 0,
    });
  }, [kindFilter, statusFilter, includeDismissed]);

  const loadAll = useCallback(async () => {
    try {
      const [settingsRes] = await Promise.all([api.clipboardSettings(), loadEvents()]);
      setSettings(settingsRes);
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [loadEvents]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleToggle = async (patch) => {
    setBusy("settings");
    setError("");
    setNotice("");
    try {
      const updated = await api.updateClipboardSettings(patch);
      setSettings(updated);
      setNotice(
        "enabled" in patch
          ? `Clipboard Watchman ${updated.enabled ? "enabled" : "disabled"} (still requires backend env gate to poll).`
          : "Clipboard settings updated."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  };

  const handleNumberSetting = async (field, rawValue) => {
    const value = Number(rawValue);
    if (!Number.isFinite(value) || !settings || value === settings[field]) return;
    await handleToggle({ [field]: Math.trunc(value) });
  };

  const handleAnalyze = async () => {
    if (!pasteText.trim()) {
      setError("Paste some text to analyze first.");
      return;
    }
    setAnalyzing(true);
    setError("");
    setNotice("");
    setAnalyzeResult(null);
    try {
      const res = await api.analyzeClipboard({ text: pasteText, save: saveOnAnalyze });
      setAnalyzeResult(res);
      if (saveOnAnalyze) {
        setNotice(
          res.duplicate
            ? "Duplicate snapshot already exists in events."
            : res.saved
              ? "Analysis saved to Detected Events."
              : "Analysis complete (not saved — see result)."
        );
        await loadEvents();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setAnalyzing(false);
    }
  };

  const runEventAction = async (key, fn, successMsg) => {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      const res = await fn();
      if (successMsg) setNotice(typeof successMsg === "function" ? successMsg(res) : successMsg);
      return res;
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy("");
    }
  };

  const handleDiagnose = async (id) => {
    const res = await runEventAction(`diag_${id}`, () => api.diagnoseClipboardEvent(id));
    if (res) setDiagnoses((prev) => ({ ...prev, [id]: res }));
  };

  const handleFormatJson = async (id) => {
    const res = await runEventAction(`json_${id}`, () => api.formatClipboardEventJson(id));
    if (res) setFormatted((prev) => ({ ...prev, [id]: res.formatted_json }));
  };

  const handleSaveInbox = async (id) => {
    await runEventAction(
      `inbox_${id}`,
      () => api.saveClipboardEventInbox(id),
      (res) =>
        res.already_saved
          ? "Already saved to Inbox."
          : res.indexed
            ? "Saved redacted snippet to Inbox and indexed in Local RAG."
            : "Saved redacted snippet to Inbox."
    );
    await loadEvents().catch(() => {});
  };

  const handleCopyPreview = async (ev) => {
    if (!ev.redacted_preview) {
      setError("No safe preview available to copy.");
      return;
    }
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(ev.redacted_preview);
        setNotice("Copied safe redacted preview to clipboard.");
      } else {
        setError("Browser clipboard is not available.");
      }
    } catch {
      setError("Could not access the browser clipboard.");
    }
  };

  const handleDismiss = async (id) => {
    await runEventAction(`dismiss_${id}`, () => api.dismissClipboardEvent(id), "Event dismissed.");
    await loadEvents().catch(() => {});
  };

  const handleDelete = async (id) => {
    await runEventAction(`delete_${id}`, () => api.deleteClipboardEvent(id), "Event deleted.");
    setDiagnoses((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    setFormatted((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    await loadEvents().catch(() => {});
  };

  const handlePurgeAll = async () => {
    const res = await runEventAction("purge", () => api.purgeClipboardEvents());
    if (res) {
      setDiagnoses({});
      setFormatted({});
      setNotice(`Purged ${res.purged} clipboard event(s).`);
      await loadEvents().catch(() => {});
    }
  };

  const watchOn = Boolean(settings?.enabled);
  const toastOn = Boolean(settings?.toast_enabled);

  return (
    <div className="space-y-6">
      <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {/* Opt-in gates + privacy note */}
      <div className="rounded-xl border border-line bg-panel p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-base font-semibold text-white">Clipboard Watchman</h2>
            <p className="mt-1 max-w-2xl text-xs text-slate-400">
              Privacy-first, opt-in companion. Off by default and double-gated: background watching requires
              both the <span className="font-mono text-slate-300">NEXUS_CLIPBOARD_WATCH_ENABLED=1</span> env
              flag and the toggle below; toasts also require{" "}
              <span className="font-mono text-slate-300">NEXUS_CLIPBOARD_TOAST=1</span> and the toast toggle.
              Raw clipboard content is never stored or logged — only a bounded, secret-masked preview is kept.
              Credential-like snapshots are blocked and store only rule labels.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              disabled={busy === "settings" || !settings}
              onClick={() => handleToggle({ enabled: !watchOn })}
              className={`rounded-md border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                watchOn
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : "border-line bg-ink text-slate-400"
              }`}
            >
              Watch: {watchOn ? "On" : "Off"}
            </button>
            <button
              disabled={busy === "settings" || !settings}
              onClick={() => handleToggle({ toast_enabled: !toastOn })}
              className={`rounded-md border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                toastOn
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-line bg-ink text-slate-400"
              }`}
            >
              Toast: {toastOn ? "On" : "Off"}
            </button>
          </div>
        </div>

        {settings && (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <label className="rounded-lg border border-line bg-ink px-3 py-2 text-xs text-slate-400">
              Poll interval (2–60s)
              <input
                type="number"
                min={2}
                max={60}
                defaultValue={settings.poll_interval_seconds}
                key={`poll_${settings.poll_interval_seconds}`}
                onBlur={(e) => handleNumberSetting("poll_interval_seconds", e.target.value)}
                className="mt-1 w-full bg-transparent font-mono text-sm text-slate-100 outline-none"
              />
            </label>
            <label className="rounded-lg border border-line bg-ink px-3 py-2 text-xs text-slate-400">
              Max chars (64–50000)
              <input
                type="number"
                min={64}
                max={50000}
                defaultValue={settings.max_chars}
                key={`max_${settings.max_chars}`}
                onBlur={(e) => handleNumberSetting("max_chars", e.target.value)}
                className="mt-1 w-full bg-transparent font-mono text-sm text-slate-100 outline-none"
              />
            </label>
            <label className="rounded-lg border border-line bg-ink px-3 py-2 text-xs text-slate-400">
              Retention hours (1–720)
              <input
                type="number"
                min={1}
                max={720}
                defaultValue={settings.retention_hours}
                key={`ret_${settings.retention_hours}`}
                onBlur={(e) => handleNumberSetting("retention_hours", e.target.value)}
                className="mt-1 w-full bg-transparent font-mono text-sm text-slate-100 outline-none"
              />
            </label>
            <div className="rounded-lg border border-line bg-ink px-3 py-2 text-xs text-slate-400">
              Ignored apps
              <div className="mt-1 truncate font-mono text-[11px] text-slate-300" title={(settings.ignored_apps || []).join(", ")}>
                {(settings.ignored_apps || []).join(", ") || "None"}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Manual Paste Analyzer */}
      <div className="rounded-xl border border-line bg-panel p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">Manual Paste Analyzer</h2>
            <p className="text-xs text-slate-400">
              Works even while watching is OFF. Deterministic, offline analysis; nothing is stored unless you
              save it.
            </p>
          </div>
          <label className="flex items-center gap-2 text-xs text-slate-400">
            <input
              type="checkbox"
              checked={saveOnAnalyze}
              onChange={(e) => setSaveOnAnalyze(e.target.checked)}
              className="accent-accent"
            />
            Also save to event list
          </label>
        </div>
        <textarea
          value={pasteText}
          onChange={(e) => setPasteText(e.target.value)}
          rows={5}
          placeholder="Paste a traceback, error output, JSON, shell command or URL..."
          className="w-full rounded-lg border border-line bg-ink px-3 py-2 font-mono text-xs text-slate-200 outline-none focus:border-accent"
        />
        <div className="flex items-center gap-2">
          <button
            disabled={analyzing}
            onClick={handleAnalyze}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
          >
            {analyzing ? "Analyzing..." : "Analyze"}
          </button>
          <button
            disabled={!pasteText}
            onClick={() => {
              setPasteText("");
              setAnalyzeResult(null);
            }}
            className="rounded-md border border-line bg-ink px-3 py-2 text-xs text-slate-300 hover:text-white disabled:opacity-40"
          >
            Clear
          </button>
        </div>

        {analyzeResult && (
          <div className="rounded-lg border border-line bg-ink/60 p-4 space-y-3">
            {analyzeResult.secret_detected ? (
              <div className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-300">
                <div className="font-semibold">Blocked — sensitive credential pattern detected</div>
                <div className="mt-1 text-xs text-red-200/80">
                  Labels: {(analyzeResult.secret_labels || []).join(", ") || "credential"} · No preview stored or shown.
                </div>
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                      CLIP_KIND_BADGE[analyzeResult.kind] || CLIP_KIND_BADGE.plain_text
                    }`}
                  >
                    {CLIP_KIND_LABELS[analyzeResult.kind] || analyzeResult.kind || "Skipped"}
                  </span>
                  <span className="text-sm font-medium text-slate-100">{analyzeResult.summary}</span>
                  {analyzeResult.duplicate && (
                    <span className="rounded bg-slate-600/25 px-1.5 py-0.5 text-[10px] text-slate-400">
                      Duplicate
                    </span>
                  )}
                </div>
                {analyzeResult.kind && (
                  <div className="text-xs text-slate-400">{clipboardDiagnosticsLine({ ...analyzeResult, status: "pending" })}</div>
                )}
                {analyzeResult.redacted_preview && (
                  <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-md border border-line bg-ink p-3 font-mono text-[11px] text-slate-300">
                    {analyzeResult.redacted_preview}
                  </pre>
                )}
                {analyzeResult.diagnostics?.suggested_actions?.length > 0 && (
                  <ul className="list-disc pl-5 text-xs text-slate-400">
                    {analyzeResult.diagnostics.suggested_actions.map((action, idx) => (
                      <li key={idx}>{action}</li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {/* Detected Events */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-white">Detected Events</h2>
            {counts.pending > 0 && (
              <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-medium text-amber-300">
                {counts.pending} pending
              </span>
            )}
            {counts.blocked > 0 && (
              <span className="rounded-full bg-red-500/20 px-2 py-0.5 text-xs font-medium text-red-300">
                {counts.blocked} blocked
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={kindFilter}
              onChange={(e) => setKindFilter(e.target.value)}
              className="rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent"
            >
              <option value="">All kinds</option>
              {Object.keys(CLIP_KIND_LABELS).map((kind) => (
                <option key={kind} value={kind}>
                  {CLIP_KIND_LABELS[kind]}
                </option>
              ))}
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent"
            >
              <option value="">All statuses</option>
              <option value="pending">Pending</option>
              <option value="dismissed">Dismissed</option>
              <option value="saved_to_inbox">Saved to Inbox</option>
              <option value="blocked_secret">Blocked Secret</option>
            </select>
            <button
              onClick={() => setIncludeDismissed((v) => !v)}
              className={`rounded-md border px-3 py-1.5 text-xs transition ${
                includeDismissed
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-line bg-ink text-slate-300 hover:text-white"
              }`}
            >
              {includeDismissed ? "Dismissed Included" : "Hide Dismissed"}
            </button>
            <button
              disabled={busy === "purge" || events.length === 0}
              onClick={handlePurgeAll}
              className="rounded-md border border-red-500/30 bg-red-500/10 px-3 py-1.5 text-xs font-medium text-red-300 hover:bg-red-500/20 disabled:opacity-40"
            >
              Purge All
            </button>
          </div>
        </div>

        <div className="divide-y divide-line">
          {loading ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">Loading clipboard events...</div>
          ) : events.length === 0 ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">
              No clipboard events recorded. Use the Manual Paste Analyzer or enable watching (opt-in, double-gated).
            </div>
          ) : (
            events.map((ev) => {
              const blocked = ev.secret_detected || ev.status === "blocked_secret";
              const diagLine = clipboardDiagnosticsLine(ev);
              const diagnosis = diagnoses[ev.id];
              const pretty = formatted[ev.id];
              return (
                <div key={ev.id} className="px-5 py-4 space-y-2 hover:bg-ink/30">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                            blocked
                              ? "bg-red-500/15 text-red-300 border-red-500/30"
                              : CLIP_KIND_BADGE[ev.kind] || CLIP_KIND_BADGE.plain_text
                          }`}
                        >
                          {blocked ? "Blocked Secret" : CLIP_KIND_LABELS[ev.kind] || ev.kind}
                        </span>
                        {blocked && (
                          <span className="rounded border border-red-500/30 bg-red-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-red-300">
                            BLOCKED
                          </span>
                        )}
                        <span className="text-sm font-medium text-slate-100 break-words">{ev.summary}</span>
                        {ev.status === "saved_to_inbox" && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            Saved to Inbox
                          </span>
                        )}
                        {ev.status === "dismissed" && (
                          <span className="rounded bg-slate-600/25 px-1.5 py-0.5 text-[10px] text-slate-400">
                            Dismissed
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {fmtTime(ev.created_at)}
                        {ev.expires_at ? ` · Expires ${fmtTime(ev.expires_at)}` : ""}
                        {ev.secret_labels?.length ? ` · Labels: ${ev.secret_labels.join(", ")}` : ""}
                      </div>
                      {diagLine && <div className="text-xs text-slate-400">{diagLine}</div>}
                    </div>

                    <div className="flex flex-wrap items-center justify-end gap-1.5">
                      {blocked ? (
                        <span className="text-[11px] text-red-300/80">
                          Sensitive content blocked — no preview, diagnosis or Inbox/RAG export.
                        </span>
                      ) : (
                        <>
                          <button
                            disabled={busy === `diag_${ev.id}`}
                            onClick={() => handleDiagnose(ev.id)}
                            className="rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                          >
                            Diagnose
                          </button>
                          {ev.kind === "json_valid" && (
                            <button
                              disabled={busy === `json_${ev.id}`}
                              onClick={() => handleFormatJson(ev.id)}
                              className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs text-slate-200 hover:border-accent/40 hover:text-white disabled:opacity-50"
                            >
                              Format JSON
                            </button>
                          )}
                          <button
                            disabled={busy === `inbox_${ev.id}` || !ev.redacted_preview}
                            onClick={() => handleSaveInbox(ev.id)}
                            className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                          >
                            Save to Inbox (RAG)
                          </button>
                          <button
                            disabled={!ev.redacted_preview}
                            onClick={() => handleCopyPreview(ev)}
                            className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs text-slate-200 hover:border-accent/40 hover:text-white disabled:opacity-50"
                          >
                            Copy Safe Preview
                          </button>
                        </>
                      )}
                      <button
                        disabled={busy === `dismiss_${ev.id}` || ev.status === "dismissed"}
                        onClick={() => handleDismiss(ev.id)}
                        className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs text-slate-300 hover:text-white disabled:opacity-40"
                      >
                        Dismiss
                      </button>
                      <button
                        disabled={busy === `delete_${ev.id}`}
                        onClick={() => handleDelete(ev.id)}
                        className="rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-xs text-red-300 hover:bg-red-500/20 disabled:opacity-40"
                      >
                        Delete
                      </button>
                    </div>
                  </div>

                  {!blocked && ev.redacted_preview && (
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-md border border-line bg-ink p-2.5 font-mono text-[11px] text-slate-400">
                      {ev.redacted_preview}
                    </pre>
                  )}

                  {diagnosis && (
                    <div className="rounded-md border border-accent/25 bg-accent/5 p-3 text-xs text-slate-300 space-y-1">
                      <div className="font-semibold text-accent">
                        Diagnosis {diagnosis.used_ai ? "(with AI enrichment)" : "(offline)"}
                      </div>
                      <div>{diagnosis.diagnosis}</div>
                      {diagnosis.hints?.length > 0 && (
                        <ul className="list-disc pl-5 text-slate-400">
                          {diagnosis.hints.map((hint, idx) => (
                            <li key={idx}>{hint}</li>
                          ))}
                        </ul>
                      )}
                      {diagnosis.ai_explanation && (
                        <div className="mt-1 border-t border-line pt-1 text-slate-300">{diagnosis.ai_explanation}</div>
                      )}
                    </div>
                  )}

                  {pretty && (
                    <div className="space-y-1">
                      <div className="text-[11px] font-medium text-slate-400">Formatted redacted JSON</div>
                      <pre className="max-h-64 overflow-auto rounded-md border border-line bg-ink p-2.5 font-mono text-[11px] text-slate-300">
                        {pretty}
                      </pre>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}

export default function Alerts({ onCountChange }) {
  const [view, setView] = useState("watchdog");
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
          <h1 className="text-2xl font-semibold text-white">
            {view === "clipboard" ? "Clipboard Watchman" : "System Alerts & Watchdog"}
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            {view === "clipboard"
              ? "Opt-in, privacy-first clipboard error detection with secret blocking and offline diagnostics."
              : "Proactive threshold monitoring with cooldown deduplication, Windows toast alerts, and acknowledgment tracking."}
          </p>
        </div>
        {view === "watchdog" && (
          <button
            onClick={handleCheckNow}
            disabled={checking}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
          >
            {checking ? "Checking..." : "Check Now"}
          </button>
        )}
      </div>

      {/* Segmented view toggle: existing Alerts page hosts the compact Clipboard Watchman */}
      <div className="inline-flex rounded-lg border border-line bg-panel p-1">
        <button
          onClick={() => setView("watchdog")}
          className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
            view === "watchdog" ? "bg-accent text-ink" : "text-slate-400 hover:text-white"
          }`}
        >
          System Watchdog
        </button>
        <button
          onClick={() => setView("clipboard")}
          className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
            view === "clipboard" ? "bg-accent text-ink" : "text-slate-400 hover:text-white"
          }`}
        >
          Clipboard Watchman
        </button>
      </div>

      {view === "clipboard" ? (
        <ClipboardWatchman />
      ) : (
        <>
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
        </>
      )}
    </div>
  );
}
