"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from codexbridge.auth import TokenProvider


class StubTokenProvider(TokenProvider):
    """TokenProvider that returns a fixed string without calling any credential."""

    def __init__(self, value: str = "fake-token", expires_on: int = 9_999_999_999) -> None:
        # Intentionally bypass parent __init__; we don't want a real credential.
        self._credential = _NullCredential()
        self._scope = "https://cognitiveservices.azure.com/.default"
        self._clock = lambda: 0
        self._value = value
        self._expires_on = expires_on
        from asyncio import Lock

        self._lock = Lock()
        self._cached = None  # type: ignore[assignment]

    async def token(self) -> str:  # type: ignore[override]
        return self._value

    @property
    def credential_class_name(self) -> str:  # type: ignore[override]
        return "StubCredential"

    @property
    def cached_expires_on(self) -> int | None:  # type: ignore[override]
        return self._expires_on


class _NullCredential:
    def get_token(self, *scopes: str):  # pragma: no cover - defensive
        raise AssertionError("StubTokenProvider should never call credential.get_token")


@pytest.fixture
def stub_token_provider() -> StubTokenProvider:
    return StubTokenProvider()


@pytest.fixture
def upstream_base_url() -> str:
    return "https://example-azure.openai.azure.com"
