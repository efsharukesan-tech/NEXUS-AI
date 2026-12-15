/* Shared approval card; used by the AI chat and by Smart Routines. */
const STATE_TEXT = {
  approved: "Approved",
  rejected: "Cancelled",
  expired: "Expired. Ask NEXUS again.",
  blocked: "Blocked",
};

export default function ApprovalCard({ msg, busy, onDecide }) {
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
