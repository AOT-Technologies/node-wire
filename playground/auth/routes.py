# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Sign-in routes (``/playground/api/auth/*``) and the Admin section (``/playground/api/admin/*``)."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Body, Depends, Request, Response
from fastapi.responses import JSONResponse

from playground.auth import permissions
from playground.auth.middleware import COOKIE_NAME, client_ip, principal_of
from playground.auth.store import (
    ENROLL,
    MFA,
    SESSION_ABSOLUTE_SECONDS,
    AuthError,
    AuthStore,
    Principal,
    bad_request,
)


def error_response(exc: AuthError) -> JSONResponse:
    import uuid

    headers = {"Cache-Control": "no-store"}
    if exc.retry_after:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(
        status_code=exc.status,
        headers=headers,
        content={
            "success": False,
            "error_code": exc.code,
            "error_category": "AUTH" if exc.status in (401, 403, 429) else "BUSINESS",
            "message": exc.message,
            "trace_id": uuid.uuid4().hex,
            "details": None,
        },
    )


async def handle_auth_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AuthError)
    return error_response(exc)


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_ABSOLUTE_SECONDS,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="strict")


def me_view(principal: Principal | None, *, mode: str) -> dict[str, Any]:
    if principal is None:
        return {"auth_required": mode == "deployed", "user": None, "mode": mode}
    return {
        "auth_required": True,
        "mode": mode,
        "user": {
            "id": principal.user_id,
            "username": principal.username,
            "role": principal.role,
            "permissions": sorted(principal.permissions),
            "must_change_password": principal.must_change_password,
            # full, mfa (enter the code next) or enroll (set two-factor up next)
            "stage": principal.stage,
            "totp_enabled": principal.totp_enabled,
        },
    }


def require(permission: str) -> Callable[[Request], Principal]:
    """A route dependency: the signed-in user, if they hold ``permission``."""

    def dependency(request: Request) -> Principal:
        principal = principal_of(request)
        if principal is None:
            raise AuthError(401, "AUTH_REQUIRED", "Sign in to use the playground.")
        if not principal.can(permission):
            raise AuthError(403, "AUTH_FORBIDDEN", "You don't have access to this.")
        return principal

    return dependency


def _str(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise bad_request(f"{key} is required")
    return value


def build_router(
    store: AuthStore,
    *,
    mode_getter: Callable[[], str],
    status_getter: Callable[[], Awaitable[dict[str, Any]]],
) -> APIRouter:
    r = APIRouter()

    # ---- sign in -------------------------------------------------------------------------

    @r.get("/auth/me")
    async def me(request: Request) -> dict[str, Any]:
        return me_view(principal_of(request), mode=mode_getter())

    @r.post("/auth/login")
    async def login(request: Request, body: dict = Body(...)) -> JSONResponse:
        principal, token = await store.login(
            _str(body, "username"),
            _str(body, "password"),
            ip=client_ip(request.scope),
            user_agent=request.headers.get("user-agent", ""),
        )
        response = JSONResponse(me_view(principal, mode=mode_getter()))
        _set_cookie(response, token)
        return response

    @r.post("/auth/logout")
    async def logout(request: Request) -> JSONResponse:
        principal = principal_of(request)
        if principal is not None:
            await store.logout(principal, ip=client_ip(request.scope))
        response = JSONResponse({"ok": True})
        _clear_cookie(response)
        return response

    # ---- two-factor ----------------------------------------------------------------------

    def in_stage(request: Request, stage: str) -> Principal:
        principal = principal_of(request)
        if principal is None or principal.stage != stage:
            raise AuthError(401, "AUTH_REQUIRED", "Sign in again.")
        return principal

    @r.post("/auth/totp/verify")
    async def totp_verify(request: Request, body: dict = Body(...)) -> JSONResponse:
        """Second step of sign-in: a code from the app, or a recovery code."""
        principal, token = await store.totp_verify(
            in_stage(request, MFA), _str(body, "code")[:64], ip=client_ip(request.scope)
        )
        response = JSONResponse(me_view(principal, mode=mode_getter()))
        _set_cookie(response, token)
        return response

    @r.post("/auth/totp/setup")
    async def totp_setup(request: Request) -> dict[str, Any]:
        """A new secret (and otpauth:// link for the QR code) to add to an authenticator app."""
        return await store.totp_setup(in_stage(request, ENROLL))

    @r.post("/auth/totp/enable")
    async def totp_enable(request: Request, body: dict = Body(...)) -> JSONResponse:
        principal, token, codes = await store.totp_enable(
            in_stage(request, ENROLL), _str(body, "code")[:64], ip=client_ip(request.scope)
        )
        response = JSONResponse({**me_view(principal, mode=mode_getter()), "recovery_codes": codes})
        _set_cookie(response, token)
        return response

    @r.get("/auth/totp")
    async def totp_status(
        principal: Principal = Depends(require(permissions.USE_PLAYGROUND)),
    ) -> dict[str, Any]:
        return {
            "enabled": principal.totp_enabled,
            "recovery_codes_left": await store.recovery_codes_left(principal.user_id),
        }

    @r.post("/auth/totp/recovery-codes")
    async def new_recovery_codes(
        request: Request,
        body: dict = Body(...),
        principal: Principal = Depends(require(permissions.USE_PLAYGROUND)),
    ) -> dict[str, Any]:
        codes = await store.regenerate_recovery_codes(
            principal, _str(body, "code")[:64], ip=client_ip(request.scope)
        )
        return {"recovery_codes": codes}

    @r.post("/auth/password")
    async def change_password(
        request: Request,
        body: dict = Body(...),
        principal: Principal = Depends(require(permissions.USE_PLAYGROUND)),
    ) -> JSONResponse:
        current = _str(body, "current_password")
        new = _str(body, "new_password")
        if not await store.verify_current_password(principal.user_id, current):
            await store.audit(
                "password.change", actor=principal.username, ip=client_ip(request.scope), ok=False
            )
            raise AuthError(400, "AUTH_INVALID_CREDENTIALS", "The current password is wrong.")
        if new == current:
            raise bad_request("Pick a new password, not the current one.")
        await store.set_password(
            principal.user_id,
            new,
            must_change_password=False,
            actor=principal.username,
            action="password.change",
            ip=client_ip(request.scope),
            keep_session=principal.session_hash,
        )
        fresh, token = await store.rotate_session(principal)
        response = JSONResponse(me_view(fresh, mode=mode_getter()))
        _set_cookie(response, token)
        return response

    # ---- admin: users --------------------------------------------------------------------

    manage = Depends(require(permissions.MANAGE_USERS))

    @r.get("/admin/users")
    async def list_users(_: Principal = manage) -> dict[str, Any]:
        return {"users": await store.list_users(), "roles": list(permissions.ROLES)}

    @r.post("/admin/users", status_code=201)
    async def create_user(
        request: Request, body: dict = Body(...), principal: Principal = manage
    ) -> dict[str, Any]:
        return await store.create_user(
            _str(body, "username"),
            _str(body, "password"),
            str(body.get("role") or permissions.USER),
            must_change_password=True,
            actor=principal.username,
            ip=client_ip(request.scope),
        )

    @r.patch("/admin/users/{user_id}")
    async def update_user(
        user_id: str, request: Request, body: dict = Body(...), principal: Principal = manage
    ) -> dict[str, Any]:
        role = body.get("role")
        disabled = body.get("disabled")
        if role is not None and not isinstance(role, str):
            raise bad_request("role must be a string")
        if disabled is not None and not isinstance(disabled, bool):
            raise bad_request("disabled must be true or false")
        return await store.update_user(
            user_id, actor=principal, role=role, disabled=disabled, ip=client_ip(request.scope)
        )

    @r.post("/admin/users/{user_id}/reset-password")
    async def reset_password(
        user_id: str, request: Request, body: dict = Body(...), principal: Principal = manage
    ) -> dict[str, Any]:
        if user_id == principal.user_id:
            raise bad_request("Change your own password from your account menu.")
        await store.set_password(
            user_id,
            _str(body, "password"),
            must_change_password=True,
            actor=principal.username,
            action="password.reset",
            ip=client_ip(request.scope),
        )
        return await store.get_user(user_id)

    @r.post("/admin/users/{user_id}/reset-2fa")
    async def reset_two_factor(
        user_id: str, request: Request, principal: Principal = manage
    ) -> dict[str, Any]:
        await store.reset_two_factor(user_id, actor=principal, ip=client_ip(request.scope))
        return await store.get_user(user_id)

    @r.delete("/admin/users/{user_id}", status_code=204)
    async def delete_user(
        user_id: str, request: Request, principal: Principal = manage
    ) -> Response:
        await store.delete_user(user_id, actor=principal, ip=client_ip(request.scope))
        return Response(status_code=204)

    # ---- admin: security -----------------------------------------------------------------

    view_security = Depends(require(permissions.VIEW_SECURITY))

    @r.get("/admin/security")
    async def security(_: Principal = view_security) -> dict[str, Any]:
        return {
            "key": await status_getter(),
            "sessions": await store.active_sessions(),
            "users": await store.count_users(),
        }

    @r.get("/admin/audit")
    async def audit(limit: int = 100, _: Principal = view_security) -> dict[str, Any]:
        return {"events": await store.recent_audit(limit)}

    return r
