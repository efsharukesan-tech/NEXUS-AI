# NEXUS AI — Phase 1

Local dashboard: FastAPI + SQLite backend, React + Vite + Tailwind frontend.
Chat replies are mock for now (no API key needed).

## Install (Windows 11, PowerShell)
Install: Python 3.12 (tick "Add to PATH"), Node.js 20 LTS, VS Code.
Check: `python --version` and `node --version`

## Run backend (Terminal 1)
```powershell
cd NEXUS-AI\backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item ..\.env.example ..\.env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
If activation is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
Test: open http://127.0.0.1:8000/api/health  → {"status":"ok"}
API docs: http://127.0.0.1:8000/docs

## Run frontend (Terminal 2)
```powershell
cd NEXUS-AI\frontend
npm install
npm run dev
```
Open http://127.0.0.1:5173

## Structure
- backend/app/models: database tables. schemas: request/response validation. routes: URL endpoints. services: logic (mock chat now, OpenAI/LangGraph in Phase 3).
- frontend/src/services/api.js: the only place that talks to the backend.
- Backend listens on 127.0.0.1 only (local-only, CORS limited to the Vite URL).

## Phase 1 checklist
Backend starts · frontend starts · tasks add/complete/delete · chat saved after refresh · Overview numbers change · no red errors in terminal or browser console (F12).
