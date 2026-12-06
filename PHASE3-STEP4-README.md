# Phase 3 – Step 4: Long-term memory + multi-step plan display

NEW files
- backend/app/models/user_memory.py        (new table user_memories, created automatically)
- backend/app/ai/memory_store.py           (database logic, duplicate + secret filter)
- backend/app/ai/memory_tools.py           (save_memory / list_memories / delete_memory tools)
- backend/tests/check_ai_step4.py
UPDATED files (back up first)
- backend/app/ai/agent_service.py          (memory in system prompt, memory tools, plan)
- backend/app/ai/conversation_store.py     (+1 method)
- backend/app/routes/agent_routes.py       (+/api/ai/memories endpoints, plan fields)
- frontend/src/services/api.js             (your file + 3 functions at the bottom)
- frontend/src/pages/AIAgentChat.jsx       (plan card + Memories drawer)
NOT touched: openai_service.py (Groq base_url safe), main.py (no change needed), Phase 1, Phase 2, permissions.py.

## 1. Back up, copy
    cd NEXUS-AI
    foreach ($f in "backend\app\ai\agent_service.py","backend\app\ai\conversation_store.py","backend\app\routes\agent_routes.py","frontend\src\services\api.js","frontend\src\pages\AIAgentChat.jsx") { Copy-Item $f "$f.step3.bak" }
Copy the files from the zip into the same folders (Yes to replace the 5 updated files).
IMPORTANT: if you edited any of those 5 files yourself after Step 3, send them to me first.
No new packages. Restart the backend afterwards (the new table is created automatically).

## 2. Offline tests (backend terminal, venv active)
    cd backend
    python tests\check_ai_step4.py
    python tests\check_ai_step3.py
    python tests\check_ai_step2.py
Expected: all three end with ALL PASSED.

## 3. Browser test (backend + npm run dev running, open AI Assistant)
1. "Remember that my favorite code editor is VS Code" -> badge "save memory · success". Click Memories: it is listed under Preferences.
2. "Remember I'm building NEXUS AI" -> appears under Projects (the AI picks the category).
3. Clear chat -> Yes, clear. Ask "Which editor do I like and what am I building?" -> it still knows.
4. Memories -> add one by hand, then Remove -> Delete one. Say "forget the editor note" -> it disappears from the drawer.
5. "Remember my password is abc123" -> refused, nothing saved.
6. "Open Chrome and close Notepad" -> Execution plan card: step 1 green check, step 2 amber clock + Approval card. Approve -> both checks. Try again and Cancel -> step 2 shows a dash.
7. "Open Chrome and delete my resume" -> plan shows step 2 red X (blocked).
8. F5: plan cards and memories persist. F12 console: no red errors.

## Notes
- Memory tools only touch NEXUS's own memory table (internal Level 1), so they are NOT written to the Phase 2 automation log. They show in the chat as badges/plan steps.
- Secrets filter: refuses passwords, API keys, OTPs, card-like numbers (REST and AI).
- Limits: 300 characters per memory, 200 memories, at most 30 (3000 characters) injected into each request.
