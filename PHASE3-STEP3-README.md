# Phase 3 – Step 3: Conversation memory + live AI Assistant page

NEW files
- backend/app/models/agent_message.py      (new table agent_messages; Phase 1 chat_messages is untouched)
- backend/app/ai/conversation_store.py
- backend/tests/check_ai_step3.py
- frontend/src/pages/AIAgentChat.jsx       (new page; your old pages/Chat.jsx is NOT touched)
UPDATED files (back up first)
- backend/app/ai/agent_service.py          (small change: run() accepts history; PendingStore gets has/discard)
- backend/app/routes/agent_routes.py       (adds conversation_id, saving, GET/DELETE /api/ai/agent/history)
- frontend/src/services/api.js             (your file + 4 new functions at the bottom; nothing removed)
NOT touched: openai_service.py (your Groq base_url stays), Phase 1, Phase 2.

## 1. Back up, then copy
    cd NEXUS-AI
    Copy-Item backend\app\ai\agent_service.py backend\app\ai\agent_service.step2.bak
    Copy-Item backend\app\routes\agent_routes.py backend\app\routes\agent_routes.step2.bak
    Copy-Item frontend\src\services\api.js frontend\src\services\api.step2.bak
Copy the files from the zip into the same folders (say Yes to replace the 3 updated files).
No new packages. main.py needs NO change (agent_routes is already registered).

## 2. Show the new page: edit frontend\src\App.jsx (ONE line)
Find:     import Chat from "./pages/Chat";
Replace:  import Chat from "./pages/AIAgentChat";
(If your App.jsx imports it differently, tell me what it looks like. To go back, restore the old line.)

## 3. Offline test (backend terminal, venv active)
    cd backend
    python tests\check_ai_step3.py
    python tests\check_ai_step2.py
Expected: both end with ALL PASSED.

## 4. Run and test in the browser
    # Terminal 1
    cd backend ; uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
    # Terminal 2
    cd frontend ; npm run dev
Open http://127.0.0.1:5173 -> AI Assistant, then:
1. "Check my CPU usage"     -> reply + green badge "get system status · success"
2. "Chrome open pannu"      -> badge for open app
3. "Now close it"           -> amber Approval card for chrome (context memory works). Click Approve -> result bubble. Chrome closes.
4. Ask "close notepad" again, click Cancel -> shows "Cancelled", nothing closes.
5. Press F5 -> whole conversation is still there, resolved cards show Approved / Cancelled.
6. Ask "close chrome", then stop and restart the backend, press F5 -> the card says "Expired. Ask NEXUS again."
7. "Delete my resume file" -> refused, nothing deleted.
8. Clear chat -> Yes, clear -> empty. Press F5 -> still empty.
9. Dashboard Overview, Daily Tasks and the old /api/chat still work.
10. F12 console: no red errors.
