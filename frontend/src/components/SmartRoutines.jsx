import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "./ErrorBanner";
import PlanCard from "./PlanCard";
import ApprovalCard from "./ApprovalCard";

const ACTIVE = new Set(["running", "waiting_for_approval"]);
const MAX_STEPS = 12;

const STATUS = {
  pending: { label: "Pending", cls: "bg-slate-500/20 text-slate-300" },
  running: { label: "Running", cls: "bg-accent/15 text-accent" },
  waiting_for_approval: { label: "Waiting for approval", cls: "bg-amber-500/15 text-amber-300" },
  completed: { label: "Completed", cls: "bg-emerald-500/15 text-emerald-300" },
  blocked: { label: "Blocked", cls: "bg-red-500/15 text-red-300" },
  cancelled: { label: "Cancelled", cls: "bg-slate-500/20 text-slate-300" },
  failed: { label: "Failed", cls: "bg-red-500/15 text-red-300" },
};

const LEVEL = {
  LEVEL_1_SAFE: { label: "1-click", cls: "bg-emerald-500/10 text-emerald-300" },
  LEVEL_2_CONFIRMATION: { label: "Needs approval", cls: "bg-amber-500/15 text-amber-300" },
  LEVEL_3_RESTRICTED: { label: "Restricted", cls: "bg-red-500/15 text-red-300" },
};

const ICON_PATHS = {
  sparkles: [
    "M10 2.5l1.5 4.1 4.1 1.5-4.1 1.5L10 13.7l-1.5-4.1L4.4 8.1l4.1-1.5L10 2.5Z",
    "M15.3 13.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7.7-1.9Z",
  ],
  code: ["M7 5.5L3 10l4 4.5", "M13 5.5L17 10l-4 4.5", "M11.4 3.8l-2.8 12.4"],
  activity: ["M2 10h3.5l2-5 3 10 2-5H18"],
  target: [
    "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14Z",
    "M10 6.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z",
  ],
  layers: ["M10 2.8l7 3.6-7 3.6-7-3.6 7-3.6Z", "M3 10.5l7 3.6 7-3.6", "M3 14l7 3.6 7-3.6"],
  terminal: ["M3 4.5h14v11H3z", "M6 8.5l2.5 2L6 12.5", "M11 12.5h4"],
  file: ["M6 2.5h5l3.5 3.5v11.5H6z", "M11 2.5V6h3.5", "M8.5 10h4", "M8.5 12.5h4"],
  browser: ["M3 4.5h14v11H3z", "M3 8h14", "M5.5 6.2h.01", "M7.5 6.2h.01"],
  clock: ["M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14Z", "M10 6v4.2l3 1.8"],
};

const ICON_CHOICES = Object.keys(ICON_PATHS);
const CATEGORIES = [
  ["general", "General"],
  ["productivity", "Productivity"],
  ["system", "System"],
  ["focus", "Focus"],
];

function RoutineIcon({ name, className = "h-4 w-4" }) {
  const paths = ICON_PATHS[name] || ICON_PATHS.sparkles;
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {paths.map((d, i) => (
        <path key={i} d={d} />
      ))}
    </svg>
  );
}

function defaultArguments(tool) {
  const args = {};
  for (const arg of tool.args || []) {
    if (arg.default !== null && arg.default !== undefined) args[arg.name] = arg.default;
    else if (arg.name === "app_name" && tool.app_choices?.length) args[arg.name] = tool.app_choices[0];
    else if (arg.enum?.length) args[arg.name] = arg.enum[0];
    else if (arg.type === "integer" || arg.type === "number") args[arg.name] = 0;
    else if (arg.type === "boolean") args[arg.name] = false;
    else args[arg.name] = "";
  }
  return args;
}

function ArgField({ tool, arg, value, onChange }) {
  const cls =
    "w-full rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent";
  const choices = arg.name === "app_name" && tool.app_choices?.length ? tool.app_choices : arg.enum || [];

  if (arg.type === "boolean") {
    return (
      <input
        type="checkbox"
        checked={Boolean(value)}
        onChange={(e) => onChange(e.target.checked)}
        className="h-4 w-4 accent-sky-400"
      />
    );
  }
  if (choices.length) {
    return (
      <select value={value ?? ""} onChange={(e) => onChange(e.target.value)} className={cls}>
        {!choices.includes(value) && (
          <option value="" disabled>
            Choose…
          </option>
        )}
        {choices.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    );
  }
  const numeric = arg.type === "integer" || arg.type === "number";
  return (
    <input
      type={numeric ? "number" : "text"}
      value={value ?? ""}
      onChange={(e) => onChange(numeric && e.target.value !== "" ? Number(e.target.value) : e.target.value)}
      className={cls}
    />
  );
}

function StepEditor({ index, step, tools, onChangeAction, onChangeArg, onRemove }) {
  const tool = tools.find((t) => t.name === step.action);
  return (
    <li className="rounded-md border border-line bg-ink/40 p-3">
      <div className="flex items-center gap-2">
        <span className="w-5 shrink-0 text-xs text-slate-500">{index + 1}.</span>
        <select
          value={step.action}
          onChange={(e) => onChangeAction(index, e.target.value)}
          className="min-w-0 flex-1 rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent"
        >
          <option value="">Choose a tool…</option>
          {tools.map((t) => (
            <option key={t.name} value={t.name}>
              {t.name.replace(/_/g, " ")}
              {t.level === "LEVEL_2_CONFIRMATION" ? " (needs approval)" : ""}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => onRemove(index)}
          className="shrink-0 rounded-md border border-line px-2 py-1 text-xs text-slate-400 hover:text-red-400"
        >
          Remove
        </button>
      </div>
      {tool ? (
        (tool.args || []).length ? (
          <div className="mt-2 grid gap-2 pl-7 sm:grid-cols-2">
            {(tool.args || []).map((arg) => (
              <label key={arg.name} className="block">
                <span className="mb-1 block text-[11px] text-slate-400">
                  {arg.name.replace(/_/g, " ")}
                  {arg.required && <span className="text-red-400"> *</span>}
                </span>
                <ArgField
                  tool={tool}
                  arg={arg}
                  value={step.arguments?.[arg.name]}
                  onChange={(v) => onChangeArg(index, arg.name, v)}
                />
              </label>
            ))}
          </div>
        ) : (
          <p className="mt-2 pl-7 text-[11px] text-slate-500">This tool needs no arguments.</p>
        )
      ) : null}
    </li>
  );
}

function RoutineBuilder({ form, setForm, tools, error, saving, onSubmit, onClose }) {
  const patch = (changes) => setForm((f) => ({ ...f, ...changes }));

  const changeAction = (index, name) => {
    const tool = tools.find((t) => t.name === name);
    setForm((f) => {
      const steps = f.steps.slice();
      steps[index] = { action: name, arguments: tool ? defaultArguments(tool) : {} };
      return { ...f, steps };
    });
  };

  const changeArg = (index, name, value) => {
    setForm((f) => {
      const steps = f.steps.slice();
      steps[index] = {
        ...steps[index],
        arguments: { ...steps[index].arguments, [name]: value },
      };
      return { ...f, steps };
    });
  };

  const addStep = () => patch({ steps: [...form.steps, { action: "", arguments: {} }] });
  const removeStep = (index) => patch({ steps: form.steps.filter((_, i) => i !== index) });

  const field = "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

  return (
    <div
      className="fixed inset-0 z-30 flex items-end justify-center bg-black/60 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="routine-builder-title"
    >
      <form
        onSubmit={onSubmit}
        className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-t-xl border border-line bg-panel p-4 shadow-xl sm:rounded-xl"
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 id="routine-builder-title" className="text-lg font-semibold text-white">
            {form.mode === "edit" ? "Edit routine" : "New routine"}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-line px-2 py-1 text-xs text-slate-300 hover:bg-line"
          >
            Close
          </button>
        </div>

        <div className="space-y-3">
          <label className="block">
            <span className="mb-1 block text-xs text-slate-400">Name</span>
            <input
              value={form.name}
              onChange={(e) => patch({ name: e.target.value })}
              maxLength={60}
              placeholder="e.g. Morning Setup"
              className={field}
              autoFocus
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-xs text-slate-400">Description</span>
            <textarea
              value={form.description}
              onChange={(e) => patch({ description: e.target.value })}
              maxLength={300}
              rows={2}
              placeholder="What does this routine do?"
              className={field}
            />
          </label>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-xs text-slate-400">Icon</span>
              <div className="flex items-center gap-2">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-accent/10 text-accent">
                  <RoutineIcon name={form.icon} className="h-4 w-4" />
                </span>
                <select
                  value={form.icon}
                  onChange={(e) => patch({ icon: e.target.value })}
                  className={field}
                >
                  {ICON_CHOICES.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
            </label>

            <label className="block">
              <span className="mb-1 block text-xs text-slate-400">Category</span>
              <select
                value={form.category}
                onChange={(e) => patch({ category: e.target.value })}
                className={field}
              >
                {CATEGORIES.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>

        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-medium text-white">Steps</h3>
            <span className="text-[11px] text-slate-500">
              {form.steps.length}/{MAX_STEPS}
            </span>
          </div>

          {tools.length === 0 && <p className="mb-2 text-xs text-slate-400">Loading available tools…</p>}
          {form.steps.length === 0 ? (
            <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-4 text-center text-xs text-slate-400">
              No steps yet. Add a tool below.
            </p>
          ) : (
            <ol className="space-y-2">
              {form.steps.map((step, index) => (
                <StepEditor
                  key={index}
                  index={index}
                  step={step}
                  tools={tools}
                  onChangeAction={changeAction}
                  onChangeArg={changeArg}
                  onRemove={removeStep}
                />
              ))}
            </ol>
          )}

          <button
            type="button"
            onClick={addStep}
            disabled={form.steps.length >= MAX_STEPS || tools.length === 0}
            className="mt-2 rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent disabled:opacity-40"
          >
            + Add step
          </button>
          <p className="mt-2 text-[11px] text-slate-500">
            Only real NEXUS tools are available here. Restricted tools can never be added, and steps that need
            approval will ask for it when you run the routine.
          </p>
        </div>

        <ErrorBanner message={error} />

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-md border border-line px-3 py-2 text-sm text-slate-300 hover:bg-line disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            disabled={saving}
            className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
          >
            {saving ? "Saving…" : form.mode === "edit" ? "Save changes" : "Create routine"}
          </button>
        </div>
      </form>
    </div>
  );
}

function RoutineCard({ routine, busy, runActive, confirming, onRun, onEdit, onAskDelete, onDelete, onCancelDelete }) {
  const level = LEVEL[routine.level] || LEVEL.LEVEL_1_SAFE;
  const reason = !routine.available
    ? routine.steps?.find((s) => !s.allowed)?.reason || "A step in this routine is no longer available."
    : runActive
      ? "Finish the current run first."
      : undefined;

  return (
    <div className="flex flex-col rounded-lg border border-line bg-panel p-4">
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-accent/10 text-accent">
          <RoutineIcon name={routine.icon} className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <h3 className="truncate text-sm font-medium text-white">{routine.name}</h3>
            {routine.is_builtin && (
              <span className="shrink-0 rounded bg-line px-1.5 py-0.5 text-[10px] text-slate-400">Built-in</span>
            )}
          </div>
          <p className="mt-0.5 line-clamp-2 text-xs text-slate-400">
            {routine.description || "No description."}
          </p>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className={`rounded px-1.5 py-0.5 ${level.cls}`}>{level.label}</span>
        <span className="rounded bg-line px-1.5 py-0.5 text-slate-400">
          {routine.step_count} step{routine.step_count === 1 ? "" : "s"}
        </span>
        {routine.category && (
          <span className="rounded bg-line px-1.5 py-0.5 capitalize text-slate-400">{routine.category}</span>
        )}
        {!routine.available && (
          <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-red-300" title={reason}>
            Unavailable
          </span>
        )}
      </div>

      <div className="mt-auto flex items-center gap-2 pt-3">
        <button
          onClick={() => onRun(routine)}
          disabled={busy || runActive || !routine.available}
          title={reason}
          className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-ink hover:opacity-90 disabled:opacity-50"
        >
          Run
        </button>
        {!routine.is_builtin && (
          <>
            <button
              onClick={() => onEdit(routine)}
              disabled={busy}
              className="rounded-md border border-line px-2 py-1.5 text-xs text-slate-300 hover:bg-line disabled:opacity-50"
            >
              Edit
            </button>
            {confirming ? (
              <span className="ml-auto flex items-center gap-1.5 text-xs">
                <span className="text-slate-400">Delete?</span>
                <button onClick={() => onDelete(routine.id)} disabled={busy} className="text-red-400 hover:underline">
                  Yes
                </button>
                <button onClick={onCancelDelete} className="text-slate-400 hover:underline">
                  No
                </button>
              </span>
            ) : (
              <button
                onClick={() => onAskDelete(routine.id)}
                disabled={busy}
                className="ml-auto text-xs text-slate-500 hover:text-red-400 disabled:opacity-50"
              >
                Delete
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function RunPanel({ run, approving, onDecide, onDismiss }) {
  const plan = run.steps.map((s) => ({
    step: s.index,
    action: s.action,
    summary: s.label || s.action.replace(/_/g, " "),
    status: s.status,
  }));
  const status = STATUS[run.status] || { label: run.status, cls: "bg-line text-slate-300" };
  const active = ACTIVE.has(run.status);

  return (
    <div className="mt-4 rounded-lg border border-accent/30 bg-panel p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium text-white">{run.routine_name}</h3>
        <span className={`rounded px-1.5 py-0.5 text-[11px] ${status.cls}`}>{status.label}</span>
        <span className="text-xs text-slate-500">
          Step {Math.min(run.current_step, run.total_steps)} of {run.total_steps}
        </span>
        {!active && (
          <button
            onClick={onDismiss}
            className="ml-auto rounded-md border border-line px-2 py-1 text-xs text-slate-300 hover:bg-line"
          >
            Dismiss
          </button>
        )}
      </div>
      <PlanCard plan={plan} />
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

export default function SmartRoutines() {
  const [routines, setRoutines] = useState([]);
  const [tools, setTools] = useState([]);
  const [run, setRun] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState(null);
  const [confirmId, setConfirmId] = useState(null);
  const [builder, setBuilder] = useState(null);
  const [builderError, setBuilderError] = useState("");
  const [saving, setSaving] = useState(false);
  const [approving, setApproving] = useState(false);
  const toolsRef = useRef([]);

  const loadRoutines = useCallback(async () => {
    setRoutines(await api.routines());
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [list, executions] = await Promise.all([api.routines(), api.routineExecutions(10)]);
        if (!alive) return;
        setRoutines(list);
        const active = executions.find((e) => ACTIVE.has(e.status));
        if (active) setRun(active);
        setError("");
      } catch (e) {
        if (alive) setError(e.message);
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const executionId = run?.execution_id;
  const runActive = run ? ACTIVE.has(run.status) : false;

  useEffect(() => {
    if (!executionId || !runActive) return undefined;
    let alive = true;
    const tick = async () => {
      try {
        const next = await api.routineExecution(executionId);
        if (alive) setRun(next);
      } catch (e) {
        if (alive) setError(e.message);
      }
    };
    const t = setInterval(tick, 2500);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [executionId, runActive]);

  useEffect(() => {
    if (!builder) return undefined;
    const onKey = (e) => {
      if (e.key === "Escape") {
        setBuilder(null);
        setBuilderError("");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [builder]);

  const ensureTools = async () => {
    if (toolsRef.current.length) return toolsRef.current;
    try {
      const list = (await api.routineTools()).filter(
        (t) => t.allowed && t.level !== "LEVEL_3_RESTRICTED"
      );
      toolsRef.current = list;
      setTools(list);
      return list;
    } catch (e) {
      setError(e.message);
      return [];
    }
  };

  const openCreate = () => {
    setBuilderError("");
    setBuilder({
      mode: "create",
      id: null,
      name: "",
      description: "",
      icon: "sparkles",
      category: "general",
      steps: [],
    });
    ensureTools();
  };

  const openEdit = (routine) => {
    setBuilderError("");
    setBuilder({
      mode: "edit",
      id: routine.id,
      name: routine.name,
      description: routine.description || "",
      icon: routine.icon || "sparkles",
      category: routine.category || "general",
      steps: (routine.steps || []).map((s) => ({ action: s.action, arguments: { ...s.arguments } })),
    });
    ensureTools();
  };

  const closeBuilder = () => {
    setBuilder(null);
    setBuilderError("");
  };

  const start = async (routine) => {
    setBusyId(routine.id);
    setError("");
    try {
      setRun(await api.runRoutine(routine.id));
    } catch (e) {
      setError(e.message);
    }
    setBusyId(null);
  };

  const decide = async (confirmationId, approved) => {
    setApproving(true);
    setError("");
    try {
      await api.agentConfirm(confirmationId, approved);
    } catch (e) {
      setError(e.message);
    }
    try {
      if (executionId) setRun(await api.routineExecution(executionId));
    } catch (e) {
      setError(e.message);
    }
    setApproving(false);
  };

  const remove = async (id) => {
    setBusyId(id);
    setError("");
    try {
      await api.deleteRoutine(id);
      setConfirmId(null);
      await loadRoutines();
      if (run?.routine_id === id && !ACTIVE.has(run.status)) setRun(null);
    } catch (e) {
      setError(e.message);
    }
    setBusyId(null);
  };

  const save = async (e) => {
    e.preventDefault();
    if (!builder) return;
    const name = builder.name.trim();
    if (name.length < 2) {
      setBuilderError("Name must be at least 2 characters.");
      return;
    }
    if (!builder.steps.length) {
      setBuilderError("Add at least one step.");
      return;
    }
    if (builder.steps.some((s) => !s.action)) {
      setBuilderError("Choose a tool for every step.");
      return;
    }
    const payload = {
      name,
      description: builder.description.trim(),
      icon: builder.icon,
      category: builder.category,
      steps: builder.steps.map((s) => ({ action: s.action, arguments: s.arguments })),
    };
    setSaving(true);
    setBuilderError("");
    try {
      if (builder.mode === "edit") await api.updateRoutine(builder.id, payload);
      else await api.createRoutine(payload);
      await loadRoutines();
      closeBuilder();
    } catch (err) {
      setBuilderError(err.message);
    }
    setSaving(false);
  };

  return (
    <section className="mt-6" aria-labelledby="smart-routines-title">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="smart-routines-title" className="font-medium text-white">
            Smart Routines
          </h2>
          <p className="text-xs text-slate-400">Your everyday workflows, one click away.</p>
        </div>
        <button
          onClick={openCreate}
          className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
        >
          New routine
        </button>
      </div>

      <ErrorBanner message={error} />

      {loading ? (
        <p className="text-sm text-slate-400">Loading routines…</p>
      ) : routines.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line bg-panel/60 p-6 text-center">
          <p className="text-sm text-slate-400">No routines yet.</p>
          <button onClick={openCreate} className="mt-1 text-sm text-accent hover:underline">
            Create your first routine
          </button>
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {routines.map((routine) => (
            <RoutineCard
              key={routine.id}
              routine={routine}
              busy={busyId === routine.id}
              runActive={runActive}
              confirming={confirmId === routine.id}
              onRun={start}
              onEdit={openEdit}
              onAskDelete={setConfirmId}
              onDelete={remove}
              onCancelDelete={() => setConfirmId(null)}
            />
          ))}
        </div>
      )}

      {run && (
        <RunPanel
          run={run}
          approving={approving}
          onDecide={decide}
          onDismiss={() => setRun(null)}
        />
      )}

      {builder && (
        <RoutineBuilder
          form={builder}
          setForm={setBuilder}
          tools={tools}
          error={builderError}
          saving={saving}
          onSubmit={save}
          onClose={closeBuilder}
        />
      )}
    </section>
  );
}
