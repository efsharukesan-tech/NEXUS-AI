import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const BADGE = {
  success: "bg-emerald-500/15 text-emerald-300",
  failed: "bg-red-500/15 text-red-300",
  blocked: "bg-red-500/15 text-red-300",
  cancelled: "bg-slate-500/20 text-slate-300",
  confirmation_required: "bg-amber-500/15 text-amber-300",
  invalid_arguments: "bg-slate-500/20 text-slate-300",
};

function ToolBadges({ runs }) {
  if (!runs?.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {runs.map((r, i) => (
        <span
          key={i}
          title={r.message}
          className={`rounded px-1.5 py-0.5 text-[11px] ${BADGE[r.status] || BADGE.invalid_arguments}`}
        >
          {r.action.replace(/_/g, " ")} · {r.status.replace(/_/g, " ")}
        </span>
      ))}
    </div>
  );
}

/* ---------- Execution plan ---------- */
function StepIcon({ status }) {
  const base = {
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round",
    strokeLinejoin: "round",
  };
  if (status === "completed")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-label="completed">
        <path d="M4 10.5l4 4 8-9" />
      </svg>
    );
  if (status === "waiting_confirmation")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-label="waiting for approval">
        <circle cx="10" cy="10" r="7" />
        <path d="M10 6v4l3 2" />
      </svg>
    );
  if (status === "cancelled")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-label="cancelled">
        <path d="M5 10h10" />
      </svg>
    );
  return (
    <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-label={status}>
      <path d="M5 5l10 10M15 5L5 15" />
    </svg>
  );
}

function PlanCard({ plan }) {
  if (!plan?.length) return null;
  return (
    <div className="mt-3 rounded-md border border-line bg-ink/40 p-3">
      <div className="mb-2 text-xs font-medium text-slate-400">Execution plan · {plan.length} steps</div>
      <ol className="space-y-1.5">
        {plan.map((s) => (
          <li key={s.step} className="flex items-start gap-2">
            <StepIcon status={s.status} />
            <div className="min-w-0 text-xs text-slate-200">
              <span className="text-slate-500">{s.step}.</span> {s.summary}
              <span className="ml-1.5 rounded bg-line px-1 py-0.5 text-[10px] text-slate-400">
                {s.action.replace(/_/g, " ")}
              </span>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

/* ---------- Approval card ---------- */
const STATE_TEXT = {
  approved: "Approved",
  rejected: "Cancelled",
  expired: "Expired. Ask NEXUS again.",
  blocked: "Blocked",
};

function ApprovalCard({ msg, busy, onDecide }) {
  const p = msg.pending_action;
  if (!p) return null;
  return (
    <div className="mt-3 rounded-md border border-amber-500/40 bg-amber-500/10 p-3">
      <div className="text-xs font-medium text-amber-300">Approval needed</div>
      <div className="mt-1 text-sm text-slate-200">{p.description}</div>
      {msg.pending_state === "waiting" ? (
        <div className="mt-3 flex gap-2">
          <button
            disabled={busy}
            onClick={() => onDecide(p.confirmation_id, true)}
            className="rounded-md bg-accent px-3 py-1 text-xs font-medium text-ink hover:opacity-90 disabled:opacity-50"
          >
            {busy ? "Working…" : "Approve"}
          </button>
          <button
            disabled={busy}
            onClick={() => onDecide(p.confirmation_id, false)}
            className="rounded-md border border-line px-3 py-1 text-xs text-slate-300 hover:bg-line disabled:opacity-50"
          >
            Cancel
          </button>
        </div>
      ) : (
        <div className="mt-2 text-xs text-slate-400">{STATE_TEXT[msg.pending_state] || msg.pending_state}</div>
      )}
    </div>
  );
}

/* ---------- Memories drawer ---------- */
const CATS = [
  ["preference", "Preferences"],
  ["project", "Projects"],
  ["note", "Notes"],
  ["fact", "Facts"],
];

function MemoryPanel({ open, onClose, tick }) {
  const [items, setItems] = useState([]);
  const [cat, setCat] = useState("preference");
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [confirmId, setConfirmId] = useState(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.memories());
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) reload();
  }, [open, tick, reload]);

  if (!open) return null;

  const add = async (e) => {
    e.preventDefault();
    const t = text.trim();
    if (!t) return;
    try {
      await api.addMemory(cat, t);
      setText("");
      await reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const remove = async (id) => {
    try {
      await api.deleteMemory(id);
      setConfirmId(null);
      await reload();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <aside className="fixed inset-y-0 right-0 z-20 w-full overflow-y-auto border-l border-line bg-panel p-4 shadow-xl sm:w-80">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-lg font-semibold text-white">Memories</h2>
        <button onClick={onClose} className="rounded-md border border-line px-2 py-1 text-xs text-slate-300 hover:bg-line">
          Close
        </button>
      </div>
      <p className="mb-3 text-xs text-slate-500">
        NEXUS keeps these even after you clear the chat. Do not save passwords or keys.
      </p>
      <ErrorBanner message={error} />

      <form onSubmit={add} className="mb-4 space-y-2">
        <select
          value={cat}
          onChange={(e) => setCat(e.target.value)}
          className="w-full rounded-md border border-line bg-ink px-2 py-2 text-sm outline-none focus:border-accent"
        >
          {CATS.map(([v, l]) => (
            <option key={v} value={v}>
              {l.replace(/s$/, "")}
            </option>
          ))}
        </select>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={300}
          placeholder="e.g. Favorite code editor is VS Code"
          className="w-full rounded-md border border-line bg-ink px-3 py-2 text-sm outline-none focus:border-accent"
        />
        <button
          disabled={!text.trim()}
          className="w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
        >
          Add memory
        </button>
      </form>

      {loading && items.length === 0 && <p className="text-sm text-slate-400">Loading…</p>}
      {!loading && items.length === 0 && (
        <p className="text-sm text-slate-400">Nothing saved yet. Tell NEXUS “Remember that…” or add one above.</p>
      )}

      {CATS.map(([v, label]) => {
        const group = items.filter((m) => m.category === v);
        if (!group.length) return null;
        return (
          <section key={v} className="mb-4">
            <h3 className="mb-1.5 text-xs font-medium text-slate-400">{label}</h3>
            <ul className="space-y-1.5">
              {group.map((m) => (
                <li key={m.id} className="flex items-start justify-between gap-2 rounded-md border border-line bg-ink/40 px-2.5 py-2">
                  <span className="text-sm text-slate-200">{m.content}</span>
                  {confirmId === m.id ? (
                    <span className="flex shrink-0 gap-1 text-xs">
                      <button onClick={() => remove(m.id)} className="text-red-400 hover:underline">
                        Delete
                      </button>
                      <button onClick={() => setConfirmId(null)} className="text-slate-400 hover:underline">
                        No
                      </button>
                    </span>
                  ) : (
                    <button
                      onClick={() => setConfirmId(m.id)}
                      className="shrink-0 text-xs text-slate-500 hover:text-red-400"
                      aria-label={`Delete memory: ${m.content}`}
                    >
                      Remove
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </aside>
  );
}

/* ---------- Page ---------- */
export default function AIAgentChat() {
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [memOpen, setMemOpen] = useState(false);
  const [memTick, setMemTick] = useState(0);
  const [error, setError] = useState("");
  const endRef = useRef(null);

  const load = useCallback(async () => {
    setMessages(await api.agentHistory());
  }, []);

  useEffect(() => {
    load()
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, [load]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const send = async (e) => {
    e.preventDefault();
    const msg = text.trim();
    if (!msg || sending) return;
    setSending(true);
    setError("");
    setText("");
    const temp = { id: `tmp-${Date.now()}`, role: "user", content: msg, tool_runs: [], plan: [] };
    setMessages((m) => [...m, temp]);
    try {
      await api.agent(msg);
    } catch (err) {
      setMessages((m) => m.filter((x) => x.id !== temp.id));
      setText(msg);
      setError(err.message);
      setSending(false);
      return;
    }
    try {
      await load();
    } catch (err) {
      setError(err.message);
    }
    setMemTick((t) => t + 1); // the AI may have saved or deleted a memory
    setSending(false);
  };

  const decide = async (confirmationId, approved) => {
    setBusyId(confirmationId);
    setError("");
    try {
      await api.agentConfirm(confirmationId, approved);
    } catch (err) {
      setError(err.message);
    }
    try {
      await load();
    } catch (err) {
      setError(err.message);
    }
    setBusyId(null);
  };

  const clearChat = async () => {
    try {
      await api.agentClear();
      setMessages([]);
      setConfirmClear(false);
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="flex h-[calc(100vh-8rem)] max-w-3xl flex-col md:h-[calc(100vh-4rem)]">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-2xl font-semibold text-white">AI Assistant</h1>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setMemOpen((o) => !o)}
            className={`rounded-md border px-3 py-1 text-xs hover:bg-line ${
              memOpen ? "border-accent text-accent" : "border-line text-slate-300"
            }`}
          >
            Memories
          </button>
          {confirmClear ? (
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">Delete all messages?</span>
              <button onClick={clearChat} className="rounded-md bg-red-500/80 px-2 py-1 text-white hover:bg-red-500">
                Yes, clear
              </button>
              <button onClick={() => setConfirmClear(false)} className="rounded-md border border-line px-2 py-1 text-slate-300">
                No
              </button>
            </div>
          ) : (
            <button
              onClick={() => setConfirmClear(true)}
              disabled={messages.length === 0}
              className="rounded-md border border-line px-3 py-1 text-xs text-slate-300 hover:bg-line disabled:opacity-40"
            >
              Clear chat
            </button>
          )}
        </div>
      </div>
      <ErrorBanner message={error} />

      <div className="flex-1 space-y-3 overflow-y-auto rounded-lg border border-line bg-panel p-4">
        {loading && <p className="text-slate-400">Loading conversation…</p>}
        {!loading && messages.length === 0 && (
          <p className="text-sm text-slate-400">
            Ask NEXUS to do something, for example “Check my CPU usage” or “Chrome open pannu”. Say “Remember that…”
            to save something for later.
          </p>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[85%] rounded-lg px-3 py-2 text-sm ${
                m.role === "user" ? "bg-accent text-ink" : "bg-line text-slate-200"
              }`}
            >
              <div className="whitespace-pre-wrap">{m.content}</div>
              {m.role === "assistant" &&
                (m.plan?.length ? <PlanCard plan={m.plan} /> : <ToolBadges runs={m.tool_runs} />)}
              {m.role === "assistant" && (
                <ApprovalCard msg={m} busy={busyId === m.pending_action?.confirmation_id} onDecide={decide} />
              )}
            </div>
          </div>
        ))}
        {sending && (
          <div className="flex items-center gap-2 text-sm text-slate-400">
            <span className="h-2 w-2 animate-pulse rounded-full bg-accent" />
            NEXUS is thinking…
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form onSubmit={send} className="mt-3 flex gap-2">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={2000}
          placeholder="Message NEXUS AI"
          className="flex-1 rounded-md border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-accent"
        />
        <button
          disabled={sending || !text.trim()}
          className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
        >
          Send
        </button>
      </form>

      <MemoryPanel open={memOpen} onClose={() => setMemOpen(false)} tick={memTick} />
    </div>
  );
}
