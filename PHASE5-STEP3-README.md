# Phase 5 – Step 3: Secure LAN Mobile Remote Control

Control NEXUS AI from your phone on the same local Wi-Fi network — zero cost, zero paid
tunneling services, and zero heavy dependencies. Pairing uses a cryptographically random
6-digit PIN (5-minute TTL, single-use, brute-force rate limited), sessions store only
SHA-256 token hashes in SQLite, and every remote command flows through the exact existing
LangGraph workflow and 3-level safety gate.

NEW files
- backend/app/models/remote.py                RemotePairingCode + RemoteSession SQLite tables
- backend/app/schemas/remote.py               Pydantic request/response shapes for /api/remote
- backend/app/services/remote_service.py      non-destructive schema setup, PIN/token crypto, rate limiter, LAN IP detection, Bearer auth & local-host guards
- backend/app/routes/remote.py                /api/remote desktop management & Bearer-protected mobile endpoints
- backend/tests/check_ai_step9.py             offline test suite, Scenarios A–D, 25 checks
- frontend/src/pages/Remote.jsx               desktop Remote tab (LAN URL, 6-digit PIN countdown, Paired Devices, Revoke & Kill Switch)
- frontend/src/pages/MobileCompanion.jsx      dark, thumb-friendly /mobile companion UI (pairing, live status, routines, chat, Level 2 approval cards)

UPDATED files
- backend/app/models/__init__.py              registers RemotePairingCode and RemoteSession
- backend/app/main.py                         startup schema migration, remote router, CORS Authorization header & private-LAN origin regex
- backend/app/services/observability_service.py  adds "remote" to EXECUTION_SOURCES and pending-step trace handling
- backend/app/routes/observability.py         adds "remote" to ExecutionSource filter literal
- frontend/vite.config.js                     binds dev server to 0.0.0.0:5173 for LAN mobile access
- frontend/src/App.jsx                        detects /mobile (or ?mode=mobile) cleanly; mounts <Remote /> tab
- frontend/src/components/Sidebar.jsx         adds "Remote" navigation item
- frontend/src/services/api.js                resolves LAN backend URL on non-loopback hosts + adds remote API helpers

UNTOUCHED
- backend/app/ai/openai_service.py            strictly unchanged
- backend/app/ai/agent_service.py             reused as the single execution path (no second executor)
- backend/app/ai/workflow_graph.py            all 3 permission levels behave identically for desktop and mobile

## Security Model
1. **One-Time Pairing PINs (`remote_pairing_codes`)**
   - Generated with Python `secrets.randbelow(1_000_000)`.
   - Stored only as a SHA-256 hex digest (`code_hash`), 5-minute TTL, single-use (`used_at`).
   - Generating a new PIN immediately invalidates any older unused PIN.
2. **Brute-Force Rate Limiter**
   - Thread-safe in-memory sliding window: max **5 failed attempts per IP per 60 seconds**.
   - Exceeding the limit returns `429 Too Many Requests`; a successful pair clears that IP's failures.
3. **Hashed Bearer Session Tokens (`remote_sessions`)**
   - Raw 256-bit token (`secrets.token_urlsafe(32)`) is returned **once** on `POST /api/remote/pair/verify`.
   - Only `SHA-256(token)` is persisted in SQLite (`token_hash`); default TTL is 7 days.
   - `require_remote_session` verifies hash match (constant-time `hmac.compare_digest`), expiry, `revoked_at is None`, and updates `last_seen_at`.
4. **Local-Host Guard & CORS**
   - Desktop management endpoints (`/info`, `/pair/start`, `/sessions`, `/sessions/{id}`, `/sessions/revoke-all`) reject non-loopback clients with `403 Forbidden`.
   - CORS allows `Authorization` headers and RFC1918 private LAN origins on port `5173` without using wildcard `*`.
5. **Kill Switch & Instant Revocation**
   - `DELETE /api/remote/sessions/{id}` revokes a single device immediately.
   - `POST /api/remote/sessions/revoke-all` revokes every active remote session in one action.
6. **3-Level Safety Gate**
   - Remote chat and Smart Routines call the existing `AgentService` + LangGraph workflow.
   - Level 1 runs automatically, Level 2 pauses for explicit Approve/Cancel cards on mobile, and Level 3 remains strictly blocked.

## API Summary (`/api/remote`)
Desktop (local host only):
- `GET /api/remote/info` – LAN URL, LAN IP, active session count
- `POST /api/remote/pair/start` – generate 6-digit PIN + expiry + mobile URL
- `GET /api/remote/sessions` – list paired devices and active status
- `DELETE /api/remote/sessions/{session_id}` – revoke a single device (`204`)
- `POST /api/remote/sessions/revoke-all` – emergency Kill Switch (`{ revoked_count }`)

Mobile client:
- `POST /api/remote/pair/verify` – `{ code, device_name }` -> `{ token, session_id, device_name, expires_at }`
- `GET /api/remote/status` *(Bearer)* – CPU, RAM, disk, battery, uptime, device name, Smart Routines
- `POST /api/remote/routines/{routine_id}/run` *(Bearer)* – run a routine through the LangGraph safety gate (`source="remote"`)
- `POST /api/remote/chat` *(Bearer)* – send a prompt through `AgentService.run` (`source="remote"`)
- `POST /api/remote/confirm` *(Bearer)* – approve/cancel a pending Level 2 step

## Quick Start (LAN Setup)
1. Start the backend bound to your LAN interface:
   ```powershell
   cd backend
   .\venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
   ```
2. Start the frontend (`vite.config.js` is already set to `host: "0.0.0.0"`):
   ```powershell
   cd frontend
   npm run dev
   ```
3. If your phone cannot connect on Wi-Fi, allow inbound TCP ports `5173` and `8000` on the **Private** network profile in Windows Defender Firewall.
4. Open the **Remote** tab on your laptop, click **Generate Pairing PIN**, open `http://<LAN_IP>:5173/mobile` on your phone, and enter your device name + 6-digit PIN.

## Verification
Run from the project root:
```powershell
foreach ($n in 2..9) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
