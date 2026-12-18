"""Secure LAN Mobile Remote Control service (Phase 5 Step 3).

Handles:
- Non-destructive SQLite schema setup (`ensure_schema`)
- Cryptographically secure 6-digit pairing PIN generation, 5-minute TTL,
  SHA-256 hashing, and single-use consumption
- In-memory sliding-window brute-force rate limiting on PIN verification
- Bearer session tokens (raw returned once; only SHA-256 hash stored in DB)
- Session verification, listing, single revoke, and kill switch (revoke-all)
- Local LAN IPv4 address detection with graceful fallback to `127.0.0.1`
- Lightweight system status helper enriched with disk and battery metrics
"""
import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

import psutil
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.remote import RemotePairingCode, RemoteSession
from app.services import system_service

PAIRING_TTL_SECONDS = 300       # 5 minutes
SESSION_TTL_DAYS = 7            # 7 days
RATE_LIMIT_MAX_ATTEMPTS = 5     # failed PIN attempts per IP
RATE_LIMIT_WINDOW_SECONDS = 60  # per 60-second window
MOBILE_PORT = 5173

_LOCAL_HOSTNAMES = frozenset({"127.0.0.1", "::1", "localhost", "testclient", "::ffff:127.0.0.1"})


class RemoteError(Exception):
    status_code = 400

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class RemoteAuthError(RemoteError):
    status_code = 401


class RemoteForbiddenError(RemoteError):
    status_code = 403


class RemoteNotFoundError(RemoteError):
    status_code = 404


class RemoteRateLimitError(RemoteError):
    status_code = 429


# ---------------- time & crypto helpers ----------------
def _utcnow() -> datetime:
    """UTC datetime stored cleanly in SQLite."""
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def ensure_schema(engine: Engine) -> None:
    """Non-destructive migration: create remote tables if they do not exist."""
    RemotePairingCode.__table__.create(bind=engine, checkfirst=True)
    RemoteSession.__table__.create(bind=engine, checkfirst=True)


# ---------------- LAN detection ----------------
def detect_lan_ip() -> str:
    """Best-effort detection of the laptop's local LAN IPv4 address."""
    sock: Optional[socket.socket] = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        # UDP connect does not transmit packets; it selects the outbound interface.
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        parsed = ipaddress.ip_address(ip)
        if isinstance(parsed, ipaddress.IPv4Address) and not parsed.is_loopback and not parsed.is_unspecified:
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = info[4][0]
            parsed = ipaddress.ip_address(candidate)
            if isinstance(parsed, ipaddress.IPv4Address) and not parsed.is_loopback and not parsed.is_unspecified:
                return candidate
    except OSError:
        pass
    return "127.0.0.1"


def mobile_url(lan_ip: Optional[str] = None, port: int = MOBILE_PORT) -> str:
    ip = lan_ip or detect_lan_ip()
    return f"http://{ip}:{port}/mobile"


# ---------------- brute-force rate limiter ----------------
class _PinRateLimiter:
    """Thread-safe in-memory sliding window limiter for failed PIN attempts."""

    def __init__(self, max_attempts: int = RATE_LIMIT_MAX_ATTEMPTS,
                 window_seconds: int = RATE_LIMIT_WINDOW_SECONDS):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> Deque[float]:
        q = self._failures[key]
        cutoff = now - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def check_allowed(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if len(q) >= self.max_attempts:
                raise RemoteRateLimitError(
                    "Too many failed pairing attempts. Please wait a minute and try again."
                )

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            q.append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


_rate_limiter = _PinRateLimiter()


def reset_rate_limiter() -> None:
    """Clear rate limiter state (intended for automated tests)."""
    _rate_limiter.reset()


# ---------------- client host helpers & FastAPI guards ----------------
def client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def is_local_host(host: str) -> bool:
    if not host:
        return False
    h = host.strip().lower()
    if h in _LOCAL_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def require_local_host(request: Request) -> None:
    """Restrict desktop pairing/management endpoints to the local machine."""
    host = client_ip(request)
    if not is_local_host(host):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Remote management endpoints are restricted to the local desktop host.",
        )


def _extract_bearer_token(request: Request) -> str:
    auth = request.headers.get("Authorization") or request.headers.get("authorization") or ""
    parts = auth.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise RemoteAuthError("Missing or malformed Authorization Bearer token.")
    token = parts[1].strip()
    if not token:
        raise RemoteAuthError("Missing or malformed Authorization Bearer token.")
    return token


# ---------------- pairing ----------------
def start_pairing(db: Session) -> Dict[str, Any]:
    """Generate a fresh single-use 6-digit pairing PIN (5-minute TTL)."""
    now = _utcnow()
    # Expire any previously unused codes by marking used_at so only the newest PIN works.
    active_codes = db.scalars(
        select(RemotePairingCode).where(RemotePairingCode.used_at.is_(None))
    ).all()
    for old in active_codes:
        old.used_at = now

    raw_code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = now + timedelta(seconds=PAIRING_TTL_SECONDS)
    row = RemotePairingCode(
        code_hash=hash_secret(raw_code),
        expires_at=expires_at,
        created_at=now,
    )
    db.add(row)
    db.commit()
    return {
        "code": raw_code,
        "expires_at": expires_at,
        "expires_in_seconds": PAIRING_TTL_SECONDS,
        "mobile_url": mobile_url(),
    }


def verify_pairing(db: Session, code: str, device_name: str, ip_address: str) -> Dict[str, Any]:
    """Validate pairing PIN with rate limiting; issue raw Bearer token ONCE."""
    _rate_limiter.check_allowed(ip_address)

    now = _utcnow()
    submitted_hash = hash_secret(code.strip())
    candidates = db.scalars(
        select(RemotePairingCode)
        .where(RemotePairingCode.used_at.is_(None))
        .order_by(RemotePairingCode.id.desc())
    ).all()

    matched: Optional[RemotePairingCode] = None
    for row in candidates:
        expires = _as_utc(row.expires_at)
        if expires is None or expires <= now:
            continue
        if hmac.compare_digest(row.code_hash, submitted_hash):
            matched = row
            break

    if matched is None:
        _rate_limiter.record_failure(ip_address)
        # Re-check immediately? No: return 401 on attempts 1..5, then 429 on next attempt.
        raise RemoteAuthError("Invalid or expired pairing PIN.")

    # Consume pairing code (single-use enforcement).
    matched.used_at = now

    raw_token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(days=SESSION_TTL_DAYS)
    session = RemoteSession(
        device_name=device_name,
        token_hash=hash_secret(raw_token),
        ip_address=ip_address,
        created_at=now,
        last_seen_at=now,
        expires_at=expires_at,
        revoked_at=None,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    _rate_limiter.clear(ip_address)
    return {
        "token": raw_token,
        "session_id": session.id,
        "device_name": session.device_name,
        "expires_at": session.expires_at,
    }


# ---------------- session management & Bearer verification ----------------
def _is_active(row: RemoteSession, now: Optional[datetime] = None) -> bool:
    if row.revoked_at is not None:
        return False
    now_utc = now or _utcnow()
    exp = _as_utc(row.expires_at)
    return exp is not None and exp > now_utc


def verify_bearer_token(db: Session, raw_token: str) -> RemoteSession:
    """Verify a raw Bearer token against stored SHA-256 hashes and update last_seen_at."""
    token_hash = hash_secret(raw_token)
    row = db.scalar(
        select(RemoteSession).where(RemoteSession.token_hash == token_hash)
    )
    if row is None or not hmac.compare_digest(row.token_hash, token_hash):
        raise RemoteAuthError("Invalid remote session token.")
    if row.revoked_at is not None:
        raise RemoteAuthError("Remote session has been revoked.")
    now = _utcnow()
    exp = _as_utc(row.expires_at)
    if exp is None or exp <= now:
        raise RemoteAuthError("Remote session has expired.")

    row.last_seen_at = now
    db.commit()
    db.refresh(row)
    return row


def require_remote_session(
    request: Request,
    db: Session = Depends(get_db),
) -> RemoteSession:
    """FastAPI dependency enforcing valid Bearer token authentication."""
    try:
        raw_token = _extract_bearer_token(request)
        return verify_bearer_token(db, raw_token)
    except RemoteAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def list_sessions(db: Session) -> List[Dict[str, Any]]:
    now = _utcnow()
    rows = db.scalars(
        select(RemoteSession).order_by(RemoteSession.created_at.desc(), RemoteSession.id.desc())
    ).all()
    return [
        {
            "id": row.id,
            "device_name": row.device_name,
            "ip_address": row.ip_address,
            "created_at": row.created_at,
            "last_seen_at": row.last_seen_at,
            "expires_at": row.expires_at,
            "is_active": _is_active(row, now),
        }
        for row in rows
    ]


def active_session_count(db: Session) -> int:
    now = _utcnow()
    rows = db.scalars(
        select(RemoteSession).where(RemoteSession.revoked_at.is_(None))
    ).all()
    return sum(1 for row in rows if _is_active(row, now))


def revoke_session(db: Session, session_id: int) -> None:
    row = db.get(RemoteSession, session_id)
    if row is None:
        raise RemoteNotFoundError("Remote session not found.")
    if row.revoked_at is None:
        row.revoked_at = _utcnow()
        db.commit()


def revoke_all_sessions(db: Session) -> int:
    """Emergency Kill Switch: revoke every active remote session immediately."""
    now = _utcnow()
    rows = db.scalars(
        select(RemoteSession).where(RemoteSession.revoked_at.is_(None))
    ).all()
    count = 0
    for row in rows:
        row.revoked_at = now
        count += 1
    if count:
        db.commit()
    return count


# ---------------- lightweight system status ----------------
def get_remote_system_status(db: Session) -> Dict[str, Any]:
    """Return lightweight laptop health metrics (CPU, RAM, disk, battery)."""
    base = system_service.get_status(db)
    disk_percent = 0.0
    try:
        disk_root = "C:\\" if os.name == "nt" else "/"
        disk_percent = float(psutil.disk_usage(disk_root).percent)
    except Exception:
        try:
            disk_percent = float(psutil.disk_usage("/").percent)
        except Exception:
            disk_percent = 0.0

    battery_percent: Optional[float] = None
    battery_plugged: Optional[bool] = None
    try:
        battery = psutil.sensors_battery()
        if battery is not None:
            battery_percent = round(float(battery.percent), 1)
            battery_plugged = bool(battery.power_plugged)
    except Exception:
        battery_percent = None
        battery_plugged = None

    return {
        "app": base["app"],
        "version": base["version"],
        "backend": base["backend"],
        "database": base["database"],
        "os": base["os"],
        "cpu_percent": float(base["cpu_percent"]),
        "memory_percent": float(base["memory_percent"]),
        "disk_percent": disk_percent,
        "battery_percent": battery_percent,
        "battery_plugged": battery_plugged,
        "uptime_seconds": int(base["uptime_seconds"]),
    }
