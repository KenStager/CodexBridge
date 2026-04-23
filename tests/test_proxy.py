"""Tests for codexbridge.proxy."""

from __future__ import annotations

import asyncio
import hashlib

import httpx
import pytest
import respx

from codexbridge.proxy import build_app


async def _mk_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://proxy.local")


@pytest.mark.asyncio
async def test_strips_sensitive_and_codex_headers_injects_bearer(
    stub_token_provider, upstream_base_url
) -> None:
    app = build_app(upstream_base_url, stub_token_provider)

    async with respx.mock(assert_all_called=True) as mock:
        captured: dict = {}

        def _capture(request: httpx.Request) -> httpx.Response:
            captured["headers"] = dict(request.headers)
            return httpx.Response(200, json={"ok": True})

        mock.post(f"{upstream_base_url}/openai/v1/responses").mock(side_effect=_capture)

        async with await _mk_client(app) as c:
            r = await c.post(
                "/openai/v1/responses",
                headers={
                    "X-Codex-Installation-Id": "abc",
                    "x-codex-turn-state": "t",
                    "X-Stainless-Foo": "y",
                    "api-key": "should-not-leak",
                    "Authorization": "Bearer inbound-should-die",
                    "Content-Type": "application/json",
                },
                json={"model": "dep", "input": "ping"},
            )
            assert r.status_code == 200

        h = {k.lower(): v for k, v in captured["headers"].items()}
        assert h.get("authorization") == "Bearer fake-token"
        for forbidden in ("x-codex-installation-id", "x-codex-turn-state", "x-stainless-foo", "api-key"):
            assert forbidden not in h, f"{forbidden} was not stripped"
        assert h.get("content-type", "").startswith("application/json")


@pytest.mark.asyncio
async def test_sse_pass_through_preserves_chunk_boundaries(
    stub_token_provider, upstream_base_url
) -> None:
    app = build_app(upstream_base_url, stub_token_provider)
    chunks = [b"data: a\n\n", b"data: b\n\n", b"data: c\n\n"]

    async def sse_body():
        for ch in chunks:
            yield ch

    async with respx.mock(assert_all_called=True) as mock:
        mock.post(f"{upstream_base_url}/openai/v1/responses").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=httpx.AsyncByteStream() if False else _IterStream(chunks),
            )
        )

        async with await _mk_client(app) as c:
            async with c.stream("POST", "/openai/v1/responses", json={}) as resp:
                assert resp.status_code == 200
                assert resp.headers["content-type"] == "text/event-stream"
                received = []
                async for chunk in resp.aiter_raw():
                    if chunk:
                        received.append(chunk)
        assert b"".join(received) == b"".join(chunks)


class _IterStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self):
        for ch in self._chunks:
            yield ch

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_path_and_query_preserved(stub_token_provider, upstream_base_url) -> None:
    app = build_app(upstream_base_url, stub_token_provider)

    async with respx.mock(assert_all_called=True) as mock:
        seen: dict = {}

        def _capture(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={})

        mock.get(f"{upstream_base_url}/openai/v1/models").mock(side_effect=_capture)

        async with await _mk_client(app) as c:
            r = await c.get("/openai/v1/models?limit=2&foo=bar")
            assert r.status_code == 200

        assert seen["url"].endswith("/openai/v1/models?limit=2&foo=bar")


@pytest.mark.asyncio
async def test_post_body_streams_unchanged(stub_token_provider, upstream_base_url) -> None:
    app = build_app(upstream_base_url, stub_token_provider)
    payload = b'{"model":"dep","input":"' + (b"x" * 4096) + b'"}'
    expected_hash = hashlib.sha256(payload).hexdigest()

    async with respx.mock(assert_all_called=True) as mock:
        seen: dict = {}

        def _capture(request: httpx.Request) -> httpx.Response:
            seen["hash"] = hashlib.sha256(request.content).hexdigest()
            return httpx.Response(200)

        mock.post(f"{upstream_base_url}/openai/v1/responses").mock(side_effect=_capture)

        async with await _mk_client(app) as c:
            r = await c.post(
                "/openai/v1/responses",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
            assert r.status_code == 200

        assert seen["hash"] == expected_hash


@pytest.mark.asyncio
async def test_non_stream_json_pass_through(stub_token_provider, upstream_base_url) -> None:
    app = build_app(upstream_base_url, stub_token_provider)

    async with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{upstream_base_url}/openai/v1/models").mock(
            return_value=httpx.Response(
                418, json={"hello": "world"}, headers={"x-azure-id": "abc"}
            )
        )

        async with await _mk_client(app) as c:
            r = await c.get("/openai/v1/models")
            assert r.status_code == 418
            assert r.json() == {"hello": "world"}
            assert r.headers.get("x-azure-id") == "abc"
