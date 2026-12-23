# Phase 7 – Step 6: Opt-In Smart Clipboard & Error Watchman

A **privacy-first, opt-in, double-gated-off** clipboard companion that recognizes tracebacks,
JavaScript / PowerShell / SQL errors, invalid or valid JSON, risky shell commands, URLs (including
unsafe schemes) and plain text — while **blocking credentials before anything is stored**.

Zero new dependencies. 100% deterministic and offline by default. Tests never read the real OS
clipboard, never spawn PowerShell clipboard loops/subprocesses, never show popups and never call
Groq/an LLM. The real `database/nexus.db` is never modified by Step 6 tests.

NEW files
- backend/app/models/clipboard.py          additive `ClipboardSetting` / `ClipboardEvent` ORM models
- backend/app/services/clipboard_service.py core engine: schema, settings, secret guard, classifier, snapshot processor, ctypes reader, gated loop, diagnose
- backend/app/schemas/clipboard.py         Pydantic request/response contracts
- backend/app/routes/clipboard.py          `/api/clipboard/*` API
- backend/tests/check_ai_step19.py         offline tests, Scenarios A–I, **60 checks**
- PHASE7-STEP6-README.md                   this document

UPDATED files
- backend/app/models/__init__.py           exports `ClipboardSetting` / `ClipboardEvent`
- backend/app/main.py                      calls `ensure_clipboard_schema(engine)` additively, mounts the clipboard router, and starts `clipboard_loop` only when `NEXUS_CLIPBOARD_WATCH_ENABLED == "1"`
- frontend/src/services/api.js             adds `clipboardSettings`, `updateClipboardSettings`, `analyzeClipboard`, `clipboardEvents`, `formatClipboardEventJson`, `saveClipboardEventInbox`, `diagnoseClipboardEvent`, `dismissClipboardEvent`, `deleteClipboardEvent`, `purgeClipboardEvents`
- frontend/src/pages/Alerts.jsx             hosts a segmented **System Watchdog | Clipboard Watchman** view inside the existing Alerts sidebar page (no new sidebar tab)

UNTOUCHED (verified SHA-256 unchanged)
- backend/app/ai/openai_service.py, backend/app/ai/agent_service.py, backend/app/ai/workflow_graph.py
- backend/app/automation/permissions.py
- start_nexus.bat, stop_nexus.bat, desktop/*
- Existing offline suites `check_ai_step2.py`–`check_ai_step18.py` all remain green

## Double-Gated OFF by Default

Watching and toasts are each protected by **two independent gates**. Either gate alone does nothing.

| Capability | Env gate (default `"0"`) | DB setting (default `False`) | Result |
| --- | --- | --- | --- |
| Background clipboard polling | `NEXUS_CLIPBOARD_WATCH_ENABLED=1` | `clipboard_settings.enabled=true` | Only then does a tick read the clipboard |
| Desktop toast notification | `NEXUS_CLIPBOARD_TOAST=1` | `clipboard_settings.toast_enabled=true` | Only then may `watchdog_service.send_windows_toast` be called |

- Env gates accept only the exact string `"1"`; unset, `"0"`, `"true"`, `"yes"` are all OFF.
- `clipboard_tick(...)` checks the env gate **before** opening a DB session or touching the reader; with the env gate OFF it always reports `skipped_reason="env_disabled"` and `reads=0`.
- With the env gate ON but DB `enabled=False`, it reports `db_disabled` and `reads=0`.
- `process_clipboard_snapshot(...)` never notifies on blocked secrets or benign classifications; notifier exceptions are caught and wrapped (`notified=false`, snapshot still stored).
- Manual Paste Analysis (`POST /api/clipboard/analyze`) works even while watching is OFF.

Observed runtime only: `clipboard_loop` is created in `main.py` lifespan only if the env gate is ON; even then it idles without reading until the DB toggle is also enabled.

## Privacy & Secret Guard

Raw unredacted clipboard content is **never written to SQLite or logs**. Before storage:

1. Snapshots are normalized (line endings, trim) and bounded by `max_chars`.
2. Credential patterns are scanned. On any match the snapshot is stored as `status="blocked_secret"` with:
   - `secret_labels_json` — rule names only (e.g. `["groq_api_key", "aws_access_key"]`), never matched values;
   - generic summary `"Skipped: sensitive credential pattern detected"`;
   - `redacted_preview = NULL`, `diagnostics_json = {"blocked": true}`, `kind = "plain_text"`;
   - `content_hash` (SHA-256) and timestamps only.
3. Blocked events produce **no toast**, **no preview**, **no RAG/Inbox export**, and **no LLM call**. `format-json`, `save-inbox` and `diagnose` return **400** for blocked rows.
4. Non-secret snapshots store only a bounded `redacted_preview` (max 1200 chars + truncation marker) and secret-masked diagnostics. The raw tail beyond the preview is never stored.
5. `save-inbox` re-scans the preview before handing anything to `capture_service`; blocked rows are refused earlier.

Detected patterns (returned by label only): Groq `gsk_`, OpenAI/Anthropic `sk-`/`sk-proj-`/`sk-ant-api…`, GitHub `ghp_`/`github_pat_`, AWS `AKIA…`, Google `AIza…`, Slack `xox[baprs]-…`, Discord tokens, JWTs `eyJ…`, `Bearer <token>`, PEM private keys, DB URLs with inline passwords (`postgres(ql)`, `mysql`, `mariadb`, `mongodb(+srv)`, `redis(s)`, `amqp(s)`, `mssql`, `oracle`), and `.env` style assignments (`API_KEY=`, `SECRET=`, `TOKEN=`, `PASSWORD=`, `GROQ_API_KEY=`, etc.). DB URL passwords are replaced with `[REDACTED]` while scheme/user/host/path remain readable.

## Offline Classifier & Diagnostics

`classify_text(text)` is deterministic and performs zero network/LLM calls. It returns
`(kind, summary, diagnostics)` with accidentally secret-shaped diagnostic strings redacted.

| Kind | Detection | Key diagnostics |
| --- | --- | --- |
| `python_traceback` | `Traceback (most recent call last):`, `File "…", line N`, or a single `XxxError: msg` line | `exception_type`, `message`, `file`, `line`, `frame_count` |
| `js_error` | `Uncaught …` or `XxxError: …` with `at …` stack frames | `exception_type`, `message`, `file`, `line`, `column` |
| `powershell_error` | `CategoryInfo:`, `FullyQualifiedErrorId:`, `At line:N char:M` / `At <path>:N char:M` | `exception_type`, `message`, `file`, `line`, `column` |
| `sql_error` | sqlite3/psycopg2/pymysql/sqlalchemy/asyncpg/pyodbc errors, SQLSTATE, `ORA-`, syntax/constraint markers | `exception_type`, `message`, `hint` (e.g. `near token`) |
| `json_invalid` | Starts with `{`/`[` and fails `json.loads` | `line`, `column`, `position`, `error`, `syntax_hint` |
| `json_valid` | Starts with `{`/`[` and parses | `valid`, `json_type`, `item_count` |
| `shell_command` | Shell prompt/tokens or known risky patterns | `command_token`, `risk_flags`, `risk_labels`, `risk_level`, `warning` |
| `url` | Known scheme prefix or contains `://` | `scheme`, `hostname`, `url_safe`, `warning`, `risk_flags` |
| `plain_text` | Fallback | `headline`, `length`, `line_count` |

Shell risk flags include `destructive_delete` (`rm -rf`, `Remove-Item -Recurse -Force`, `del /s`, `rmdir /s`, `git reset --hard`, `git clean -f`), `destructive_sql` (`DROP TABLE/DATABASE/SCHEMA/INDEX/VIEW`, `TRUNCATE`, bare `DELETE FROM …`), `force_push` (`git push --force`/`-f`), `system_modification`, `privilege_escalation` (`sudo`, `RunAs`), `pipe_to_shell` (`curl … | bash`, `iwr … | iex`) and `world_writable` (`chmod 777`).

URLs: `http://`/`https://` with a hostname are `url_safe=true`; `javascript:`, `file:`, `data:`, `vbscript:`, `blob:`, `ms-msdt:` and other schemes are flagged `unsafe_url_scheme` with `url_safe=false`.

`format_json_preview(text)` pretty-prints valid secret-free JSON; it refuses invalid JSON or text still matching a secret pattern.

## Snapshot Processing Pipeline

`process_clipboard_snapshot(db, raw_text, *, source_app=None, now=None, notifier=None)`:

1. Ensures settings exist and deletes expired events (`expires_at <= now`).
2. Normalizes text; empty/whitespace → skipped `empty`.
3. Checks `source_app` against `ignored_apps` (defaults include KeePass, KeePassXC, 1Password, Bitwarden, LastPass, Dashlane, Enpass, Keeper, RoboForm, NordPass, Proton Pass, Sticky Password, SafeInCloud, KeeWeb; matching is case-insensitive, path/`.exe` tolerant) → skipped `ignored_app`.
4. Rejects content longer than `max_chars` → skipped `too_large`.
5. SHA-256 hashes the normalized content; an existing non-expired event with the same hash → `duplicate=true` (no new row, no toast).
6. Scans for secrets. Match → stores blocked event (no preview / toast / RAG / LLM) and returns `has_secret=true`, `secret_labels`.
7. Classifies offline and stores `kind`, bounded redacted preview, diagnostics JSON, `status="pending"`, and `expires_at = now + retention_hours`.
8. Notifies only for error/risky kinds and only if **both** toast gates pass; any notifier error is swallowed.

Snapshots failing validation/processing never raise into the background loop; errors are rolled back and reported as `skipped_reason="error"` without logging payloads.

## Win32 Clipboard Reader (ctypes, no subprocess)

`read_windows_clipboard(api=None)` uses standard-library `ctypes` against `user32`/`kernel32`:

- `OpenClipboard(None)` → `IsClipboardFormatAvailable(CF_UNICODETEXT=13)` → `GetClipboardData(13)` → `GlobalLock` → `wstring_at` → `GlobalUnlock` in a `finally`, then `CloseClipboard()` in an outer `finally`.
- Any failure (locked clipboard, non-text format, null handle, GlobalLock failure, API exception) returns `None` cleanly — no exceptions escape and `CloseClipboard` is always attempted once opened.
- **No PowerShell clipboard loop, no subprocess, no `Get-Clipboard`**.
- `api` is injectable, so tests exercise success/locked/non-text/error paths with a fake ctypes object and never touch the real clipboard (the test even monkeypatches `read_windows_clipboard` to fail if an API route tries to read it).
- `read_foreground_app_name()` is best-effort (same ctypes approach) for ignored-app matching. An injected `app_name_provider` is used by tests.

## API – `/api/clipboard`

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/settings` | Singleton settings, lazily created with OFF defaults (`enabled=false`, `toast_enabled=false`, poll 5s, max 12000 chars, retention 24h, ignored apps list) |
| PATCH | `/settings` | Partial update; rejects unknown fields/invalid types via 422. Poll interval 2–60s, max chars 64–50000, retention 1–720h, ignored apps ≤ 50 entries (trimmed/deduplicated) |
| POST | `/analyze` | Body `{text, source_app?, save?}`; `save` defaults **false** (no DB row) and works while watching is OFF. Secrets return `secret_detected=true`, labels and `redacted_preview=null`. With `save=true`, uses the snapshot pipeline (dedup/ignored/block/too_large honored) |
| GET | `/events` | Filters `kind`, `status`, `include_dismissed=false`, `limit=50` (1–200). Unknown `kind`/`status` → 422. Returns `events`, `total`, `pending_count`, `blocked_secret_count`; blocked rows always expose `redacted_preview=null` |
| POST | `/events/{id}/format-json` | Pretty-prints stored redacted preview for `json_valid` events; non-JSON → 400, blocked secret → 400, missing → 404 |
| POST | `/events/{id}/save-inbox` | Saves the **redacted preview** via `capture_service.create_capture(..., source="desktop", tags=["clipboard", kind])`, auto-indexing into Local RAG. Idempotent (`already_saved=true`). Blocked secret → 400, missing → 404 |
| POST | `/events/{id}/diagnose` | Deterministic offline diagnosis from stored diagnostics only — never reads raw clipboard. Blocked secret → 400, missing → 404. Optional safe enrichment is default OFF |
| POST | `/events/{id}/dismiss` | Sets `status="dismissed"`; missing → 404 |
| DELETE | `/events/{id}` | Deletes one event; missing → 404 |
| POST | `/purge` | Deletes all clipboard events (Inbox captures / RAG docs / settings are preserved) |

## UI – Existing Alerts Page (No New Sidebar Tab)

`frontend/src/pages/Alerts.jsx` keeps the existing System Alerts & Watchdog page and adds a compact segmented toggle: **System Watchdog | Clipboard Watchman**.

The Clipboard Watchman view provides:
- **Opt-in controls**: `Watch: On/Off`, `Toast: On/Off`, poll interval / max chars / retention settings, ignored apps summary, and a privacy note explaining that watching/toasts are double-gated by env flags and DB toggles and that raw clipboard content is never stored.
- **Manual Paste Analyzer**: textarea, optional “Also save to event list” checkbox (default off → `save:false`), kind badge, diagnostics (file/line/column, JSON syntax line/col, risk flags, hints, suggested actions), safe redacted preview or a red “Blocked — sensitive credential pattern detected” panel with labels only.
- **Detected Events**: kind / Blocked Secret badges, summary, timestamps, expiry, secret labels, inline diagnostics. Actions: **Diagnose**, **Format JSON** (valid JSON events), **Save to Inbox (RAG)**, **Copy Safe Preview** (browser clipboard only for the redacted preview), **Dismiss**, **Delete**, and **Purge All**; filters by kind/status and include-dismissed toggle. Blocked rows show no preview and hide/disable Diagnose/Format JSON/Save Inbox/Copy Safe Preview. Diagnosis and formatted JSON render inline.

## Optional AI Diagnosis Enrichment (Default OFF)

`diagnose_event` is offline by default. If and only if `NEXUS_CLIPBOARD_AI_DIAGNOSE == "1"` **and** the event is not blocked and has a stored redacted preview, it may call the existing `get_ai_service().complete(...)` with the already-redacted preview (never raw clipboard text, never blocked events). Any missing config, network or provider error silently falls back to the deterministic offline diagnosis. Tests mock the AI service, assert only the redacted preview is passed, and verify fallback — zero real LLM calls.

## Database Schema (Additive, Non-Destructive)

`ensure_clipboard_schema(engine)` runs `CREATE TABLE IF NOT EXISTS` equivalents (`checkfirst=True`) and is idempotent; it does not alter existing tables or seed rows.

- `clipboard_settings` (singleton `id=1`): `id`, `enabled`, `toast_enabled`, `poll_interval_seconds`, `max_chars`, `retention_hours`, `ignored_apps_json`, `updated_at`.
- `clipboard_events`: `id`, `content_hash`, `kind`, `summary`, `redacted_preview`, `diagnostics_json`, `secret_detected`, `secret_labels_json`, `status` (`pending` / `dismissed` / `saved_to_inbox` / `blocked_secret`), `capture_id`, `created_at`, `expires_at`.

## Verification

All commands run from `D:\NEXUS-AI\backend` with every background/toast/cloud flag forced to `"0"`:

- `.\venv\Scripts\python.exe tests\check_ai_step19.py` → **60 passed, 0 failed** (Scenarios A–I: schema/settings, secret guard & leak checks, ignored apps/dedup/oversize/retention/notifier, every classifier & diagnostics, ctypes reader resilience, double gates + tick/loop, full API CRUD/RAG/blocked-400, mocked AI enrichment, static privacy invariants, protected files, real DB untouched).
- Full regression `check_ai_step2.py`–`check_ai_step19.py` → all 18 suites exit `0`, **502 passed, 0 failed**, real `database/nexus.db` unchanged.
- Frontend `npm run build` → success (53 modules).
- Protected files (`openai_service.py`, `agent_service.py`, `workflow_graph.py`, `permissions.py`, `start_nexus.bat`, `stop_nexus.bat`) and all `desktop/*` files verified byte-for-byte unchanged by SHA-256.
