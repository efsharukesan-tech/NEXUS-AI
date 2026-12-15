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

export default function Overview() {
  const [status, setStatus] = useState(null);
  const [recent, setRecent] = useState([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [s, h] = await Promise.all([api.status(), api.history()]);
      setStatus(s);
      setRecent(h.filter((m) => m.role === "assistant").slice(-5).reverse());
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

  return (
    <div>
      <h1 className="mb-4 text-2xl font-semibold text-white">Overview</h1>
      <ErrorBanner message={error} />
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
