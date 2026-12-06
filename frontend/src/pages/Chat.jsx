import { useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

export default function Chat() {
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef(null);

  useEffect(() => {
    api
      .history()
      .then(setMessages)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const send = async (e) => {
    e.preventDefault();
    const msg = text.trim();
    if (!msg || sending) return;
    setSending(true);
    setError("");
    try {
      const res = await api.sendMessage(msg);
      setMessages((m) => [...m, res.user_message, res.assistant_message]);
      setText("");
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="flex h-[calc(100vh-8rem)] max-w-3xl flex-col md:h-[calc(100vh-4rem)]">
      <h1 className="mb-4 text-2xl font-semibold text-white">AI Assistant</h1>
      <ErrorBanner message={error} />

      <div className="flex-1 space-y-3 overflow-y-auto rounded-lg border border-line bg-panel p-4">
        {loading && <p className="text-slate-400">Loading history…</p>}
        {!loading && messages.length === 0 && (
          <p className="text-sm text-slate-400">No messages yet. Type something below to start.</p>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[80%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${
                m.role === "user" ? "bg-accent text-ink" : "bg-line text-slate-200"
              }`}
            >
              {m.content}
            </div>
          </div>
        ))}
        {sending && <p className="text-sm text-slate-400">NEXUS is thinking…</p>}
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
          disabled={sending}
          className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
        >
          Send
        </button>
      </form>
    </div>
  );
}
