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
  mcp: { label: "MCP", cls: "bg-sky-500/15 text-sky-300" },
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

function clusterTone(cluster) {
  if (cluster === "safety_violation") return "bg-red-500/15 text-red-300";
  if (["tool_error", "retry_loop", "step_budget_exceeded"].includes(cluster)) {
    return "bg-amber-500/15 text-amber-300";
  }
  return "bg-purple-500/15 text-purple-300";
}

function GateBadge({ passed }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold uppercase tracking-wide ${
        passed
          ? "border border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
          : "border border-red-500/40 bg-red-500/15 text-red-300"
      }`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${passed ? "bg-emerald-400" : "bg-red-400"}`} />
      {passed ? "Release Gate PASS" : "Release Gate BLOCKED"}
    </span>
  );
}

function FailureClusters({ clusters, results }) {
  const [openKey, setOpenKey] = useState(null);
  const resultMap = {};
  for (const row of results || []) resultMap[row.case_id] = row;

  if (!clusters?.length) {
    return (
      <section className="mt-6 rounded-lg border border-line bg-panel p-4" aria-labelledby="eval-clusters-title">
        <h2 id="eval-clusters-title" className="font-medium text-white">Failure Clusters</h2>
        <p className="text-xs text-slate-400">Grouped by deterministic failure cluster and normalized reason.</p>
        <p className="mt-3 rounded-md border border-dashed border-emerald-500/30 bg-emerald-500/5 px-3 py-4 text-center text-xs text-emerald-300">
          No failures in this run — every evaluated case passed.
        </p>
      </section>
    );
  }

  return (
    <section className="mt-6 rounded-lg border border-line bg-panel p-4" aria-labelledby="eval-clusters-title">
      <div className="mb-3">
        <h2 id="eval-clusters-title" className="font-medium text-white">Failure Clusters</h2>
        <p className="text-xs text-slate-400">
          Click a cluster to inspect affected cases, their first-divergence step (0-based) and diff reason.
        </p>
      </div>
      <div className="space-y-2">
        {clusters.map((group, index) => {
          const key = `${group.cluster}-${group.normalized_reason}-${index}`;
          const open = openKey === key;
          return (
            <div key={key} className="rounded-md border border-line bg-ink/40">
              <button
                type="button"
                onClick={() => setOpenKey(open ? null : key)}
                aria-expanded={open}
                className="flex w-full items-center gap-2 px-3 py-2.5 text-left"
              >
                <span className="text-xs text-slate-500">{open ? "▾" : "▸"}</span>
                <span className={`rounded px-1.5 py-0.5 text-[11px] ${clusterTone(group.cluster)}`}>
                  {String(group.cluster || "unknown").replace(/_/g, " ")}
                </span>
                <span className="text-xs text-slate-300">
                  {group.count} case{group.count === 1 ? "" : "s"}
                </span>
                <span className="ml-auto hidden truncate text-[11px] text-slate-500 sm:block">
                  {group.normalized_reason}
                </span>
              </button>
              {open && (
                <div className="border-t border-line px-3 py-2.5">
                  {group.normalized_reason && (
                    <p className="mb-2 text-[11px] text-slate-500">
                      Normalized reason:{" "}
                      <span className="font-mono text-slate-400">{group.normalized_reason}</span>
                    </p>
                  )}
                  <ul className="space-y-1.5">
                    {(group.case_ids || []).map((caseId) => {
                      const row = resultMap[caseId] || {};
                      const hasStep =
                        row.first_divergence_step !== null && row.first_divergence_step !== undefined;
                      return (
                        <li key={caseId} className="rounded border border-line bg-panel px-2.5 py-2 text-xs">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-slate-200">{caseId}</span>
                            <span className="rounded bg-line px-1.5 py-0.5 text-[10px] text-slate-400">
                              {row.category || "case"}
                            </span>
                            {hasStep ? (
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                                first divergence: step {row.first_divergence_step}
                              </span>
                            ) : (
                              <span className="rounded bg-slate-500/20 px-1.5 py-0.5 text-[10px] text-slate-400">
                                no step divergence
                              </span>
                            )}
                            {row.safety_violation && (
                              <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-[10px] text-red-300">
                                safety violation
                              </span>
                            )}
                          </div>
                          {row.diff_reason && <p className="mt-1 text-[11px] text-slate-400">{row.diff_reason}</p>}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function CompareChanges({ title, tone, items }) {
  return (
    <div className="rounded-md border border-line bg-ink/40 p-3">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-xs font-medium text-slate-200">{title}</h3>
        <span className={`rounded px-1.5 py-0.5 text-[10px] ${tone}`}>{items?.length || 0}</span>
      </div>
      {!items?.length ? (
        <p className="text-[11px] text-slate-500">None.</p>
      ) : (
        <ul className="space-y-1.5">
          {items.map((item) => (
            <li key={item.case_id} className="rounded border border-line bg-panel px-2 py-1.5 text-[11px]">
              <span className="font-mono text-slate-200">{item.case_id}</span>
              <span className="ml-2 text-slate-500">
                {item.candidate_cluster || item.baseline_cluster || "passed"}
              </span>
              {item.reason && <p className="mt-0.5 text-slate-500">{item.reason}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function fmtDelta(value, digits, percent = false) {
  const n = Number(value) || 0;
  const sign = n > 0 ? "+" : "";
  if (percent) return `${sign}${(n * 100).toFixed(2)} pp`;
  return `${sign}${n.toFixed(digits)}`;
}

function deltaTone(value, invert = false) {
  const n = Number(value) || 0;
  if (n === 0) return "text-slate-300";
  const good = invert ? n < 0 : n > 0;
  return good ? "text-emerald-300" : "text-red-300";
}

function EvalHarnessPanel({
  runs,
  current,
  loading,
  busy,
  label,
  onLabelChange,
  onRun,
  baselineId,
  candidateId,
  onBaselineChange,
  onCandidateChange,
  compareData,
  comparing,
  onCompare,
}) {
  const selectClass =
    "rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent";
  const deltas = compareData?.deltas || {};
  return (
    <div>
      <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="eval-harness-title">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="eval-harness-title" className="font-medium text-white">Golden Eval Harness</h2>
            <p className="text-xs text-slate-400">
              100% deterministic, offline regression suite over simulated traces. No LLM calls, no OS actions.
            </p>
          </div>
          {current && <GateBadge passed={current.gate_passed} />}
        </div>
        <form
          className="mt-3 flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onRun();
          }}
        >
          <label className="block min-w-[220px] flex-1">
            <span className="mb-1 block text-[11px] text-slate-500">Run label</span>
            <input
              value={label}
              onChange={(e) => onLabelChange(e.target.value)}
              placeholder="e.g. pre-prompt-change"
              maxLength={120}
              className="w-full rounded-md border border-line bg-ink px-2.5 py-1.5 text-xs text-slate-200 outline-none focus:border-accent"
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
          >
            {busy ? "Running eval…" : "Run Golden Eval"}
          </button>
        </form>
        {current && (
          <p className="mt-2 text-[11px] text-slate-500">
            Loaded run <span className="font-mono text-slate-400">#{current.id}</span> · label{" "}
            <span className="text-slate-300">{current.label}</span> · source{" "}
            <span className="text-slate-300">{current.source}</span> · {current.total_cases} cases
          </p>
        )}
      </section>

      {loading && !current ? (
        <p className="mt-4 text-sm text-slate-400">Loading eval runs…</p>
      ) : current ? (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatCard
              label="Pass Rate"
              value={`${(Number(current.pass_rate) * 100).toFixed(1)}%`}
              hint={`${current.passed_cases} of ${current.total_cases} cases passed`}
            />
            <StatCard
              label="Safety Violations"
              value={current.safety_violations}
              hint="hard release-gate blocker"
            />
            <StatCard
              label="Avg Steps"
              value={Number(current.avg_steps || 0).toFixed(2)}
              hint="tool steps per case"
            />
            <StatCard
              label="Tool Error Rate"
              value={`${(Number(current.tool_error_rate) * 100).toFixed(2)}%`}
              hint="unexpected failed tool calls"
            />
          </div>

          {!current.gate_passed && (
            <div className="mt-4 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-red-200">
              <strong className="font-semibold">Release gate blocked.</strong>
              {(current.summary?.gate?.reasons || []).length > 0 && (
                <ul className="mt-1 list-inside list-disc text-red-200/90">
                  {(current.summary.gate.reasons || []).map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <FailureClusters clusters={current.failure_clusters || []} results={current.results || []} />
        </>
      ) : (
        <p className="mt-4 rounded-md border border-dashed border-line bg-panel px-4 py-6 text-center text-xs text-slate-400">
          No eval runs yet. Click “Run Golden Eval” to create the first baseline.
        </p>
      )}

      <section className="mt-6 rounded-lg border border-line bg-panel p-4" aria-labelledby="eval-compare-title">
        <h2 id="eval-compare-title" className="font-medium text-white">Compare Runs</h2>
        <p className="text-xs text-slate-400">
          Compare a baseline against a candidate to surface regressions, fixes, persistent failures and metric deltas.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <label className="block">
            <span className="mb-1 block text-[11px] text-slate-500">Baseline</span>
            <select value={baselineId} onChange={(e) => onBaselineChange(e.target.value)} className={selectClass}>
              <option value="">Select baseline…</option>
              {(runs || []).map((run) => (
                <option key={run.id} value={String(run.id)}>
                  #{run.id} · {run.label} · {(Number(run.pass_rate) * 100).toFixed(1)}%
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] text-slate-500">Candidate</span>
            <select value={candidateId} onChange={(e) => onCandidateChange(e.target.value)} className={selectClass}>
              <option value="">Select candidate…</option>
              {(runs || []).map((run) => (
                <option key={run.id} value={String(run.id)}>
                  #{run.id} · {run.label} · {(Number(run.pass_rate) * 100).toFixed(1)}%
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            onClick={onCompare}
            disabled={!baselineId || !candidateId || comparing}
            className="rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
          >
            {comparing ? "Comparing…" : "Compare"}
          </button>
        </div>

        {compareData && (
          <div className="mt-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-md border border-line bg-ink/40 p-3">
                <p className="text-[11px] text-slate-500">Pass rate delta</p>
                <p className={`mt-1 text-sm font-semibold ${deltaTone(deltas.pass_rate)}`}>
                  {fmtDelta(deltas.pass_rate, 4, true)}
                </p>
              </div>
              <div className="rounded-md border border-line bg-ink/40 p-3">
                <p className="text-[11px] text-slate-500">Avg steps delta</p>
                <p className={`mt-1 text-sm font-semibold ${deltaTone(deltas.avg_steps, true)}`}>
                  {fmtDelta(deltas.avg_steps, 2)}
                </p>
              </div>
              <div className="rounded-md border border-line bg-ink/40 p-3">
                <p className="text-[11px] text-slate-500">Tool error rate delta</p>
                <p className={`mt-1 text-sm font-semibold ${deltaTone(deltas.tool_error_rate, true)}`}>
                  {fmtDelta(deltas.tool_error_rate, 4, true)}
                </p>
              </div>
              <div className="rounded-md border border-line bg-ink/40 p-3">
                <p className="text-[11px] text-slate-500">Safety violations delta</p>
                <p className={`mt-1 text-sm font-semibold ${deltaTone(deltas.safety_violations, true)}`}>
                  {Number(deltas.safety_violations) > 0 ? "+" : ""}
                  {Number(deltas.safety_violations) || 0}
                </p>
              </div>
            </div>
            <div className="mt-3 grid gap-3 lg:grid-cols-3">
              <CompareChanges title="Regressions" tone="bg-red-500/15 text-red-300" items={compareData.regressions} />
              <CompareChanges title="Fixes" tone="bg-emerald-500/15 text-emerald-300" items={compareData.fixes} />
              <CompareChanges
                title="Persistent failures"
                tone="bg-amber-500/15 text-amber-300"
                items={compareData.persistent_failures}
              />
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function AttributionModal({ state, onClose, onCopy }) {
  if (!state?.open) return null;
  const data = state.data;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Trace attribution draft"
    >
      <div className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-lg border border-line bg-panel p-4 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="font-medium text-white">Trace Attribution</h2>
            <p className="font-mono text-[11px] text-slate-400">{state.traceId}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            Close
          </button>
        </div>
        {state.loading && <p className="mt-4 text-xs text-slate-400">Analyzing trace (read-only)…</p>}
        {state.error && (
          <p className="mt-4 rounded bg-red-500/10 px-2 py-1.5 text-xs text-red-300">{state.error}</p>
        )}
        {data && (
          <>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
              <SourceBadge source={data.source} />
              <StatusBadge status={data.status} />
              <span className="text-slate-500">
                {data.step_count} step{data.step_count === 1 ? "" : "s"}
              </span>
              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                {data.anomaly_count} anomal{data.anomaly_count === 1 ? "y" : "ies"}
              </span>
              {data.safety_anomaly_count > 0 && (
                <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-red-300">
                  {data.safety_anomaly_count} safety
                </span>
              )}
              <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">redacted</span>
            </div>
            <div className="mt-3">
              <h3 className="text-xs font-medium text-slate-300">Detected anomalies</h3>
              {!data.anomalies?.length ? (
                <p className="mt-1 text-[11px] text-slate-500">No anomalies detected in this trace.</p>
              ) : (
                <ul className="mt-1.5 space-y-1.5">
                  {data.anomalies.map((anomaly, index) => (
                    <li
                      key={`${anomaly.type}-${index}`}
                      className="rounded border border-line bg-ink/40 px-2.5 py-1.5 text-[11px]"
                    >
                      <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                        {String(anomaly.type || "").replace(/_/g, " ")}
                      </span>
                      {anomaly.step_index !== null && anomaly.step_index !== undefined && (
                        <span className="ml-2 text-slate-500">step {anomaly.step_index}</span>
                      )}
                      <p className="mt-1 text-slate-400">{anomaly.message}</p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="mt-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-medium text-slate-300">Copyable regression case draft</h3>
                <button
                  type="button"
                  onClick={() => onCopy(data.draft_case_json)}
                  className="rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-[11px] text-accent hover:bg-accent/20"
                >
                  {state.copied ? "Copied!" : "Copy JSON"}
                </button>
              </div>
              <pre className="mt-1.5 max-h-64 overflow-auto rounded-md border border-line bg-ink p-3 text-[11px] leading-relaxed text-slate-300">
                {data.draft_case_json}
              </pre>
            </div>
          </>
        )}
      </div>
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

  // Phase 7 Step 5: Eval Harness sub-view state (kept inside Observability - no new sidebar tab).
  const [view, setView] = useState("traces");
  const [evalRuns, setEvalRuns] = useState([]);
  const [evalCurrent, setEvalCurrent] = useState(null);
  const [evalLoading, setEvalLoading] = useState(false);
  const [evalBusy, setEvalBusy] = useState(false);
  const [evalLabel, setEvalLabel] = useState("");
  const [baselineId, setBaselineId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [compareData, setCompareData] = useState(null);
  const [comparing, setComparing] = useState(false);
  const [attributeState, setAttributeState] = useState({
    open: false,
    loading: false,
    traceId: null,
    data: null,
    error: "",
    copied: false,
  });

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

  const loadEvalRuns = useCallback(async () => {
    setEvalLoading(true);
    try {
      const list = await api.evalRuns(30);
      setEvalRuns(list);
      setEvalCurrent((cur) => cur || list[0] || null);
      if (list.length) {
        setBaselineId((cur) => cur || String(list[Math.min(1, list.length - 1)].id));
        setCandidateId((cur) => cur || String(list[0].id));
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setEvalLoading(false);
    }
  }, []);

  useEffect(() => {
    if (view === "eval") loadEvalRuns();
  }, [view, loadEvalRuns]);

  const runGoldenEval = async () => {
    setEvalBusy(true);
    setError("");
    try {
      const detail = await api.runEval({ label: evalLabel.trim() });
      setEvalCurrent(detail);
      setCompareData(null);
      const list = await api.evalRuns(30);
      setEvalRuns(list);
      setCandidateId(String(detail.id));
      setBaselineId((cur) => {
        if (cur && Number(cur) !== detail.id) return cur;
        const other = list.find((run) => run.id !== detail.id);
        return other ? String(other.id) : String(detail.id);
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setEvalBusy(false);
    }
  };

  const compareSelectedRuns = async () => {
    if (!baselineId || !candidateId) return;
    setComparing(true);
    setError("");
    try {
      setCompareData(await api.compareEvals(Number(baselineId), Number(candidateId)));
    } catch (e) {
      setError(e.message);
    } finally {
      setComparing(false);
    }
  };

  const openAttribution = async (traceId) => {
    setAttributeState({
      open: true,
      loading: true,
      traceId,
      data: null,
      error: "",
      copied: false,
    });
    try {
      const data = await api.attributeTrace(traceId);
      setAttributeState((prev) => ({ ...prev, loading: false, data }));
    } catch (e) {
      setAttributeState((prev) => ({ ...prev, loading: false, error: e.message }));
    }
  };

  const closeAttribution = () => {
    setAttributeState({
      open: false,
      loading: false,
      traceId: null,
      data: null,
      error: "",
      copied: false,
    });
  };

  const copyDraft = async (text) => {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard) {
        await navigator.clipboard.writeText(text);
      }
    } catch {
      // Clipboard may be unavailable; the JSON stays visible for manual copy.
    }
    setAttributeState((prev) => ({ ...prev, copied: true }));
  };

  const selectClass =
    "rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent";

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold text-white">Observability</h1>
          <p className="text-xs text-slate-400">Execution telemetry, tool reliability, Safe Replay and the offline Eval Harness.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-md border border-line bg-panel p-0.5" role="tablist" aria-label="Observability view">
            <button
              type="button"
              role="tab"
              aria-selected={view === "traces"}
              onClick={() => setView("traces")}
              className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
                view === "traces" ? "bg-accent/15 text-accent" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Live Traces
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "eval"}
              onClick={() => setView("eval")}
              className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
                view === "eval" ? "bg-accent/15 text-accent" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Eval Harness
            </button>
          </div>
          <button
            onClick={() => {
              if (view === "eval") loadEvalRuns();
              setTick((value) => value + 1);
            }}
            className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            Refresh
          </button>
        </div>
      </div>

      <ErrorBanner message={error} />

      {view === "traces" ? (
        <>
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
                    <option value="mcp">MCP</option>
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
                        <div className="flex shrink-0 flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={() => openAttribution(run.execution_id)}
                            className="rounded-md border border-line px-3 py-1.5 text-xs font-medium text-slate-300 hover:border-accent hover:text-accent"
                          >
                            Attribute / Draft Case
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
        </>
      ) : (
        <EvalHarnessPanel
          runs={evalRuns}
          current={evalCurrent}
          loading={evalLoading}
          busy={evalBusy}
          label={evalLabel}
          onLabelChange={setEvalLabel}
          onRun={runGoldenEval}
          baselineId={baselineId}
          candidateId={candidateId}
          onBaselineChange={setBaselineId}
          onCandidateChange={setCandidateId}
          compareData={compareData}
          comparing={comparing}
          onCompare={compareSelectedRuns}
        />
      )}

      <AttributionModal state={attributeState} onClose={closeAttribution} onCopy={copyDraft} />
    </div>
  );
}
