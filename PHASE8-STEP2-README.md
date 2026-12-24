# Phase 8 – Step 2: Temporal Personal Memory Graph (Superseding Facts)

A **deterministic, offline, time-aware personal memory layer** for NEXUS AI. Facts are
normalized, secret-scanned, stored with explicit validity intervals, conflict-checked before
any write, and superseded atomically with an auditable `memory_edges` link. Historical queries
(`as_of`), timelines (`v1 → v2 → v3`) and soft retractions preserve every row.

Zero new dependencies. Zero LLM calls, popups, clipboard reads or real
`database/nexus.db` writes in tests.

NEW files
- `backend/app/models/memory_graph.py` — additive `MemoryFact` / `MemoryEdge` ORM models
- `backend/app/services/memory_graph_service.py` — schema, secret guard, conflict-safe writes, as-of/timeline/graph queries, deterministic regex extractor, capture preview/apply
- `backend/app/schemas/memory_graph.py` — Pydantic request/response contracts
- `backend/app/routes/memory.py` — `/api/memory/*` API
- `frontend/src/components/MemoryGraph.jsx` — Memory Graph sub-view (KPIs, As-Of, conflict banner, timeline drawer, extract preview)
- `backend/tests/check_ai_step20.py` — offline tests, Scenarios A–G, **56 checks**
- `PHASE8-STEP2-README.md` — this document

UPDATED files
- `backend/app/models/__init__.py` — exports `MemoryFact` / `MemoryEdge`
- `backend/app/main.py` — calls `ensure_memory_graph_schema(engine)` additively and mounts the memory router
- `backend/app/mcp/tools_adapter.py` — adds `query_memory_current`, `query_memory_as_of`, `get_memory_timeline`, `remember_fact` (secret guard + Observability traces)
- `backend/app/mcp/server.py` — ensures memory schema, maps `MemoryGraphError`, registers the 4 memory tools behind `NEXUS_MEMORY_MCP_ENABLED=1`
- `backend/app/mcp/client_configs.py` — adds the 4 memory descriptors + `is_memory_mcp_enabled()`; `/api/mcp/info` reports 11 tools by default and 15 when the flag is enabled
- `frontend/src/services/api.js` — adds `memoryFacts`, `createMemoryFact`, `retractMemoryFact`, `memoryAsOf`, `memoryTimeline`, `memoryGraph`, `extractMemory`, `ingestMemoryCapture`, and preserves structured error bodies (`err.data`)
- `frontend/src/pages/Knowledge.jsx` — segmented **Knowledge Search | Memory Graph** toggle inside the existing Knowledge page (no new sidebar tab)

UNTOUCHED (verified SHA-256 unchanged)
- `backend/app/ai/openai_service.py`, `backend/app/ai/agent_service.py`, `backend/app/ai/workflow_graph.py`
- `backend/app/automation/permissions.py`
- `start_nexus.bat`, `stop_nexus.bat`, `desktop/*`
- Existing offline suites `check_ai_step1.py`–`check_ai_step19.py` all remain green

## Database Schema (Additive, Non-Destructive)

`ensure_memory_graph_schema(engine)` creates only `memory_facts` and `memory_edges` with
`checkfirst=True`. It never drops or overwrites tables/rows and seeds **zero** facts or edges.

- `memory_facts`: `id`, `subject`, `subject_key`, `predicate`, `predicate_key`,
  `object_value`, `entity_type` (`preference|decision|project|tool|person|schedule|note`),
  `cardinality` (`single|multi`, default `single`), `status` (`active|superseded|retracted`),
  `valid_from`, `valid_to` (nullable), `superseded_by_id` (self-FK to `memory_facts.id`),
  `source_type` (`manual|capture|mcp|reminder`), `source_id` (nullable),
  `source_excerpt` (bounded), `confidence` (0.0–1.0, default 1.0), `tags_json`,
  `created_at`, `updated_at`.
- `memory_edges`: `id`, `from_fact_id`, `to_fact_id`, `relation`
  (`supersedes|related_to|depends_on|contradicts`), `note`, `created_at`.

Indexes cover `subject_key`, `predicate_key`, `entity_type`, `status`, `valid_from`,
`valid_to` and `superseded_by_id` for temporal lookups.

## Normalization, Secret Guard & Conflict Rules

- **Normalization:** `subject_key` and `predicate_key` are trimmed, lowercased, and have
  internal whitespace collapsed. Display fields keep a single-space trimmed form. Tags are
  trimmed, lowercased, de-duplicated (`#` stripped).
- **Secret guard (reused scanner):** `subject`, `predicate`, `object_value`, `source_excerpt`,
  tags, retraction reasons and extraction text run through
  `clipboard_service.scan_and_redact_secrets`. Any match raises `MemorySecretError` mapped to
  HTTP **400** with rule labels only — raw values are never constructed into rows, logged,
  traced or echoed. The same guard applies to the extractor, capture ingest, API and MCP
  `remember_fact` (blocked MCP traces store `{"blocked": true}` only).
- **Validation:** required non-blank fields, bounded lengths, entity/cardinality/source enums,
  confidence in `[0.0, 1.0]`, ISO-8601 timestamps, and normalized tag limits. Domain errors map
  to **400**; missing captures/facts map to **404**.

### `add_memory_fact(...)`

1. Validate + secret-scan everything before writing.
2. **Active duplicate:** same `(subject_key, predicate_key, object_value)` with `status="active"`
   returns `status="duplicate"` and the existing fact; no write.
3. **Single-cardinality conflict** (different active `object_value`):
   - `supersede_existing=False` (default) → **no writes**, returns `status="conflict"` plus
     `conflicting_facts`.
   - `supersede_existing=True` → one atomic transaction:
     - inserts the new active fact (obtaining its id);
     - marks prior active fact(s) `status="superseded"`, `valid_to = new.valid_from`,
       `superseded_by_id = new.id`;
     - inserts `memory_edges(from_fact_id=new.id, to_fact_id=old.id, relation="supersedes")`;
     - commits, or rolls back everything on failure.
4. `cardinality="multi"` facts coexist with different values without superseding.

### `retract_memory_fact(db, fact_id, reason=...)`

Soft-retracts: sets `status="retracted"` and `valid_to` (preserving an earlier `valid_to` if
already historical). Rows and supersede edges are kept for timeline/as-of history. Retracting
an already-retracted fact is idempotent; missing ids raise `MemoryNotFound` (404).

## Time Handling & As-Of Semantics

- SQLite stores naive UTC; inputs accept naive timestamps (interpreted as UTC), `Z`, and
  explicit offsets, all normalized to UTC before comparisons.
- `query_facts_as_of(db, as_of_dt, ...)` uses only validity intervals:
  `valid_from <= as_of AND (valid_to IS NULL OR valid_to > as_of)`.
  The boundary is exact: both `valid_from` and `valid_to` are inclusive-start/exclusive-end, so
  at the switch instant only the new fact is returned, and a retracted/superseded fact remains
  visible for times strictly before its `valid_to`.
- `query_current_facts(...)` returns `status="active"` rows only (default limit 50, clamped
  1–200), filtering by `q`, `subject`, `entity_type`, `tag`.
- `get_fact_timeline(...)` groups facts by `(subject_key, predicate_key)` ordered by
  `valid_from, id`, labels `v1..vN`, and includes `changed_from`/`changed_to`, `is_current`,
  source metadata and supersede pointers.
- `get_graph_overview(...)` returns lightweight nodes/edges plus counts:
  `total`, `active`, `superseded`, `retracted`, `conflicts`, `links`/`edges`.

Example as-of values for a `SQLite → PostgreSQL → MySQL` chain valid from
`2026-01-01`, `2026-03-01`, `2026-06-01` UTC:

| `at` | Result |
| --- | --- |
| `2025-12-31T23:59:59Z` | none |
| `2026-01-01T00:00:00Z` | `SQLite` |
| `2026-03-01T00:00:00Z` | `PostgreSQL` |
| `2026-03-01T00:00:00` (naive UTC) | `PostgreSQL` |
| `2026-03-01T02:00:00+02:00` | `PostgreSQL` |
| `2026-06-01T00:00:00Z` | `MySQL` |

## Deterministic Offline Extractor

`extract_candidate_facts(text)` is regex-only (zero LLM/network). Text is scanned for secrets
first, then processed sentence-by-sentence to avoid cross-sentence captures. Candidates carry
`subject`, `predicate`, `object_value`, `entity_type`, `cardinality="single"`, bounded
`source_excerpt` (≤240 chars), `confidence`, `matched_rule` and optional `previous_value`.

| Rule (`matched_rule`) | Pattern example | Entity / predicate |
| --- | --- | --- |
| `switched_from_to` | “I switched the **database** from SQLite to Postgres” | `tool` / `uses` |
| `prefer_over_for` | “Prefer dark mode over light mode for **theme**” | `preference` / `prefers` |
| `use_for` | “Use uv for **Python**” | `tool` / `uses` |
| `decided_to_for` | “Decided to use React for **frontend**” | `decision` / `decided` |
| `decided_to` | “Decided to ship on Friday” (subject `general`) | `decision` / `decided` |
| `is_now` | “The **API** is now deployed” | `project` / `status` |
| `deadline_is` | “The **API** deadline is Friday” | `schedule` / `deadline` |

`extract_from_capture(db, capture_id, *, apply=False, supersede_existing=False)` defaults to a
**read-only preview**. With `apply=True`, each candidate is written through `add_memory_fact`
with `source_type="capture"`, `source_id=capture_id`, bounded `source_excerpt` and tag
`extracted`; conflicts stay conflicts unless `supersede_existing=True`. Missing captures raise
`MemoryNotFound`; secret-bearing captures are blocked with no writes.

## API – `/api/memory`

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/facts` | Filters: `status` (`active` default, `superseded`, `retracted`, `all`), `subject`, `entity_type`, `tag`, `q`, `limit` (1–200). Invalid status/entity → 400 |
| POST | `/facts` | **201** create / idempotent duplicate / atomic supersede (`supersede_existing=true`); **409** conflict payload (`status="conflict"`, `conflicting_facts`, `detail`) with no write; **400** secret/invalid input |
| POST | `/facts/{fact_id}/retract` | Optional body `{reason?}`; soft-retracts, preserves history; **404** missing; **400** secret reason |
| GET | `/as-of?at=<ISO>&q=&subject=&limit=` | Time-travel validity query; **400** invalid timestamp |
| GET | `/timeline?subject=&predicate=&fact_id=` | Ordered `v1..vN` chain; **404** missing `fact_id` |
| GET | `/graph?subject=` | Nodes, edges and counts (`active`, `superseded`, `retracted`, `conflicts`, `links`) |
| POST | `/extract` | Body `{text}`; deterministic preview candidates; **400** if text contains a secret |
| POST | `/ingest-capture/{capture_id}` | Optional body `{apply=false, supersede_existing=false}` defaults; **404** missing capture; **400** secret capture |

## MCP Tools (Opt-In Flag for Backward Compatibility)

To keep the existing Step 17 MCP surface stable (11 tools), the 4 temporal memory tools are
registered only when **`NEXUS_MEMORY_MCP_ENABLED=1`** (exact string, default OFF). When disabled,
`/api/mcp/info` and the MCP server still expose the original 11 tools; when enabled they expose
all 15 tools with synced descriptions/tiers.

Read-only:
- `query_memory_current(q="", subject="", limit=20)`
- `query_memory_as_of(at_iso, q="", subject="", limit=20)`
- `get_memory_timeline(subject="", predicate="")`

Safe write:
- `remember_fact(subject, predicate, object_value, entity_type="decision", supersede_existing=False)`
  - always writes `source_type="mcp"`;
  - secret-guarded before any write; blocked calls return a structured error without raw values;
  - duplicate-safe; conflicts return `status="conflict"` without overwriting unless
    `supersede_existing=True`;
  - records Observability `AgentWorkflow` + step traces with `source="mcp"`
    (`mcp:remember_fact`), storing only safe arguments.

Example MCP client environment:

```json
{
  "mcpServers": {
    "nexus-ai": {
      "command": "D:/NEXUS-AI/backend/venv/Scripts/python.exe",
      "args": ["-m", "app.mcp.server"],
      "env": {
        "PYTHONPATH": "D:/NEXUS-AI/backend",
        "NEXUS_MEMORY_MCP_ENABLED": "1"
      }
    }
  }
}
```

## UI – Existing Knowledge Page (No New Sidebar Tab)

`frontend/src/pages/Knowledge.jsx` keeps the RAG search/index UI and adds a compact segmented
toggle: **Knowledge Search | Memory Graph**.

The Memory Graph view provides:
- **KPI strip:** Active Facts, Superseded, Retracted, Links.
- **As-Of Time Travel bar:** local `datetime-local` instant picker, **Travel**, and **View Current**
  reset; displays the facts valid at that instant.
- **Add / Extract Fact panel:** manual form (subject, predicate, value, entity type, tags), paste
  preview with **Extract Candidates** and per-candidate **Add Fact**, clear secret-blocked error.
- **Inline Conflict Banner:** shows the existing conflicting value(s) with **Keep Existing** vs
  **Supersede Old Fact** (no automatic overwrite).
- **Fact cards:** entity/source/status badges, validity range, tags, source excerpt, **Timeline**
  drawer and **Retract** (inline confirmation, no popups).
- **Timeline drawer:** visual `v1 [Superseded] → v2 [Active]` chain with `changed_from` /
  `changed_to`, validity range, source metadata and supersede links.

## Verification

All commands run from `D:\NEXUS-AI\backend` with every background/toast/cloud/MCP flag forced
to `"0"`:

- `.\venv\Scripts\python.exe tests\check_ai_step20.py` → **56 passed, 0 failed**
  (Scenarios A–G: additive schema/column/FK/zero-seed migration, secret blocking across all
  fields/service/retraction/extractor/API/MCP/capture, normalization/duplicates/multi/validation,
  409 conflicts + atomic `v1→v2→v3` chains/edges, exact as-of boundaries with naive/offset/UTC,
  soft retraction history, graph counts, six extractor rules, capture dry-run vs apply,
  full `/api/memory/*` 201/400/404/409 validation, MCP catalog gate/server registration/tools/
  conflict guard/secret guard/Observability traces, frontend static wiring, protected hashes,
  real DB untouched).
- Full regression `check_ai_step1.py`–`check_ai_step20.py` → all **20 suites** exit `0`,
  **577 passed, 0 failed** (prior 521 checks preserved, including `check_ai_step17.py`'s
  11-tool MCP assertions), real `database/nexus.db` unchanged.
- Frontend `npm --prefix D:\NEXUS-AI\frontend run build` → success (Vite 5.4.21, 54 modules).
- Protected files (`openai_service.py`, `agent_service.py`, `workflow_graph.py`,
  `permissions.py`, `start_nexus.bat`, `stop_nexus.bat`) verified byte-for-byte unchanged.
