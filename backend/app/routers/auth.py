import hmac
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core import security


router = APIRouter(prefix="/api/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    if (
        not security.ADMIN_USERNAME
        or not security.ADMIN_PASSWORD_HASH
        or len(security.AUTH_SECRET_KEY.encode("utf-8")) < 32
    ):
        raise HTTPException(503, "Admin authentication is not configured.")

    attempt_key = security._attempt_key(request)
    if security._is_rate_limited(attempt_key, time.monotonic()):
        raise HTTPException(429, "Too many failed sign-in attempts. Try again later.")

    username_valid = hmac.compare_digest(
        payload.username.encode("utf-8"),
        security.ADMIN_USERNAME.encode("utf-8"),
    )
    password_valid = await run_in_threadpool(
        security.verify_password,
        payload.password,
        security.ADMIN_PASSWORD_HASH,
    )
    if not username_valid or not password_valid:
        security._record_login_failure(attempt_key, time.monotonic())
        raise HTTPException(401, "Invalid username or password.")

    security._clear_login_failures(attempt_key)
    csrf_token = secrets.token_urlsafe(32)
    security.set_auth_cookies(
        response,
        security.create_session_token(security.ADMIN_USERNAME),
        csrf_token,
    )
    return {
        "user": {"username": security.ADMIN_USERNAME, "role": "admin"},
        "csrf_token": csrf_token,
    }


@router.get("/me")
async def current_user(
    request: Request,
    response: Response,
    user: dict = Depends(security.require_admin),
):
    response.headers["Cache-Control"] = "no-store"
    return {
        "username": user["sub"],
        "role": user["role"],
        "csrf_token": request.cookies.get(security.CSRF_COOKIE, ""),
    }


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(
        security.AUTH_COOKIE,
        path="/api",
        secure=security.AUTH_COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )
    response.delete_cookie(
        security.CSRF_COOKIE,
        path="/api",
        secure=security.AUTH_COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"success": True}
