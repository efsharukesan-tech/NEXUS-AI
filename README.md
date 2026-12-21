# NEXUS AI

A local-first, security-hardened personal AI operating assistant for Windows 11 — powered by **LangGraph**, **FastAPI**, **React**, and **Groq** (`openai/gpt-oss-120b`).  
Automate desktop apps, schedule routines in the background, watch system health, organize folders safely with dry-run + undo, query personal documents offline, trace and replay every agent execution, and control your laptop from your phone over LAN — or launch it like a native desktop app with a system tray icon.

[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.6-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.3.3-1C3C3C?style=flat-square)](https://langchain-ai.github.io/langgraph/)
[![React + Vite](https://img.shields.io/badge/React_%2B_Vite-5.4-61DAFB?style=flat-square&logo=react&logoColor=0d1117)](https://vitejs.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3-38BDF8?style=flat-square&logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Local--First-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Offline Tests](https://img.shields.io/badge/Offline_Tests-300%2F300_Passing-2EA44F?style=flat-square)](#run-the-offline-test-suite-300300)

---

## Architecture

```mermaid
flowchart TD
    Tray["Windows Desktop App Pack (desktop/: WinForms System Tray + --app= Window)"]
    Desktop["Desktop Web UI (React + Vite + Voice STT/TTS)"]
    Mobile["Mobile Companion (/mobile over LAN + Bearer Auth)"]

    API["FastAPI Backend (/api/*, CORS, Rate Limiter, Local-Host Guard)"]

    subgraph Core["Agent Execution Core"]
        Graph["LangGraph Stateful Workflow (Durable Pause & Auto-Resume)"]
        Gate["3-Level Permission & Safety Gate (Fail-Closed)"]
    end

    subgraph Phase6["Phase 6 Automation Services (asyncio in FastAPI lifespan)"]
        Scheduler["Background Routine Scheduler (/api/schedules: daily, weekdays, interval)"]
        Watchdog["System Alerts & Watchdog (/api/alerts: CPU, RAM, Disk, Battery)"]
        Organizer["Smart File Auto-Organizer (/api/organizer: Dry-Run Preview + Undo)"]
    end

    LLM["Groq LLM (openai/gpt-oss-120b)"]
    Tools["20 Windows Automation Tools (App, File, Browser, Desktop)"]
    RAG["Local Knowledge Engine (Pure-Python BM25 + Phrase Boost)"]
    DB["SQLite Persistence (Workflows, Telemetry, Routines, RAG, Memory, Remote, Schedules, Alerts, Organizer)"]

    Tray --> Desktop
    Tray --> API
    Desktop --> API
    Mobile --> API
    API --> Graph
    API --> Scheduler
    API --> Watchdog
    API --> Organizer
    Graph --> Gate
    Graph <--> LLM
    Gate --> Tools
    Graph --> RAG
    Scheduler --> Graph
    Graph <--> DB
    RAG <--> DB
    Scheduler <--> DB
    Watchdog <--> DB
    Organizer <--> DB
    API <--> DB
```

---

## Core Features

### 1. 3-Level Safety & Human-in-the-Loop Gate
Every automation call—whether triggered from chat, voice, Smart Routines, Safe Replay, or Mobile Remote Control—passes through a single backend permission gate (`backend/app/automation/permissions.py`). Unknown actions **fail closed** to Level 3.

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
- Records per-execution and per-step telemetry in SQLite: source (`chat` | `routine` | `replay` | `remote` | `scheduler`), latency, normalized status, permission level, approval outcomes, and error details.
- Dedicated **Observability** dashboard with KPI cards, a **Tool Reliability** breakdown, and multi-filter **Execution Traces** with expandable step timelines.
- **Safe Replay** re-runs recorded automation steps with zero model calls through the same LangGraph workflow and permission gate—freshly re-checking permissions so stricter policies or Level 3 blocks are always enforced.

### 4. Local Knowledge Engine (Zero-Cost RAG)
- 100% offline ingestion and retrieval with **no vector database, no embeddings, and no external ML packages**.
- Supports `.txt`, `.md`, `.py`, `.json`, `.csv`, and `.pdf` uploads (via optional pure-Python `pypdf`) plus direct pasted notes, using overlapping boundary-aware chunking (500 chars / 80-char overlap).
- Retrieves with pure-Python **BM25 (`k1=1.5`, `b=0.75`) + phrase & title boosts** and exposes cited Level 1 tools (`search_knowledge`, `list_knowledge_docs`) returning labels like `[Deployment Checklist #1]`.

### 5. Secure LAN Mobile Remote Control
- Pair any phone on your local Wi-Fi via `http://<LAN_IP>:5173/mobile` (or `?mode=mobile`)—zero paid tunneling services.
- **Pairing Security:** Cryptographically random 6-digit PIN (`secrets`), 5-minute TTL, single-use consumption, SHA-256 `code_hash` storage, and a per-IP sliding-window brute-force rate limiter (max 5 failed attempts / 60s → `429 Too Many Requests`).
- **Session Hardening:** 256-bit Bearer tokens issued once and stored only as SHA-256 `token_hash` digests (7-day expiry), constant-time verification updating `last_seen_at`, and `403` local-host guards on desktop pairing/management endpoints.
- **Instant Kill Switch:** Per-device **Revoke** and one-click **Revoke All** terminate access immediately; mobile UI shows live CPU/RAM/Disk/Battery metrics, 1-click Smart Routines, Quick AI Chat, and inline Level 2 **Approve / Cancel** cards.

### 6. Voice Control & Long-Term Memory
- Browser-native **Web Speech API** speech-to-text (STT) and text-to-speech (TTS) via `frontend/src/hooks/useVoice.js`—no external audio API cost.
- Persistent SQLite **long-term memory** (`user_memories`) managed directly in the UI or via chat tools (`save_memory`, `list_memories`, `delete_memory`), kept separate from clearable chat history.

### 7. Automated Background Routine Scheduler
- Schedule any Smart Routine on **Daily**, **Weekdays (Mon–Fri)**, or **Every N minutes** cadence via `/api/schedules` and the **Schedules** tab.
- Pure-Python `asyncio` polling loop inside FastAPI's `lifespan` (`30s` interval, duplicate-run guard, toggle/run-now/delete) — zero extra dependencies.
- Runs through the same 3-level safety gate: Level 1 completes automatically, Level 2 **pauses as `awaiting_approval`** (never auto-approved in the background), and Level 3 is blocked. Every run is tagged `source="scheduler"` in Observability.

### 8. Proactive System Alerts & Watchdog
- Built-in threshold rules for **CPU**, **RAM**, **Disk**, and **Battery** (`/api/alerts`, plus a 60-second background watchdog loop) with idempotent default seeding (`CPU ≥ 90%`, `RAM ≥ 90%`, `Disk ≥ 90%`, `Battery ≤ 20%` when discharging).
- Per-rule **cooldown deduplication** prevents alert spam; optional non-blocking Windows **desktop toast** notifications are controlled by `NEXUS_WATCHDOG_TOAST` (`NEXUS_WATCHDOG_ENABLED` disables the loop entirely).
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

### 2. Install & Run Backend
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-phase3.txt -r requirements-phase4.txt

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

### 4. Run the Offline Test Suite (300/300)
All tests run completely offline using in-memory/temp SQLite databases, temp directories, and mocked LLM HTTP transports (no API key, no internet, no real app launches, and no real user folders touched).

```powershell
# From the repository root (suppress optional watchdog toast popups during tests):
$env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
foreach ($n in 2..13) {
  Write-Host "=== check_ai_step$n.py ==="
  .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py"
}

# Frontend production build check:
npm --prefix frontend run build
```

| Test Script | Scope | Checks |
| :--- | :--- | ---: |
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
| **Total** | **All offline test suites passing** | **300** |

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
│   │   ├── models/                  # SQLAlchemy models (tasks, chat, workflows, routines, RAG, remote, schedules, alerts, organizer)
│   │   ├── routes/                  # FastAPI routers (/api/health, /tasks, /ai, /routines, /observability, /knowledge, /remote, /schedules, /alerts, /organizer)
│   │   ├── schemas/                 # Pydantic request/response contracts
│   │   └── services/                # Business logic (system, routines, observability, BM25 RAG, remote auth, scheduler, watchdog, organizer)
│   ├── tests/                       # Offline verification suites (check_ai_step1–13.py; steps 2–13 = 300 checks)
│   ├── requirements.txt             # Core FastAPI, SQLAlchemy, psutil, python-multipart, pypdf
│   ├── requirements-phase3.txt      # Phase 3 AI dependencies
│   └── requirements-phase4.txt      # Pinned langgraph==1.3.3
├── frontend/
│   ├── vite.config.js               # LAN-ready dev server (0.0.0.0:5173)
│   └── src/
│       ├── App.jsx                  # Desktop shell + /mobile companion detection + live alert badge polling
│       ├── components/              # Sidebar (with alert badge), SmartRoutines, PlanCard, ApprovalCard, StatCard, ErrorBanner
│       ├── hooks/useVoice.js        # Web Speech API STT/TTS hook
│       ├── pages/                   # Overview, Chat/AIAgentChat, Tasks, LaptopControl, Knowledge, Observability, Schedules, Alerts, Organizer, Remote, MobileCompanion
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
└── PHASE*-STEP*-README.md           # Per-step architecture & verification notes (incl. PHASE6-STEP1-README.md … PHASE6-STEP4-README.md)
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

---

## Tech Stack

- **Backend:** Python 3.14, FastAPI, LangGraph (`1.3.3`), SQLAlchemy, SQLite, Pydantic v2, `psutil`, `pypdf`
- **AI Provider:** Groq API (`openai/gpt-oss-120b` OpenAI-compatible `base_url`)
- **Frontend:** React, Vite, Tailwind CSS, Web Speech API
- **Desktop Pack:** PowerShell WinForms `NotifyIcon` system tray + Edge/Chrome `--app=` window (zero extra dependencies; opt-in PyInstaller script)
- **Background Services:** Pure-Python `asyncio` loops in FastAPI `lifespan` for the routine scheduler (`NEXUS_SCHEDULER_ENABLED`), system watchdog (`NEXUS_WATCHDOG_ENABLED`, `NEXUS_WATCHDOG_TOAST`), and alert evaluation with cooldown dedup
- **File Organizer:** Read-only dry-run preview, explicit confirmation, collision-safe `os.rename` moves, protected-path/traversal/symlink guards, and reverse-order reversible undo
- **Security:** SHA-256 hashed pairing PINs & Bearer tokens, `secrets` CSPRNG, `hmac.compare_digest`, per-IP sliding-window rate limiting, fail-closed 3-level permissions, local-host management guards, non-wildcard private-LAN CORS, protected-path validation for organizer operations
