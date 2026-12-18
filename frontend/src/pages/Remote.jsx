import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

function fmtTime(value) {
  if (!value) return "—";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function fmtCountdown(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

export default function Remote() {
  const [info, setInfo] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [pairing, setPairing] = useState(null);
  const [remaining, setRemaining] = useState(0);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [revokingId, setRevokingId] = useState(null);
  const [revokingAll, setRevokingAll] = useState(false);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [infoRes, sessionsRes] = await Promise.all([
        api.remoteInfo(),
        api.remoteSessions(),
      ]);
      setInfo(infoRes);
      setSessions(sessionsRes);
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (!pairing?.expires_at) {
      setRemaining(0);
      return undefined;
    }
    const raw = String(pairing.expires_at);
    const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
    const targetMs = new Date(iso).getTime();

    const tick = () => {
      const left = Math.max(0, Math.ceil((targetMs - Date.now()) / 1000));
      setRemaining(left);
    };
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [pairing]);

  const handleGeneratePin = async () => {
    setGenerating(true);
    setError("");
    setNotice("");
    try {
      const res = await api.remotePairStart();
      setPairing(res);
      setRemaining(res.expires_in_seconds || 300);
    } catch (err) {
      setError(err.message);
    } finally {
      setGenerating(false);
    }
  };

  const handleCopyUrl = async () => {
    const url = pairing?.mobile_url || info?.mobile_url;
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Could not copy automatically. Copy the URL manually.");
    }
  };

  const handleRevoke = async (sessionId, deviceName) => {
    setRevokingId(sessionId);
    setError("");
    setNotice("");
    try {
      await api.remoteRevokeSession(sessionId);
      setNotice(`Revoked access for "${deviceName}".`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setRevokingId(null);
    }
  };

  const handleKillSwitch = async () => {
    const activeCount = sessions.filter((s) => s.is_active).length;
    if (activeCount === 0) return;
    if (!window.confirm(`Revoke all ${activeCount} active remote session(s) immediately?`)) {
      return;
    }
    setRevokingAll(true);
    setError("");
    setNotice("");
    try {
      const res = await api.remoteRevokeAll();
      setNotice(`Kill switch executed. Revoked ${res.revoked_count} active session(s).`);
      setPairing(null);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setRevokingAll(false);
    }
  };

  const activeSessions = sessions.filter((s) => s.is_active);
  const mobileUrl = pairing?.mobile_url || info?.mobile_url || "";

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">Mobile Remote Control</h1>
          <p className="mt-1 text-sm text-slate-400">
            Pair a phone on your local Wi-Fi network. Zero paid tunnels, hashed Bearer tokens, and full 3-level safety gating.
          </p>
        </div>
        <div className="flex items-center gap-2 rounded-lg border border-line bg-panel px-3 py-2 text-xs text-slate-300">
          <span className={`h-2 w-2 rounded-full ${activeSessions.length > 0 ? "bg-emerald-400" : "bg-slate-500"}`} />
          <span>{activeSessions.length} active device{activeSessions.length === 1 ? "" : "s"}</span>
        </div>
      </div>

      <ErrorBanner message={error} />
      {notice && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {/* LAN URL + Pairing PIN Card */}
      <div className="grid gap-6 md:grid-cols-2">
        <div className="rounded-xl border border-line bg-panel p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
              Mobile Companion URL
            </h2>
            <span className="rounded bg-accent/15 px-2 py-0.5 text-[11px] font-medium text-accent">
              LAN Only
            </span>
          </div>
          <div className="flex items-center gap-2">
            <code className="flex-1 truncate rounded-md border border-line bg-ink px-3 py-2.5 text-sm text-slate-100">
              {loading ? "Detecting LAN IP..." : mobileUrl || "http://127.0.0.1:5173/mobile"}
            </code>
            <button
              onClick={handleCopyUrl}
              disabled={!mobileUrl}
              className="rounded-md border border-line bg-ink px-3 py-2.5 text-xs font-medium text-slate-200 transition hover:border-accent hover:text-accent disabled:opacity-50"
            >
              {copied ? "Copied!" : "Copy"}
            </button>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed">
            Open this URL on your phone while connected to the same Wi-Fi network.
            If blocked, allow ports <code className="text-slate-200">5173</code> and <code className="text-slate-200">8000</code> in Windows Firewall (Private network).
          </p>
        </div>

        <div className="rounded-xl border border-line bg-panel p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">
              One-Time Pairing PIN
            </h2>
            <button
              onClick={handleGeneratePin}
              disabled={generating}
              className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-ink transition hover:opacity-90 disabled:opacity-50"
            >
              {generating ? "Generating..." : "Generate Pairing PIN"}
            </button>
          </div>

          {pairing ? (
            <div className="rounded-lg border border-line bg-ink px-4 py-4 text-center space-y-2">
              <div
                className={`font-mono text-4xl font-bold tracking-[0.3em] ${
                  remaining > 0 ? "text-white" : "text-slate-500 line-through"
                }`}
              >
                {pairing.code}
              </div>
              <div className={`text-xs ${remaining > 0 ? "text-amber-300" : "text-red-400"}`}>
                {remaining > 0
                  ? `Expires in ${fmtCountdown(remaining)} · Single use · Max 5 tries/min`
                  : "PIN expired — generate a new code to pair."}
              </div>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-line bg-ink/50 px-4 py-6 text-center text-sm text-slate-400">
              Click <span className="text-slate-200 font-medium">Generate Pairing PIN</span> to create a 6-digit code valid for 5 minutes.
            </div>
          )}
        </div>
      </div>

      {/* Paired Devices Table + Kill Switch */}
      <div className="rounded-xl border border-line bg-panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-white">Paired Devices</h2>
            <p className="text-xs text-slate-400">
              Only SHA-256 token hashes are stored in SQLite. Revoking invalidates the device immediately.
            </p>
          </div>
          <button
            onClick={handleKillSwitch}
            disabled={revokingAll || activeSessions.length === 0}
            className="rounded-md border border-red-500/40 bg-red-500/15 px-3.5 py-2 text-xs font-semibold text-red-300 transition hover:bg-red-500/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {revokingAll ? "Revoking..." : "Revoke All (Kill Switch)"}
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line bg-ink/60 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-5 py-3">Device</th>
                <th className="px-5 py-3">IP Address</th>
                <th className="px-5 py-3">Paired</th>
                <th className="px-5 py-3">Last Seen</th>
                <th className="px-5 py-3">Status</th>
                <th className="px-5 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {sessions.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-sm text-slate-400">
                    No paired devices yet.
                  </td>
                </tr>
              ) : (
                sessions.map((s) => (
                  <tr key={s.id} className="hover:bg-ink/30">
                    <td className="px-5 py-3 font-medium text-slate-100">{s.device_name}</td>
                    <td className="px-5 py-3 font-mono text-xs text-slate-300">{s.ip_address}</td>
                    <td className="px-5 py-3 text-xs text-slate-400">{fmtTime(s.created_at)}</td>
                    <td className="px-5 py-3 text-xs text-slate-400">{fmtTime(s.last_seen_at)}</td>
                    <td className="px-5 py-3">
                      <span
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          s.is_active
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-600/20 text-slate-400"
                        }`}
                      >
                        {s.is_active ? "Active" : "Revoked / Expired"}
                      </span>
                    </td>
                    <td className="px-5 py-3 text-right">
                      {s.is_active ? (
                        <button
                          onClick={() => handleRevoke(s.id, s.device_name)}
                          disabled={revokingId === s.id}
                          className="rounded-md border border-red-500/30 px-2.5 py-1 text-xs font-medium text-red-300 transition hover:bg-red-500/15 disabled:opacity-50"
                        >
                          {revokingId === s.id ? "Revoking..." : "Revoke"}
                        </button>
                      ) : (
                        <span className="text-xs text-slate-500">—</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
