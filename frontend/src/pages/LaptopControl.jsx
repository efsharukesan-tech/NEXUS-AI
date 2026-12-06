import { useEffect, useState } from "react";

const API_BASE = "http://127.0.0.1:8000/api/automation";

const APPROVED_APPS = [
  { key: "chrome", label: "Chrome" },
  { key: "edge", label: "Edge" },
  { key: "vscode", label: "VS Code" },
  { key: "notepad", label: "Notepad" },
  { key: "calculator", label: "Calculator" },
  { key: "explorer", label: "Explorer" },
  { key: "settings", label: "Settings" },
];

const FOLDERS = ["desktop", "documents", "downloads", "pictures"];

export default function LaptopControl() {
  const [command, setCommand] = useState("");
  const [execResult, setExecResult] = useState(null);
  const [pendingConfirm, setPendingConfirm] = useState(null);
  const [loading, setLoading] = useState(false);

  const [system, setSystem] = useState(null);
  const [runningApps, setRunningApps] = useState([]);
  const [history, setHistory] = useState([]);

  // File manager state
  const [selectedFolder, setSelectedFolder] = useState("downloads");
  const [files, setFiles] = useState([]);
  const [newFolderName, setNewFolderName] = useState("");

  // Browser state
  const [browserInput, setBrowserInput] = useState("");

  const fetchDashboardData = async () => {
    try {
      const [sysRes, appsRes, histRes] = await Promise.all([
        fetch(`${API_BASE}/system`).then((r) => r.json()),
        fetch(`${API_BASE}/running-apps`).then((r) => r.json()),
        fetch(`${API_BASE}/history?limit=15`).then((r) => r.json()),
      ]);
      if (sysRes?.data?.success) setSystem(sysRes.data);
      if (appsRes?.data?.running_apps) setRunningApps(appsRes.data.running_apps);
      if (histRes?.history) setHistory(histRes.history);
    } catch (err) {
      console.error("Failed to load automation data:", err);
    }
  };

  const fetchFiles = async (folder) => {
    try {
      const res = await fetch(`${API_BASE}/files?folder=${folder}`).then((r) => r.json());
      if (res?.data?.items) setFiles(res.data.items.slice(0, 20));
    } catch (err) {
      console.error("Failed to load files:", err);
    }
  };

  useEffect(() => {
    fetchDashboardData();
    fetchFiles(selectedFolder);
    const interval = setInterval(fetchDashboardData, 10000);
    return () => clearInterval(interval);
  }, []);

  const callEndpoint = async (endpoint, payload, retryMeta = null) => {
    setLoading(true);
    setPendingConfirm(null);
    try {
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }).then((r) => r.json());

      setExecResult({ ...res, timestamp: new Date().toLocaleTimeString() });

      if (res.requires_confirmation && retryMeta) {
        setPendingConfirm(retryMeta);
      }
      fetchDashboardData();
    } catch (err) {
      setExecResult({
        success: false,
        action: endpoint,
        status: "failed",
        message: "Backend unreachable.",
        timestamp: new Date().toLocaleTimeString(),
      });
    } finally {
      setLoading(false);
    }
  };

  const handleCommandSubmit = (e) => {
    e.preventDefault();
    if (!command.trim()) return;
    const payload = { command: command.trim(), confirmed: false };
    callEndpoint("/execute", payload, { endpoint: "/execute", payload });
  };

  const handleConfirm = () => {
    if (!pendingConfirm) return;
    const confirmedPayload = { ...pendingConfirm.payload, confirmed: true };
    callEndpoint(pendingConfirm.endpoint, confirmedPayload);
  };

  return (
    <div className="space-y-6 text-slate-100">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">Laptop Control</h1>
        <button
          onClick={fetchDashboardData}
          className="rounded bg-slate-800 px-3 py-1.5 text-sm hover:bg-slate-700"
        >
          Refresh
        </button>
      </div>

      {/* Natural Language Command Bar */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
        <form onSubmit={handleCommandSubmit} className="flex gap-2">
          <input
            type="text"
            value={command}
            onChange={(e) => setCommand(e.target.value)}
            placeholder='Try: "Open VS Code", "Check CPU usage", "Find PDF files in Downloads", "Open YouTube"'
            className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={loading}
            className="rounded bg-sky-600 px-4 py-2 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
          >
            {loading ? "Running..." : "Execute"}
          </button>
        </form>

        {/* Execution Output */}
        {execResult && (
          <div className="mt-3 rounded border border-slate-700 bg-slate-950 p-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-sky-400">Action: {execResult.action}</span>
              <span className="text-xs text-slate-400">{execResult.timestamp}</span>
            </div>
            <p className="mt-1 text-slate-200">{execResult.message}</p>
            <div className="mt-1 text-xs text-slate-400">
              Status: <span className="uppercase">{execResult.status}</span> | Permission:{" "}
              {execResult.permission_level}
            </div>

            {pendingConfirm && (
              <div className="mt-3 flex items-center gap-2 rounded bg-amber-950/60 p-2 border border-amber-700">
                <span className="text-xs text-amber-300">
                  Level 2 Action — Confirmation required:
                </span>
                <button
                  onClick={handleConfirm}
                  className="rounded bg-amber-600 px-3 py-1 text-xs font-semibold text-white hover:bg-amber-500"
                >
                  Confirm & Run
                </button>
                <button
                  onClick={() => setPendingConfirm(null)}
                  className="rounded bg-slate-700 px-3 py-1 text-xs hover:bg-slate-600"
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* System Monitor */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">CPU Usage</div>
          <div className="mt-1 text-2xl font-bold text-sky-400">
            {system ? `${system.cpu.usage_percent}%` : "--"}
          </div>
          <div className="text-xs text-slate-500">
            {system ? `${system.cpu.logical_cores} Cores` : ""}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">RAM Usage</div>
          <div className="mt-1 text-2xl font-bold text-emerald-400">
            {system ? `${system.ram.usage_percent}%` : "--"}
          </div>
          <div className="text-xs text-slate-500">
            {system ? `${system.ram.used_gb} / ${system.ram.total_gb} GB` : ""}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Disk (C:)</div>
          <div className="mt-1 text-2xl font-bold text-amber-400">
            {system ? `${system.disk_c.usage_percent}%` : "--"}
          </div>
          <div className="text-xs text-slate-500">
            {system ? `${system.disk_c.free_gb} GB Free` : ""}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Battery & Uptime</div>
          <div className="mt-1 text-2xl font-bold text-purple-400">
            {system?.battery ? `${system.battery.percent}%` : "AC"}
          </div>
          <div className="text-xs text-slate-500">
            {system ? system.uptime.formatted : ""}
          </div>
        </div>
      </div>

      {/* App Launcher & Browser Control */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <h2 className="mb-3 text-sm font-semibold uppercase text-slate-400">
            Application Launcher
          </h2>
          <div className="flex flex-wrap gap-2">
            {APPROVED_APPS.map((app) => (
              <button
                key={app.key}
                onClick={() => callEndpoint("/open-app", { app_name: app.key })}
                className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs hover:border-sky-500 hover:bg-slate-700"
              >
                Open {app.label}
              </button>
            ))}
          </div>
          <div className="mt-3 text-xs text-slate-400">
            Running Approved Apps:{" "}
            {runningApps.length > 0
              ? runningApps.map((a) => a.display_name).join(", ")
              : "None"}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <h2 className="mb-3 text-sm font-semibold uppercase text-slate-400">
            Browser & Desktop Control
          </h2>
          <div className="flex gap-2">
            <input
              type="text"
              value={browserInput}
              onChange={(e) => setBrowserInput(e.target.value)}
              placeholder="URL or Google search query..."
              className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              onClick={() =>
                browserInput.trim() &&
                callEndpoint("/browser/open", { url: browserInput.trim() })
              }
              className="rounded bg-sky-700 px-3 py-1.5 text-xs hover:bg-sky-600"
            >
              Open URL
            </button>
            <button
              onClick={() =>
                browserInput.trim() &&
                callEndpoint("/browser/search", { query: browserInput.trim() })
              }
              className="rounded bg-indigo-700 px-3 py-1.5 text-xs hover:bg-indigo-600"
            >
              Search
            </button>
          </div>
          <div className="mt-3">
            <button
              onClick={() => callEndpoint("/desktop/screenshot", {})}
              className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs hover:border-emerald-500"
            >
              Capture Desktop Screenshot
            </button>
          </div>
        </div>
      </div>

      {/* File Manager */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold uppercase text-slate-400">File Manager</h2>
          <div className="flex gap-2">
            {FOLDERS.map((f) => (
              <button
                key={f}
                onClick={() => {
                  setSelectedFolder(f);
                  fetchFiles(f);
                }}
                className={`rounded px-2.5 py-1 text-xs capitalize ${
                  selectedFolder === f
                    ? "bg-sky-600 text-white"
                    : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                }`}
              >
                {f}
              </button>
            ))}
          </div>
        </div>

        <div className="mb-3 flex gap-2">
          <input
            type="text"
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            placeholder={`New folder name in ${selectedFolder}...`}
            className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
          />
          <button
            onClick={() => {
              if (!newFolderName.trim()) return;
              const payload = {
                folder: selectedFolder,
                folder_name: newFolderName.trim(),
                confirmed: false,
              };
              callEndpoint("/create-folder", payload, {
                endpoint: "/create-folder",
                payload,
              });
              setNewFolderName("");
            }}
            className="rounded bg-emerald-700 px-3 py-1.5 text-xs hover:bg-emerald-600"
          >
            Create Folder
          </button>
        </div>

        <div className="max-h-40 overflow-y-auto rounded border border-slate-800 bg-slate-950 p-2 text-xs">
          {files.length === 0 ? (
            <div className="text-slate-500">No files found.</div>
          ) : (
            files.map((item, idx) => (
              <div
                key={idx}
                className="flex justify-between border-b border-slate-900 py-1 last:border-0"
              >
                <span className="truncate">
                  {item.type === "folder" ? "📁 " : "📄 "}
                  {item.name}
                </span>
                <span className="text-slate-500">{item.type}</span>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Automation History */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
        <h2 className="mb-3 text-sm font-semibold uppercase text-slate-400">
          Automation History (SQLite)
        </h2>
        <div className="max-h-48 overflow-y-auto text-xs">
          <table className="w-full text-left">
            <thead className="border-b border-slate-800 text-slate-400">
              <tr>
                <th className="py-1.5">Action</th>
                <th className="py-1.5">Command</th>
                <th className="py-1.5">Status</th>
                <th className="py-1.5">Result</th>
              </tr>
            </thead>
            <tbody>
              {history.map((log) => (
                <tr key={log.id} className="border-b border-slate-800/50">
                  <td className="py-1.5 font-mono text-sky-400">{log.action}</td>
                  <td className="py-1.5 text-slate-300">{log.command}</td>
                  <td className="py-1.5 uppercase">{log.status}</td>
                  <td className="py-1.5 text-slate-400">{log.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}