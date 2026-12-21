import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import StatCard from "../components/StatCard";
import ErrorBanner from "../components/ErrorBanner";
import ApprovalCard from "../components/ApprovalCard";

const STATUS = {
  completed: { label: "Completed", cls: "bg-emerald-500/15 text-emerald-300" },
  failed: { label: "Failed", cls: "bg-red-500/15 text-red-300" },
  blocked: { label: "Blocked", cls: "bg-red-500/15 text-red-300" },
  paused_for_approval: { label: "Paused for approval", cls: "bg-amber-500/15 text-amber-300" },
  cancelled: { label: "Cancelled", cls: "bg-slate-500/20 text-slate-300" },
  running: { label: "Running", cls: "bg-accent/15 text-accent" },
  pending: { label: "Pending", cls: "bg-slate-500/20 text-slate-300" },
  skipped: { label: "Skipped", cls: "bg-amber-500/10 text-amber-300" },
};

const SOURCE = {
  chat: { label: "Chat", cls: "bg-slate-500/20 text-slate-300" },
  routine: { label: "Routine", cls: "bg-emerald-500/15 text-emerald-300" },
  replay: { label: "Replay", cls: "bg-accent/15 text-accent" },
  remote: { label: "Remote", cls: "bg-purple-500/15 text-purple-300" },
  scheduler: { label: "Scheduler", cls: "bg-amber-500/15 text-amber-300" },
  trigger: { label: "Trigger", cls: "bg-teal-500/15 text-teal-300" },
};

const LEVEL = {
  1: { label: "L1 safe", cls: "bg-emerald-500/10 text-emerald-300" },
  2: { label: "L2 approval", cls: "bg-amber-500/15 text-amber-300" },
  3: { label: "L3 restricted", cls: "bg-red-500/15 text-red-300" },
};

function fmtMs(value) {
  const n = Number(value) || 0;
  if (n >= 1000) return `${(n / 1000).toFixed(2)} s`;
  return `${Math.round(n)} ms`;
}

function fmtTime(value) {
  if (!value) return "";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function StatusBadge({ status }) {
  const info = STATUS[status] || { label: String(status || "unknown").replace(/_/g, " "), cls: "bg-line text-slate-300" };
  return <span className={`rounded px-1.5 py-0.5 text-[11px] ${info.cls}`}>{info.label}</span>;
}

function SourceBadge({ source }) {
  const info = SOURCE[source] || { label: source || "chat", cls: "bg-line text-slate-300" };
  return <span className={`rounded px-1.5 py-0.5 text-[10px] uppercase tracking-wide ${info.cls}`}>{info.label}</span>;
}

function PermissionBadge({ level }) {
  if (level === null || level === undefined) return null;
  const info = LEVEL[level] || { label: `L${level}`, cls: "bg-line text-slate-300" };
  return <span className={`rounded px-1.5 py-0.5 text-[10px] ${info.cls}`}>{info.label}</span>;
}

function ApprovalState({ step }) {
  if (!step.approval_required) return null;
  if (step.approval_granted) {
    return <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-300">Approval granted</span>;
  }
  if (step.approval_rejected) {
    return <span className="rounded bg-red-500/10 px-1.5 py-0.5 text-[10px] text-red-300">Approval cancelled</span>;
  }
  return <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-300">Approval required</span>;
}

function ToolReliabilityTable({ tools }) {
  return (
    <section className="mt-6 rounded-lg border border-line bg-panel p-4" aria-labelledby="tool-reliability-title">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="tool-reliability-title" className="font-medium text-white">Tool Reliability</h2>
          <p className="text-xs text-slate-400">Executed tool calls, failures and average latency.</p>
        </div>
      </div>
      {!tools?.length ? (
        <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-5 text-center text-xs text-slate-400">
          No tool calls recorded yet.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] text-left text-sm">
            <thead>
              <tr className="border-b border-line text-xs text-slate-500">
                <th className="py-2 pr-3 font-medium">Tool</th>
                <th className="py-2 pr-3 font-medium">Runs</th>
                <th className="py-2 pr-3 font-medium">Failures</th>
                <th className="py-2 pr-3 font-medium">Success rate</th>
                <th className="py-2 text-right font-medium">Avg latency</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {tools.map((tool) => {
                const rate = Math.max(0, Math.min(100, Number(tool.success_rate) || 0));
                const bar = rate >= 80 ? "bg-emerald-400" : rate >= 50 ? "bg-amber-400" : "bg-red-400";
                return (
                  <tr key={tool.tool_name}>
                    <td className="py-2.5 pr-3 text-slate-200">{tool.tool_name.replace(/_/g, " ")}</td>
                    <td className="py-2.5 pr-3 text-slate-300">{tool.calls}</td>
                    <td className={`py-2.5 pr-3 ${tool.failures ? "text-red-300" : "text-slate-400"}`}>
                      {tool.failures}
                    </td>
                    <td className="py-2.5 pr-3">
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 w-24 overflow-hidden rounded-full bg-line">
                          <div className={`h-full rounded-full ${bar}`} style={{ width: `${rate}%` }} />
                        </div>
                        <span className="w-14 text-right text-xs text-slate-300">{tool.success_rate}%</span>
                      </div>
                    </td>
                    <td className="py-2.5 text-right text-slate-300">{fmtMs(tool.avg_latency_ms)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ExecutionDetail({ run, approving, onDecide }) {
  const hasStepError = run.steps.some((step) => step.error_message);
  return (
    <div className="border-t border-line px-4 py-4">
      {run.replayed_from_execution_id && (
        <p className="mb-2 text-xs text-slate-400">
          Replayed from <span className="font-mono text-accent">{run.replayed_from_execution_id}</span>
        </p>
      )}
      {run.command && (
        <p className="mb-3 text-xs text-slate-400">
          <span className="text-slate-500">Request:</span> {run.command}
        </p>
      )}
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-xs font-medium text-slate-300">Step timeline</h3>
        <span className="text-[11px] text-slate-500">{run.step_count} step{run.step_count === 1 ? "" : "s"}</span>
      </div>
      {!run.steps.length ? (
        <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-4 text-center text-xs text-slate-400">
          No tool steps were recorded for this execution.
        </p>
      ) : (
        <ol className="space-y-2">
          {run.steps.map((step) => (
            <li key={step.step_index} className="rounded-md border border-line bg-ink/40 p-3">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-slate-500">#{step.step_index}</span>
                <span className="text-xs font-medium text-slate-100">{step.tool_name.replace(/_/g, " ")}</span>
                <StatusBadge status={step.status} />
                <PermissionBadge level={step.permission_level} />
                <ApprovalState step={step} />
                <span className="ml-auto text-[11px] text-slate-400">{fmtMs(step.duration_ms)}</span>
              </div>
              {step.arguments && Object.keys(step.arguments).length > 0 && (
                <code
                  className="mt-1.5 block truncate rounded bg-panel px-2 py-1 text-[11px] text-slate-400"
                  title={JSON.stringify(step.arguments)}
                >
                  {JSON.stringify(step.arguments)}
                </code>
              )}
              {step.error_message && (
                <p className="mt-1.5 rounded bg-red-500/10 px-2 py-1 text-[11px] text-red-300">
                  {step.error_message}
                </p>
              )}
              {!step.error_message && step.message && (
                <p className="mt-1.5 text-[11px] text-slate-500">{step.message}</p>
              )}
            </li>
          ))}
        </ol>
      )}
      {run.error_message && !hasStepError && (
        <p className="mt-2 rounded bg-red-500/10 px-2 py-1 text-[11px] text-red-300">{run.error_message}</p>
      )}
      {run.pending_action && (
        <ApprovalCard
          msg={{ pending_action: run.pending_action, pending_state: "waiting" }}
          busy={approving}
          onDecide={onDecide}
        />
      )}
    </div>
  );
}

export default function Observability() {
  const [summary, setSummary] = useState(null);
  const [runs, setRuns] = useState([]);
  const [statusFilter, setStatusFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [toolFilter, setToolFilter] = useState("");
  const [expanded, setExpanded] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [replaying, setReplaying] = useState(null);
  const [approving, setApproving] = useState(false);
  const [tick, setTick] = useState(0);
  const [openAlerts, setOpenAlerts] = useState([]);
  const [openAlertCount, setOpenAlertCount] = useState(0);

  const load = useCallback(async () => {
    try {
      const [nextSummary, nextRuns, al] = await Promise.all([
        api.observabilitySummary(),
        api.observabilityExecutions({
          status: statusFilter || undefined,
          source: sourceFilter || undefined,
          tool_name: toolFilter || undefined,
          limit: 50,
        }),
        api.alertEvents({ unacknowledgedOnly: true, limit: 3 }).catch(() => null),
      ]);
      setSummary(nextSummary);
      setRuns(nextRuns);
      if (al) {
        setOpenAlertCount(al.unacknowledged_count || 0);
        setOpenAlerts(al.events || []);
      }
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [statusFilter, sourceFilter, toolFilter]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [load, tick]);

  const toggle = (executionId) => {
    setExpanded((current) => (current === executionId ? null : executionId));
  };

  const replay = async (executionId) => {
    setReplaying(executionId);
    setError("");
    try {
      const created = await api.replayExecution(executionId);
      setStatusFilter("");
      setSourceFilter("");
      setToolFilter("");
      setExpanded(created.execution_id);
      setRuns((prev) => [created, ...prev.filter((run) => run.execution_id !== created.execution_id)]);
      setTick((value) => value + 1);
    } catch (e) {
      setError(e.message);
    } finally {
      setReplaying(null);
    }
  };

  const decide = async (confirmationId, approved) => {
    setApproving(true);
    setError("");
    try {
      await api.agentConfirm(confirmationId, approved);
    } catch (e) {
      setError(e.message);
    }
    if (expanded) {
      try {
        const detail = await api.observabilityExecution(expanded);
        setRuns((prev) => prev.map((run) => (run.execution_id === detail.execution_id ? detail : run)));
      } catch (e) {
        setError(e.message);
      }
    }
    try {
      setSummary(await api.observabilitySummary());
    } catch {
      // The next poll will refresh the summary.
    }
    setApproving(false);
    setTick((value) => value + 1);
  };

  const selectClass =
    "rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent";

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold text-white">Observability</h1>
          <p className="text-xs text-slate-400">Execution telemetry, tool reliability and Safe Replay.</p>
        </div>
        <button
          onClick={() => setTick((value) => value + 1)}
          className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
        >
          Refresh
        </button>
      </div>

      <ErrorBanner message={error} />

      {openAlertCount > 0 && (
        <div className="mb-4 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
          <strong className="font-semibold">
            {openAlertCount} active system alert{openAlertCount === 1 ? "" : "s"}
          </strong>
          {openAlerts[0]?.message ? ` — ${openAlerts[0].message}` : ""}
          <span className="ml-2 text-amber-300/80">(Review in Alerts tab)</span>
        </div>
      )}

      {loading && !summary && !error ? (
        <p className="text-sm text-slate-400">Loading telemetry…</p>
      ) : summary ? (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatCard
              label="Success rate"
              value={`${summary.success_rate}%`}
              hint={`${summary.completed_executions} of ${summary.total_executions} completed`}
            />
            <StatCard
              label="Total runs"
              value={summary.total_executions}
              hint="chat, routine and replay executions"
            />
            <StatCard
              label="Avg latency"
              value={fmtMs(summary.avg_workflow_duration_ms)}
              hint="average execution duration"
            />
            <StatCard
              label="Approvals / Blocks"
              value={`${summary.approvals_approved} / ${summary.level3_blocked}`}
              hint={`${summary.approvals_required} required · ${summary.approvals_cancelled} cancelled`}
            />
          </div>

          <ToolReliabilityTable tools={summary.tools || []} />

          <section className="mt-6 rounded-lg border border-line bg-panel" aria-labelledby="execution-traces-title">
            <div className="border-b border-line p-4">
              <div className="mb-3">
                <h2 id="execution-traces-title" className="font-medium text-white">Execution Traces</h2>
                <p className="text-xs text-slate-400">Click a run to expand its step timeline. Replay reruns recorded steps through the permission gate.</p>
              </div>
              <div className="flex flex-wrap items-end gap-3">
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">Status</span>
                  <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className={selectClass}>
                    <option value="">All statuses</option>
                    <option value="completed">Completed</option>
                    <option value="failed">Failed</option>
                    <option value="paused_for_approval">Paused for approval</option>
                    <option value="cancelled">Cancelled</option>
                    <option value="blocked">Blocked</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">Source</span>
                  <select value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)} className={selectClass}>
                    <option value="">All sources</option>
                    <option value="chat">Chat</option>
                    <option value="routine">Routine</option>
                    <option value="replay">Replay</option>
                    <option value="remote">Remote</option>
                    <option value="scheduler">Scheduler</option>
                    <option value="trigger">Trigger</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">Tool</span>
                  <select value={toolFilter} onChange={(e) => setToolFilter(e.target.value)} className={selectClass}>
                    <option value="">All tools</option>
                    {(summary.tools || []).map((tool) => (
                      <option key={tool.tool_name} value={tool.tool_name}>
                        {tool.tool_name.replace(/_/g, " ")}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </div>

            {runs.length === 0 ? (
              <p className="px-4 py-8 text-center text-sm text-slate-400">No executions match these filters.</p>
            ) : (
              <ul className="divide-y divide-line">
                {runs.map((run) => {
                  const open = expanded === run.execution_id;
                  const canReplay = run.status === "completed" || run.status === "failed";
                  return (
                    <li key={run.execution_id} className={open ? "bg-ink/20" : ""}>
                      <div className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center">
                        <button
                          type="button"
                          onClick={() => toggle(run.execution_id)}
                          aria-expanded={open}
                          className="flex min-w-0 flex-1 items-start gap-2 text-left"
                        >
                          <span className="mt-0.5 text-xs text-slate-500">{open ? "▾" : "▸"}</span>
                          <span className="min-w-0 flex-1">
                            <span className="flex flex-wrap items-center gap-1.5">
                              <SourceBadge source={run.source} />
                              <StatusBadge status={run.status} />
                              <span className="truncate text-sm font-medium text-white">
                                {run.routine_name || run.command || run.execution_id}
                              </span>
                            </span>
                            <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                              <span className="font-mono text-slate-400">{run.execution_id}</span>
                              <span>{run.step_count} step{run.step_count === 1 ? "" : "s"}</span>
                              <span>{fmtMs(run.duration_ms)}</span>
                              {run.created_at && <span>{fmtTime(run.created_at)}</span>}
                              {run.replayed_from_execution_id && (
                                <span className="text-accent">replay of {run.replayed_from_execution_id}</span>
                              )}
                            </span>
                          </span>
                        </button>
                        {canReplay && (
                          <button
                            type="button"
                            onClick={() => replay(run.execution_id)}
                            disabled={replaying !== null}
                            className="shrink-0 rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                          >
                            {replaying === run.execution_id ? "Replaying…" : "Safe Replay"}
                          </button>
                        )}
                      </div>
                      {open && <ExecutionDetail run={run} approving={approving} onDecide={decide} />}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      ) : null}
    </div>
  );
}
