import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "./ErrorBanner";

const ENTITY_TYPES = ["preference", "decision", "project", "tool", "person", "schedule", "note"];

const ENTITY_BADGE = {
  preference: "bg-accent/15 text-accent",
  decision: "bg-emerald-500/15 text-emerald-300",
  project: "bg-sky-500/15 text-sky-300",
  tool: "bg-amber-500/15 text-amber-300",
  person: "bg-pink-500/15 text-pink-300",
  schedule: "bg-teal-500/15 text-teal-300",
  note: "bg-slate-500/20 text-slate-300",
};

const SOURCE_BADGE = {
  manual: "bg-slate-500/20 text-slate-300",
  capture: "bg-emerald-500/15 text-emerald-300",
  mcp: "bg-violet-500/15 text-violet-300",
  reminder: "bg-amber-500/15 text-amber-300",
};

const STATUS_BADGE = {
  active: "bg-emerald-500/15 text-emerald-300",
  superseded: "bg-slate-500/20 text-slate-400",
  retracted: "bg-red-500/15 text-red-300",
};

const fieldClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

const EMPTY_FORM = {
  subject: "",
  predicate: "",
  object_value: "",
  entity_type: "note",
  tags: "",
};

function fmtTime(value) {
  if (!value) return "";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function EntityBadge({ type }) {
  const label = String(type || "note").toLowerCase();
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${
        ENTITY_BADGE[label] || "bg-line text-slate-300"
      }`}
    >
      {label}
    </span>
  );
}

function SourceTag({ source }) {
  const label = String(source || "manual").toLowerCase();
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${SOURCE_BADGE[label] || "bg-line text-slate-300"}`}
    >
      {label}
    </span>
  );
}

function StatusBadge({ status }) {
  const label = String(status || "active").toLowerCase();
  const text = label.charAt(0).toUpperCase() + label.slice(1);
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${STATUS_BADGE[label] || "bg-line text-slate-300"}`}
    >
      {text}
    </span>
  );
}

function KpiCard({ label, value, accent }) {
  return (
    <div className="rounded-lg border border-line bg-panel px-4 py-3">
      <p className="text-[11px] uppercase tracking-wide text-slate-500">{label}</p>
      <p className={`mt-1 text-2xl font-semibold ${accent || "text-white"}`}>{value}</p>
    </div>
  );
}

export default function MemoryGraph() {
  const [facts, setFacts] = useState([]);
  const [counts, setCounts] = useState({ active: 0, superseded: 0, retracted: 0, links: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [asOfInput, setAsOfInput] = useState("");
  const [asOfIso, setAsOfIso] = useState("");
  const [asOfFacts, setAsOfFacts] = useState(null);
  const [asOfError, setAsOfError] = useState("");
  const [asOfLoading, setAsOfLoading] = useState(false);

  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(null);

  const [extractText, setExtractText] = useState("");
  const [candidates, setCandidates] = useState([]);
  const [extractError, setExtractError] = useState("");
  const [extracting, setExtracting] = useState(false);

  const [timeline, setTimeline] = useState(null);
  const [confirmRetractId, setConfirmRetractId] = useState(null);
  const [retractingId, setRetractingId] = useState(null);

  const loadCurrent = useCallback(async () => {
    try {
      const [list, graph] = await Promise.all([
        api.memoryFacts({ status: "active", limit: 100 }),
        api.memoryGraph(),
      ]);
      setFacts(list.facts || []);
      setCounts(graph.counts || { active: 0, superseded: 0, retracted: 0, links: 0 });
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadAsOf = useCallback(async (atIso) => {
    if (!atIso) {
      setAsOfFacts(null);
      setAsOfError("");
      return;
    }
    setAsOfLoading(true);
    setAsOfError("");
    try {
      const data = await api.memoryAsOf({ at: atIso, limit: 100 });
      setAsOfFacts(data.facts || []);
    } catch (e) {
      setAsOfFacts(null);
      setAsOfError(e.message);
    } finally {
      setAsOfLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCurrent();
  }, [loadCurrent]);

  useEffect(() => {
    loadAsOf(asOfIso);
  }, [asOfIso, loadAsOf]);

  const refreshAll = useCallback(async () => {
    await loadCurrent();
    if (asOfIso) await loadAsOf(asOfIso);
  }, [loadCurrent, loadAsOf, asOfIso]);

  const travel = () => {
    if (!asOfInput) {
      setAsOfError("Choose a date and time first.");
      return;
    }
    const parsed = new Date(asOfInput);
    if (Number.isNaN(parsed.getTime())) {
      setAsOfError("Invalid date/time.");
      return;
    }
    setAsOfError("");
    setAsOfIso(parsed.toISOString());
  };

  const viewCurrent = () => {
    setAsOfInput("");
    setAsOfIso("");
    setAsOfFacts(null);
    setAsOfError("");
  };

  const submitFact = async (payload) => {
    setSaving(true);
    setFormError("");
    try {
      const result = await api.createMemoryFact(payload);
      setConflict(null);
      await refreshAll();
      return result;
    } catch (err) {
      if (err.status === 409 && err.data && Array.isArray(err.data.conflicting_facts)) {
        setConflict({ payload, data: err.data });
        return null;
      }
      setFormError(err.message);
      return null;
    } finally {
      setSaving(false);
    }
  };

  const onAddManual = async (e) => {
    e.preventDefault();
    const payload = {
      subject: form.subject,
      predicate: form.predicate,
      object_value: form.object_value,
      entity_type: form.entity_type,
      source_type: "manual",
      tags: form.tags
        .split(",")
        .map((tag) => tag.trim())
        .filter(Boolean),
      supersede_existing: false,
    };
    const result = await submitFact(payload);
    if (result) {
      setForm(EMPTY_FORM);
      setFormError("");
    }
  };

  const keepExisting = () => {
    setConflict(null);
    setFormError("");
  };

  const supersedeOldFact = async () => {
    if (!conflict) return;
    const result = await submitFact({ ...conflict.payload, supersede_existing: true });
    if (result) {
      setConflict(null);
      setFormError("");
    }
  };

  const onPreviewExtract = async () => {
    setExtracting(true);
    setExtractError("");
    setFormError("");
    try {
      const data = await api.extractMemory(extractText);
      setCandidates(data.candidates || []);
      if (!data.candidates || data.candidates.length === 0) {
        setExtractError("No deterministic fact patterns were found in that text.");
      }
    } catch (e) {
      setCandidates([]);
      setExtractError(e.message);
    } finally {
      setExtracting(false);
    }
  };

  const addCandidate = async (candidate, index) => {
    const payload = {
      subject: candidate.subject,
      predicate: candidate.predicate,
      object_value: candidate.object_value,
      entity_type: candidate.entity_type || "note",
      cardinality: candidate.cardinality || "single",
      source_type: "manual",
      source_excerpt: candidate.source_excerpt || "",
      confidence: Number(candidate.confidence) || 0.7,
      tags: ["extracted"],
      supersede_existing: false,
    };
    const result = await submitFact(payload);
    if (result) {
      setCandidates((items) => items.filter((_, idx) => idx !== index));
    }
  };

  const openTimeline = async (fact) => {
    setTimeline({ fact, loading: true, chain: [], error: "" });
    try {
      const data = await api.memoryTimeline({
        subject: fact.subject,
        predicate: fact.predicate,
        factId: fact.id,
      });
      setTimeline({ fact, loading: false, chain: data.chain || [], error: "" });
    } catch (e) {
      setTimeline({ fact, loading: false, chain: [], error: e.message });
    }
  };

  const retract = async (fact) => {
    setRetractingId(fact.id);
    setError("");
    try {
      await api.retractMemoryFact(fact.id, "Retracted from Memory Graph UI");
      setConfirmRetractId(null);
      await refreshAll();
    } catch (e) {
      setError(e.message);
    } finally {
      setRetractingId(null);
    }
  };

  const viewingAsOf = Boolean(asOfIso);
  const visibleFacts = viewingAsOf ? asOfFacts || [] : facts;
  const isBlockedError = (message) => String(message || "").startsWith("Blocked:");

  return (
    <div className="space-y-4">
      {/* KPI strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard label="Active Facts" value={counts.active ?? 0} accent="text-emerald-300" />
        <KpiCard label="Superseded" value={counts.superseded ?? 0} />
        <KpiCard label="Retracted" value={counts.retracted ?? 0} accent="text-red-300" />
        <KpiCard label="Links" value={counts.links ?? counts.edges ?? 0} accent="text-accent" />
      </div>

      {/* As-Of Time Travel bar */}
      <section className="rounded-lg border border-line bg-panel p-4" aria-label="As-Of Time Travel">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[220px] flex-1">
            <h2 className="text-sm font-medium text-white">As-Of Time Travel</h2>
            <p className="text-[11px] text-slate-400">
              View which facts were valid at any instant. Historical rows stay intact.
            </p>
          </div>
          <label className="flex flex-col text-[11px] text-slate-400">
            <span className="mb-1">Instant (local time)</span>
            <input
              type="datetime-local"
              value={asOfInput}
              onChange={(e) => setAsOfInput(e.target.value)}
              className="rounded-md border border-line bg-ink px-2 py-1.5 text-xs text-slate-200 outline-none focus:border-accent"
              aria-label="As-of date and time"
            />
          </label>
          <button
            type="button"
            onClick={travel}
            className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-ink hover:opacity-90"
          >
            Travel
          </button>
          <button
            type="button"
            onClick={viewCurrent}
            className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            View Current
          </button>
        </div>
        <ErrorBanner message={asOfError} />
        {viewingAsOf && (
          <p className="mt-2 text-[11px] text-accent">
            Showing facts valid as of {fmtTime(asOfIso)}. {asOfLoading ? "Loading…" : `${visibleFacts.length} fact(s).`}
          </p>
        )}
      </section>

      <div className="grid gap-4 xl:grid-cols-2">
        {/* Add / Extract Fact panel */}
        <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="add-fact-title">
          <h2 id="add-fact-title" className="font-medium text-white">
            Add / Extract Fact
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            Manual facts are secret-scanned and never silently overwrite a conflicting single-cardinality fact.
          </p>
          <form onSubmit={onAddManual} className="mt-3 space-y-2.5">
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-xs text-slate-400">Subject</span>
                <input
                  value={form.subject}
                  onChange={(e) => setForm({ ...form, subject: e.target.value })}
                  placeholder="e.g. Database"
                  className={fieldClass}
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-slate-400">Predicate</span>
                <input
                  value={form.predicate}
                  onChange={(e) => setForm({ ...form, predicate: e.target.value })}
                  placeholder="e.g. uses"
                  className={fieldClass}
                />
              </label>
            </div>
            <label className="block">
              <span className="mb-1 block text-xs text-slate-400">Value</span>
              <input
                value={form.object_value}
                onChange={(e) => setForm({ ...form, object_value: e.target.value })}
                placeholder="e.g. PostgreSQL"
                className={fieldClass}
              />
            </label>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-xs text-slate-400">Entity type</span>
                <select
                  value={form.entity_type}
                  onChange={(e) => setForm({ ...form, entity_type: e.target.value })}
                  className={fieldClass}
                >
                  {ENTITY_TYPES.map((type) => (
                    <option key={type} value={type}>
                      {type}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-slate-400">Tags (comma separated)</span>
                <input
                  value={form.tags}
                  onChange={(e) => setForm({ ...form, tags: e.target.value })}
                  placeholder="e.g. backend, stack"
                  className={fieldClass}
                />
              </label>
            </div>
            <ErrorBanner message={formError} />
            {isBlockedError(formError) && (
              <p className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
                Secret blocked: the value was not stored or logged.
              </p>
            )}
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={saving}
                className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
              >
                {saving ? "Saving…" : "Add Fact"}
              </button>
            </div>
          </form>

          {/* Inline Conflict Banner */}
          {conflict && (
            <div
              className="mt-3 rounded-md border border-amber-500/40 bg-amber-500/10 p-3"
              role="alert"
              aria-label="Memory conflict"
            >
              <p className="text-sm font-medium text-amber-200">Conflict: an active fact already exists</p>
              <p className="mt-1 text-xs text-amber-100/80">
                {conflict.data.message ||
                  "A different active value already exists for this subject and predicate."}
              </p>
              <ul className="mt-2 space-y-1 text-xs text-slate-200">
                {(conflict.data.conflicting_facts || []).map((existing) => (
                  <li key={existing.id} className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">{existing.object_value}</span>
                    <StatusBadge status={existing.status} />
                    <span className="text-[10px] text-slate-500">
                      since {fmtTime(existing.valid_from)}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[11px] text-slate-400">
                New value: <span className="text-slate-200">{conflict.payload.object_value}</span>
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={keepExisting}
                  className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-200 hover:border-accent hover:text-accent"
                >
                  Keep Existing
                </button>
                <button
                  type="button"
                  onClick={supersedeOldFact}
                  disabled={saving}
                  className="rounded-md bg-amber-400 px-3 py-1.5 text-xs font-medium text-ink hover:opacity-90 disabled:opacity-50"
                >
                  Supersede Old Fact
                </button>
              </div>
            </div>
          )}

          <div className="mt-4 border-t border-line pt-3">
            <h3 className="text-sm font-medium text-white">Paste Preview</h3>
            <p className="mt-0.5 text-[11px] text-slate-400">
              Deterministic offline extraction (switched/migrated, prefer/use, decided, is now, deadline). Preview only until you add a candidate.
            </p>
            <textarea
              value={extractText}
              onChange={(e) => setExtractText(e.target.value)}
              rows={3}
              placeholder="e.g. I switched the database from SQLite to Postgres. Prefer tabs over spaces for editor."
              className={`${fieldClass} mt-2 resize-y`}
              aria-label="Text to extract facts from"
            />
            <ErrorBanner message={extractError} />
            {isBlockedError(extractError) && (
              <p className="mt-2 rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
                Secret blocked: nothing was extracted or stored.
              </p>
            )}
            <div className="mt-2 flex justify-end">
              <button
                type="button"
                onClick={onPreviewExtract}
                disabled={extracting || !extractText.trim()}
                className="rounded-md border border-accent/60 px-3 py-1.5 text-xs text-accent hover:bg-accent/10 disabled:opacity-50"
              >
                {extracting ? "Extracting…" : "Extract Candidates"}
              </button>
            </div>
            {candidates.length > 0 && (
              <ul className="mt-2 space-y-2">
                {candidates.map((candidate, index) => (
                  <li
                    key={`${candidate.subject}-${candidate.predicate}-${candidate.object_value}-${index}`}
                    className="rounded-md border border-line bg-ink/40 p-2.5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <EntityBadge type={candidate.entity_type} />
                      <span className="text-xs font-medium text-white">{candidate.subject}</span>
                      <span className="text-[11px] text-slate-400">{candidate.predicate}</span>
                      <span className="text-xs text-slate-200">→ {candidate.object_value}</span>
                      {candidate.previous_value && (
                        <span className="text-[10px] text-slate-500">
                          (was {candidate.previous_value})
                        </span>
                      )}
                      <button
                        type="button"
                        onClick={() => addCandidate(candidate, index)}
                        disabled={saving}
                        className="ml-auto rounded border border-line px-2 py-1 text-[11px] text-accent hover:border-accent disabled:opacity-50"
                      >
                        Add Fact
                      </button>
                    </div>
                    {candidate.source_excerpt && (
                      <p className="mt-1 truncate text-[10px] text-slate-500">{candidate.source_excerpt}</p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        {/* Active fact cards */}
        <section className="rounded-lg border border-line bg-panel" aria-labelledby="memory-facts-title">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line p-4">
            <div>
              <h2 id="memory-facts-title" className="font-medium text-white">
                {viewingAsOf ? "Facts As Of Selected Time" : "Active Facts"}
              </h2>
              <p className="text-xs text-slate-400">
                Time-aware facts with source metadata, timeline evolution and soft retraction.
              </p>
            </div>
            <button
              type="button"
              onClick={refreshAll}
              className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
            >
              Refresh
            </button>
          </div>
          <div className="p-4">
            <ErrorBanner message={error} />
            {loading ? (
              <p className="text-sm text-slate-400">Loading memory facts…</p>
            ) : visibleFacts.length === 0 ? (
              <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-6 text-center text-sm text-slate-400">
                {viewingAsOf
                  ? "No facts were valid at that instant."
                  : "No active facts yet. Add one manually or extract candidates from a paste."}
              </p>
            ) : (
              <ul className="space-y-2.5">
                {visibleFacts.map((fact) => (
                  <li key={fact.id} className="rounded-md border border-line bg-ink/40 p-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <EntityBadge type={fact.entity_type} />
                      <SourceTag source={fact.source_type} />
                      <StatusBadge status={fact.status} />
                      <span className="text-xs font-medium text-white">{fact.subject}</span>
                      <span className="text-[11px] text-slate-400">{fact.predicate}</span>
                      <span className="ml-auto text-[10px] text-slate-500">#{fact.id}</span>
                    </div>
                    <p className="mt-2 break-words text-sm text-slate-100">{fact.object_value}</p>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-slate-500">
                      <span>valid from {fmtTime(fact.valid_from)}</span>
                      {fact.valid_to && <span>until {fmtTime(fact.valid_to)}</span>}
                      {fact.source_id !== null && fact.source_id !== undefined && (
                        <span>source id {fact.source_id}</span>
                      )}
                      {(fact.tags || []).map((tag) => (
                        <span key={tag} className="rounded bg-line px-1.5 py-0.5 text-slate-300">
                          #{tag}
                        </span>
                      ))}
                    </div>
                    {fact.source_excerpt && (
                      <p className="mt-1.5 truncate text-[10px] text-slate-500">
                        “{fact.source_excerpt}”
                      </p>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => openTimeline(fact)}
                        className="rounded border border-line px-2 py-1 text-[11px] text-slate-300 hover:border-accent hover:text-accent"
                      >
                        Timeline
                      </button>
                      {confirmRetractId === fact.id ? (
                        <span className="flex items-center gap-2 text-[11px]">
                          <span className="text-slate-400">Retract this fact?</span>
                          <button
                            type="button"
                            onClick={() => retract(fact)}
                            disabled={retractingId === fact.id}
                            className="text-red-400 hover:underline disabled:opacity-50"
                          >
                            {retractingId === fact.id ? "Retracting…" : "Yes"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmRetractId(null)}
                            className="text-slate-400 hover:underline"
                          >
                            No
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmRetractId(fact.id)}
                          disabled={retractingId === fact.id || fact.status !== "active"}
                          className="rounded border border-line px-2 py-1 text-[11px] text-slate-400 hover:border-red-400 hover:text-red-300 disabled:opacity-40"
                        >
                          Retract
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {/* Timeline drawer */}
      {timeline && (
        <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-label="Fact timeline">
          <button
            type="button"
            aria-label="Close timeline"
            onClick={() => setTimeline(null)}
            className="flex-1 bg-black/60"
          />
          <aside className="h-full w-full max-w-md overflow-y-auto border-l border-line bg-panel p-5 shadow-2xl">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-lg font-semibold text-white">Fact Timeline</h2>
                <p className="mt-0.5 text-xs text-slate-400">
                  {timeline.fact.subject} · {timeline.fact.predicate}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setTimeline(null)}
                className="rounded border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent hover:text-accent"
              >
                Close
              </button>
            </div>
            <div className="mt-4">
              {timeline.loading ? (
                <p className="text-sm text-slate-400">Loading timeline…</p>
              ) : timeline.error ? (
                <ErrorBanner message={timeline.error} />
              ) : timeline.chain.length === 0 ? (
                <p className="text-sm text-slate-400">No timeline entries.</p>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-line bg-ink/50 p-2.5 text-[11px]">
                    {timeline.chain.map((item, index) => (
                      <span key={item.id} className="flex items-center gap-1.5">
                        {index > 0 && <span className="text-slate-500">→</span>}
                        <span className="rounded bg-line px-1.5 py-0.5 font-mono text-slate-200">
                          {item.version}
                        </span>
                        <StatusBadge status={item.status} />
                      </span>
                    ))}
                  </div>
                  <ol className="mt-3 space-y-2.5">
                    {timeline.chain.map((item, index) => (
                      <li key={item.id} className="rounded-md border border-line bg-ink/40 p-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {index > 0 && <span className="text-[11px] text-slate-500">→</span>}
                          <span className="rounded bg-line px-1.5 py-0.5 font-mono text-[11px] text-slate-200">
                            {item.version}
                          </span>
                          <StatusBadge status={item.status} />
                          <EntityBadge type={item.entity_type} />
                          <SourceTag source={item.source_type} />
                        </div>
                        <p className="mt-2 break-words text-sm text-slate-100">{item.object_value}</p>
                        <p className="mt-1 text-[11px] text-slate-400">
                          {item.changed_from
                            ? `Changed from “${item.changed_from}” to “${item.changed_to}”`
                            : `Initial value “${item.changed_to}”`}
                        </p>
                        <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-slate-500">
                          <span>valid from {fmtTime(item.valid_from)}</span>
                          {item.valid_to && <span>until {fmtTime(item.valid_to)}</span>}
                          {item.superseded_by_id && <span>superseded by #{item.superseded_by_id}</span>}
                          {item.source_id !== null && item.source_id !== undefined && (
                            <span>source id {item.source_id}</span>
                          )}
                        </div>
                        {item.source_excerpt && (
                          <p className="mt-1 text-[10px] text-slate-500">“{item.source_excerpt}”</p>
                        )}
                      </li>
                    ))}
                  </ol>
                </>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
