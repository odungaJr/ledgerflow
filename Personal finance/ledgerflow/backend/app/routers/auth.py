"""
Auth router
===========
Endpoints:
  GET  /auth/status            – whether any account exists yet, and whether
                                  sign-up is open, invite-only or closed (public)
  POST /auth/register          – create a new account, with its own private
                                  data (public, but gated by REGISTRATION_MODE)
  POST /auth/login              – exchange credentials for a session cookie (public)
  POST /auth/logout             – revoke the current session
  GET  /auth/me                 – current logged-in username
  POST /auth/change-password    – change the logged-in user's password and end
                                  every other session

Registration (REGISTRATION_MODE env var):
  first_user (default) – only the very first account can sign up; closed after
  invite               – after the first account, sign-up needs
                          REGISTRATION_INVITE_CODE (at least 12 characters)
  open                 – anyone can sign up (the old behaviour)
"""
import hmac
import logging
import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import (
    SESSION_COOKIE_NAME,
    check_credentials,
    clear_session_cookie,
    create_session,
    get_current_user,
    hash_password,
    hash_token,
    is_locked_out,
    register_failed_login,
    register_successful_login,
    revoke_other_sessions,
    set_session_cookie,
    validate_password,
)
from app.core.database import get_db
from app.core.rate_limit import client_ip, rate_limit
from app.models.models import Session as SessionModel, User
from app.services.category_engine import seed_default_categories

router = APIRouter(prefix="/auth", tags=["Auth"])
logger = logging.getLogger(__name__)

# One message for a wrong password, an unknown username and a locked
# username+IP pair, so the response never reveals which usernames exist.
LOGIN_FAILED = "Invalid username or password. After several failed tries, sign-in from this device pauses for a few minutes."
MIN_INVITE_CODE_LENGTH = 12


class Credentials(BaseModel):
    username: str
    password: str


class Registration(Credentials):
    invite_code: Optional[str] = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


def registration_policy(db: Session) -> str:
    """'open', 'invite' or 'closed' for the next sign-up attempt."""
    if db.query(User).first() is None:
        return "open"   # bootstrap: the first account can always be created
    mode = os.getenv("REGISTRATION_MODE", "first_user").strip().lower()
    if mode == "open":
        return "open"
    if mode == "invite":
        if len(os.getenv("REGISTRATION_INVITE_CODE", "")) >= MIN_INVITE_CODE_LENGTH:
            return "invite"
        logger.warning("REGISTRATION_MODE=invite but REGISTRATION_INVITE_CODE is missing or shorter than %d characters; sign-up stays closed", MIN_INVITE_CODE_LENGTH)
    return "closed"


@router.get("/status", summary="Whether any account exists yet, and the sign-up policy")
def auth_status(db: Session = Depends(get_db)):
    return {"initialized": db.query(User).first() is not None, "registration": registration_policy(db)}


@router.post(
    "/register",
    status_code=201,
    summary="Create a new account",
    dependencies=[Depends(rate_limit(5))],
)
def register(body: Registration, response: Response, db: Session = Depends(get_db)):
    policy = registration_policy(db)
    if policy == "closed":
        raise HTTPException(status_code=403, detail="Sign-up is closed on this LedgerFlow")
    if policy == "invite":
        expected = os.getenv("REGISTRATION_INVITE_CODE", "")
        if not hmac.compare_digest((body.invite_code or "").encode(), expected.encode()):
            raise HTTPException(status_code=403, detail="That invite code isn't valid")

    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="Username is required")
    validate_password(body.password)

    if db.query(User).filter(User.username == username).first() is not None:
        raise HTTPException(status_code=409, detail="That username is already taken")

    user = User(
        id            = uuid.uuid4(),
        username      = username,
        password_hash = hash_password(body.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    seed_default_categories(db, user.id)

    token = create_session(db, user)
    set_session_cookie(response, token)
    return {"username": user.username}


@router.post(
    "/login",
    summary="Log in with username and password",
    dependencies=[Depends(rate_limit(10))],
)
def login(body: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    username = body.username.strip()
    user = db.query(User).filter(User.username == username).first()

    # Checked before the password so a locked pair learns nothing, and the
    # password is still hashed so timing stays the same either way.
    locked = is_locked_out(username, ip)
    ok = check_credentials(user, body.password)
    if locked or not ok:
        if not locked:
            register_failed_login(username, ip)
        raise HTTPException(status_code=401, detail=LOGIN_FAILED)

    register_successful_login(username, ip)
    token = create_session(db, user)
    set_session_cookie(response, token)
    return {"username": user.username}


@router.post("/logout", summary="Log out and revoke the current session")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        db.query(SessionModel).filter(SessionModel.token_hash == hash_token(token)).delete()
        db.commit()
    clear_session_cookie(response)
    return {"status": "logged_out"}


@router.get("/me", summary="Current logged-in username")
def me(user: User = Depends(get_current_user)):
    return {"username": user.username}


@router.post(
    "/change-password",
    summary="Change the logged-in user's password",
    dependencies=[Depends(rate_limit(10))],
)
def change_password(
    body: PasswordChange,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not check_credentials(user, body.current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    validate_password(body.new_password)

    user.password_hash = hash_password(body.new_password)
    db.commit()
    # Anyone else signed in as this user (another device, a stolen cookie)
    # is signed out; the session making the change stays.
    revoke_other_sessions(db, user, request.cookies.get(SESSION_COOKIE_NAME))
    return {"status": "password_changed"}
