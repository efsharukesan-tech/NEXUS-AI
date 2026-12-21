import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const RUN_STATUS = {
  preview: { label: "Preview", cls: "bg-accent/15 text-accent" },
  applied: { label: "Applied", cls: "bg-emerald-500/15 text-emerald-300" },
  reverted: { label: "Reverted", cls: "bg-slate-500/20 text-slate-300" },
  partial_error: { label: "Partial error", cls: "bg-amber-500/15 text-amber-300" },
};

const MOVE_STATUS = {
  planned: { label: "Planned", cls: "bg-accent/10 text-accent" },
  moved: { label: "Moved", cls: "bg-emerald-500/15 text-emerald-300" },
  reverted: { label: "Reverted", cls: "bg-slate-500/20 text-slate-300" },
  skipped: { label: "Skipped", cls: "bg-slate-500/20 text-slate-400" },
  error: { label: "Error", cls: "bg-red-500/15 text-red-300" },
};

function RunStatusBadge({ status }) {
  const info = RUN_STATUS[status] || { label: String(status || "unknown").replace(/_/g, " "), cls: "bg-line text-slate-300" };
  return <span className={`rounded px-1.5 py-0.5 text-[11px] ${info.cls}`}>{info.label}</span>;
}

function MoveStatusBadge({ status }) {
  const info = MOVE_STATUS[status] || { label: String(status || "unknown"), cls: "bg-line text-slate-300" };
  return <span className={`rounded px-1.5 py-0.5 text-[10px] ${info.cls}`}>{info.label}</span>;
}

function fmtTime(value) {
  if (!value) return "";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function fmtSize(bytes) {
  const n = Number(bytes) || 0;
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

function fileName(path) {
  return String(path || "").split(/[\\/]/).filter(Boolean).pop() || String(path || "");
}

const inputClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";
const smallInputClass =
  "w-full rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent";

function RunLog({ run, detail, loading }) {
  if (!detail) {
    return (
      <div className="border-t border-line px-4 py-4">
        <p className="text-xs text-slate-400">{loading ? "Loading file log…" : "No file log available."}</p>
      </div>
    );
  }
  if (!detail.moves.length) {
    return (
      <div className="border-t border-line px-4 py-4">
        <p className="text-xs text-slate-400">No files were involved in this run.</p>
      </div>
    );
  }
  return (
    <div className="border-t border-line px-4 py-4">
      <p className="mb-2 text-[11px] text-slate-500">
        Run #{run.id} · {detail.moves.length} file entr{detail.moves.length === 1 ? "y" : "ies"}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] text-left text-xs">
          <thead>
            <tr className="border-b border-line text-[11px] text-slate-500">
              <th className="py-2 pr-3 font-medium">Status</th>
              <th className="py-2 pr-3 font-medium">File</th>
              <th className="py-2 pr-3 font-medium">Category</th>
              <th className="py-2 font-medium">Destination / Reason</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {detail.moves.map((move) => (
              <tr key={move.id}>
                <td className="py-2 pr-3 align-top">
                  <MoveStatusBadge status={move.status} />
                </td>
                <td className="py-2 pr-3 align-top">
                  <div className="max-w-[200px] truncate text-slate-200" title={move.src_path}>
                    {fileName(move.src_path)}
                  </div>
                  <div className="text-[10px] text-slate-500">{fmtSize(move.size_bytes)}</div>
                </td>
                <td className="py-2 pr-3 align-top text-slate-300">{move.category || "—"}</td>
                <td className="py-2 align-top">
                  {move.dst_path && move.status !== "skipped" && (
                    <div className="max-w-[340px] truncate text-[11px] text-slate-400" title={move.dst_path}>
                      {move.dst_path}
                    </div>
                  )}
                  {move.error_message && (
                    <div
                      className={`max-w-[340px] break-words text-[11px] ${
                        move.status === "error" ? "text-red-300" : "text-slate-500"
                      }`}
                    >
                      {move.error_message}
                    </div>
                  )}
                  {!move.dst_path && !move.error_message && <span className="text-slate-500">—</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function PreviewPanel({
  preview,
  previewError,
  confirming,
  applying,
  onAskApply,
  onCancelApply,
  onConfirmApply,
}) {
  const skipped = preview ? preview.moves.filter((m) => m.status === "skipped") : [];
  const listed = preview ? preview.moves.filter((m) => m.status !== "skipped") : [];
  const categories = preview ? Object.entries(preview.category_breakdown || {}) : [];

  return (
    <section className="mt-4 rounded-lg border border-line bg-panel p-4" aria-labelledby="organizer-preview-title">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1">
          <h2 id="organizer-preview-title" className="font-medium text-white">
            Preview Panel
          </h2>
          <p className="text-xs text-slate-400">
            {preview
              ? `Run #${preview.id} · ${preview.planned_count} planned · ${preview.moved_count} moved · ${preview.skipped_count} skipped${preview.error_count ? ` · ${preview.error_count} error(s)` : ""}`
              : "Dry-run preview results appear here before anything touches your files."}
          </p>
        </div>
        {preview && <RunStatusBadge status={preview.status} />}
      </div>

      <ErrorBanner message={previewError} />

      {!preview ? (
        <p className="mt-3 rounded-md border border-dashed border-line bg-ink/40 px-3 py-6 text-center text-sm text-slate-400">
          Enter a folder above and press Preview Dry-Run. Nothing moves until you explicitly approve.
        </p>
      ) : (
        <>
          {categories.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              {categories.map(([category, count]) => (
                <span
                  key={category}
                  className="rounded-full border border-accent/30 bg-accent/10 px-2.5 py-0.5 text-[11px] text-accent"
                >
                  {category} <span className="font-semibold">{count}</span>
                </span>
              ))}
            </div>
          )}

          <div className="mt-3 rounded-md border border-line bg-ink/40 px-3 py-2 text-[11px] leading-relaxed text-slate-400">
            <span className="font-medium text-slate-300">Safety:</span> preview is read-only. Apply only moves
            the previewed top-level files — no deletes, no overwrites (name collisions get a numeric suffix such as{" "}
            <span className="text-slate-300">name (1).ext</span>), and every applied run can be undone. Subfolders,
            hidden/system files and in-progress downloads are skipped.
          </div>

          {listed.length > 0 ? (
            <div className="mt-3 overflow-x-auto rounded-md border border-line">
              <table className="w-full min-w-[620px] text-left text-xs">
                <thead className="bg-ink/40">
                  <tr className="border-b border-line text-[11px] text-slate-500">
                    <th className="px-3 py-2 font-medium">File</th>
                    <th className="px-3 py-2 font-medium">Category</th>
                    <th className="px-3 py-2 font-medium">Destination</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {listed.map((move) => (
                    <tr key={move.id}>
                      <td className="px-3 py-2 align-top">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="max-w-[220px] truncate text-slate-200" title={move.src_path}>
                            {fileName(move.src_path)}
                          </span>
                          {move.status !== "planned" && <MoveStatusBadge status={move.status} />}
                        </div>
                        <div className="mt-0.5 text-[10px] text-slate-500">{fmtSize(move.size_bytes)}</div>
                        {move.error_message && <div className="mt-0.5 text-[11px] text-red-300">{move.error_message}</div>}
                      </td>
                      <td className="px-3 py-2 align-top">
                        <span className="rounded bg-line px-1.5 py-0.5 text-[11px] text-slate-300">
                          {move.category || "Others"}
                        </span>
                      </td>
                      <td className="px-3 py-2 align-top">
                        <div className="max-w-[360px] truncate font-mono text-[11px] text-slate-400" title={move.dst_path}>
                          {move.dst_path}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="mt-3 rounded-md border border-dashed border-line bg-ink/40 px-3 py-4 text-center text-xs text-slate-400">
              No top-level files matched this preview.
            </p>
          )}

          {skipped.length > 0 && (
            <details className="mt-3 rounded-md border border-line bg-ink/30 px-3 py-2">
              <summary className="cursor-pointer text-xs text-slate-400">
                Skipped {skipped.length} item{skipped.length === 1 ? "" : "s"} (never touched)
              </summary>
              <ul className="mt-2 space-y-1">
                {skipped.map((move) => (
                  <li key={move.id} className="flex flex-wrap items-baseline gap-x-2 text-[11px]">
                    <span className="max-w-[240px] truncate text-slate-300" title={move.src_path}>
                      {fileName(move.src_path)}
                    </span>
                    <span className="text-slate-500">{move.error_message || "skipped"}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}

          {preview.status === "preview" ? (
            <div className="mt-4 rounded-md border border-line bg-ink/40 p-3">
              {confirming ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-slate-200">
                    Move {preview.planned_count} file{preview.planned_count === 1 ? "" : "s"} into category folders now?
                  </span>
                  <button
                    type="button"
                    onClick={onConfirmApply}
                    disabled={applying}
                    className="rounded-md bg-emerald-500 px-3 py-1.5 text-xs font-medium text-ink hover:opacity-90 disabled:opacity-50"
                  >
                    {applying ? "Moving…" : `Yes, move ${preview.planned_count} file${preview.planned_count === 1 ? "" : "s"}`}
                  </button>
                  <button
                    type="button"
                    onClick={onCancelApply}
                    disabled={applying}
                    className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:bg-line disabled:opacity-50"
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={onAskApply}
                    disabled={preview.planned_count === 0}
                    className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
                  >
                    Approve & Move {preview.planned_count} File{preview.planned_count === 1 ? "" : "s"}
                  </button>
                  {preview.planned_count === 0 && (
                    <span className="text-[11px] text-slate-500">Nothing to move in this preview.</span>
                  )}
                </div>
              )}
            </div>
          ) : (
            <p className="mt-4 rounded-md border border-line bg-ink/40 px-3 py-2 text-xs text-slate-400">
              This run is <span className="text-slate-200">{RUN_STATUS[preview.status]?.label || preview.status}</span>.
              {(preview.status === "applied" || preview.status === "partial_error") &&
                " Use Undo Run in Run History to move the files back."}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export default function Organizer() {
  const [defaults, setDefaults] = useState(null);
  const [rules, setRules] = useState([]);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");

  const [folder, setFolder] = useState("");
  const [ignoreText, setIgnoreText] = useState("");
  const [minAge, setMinAge] = useState("0");
  const [ruleId, setRuleId] = useState("");

  const [preview, setPreview] = useState(null);
  const [previewError, setPreviewError] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [confirmApply, setConfirmApply] = useState(false);
  const [applying, setApplying] = useState(false);

  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");

  const [expandedId, setExpandedId] = useState(null);
  const [details, setDetails] = useState({});
  const [expandingId, setExpandingId] = useState(null);
  const [confirmUndoId, setConfirmUndoId] = useState(null);
  const [undoingId, setUndoingId] = useState(null);

  const refreshRuns = useCallback(async () => {
    try {
      const list = await api.organizerRuns(25);
      setRuns(list);
      return list;
    } catch (e) {
      setLoadError(e.message);
      return null;
    }
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [defs, ruleList, runList] = await Promise.all([
          api.organizerDefaults(),
          api.organizerRules(),
          api.organizerRuns(25),
        ]);
        if (!alive) return;
        setDefaults(defs);
        setRules(ruleList);
        setRuns(runList);
        if (defs?.presets?.downloads) setFolder(defs.presets.downloads);
        setLoadError("");
      } catch (e) {
        if (alive) setLoadError(e.message);
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const chooseRule = (value) => {
    setRuleId(value);
    if (!value) return;
    const rule = rules.find((r) => String(r.id) === String(value));
    if (!rule) return;
    setFolder(rule.source_dir || "");
    setIgnoreText((rule.ignore_patterns || []).join(", "));
    setMinAge(String(rule.min_age_hours ?? 0));
  };

  const isPreset = (preset) =>
    Boolean(preset) && folder.trim().toLowerCase() === preset.trim().toLowerCase();

  const submitPreview = async (e) => {
    e.preventDefault();
    setPreviewError("");
    setActionError("");
    setNotice("");
    setConfirmApply(false);
    const cleanFolder = folder.trim();
    if (!cleanFolder) {
      setPreviewError("Enter a folder path or choose a preset first.");
      return;
    }
    const age = Number(minAge === "" ? 0 : minAge);
    if (!Number.isInteger(age) || age < 0) {
      setPreviewError("Min age must be a whole number of hours (0 or more).");
      return;
    }
    const patterns = ignoreText
      .split(/[\n,;]+/)
      .map((p) => p.trim())
      .filter(Boolean);
    const payload = {
      source_dir: cleanFolder,
      ignore_patterns: patterns,
      min_age_hours: age,
    };
    if (ruleId) payload.rule_id = Number(ruleId);
    setPreviewing(true);
    try {
      const result = await api.organizerPreview(payload);
      setPreview(result);
      setDetails((d) => ({ ...d, [result.id]: result }));
      await refreshRuns();
    } catch (err) {
      setPreviewError(err.message);
    } finally {
      setPreviewing(false);
    }
  };

  const confirmApplyRun = async () => {
    if (!preview) return;
    setApplying(true);
    setActionError("");
    setNotice("");
    try {
      const updated = await api.applyOrganizerRun(preview.id);
      setPreview(updated);
      setConfirmApply(false);
      setDetails((d) => ({ ...d, [updated.id]: updated }));
      setExpandedId(updated.id);
      if (updated.error_count > 0) {
        setActionError(
          `Moved ${updated.moved_count} file${updated.moved_count === 1 ? "" : "s"}; ${updated.error_count} failed. Check the file log.`
        );
      } else {
        setNotice(
          `Moved ${updated.moved_count} file${updated.moved_count === 1 ? "" : "s"}. You can undo this run from Run History.`
        );
      }
      await refreshRuns();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setApplying(false);
    }
  };

  const toggleRun = async (id) => {
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
    setExpandingId(id);
    try {
      const detail = await api.organizerRun(id);
      setDetails((d) => ({ ...d, [id]: detail }));
    } catch (err) {
      setLoadError(err.message);
    } finally {
      setExpandingId(null);
    }
  };

  const confirmUndoRun = async (id) => {
    setUndoingId(id);
    setActionError("");
    setNotice("");
    try {
      const updated = await api.undoOrganizerRun(id);
      setDetails((d) => ({ ...d, [id]: updated }));
      setConfirmUndoId(null);
      if (preview && preview.id === id) setPreview(updated);
      if (updated.status === "reverted") {
        const restored = updated.moves.filter((m) => m.status === "reverted").length;
        setNotice(`Run #${id} reverted: ${restored} file${restored === 1 ? "" : "s"} restored to the original folder.`);
      } else {
        setActionError(
          `Run #${id} partially reverted (${updated.error_count} error${updated.error_count === 1 ? "" : "s"}). Check the file log.`
        );
      }
      await refreshRuns();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setUndoingId(null);
    }
  };

  const presets = defaults?.presets || {};

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold text-white">Organizer</h1>
          <p className="text-xs text-slate-400">
            Smart File Auto-Organizer with dry-run preview, explicit approval and reversible undo.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setLoadError("");
            refreshRuns();
          }}
          className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
        >
          Refresh
        </button>
      </div>

      <ErrorBanner message={loadError || actionError} />
      {notice && (
        <div className="mb-4 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="organizer-scanner-title">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 id="organizer-scanner-title" className="font-medium text-white">
              Dry-Run Scanner
            </h2>
            <p className="text-xs text-slate-400">
              Pick a folder. Only top-level files are scanned; subfolders, hidden/system files and in-progress
              downloads are skipped.
            </p>
          </div>
        </div>

        <form onSubmit={submitPreview} className="mt-3 space-y-3">
          {rules.length > 0 && (
            <label className="block">
              <span className="mb-1 block text-xs text-slate-400">Saved rule (optional)</span>
              <select value={ruleId} onChange={(e) => chooseRule(e.target.value)} className={inputClass}>
                <option value="">None — use the folder and settings below</option>
                {rules.map((rule) => (
                  <option key={rule.id} value={rule.id}>
                    {rule.name}
                    {rule.enabled ? "" : " (disabled)"}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="block">
            <span className="mb-1 block text-xs text-slate-400">Folder path</span>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                value={folder}
                onChange={(e) => setFolder(e.target.value)}
                placeholder="e.g. C:\Users\you\Downloads"
                className={inputClass}
                autoFocus
              />
              <div className="flex shrink-0 gap-2">
                <button
                  type="button"
                  onClick={() => setFolder(presets.downloads || "")}
                  disabled={!presets.downloads}
                  title={presets.downloads || "Downloads folder not detected"}
                  className={`rounded-md border px-3 py-2 text-xs transition-colors disabled:opacity-40 ${
                    isPreset(presets.downloads)
                      ? "border-accent/50 bg-accent/15 text-accent"
                      : "border-line text-slate-300 hover:border-accent hover:text-accent"
                  }`}
                >
                  Downloads
                </button>
                <button
                  type="button"
                  onClick={() => setFolder(presets.desktop || "")}
                  disabled={!presets.desktop}
                  title={presets.desktop || "Desktop folder not detected"}
                  className={`rounded-md border px-3 py-2 text-xs transition-colors disabled:opacity-40 ${
                    isPreset(presets.desktop)
                      ? "border-accent/50 bg-accent/15 text-accent"
                      : "border-line text-slate-300 hover:border-accent hover:text-accent"
                  }`}
                >
                  Desktop
                </button>
              </div>
            </div>
          </label>

          <div className="grid gap-3 sm:grid-cols-3">
            <label className="block sm:col-span-2">
              <span className="mb-1 block text-xs text-slate-400">Ignore patterns (optional, comma separated)</span>
              <input
                value={ignoreText}
                onChange={(e) => setIgnoreText(e.target.value)}
                placeholder="*.log, *.bak, setup-*"
                className={smallInputClass}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs text-slate-400">Min age (hours)</span>
              <input
                type="number"
                min="0"
                step="1"
                value={minAge}
                onChange={(e) => setMinAge(e.target.value)}
                className={smallInputClass}
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="submit"
              disabled={previewing || loading}
              className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
            >
              {previewing ? "Scanning…" : "Preview Dry-Run"}
            </button>
            <span className="text-[11px] text-slate-500">
              Read-only: preview never creates folders, moves or deletes any file.
            </span>
          </div>
        </form>
      </section>

      <PreviewPanel
        preview={preview}
        previewError={previewError}
        confirming={confirmApply}
        applying={applying}
        onAskApply={() => setConfirmApply(true)}
        onCancelApply={() => setConfirmApply(false)}
        onConfirmApply={confirmApplyRun}
      />

      <section className="mt-4 rounded-lg border border-line bg-panel" aria-labelledby="organizer-history-title">
        <div className="border-b border-line p-4">
          <h2 id="organizer-history-title" className="font-medium text-white">
            Run History &amp; Undo
          </h2>
          <p className="text-xs text-slate-400">
            Past previews and applied runs (newest first). Expand a run to see its per-file log; applied runs can be
            undone safely.
          </p>
        </div>

        {loading ? (
          <p className="px-4 py-6 text-sm text-slate-400">Loading organizer runs…</p>
        ) : runs.length === 0 ? (
          <p className="px-4 py-6 text-sm text-slate-400">
            No organizer runs yet. Run a dry-run preview to get started.
          </p>
        ) : (
          <ul className="divide-y divide-line">
            {runs.map((run) => {
              const open = expandedId === run.id;
              const canUndo =
                (run.status === "applied" || run.status === "partial_error") &&
                !run.reverted_at &&
                run.moved_count > 0;
              return (
                <li key={run.id} className={open ? "bg-ink/20" : ""}>
                  <div className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center">
                    <button
                      type="button"
                      onClick={() => toggleRun(run.id)}
                      aria-expanded={open}
                      className="flex min-w-0 flex-1 items-start gap-2 text-left"
                    >
                      <span className="mt-0.5 text-xs text-slate-500">{open ? "▾" : "▸"}</span>
                      <span className="min-w-0 flex-1">
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span className="text-sm font-medium text-white">Run #{run.id}</span>
                          <RunStatusBadge status={run.status} />
                          {run.rule_id && (
                            <span className="rounded bg-line px-1.5 py-0.5 text-[10px] text-slate-400">
                              Rule #{run.rule_id}
                            </span>
                          )}
                        </span>
                        <span className="mt-0.5 block truncate text-[11px] text-slate-500" title={run.source_dir}>
                          {run.source_dir}
                        </span>
                        <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                          <span>{run.planned_count} planned</span>
                          <span>· {run.moved_count} moved</span>
                          <span>· {run.skipped_count} skipped</span>
                          {run.error_count > 0 && (
                            <span className="text-red-300">
                              · {run.error_count} error{run.error_count === 1 ? "" : "s"}
                            </span>
                          )}
                          {run.created_at && <span>· {fmtTime(run.created_at)}</span>}
                          {run.reverted_at && (
                            <span className="text-accent">· reverted {fmtTime(run.reverted_at)}</span>
                          )}
                        </span>
                      </span>
                    </button>

                    {canUndo &&
                      (confirmUndoId === run.id ? (
                        <span className="flex shrink-0 flex-wrap items-center gap-2 text-xs">
                          <span className="text-slate-400">Undo this run?</span>
                          <button
                            type="button"
                            onClick={() => confirmUndoRun(run.id)}
                            disabled={undoingId === run.id}
                            className="rounded-md bg-amber-500 px-2.5 py-1 text-xs font-medium text-ink hover:opacity-90 disabled:opacity-50"
                          >
                            {undoingId === run.id ? "Undoing…" : "Yes, undo"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmUndoId(null)}
                            disabled={undoingId === run.id}
                            className="text-slate-400 hover:underline disabled:opacity-50"
                          >
                            No
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            setConfirmUndoId(run.id);
                            if (!open) toggleRun(run.id);
                          }}
                          disabled={undoingId !== null}
                          className="shrink-0 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 hover:bg-amber-500/20 disabled:opacity-50"
                        >
                          Undo Run
                        </button>
                      ))}
                  </div>
                  {open && (
                    <RunLog run={run} detail={details[run.id]} loading={expandingId === run.id} />
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
