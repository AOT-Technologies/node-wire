#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""
gRPC API authentication (enterprise default: required API key or JWT).

Environment:
  NW_GRPC_API_KEY     — shared secret; passed via metadata key 'authorization' or 'x-api-key'.
  NW_GRPC_API_KEY_SCOPES — scopes for the shared API key (JSON array or comma/space-separated).
  NW_GRPC_JWT_SECRET  — optional HS256 secret; if set, tokens with three segments are verified as JWTs.
  NW_GRPC_AUTH_DISABLED — if ``true``/``1``/``yes``, skip auth (local dev only; do not use in production).

After successful auth, normalized caller identity is stored in a context variable and forwarded
to ``connector.run`` for policy hooks (same shape as REST/MCP).
"""

from __future__ import annotations

import contextvars
import os
from typing import Any, Callable

import grpc

from node_wire_runtime.caller_identity import (
    AuthBusyError,
    CallerIdentity,
    _needs_key_hash,
    api_key_registry_configured,
    verify_bearer_token_and_identity,
)

_grpc_caller_identity_ctx: contextvars.ContextVar[CallerIdentity | None] = contextvars.ContextVar(
    "grpc_caller_identity",
    default=None,
)


def get_grpc_caller_identity() -> CallerIdentity | None:
    """Return caller identity set by :class:`GrpcAuthInterceptor` for the current RPC."""
    return _grpc_caller_identity_ctx.get()


def _truthy(val: str | None) -> bool:
    if val is None:
        return False
    return val.strip().lower() in ("1", "true", "yes", "on")


def _extract_token(metadata: tuple[tuple[str, str], ...]) -> str | None:
    for key, value in metadata:
        k = key.lower()
        if k == "authorization":
            if value.lower().startswith("bearer "):
                return value[7:].strip()
            return value.strip()
        if k == "x-api-key":
            return value.strip()
    return None


def verify_grpc_token_and_identity(
    token: str,
    *,
    api_key: str | None,
    jwt_secret: str | None,
) -> tuple[bool, CallerIdentity | None]:
    """Validate gRPC bearer/API-key token and build caller identity."""
    return verify_bearer_token_and_identity(
        token,
        api_key=api_key,
        jwt_secret=jwt_secret,
        api_key_scopes_env="NW_GRPC_API_KEY_SCOPES",
        api_key_auth_type="grpc_api_key",
    )


def _wrap_unary_handler(
    handler: grpc.RpcMethodHandler,
    identity: CallerIdentity,
) -> grpc.RpcMethodHandler:
    if handler.unary_unary is None:
        return handler

    original = handler.unary_unary

    def wrapped(request: Any, context: grpc.ServicerContext) -> Any:
        token = _grpc_caller_identity_ctx.set(identity)
        try:
            return original(request, context)
        finally:
            _grpc_caller_identity_ctx.reset(token)

    return grpc.unary_unary_rpc_method_handler(
        wrapped,
        request_deserializer=handler.request_deserializer,
        response_serializer=handler.response_serializer,
    )


def _verify_in_worker(
    handler: grpc.RpcMethodHandler,
    verify: Callable[[], CallerIdentity | tuple[grpc.StatusCode, str]],
) -> grpc.RpcMethodHandler:
    """Check the token on the RPC's own thread. ``intercept_service`` runs on the one thread that
    hands out every RPC, so hashing a key there would hold them all up."""

    def identity_or_abort(context: grpc.ServicerContext) -> CallerIdentity:
        result = verify()
        if isinstance(result, tuple):
            context.abort(*result)  # raises
            raise AssertionError("unreachable")
        return result

    if handler.unary_stream is not None:  # health Watch

        def stream(request: Any, context: grpc.ServicerContext) -> Any:
            identity_or_abort(context)
            yield from handler.unary_stream(request, context)

        return grpc.unary_stream_rpc_method_handler(
            stream,
            request_deserializer=handler.request_deserializer,
            response_serializer=handler.response_serializer,
        )

    def unary(request: Any, context: grpc.ServicerContext) -> Any:
        identity = identity_or_abort(context)
        return _wrap_unary_handler(handler, identity).unary_unary(request, context)

    return grpc.unary_unary_rpc_method_handler(
        unary,
        request_deserializer=handler.request_deserializer,
        response_serializer=handler.response_serializer,
    )


class GrpcAuthInterceptor(grpc.ServerInterceptor):
    def intercept_service(
        self,
        continuation: Callable[[grpc.HandlerCallDetails], Any],
        handler_call_details: grpc.HandlerCallDetails,
    ) -> Any:
        if _truthy(os.environ.get("NW_GRPC_AUTH_DISABLED")):
            return continuation(handler_call_details)

        api_key = os.environ.get("NW_GRPC_API_KEY")
        jwt_secret = os.environ.get("NW_GRPC_JWT_SECRET")

        def _abort_with_status(code: grpc.StatusCode, details: str) -> Any:
            def abort(request: Any, context: grpc.ServicerContext) -> None:
                context.abort(code, details)

            return grpc.unary_unary_rpc_method_handler(abort)

        if not api_key and not jwt_secret and not api_key_registry_configured():
            return _abort_with_status(
                grpc.StatusCode.UNAVAILABLE,
                "gRPC API authentication is not configured. Set NW_GRPC_API_KEY "
                "(and optionally NW_GRPC_JWT_SECRET), or set NW_GRPC_AUTH_DISABLED=true "
                "for local development only.",
            )

        token = _extract_token(handler_call_details.invocation_metadata or ())
        if not token:
            return _abort_with_status(grpc.StatusCode.UNAUTHENTICATED, "Authentication required")

        def verify() -> CallerIdentity | tuple[grpc.StatusCode, str]:
            try:
                ok, identity = verify_grpc_token_and_identity(
                    token, api_key=api_key, jwt_secret=jwt_secret
                )
            except AuthBusyError as exc:
                return grpc.StatusCode.RESOURCE_EXHAUSTED, str(exc)
            if not ok or identity is None:
                return grpc.StatusCode.UNAUTHENTICATED, "Invalid API key or token"
            return identity

        if _needs_key_hash(token):
            handler = continuation(handler_call_details)
            # The service has no client-streaming methods: an unknown one is refused unchecked.
            if handler is None or handler.request_streaming:
                return _abort_with_status(
                    grpc.StatusCode.UNAUTHENTICATED, "Invalid API key or token"
                )
            return _verify_in_worker(handler, verify)

        result = verify()
        if isinstance(result, tuple):
            return _abort_with_status(*result)
        identity = result

        handler = continuation(handler_call_details)
        if handler is None:
            return None
        return _wrap_unary_handler(handler, identity)
