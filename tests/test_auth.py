"""Tests for codexbridge.auth.TokenProvider."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from codexbridge.auth import REFRESH_SKEW_SECONDS, TokenProvider


@dataclass
class FakeToken:
    token: str
    expires_on: int


class FakeCredential:
    def __init__(self, sequence: list[FakeToken]) -> None:
        self._sequence = list(sequence)
        self.calls = 0

    def get_token(self, *scopes: str) -> FakeToken:
        self.calls += 1
        return self._sequence.pop(0)


@pytest.mark.asyncio
async def test_cache_hit_when_not_near_expiry() -> None:
    now = 1_000_000
    cred = FakeCredential([FakeToken("tok-1", expires_on=now + 3600)])
    tp = TokenProvider(credential=cred, scope="https://x/.default", clock=lambda: now)

    assert await tp.token() == "tok-1"
    assert await tp.token() == "tok-1"
    assert cred.calls == 1


@pytest.mark.asyncio
async def test_refresh_when_within_skew() -> None:
    now = [1_000_000]
    cred = FakeCredential(
        [
            FakeToken("tok-1", expires_on=now[0] + REFRESH_SKEW_SECONDS + 5),
            FakeToken("tok-2", expires_on=now[0] + 3600),
        ]
    )
    tp = TokenProvider(credential=cred, scope="https://x/.default", clock=lambda: now[0])

    assert await tp.token() == "tok-1"
    # Advance clock into the skew window.
    now[0] += 10
    assert await tp.token() == "tok-2"
    assert cred.calls == 2


@pytest.mark.asyncio
async def test_concurrent_refresh_single_call() -> None:
    now = 1_000_000
    cred = FakeCredential([FakeToken("tok-1", expires_on=now + 3600)])
    tp = TokenProvider(credential=cred, scope="https://x/.default", clock=lambda: now)

    tokens = await asyncio.gather(*(tp.token() for _ in range(8)))

    assert all(t == "tok-1" for t in tokens)
    assert cred.calls == 1


@pytest.mark.asyncio
async def test_scope_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEXBRIDGE_SCOPE", "https://ai.azure.com/.default")
    cred = FakeCredential([FakeToken("tok-1", expires_on=2_000_000)])
    tp = TokenProvider(credential=cred, clock=lambda: 1_000_000)

    assert tp.scope == "https://ai.azure.com/.default"
    await tp.token()


def test_credential_class_name_exposed() -> None:
    cred = FakeCredential([FakeToken("t", expires_on=0)])
    tp = TokenProvider(credential=cred, scope="s")
    assert tp.credential_class_name == "FakeCredential"
