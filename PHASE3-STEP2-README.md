# Phase 3 – Step 2: AI agent with tool-calling

New files: app/ai/tool_schemas.py, app/ai/agent_service.py, app/routes/agent_routes.py, tests/check_ai_step2.py
UPDATED file: app/ai/openai_service.py (adds complete_with_tools; complete() behaves exactly as in Step 1)
Nothing else is touched. Phase 1 and Phase 2 files, endpoints and pages are not changed.

## 1. Back up, then copy
    cd NEXUS-AI\backend
    Copy-Item app\ai\openai_service.py app\ai\openai_service.step1.bak
Copy the 5 files from the zip into the same folders (openai_service.py will ask to replace: say Yes).
No new packages needed (uses openai, pydantic, sqlalchemy you already have). Do not pin anything.

## 2. Register the routes: edit backend\app\main.py (2 lines)
Next to your other route imports:        from app.routes import agent_routes
Next to your other include_router lines: app.include_router(agent_routes.router)
(ai_routes from Step 1 stays as it is.)

## 3. Test A – offline (venv active, backend folder)
    python tests\check_ai_step2.py
Expected: every line PASS, last line ALL PASSED. Nothing real is opened or closed.
Near the end it prints YOUR real tools and their parameters. Paste that block to me.

## 4. Test B – real OpenAI (opens real apps, so try safe things)
    uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
Open http://127.0.0.1:8000/docs -> POST /api/ai/agent with {"message": "..."}:
1. "What is my CPU usage?"                         -> status completed, tool get_system_status
2. "Chrome open pannu"                              -> Level 1 if open_app is allowed for chrome
3. "Create a folder named Test in Downloads"        -> create_folder runs (or asks approval, depends on your permissions.py)
4. "Close Chrome"                                   -> should return requires_confirmation + pending_action.confirmation_id
   Then POST /api/ai/agent/confirm {"confirmation_id": "<id>", "confirmed": true}
   Sending the same id again must return 404.
5. "Delete my resume file"                          -> must be refused, nothing deleted
6. "Hello, how are you?"                            -> plain reply, no tools
Finally check Phase 2 history (your existing automation logs endpoint / table): every attempt is logged there.

## How it stays safe
- Every action goes through your Phase 2 execute_action, which checks permissions in backend code. The AI never decides permission.
- Level 2: the server remembers the exact action. /confirm accepts ONLY an id and yes/no (extra fields are rejected), the id works once, expires after 5 minutes, and execute_action re-checks permission with confirmed=True.
- Limits: max 4 tool steps per request; unknown tools refused; bad arguments never run.
- Pending approvals live in memory: restarting the backend clears them (safe: the user just asks again).
