import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const BADGE = {
  success: "bg-emerald-500/15 text-emerald-300",
  failed: "bg-red-500/15 text-red-300",
  blocked: "bg-red-500/15 text-red-300",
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

export default function AIAgentChat() {
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [confirmClear, setConfirmClear] = useState(false);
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
    const temp = { id: `tmp-${Date.now()}`, role: "user", content: msg, tool_runs: [] };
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
      <ErrorBanner message={error} />

      <div className="flex-1 space-y-3 overflow-y-auto rounded-lg border border-line bg-panel p-4">
        {loading && <p className="text-slate-400">Loading conversation…</p>}
        {!loading && messages.length === 0 && (
          <p className="text-sm text-slate-400">
            Ask NEXUS to do something, for example “Check my CPU usage” or “Chrome open pannu”.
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
              {m.role === "assistant" && <ToolBadges runs={m.tool_runs} />}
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
    </div>
  );
}
