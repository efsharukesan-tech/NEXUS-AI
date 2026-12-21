import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";

const TOKEN_KEY = "nexus_remote_token";
const DEVICE_KEY = "nexus_remote_device";

function MetricPill({ label, value, sub }) {
  return (
    <div className="rounded-xl border border-line bg-panel px-3 py-2.5 text-center">
      <div className="text-[10px] font-medium uppercase tracking-wider text-slate-400">
        {label}
      </div>
      <div className="mt-0.5 text-base font-semibold text-white">{value}</div>
      {sub && <div className="text-[10px] text-slate-400">{sub}</div>}
    </div>
  );
}

function ApprovalCard({ pending, busy, onDecision }) {
  if (!pending) return null;
  return (
    <div className="mt-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-300">
          Approval Required (Level 2)
        </span>
        <span className="rounded bg-ink/70 px-2 py-0.5 font-mono text-[10px] text-slate-300">
          {pending.action}
        </span>
      </div>
      <p className="text-sm text-slate-100 leading-snug">{pending.description}</p>
      <div className="grid grid-cols-2 gap-2.5">
        <button
          disabled={busy}
          onClick={() => onDecision(pending.confirmation_id, true)}
          className="rounded-lg bg-emerald-500 px-3 py-3 text-sm font-semibold text-ink active:scale-[0.98] disabled:opacity-50"
        >
          {busy ? "Working..." : "Approve"}
        </button>
        <button
          disabled={busy}
          onClick={() => onDecision(pending.confirmation_id, false)}
          className="rounded-lg border border-red-500/50 bg-red-500/15 px-3 py-3 text-sm font-semibold text-red-200 active:scale-[0.98] disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

export default function MobileCompanion() {
  const [token, setToken] = useState(() => {
    try {
      return window.localStorage.getItem(TOKEN_KEY) || "";
    } catch {
      return "";
    }
  });
  const [deviceName, setDeviceName] = useState(() => {
    try {
      return window.localStorage.getItem(DEVICE_KEY) || "";
    } catch {
      return "";
    }
  });

  // Pairing state
  const [pairName, setPairName] = useState("");
  const [pairCode, setPairCode] = useState("");
  const [pairingBusy, setPairingBusy] = useState(false);

  // Connected state
  const [statusData, setStatusData] = useState(null);
  const [error, setError] = useState("");
  const [routineBusyId, setRoutineBusyId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [confirmBusyId, setConfirmBusyId] = useState(null);
  const [captureText, setCaptureText] = useState("");
  const [captureBusy, setCaptureBusy] = useState(false);
  const [captureNotice, setCaptureNotice] = useState("");
  const [confirmPreviewId, setConfirmPreviewId] = useState(null);
  const [applyingPreviewId, setApplyingPreviewId] = useState(null);
  const [previewNotice, setPreviewNotice] = useState("");
  const bottomRef = useRef(null);

  const disconnect = useCallback((reason = "") => {
    setToken("");
    setStatusData(null);
    setMessages([]);
    setDraft("");
    setCaptureText("");
    setCaptureNotice("");
    setCaptureBusy(false);
    try {
      window.localStorage.removeItem(TOKEN_KEY);
    } catch {}
    if (reason) setError(reason);
  }, []);

  const loadStatus = useCallback(async () => {
    if (!token) return;
    try {
      const data = await api.remoteStatus(token);
      setStatusData(data);
      setDeviceName(data.device_name || deviceName);
      setError("");
    } catch (err) {
      if (err.status === 401) {
        disconnect("Session revoked or expired. Please pair again.");
      } else {
        setError(err.message);
      }
    }
  }, [token, deviceName, disconnect]);

  useEffect(() => {
    if (!token) return undefined;
    loadStatus();
    const timer = setInterval(loadStatus, 10000);
    return () => clearInterval(timer);
  }, [token, loadStatus]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, chatBusy]);

  const handlePair = async (e) => {
    e.preventDefault();
    const cleanName = pairName.trim();
    const cleanCode = pairCode.replace(/\D/g, "").slice(0, 6);
    if (!cleanName) {
      setError("Enter a device name.");
      return;
    }
    if (cleanCode.length !== 6) {
      setError("Enter the 6-digit pairing PIN from your laptop.");
      return;
    }
    setPairingBusy(true);
    setError("");
    try {
      const res = await api.remotePairVerify(cleanCode, cleanName);
      setToken(res.token);
      setDeviceName(res.device_name);
      try {
        window.localStorage.setItem(TOKEN_KEY, res.token);
        window.localStorage.setItem(DEVICE_KEY, res.device_name);
      } catch {}
      setPairCode("");
    } catch (err) {
      setError(err.message);
    } finally {
      setPairingBusy(false);
    }
  };

  const handleRunRoutine = async (routine) => {
    setRoutineBusyId(routine.id);
    setError("");
    try {
      const exec = await api.remoteRunRoutine(token, routine.id);
      const summary =
        exec.status === "waiting_for_approval"
          ? `Routine "${routine.name}" paused for your approval.`
          : `Routine "${routine.name}" finished (${exec.status}).`;
      setMessages((prev) => [
        ...prev,
        {
          id: `r_${Date.now()}`,
          role: "assistant",
          content: summary,
          status: exec.status,
          pending: exec.pending_action || null,
        },
      ]);
    } catch (err) {
      if (err.status === 401) disconnect("Session revoked or expired. Please pair again.");
      else setError(err.message);
    } finally {
      setRoutineBusyId(null);
    }
  };

  const handleSendChat = async (e) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || chatBusy) return;
    setDraft("");
    setError("");
    setMessages((prev) => [...prev, { id: `u_${Date.now()}`, role: "user", content: text }]);
    setChatBusy(true);
    try {
      const res = await api.remoteChat(token, text);
      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}`,
          role: "assistant",
          content: res.reply,
          status: res.status,
          pending: res.pending_action || null,
        },
      ]);
    } catch (err) {
      if (err.status === 401) disconnect("Session revoked or expired. Please pair again.");
      else setError(err.message);
    } finally {
      setChatBusy(false);
    }
  };

  const handleCapture = async (e) => {
    e.preventDefault();
    const text = captureText.trim();
    if (!text || captureBusy) return;
    setCaptureBusy(true);
    setCaptureNotice("");
    setError("");
    try {
      const created = await api.remoteCapture(token, { content: text });
      setCaptureText("");
      setCaptureNotice(
        `Saved to Inbox & indexed in Knowledge: ${created.title}`
      );
      await loadStatus();
    } catch (err) {
      if (err.status === 401) disconnect("Session revoked or expired. Please pair again.");
      else setError(err.message);
    } finally {
      setCaptureBusy(false);
    }
  };

  const handleDecision = async (confirmationId, confirmed) => {
    setConfirmBusyId(confirmationId);
    setError("");
    try {
      const res = await api.remoteConfirm(token, confirmationId, confirmed);
      setMessages((prev) =>
        prev
          .map((m) =>
            m.pending?.confirmation_id === confirmationId ? { ...m, pending: null } : m
          )
          .concat({
            id: `c_${Date.now()}`,
            role: "assistant",
            content: res.message,
            status: res.status,
            pending: res.pending_action || null,
          })
      );
    } catch (err) {
      if (err.status === 401) disconnect("Session revoked or expired. Please pair again.");
      else setError(err.message);
    } finally {
      setConfirmBusyId(null);
    }
  };

  // ---------------- Unpaired View ----------------
  if (!token) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-ink px-4 py-8">
        <div className="w-full max-w-sm rounded-2xl border border-line bg-panel p-6 space-y-6">
          <div className="text-center space-y-1.5">
            <div className="text-2xl font-bold tracking-wide text-white">
              NEXUS <span className="text-accent">AI</span>
            </div>
            <p className="text-xs uppercase tracking-widest text-slate-400">
              Mobile Companion
            </p>
          </div>

          {error && (
            <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-300">
              {error}
            </div>
          )}

          <form onSubmit={handlePair} className="space-y-4">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Device Name
              </label>
              <input
                type="text"
                value={pairName}
                onChange={(e) => setPairName(e.target.value)}
                placeholder="e.g. Sharuk's Phone"
                maxLength={80}
                className="w-full rounded-xl border border-line bg-ink px-4 py-3 text-base text-white outline-none focus:border-accent"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                6-Digit Pairing PIN
              </label>
              <input
                type="text"
                inputMode="numeric"
                pattern="[0-9]*"
                autoComplete="one-time-code"
                value={pairCode}
                onChange={(e) => setPairCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                placeholder="000000"
                className="w-full rounded-xl border border-line bg-ink px-4 py-3 text-center font-mono text-2xl tracking-[0.35em] text-white outline-none focus:border-accent"
              />
            </div>
            <button
              type="submit"
              disabled={pairingBusy}
              className="w-full rounded-xl bg-accent py-3.5 text-base font-semibold text-ink active:scale-[0.98] disabled:opacity-50"
            >
              {pairingBusy ? "Pairing..." : "Pair Device"}
            </button>
          </form>

          <p className="text-center text-xs text-slate-500">
            Open the <span className="text-slate-300">Remote</span> tab on your laptop to generate a single-use PIN.
          </p>
        </div>
      </div>
    );
  }

  // ---------------- Paired View ----------------
  const routines = statusData?.routines || [];
  const batteryText =
    statusData?.battery_percent != null
      ? `${Math.round(statusData.battery_percent)}%`
      : "AC";
  const batterySub =
    statusData?.battery_percent != null
      ? statusData.battery_plugged
        ? "Charging"
        : "Battery"
      : "No battery";

  return (
    <div className="mx-auto flex min-h-screen max-w-lg flex-col bg-ink">
      {/* Header */}
      <header className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-panel/95 px-4 py-3 backdrop-blur">
        <div>
          <div className="text-base font-semibold tracking-wide text-white">
            NEXUS <span className="text-accent">AI</span>
          </div>
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            <span className="truncate max-w-[180px]">{deviceName || "Paired Device"}</span>
          </div>
        </div>
        <button
          onClick={() => disconnect("")}
          className="rounded-lg border border-line bg-ink px-3 py-2 text-xs font-medium text-slate-300 active:bg-line"
        >
          Disconnect
        </button>
      </header>

      <main className="flex-1 space-y-5 px-4 py-4 pb-28">
        {error && (
          <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-300">
            {error}
          </div>
        )}

        {statusData?.unacknowledged_alerts_count > 0 && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
            <div className="font-semibold">
              {statusData.unacknowledged_alerts_count} Active System Alert
              {statusData.unacknowledged_alerts_count === 1 ? "" : "s"}
            </div>
            {statusData.active_alerts?.[0]?.message && (
              <div className="mt-0.5 text-amber-100/90">
                {statusData.active_alerts[0].message}
              </div>
            )}
          </div>
        )}

        {(statusData?.due_reminders_count > 0 || (statusData?.upcoming_reminders?.length || 0) > 0) && (
          <div className="rounded-xl border border-accent/30 bg-accent/10 px-3.5 py-2.5 text-xs text-slate-100">
            <div className="font-semibold text-accent">
              Today&apos;s Briefing · {statusData.due_reminders_count || 0} due reminder
              {statusData.due_reminders_count === 1 ? "" : "s"}
            </div>
            {statusData.upcoming_reminders?.[0]?.title && (
              <div className="mt-0.5 text-slate-200">
                Next: {statusData.upcoming_reminders[0].title}
              </div>
            )}
          </div>
        )}

        {previewNotice && (
          <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
            {previewNotice}
          </div>
        )}

        {(statusData?.pending_organizer_previews?.length || 0) > 0 && (
          <div className="rounded-xl border border-amber-500/40 bg-panel p-3.5 space-y-2.5">
            <div className="text-xs font-semibold uppercase tracking-wide text-amber-300">
              Pending Organizer Preview
            </div>
            {statusData.pending_organizer_previews.map((p) => (
              <div key={p.id} className="space-y-2 rounded-lg border border-line bg-ink p-2.5 text-xs">
                <div className="truncate font-mono text-slate-300">{p.source_dir}</div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-slate-400">{p.planned_count} planned move(s)</span>
                  {confirmPreviewId === p.id ? (
                    <div className="flex items-center gap-1.5">
                      <button
                        disabled={applyingPreviewId === p.id}
                        onClick={async () => {
                          setApplyingPreviewId(p.id);
                          setError("");
                          try {
                            const res = await api.remoteApplyOrganizerRun(token, p.id);
                            setPreviewNotice(`Moved ${res.moved_count} file(s).`);
                            setConfirmPreviewId(null);
                            await loadStatus();
                          } catch (err) {
                            if (err.status === 401) disconnect("Session revoked or expired. Please pair again.");
                            else setError(err.message);
                          } finally {
                            setApplyingPreviewId(null);
                          }
                        }}
                        className="rounded-md bg-emerald-500 px-2.5 py-1 text-[11px] font-semibold text-ink disabled:opacity-50"
                      >
                        {applyingPreviewId === p.id ? "Moving..." : `Confirm Move ${p.planned_count}`}
                      </button>
                      <button
                        onClick={() => setConfirmPreviewId(null)}
                        className="rounded-md border border-line px-2 py-1 text-[11px] text-slate-300"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      onClick={() => setConfirmPreviewId(p.id)}
                      className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-300"
                    >
                      Approve &amp; Move {p.planned_count} Files
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Quick Capture Card */}
        <section className="rounded-xl border border-line bg-panel p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              Quick Capture
            </h2>
            <span className="text-[10px] text-slate-500">
              {statusData?.captures_count || 0} in Inbox
            </span>
          </div>
          <form onSubmit={handleCapture} className="flex items-end gap-2">
            <textarea
              value={captureText}
              onChange={(e) => {
                setCaptureText(e.target.value);
                if (captureNotice) setCaptureNotice("");
              }}
              rows={2}
              maxLength={20000}
              placeholder="Drop a note, link or #idea..."
              aria-label="Quick capture note, link or idea"
              className="min-w-0 flex-1 resize-none rounded-xl border border-line bg-ink px-3 py-2.5 text-sm text-white outline-none focus:border-accent"
            />
            <button
              type="submit"
              disabled={captureBusy || !captureText.trim()}
              className="rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-ink active:scale-[0.98] disabled:opacity-40"
            >
              {captureBusy ? "Saving..." : "Save"}
            </button>
          </form>
          {captureNotice && (
            <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-2 text-[11px] text-emerald-300">
              {captureNotice}
            </div>
          )}
          <p className="text-[10px] leading-relaxed text-slate-500">
            Notes, links, snippets and ideas are auto-classified, tagged and indexed into your Local
            Knowledge base.
          </p>
        </section>

        {/* Live System Status Bar */}
        <section>
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              System Status
            </h2>
            <button
              onClick={loadStatus}
              className="text-xs text-accent"
            >
              Refresh
            </button>
          </div>
          <div className="grid grid-cols-4 gap-2">
            <MetricPill
              label="CPU"
              value={statusData ? `${Math.round(statusData.cpu_percent)}%` : "—"}
            />
            <MetricPill
              label="RAM"
              value={statusData ? `${Math.round(statusData.memory_percent)}%` : "—"}
            />
            <MetricPill
              label="Disk"
              value={statusData ? `${Math.round(statusData.disk_percent)}%` : "—"}
            />
            <MetricPill label="Power" value={statusData ? batteryText : "—"} sub={statusData ? batterySub : ""} />
          </div>
        </section>

        {/* Smart Routines Grid */}
        <section>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
            1-Click Smart Routines
          </h2>
          {routines.length === 0 ? (
            <div className="rounded-xl border border-line bg-panel px-4 py-4 text-center text-xs text-slate-400">
              {statusData ? "No routines configured yet." : "Loading routines..."}
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2.5">
              {routines.map((r) => (
                <button
                  key={r.id}
                  onClick={() => handleRunRoutine(r)}
                  disabled={routineBusyId === r.id}
                  className="flex flex-col items-start rounded-xl border border-line bg-panel p-3.5 text-left transition active:scale-[0.98] hover:border-accent/50 disabled:opacity-50"
                >
                  <span className="text-sm font-semibold text-white line-clamp-1">
                    {r.name}
                  </span>
                  <span className="mt-1 text-[11px] text-slate-400">
                    {routineBusyId === r.id
                      ? "Running..."
                      : `${r.step_count} step${r.step_count === 1 ? "" : "s"} · ${
                          r.level === "LEVEL_2_CONFIRM" ? "Needs approval" : "Auto-run"
                        }`}
                  </span>
                </button>
              ))}
            </div>
          )}
        </section>

        {/* Quick AI Chat Feed */}
        <section className="space-y-2.5">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
            Quick AI Chat
          </h2>
          {messages.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line bg-panel/50 px-4 py-6 text-center text-xs text-slate-400">
              Ask NEXUS to check system health, search your notes, or run a safe command.
            </div>
          ) : (
            messages.map((m) => (
              <div
                key={m.id}
                className={`rounded-2xl px-4 py-3 text-sm ${
                  m.role === "user"
                    ? "ml-8 bg-accent/15 text-slate-100 border border-accent/25"
                    : "mr-4 bg-panel text-slate-200 border border-line"
                }`}
              >
                <p className="whitespace-pre-wrap leading-relaxed">{m.content}</p>
                {m.pending && (
                  <ApprovalCard
                    pending={m.pending}
                    busy={confirmBusyId === m.pending.confirmation_id}
                    onDecision={handleDecision}
                  />
                )}
              </div>
            ))
          )}
          {chatBusy && (
            <div className="mr-12 rounded-2xl border border-line bg-panel px-4 py-3 text-sm text-slate-400">
              Thinking...
            </div>
          )}
          <div ref={bottomRef} />
        </section>
      </main>

      {/* Fixed Thumb-Friendly Chat Input */}
      <form
        onSubmit={handleSendChat}
        className="fixed bottom-0 left-0 right-0 border-t border-line bg-panel/95 px-3 py-3 backdrop-blur"
      >
        <div className="mx-auto flex max-w-lg items-center gap-2">
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Command NEXUS AI..."
            className="flex-1 rounded-xl border border-line bg-ink px-4 py-3 text-base text-white outline-none focus:border-accent"
          />
          <button
            type="submit"
            disabled={chatBusy || !draft.trim()}
            className="rounded-xl bg-accent px-5 py-3 text-sm font-semibold text-ink active:scale-[0.98] disabled:opacity-40"
          >
            Send
          </button>
        </div>
      </form>
    </div>
  );
}
