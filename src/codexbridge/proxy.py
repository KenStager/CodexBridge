"""ASGI reverse proxy that sanitizes outbound headers and injects an Entra bearer.

Behavior is defined by PLAN.md §2 MC contingency:
  * strip x-codex-*, x-stainless-*, api-key, inbound Authorization, hop-by-hop
  * inject Authorization: Bearer <entra-token>
  * stream request and response bodies without buffering (SSE pass-through)

The only log site is log_request(); it never receives header values, tokens, or bodies.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from .auth import TokenProvider

logger = logging.getLogger("codexbridge")

HOP_BY_HOP = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)
STRIP_EXACT = frozenset({"authorization", "api-key", "content-length"})
STRIP_PREFIXES = ("x-codex-", "x-stainless-")


def _filter_request_headers(headers) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for name, value in headers.items():
        lname = name.lower()
        if lname in HOP_BY_HOP or lname in STRIP_EXACT:
            continue
        if any(lname.startswith(p) for p in STRIP_PREFIXES):
            continue
        out.append((name, value))
    return out


def _filter_response_headers(headers) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for name, value in headers.items():
        lname = name.lower()
        if lname in HOP_BY_HOP or lname == "content-length":
            continue
        out.append((name, value))
    return out


def log_request(
    *,
    method: str,
    path: str,
    upstream_host: str,
    status: int,
    latency_ms: float,
    credential_class: str,
    token_expires_on: int | None,
) -> None:
    """Single log site for request lines. Takes only non-sensitive fields."""
    logger.info(
        "method=%s path=%s upstream=%s status=%s latency_ms=%.1f credential=%s token_exp=%s",
        method,
        path,
        upstream_host,
        status,
        latency_ms,
        credential_class,
        token_expires_on if token_expires_on is not None else "-",
    )


def build_app(
    upstream_base_url: str,
    token_provider: TokenProvider,
    *,
    client: httpx.AsyncClient | None = None,
) -> Starlette:
    """Build the Starlette ASGI app.

    upstream_base_url should be bare (e.g. https://res.openai.azure.com) with NO /openai/v1 suffix;
    the path from the inbound request is appended verbatim.
    """
    upstream_base_url = upstream_base_url.rstrip("/")
    upstream_host = httpx.URL(upstream_base_url).host

    owned_client = client is None
    active_client = client if client is not None else httpx.AsyncClient(
        timeout=httpx.Timeout(None, connect=10.0)
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned_client:
                await active_client.aclose()

    async def handler(request: Request) -> Response:
        started = time.perf_counter()
        token = await token_provider.token()

        target = httpx.URL(upstream_base_url + request.url.path).copy_with(
            query=request.url.query.encode() if request.url.query else None
        )
        headers = _filter_request_headers(request.headers)
        headers.append(("authorization", f"Bearer {token}"))

        body_iter = None if request.method in ("GET", "HEAD") else request.stream()
        upstream_req = active_client.build_request(
            request.method,
            target,
            headers=headers,
            content=body_iter,
        )
        upstream_resp = await active_client.send(upstream_req, stream=True)

        async def body_iter_out() -> AsyncIterator[bytes]:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk

        latency_ms = (time.perf_counter() - started) * 1000.0
        log_request(
            method=request.method,
            path=request.url.path,
            upstream_host=upstream_host,
            status=upstream_resp.status_code,
            latency_ms=latency_ms,
            credential_class=token_provider.credential_class_name,
            token_expires_on=token_provider.cached_expires_on,
        )

        return StreamingResponse(
            body_iter_out(),
            status_code=upstream_resp.status_code,
            headers=dict(_filter_response_headers(upstream_resp.headers)),
            media_type=upstream_resp.headers.get("content-type"),
            background=BackgroundTask(upstream_resp.aclose),
        )

    routes = [Route("/{path:path}", handler, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])]
    return Starlette(routes=routes, lifespan=lifespan)
