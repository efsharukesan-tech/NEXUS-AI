# NEXUS AI

A local-first, security-hardened personal AI operating assistant for Windows 11 — powered by **LangGraph**, **FastAPI**, **React**, and **Groq** (`openai/gpt-oss-120b`).  
Automate desktop apps, query personal documents offline, trace and replay every agent execution, and control your laptop safely from your phone over LAN.

[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.6-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.3.3-1C3C3C?style=flat-square)](https://langchain-ai.github.io/langgraph/)
[![React + Vite](https://img.shields.io/badge/React_%2B_Vite-5.4-61DAFB?style=flat-square&logo=react&logoColor=0d1117)](https://vitejs.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3-38BDF8?style=flat-square&logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Local--First-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Offline Tests](https://img.shields.io/badge/Offline_Tests-208%2F208_Passing-2EA44F?style=flat-square)](#run-the-offline-test-suite-208208)

---

## Architecture

```mermaid
flowchart TD
    Desktop["Desktop Web UI (React + Vite + Voice STT/TTS)"]
    Mobile["Mobile Companion (/mobile over LAN + Bearer Auth)"]

    API["FastAPI Backend (/api/*, CORS, Rate Limiter, Local-Host Guard)"]

    subgraph Core["Agent Execution Core"]
        Graph["LangGraph Stateful Workflow (Durable Pause & Auto-Resume)"]
        Gate["3-Level Permission & Safety Gate (Fail-Closed)"]
    end

    LLM["Groq LLM (openai/gpt-oss-120b)"]
    Tools["20 Windows Automation Tools (App, File, Browser, Desktop)"]
    RAG["Local Knowledge Engine (Pure-Python BM25 + Phrase Boost)"]
    DB["SQLite Persistence (Workflows, Telemetry, Routines, RAG, Memory, Remote Sessions)"]

    Desktop --> API
    Mobile --> API
    API --> Graph
    Graph --> Gate
    Graph <--> LLM
    Gate --> Tools
    Graph --> RAG
    Graph <--> DB
    RAG <--> DB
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
- Records per-execution and per-step telemetry in SQLite: source (`chat` | `routine` | `replay` | `remote`), latency, normalized status, permission level, approval outcomes, and error details.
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

---

## Screenshots / Demo

<!-- Drop screenshots into docs/screenshots/ and uncomment the lines below -->
<!--
![NEXUS AI Overview & Smart Routines](docs/screenshots/overview.png)
![AI Assistant with Level 2 Approval Card](docs/screenshots/chat-approval.png)
![Agent Observability & Safe Replay](docs/screenshots/observability.png)
![Local Knowledge Engine (BM25 RAG)](docs/screenshots/knowledge-rag.png)
![Desktop Remote Pairing & Mobile Companion](docs/screenshots/mobile-remote.png)
-->

> *Live screenshots coming soon — place captures in `docs/screenshots/` and uncomment the embeds above.*

---

## Quick Start (Windows 11, PowerShell)

### 1-Click Windows Launch (After One-Time Setup)
- Double-click **`start_nexus.bat`** to verify dependencies, launch the FastAPI backend (`0.0.0.0:8000`) and Vite frontend (`0.0.0.0:5173`) in separate titled windows, wait 3 seconds, and open `http://127.0.0.1:5173`.
- Double-click **`stop_nexus.bat`** to cleanly terminate both servers (ports `8000` and `5173`) and close their terminal windows.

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

### 4. Run the Offline Test Suite (208/208)
All tests run completely offline using in-memory/temp SQLite databases and mocked LLM HTTP transports (no API key, no internet, no real app launches).

```powershell
# From the repository root:
foreach ($n in 2..9) {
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
| **Total** | **All offline test suites passing** | **208** |

---

## Project Structure

```text
NEXUS-AI/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, startup migrations, CORS & routers
│   │   ├── config.py                # Pydantic settings & database URL
│   │   ├── database.py              # SQLAlchemy engine & session dependency
│   │   ├── ai/                      # Groq client, LangGraph workflow, stores & internal tools
│   │   ├── automation/              # 20 Windows tools, executor & 3-level permissions.py
│   │   ├── models/                  # SQLAlchemy models (tasks, chat, workflows, routines, RAG, remote)
│   │   ├── routes/                  # FastAPI routers (/api/health, /tasks, /ai, /routines, /observability, /knowledge, /remote)
│   │   ├── schemas/                 # Pydantic request/response contracts
│   │   └── services/                # Business logic (system, routines, observability, BM25 RAG, remote auth)
│   ├── tests/                       # Offline verification suites (check_ai_step1–9.py)
│   ├── requirements.txt             # Core FastAPI, SQLAlchemy, psutil, python-multipart, pypdf
│   ├── requirements-phase3.txt      # Phase 3 AI dependencies
│   └── requirements-phase4.txt      # Pinned langgraph==1.3.3
├── frontend/
│   ├── vite.config.js               # LAN-ready dev server (0.0.0.0:5173)
│   └── src/
│       ├── App.jsx                  # Desktop shell + /mobile companion detection
│       ├── components/              # Sidebar, SmartRoutines, PlanCard, ApprovalCard, StatCard
│       ├── hooks/useVoice.js        # Web Speech API STT/TTS hook
│       ├── pages/                   # Overview, AIAgentChat, Tasks, LaptopControl, Knowledge, Observability, Remote, MobileCompanion
│       └── services/api.js          # Centralized API client (dynamic LAN base URL + Bearer auth)
└── PHASE*-STEP*-README.md           # Detailed per-step architecture & verification notes
```

---

## Phase Roadmap & Documentation

| Phase | Milestone | Details |
| :--- | :--- | :--- |
| **Phase 1–2** | Local dashboard, SQLite tasks/chat, 20 Windows automation tools & 3-level permission system | Included in core repo |
| **Phase 3** | Groq/OpenAI tool-calling agent, confirmation tokens, conversation store & long-term memory | [Step 1](PHASE3-STEP1-README.md) · [Step 2](PHASE3-STEP2-README.md) · [Step 3](PHASE3-STEP3-README.md) · [Step 4](PHASE3-STEP4-README.md) |
| **Phase 4** | Voice control, durable LangGraph pause/auto-resume & Smart Routines | [Step 1](PHASE4-STEP1-README.md) · [Step 2](PHASE4-STEP2-README.md) · [Step 3](PHASE4-STEP3-README.md) |
| **Phase 5** | Agent Observability & Safe Replay, Local Knowledge Engine (RAG) & Secure Mobile Remote Control | [Step 1](PHASE5-STEP1-README.md) · [Step 2](PHASE5-STEP2-README.md) · [Step 3](PHASE5-STEP3-README.md) |

---

## Tech Stack

- **Backend:** Python 3.14, FastAPI, LangGraph (`1.3.3`), SQLAlchemy, SQLite, Pydantic v2, `psutil`, `pypdf`
- **AI Provider:** Groq API (`openai/gpt-oss-120b` OpenAI-compatible `base_url`)
- **Frontend:** React, Vite, Tailwind CSS, Web Speech API
- **Security:** SHA-256 hashed pairing PINs & Bearer tokens, `secrets` CSPRNG, `hmac.compare_digest`, per-IP sliding-window rate limiting, fail-closed 3-level permissions, local-host management guards, non-wildcard private-LAN CORS
