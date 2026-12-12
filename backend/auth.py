"""Password hashing, bearer-token sessions, login/logout and role dependencies."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend import config
from backend.db import AuthSession, User, get_db, utcnow

router = APIRouter()


def _scrypt(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_password(pw):
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_scrypt(pw, salt).hex()}"


def verify_password(pw, stored):
    try:
        _, salt, h = stored.split("$")
        return hmac.compare_digest(_scrypt(pw, bytes.fromhex(salt)), bytes.fromhex(h))
    except ValueError:
        return False


_DUMMY = hash_password(secrets.token_urlsafe(8))  # verified against for unknown users (constant-ish timing)


def _th(token):
    return hashlib.sha256(token.encode()).hexdigest()


class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@router.post("/api/auth/login")
def login(body: LoginBody, db=Depends(get_db)):
    u = db.scalar(select(User).where(User.username == body.username))
    ok = verify_password(body.password, u.password_hash if u else _DUMMY)
    if not (u and ok and u.active):
        raise HTTPException(401, "Invalid credentials")
    token = secrets.token_urlsafe(32)
    exp = utcnow() + timedelta(hours=config.TOKEN_TTL_H)
    db.add(AuthSession(token_hash=_th(token), user_id=u.id, expires_at=exp))
    db.commit()
    return {"token": token, "role": u.role, "vehicle_id": u.vehicle_id, "expires_at": exp.isoformat()}


def _bearer(authorization):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Missing or invalid token")
    return token


@router.post("/api/auth/logout")
def logout(authorization: str | None = Header(None), db=Depends(get_db)):
    s = db.scalar(select(AuthSession).where(AuthSession.token_hash == _th(_bearer(authorization))))
    if s:
        db.delete(s)
        db.commit()
    return {"ok": True}


def current_user(authorization: str | None = Header(None), db=Depends(get_db)):
    s = db.scalar(select(AuthSession).where(AuthSession.token_hash == _th(_bearer(authorization))))
    if not s:
        raise HTTPException(401, "Missing or invalid token")
    if s.expires_at <= utcnow():
        db.delete(s)
        db.commit()
        raise HTTPException(401, "Token expired")
    u = db.get(User, s.user_id)
    if not u or not u.active:
        raise HTTPException(401, "Missing or invalid token")
    return u


def require_role(*roles):
    def dep(u=Depends(current_user)):
        if u.role not in roles:
            raise HTTPException(403, "Forbidden")
        return u
    return dep
