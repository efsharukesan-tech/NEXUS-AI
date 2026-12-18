# Phase 5 – Step 2: Local Knowledge Engine (RAG)

Index your own notes and files locally and let NEXUS AI answer from them with citations.
Everything is zero-cost and offline: documents and overlapping chunks live in two new SQLite
tables, retrieval is pure-Python BM25 with a phrase boost, and the AI gets two Level 1
read-only tools (`search_knowledge`, `list_knowledge_docs`). The new Knowledge tab lets you
upload or drop files, paste notes, delete indexed documents, and test retrieval live with
matched chunks, scores and citation labels like `[Deployment Checklist #1]`. No embeddings,
no vector database, no paid API and no heavy ML packages.

NEW files
- backend/app/models/knowledge.py             KnowledgeDocument + KnowledgeChunk tables
- backend/app/services/knowledge_service.py   schema migration, text/PDF extraction, overlapping chunker, BM25 + phrase retrieval
- backend/app/schemas/knowledge.py            API request/response shapes
- backend/app/routes/knowledge.py             /api/knowledge endpoints (text, multipart upload, list, delete, search)
- backend/app/ai/knowledge_tools.py           search_knowledge + list_knowledge_docs internal Level 1 tools
- backend/tests/check_ai_step8.py             offline test, Scenarios A-D, 24 checks
- frontend/src/pages/Knowledge.jsx            the Knowledge tab (upload, Add Note, document list, live Search Tester)

UPDATED files (back up first)
- backend/app/models/__init__.py              registers the two knowledge models
- backend/app/main.py                         registers the knowledge router + startup schema migration
- backend/app/ai/agent_service.py             knowledge tools offered as internal Level 1 tools + prompt guidance
- backend/app/ai/workflow_graph.py            dispatches knowledge tools like memory/routine tools
- backend/app/services/observability_service.py  knowledge tools added to the internal-tool replay exclusion
- backend/requirements.txt                    adds python-multipart + pypdf
- frontend/src/App.jsx                        mounts <Knowledge /> on the new tab
- frontend/src/components/Sidebar.jsx         "Knowledge" nav item
- frontend/src/services/api.js                knowledge API calls + FormData-safe requests

NOT touched: openai_service.py (Groq URL, model name, API key), permissions.py, executor.py,
tool_schemas.py, the 20 real automation tools, memory, voice, Smart Routines, Observability
calculations/replay, plans, LangGraph pause/resume, the existing /api/ai/agent/confirm
contract, and every other existing endpoint or page.

## 1. Two small pure-Python dependencies
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe -m pip install python-multipart pypdf
- `python-multipart` is required by FastAPI for multipart file uploads.
- `pypdf` is optional PDF text extraction. If it is missing, `.pdf` uploads return a clear
  422 message ("PDF support is not installed…") and every other file type still works.
Both are pure-Python and lightweight; no PyTorch, sentence-transformers or ChromaDB.
Python 3.14 on Windows 11 is what this was tested on.

## 2. Run the offline tests (no internet, no Groq key, no real app launch)
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe tests\check_ai_step2.py
    .\venv\Scripts\python.exe tests\check_ai_step3.py
    .\venv\Scripts\python.exe tests\check_ai_step4.py
    .\venv\Scripts\python.exe tests\check_ai_step5.py
    .\venv\Scripts\python.exe tests\check_ai_step6.py
    .\venv\Scripts\python.exe tests\check_ai_step7.py
    .\venv\Scripts\python.exe tests\check_ai_step8.py

step2-step7 must stay at 27 + 19 + 30 + 30 + 27 + 26 = 159 checks, and step8 adds 24
(183 total). Step 8 uses an in-memory SQLite database and a fake HTTP transport:
    A  non-destructive migration, overlapping chunker, text/file/PDF ingestion, cascade delete
    B  pure-Python BM25 + phrase-boost ranking, empty/no-match/invalid queries
    C  /api/knowledge/* HTTP endpoints, multipart upload, validation and delete
    D  Level 1 agent tools, chat tool calls, observability telemetry and replay exclusion
Each prints PASS/FAIL lines and ends with ALL PASSED, exit code 0.

Frontend build check:
    cd NEXUS-AI\frontend
    npm run build

Start the app as usual:
    cd NEXUS-AI\backend ; .\venv\Scripts\python.exe -m uvicorn app.main:app --reload
    cd NEXUS-AI\frontend ; npm run dev

## 3. Try it for real
1. Open the Knowledge tab in the sidebar.
2. Drag a `.txt`, `.md`, `.pdf`, `.py`, `.json` or `.csv` file onto the Upload card (or click to
   browse) and press Upload & Index. An optional title overrides the file name.
3. Or use Add Note: enter a title + text and press Save & Index.
4. The Indexed Documents list shows each document's title, type badge, chunk count, character
   count, source and time. Delete asks inline "Delete?" and removes the document with all chunks.
5. Type in the Search Tester. Results update automatically with the matched chunk, citation
   badge `[Title #chunk]`, chunk index, score and a relative score bar.
6. Ask the AI Assistant about your files ("what does my handbook say about deployment?"). The
   model calls `search_knowledge` (or `list_knowledge_docs`) and answers with citation labels.
7. Knowledge tool calls show up in Observability like memory/routine tools; they are Level 1
   and Safe Replay never re-runs internal tools.

## What is guaranteed
- Zero-cost and local: SQLite + pure-Python BM25 (`k1=1.5`, `b=0.75`) with a phrase boost and
  a small title boost. No embedding model, vector DB or network call.
- Chunks are at most 500 characters with up to 80 characters of overlap, preferring
  paragraph/sentence/word boundaries; oversized units are hard-split safely.
- `search_knowledge` and `list_knowledge_docs` are internal Level 1 (read-only) tools: they
  never touch the laptop, never need approval, never enter the Phase 2 executor, and are
  excluded from Safe Replay. They are recorded by the Phase 5 Step 1 telemetry.
- The 20 real automation tools and `TOOL_REGISTRY` stay unchanged; knowledge tools live in
  their own `KNOWLEDGE_REGISTRY` next to `MEMORY_REGISTRY` / `ROUTINE_REGISTRY`.
- Uploads are validated: extension allow-list, 2 MB max, empty/binary/damaged/encrypted PDFs
  rejected with 422 plain-string `detail`. Titles/text/queries are length- and blank-checked.
- Search citations are `[Document Title #chunk_index]` (1-based chunk index).
- The migration is create-if-missing only and idempotent. It never drops or rewrites existing
  tables, rows, pending approvals or routine/workflow data.

## Database
Two new tables created at startup on new and existing databases:
    knowledge_documents  id, title, source_path, file_type, chunk_count, char_count,
                         created_at, updated_at
    knowledge_chunks     id, document_id (FK -> knowledge_documents.id ON DELETE CASCADE),
                         chunk_index, content, token_count, metadata_json
Delete removes the document's chunks and the document in one transaction. Text uploads use
`file_type='txt'` and `source_path='note'` (or the supplied source path); file uploads keep
the sanitized filename and lower-case extension.

## API
    GET  /api/knowledge/documents
         newest-first list of indexed documents (with chunk_count, char_count, timestamps)
    POST /api/knowledge/ingest/text
         JSON {title, text, source_path?}; returns 201 with the stored document
    POST /api/knowledge/ingest/upload
         multipart form-data: file (required), title (optional); returns 201 with the document
    DELETE /api/knowledge/documents/{doc_id}
         204 and cascades chunks; 404 for an unknown id
    POST /api/knowledge/search
         JSON {query, top_k?} (top_k default 4, 1..10); returns
         {query, top_k, count, results:[{document_id, title, source_path, file_type,
          chunk_index, content, token_count, score, citation}]}
         No matches -> 200 with empty results. Blank/missing/symbol-only queries -> 422.

Validation and extraction errors are plain-string `detail` with 422; unknown documents are 404.

## Agent tools
    search_knowledge(query: str, top_k: int = 4)
        returns {query, results:[{citation, score, content}]} with a short summary message
    list_knowledge_docs()
        returns indexed documents with id, title, file_type, chunk_count, source_path
Both are registered in `KNOWLEDGE_REGISTRY`, merged into `AgentService.internal` and dispatched
inside the existing internal-tool branch of `workflow_graph.execute`. Invalid input (e.g. a
blank query) returns a safe failed result to the model and is recorded as a failed step.

## Rollback
    cd NEXUS-AI
    git checkout -- backend/app/models/__init__.py backend/app/main.py ^
                  backend/app/ai/agent_service.py backend/app/ai/workflow_graph.py ^
                  backend/app/services/observability_service.py backend/requirements.txt ^
                  frontend/src/App.jsx frontend/src/components/Sidebar.jsx ^
                  frontend/src/services/api.js
    Remove-Item backend/app/models/knowledge.py, ^
                backend/app/services/knowledge_service.py, ^
                backend/app/schemas/knowledge.py, ^
                backend/app/routes/knowledge.py, ^
                backend/app/ai/knowledge_tools.py, ^
                backend/tests/check_ai_step8.py, ^
                frontend/src/pages/Knowledge.jsx
The two knowledge tables are harmless if left behind, or drop `knowledge_chunks` and
`knowledge_documents` manually. `python-multipart` and `pypdf` can stay installed or be
uninstalled; nothing else depends on them.
