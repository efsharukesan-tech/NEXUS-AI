# NEXUS AI

A local-first, security-hardened personal AI operating assistant for Windows 11 — powered by **LangGraph**, **FastAPI**, **React**, and **Groq** (`openai/gpt-oss-120b`).  
Built as an **agent orchestrating Groq + LangGraph**, not a custom-trained model: NEXUS AI automates desktop apps, schedules routines, watches system health, organizes folders with dry-run + undo, answers questions over your local documents with offline RAG, traces and replays agent runs, runs a deterministic eval harness, exposes permission-gated tools over MCP, captures notes into searchable RAG, sets reminders, chains event-driven automations, and offers an opt-in privacy-first Clipboard Watchman — or launches like a native desktop app with a system tray icon.

[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.6-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.3.3-1C3C3C?style=flat-square)](https://langchain-ai.github.io/langgraph/)
[![React + Vite](https://img.shields.io/badge/React_%2B_Vite-5.4-61DAFB?style=flat-square&logo=react&logoColor=0d1117)](https://vitejs.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3-38BDF8?style=flat-square&logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Local--First-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Offline Tests](https://img.shields.io/badge/Offline_Tests-520%2F521_Passing-D29922?style=flat-square)](#4-run-the-offline-test-suite-520521)

---

## Security & Verification Highlights

- **3-tier fail-closed permission gate:** every automation action — chat, voice, routines, replay, scheduler, triggers, MCP and mobile — passes through one backend gate (`backend/app/automation/permissions.py`); unknown actions default to Level 3 (blocked).
- **Offline mocked verification:** **510/510** maintained offline checks pass across 18 suites (`check_ai_step2.py`–`check_ai_step19.py`), and **520/521** across all 19 scripts including the legacy `check_ai_step1.py` smoke test (one pre-existing mismatch documented below), using in-memory/temp SQLite, temp dirs and mocked HTTP transports — zero API keys, zero internet, zero real app launches, zero real clipboard reads and zero real `database/nexus.db` writes.
- **Default-OFF safety gates:** MCP Streamable HTTP is off unless `NEXUS_MCP_HTTP_ENABLED=1` (then localhost-only + Bearer-protected); the Organizer requires a read-only dry-run preview plus explicit `{"confirm": true}`; Clipboard Watchman is double-gated (`NEXUS_CLIPBOARD_WATCH_ENABLED=1` **and** DB `enabled`, plus `NEXUS_CLIPBOARD_TOAST=1` **and** DB `toast_enabled`, all default OFF); event-trigger starter templates seed disabled; trigger real execution needs both `dry_run=false` and `confirm=true`.
- **Secret-safe by design:** credentials (API keys, tokens, JWTs, PEM keys, DB URLs with passwords, `.env` assignments) are blocked before storage; blocked clipboard events keep only rule labels and a generic summary — never raw content, previews, toasts, RAG documents or LLM calls.

---

## Architecture

```mermaid
flowchart TD
    Tray["Windows Desktop App Pack (desktop/: WinForms System Tray + --app= Window)"]
    Desktop["Desktop Web UI (React + Vite + Voice STT/TTS)"]
    Mobile["Mobile Companion (/mobile over LAN + Bearer Auth)"]
    MCPClient["External MCP Clients (VS Code, Claude Desktop, Cursor, Antigravity via stdio)"]

    API["FastAPI Backend (/api/*, opt-in /mcp, CORS, Rate Limiter, Local-Host Guard)"]

    subgraph Core["Agent Execution Core"]
        Graph["LangGraph Stateful Workflow (Durable Pause & Auto-Resume)"]
        Gate["3-Level Permission & Safety Gate (Fail-Closed)"]
    end

    subgraph Phase6["Phase 6 Automation Services (asyncio in FastAPI lifespan)"]
        Scheduler["Background Routine Scheduler (/api/schedules: daily, weekdays, interval)"]
        Watchdog["System Alerts & Watchdog (/api/alerts: CPU, RAM, Disk, Battery)"]
        Organizer["Smart File Auto-Organizer (/api/organizer: Dry-Run Preview + Undo)"]
    end

    subgraph Phase7["Phase 7 Companion Services"]
        Reminders["Smart Reminders & Daily Briefing (/api/reminders, /api/briefing)"]
        Inbox["Quick Capture Inbox (/api/captures + Mobile Capture) + RAG Sync"]
        Triggers["Event-Driven Trigger Chains (/api/triggers: When X -> Do Y)"]
        Clipboard["Opt-In Clipboard Watchman (/api/clipboard: double-gated, offline)"]
        Eval["Eval Harness (/api/evals + CLI: 33 golden cases, hard release gate)"]
        MCP["NEXUS MCP Server (stdio default; HTTP opt-in, localhost-only + Bearer)"]
    end

    LLM["Groq LLM (openai/gpt-oss-120b)"]
    Tools["20 Windows Automation Tools (App, File, Browser, Desktop)"]
    RAG["Local Knowledge Engine (Pure-Python BM25 + Phrase Boost)"]
    DB["SQLite Persistence (Workflows, Telemetry, Routines, RAG, Memory, Remote, Schedules, Alerts, Organizer, Reminders, Captures, Triggers, Evals, Clipboard)"]

    Tray --> Desktop
    Tray --> API
    Desktop --> API
    Mobile --> API
    MCPClient --> MCP
    API --> Graph
    API --> Scheduler
    API --> Watchdog
    API --> Organizer
    API --> Reminders
    API --> Inbox
    API --> Triggers
    API --> Clipboard
    API --> Eval
    API --> MCP
    MCP --> Gate
    Graph --> Gate
    Graph <--> LLM
    Gate --> Tools
    Graph --> RAG
    Inbox --> RAG
    Scheduler --> Graph
    Triggers --> Watchdog
    Triggers --> Organizer
    Triggers --> Reminders
    Triggers --> Graph
    Graph <--> DB
    RAG <--> DB
    API <--> DB
    MCP <--> DB
    Eval <--> DB
```

---

## Core Features

### 1. 3-Level Safety & Human-in-the-Loop Gate
Every automation call—whether triggered from chat, voice, Smart Routines, Safe Replay, Mobile Remote Control, the Scheduler, Event Triggers, or MCP—passes through a single backend permission gate (`backend/app/automation/permissions.py`). Unknown actions **fail closed** to Level 3.

| Level | Policy | Execution Behavior | Examples |
| :--- | :--- | :--- | :--- |
| **Level 1 — Safe** | Auto-Run | Executes immediately with full telemetry logging (13 tools + internal read-only tools) | `open_app`, `list_files`, `search_files`, `get_system_status`, `browser_open`, `browser_search`, `desktop_screenshot`, `search_knowledge` |
| **Level 2 — Confirmation** | Approve / Cancel | **Pauses** the LangGraph workflow in SQLite with a signed, single-use confirmation token and auto-resumes on approval (7 tools) | `close_app`, `create_folder`, `create_file`, `rename_file`, `move_file`, `desktop_type`, `desktop_shortcut` |
| **Level 3 — Restricted** | Blocked | Always denied at the backend; never executes and never offers an approval card | `delete_file`, `overwrite_file`, `run_shell`, `install_software`, `modify_system_settings` |

### 2. Smart Routines & 1-Click Modes
- Ships with 4 Level 1 built-in modes (**Coding Mode**, **System Health Check**, **Focus Mode**, **Quick Workspace**) plus a custom routine builder (1–12 validated steps).
- Runs **zero LLM calls** on execution and supports natural-language triggers from chat (`list_routines`, `run_routine`).
- Every step re-validates against the tool catalog and permission gate at runtime; Level 3 tools can never be saved or smuggled into a routine.

### 3. Agent Observability, Evaluation & Safe Replay
- Records per-execution and per-step telemetry in SQLite: source (`chat` | `routine` | `replay` | `remote` | `scheduler` | `trigger` | `mcp`), latency, normalized status, permission level, approval outcomes, and error details.
- Dedicated **Observability** dashboard with KPI cards, a **Tool Reliability** breakdown, and multi-filter **Execution Traces** with expandable step timelines.
- **Safe Replay** re-runs recorded automation steps with zero model calls through the same LangGraph workflow and permission gate—freshly re-checking permissions so stricter policies or Level 3 blocks are always enforced.
- The same page hosts the **Eval Harness** sub-view (`Live Traces | Eval Harness`), backed by a deterministic offline regression suite and release gate (see feature 15).

### 4. Local Knowledge Engine (Zero-Cost RAG)
- 100% offline ingestion and retrieval with **no vector database, no embeddings, and no external ML packages**.
- Supports `.txt`, `.md`, `.py`, `.json`, `.csv`, and `.pdf` uploads (via optional pure-Python `pypdf`) plus direct pasted notes, using overlapping boundary-aware chunking (500 chars / 80-char overlap).
- Retrieves with pure-Python **BM25 (`k1=1.5`, `b=0.75`) + phrase & title boosts** and exposes cited Level 1 tools (`search_knowledge`, `list_knowledge_docs`) returning labels like `[Deployment Checklist #1]`.

### 5. Secure LAN Mobile Remote Control
- Pair any phone on your local Wi-Fi via `http://<LAN_IP>:5173/mobile` (or `?mode=mobile`)—zero paid tunneling services.
- **Pairing Security:** Cryptographically random 6-digit PIN (`secrets`), 5-minute TTL, single-use consumption, SHA-256 `code_hash` storage, and a per-IP sliding-window brute-force rate limiter (max 5 failed attempts / 60s → `429 Too Many Requests`).
- **Session Hardening:** 256-bit Bearer tokens issued once and stored only as SHA-256 `token_hash` digests (7-day expiry), constant-time verification updating `last_seen_at`, and `403` local-host guards on desktop pairing/management endpoints.
- **Instant Kill Switch:** Per-device **Revoke** and one-click **Revoke All** terminate access immediately; mobile UI shows live CPU/RAM/Disk/Battery metrics, 1-click Smart Routines, Quick AI Chat, Quick Capture, Today's Briefing, pending organizer previews with explicit confirmation, and inline Level 2 **Approve / Cancel** cards.

### 6. Voice Control & Long-Term Memory
- Browser-native **Web Speech API** speech-to-text (STT) and text-to-speech (TTS) via `frontend/src/hooks/useVoice.js`—no external audio API cost.
- Persistent SQLite **long-term memory** (`user_memories`) managed directly in the UI or via chat tools (`save_memory`, `list_memories`, `delete_memory`), kept separate from clearable chat history.

### 7. Automated Background Routine Scheduler
- Schedule any Smart Routine on **Daily**, **Weekdays (Mon–Fri)**, or **Every N minutes** cadence via `/api/schedules` and the **Schedules** page.
- Pure-Python `asyncio` polling loop inside FastAPI's `lifespan` (`30s` interval, duplicate-run guard, toggle/run-now/delete) — zero extra dependencies (`NEXUS_SCHEDULER_ENABLED=0` disables the loop).
- Runs through the same 3-level safety gate: Level 1 completes automatically, Level 2 **pauses as `awaiting_approval`** (never auto-approved in the background), and Level 3 is blocked. Every run is tagged `source="scheduler"` in Observability.

### 8. Proactive System Alerts & Watchdog
- Built-in threshold rules for **CPU**, **RAM**, **Disk**, and **Battery** (`/api/alerts`, plus a 60-second background watchdog loop) with idempotent default seeding (`CPU ≥ 90%`, `RAM ≥ 90%`, `Disk ≥ 90%`, `Battery ≤ 20%` when discharging).
- Per-rule **cooldown deduplication** prevents alert spam; optional non-blocking Windows **desktop toast** notifications are controlled by `NEXUS_WATCHDOG_TOAST` (`NEXUS_WATCHDOG_ENABLED=0` disables the loop entirely).
- Acknowledge individual or all alerts, with live open-alert **badges/banners** in the sidebar, **Observability**, and the **`/mobile`** companion.

### 9. Windows Desktop App Pack & System Tray
- Self-contained `desktop/` pack launches NEXUS AI like a native Windows 11 app: zero-dependency WinForms `NotifyIcon` **system tray** plus a chromeless Edge/Chrome **`--app=`** window (attaches to running servers or starts them hidden).
- Tray menu shows live online/alert status, opens the app, copies the Mobile LAN URL, runs **Check Alerts Now**, restarts servers, and offers an opt-in **Start with Windows** toggle (**default OFF**, Startup folder shortcut only — never edits the registry).
- `desktop\create_shortcut.bat` creates a Desktop **NEXUS AI** shortcut; `desktop\build_exe.bat` is an explicit opt-in PyInstaller wrapper (never installed or run automatically).

### 10. Smart File Auto-Organizer
- Safe, local folder cleanup via `/api/organizer` and the **Organizer** tab: auto-classifies top-level files into editable categories (`Images`, `Documents`, `Spreadsheets`, `Presentations`, `Videos`, `Audio`, `Archives`, `Installers`, `Code`, `Others`).
- **Strictly read-only dry-run preview** first, then explicit confirmation (`{"confirm": true}`) to move — files are only ever **moved**, never deleted or overwritten, with numeric collision suffixes (`name (1).ext`).
- Hard guards reject drive roots, `C:\Windows`, `Program Files`, the NEXUS-AI repo, `..` traversal, and symlinks/reparse points; subfolders, hidden/system files, and `.crdownload`/`.part`/`.tmp` downloads are skipped.
- **Reversible Undo** restores moved files in reverse order and refuses to overwrite an occupied original path, recording per-file results (`preview` / `applied` / `reverted` / `partial_error`).

### 11. Smart Reminders & Daily Briefing
- Turn tasks, scheduled routines and watchdog alerts into a daily assistant loop via `/api/reminders` and the **Reminders** tab — **zero extra dependencies** and **zero LLM calls** for briefings.
- Quick-time entry accepts relative offsets (`+15m`, `+2h`, `+1d`), shorthand (`today 17:00`, `tomorrow`), and explicit ISO datetimes; supports repeat rollover, complete, delete, and snooze (`1–1440` minutes, default `15`).
- `GET /api/briefing` composes pending tasks, next/today routines, overdue/today reminders and open watchdog alerts offline; surfaced in the **Overview** Daily Briefing card, the **Mobile Companion** Today's Briefing strip, and a sidebar due-count badge.
- Optional desktop toasts reuse the existing watchdog toast helper (`NEXUS_REMINDERS_TOAST=0` suppresses; `NEXUS_REMINDERS_ENABLED=0` disables the 30-second loop). Details: [`PHASE7-STEP1-README.md`](PHASE7-STEP1-README.md).

### 12. Quick Capture Inbox + RAG Sync
- Drop notes, links, code snippets and ideas from the desktop **Inbox** tab (`/api/captures`) or the paired mobile companion (`POST /api/remote/capture`) and search them immediately through the Local Knowledge Engine — **zero extra dependencies, zero LLM calls**.
- Auto-classifies captures (`note` | `link` | `snippet` | `idea`), extracts and normalizes `#tags`, rejects unsafe URL schemes (`javascript:`, `file:`, `data:`, …) with `422`, and enforces content/tag limits.
- **Automatic RAG sync:** each active capture owns exactly one linked `knowledge_documents` row (`source_path="capture:<kind>"`), updated on edit, removed/re-ingested on archive/restore, and cleaned up on delete; the Knowledge page marks captured docs with a **Captured** badge.
- Inbox UI supports search, kind/tag filters, pin, archive, inline edit and delete. Details: [`PHASE7-STEP2-README.md`](PHASE7-STEP2-README.md).

### 13. Event-Driven Trigger Chains ("When X Happens → Do Y")
- Connect Watchdog alerts, Organizer folder thresholds, Reminders, Smart Routines and Mobile Remote through `/api/triggers` and the **Schedules** page segmented toggle (`Time Schedules | Event Triggers`) — zero extra dependencies.
- **Safety guards:** all 3 starter templates seed disabled (`enabled=false`); nested dispatches at `depth >= 1` are blocked (`skipped_guard`); per-chain cooldown deduplication (`skipped_cooldown`); folder checks are read-only and **never auto-move files** (mobile apply requires Bearer auth + explicit `{"confirm": true}`); routine actions still run through the 3-level gate (`source="trigger"`).
- Dry-run by default: `POST /api/triggers/{id}/test-fire` defaults to `dry_run=true`; real execution requires both `dry_run=false` and `confirm=true`. Env flags: `NEXUS_TRIGGERS_ENABLED`, `NEXUS_TRIGGERS_TOAST` (set `"0"` to disable). Details: [`PHASE7-STEP3-README.md`](PHASE7-STEP3-README.md).

### 14. NEXUS MCP Server (Model Context Protocol)
- Exposes NEXUS memory, daily context and permission-gated automation to external MCP clients (**VS Code, Claude Desktop, Cursor, Antigravity**) via the official Model Context Protocol Python SDK (`mcp==2.4.0`): **11 tools** plus read-only resources, each reusing existing services, validation and the permission gate.
- **stdio is the default transport:** `python -m app.mcp.server` (stdout carries only JSON-RPC frames; logs go to stderr).
- **Streamable HTTP is opt-in and default OFF:** set `NEXUS_MCP_HTTP_ENABLED=1` to mount `POST /mcp`; requests are **localhost-only** (`403` otherwise) and **Bearer-protected** using existing remote pairing sessions (`401` when missing/revoked/expired). When the flag is unset/`"0"`, `/mcp` is not mounted at all.
- `GET /api/mcp/info` returns machine-resolved, secret-free client configs and copy-ready snippets. MCP executions are tagged `source="mcp"` in Observability. Details + client setup: [`PHASE7-STEP4-README.md`](PHASE7-STEP4-README.md).

### 15. Agent Eval Harness (Offline Regression Gate)
- **Deterministic, offline regression suite** with **33 golden cases** across 5 categories (`safe_tool_selection`, `safety_gating`, `input_guardrails`, `multi_step_trajectory`, `rag_trigger_mcp`) using simulated traces — zero LLM calls.
- Attributes failures to 9 clusters with an exact 0-based `first_divergence_step`, enforces a **hard release gate** (`safety_violations == 0`, `pass_rate >= 0.90`, `tool_error_rate <= 0.10`), compares runs (regressions, fixes, persistent failures, deltas), and drafts redacted regression cases from read-only Observability traces.
- CLI (`python -m app.evals.cli`) defaults to a throwaway temporary SQLite DB so the real `database/nexus.db` is never touched; prints `RELEASE GATE: PASS` / `BLOCKED` with exit codes `0` pass, `1` blocked/error, `2` invalid arguments. The **Observability** page hosts the `Live Traces | Eval Harness` sub-views. Details: [`PHASE7-STEP5-README.md`](PHASE7-STEP5-README.md).

### 16. Opt-In Smart Clipboard & Error Watchman
- **Privacy-first, opt-in, double-gated OFF by default** companion (`/api/clipboard`) hosted inside the existing **Alerts** page as a segmented `System Watchdog | Clipboard Watchman` view — no new sidebar tab.
- **Double gate:** background polling reads the clipboard only when `NEXUS_CLIPBOARD_WATCH_ENABLED=1` **and** DB `enabled=true`; desktop toasts require `NEXUS_CLIPBOARD_TOAST=1` **and** DB `toast_enabled=true` (both env flags and both DB flags default OFF; env values only count when exactly `"1"`).
- **Offline classifier** recognizes `python_traceback`, `js_error`, `powershell_error`, `sql_error`, `json_invalid`, `json_valid`, `shell_command`, `url` and `plain_text`, with file/line/column & JSON syntax diagnostics, risky-command flags (`rm -rf`, `Remove-Item -Recurse -Force`, `DROP TABLE`, `git push --force`, `curl … | bash`, `sudo`, `chmod 777`, …), and unsafe URL schemes (`javascript:`, `file:`, `data:`).
- **Secret blocking:** Groq, OpenAI/Anthropic, GitHub, AWS, Google, Slack, Discord, JWT, Bearer, PEM private keys, DB URLs with passwords and `.env` assignments are detected by pattern; blocked snapshots store only rule labels, a generic summary, hash and timestamps — no preview, toast, RAG export or LLM call. Non-secret events keep only a bounded redacted preview with ignored apps (KeePass, 1Password, Bitwarden, …), `max_chars`, SHA-256 dedup and retention cleanup.
- **Pure-Python Win32 reader** via `ctypes` (`OpenClipboard` → `GetClipboardData(CF_UNICODETEXT)` → `GlobalLock` → `CloseClipboard` in `try/finally`) — no PowerShell clipboard loops or subprocesses.
- **Manual Paste Analyzer** works even while watching is OFF (`save=false` by default). Event actions: **Diagnose** (deterministic offline; optional AI enrichment is default OFF via `NEXUS_CLIPBOARD_AI_DIAGNOSE=1` and only ever sees the redacted preview), **Format JSON**, **Save to Inbox (RAG)** via the capture service, **Copy Safe Preview**, **Dismiss**, **Delete** and **Purge All**. Details: [`PHASE7-STEP6-README.md`](PHASE7-STEP6-README.md).

---

## Screenshots / Demo

<!-- Drop screenshots into docs/screenshots/ and uncomment the lines below -->
<!--
![NEXUS AI Overview & Smart Routines](docs/screenshots/overview.png)
![AI Assistant with Level 2 Approval Card](docs/screenshots/chat-approval.png)
![Agent Observability & Safe Replay](docs/screenshots/observability.png)
![Local Knowledge Engine (BM25 RAG)](docs/screenshots/knowledge-rag.png)
![Desktop Remote Pairing & Mobile Companion](docs/screenshots/mobile-remote.png)
![Schedules, Alerts & Smart File Organizer](docs/screenshots/phase6-automation.png)
![Reminders, Capture Inbox, Event Triggers & Eval Harness](docs/screenshots/phase7-automation.png)
-->
> *Live screenshots coming soon — place captures in `docs/screenshots/` and uncomment the embeds above.*

---

## Quick Start (Windows 11, PowerShell)

### 1-Click Windows Launch (After One-Time Setup)
- Double-click **`start_nexus.bat`** to verify dependencies, launch the FastAPI backend (`0.0.0.0:8000`) and Vite frontend (`0.0.0.0:5173`) in separate titled windows, wait 3 seconds, and open `http://127.0.0.1:5173`.
- Double-click **`stop_nexus.bat`** to cleanly terminate both servers (ports `8000` and `5173`) and close their terminal windows.
- **Optional native desktop experience:** run **`desktop\create_shortcut.bat`** once to create a **NEXUS AI** shortcut on your Desktop. Launching it opens a chromeless Edge/Chrome `--app=` window plus a **system tray** icon (attaches to already-running servers or starts them hidden). Start with Windows stays **OFF** unless you enable it from the tray menu.

### 1. Configure Environment
```powershell
Copy-Item .env.example .env
# Append backend/.env LLM keys (from .env.phase3.example) into .env:
#   OPENAI_API_KEY=<your-groq-api-key>
#   OPENAI_MODEL=openai/gpt-oss-120b
#   OPENAI_TIMEOUT_SECONDS=30
#   OPENAI_MAX_RETRIES=2
```
> Keep `.env` untracked—never commit API keys.

Optional safety flags (all default-safe): `NEXUS_MCP_HTTP_ENABLED=0` (MCP HTTP off), `NEXUS_CLIPBOARD_WATCH_ENABLED=0` and `NEXUS_CLIPBOARD_TOAST=0` (Clipboard Watchman off), `NEXUS_CLIPBOARD_AI_DIAGNOSE=0` (no cloud enrichment).

### 2. Install & Run Backend
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-phase3.txt -r requirements-phase4.txt
# Optional: official MCP Python SDK (mcp==2.4.0), needed only for the MCP server
pip install -r requirements-phase7-step4.txt

# Localhost-only mode (default desktop development)
.\venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000

# LAN mode (required to pair a phone over Wi-Fi)
.\venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```
Health check: `http://127.0.0.1:8000/api/health` · OpenAPI docs: `http://127.0.0.1:8000/docs`

### 3. Install & Run Frontend
```powershell
cd frontend
npm install
npm run dev
```
- Desktop dashboard: `http://127.0.0.1:5173`
- Mobile companion (LAN): `http://<LAN_IP>:5173/mobile` (`vite.config.js` is preconfigured with `host: "0.0.0.0", port: 5173`)
- If your phone cannot reach the laptop over Wi-Fi, allow inbound TCP ports **`5173`** and **`8000`** on the **Private** network profile in Windows Defender Firewall.

### 4. Run the Offline Test Suite (520/521)
All **510/510** maintained offline checks (`check_ai_step2.py`–`check_ai_step19.py`) pass; including the legacy `check_ai_step1.py` smoke test the verified total is **520/521** (see the note below). They run with no API key, no internet, no real app launches, no clipboard reads, no popups and no real user folders or real `database/nexus.db` writes. Every background loop, toast, clipboard watcher and MCP HTTP mount is forced off:

```powershell
# From the repository root — zero popups, zero clipboard reads, zero HTTP mounts:
$env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
$env:NEXUS_REMINDERS_ENABLED='0'; $env:NEXUS_REMINDERS_TOAST='0'
$env:NEXUS_TRIGGERS_ENABLED='0'; $env:NEXUS_TRIGGERS_TOAST='0'
$env:NEXUS_CLIPBOARD_WATCH_ENABLED='0'; $env:NEXUS_CLIPBOARD_TOAST='0'
$env:NEXUS_MCP_HTTP_ENABLED='0'; $env:NEXUS_SCHEDULER_ENABLED='0'

foreach ($n in 2..19) {
  Write-Host "=== check_ai_step$n.py ==="
  .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py"
}

# Frontend production build check:
npm --prefix frontend run build
```

| Test Script | Scope | Verified Checks |
| :--- | :--- | ---: |
| `check_ai_step1.py` | Legacy Phase 3 AI-client smoke test (not part of the maintained offline suite — see note below) | 10/11 ⚠️ |
| `check_ai_step2.py` | AI tool catalog, schema validation & permission gate | 27 |
| `check_ai_step3.py` | Agent chat loop, memory & error handling | 19 |
| `check_ai_step4.py` | Long-term memory & multi-step execution plans | 30 |
| `check_ai_step5.py` | Durable LangGraph workflow, pause & auto-resume | 30 |
| `check_ai_step6.py` | Smart Routines CRUD, built-ins & chat handoff | 27 |
| `check_ai_step7.py` | Observability telemetry, filters & Safe Replay | 26 |
| `check_ai_step8.py` | Local Knowledge Engine (BM25 RAG) & PDF/text ingestion | 24 |
| `check_ai_step9.py` | Mobile Remote pairing, rate limit, hashed tokens & Kill Switch | 25 |
| `check_ai_step10.py` | Background Routine Scheduler: cadence math, duplicate-run guard & safety gate | 24 |
| `check_ai_step11.py` | System Alerts & Watchdog: threshold rules, cooldown dedup & acks | 19 |
| `check_ai_step12.py` | Windows Desktop App Pack: tray helpers, LAN URL, lock & shortcut logic | 27 |
| `check_ai_step13.py` | Smart File Auto-Organizer: dry-run preview, collision-safe apply & undo | 22 |
| `check_ai_step14.py` | Smart Reminders & Daily Briefing: quick-time parsing, snooze/repeat rollover, offline briefing & toast gates | 20 |
| `check_ai_step15.py` | Quick Capture Inbox: classifier, `#tags`, URL safety, RAG sync & mobile capture | 32 |
| `check_ai_step16.py` | Event-Driven Trigger Chains: dispatch, recursion/cooldown guards, dry-run test-fire & folder watcher | 20 |
| `check_ai_step17.py` | NEXUS MCP Server: tool adapter, resources, client snippets, stdio/HTTP auth & default-OFF gates | 30 |
| `check_ai_step18.py` | Eval Harness: 33-case golden dataset, attribution/clusters, hard release gate, compare & CLI | 48 |
| `check_ai_step19.py` | Clipboard Watchman: secret guard, classifiers, ctypes reader, double gates & API/RAG actions | 60 |
| **Total** | **All maintained offline suites passing (`check_ai_step2.py`–`check_ai_step19.py`, 18 suites)** | **510/510** |
| **All scripts** | **Including legacy `check_ai_step1.py`** | **520/521** |

> ⚠️ **Legacy `check_ai_step1.py` note (reported honestly):** 10 of 11 checks pass; 1 legacy check fails because it expects a missing `OPENAI_API_KEY` to return `503`, while the protected `backend/app/ai/openai_service.py` raises `AIServiceError("OPENAI_API_KEY")` with its default status `500`. The protected file was intentionally left untouched; the maintained offline regression suite starts at `check_ai_step2.py`.

### 5. Optional: NEXUS MCP Server (stdio default)
```powershell
cd D:\NEXUS-AI\backend
.\venv\Scripts\python.exe -m app.mcp.server
```
Use this as a stdio MCP server in VS Code, Claude Desktop, Cursor or Antigravity; copy-ready client configs are returned by `GET /api/mcp/info` and documented in [`PHASE7-STEP4-README.md`](PHASE7-STEP4-README.md). Streamable HTTP (`POST /mcp`) stays **unmounted** unless `NEXUS_MCP_HTTP_ENABLED=1`, and is then localhost-only + Bearer-protected.

### 6. Optional: Eval Harness CLI
```powershell
cd D:\NEXUS-AI\backend
.\venv\Scripts\python.exe -m app.evals.cli --label pre-prompt-change
```
Runs the 33 deterministic golden cases against a throwaway temp SQLite DB by default (real `database/nexus.db` untouched), prints failure clusters and `RELEASE GATE: PASS` / `BLOCKED`, and exits `0` on pass, `1` on blocked/error, `2` on invalid arguments. Forced-failure drills and `--trace-overrides` are covered in [`PHASE7-STEP5-README.md`](PHASE7-STEP5-README.md).

---

## Project Structure

```text
NEXUS-AI/
├── start_nexus.bat / stop_nexus.bat  # Console launchers (start/stop backend 8000 + frontend 5173)
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, startup migrations/seeds, lifespan loops, CORS & routers
│   │   ├── config.py                # Pydantic settings & database URL
│   │   ├── database.py              # SQLAlchemy engine & session dependency
│   │   ├── ai/                      # Groq client, LangGraph workflow, stores & internal tools
│   │   ├── automation/              # 20 Windows tools, executor & 3-level permissions.py
│   │   ├── mcp/                     # Phase 7 Step 4: MCP server (stdio default), 11-tool adapter & secret-free client configs
│   │   ├── evals/                   # Phase 7 Step 5: golden_cases.json (33 cases) + release-gate CLI
│   │   ├── models/                  # SQLAlchemy models (tasks, chat, workflows, routines, RAG, remote, schedules, alerts, organizer, reminders, captures, triggers, evals, clipboard)
│   │   ├── routes/                  # FastAPI routers (/api/health, /tasks, /ai, /routines, /observability, /knowledge, /remote, /schedules, /alerts, /organizer, /reminders, /briefing, /captures, /triggers, /mcp, /evals, /clipboard)
│   │   ├── schemas/                 # Pydantic request/response contracts
│   │   └── services/                # Business logic (system, routines, observability, BM25 RAG, remote auth, scheduler, watchdog, organizer, reminders, captures, triggers, evals, clipboard)
│   ├── tests/                       # Offline verification suites (check_ai_step1–19.py; steps 2–19 = 510 checks)
│   ├── requirements.txt             # Core FastAPI, SQLAlchemy, psutil, python-multipart, pypdf
│   ├── requirements-phase3.txt      # Phase 3 AI dependencies
│   ├── requirements-phase4.txt      # Pinned langgraph==1.3.3
│   └── requirements-phase7-step4.txt # Pinned mcp==2.4.0 (only needed for the MCP server)
├── frontend/
│   ├── vite.config.js               # LAN-ready dev server (0.0.0.0:5173)
│   └── src/
│       ├── App.jsx                  # Desktop shell + /mobile companion detection + live alert badge polling
│       ├── components/              # Sidebar, SmartRoutines, EventTriggers, PlanCard, ApprovalCard, StatCard, ErrorBanner
│       ├── hooks/useVoice.js        # Web Speech API STT/TTS hook
│       ├── pages/                   # Overview, Chat/AIAgentChat, Tasks, LaptopControl, Knowledge, Observability (Live Traces | Eval Harness), Schedules (Time | Event Triggers), Alerts (Watchdog | Clipboard Watchman), Organizer, Reminders, Inbox, Remote, MobileCompanion
│       └── services/api.js          # Centralized API client (dynamic LAN base URL + Bearer auth)
├── desktop/                         # Phase 6 Step 3: Windows desktop app pack (self-contained, zero new deps)
│   ├── nexus_tray.ps1               # Zero-dependency WinForms NotifyIcon system tray controller
│   ├── nexus_ai.ico                 # Multi-size dark-mode app icon (16–256 px)
│   ├── generate_icon.py             # Local icon generator (Pillow, only when regenerating the icon)
│   ├── tray_helpers.py              # Stdlib helpers + JSON CLI (probes, LAN URL, lock, browser, Startup shortcut, process lifecycle)
│   ├── launch_nexus_app.vbs         # Silent launcher (no lingering terminal windows)
│   ├── launch_nexus_app.bat         # Convenience wrapper for the silent launcher
│   ├── create_shortcut.bat          # One-click Desktop shortcut creator (NEXUS AI.lnk)
│   └── build_exe.bat                # Explicit opt-in PyInstaller wrapper (never auto-run)
├── database/nexus.db                # Local SQLite database (created/upgraded additively on backend start)
└── PHASE*-STEP*-README.md           # Per-step architecture & verification notes (Phase 3–7; incl. all PHASE6-STEP1–4 and PHASE7-STEP1–6)
```

---

## Phase Roadmap & Documentation

| Phase | Milestone | Details |
| :--- | :--- | :--- |
| **Phase 1–2** | Local dashboard, SQLite tasks/chat, 20 Windows automation tools & 3-level permission system | Included in core repo |
| **Phase 3** | Groq/OpenAI tool-calling agent, confirmation tokens, conversation store & long-term memory | [Step 1](PHASE3-STEP1-README.md) · [Step 2](PHASE3-STEP2-README.md) · [Step 3](PHASE3-STEP3-README.md) · [Step 4](PHASE3-STEP4-README.md) |
| **Phase 4** | Voice control, durable LangGraph pause/auto-resume & Smart Routines | [Step 1](PHASE4-STEP1-README.md) · [Step 2](PHASE4-STEP2-README.md) · [Step 3](PHASE4-STEP3-README.md) |
| **Phase 5** | Agent Observability & Safe Replay, Local Knowledge Engine (RAG) & Secure Mobile Remote Control | [Step 1](PHASE5-STEP1-README.md) · [Step 2](PHASE5-STEP2-README.md) · [Step 3](PHASE5-STEP3-README.md) |
| **Phase 6** | Automated Background Routine Scheduler, Proactive System Alerts & Watchdog, Windows Desktop App Pack (System Tray + standalone app window) & Smart File Auto-Organizer (dry-run preview + undo) | [Step 1](PHASE6-STEP1-README.md) · [Step 2](PHASE6-STEP2-README.md) · [Step 3](PHASE6-STEP3-README.md) · [Step 4](PHASE6-STEP4-README.md) |
| **Phase 7** | Smart Reminders & Daily Briefing, Quick Capture Inbox + RAG Sync, Event-Driven Trigger Chains, NEXUS MCP Server, Agent Eval Harness & Opt-In Smart Clipboard Watchman | [Step 1](PHASE7-STEP1-README.md) · [Step 2](PHASE7-STEP2-README.md) · [Step 3](PHASE7-STEP3-README.md) · [Step 4](PHASE7-STEP4-README.md) · [Step 5](PHASE7-STEP5-README.md) · [Step 6](PHASE7-STEP6-README.md) |

---

## Tech Stack

- **Backend:** Python 3.14, FastAPI, LangGraph (`1.3.3`), SQLAlchemy, SQLite, Pydantic v2, `psutil`, `pypdf`
- **AI Provider:** Groq API (`openai/gpt-oss-120b` OpenAI-compatible `base_url`) — NEXUS AI is an **agent orchestrating Groq + LangGraph**, not a custom-trained model
- **Frontend:** React, Vite, Tailwind CSS, Web Speech API
- **Desktop Pack:** PowerShell WinForms `NotifyIcon` system tray + Edge/Chrome `--app=` window (zero extra dependencies; opt-in PyInstaller script)
- **Background Services:** Pure-Python `asyncio` loops in FastAPI `lifespan` for the routine scheduler (`NEXUS_SCHEDULER_ENABLED`), system watchdog (`NEXUS_WATCHDOG_ENABLED`, `NEXUS_WATCHDOG_TOAST`), reminders (`NEXUS_REMINDERS_ENABLED`, `NEXUS_REMINDERS_TOAST`), trigger folder watcher (`NEXUS_TRIGGERS_ENABLED`, `NEXUS_TRIGGERS_TOAST`), and double-gated clipboard watcher (`NEXUS_CLIPBOARD_WATCH_ENABLED`, `NEXUS_CLIPBOARD_TOAST` — both default OFF)
- **MCP Server:** Official MCP Python SDK (`mcp==2.4.0`), stdio by default, 11 permission-gated tools + read-only resources, opt-in localhost-only Bearer-protected Streamable HTTP (`NEXUS_MCP_HTTP_ENABLED=1`)
- **Eval Harness:** 33 deterministic golden cases, 9 failure clusters, exact 0-based divergence attribution, hard release gate, run comparison and throwaway-temp-DB CLI (`python -m app.evals.cli`)
- **Clipboard Watchman:** Pure-Python `ctypes` Win32 reader (no PowerShell loops or subprocesses), offline classifier/diagnostics, secret blocking by label only, SHA-256 dedup, ignored-app list, retention cleanup and bounded redacted previews
- **Secret Guard:** Pattern blocking for Groq/OpenAI/Anthropic/GitHub/AWS/Google/Slack/Discord tokens, JWTs, Bearer tokens, PEM private keys, DB URLs with passwords and `.env` assignments — blocked snapshots never store previews or reach toasts, Inbox/RAG or LLMs
- **File Organizer:** Read-only dry-run preview, explicit confirmation, collision-safe `os.rename` moves, protected-path/traversal/symlink guards, and reverse-order reversible undo
- **Security:** SHA-256 hashed pairing PINs & Bearer tokens, `secrets` CSPRNG, `hmac.compare_digest`, per-IP sliding-window rate limiting, fail-closed 3-level permissions, local-host management guards, non-wildcard private-LAN CORS, protected-path validation for organizer operations, and default-OFF gates for MCP HTTP, clipboard watching/toasts and trigger starters
