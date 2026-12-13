import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import { usePersistentState, useSpeechInput, useSpeechOutput } from "../hooks/useVoice";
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
  if (status === "pending")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" aria-label="pending">
        <circle cx="10" cy="10" r="7" strokeDasharray="2 3" />
      </svg>
    );
  if (status === "skipped")
    return (
      <svg {...base} className="mt-0.5 h-4 w-4 shrink-0 text-amber-500/70" aria-label="skipped">
        <path d="M4 10h8M14 10l2-2M14 10l2 2" />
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

/* ---------- Small pieces ---------- */
const QUICK_PROMPTS = ["Check my CPU usage", "Open Chrome", "List my memories", "Check running apps"];

function Icon({ d, className = "h-4 w-4" }) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"
      strokeLinejoin="round" className={className} aria-hidden="true">
      {d.map((p, i) => <path key={i} d={p} />)}
    </svg>
  );
}
const MIC = ["M10 2.5a2.5 2.5 0 0 0-2.5 2.5v5a2.5 2.5 0 0 0 5 0V5A2.5 2.5 0 0 0 10 2.5Z", "M4.5 9.5a5.5 5.5 0 0 0 11 0", "M10 15v2.5"];
const SPEAKER = ["M3 8v4h3l4 3.5v-11L6 8H3Z", "M13.5 7.5a3.5 3.5 0 0 1 0 5", "M15.5 5.5a6.5 6.5 0 0 1 0 9"];
const SPEAKER_OFF = ["M3 8v4h3l4 3.5v-11L6 8H3Z", "M14 8l4 4M18 8l-4 4"];

function ThinkingIndicator() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), 3000);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="flex justify-start" role="status" aria-live="polite">
      <div className="flex items-center gap-2 rounded-lg bg-line px-3 py-2 text-sm text-slate-400">
        <span className="flex gap-1" aria-hidden="true">
          {[0, 150, 300].map((d) => (
            <span key={d} style={{ animationDelay: `${d}ms` }}
              className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent motion-reduce:animate-none" />
          ))}
        </span>
        {slow ? "Working on it, tools may be running…" : "NEXUS is thinking…"}
      </div>
    </div>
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
  const [voiceReply, setVoiceReply] = usePersistentState("nexus.voiceReply", false);
  const [autoSend, setAutoSend] = usePersistentState("nexus.autoSend", false);
  const endRef = useRef(null);
  const inputRef = useRef(null);
  const baseRef = useRef(""); // text that was already typed when dictation started

  const tts = useSpeechOutput();
  const join = (a, b) => [a.trim(), b.trim()].filter(Boolean).join(" ");

  const mic = useSpeechInput({
    onInterim: (t) => setText(join(baseRef.current, t)),
    onDone: (t) => {
      if (t && autoSend) submit(join(baseRef.current, t));
      else inputRef.current?.focus();
    },
  });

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

  const toggleVoiceReply = () => {
    if (voiceReply) tts.stop();
    setVoiceReply(!voiceReply);
  };

  const toggleMic = () => {
    if (mic.listening) return mic.stop();
    tts.stop(); // do not let the microphone hear NEXUS speaking
    baseRef.current = text;
    mic.start();
  };

  const submit = async (raw) => {
    const msg = (raw ?? "").trim();
    if (!msg || sending) return;
    if (mic.listening) mic.stop();
    tts.stop();
    setSending(true);
    setError("");
    setText("");
    const temp = { id: `tmp-${Date.now()}`, role: "user", content: msg, tool_runs: [], plan: [] };
    setMessages((m) => [...m, temp]);
    let res;
    try {
      res = await api.agent(msg);
    } catch (err) {
      setMessages((m) => m.filter((x) => x.id !== temp.id));
      setText(msg);
      setError(err.message);
      setSending(false);
      return;
    }
    if (voiceReply) tts.speak(res.reply); // only the final text, never tool logs or JSON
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
      const res = await api.agentConfirm(confirmationId, approved);
      if (voiceReply) tts.speak(res.message);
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
      tts.stop();
      setMessages([]);
      setConfirmClear(false);
    } catch (err) {
      setError(err.message);
    }
  };

  const btn = "rounded-md border px-3 py-1 text-xs hover:bg-line";

  return (
    <div className="flex h-[calc(100vh-8rem)] max-w-3xl flex-col md:h-[calc(100vh-4rem)]">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold text-white">AI Assistant</h1>
        <div className="flex flex-wrap items-center gap-2">
          {tts.speaking && (
            <button onClick={tts.stop} className={`${btn} border-red-500/50 text-red-300`}>
              Stop speaking
            </button>
          )}
          <button
            onClick={toggleVoiceReply}
            disabled={!tts.supported}
            aria-pressed={voiceReply}
            title={
              !tts.supported
                ? "Voice replies are not supported in this browser."
                : voiceReply ? "Voice replies on. Click to mute." : "Voice replies off. Click to hear NEXUS."
            }
            className={`${btn} inline-flex items-center gap-1.5 disabled:opacity-40 ${
              voiceReply ? "border-accent text-accent" : "border-line text-slate-300"
            }`}
          >
            <Icon d={voiceReply ? SPEAKER : SPEAKER_OFF} className="h-3.5 w-3.5" />
            Voice {voiceReply ? "on" : "off"}
          </button>
          <button
            onClick={() => setMemOpen((o) => !o)}
            className={`${btn} ${memOpen ? "border-accent text-accent" : "border-line text-slate-300"}`}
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
              className={`${btn} border-line text-slate-300 disabled:opacity-40`}
            >
              Clear chat
            </button>
          )}
        </div>
      </div>
      <ErrorBanner message={error || mic.error} />

      <div className="flex-1 space-y-3 overflow-y-auto rounded-lg border border-line bg-panel p-4">
        {loading && <p className="text-slate-400">Loading conversation…</p>}
        {!loading && messages.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center gap-4 text-center">
            <p className="max-w-sm text-sm text-slate-400">
              Ask NEXUS to do something, or try one of these. Say “Remember that…” to save something for later.
            </p>
            <div className="flex flex-wrap justify-center gap-2">
              {QUICK_PROMPTS.map((q) => (
                <button
                  key={q}
                  onClick={() => submit(q)}
                  disabled={sending}
                  className="rounded-full border border-line bg-ink/40 px-3 py-1.5 text-sm text-slate-200 transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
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
        {sending && <ThinkingIndicator />}
        <div ref={endRef} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit(text);
        }}
        className="mt-3 flex items-center gap-2"
      >
        <input
          ref={inputRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={2000}
          placeholder={mic.listening ? "Listening… speak now" : "Message NEXUS AI"}
          className="flex-1 rounded-md border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-accent"
        />
        <button
          type="button"
          onClick={toggleMic}
          disabled={!mic.supported || sending}
          aria-pressed={mic.listening}
          aria-label={mic.listening ? "Stop listening" : "Start voice input"}
          title={
            !mic.supported
              ? "Voice input isn't supported in this browser. Try Chrome or Edge."
              : mic.listening ? "Stop listening" : "Speak your message"
          }
          className={`relative inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md border transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
            mic.listening ? "border-red-500 bg-red-500/20 text-red-300" : "border-line text-slate-300 hover:bg-line"
          }`}
        >
          {mic.listening && (
            <span className="absolute inset-0 animate-ping rounded-md bg-red-500/30 motion-reduce:animate-none" />
          )}
          <Icon d={MIC} className="relative h-4 w-4" />
        </button>
        <button
          disabled={sending || !text.trim()}
          className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
        >
          Send
        </button>
      </form>
      <div className="mt-2 flex min-h-[1.25rem] items-center justify-between text-xs text-slate-500">
        {mic.listening ? (
          <span className="flex items-center gap-1.5 text-red-300" role="status">
            <span className="h-2 w-2 animate-pulse rounded-full bg-red-500" />
            Listening… tap the mic to stop
          </span>
        ) : (
          <span />
        )}
        {mic.supported && (
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={autoSend}
              onChange={(e) => setAutoSend(e.target.checked)}
              className="accent-sky-400"
            />
            Auto-send when I stop speaking
          </label>
        )}
      </div>

      <MemoryPanel open={memOpen} onClose={() => setMemOpen(false)} tick={memTick} />
    </div>
  );
}
