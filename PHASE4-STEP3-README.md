# Phase 4 – Step 3: Smart Routines / 1-click modes

Your everyday workflows, one click away. A routine is an ordered list of real NEXUS tools that
runs as a single unit. Four built-ins ship with the app, you can build your own on the Overview
page, and the AI can list and start routines from chat. Every step still goes through the normal
permission gate: Level 1 runs at once, Level 2 pauses for approval, Level 3 is never allowed.

NEW files
- backend/app/models/routine.py            routines table (name, name_key, steps_json, is_builtin)
- backend/app/schemas/routine.py           request/response shapes, icon and category choices
- backend/app/services/routine_service.py  built-ins, seeding, validation, snapshots, execution views
- backend/app/routes/routines.py           CRUD, builder catalog, run and execution endpoints
- backend/app/ai/routine_tools.py          AI tools list_routines / run_routine + chat handoff
- backend/tests/check_ai_step6.py          offline test, Scenarios A-D, 27 checks
- frontend/src/components/SmartRoutines.jsx  the whole Overview section (cards, builder, run panel)
- frontend/src/components/PlanCard.jsx     shared execution plan renderer (chat + routines)
- frontend/src/components/ApprovalCard.jsx shared approval card (chat + routines)

UPDATED files (back up first)
- backend/app/models/agent_workflow.py     nullable routine_id / routine_name columns
- backend/app/models/__init__.py           registers the routines table
- backend/app/ai/workflow_graph.py         routine mode: pre-seeded plan, no LLM after completion
- backend/app/ai/workflow_state.py         routine fields, plan rows for routine runs
- backend/app/ai/workflow_store.py         saves/reads routine runs in the existing workflow store
- backend/app/ai/agent_service.py          start_routine(), routine tools, prompt guidance
- backend/app/main.py                      routine schema + built-in seeding at startup; CORS PUT
- frontend/src/pages/Overview.jsx          mounts <SmartRoutines /> under the stat cards
- frontend/src/pages/AIAgentChat.jsx       imports the shared cards; markup unchanged
- frontend/src/services/api.js             routine API calls

NOT touched: openai_service.py (Groq URL, model name, API key), permissions.py, executor.py,
tool_schemas.py, tool names/arguments, memory, voice, plans, LangGraph pause/resume, the existing
/api/ai/agent/confirm contract, and every other existing endpoint or page.

## 1. Nothing to install
No new dependencies. Routines use the SQLite database and the LangGraph workflow that Phase 4
Step 2 already installed. Python 3.14 on Windows 11 is what this was tested on.

## 2. Run the offline tests (no internet, no Groq key, no real app launch)
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe tests\check_ai_step2.py
    .\venv\Scripts\python.exe tests\check_ai_step3.py
    .\venv\Scripts\python.exe tests\check_ai_step4.py
    .\venv\Scripts\python.exe tests\check_ai_step5.py
    .\venv\Scripts\python.exe tests\check_ai_step6.py

step2-step5 must stay at 27 + 19 + 30 + 30 = 106 checks, and step6 adds 27:
    A  routines table, startup migration and built-in seeding
    B  routine CRUD API and validation
    C  execution: Level 1 / Level 2 approval / Level 3 block / cancel / restart
    D  AI tools list_routines / run_routine and the chat -> routine approval handoff
Each prints PASS/FAIL lines and ends with ALL PASSED, exit code 0.

Frontend build check:
    cd NEXUS-AI\frontend
    npm run build

Start the app as usual:
    cd NEXUS-AI\backend ; .\venv\Scripts\python.exe -m uvicorn app.main:app --reload
    cd NEXUS-AI\frontend ; npm run dev

## 3. Try it for real
1. Open Overview. Under the stat cards you see Smart Routines with the subtitle
   "Your everyday workflows, one click away." and four built-in cards:
   Coding Mode, System Health Check, Focus Mode, Quick Workspace.
2. Run Coding Mode (all Level 1). VS Code and Chrome open, the status is checked, and the
   plan ticks step by step: completed / completed / completed. No approval is asked.
3. Build a routine with a Level 2 tool (for example close_app). The card shows
   "Needs approval". Run it: the step waits with an inline approval card. Approve -> the step
   runs and the routine finishes. Cancel -> the routine stops and remaining steps are skipped.
4. New routine: pick name, description, icon, category and 1-12 steps. The tool list is the real
   NEXUS catalog; the app field offers only approved app keys (calculator, chrome, edge, explorer,
   notepad, settings, vscode), never paths. Restricted tools are not in the list at all.
5. Names must be unique regardless of case ("Coding mode" is rejected with 409), 2-60 characters.
   Built-in cards have no Edit or Delete. Custom cards delete with an inline Yes / No.
6. Start a routine with an approval step, then restart the backend while the card is waiting.
   The approval still works: the run is a normal workflow checkpoint, not memory.
7. In chat: "what routines do I have" -> list_routines. "run Focus Mode" -> run_routine.
   A Level 2 step raises its own approval card in the chat, and approving resumes the routine
   from the paused step. The chat itself does not make a second model call.
8. Clear chat does not cancel a dashboard run (it lives in the "routines" conversation). A
   routine started from chat belongs to that chat and is cancelled with it, like any run.
9. While a routine is active its Run buttons are disabled; the run panel shows "Step N of M"
   and the current status (running / waiting_for_approval / completed / blocked / cancelled /
   failed). Completed runs can be dismissed and the newest active run is restored after refresh.

## What is guaranteed
- Permissions are still decided only by backend code (permissions.py via executor.py). The model
  never sees or sets a permission level, and a routine cannot add one.
- Level 3 can never be stored in a routine: the builder hides it, and the backend rejects it on
  create, update, list and run. Every step is re-validated immediately before execution, so an
  edited database row cannot smuggle one in.
- Only real registered tools with real argument schemas are accepted (registry + ToolCatalog).
  Unknown tools, wrong argument types and unapproved app names fail with a clear message.
- A run uses the same workflow graph, approval signature, one-time claim and /api/ai/agent/confirm
  as the agent. There is no second executor and no second permission system.
- Routine runs make zero model calls; the plan is built from the stored steps, so a routine works
  offline and costs nothing.
- Built-ins use only Level 1 tools, so one click can never stall on an approval.
- Limits: 1-12 steps per routine, name 2-60 characters, description up to 300, step label up to 80.
- Deleting a routine never touches its past runs (workflow history is kept for audit).

## Database
One new table is created automatically on new and existing databases:
    routines (id, name, name_key unique, description, icon, category, steps_json,
              is_builtin, created_at, updated_at)
and `agent_workflows` gains two nullable columns:
    routine_id, routine_name
Nothing is dropped and existing rows are untouched. Built-ins are inserted only when the routines
table is empty, so restarting never duplicates them and never overwrites your routines.

## API
    GET    /api/routines                      list (built-ins first, then customs)
    POST   /api/routines                      create (201)
    GET    /api/routines/{id}                 one routine
    PUT    /api/routines/{id}                 update a custom routine (built-ins: 403)
    DELETE /api/routines/{id}                 delete a custom routine (built-ins: 403)
    POST   /api/routines/{id}/run             start a run, returns the execution view
    GET    /api/routines/tools                builder catalog (real tools, never Level 3)
    GET    /api/routines/executions?limit=N   recent runs, newest first
    GET    /api/routines/executions/{id}      one run with step statuses and pending action

Errors are plain-string `detail` with 400/403/404/409/422 as appropriate.

## Rollback
    cd NEXUS-AI
    git checkout -- backend/app/models/agent_workflow.py backend/app/models/__init__.py ^
                  backend/app/ai/workflow_graph.py backend/app/ai/workflow_state.py ^
                  backend/app/ai/workflow_store.py backend/app/ai/agent_service.py ^
                  backend/app/main.py frontend/src/pages/Overview.jsx ^
                  frontend/src/pages/AIAgentChat.jsx frontend/src/services/api.js
    Remove-Item backend/app/models/routine.py, backend/app/schemas/routine.py, ^
                backend/app/services/routine_service.py, backend/app/routes/routines.py, ^
                backend/app/ai/routine_tools.py, backend/tests/check_ai_step6.py, ^
                frontend/src/components/SmartRoutines.jsx, frontend/src/components/PlanCard.jsx, ^
                frontend/src/components/ApprovalCard.jsx
The routines table and the two workflow columns are harmless if left behind, or drop them manually.
