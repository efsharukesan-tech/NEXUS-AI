# Phase 4 – Step 2: Stateful multi-step workflow with auto-resume (backend)

The bug this fixes: a request like "open Chrome, close Notepad, check CPU" ran step 1, paused for
approval at Notepad, and then **stopped forever**. The rest of the plan was thrown away, and
approving only ever ran that one action.

Now the whole run is checkpointed in SQLite. Approving resumes the original plan and continues to the
end (pausing again at each Level 2 action), and it works after a backend restart.

NEW files
- backend/app/ai/workflow_graph.py       LangGraph state machine (model -> permission -> execute)
- backend/app/ai/workflow_state.py       state shape, plan builder, approval signature
- backend/app/ai/workflow_store.py       durable checkpoints + one-time approval claim + receipts
- backend/app/models/agent_workflow.py   agent_workflows / agent_workflow_steps tables
- backend/tests/check_ai_step5.py        offline test, Scenarios A-F
- backend/requirements-phase4.txt        langgraph==1.3.3

UPDATED files (back up first)
- backend/app/ai/agent_service.py        run()/confirm() now drive the workflow
- backend/app/routes/agent_routes.py     confirm can pause again; history keeps the saved plan
- backend/app/ai/conversation_store.py   stores a plan snapshot per message
- backend/app/models/agent_message.py    new nullable plan_json column
- backend/app/models/__init__.py         registers the new tables
- backend/app/main.py                    upgrades an old database at startup
- frontend/src/pages/AIAgentChat.jsx     icons for the new "pending" / "skipped" steps
- backend/tests/check_ai_step3.py        one assertion: approval survives restart (was: expires)
- backend/tests/check_ai_step4.py        one assertion: same

NOT touched: openai_service.py (Groq URL, model name, API key handling), permissions.py,
executor.py, tool_schemas.py, tool names/arguments, memory limits, voice, api.js.

## 1. Install (once)
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe -m pip install -r requirements-phase4.txt

## 2. Run the offline tests (no internet, no Groq key, no real files)
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe tests\check_ai_step2.py
    .\venv\Scripts\python.exe tests\check_ai_step3.py
    .\venv\Scripts\python.exe tests\check_ai_step4.py
    .\venv\Scripts\python.exe tests\check_ai_step5.py
Each prints PASS lines and ends with ALL PASSED, exit code 0. Start the app as usual:
    uvicorn app.main:app --reload

## 3. Try it for real
1. "open chrome, close notepad, check my CPU usage"
   -> Chrome opens, then one approval card for Notepad, and the plan shows:
      completed / waiting_confirmation / pending.
2. Approve -> Notepad closes, CPU is checked **without asking you again**, plan is all completed.
   Before this step you had to ask a second time.
3. "open chrome, close notepad, move report.pdf from Downloads to Documents"
   -> approve Notepad, then approve the move: two pauses, one run, nothing repeated.
4. Cancel at the first card -> that step is cancelled, the independent CPU step still runs,
   and the plan marks it cancelled. Late dependents of the cancelled app/file are skipped.
5. Restart the backend (Ctrl+C, start again) while a card is waiting -> the card still works.
6. Approve twice (or reuse an old card) -> 404, nothing runs twice. Wait > 5 minutes -> 410.
7. "open chrome, delete C:\Windows\System32\drivers\etc\hosts" -> Level 3 is blocked, never executed,
   and the remaining step is shown as skipped.

## What is guaranteed
- Permissions are still decided only by backend code (permissions.py via executor.py). The LLM
  never sees or sets a permission level.
- An approval is bound to one exact workflow, step, action and argument set (SHA-256 signature),
  is single-use, and is claimed with a conditional UPDATE (no double execution).
- A step writes a receipt before it runs, so a crash cannot make it run twice on recovery.
- Level 1 steps still run immediately with no extra LLM call; Level 3 is still refused with no LLM call.
- Limits: 4 model calls per segment (unchanged), 12 per whole request, 180 s of active work per segment.
  Waiting for your approval does not consume the time limit.

## Database
Two new tables are created automatically, and `agent_messages` gains one nullable column:
    agent_workflows (execution_id PK, status, state_json, pending_confirmation_id, approval_expires_at)
    agent_workflow_steps (execution_id, step_index unique, action, signature, status)
Nothing is dropped and existing rows/messages are untouched.

## Rollback
    git checkout -- backend/app/ai/agent_service.py backend/app/routes/agent_routes.py ^
                  backend/app/ai/conversation_store.py backend/app/models/agent_message.py ^
                  backend/app/models/__init__.py backend/app/main.py ^
                  backend/tests/check_ai_step3.py backend/tests/check_ai_step4.py ^
                  frontend/src/pages/AIAgentChat.jsx
Delete the new files. The extra tables/column are harmless if left behind, or delete them manually.
