# Phase 7 – Step 2: Quick Capture Inbox (Auto-Indexed into Local RAG)

Drop notes, links, code snippets and ideas from the desktop **Inbox** or the paired iPhone
`/mobile` companion and search them immediately through the existing Local Knowledge Engine.
**Zero extra dependencies**, **zero LLM calls**, and full reuse of the existing BM25 indexer
(`knowledge_service.ingest_text` / `delete_document` / `search`).

NEW files
- backend/app/models/capture.py              `CaptureItem` SQLite table (`capture_items`)
- backend/app/schemas/capture.py             Pydantic create/update/output shapes + kind/source literals
- backend/app/services/capture_service.py    non-destructive migration, smart classifier, `#tag` extraction, URL safety guards, RAG sync, filters, mobile summary
- backend/app/routes/captures.py             `/api/captures` list/create/update/delete
- backend/tests/check_ai_step15.py           mocked offline tests, Scenarios A–F, 32 checks
- frontend/src/pages/Inbox.jsx               Inbox tab: quick capture composer, kind selector, live `#tag` preview, filter chips, search, Pin/Archive/Delete, inline edit, Indexed badge
- PHASE7-STEP2-README.md                     this document

UPDATED files
- backend/app/models/__init__.py              registers `CaptureItem`
- backend/app/main.py                         startup `ensure_capture_schema`, mounts captures router
- backend/app/schemas/remote.py               adds `RemoteCaptureIn`, `captures_count` & `recent_captures` on `RemoteStatusOut`
- backend/app/routes/remote.py                Bearer-protected `POST /api/remote/capture` + capture summary on `GET /api/remote/status`
- frontend/src/components/Sidebar.jsx         adds "Inbox" nav item
- frontend/src/App.jsx                        mounts `<Inbox />` for `page === "inbox"`
- frontend/src/pages/MobileCompanion.jsx      compact Quick Capture card + Inbox count + 401 disconnect handling
- frontend/src/pages/Knowledge.jsx            subtle "Captured" badge for `capture:*` docs/citations (uploaded docs unchanged)
- frontend/src/services/api.js                adds `/api/captures` helpers and `remoteCapture(token, data)`

UNTOUCHED
- backend/app/ai/openai_service.py, agent_service.py, workflow_graph.py, permissions.py
- start_nexus.bat, stop_nexus.bat, desktop/*
- backend/app/services/knowledge_service.py (reused as-is; no BM25/schema changes)
- All 320 existing offline tests (check_ai_step2.py–check_ai_step14.py)

## Database (Additive, Non-Destructive)
`ensure_capture_schema(engine)` creates only `capture_items` with `checkfirst=True`; it never drops,
alters, or seeds existing tables and creates zero fake rows.

`capture_items`: `id`, `kind` (`note` | `link` | `snippet` | `idea`), `title` (nullable; auto-derived),
`content`, `url` (nullable), `tags_json` (lowercase list), `source` (`desktop` | `mobile`),
`pinned` (default `false`), `archived` (default `false`), `knowledge_doc_id` (nullable FK →
`knowledge_documents.id` `ON DELETE SET NULL`), `created_at`, `updated_at`.

## Smart Classifier & Validation
- **Auto kind (when omitted):** a bare `http`/`https` URL or text containing one becomes `kind="link"`
  with `url` extracted; otherwise `kind="note"`. Explicit kinds are always honored.
- **URL safety:** only `http://` and `https://` URLs with a host are accepted. Unsafe/non-web schemes
  (`javascript:`, `file:`, `data:`, `vbscript:`, `blob:`, `ftp:`, …) are rejected in both `url` and
  content with `422`, before anything is persisted or indexed.
- **Tags:** standalone `#tags` anywhere in content are extracted, lowercased and deduplicated; explicit
  `tags` are normalized (`#Work` → `work`) and merged. `# Heading`, `#1`, hex colours and code comments
  like `# TODO` are left in the content.
- **Titles:** explicit titles are whitespace-collapsed; blank titles auto-derive from the first non-empty
  content line, falling back to the URL, then `"Untitled capture"` (truncated to 200 chars).
- **Limits:** content ≤ 20,000 chars, title ≤ 200 chars, URL ≤ 1,000 chars, ≤ 20 tags, each tag ≤ 40
  chars matching `[a-z0-9][a-z0-9_-]*`. Empty/whitespace/tag-only payloads are rejected (`422`).

## Local Knowledge (RAG) Sync
Each active capture owns exactly one `knowledge_documents` row, indexed through the existing
`knowledge_service.ingest_text(...)` as `source_path="capture:<kind>"`, `file_type="txt"`, with title,
URL, tags and content serialized into the searchable text.
- **Create:** ingest → link `knowledge_doc_id`.
- **Update (title/content/url/tags/kind):** ingest replacement first, delete only the previous linked
  doc, update link (pinning alone never re-indexes).
- **Archive:** deletes only its linked RAG doc and clears `knowledge_doc_id`; **Restore** re-ingests.
- **Delete:** removes only its linked RAG doc (tolerating manual deletion), then the capture row.
- Uploaded documents and documents belonging to other captures are never touched. Search results carry
  the usual `[Title #chunk]` citations; the Knowledge page shows a subtle **Captured** badge for them.

## API Summary
- `GET /api/captures?q=&kind=&tag=&include_archived=false` – pinned-first/newest-first list, `counts` by
  kind (`note`/`link`/`snippet`/`idea`) + `total`; `q` matches title/content/URL/tags, `tag` is exact
- `POST /api/captures` – create capture from desktop and auto-index (`201`; `422` on validation errors)
- `PATCH /api/captures/{id}` – edit title/content/kind/url/tags and toggle `pinned` / `archived`, keeping
  the RAG index in sync (`404` if missing)
- `DELETE /api/captures/{id}` – delete capture + its linked RAG entry (`204`; `404` if missing)
- `POST /api/remote/capture` – Bearer-authenticated mobile quick capture (`source="mobile"`, `201`; same
  `401` guard as other remote endpoints; `422` on validation errors)
- `GET /api/remote/status` – now also returns `captures_count` (active captures) and `recent_captures`
  (up to 5 latest active captures, pinned first)

## Frontend
- **Inbox (`frontend/src/pages/Inbox.jsx`):** quick capture textarea (`Enter` saves, `Shift+Enter` newline),
  Auto/Note/Link/Snippet/Idea selector, optional title, live `#tag` preview, All/Notes/Links/Snippets/
  Ideas/Archived chips with counts, debounced search, pinned-first cards with **Indexed in Knowledge**
  badge, inline Edit, **Pin/Unpin**, **Archive/Restore**, and confirmed **Delete**.
- **Mobile Companion:** compact **Quick Capture** card posts to `/api/remote/capture`, shows Inbox count,
  a "Saved to Inbox & indexed" confirmation, and disconnects cleanly on `401`.
- **Knowledge:** uploaded-document workflow and search/citations are unchanged; captured items appear as
  regular searchable documents with a **Captured** label.

## Verification
Run from the project root:
```powershell
$env:NEXUS_REMINDERS_ENABLED='0'; $env:NEXUS_REMINDERS_TOAST='0'; $env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'; $env:NEXUS_SCHEDULER_ENABLED='0'
foreach ($n in 2..15) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
Expected: all step suites exit `0` (352 total checks = prior 320 + new 32 in `check_ai_step15.py`) and
the Vite production build succeeds.
