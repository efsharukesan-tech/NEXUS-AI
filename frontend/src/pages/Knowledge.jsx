import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";
import MemoryGraph from "../components/MemoryGraph";

const ACCEPT = ".txt,.md,.py,.json,.csv,.pdf";
const TOP_K_CHOICES = [4, 6, 10];

const TYPE_BADGE = {
  txt: "bg-slate-500/20 text-slate-300",
  md: "bg-accent/15 text-accent",
  py: "bg-emerald-500/15 text-emerald-300",
  json: "bg-amber-500/15 text-amber-300",
  csv: "bg-teal-500/15 text-teal-300",
  pdf: "bg-red-500/15 text-red-300",
};

function TypeBadge({ type }) {
  const label = String(type || "txt").toLowerCase();
  const cls = TYPE_BADGE[label] || "bg-line text-slate-300";
  return (
    <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${cls}`}>
      {label}
    </span>
  );
}

function isCapturedSource(source) {
  return String(source || "").startsWith("capture:");
}

function CapturedBadge() {
  return (
    <span
      title="Auto-indexed from the Quick Capture Inbox"
      className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-emerald-300"
    >
      Captured
    </span>
  );
}

function fmtTime(value) {
  if (!value) return "";
  const raw = String(value);
  const iso = raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw) ? raw : `${raw}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString();
}

const fieldClass =
  "w-full rounded-md border border-line bg-ink px-3 py-2 text-sm text-slate-200 outline-none focus:border-accent";

function AddNoteCard({ onIndexed }) {
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setError("Give the note a title first.");
      return;
    }
    if (!text.trim()) {
      setError("Write some text to index.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      await api.ingestKnowledgeText({ title: cleanTitle, text });
      setTitle("");
      setText("");
      await onIndexed();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="add-note-title">
      <h2 id="add-note-title" className="font-medium text-white">
        Add Note
      </h2>
      <p className="mt-0.5 text-xs text-slate-400">
        Paste a note, checklist or snippet. It is chunked and indexed locally for search.
      </p>
      <form onSubmit={submit} className="mt-3 space-y-3">
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Title</span>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            placeholder="e.g. Deployment Checklist"
            className={fieldClass}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Text</span>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={6}
            placeholder="Write or paste the note content here…"
            className={`${fieldClass} resize-y`}
          />
        </label>
        <ErrorBanner message={error} />
        <div className="flex items-center justify-end gap-2">
          <button
            type="submit"
            disabled={saving}
            className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
          >
            {saving ? "Indexing…" : "Save & Index"}
          </button>
        </div>
      </form>
    </section>
  );
}

function UploadCard({ onIndexed }) {
  const [title, setTitle] = useState("");
  const [file, setFile] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef(null);

  const pick = (next) => {
    setError("");
    setFile(next || null);
  };

  const onDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer?.files?.[0];
    if (dropped) pick(dropped);
  };

  const upload = async () => {
    if (!file) {
      setError("Choose or drop a file first.");
      return;
    }
    setUploading(true);
    setError("");
    try {
      await api.ingestKnowledgeUpload(file, title);
      setFile(null);
      setTitle("");
      if (inputRef.current) inputRef.current.value = "";
      await onIndexed();
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  };

  return (
    <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="upload-doc-title">
      <h2 id="upload-doc-title" className="font-medium text-white">
        Upload File
      </h2>
      <p className="mt-0.5 text-xs text-slate-400">
        Drag and drop or pick a file. Supports .txt, .md, .pdf, .py, .json and .csv (PDF uses optional pypdf).
      </p>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        className={`mt-3 cursor-pointer rounded-lg border border-dashed px-4 py-6 text-center transition-colors ${
          dragging ? "border-accent bg-accent/10" : "border-line bg-ink/40 hover:border-accent/60"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => pick(e.target.files?.[0])}
        />
        {file ? (
          <div>
            <p className="truncate text-sm font-medium text-white">{file.name}</p>
            <p className="mt-1 text-xs text-slate-400">
              {Math.max(1, Math.round(file.size / 1024))} KB · click to choose another file
            </p>
          </div>
        ) : (
          <div>
            <p className="text-sm text-slate-300">
              Drop a file here or <span className="text-accent">browse</span>
            </p>
            <p className="mt-1 text-[11px] text-slate-500">Max 2 MB · .txt .md .pdf .py .json .csv</p>
          </div>
        )}
      </div>

      <div className="mt-3 space-y-3">
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Title (optional)</span>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            placeholder="Defaults to the file name"
            className={fieldClass}
          />
        </label>
        <ErrorBanner message={error} />
        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={upload}
            disabled={uploading || !file}
            className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90 disabled:opacity-50"
          >
            {uploading ? "Uploading…" : "Upload & Index"}
          </button>
        </div>
      </div>
    </section>
  );
}

function DocumentList({ docs, loading, error, confirmId, deletingId, onAskDelete, onCancelDelete, onDelete }) {
  return (
    <section className="rounded-lg border border-line bg-panel" aria-labelledby="indexed-documents-title">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line p-4">
        <div>
          <h2 id="indexed-documents-title" className="font-medium text-white">
            Indexed Documents
          </h2>
          <p className="text-xs text-slate-400">Local SQLite index. Deleting a document removes all its chunks.</p>
        </div>
        <span className="rounded bg-line px-2 py-0.5 text-xs text-slate-300">
          {docs.length} document{docs.length === 1 ? "" : "s"} ·{" "}
          {docs.reduce((sum, d) => sum + (d.chunk_count || 0), 0)} chunks
        </span>
      </div>

      <div className="p-4">
        <ErrorBanner message={error} />
        {loading ? (
          <p className="text-sm text-slate-400">Loading documents…</p>
        ) : docs.length === 0 ? (
          <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-6 text-center text-sm text-slate-400">
            No documents indexed yet. Upload a file or add a note to get started.
          </p>
        ) : (
          <ul className="divide-y divide-line">
            {docs.map((doc) => (
              <li key={doc.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate text-sm font-medium text-white">{doc.title}</span>
                    <TypeBadge type={doc.file_type} />
                    {isCapturedSource(doc.source_path) && <CapturedBadge />}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                    <span>
                      {doc.chunk_count} chunk{doc.chunk_count === 1 ? "" : "s"}
                    </span>
                    <span>{doc.char_count.toLocaleString()} chars</span>
                    <span className="truncate">{doc.source_path}</span>
                    {doc.created_at && <span>{fmtTime(doc.created_at)}</span>}
                  </div>
                </div>
                {confirmId === doc.id ? (
                  <span className="flex shrink-0 items-center gap-2 text-xs">
                    <span className="text-slate-400">Delete?</span>
                    <button
                      type="button"
                      onClick={() => onDelete(doc.id)}
                      disabled={deletingId === doc.id}
                      className="text-red-400 hover:underline disabled:opacity-50"
                    >
                      {deletingId === doc.id ? "Deleting…" : "Yes"}
                    </button>
                    <button type="button" onClick={onCancelDelete} className="text-slate-400 hover:underline">
                      No
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => onAskDelete(doc.id)}
                    disabled={deletingId === doc.id}
                    className="shrink-0 self-start text-xs text-slate-500 hover:text-red-400 disabled:opacity-50 sm:self-auto"
                  >
                    Delete
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function SearchTester({ docs, onIndexedNeeded }) {
  const [query, setQuery] = useState("");
  const [topK, setTopK] = useState(4);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef(0);

  useEffect(() => {
    const clean = query.trim();
    if (!clean) {
      requestId.current += 1;
      setResult(null);
      setError("");
      setLoading(false);
      return undefined;
    }
    setLoading(true);
    const id = ++requestId.current;
    const timer = setTimeout(async () => {
      try {
        const data = await api.searchKnowledge(clean, topK);
        if (requestId.current !== id) return;
        setResult(data);
        setError("");
      } catch (err) {
        if (requestId.current !== id) return;
        setResult(null);
        setError(err.message);
      } finally {
        if (requestId.current === id) setLoading(false);
      }
    }, 350);
    return () => clearTimeout(timer);
  }, [query, topK, docs, onIndexedNeeded]);

  const hits = result?.results || [];
  const maxScore = hits.reduce((max, hit) => Math.max(max, Number(hit.score) || 0), 0) || 1;

  return (
    <section className="rounded-lg border border-line bg-panel p-4" aria-labelledby="search-tester-title">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="search-tester-title" className="font-medium text-white">
            Search Tester
          </h2>
          <p className="text-xs text-slate-400">
            Live BM25 + phrase-boost query over the local index. Shows matched chunks, scores and citations.
          </p>
        </div>
        {result && (
          <span className="text-[11px] text-slate-500">
            {result.count} match{result.count === 1 ? "" : "es"} for “{result.query}”
          </span>
        )}
      </div>

      <div className="mt-3 flex flex-col gap-2 sm:flex-row">
        <div className="relative flex-1">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            maxLength={500}
            placeholder="Ask your knowledge base, e.g. deployment checklist…"
            className={fieldClass}
            aria-label="Search knowledge base"
          />
        </div>
        <label className="flex items-center gap-2 text-xs text-slate-400">
          <span className="whitespace-nowrap">Top K</span>
          <select
            value={topK}
            onChange={(e) => setTopK(Number(e.target.value))}
            className="rounded-md border border-line bg-ink px-2 py-2 text-xs text-slate-200 outline-none focus:border-accent"
          >
            {TOP_K_CHOICES.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="mt-3">
        <ErrorBanner message={error} />
        {loading && !result ? (
          <p className="text-xs text-slate-400">Searching…</p>
        ) : !query.trim() ? (
          <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-5 text-center text-xs text-slate-400">
            Type a query to test retrieval. Empty or symbol-only queries are rejected; no matches returns zero results.
          </p>
        ) : result && hits.length === 0 ? (
          <p className="rounded-md border border-dashed border-line bg-ink/40 px-3 py-5 text-center text-xs text-slate-400">
            No matching chunks found in the indexed documents.
          </p>
        ) : hits.length > 0 ? (
          <ol className="space-y-2">
            {hits.map((hit, index) => {
              const pct = Math.max(4, Math.round(((Number(hit.score) || 0) / maxScore) * 100));
              return (
                <li
                  key={`${hit.document_id}-${hit.chunk_index}-${index}`}
                  className="rounded-md border border-line bg-ink/40 p-3"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">
                      {hit.citation}
                    </span>
                    <TypeBadge type={hit.file_type} />
                    {isCapturedSource(hit.source_path) && <CapturedBadge />}
                    <span className="text-[11px] text-slate-500">
                      doc #{hit.document_id} · chunk #{hit.chunk_index} · {hit.token_count} tokens
                    </span>
                    <span className="ml-auto flex items-center gap-2">
                      <span className="h-1.5 w-24 overflow-hidden rounded-full bg-line">
                        <span className="block h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
                      </span>
                      <span className="w-16 text-right font-mono text-[11px] text-slate-300">
                        {Number(hit.score).toFixed(4)}
                      </span>
                    </span>
                  </div>
                  <p className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-slate-300">
                    {hit.content}
                  </p>
                  <p className="mt-1.5 truncate text-[10px] text-slate-500">Source: {hit.source_path}</p>
                </li>
              );
            })}
          </ol>
        ) : null}
      </div>
    </section>
  );
}

export default function Knowledge() {
  const [docs, setDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");
  const [confirmId, setConfirmId] = useState(null);
  const [deletingId, setDeletingId] = useState(null);
  const [version, setVersion] = useState(0);
  const [subtab, setSubtab] = useState("search");

  const loadDocs = useCallback(async () => {
    try {
      const list = await api.knowledgeDocuments();
      setDocs(list);
      setDocsError("");
    } catch (e) {
      setDocsError(e.message);
    } finally {
      setLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    loadDocs();
  }, [loadDocs, version]);

  const refresh = useCallback(async () => {
    await loadDocs();
    setVersion((v) => v + 1);
  }, [loadDocs]);

  const remove = async (id) => {
    setDeletingId(id);
    setDocsError("");
    try {
      await api.deleteKnowledgeDocument(id);
      setConfirmId(null);
      await refresh();
    } catch (e) {
      setDocsError(e.message);
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold text-white">Knowledge</h1>
          <p className="text-xs text-slate-400">
            Local knowledge engine (RAG): SQLite index, pure-Python BM25 retrieval and grounded citations.
            Memory Graph adds time-aware personal facts with conflict-safe superseding.
          </p>
        </div>
        {subtab === "search" && (
          <button
            type="button"
            onClick={refresh}
            className="rounded-md border border-line px-3 py-1.5 text-xs text-slate-300 hover:border-accent hover:text-accent"
          >
            Refresh
          </button>
        )}
      </div>

      <div
        className="mb-4 inline-flex rounded-md border border-line bg-panel p-1"
        role="tablist"
        aria-label="Knowledge views"
      >
        <button
          type="button"
          role="tab"
          aria-selected={subtab === "search"}
          onClick={() => setSubtab("search")}
          className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
            subtab === "search" ? "bg-accent text-ink" : "text-slate-300 hover:text-white"
          }`}
        >
          Knowledge Search
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subtab === "memory"}
          onClick={() => setSubtab("memory")}
          className={`rounded px-3 py-1.5 text-xs font-medium transition-colors ${
            subtab === "memory" ? "bg-accent text-ink" : "text-slate-300 hover:text-white"
          }`}
        >
          Memory Graph
        </button>
      </div>

      {subtab === "search" ? (
        <>
          <div className="grid gap-4 xl:grid-cols-2">
            <UploadCard onIndexed={refresh} />
            <AddNoteCard onIndexed={refresh} />
          </div>

          <div className="mt-4">
            <SearchTester docs={docs} onIndexedNeeded={version} />
          </div>

          <div className="mt-4">
            <DocumentList
              docs={docs}
              loading={loadingDocs}
              error={docsError}
              confirmId={confirmId}
              deletingId={deletingId}
              onAskDelete={setConfirmId}
              onCancelDelete={() => setConfirmId(null)}
              onDelete={remove}
            />
          </div>
        </>
      ) : (
        <MemoryGraph />
      )}
    </div>
  );
}
