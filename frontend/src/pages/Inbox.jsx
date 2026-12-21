import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

const KIND_META = {
  note: { label: "Note", cls: "bg-slate-500/20 text-slate-300" },
  link: { label: "Link", cls: "bg-accent/15 text-accent" },
  snippet: { label: "Snippet", cls: "bg-emerald-500/15 text-emerald-300" },
  idea: { label: "Idea", cls: "bg-amber-500/15 text-amber-300" },
};

const CAPTURE_KINDS = [
  { value: "", label: "Auto-detect" },
  { value: "note", label: "Note" },
  { value: "link", label: "Link" },
  { value: "snippet", label: "Snippet" },
  { value: "idea", label: "Idea" },
];

const FILTERS = [
  { id: "all", label: "All" },
  { id: "note", label: "Notes" },
  { id: "link", label: "Links" },
  { id: "snippet", label: "Snippets" },
  { id: "idea", label: "Ideas" },
  { id: "archived", label: "Archived" },
];

const EMPTY_COUNTS = { note: 0, link: 0, snippet: 0, idea: 0 };

const fieldClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

function fmtTime(value) {
  if (!value) return "";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

function parseHashTags(text) {
  const tags = [];
  const seen = new Set();
  const re = /(?:^|\s+)#([A-Za-z][A-Za-z0-9_-]{0,39})(?=$|\s|[.,;:!?)\]}])/g;
  let match;
  while ((match = re.exec(text)) !== null) {
    const tag = match[1].toLowerCase();
    if (!seen.has(tag)) {
      seen.add(tag);
      tags.push(tag);
    }
  }
  return tags;
}

function parseTagInput(raw) {
  return String(raw || "")
    .split(/[,\s]+/)
    .map((tag) => tag.trim().replace(/^#+/, "").toLowerCase())
    .filter(Boolean);
}

function KindBadge({ kind }) {
  const meta = KIND_META[kind] || { label: String(kind || "note"), cls: "bg-line text-slate-300" };
  return (
    <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${meta.cls}`}>
      {meta.label}
    </span>
  );
}

function CaptureCard({
  item,
  busy,
  editing,
  editTitle,
  editContent,
  editTags,
  confirmDelete,
  onStartEdit,
  onCancelEdit,
  onEditTitle,
  onEditContent,
  onEditTags,
  onSaveEdit,
  onPin,
  onArchive,
  onAskDelete,
  onCancelDelete,
  onDelete,
}) {
  const isLinkOnly = item.kind === "link" && item.url && item.content.trim() === item.url;

  if (editing) {
    return (
      <article className="bg-ink/20 px-4 py-4 sm:px-5">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <KindBadge kind={item.kind} />
          <span className="text-xs font-medium text-slate-300">Edit capture</span>
        </div>
        <div className="space-y-2.5">
          <input
            value={editTitle}
            onChange={(e) => onEditTitle(e.target.value)}
            maxLength={200}
            placeholder="Title (leave blank to auto-derive)"
            aria-label="Capture title"
            className={fieldClass}
          />
          <textarea
            value={editContent}
            onChange={(e) => onEditContent(e.target.value)}
            rows={5}
            maxLength={20000}
            placeholder="Capture content"
            aria-label="Capture content"
            className={`${fieldClass} resize-y`}
          />
          <input
            value={editTags}
            onChange={(e) => onEditTags(e.target.value)}
            maxLength={500}
            placeholder="Tags, comma separated (e.g. work, reading)"
            aria-label="Capture tags"
            className={fieldClass}
          />
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              type="button"
              onClick={onCancelEdit}
              disabled={busy}
              className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent/50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onSaveEdit}
              disabled={busy || !editContent.trim()}
              className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-ink hover:opacity-90 disabled:opacity-50"
            >
              {busy ? "Saving…" : "Save & Re-index"}
            </button>
          </div>
        </div>
      </article>
    );
  }

  return (
    <article
      className={`px-4 py-4 transition-colors sm:px-5 ${
        item.pinned ? "border-l-2 border-l-accent/60 bg-accent/5" : "hover:bg-ink/30"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <KindBadge kind={item.kind} />
            <h3 className="break-words text-sm font-medium text-slate-100">{item.title}</h3>
            {item.pinned && (
              <span className="rounded-full bg-accent/15 px-2 py-0.5 text-[10px] font-medium text-accent">
                Pinned
              </span>
            )}
            {item.indexed && !item.archived && (
              <span
                title={item.knowledge_doc_id ? `Knowledge doc #${item.knowledge_doc_id}` : "Indexed"}
                className="inline-flex items-center gap-1 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                Indexed in Knowledge
              </span>
            )}
            {item.archived && (
              <span className="rounded-full border border-line bg-ink px-2 py-0.5 text-[10px] text-slate-500">
                Archived
              </span>
            )}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] uppercase tracking-wide ${
                item.source === "mobile" ? "bg-accent/10 text-accent" : "bg-line text-slate-400"
              }`}
            >
              {item.source === "mobile" ? "Mobile" : "Desktop"}
            </span>
            <span>{fmtTime(item.created_at)}</span>
            {item.updated_at && item.updated_at !== item.created_at && (
              <span>· edited {fmtTime(item.updated_at)}</span>
            )}
          </div>
        </div>
      </div>

      <div className="mt-2.5">
        {isLinkOnly ? (
          <a
            href={item.url}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all text-sm text-accent underline decoration-accent/40 underline-offset-2 hover:decoration-accent"
          >
            {item.url}
          </a>
        ) : (
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-300">
            {item.content}
          </p>
        )}
        {!isLinkOnly && item.url && (
          <a
            href={item.url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-flex max-w-full items-center gap-1.5 rounded-md border border-accent/25 bg-accent/10 px-2.5 py-1 text-xs text-accent hover:bg-accent/15"
          >
            <span className="truncate">{item.url}</span>
            <span aria-hidden="true">↗</span>
          </a>
        )}
      </div>

      {item.tags?.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {item.tags.map((tag) => (
            <span
              key={tag}
              className="rounded-full border border-line bg-ink px-2 py-0.5 text-[11px] text-slate-400"
            >
              #{tag}
            </span>
          ))}
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={onStartEdit}
          disabled={busy}
          className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs font-medium text-slate-300 hover:border-accent/50 hover:text-accent disabled:opacity-50"
        >
          Edit
        </button>
        <button
          type="button"
          onClick={onPin}
          disabled={busy}
          className={`rounded-md border px-2.5 py-1 text-xs font-medium disabled:opacity-50 ${
            item.pinned
              ? "border-accent/40 bg-accent/15 text-accent hover:bg-accent/20"
              : "border-line bg-ink text-slate-300 hover:border-accent/40"
          }`}
        >
          {item.pinned ? "Unpin" : "Pin"}
        </button>
        <button
          type="button"
          onClick={onArchive}
          disabled={busy}
          className="rounded-md border border-line bg-ink px-2.5 py-1 text-xs font-medium text-slate-300 hover:border-amber-500/40 hover:text-amber-300 disabled:opacity-50"
        >
          {item.archived ? "Restore" : "Archive"}
        </button>
        {confirmDelete ? (
          <span className="ml-1 inline-flex items-center gap-2 text-xs">
            <span className="text-slate-400">Delete capture and its Knowledge entry?</span>
            <button
              type="button"
              onClick={onDelete}
              disabled={busy}
              className="font-semibold text-red-400 hover:underline disabled:opacity-50"
            >
              {busy ? "Deleting…" : "Yes, delete"}
            </button>
            <button
              type="button"
              onClick={onCancelDelete}
              disabled={busy}
              className="text-slate-400 hover:underline disabled:opacity-50"
            >
              Cancel
            </button>
          </span>
        ) : (
          <button
            type="button"
            onClick={onAskDelete}
            disabled={busy}
            className="rounded-md border border-red-500/30 bg-ink px-2.5 py-1 text-xs font-medium text-red-300 hover:bg-red-500/15 disabled:opacity-50"
          >
            Delete
          </button>
        )}
      </div>
    </article>
  );
}

export default function Inbox() {
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  const [items, setItems] = useState([]);
  const [counts, setCounts] = useState(EMPTY_COUNTS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Quick capture composer
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);

  // Row actions
  const [busyId, setBusyId] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [editContent, setEditContent] = useState("");
  const [editTags, setEditTags] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);

  const load = useCallback(async () => {
    try {
      const archivalView = filter === "archived";
      const res = await api.captures({
        q: debouncedSearch,
        includeArchived: archivalView,
      });
      const raw = res.items || [];
      let next;
      if (archivalView) next = raw.filter((item) => item.archived);
      else if (filter === "all") next = raw;
      else next = raw.filter((item) => item.kind === filter);
      setItems(next);
      setCounts({ ...EMPTY_COUNTS, ...(res.counts || {}) });
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [filter, debouncedSearch]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, [load]);

  const previewTags = parseHashTags(content);

  const archivedCounts = items.reduce(
    (acc, item) => {
      if (item.archived && acc[item.kind] !== undefined) acc[item.kind] += 1;
      return acc;
    },
    { ...EMPTY_COUNTS }
  );
  const displayCounts = filter === "archived" ? archivedCounts : counts;
  const allCount =
    filter === "archived" ? items.length : Object.values(counts).reduce((sum, n) => sum + (n || 0), 0);

  const filterCount = (id) => {
    if (id === "archived") return filter === "archived" ? items.length : null;
    if (id === "all") return allCount;
    return displayCounts[id] || 0;
  };

  const handleCreate = async () => {
    const text = content.trim();
    if (!text) {
      setError("Write or paste something to capture first.");
      return;
    }
    if (saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = { content: text };
      if (kind) payload.kind = kind;
      if (title.trim()) payload.title = title.trim();
      const created = await api.createCapture(payload);
      setContent("");
      setTitle("");
      setKind("");
      setNotice(
        `Captured "${created.title}"${created.indexed ? " and indexed in Knowledge" : ""}.`
      );
      if (filter === "archived") setFilter("all");
      else await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleComposerKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent?.isComposing) {
      e.preventDefault();
      handleCreate();
    }
  };

  const handlePin = async (item) => {
    setBusyId(item.id);
    setError("");
    setNotice("");
    try {
      const updated = await api.updateCapture(item.id, { pinned: !item.pinned });
      setNotice(updated.pinned ? "Capture pinned." : "Capture unpinned.");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (item) => {
    setBusyId(item.id);
    setError("");
    setNotice("");
    try {
      const nextArchived = !item.archived;
      await api.updateCapture(item.id, { archived: nextArchived });
      setNotice(
        nextArchived
          ? "Capture archived and removed from the Knowledge index."
          : "Capture restored and re-indexed in Knowledge."
      );
      if (editingId === item.id) setEditingId(null);
      setConfirmDeleteId(null);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const startEdit = (item) => {
    setEditingId(item.id);
    setEditTitle(item.title || "");
    setEditContent(item.content || "");
    setEditTags((item.tags || []).join(", "));
    setConfirmDeleteId(null);
    setError("");
    setNotice("");
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEditTitle("");
    setEditContent("");
    setEditTags("");
  };

  const saveEdit = async (item) => {
    if (!editContent.trim()) {
      setError("Capture content cannot be empty.");
      return;
    }
    setBusyId(item.id);
    setError("");
    setNotice("");
    try {
      await api.updateCapture(item.id, {
        title: editTitle.trim() || null,
        content: editContent,
        tags: parseTagInput(editTags),
      });
      setEditingId(null);
      setNotice("Capture updated and re-indexed in Knowledge.");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (item) => {
    setBusyId(item.id);
    setError("");
    setNotice("");
    try {
      await api.deleteCapture(item.id);
      setConfirmDeleteId(null);
      if (editingId === item.id) setEditingId(null);
      setNotice("Capture deleted and removed from Knowledge.");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const emptyMessage =
    filter === "archived"
      ? search.trim()
        ? "No archived captures match your search."
        : "No archived captures yet."
      : search.trim()
      ? "No captures match your search."
      : "No captures yet — drop a note, link, snippet or idea above.";

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold text-white">Inbox</h1>
          <p className="text-xs text-slate-400">
            Quick Capture Inbox — drop notes, links, snippets and ideas; every active capture is
            auto-indexed into Local Knowledge (RAG).
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
        >
          Refresh
        </button>
      </div>

      <ErrorBanner message={error} />
      {notice && (
        <div className="mb-4 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-300">
          {notice}
        </div>
      )}

      {/* Quick Capture Composer */}
      <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="quick-capture-title">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="quick-capture-title" className="font-medium text-white">
            Quick Capture
          </h2>
          <p className="text-[11px] text-slate-500">
            Enter to save · Shift+Enter for a new line · <span className="text-accent">#tags</span> are
            parsed automatically
          </p>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleCreate();
          }}
          className="mt-3 space-y-3"
        >
          <div className="flex flex-col gap-2 sm:flex-row">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value)}
              aria-label="Capture kind"
              className="rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent sm:w-40"
            >
              {CAPTURE_KINDS.map((k) => (
                <option key={k.value || "auto"} value={k.value}>
                  {k.label}
                </option>
              ))}
            </select>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={200}
              placeholder="Title (optional — auto-derived from first line or URL)"
              aria-label="Capture title (optional)"
              className={fieldClass}
            />
          </div>
          <textarea
            value={content}
            onChange={(e) => setContent(e.target.value)}
            onKeyDown={handleComposerKeyDown}
            rows={3}
            maxLength={20000}
            placeholder="Drop a note, link (https://…), code snippet or #idea…"
            aria-label="Capture content"
            className={`${fieldClass} resize-y`}
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
              {previewTags.length > 0 ? (
                <>
                  <span>Tags detected:</span>
                  {previewTags.map((tag) => (
                    <span
                      key={tag}
                      className="rounded-full border border-accent/30 bg-accent/10 px-2 py-0.5 text-accent"
                    >
                      #{tag}
                    </span>
                  ))}
                </>
              ) : (
                <span>Add #tags anywhere to label this capture.</span>
              )}
              <span className="ml-1 text-slate-600">{content.length.toLocaleString()} / 20,000</span>
            </div>
            <button
              type="submit"
              disabled={saving || !content.trim()}
              className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
            >
              {saving ? "Capturing & indexing…" : "Capture & Index"}
            </button>
          </div>
        </form>
      </section>

      {/* Filters + Search + Capture List */}
      <section className="mt-4 rounded-lg border border-line bg-panel" aria-labelledby="capture-list-title">
        <div className="flex flex-col gap-3 border-b border-line px-4 py-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Capture filters">
            {FILTERS.map((f) => {
              const active = filter === f.id;
              const badge = filterCount(f.id);
              return (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => {
                    setFilter(f.id);
                    setConfirmDeleteId(null);
                    if (editingId !== null) cancelEdit();
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1 text-xs font-medium transition ${
                    active
                      ? "border-accent/50 bg-accent/15 text-accent"
                      : "border-line bg-ink text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <span>{f.label}</span>
                  {badge !== null && (
                    <span
                      className={`rounded-full px-1.5 text-[10px] ${
                        active ? "bg-accent/20 text-accent" : "bg-line text-slate-400"
                      }`}
                    >
                      {badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          <div className="flex items-center gap-2">
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              maxLength={200}
              placeholder="Search title, content, URL, #tag…"
              aria-label="Search captures"
              className="w-full rounded-md border border-line bg-ink px-3 py-1.5 text-sm text-slate-200 outline-none focus:border-accent sm:w-64"
            />
          </div>
        </div>

        <div className="flex items-center justify-between border-b border-line px-4 py-2 text-[11px] text-slate-500">
          <span id="capture-list-title">
            {loading ? "Loading captures…" : `${items.length} capture${items.length === 1 ? "" : "s"} in this view`}
          </span>
          <span>Pinned first · newest first</span>
        </div>

        <div className="divide-y divide-line">
          {loading ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">Loading captures…</div>
          ) : items.length === 0 ? (
            <div className="px-5 py-8 text-center text-sm text-slate-400">{emptyMessage}</div>
          ) : (
            items.map((item) => (
              <CaptureCard
                key={item.id}
                item={item}
                busy={busyId === item.id}
                editing={editingId === item.id}
                editTitle={editTitle}
                editContent={editContent}
                editTags={editTags}
                confirmDelete={confirmDeleteId === item.id}
                onStartEdit={() => startEdit(item)}
                onCancelEdit={cancelEdit}
                onEditTitle={setEditTitle}
                onEditContent={setEditContent}
                onEditTags={setEditTags}
                onSaveEdit={() => saveEdit(item)}
                onPin={() => handlePin(item)}
                onArchive={() => handleArchive(item)}
                onAskDelete={() => setConfirmDeleteId(item.id)}
                onCancelDelete={() => setConfirmDeleteId(null)}
                onDelete={() => handleDelete(item)}
              />
            ))
          )}
        </div>
      </section>
    </div>
  );
}
