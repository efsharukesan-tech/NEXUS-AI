# Phase 6 – Step 4: Smart File Auto-Organizer (Dry-Run Preview + Undo)

Scan a folder (such as **Downloads** or **Desktop**) with a **strictly read-only dry-run preview**,
review the planned `File → Category / Destination` table, explicitly approve the move, and undo any
applied run safely. Files are only ever **moved** — never deleted, never overwritten. Zero new
dependencies and zero changes to the AI/safety core.

NEW files
- backend/app/models/organizer.py              additive SQLite tables `organizer_rules`, `organizer_runs`, `organizer_moves`
- backend/app/services/organizer_service.py    non-destructive migration, path guards, classification/skip rules, preview/apply/undo, rules CRUD
- backend/app/schemas/organizer.py             Pydantic request/response schemas (`extra="forbid"`, strict confirm bool)
- backend/app/routes/organizer.py              `/api/organizer` endpoints
- backend/tests/check_ai_step13.py             offline temp-dir test suite, Scenarios A–E, 22 checks
- frontend/src/pages/Organizer.jsx             Organizer tab (Dry-Run Scanner, Preview Panel, Run History & Undo)

UPDATED files
- backend/app/models/__init__.py               registers `OrganizerRule`, `OrganizerRun`, `OrganizerMove`
- backend/app/main.py                          calls `ensure_organizer_schema(engine)` on startup and includes the organizer router
- frontend/src/App.jsx                         mounts `<Organizer />` tab
- frontend/src/components/Sidebar.jsx          adds "Organizer" navigation item
- frontend/src/services/api.js                 adds `/api/organizer` API helpers

UNTOUCHED
- backend/app/ai/openai_service.py             strictly unchanged
- backend/app/ai/agent_service.py              strictly unchanged (no organizer tool registered)
- backend/app/ai/workflow_graph.py             strictly unchanged
- backend/app/automation/permissions.py        strictly unchanged
- start_nexus.bat, stop_nexus.bat              strictly unchanged
- desktop/*                                   strictly unchanged

## Installation
None. No new Python or npm packages are required for this step.

## Usage
Open the **Organizer** tab in NEXUS AI:
1. **Dry-Run Scanner** – choose the folder path or click **Downloads** / **Desktop** (detected from the current
   user's home directory, no hardcoded usernames). Optionally set ignore patterns (`*.log, *.bak`) and a
   minimum file age in hours, or load a saved rule. Press **Preview Dry-Run**.
2. **Preview Panel** – see category count chips, the `File → Category / Destination` table, and a collapsible
   list of skipped items (never touched). Press **Approve & Move N Files**, then confirm in the inline
   prompt. The button is disabled when 0 files are planned.
3. **Run History & Undo** – every preview/apply/undo run is listed newest-first with a status badge
   (`Preview`, `Applied`, `Reverted`, `Partial error`). Expand a run for its per-file log and use
   **Undo Run** (with confirmation) to move applied files back to their original folder.

## Default Category Map
`Images`, `Documents`, `Spreadsheets`, `Presentations`, `Videos`, `Audio`, `Archives`, `Installers`,
`Code`, and `Others` (fallback for unknown extensions / no extension). The map is editable per request
or per saved rule and validated (no path separators, no `.`/`..`, no reserved Windows device names).

## Safety Guarantees
1. **Strictly Read-Only Preview:** `create_preview_run` only lists top-level files, classifies them and
   stores the plan. It creates no folders and does not move, rename or modify any file.
2. **Explicit Confirmation:** `POST /runs/{id}/apply` and `POST /runs/{id}/undo` require a JSON body
   `{"confirm": true}`; missing/false/empty confirmation returns `400` before any filesystem action.
   Applying is only possible from an existing `preview` run, never by ad-hoc path.
3. **No Deletes, No Overwrites:** apply moves files only with `os.rename` from `src_path` to the planned
   destination. Collisions get numeric suffixes (`name (1).ext`), and destinations are re-checked on disk at
   apply time (if a file appeared after the preview, a fresh suffix is chosen and recorded).
4. **Undo Restores in Reverse Order:** undo moves `dst_path → src_path` from newest move to oldest. If a
   file already exists at the original `src_path`, that file is refused (recorded as `error`) and the rest
   still restore; the run becomes `partial_error`. Fully restored runs become `reverted` with `reverted_at`.
5. **Per-File Error Isolation:** a missing/changed source or failed move marks only that file `error`;
   the run becomes `partial_error` and the remaining files continue. Nothing is ever deleted.
6. **Protected Locations & Traversal:** drive roots (`C:\`, `D:\`, …), `C:\Windows` (and subfolders),
   `C:\Program Files`, `C:\Program Files (x86)`, the NEXUS-AI repo folder, the user home folder itself,
   any path containing `..`, relative paths, non-folders, symlinks/reparse points, and nonexistent
   paths are rejected with `422`. Both raw and resolved paths are checked case-insensitively on Windows.
7. **Top-Level Files Only:** subfolders are never recursed into and are recorded as skipped. Hidden/system
   files (dot-prefixed, `Thumbs.db`, `desktop.ini`, Windows hidden/system attributes), in-progress
   downloads (`.crdownload`, `.part`, `.tmp`), ignore globs, and files newer than the minimum age are
   recorded as `skipped` with a reason.
8. **No Auto-Move:** rules default to `enabled=false`, startup seeds nothing and never moves files, and
   the organizer is not registered as an AI tool or scheduler action.

## Database (additive, non-destructive)
- `organizer_rules` – `id`, `name`, `source_dir`, `category_map_json`, `ignore_patterns_json`,
  `min_age_hours` (default `0`), `enabled` (default `false`), `last_run_at`, `created_at`, `updated_at`
- `organizer_runs` – `id`, `rule_id` (nullable FK → `organizer_rules.id` `ON DELETE SET NULL`),
  `source_dir`, `status` (`preview`/`applied`/`reverted`/`partial_error`), `planned_count`,
  `moved_count`, `skipped_count`, `error_count`, `created_at`, `reverted_at`
- `organizer_moves` – `id`, `run_id` (FK → `organizer_runs.id` `ON DELETE CASCADE`), `src_path`,
  `dst_path`, `category`, `size_bytes`, `status` (`planned`/`moved`/`reverted`/`skipped`/`error`),
  `error_message`

`ensure_organizer_schema(engine)` uses `checkfirst=True` and leaves existing tables/rows untouched.
Deleting a rule keeps run history and clears `rule_id` on those runs.

## API Summary (`/api/organizer`)
- `GET  /api/organizer/defaults` – preset `Downloads`/`Desktop` paths from the current user home, default category map, limits
- `GET  /api/organizer/rules` – list saved rules
- `POST /api/organizer/rules` – create a rule (`201`; validates name, folder path safety, category map, ignore globs, min age)
- `PATCH /api/organizer/rules/{rule_id}` – update rule fields (`404` when missing)
- `DELETE /api/organizer/rules/{rule_id}` – delete a rule (`204`; history runs keep their log with `rule_id=null`)
- `POST /api/organizer/preview` – run a read-only preview for `source_dir` or `rule_id` (with optional overrides) and persist the plan
- `POST /api/organizer/runs/{run_id}/apply` – requires `{"confirm": true}` (`400` otherwise); moves files per preview, `409` if not a preview or nothing planned
- `GET  /api/organizer/runs?limit=25` – run summaries with status and counts (limit 1–100)
- `GET  /api/organizer/runs/{run_id}` – run detail including the per-file move log
- `POST /api/organizer/runs/{run_id}/undo` – requires `{"confirm": true}` (`400` otherwise); restores moved files in reverse order

## Verification
Run from the project root:
```powershell
foreach ($n in 2..13) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
Expected: `check_ai_step2.py`–`check_ai_step12.py` (278 checks) plus `check_ai_step13.py` (22 checks,
temp directories and in-memory SQLite only — no real user folders or files touched) all pass, and the
frontend production build succeeds.

## Rollback
Stop the backend and frontend, then revert the NEW/UPDATED files listed above. The organizer tables can
be left in place (they are additive and ignored by older code) or dropped manually with
`DROP TABLE organizer_moves; DROP TABLE organizer_runs; DROP TABLE organizer_rules;`. No existing table
or file is migrated or modified by this step.
