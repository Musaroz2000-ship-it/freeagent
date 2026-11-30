"""Authentication: login, logout, current user, password change."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .deps import Services, authenticate, get_current_user, services, validate_password
from .security import hash_password, new_token, token_digest, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, svc: Services = Depends(services)):
    client = request.client.host if request.client else "unknown"
    svc.limiter.check(client)
    user = authenticate(svc.db, body.username, body.password)
    if user is None:
        svc.limiter.record(client)
        raise HTTPException(status_code=401, detail="invalid credentials")
    svc.limiter.reset(client)

    token = new_token()
    now = time.time()
    svc.db.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
        (token_digest(token), user["id"], now, now + svc.config.session_ttl),
    )
    response.set_cookie(
        svc.config.cookie_name,
        token,
        max_age=int(svc.config.session_ttl),
        httponly=True,
        samesite="lax",
        secure=svc.config.cookie_secure,
        path="/",
    )
    return {"user": {"id": user["id"], "username": user["username"]}}


@router.post("/logout")
def logout(response: Response, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    svc.db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest(user["token"]),))
    response.delete_cookie(svc.config.cookie_name, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return {"user": {"id": user["id"], "username": user["username"]}}


@router.post("/password")
def change_password(
    body: PasswordChange, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    validate_password(body.new_password)
    row = svc.db.fetchone("SELECT password_hash FROM users WHERE id = ?", (user["id"],))
    if row is None or not verify_password(row["password_hash"], body.current_password):
        raise HTTPException(status_code=403, detail="current password is wrong")
    svc.db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.new_password), user["id"])
    )
    # invalidate every other session of this user
    svc.db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    return {"ok": True, "reauth_required": True}
