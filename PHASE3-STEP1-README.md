# Phase 3 – Step 1: OpenAI integration only

All files here are NEW. Nothing existing is overwritten. Unzip and copy into your NEXUS-AI folder
(Windows will not ask to replace anything; if it does, STOP and tell me which file).

## 1. Install (backend terminal, venv active)
    cd NEXUS-AI\backend
    .\venv\Scripts\Activate.ps1
    pip install -r requirements-phase3.txt
If your OLD requirements.txt fails on Python 3.14 (wheel errors), do not edit anything, just run:
    pip install --upgrade fastapi uvicorn sqlalchemy pydantic pydantic-settings psutil

## 2. Add settings to your existing .env  (open ..\.env, paste the lines from .env.phase3.example)
Put your own key after OPENAI_API_KEY= and a current model name after OPENAI_MODEL=.

## 3. Register the route: edit backend\app\main.py, add these TWO lines
Next to your other imports:   from app.routes import ai_routes
Next to your other include_router lines:   app.include_router(ai_routes.router)

## 4. Test A – offline (no key needed)
    python tests\check_ai_step1.py
Expected: every line says PASS and the last line says ALL PASSED.

## 5. Test B – real OpenAI
    uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
Open http://127.0.0.1:8000/docs → GET /api/ai/status (expect configured: true, key never shown)
→ POST /api/ai/test with {"prompt":"Say hello in Tanglish"} (expect a reply).
Existing /api/health, /api/tasks, /api/chat must still work.
