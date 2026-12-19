"""
Auth core
=========
Password hashing, session creation/lookup, and the `get_current_user`
FastAPI dependency used to protect every domain router.

Sessions are opaque bearer tokens handed to the browser as an httponly
cookie. Only a SHA-256 hash of the token is stored server-side, so a
database dump alone can't be replayed as a live session.
"""
import hashlib
import os
import secrets
import time
from threading import Lock
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session as DBSession

from app.core.database import get_db
from app.models.models import Session as SessionModel, User

SESSION_COOKIE_NAME = "session_token"
SESSION_TTL_DAYS = 30

# Secure by default: the stack is served over HTTPS by Caddy (see Caddyfile).
# Browsers also accept Secure cookies on http://localhost, so local dev still
# works. Only set SESSION_COOKIE_SECURE=false for an unusual plain-HTTP setup.
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "true").lower() != "false"

# Login lockout: after this many consecutive failed attempts from one client
# IP against one username, that username+IP pair is locked for
# LOCKOUT_MINUTES. Keying on the pair (not the username alone) means a
# stranger guessing wrong on purpose can't lock the real user out from
# another network.
MAX_FAILED_LOGIN_ATTEMPTS = int(os.getenv("MAX_FAILED_LOGIN_ATTEMPTS", "5"))
LOCKOUT_MINUTES = int(os.getenv("LOCKOUT_MINUTES", "15"))

# bcrypt only reads the first 72 bytes of a password (bcrypt 5 raises on
# longer input), so longer passwords are rejected up front, not truncated.
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72

# Idle session timeout — independent of SESSION_TTL_DAYS (the absolute
# cap). A session whose last authenticated request was more than this many
# minutes ago is treated as expired even if it's well within its 30-day TTL.
SESSION_IDLE_TIMEOUT_MINUTES = int(os.getenv("SESSION_IDLE_TIMEOUT_MINUTES", "30"))


def _as_aware_utc(dt: datetime) -> datetime:
    """SQLite (test suite only) doesn't round-trip tzinfo on DateTime(timezone=True)
    columns the way Postgres does — treat a naive value as UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: DBSession, user: User) -> str:
    """Create a new session for `user` and return the raw (unhashed) token."""
    token = secrets.token_hex(32)
    session = SessionModel(
        user_id    = user.id,
        token_hash = hash_token(token),
        expires_at = datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS),
    )
    db.add(session)
    db.commit()
    return token


# ── Failed-login tracking (in memory, per username + client IP) ───────────────
# Same single-process assumption as app.core.rate_limit: one backend
# container. Moving to several replicas needs a shared store.
_failed_logins: dict[tuple[str, str], tuple[int, float]] = {}
_failed_lock = Lock()


def _lock_key(username: str, ip: str) -> tuple[str, str]:
    return (username.strip().lower(), ip)


def is_locked_out(username: str, ip: str) -> bool:
    with _failed_lock:
        count, locked_until = _failed_logins.get(_lock_key(username, ip), (0, 0.0))
        return locked_until > time.monotonic()


def register_failed_login(username: str, ip: str) -> None:
    """Count a failed attempt (known or unknown username alike, so the
    response never depends on whether the account exists)."""
    with _failed_lock:
        key = _lock_key(username, ip)
        count, locked_until = _failed_logins.get(key, (0, 0.0))
        if locked_until and locked_until <= time.monotonic():
            count = 0   # previous lock has expired — start a fresh count
        count += 1
        locked_until = time.monotonic() + LOCKOUT_MINUTES * 60 if count >= MAX_FAILED_LOGIN_ATTEMPTS else 0.0
        _failed_logins[key] = (count, locked_until)


def register_successful_login(username: str, ip: str) -> None:
    with _failed_lock:
        _failed_logins.pop(_lock_key(username, ip), None)


def reset_failed_logins() -> None:
    """Test-only helper, mirroring rate_limit.reset_rate_limits."""
    with _failed_lock:
        _failed_logins.clear()


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise HTTPException(status_code=422, detail=f"Password must be at most {MAX_PASSWORD_BYTES} bytes")


# Verifying against this when the username doesn't exist keeps the response
# time the same as for a real account, so timing doesn't reveal usernames.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode()


def check_credentials(user: User | None, password: str) -> bool:
    # No stored password can be longer than 72 bytes, so an overlong one is
    # simply wrong; bcrypt 5 would raise on it rather than compare.
    if user is None or len(password.encode()) > MAX_PASSWORD_BYTES:
        verify_password("not-a-real-password", _DUMMY_HASH)
        return False
    return verify_password(password, user.password_hash)


def revoke_other_sessions(db: DBSession, user: User, keep_token: str | None) -> None:
    q = db.query(SessionModel).filter(SessionModel.user_id == user.id)
    if keep_token:
        q = q.filter(SessionModel.token_hash != hash_token(keep_token))
    q.delete(synchronize_session=False)
    db.commit()


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME, token,
        httponly=True, secure=SESSION_COOKIE_SECURE, samesite="lax",
        max_age=SESSION_TTL_DAYS * 24 * 3600,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME)


def get_current_user(request: Request, db: DBSession = Depends(get_db)) -> User:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    session = db.query(SessionModel).filter(SessionModel.token_hash == hash_token(token)).first()
    if not session:
        raise HTTPException(status_code=401, detail="Not authenticated")

    now = datetime.now(timezone.utc)
    expires_at = _as_aware_utc(session.expires_at)

    if expires_at < now:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired")

    last_seen_at = _as_aware_utc(session.last_seen_at)
    idle_cutoff = now - timedelta(minutes=SESSION_IDLE_TIMEOUT_MINUTES)
    if last_seen_at < idle_cutoff:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired due to inactivity")

    session.last_seen_at = now
    db.commit()

    return session.user
