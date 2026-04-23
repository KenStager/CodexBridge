"""Entra token provider with expiry-based caching.

Wraps any azure-identity credential (default: AzureCliCredential, chosen over
DefaultAzureCredential for deterministic debugging per PLAN.md §2). Token strings
are held in memory only; never logged, never written to disk.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Protocol

import anyio

DEFAULT_SCOPE = "https://cognitiveservices.azure.com/.default"
REFRESH_SKEW_SECONDS = 120


class _AccessToken(Protocol):
    token: str
    expires_on: int


class _Credential(Protocol):
    def get_token(self, *scopes: str) -> _AccessToken: ...


@dataclass
class _CachedToken:
    value: str
    expires_on: int


class TokenProvider:
    """Caches an Entra token until it is within REFRESH_SKEW_SECONDS of expiry.

    Concurrent callers during a refresh share one underlying credential call.
    """

    def __init__(
        self,
        credential: _Credential | None = None,
        scope: str | None = None,
        *,
        clock: callable = time.time,
    ) -> None:
        self._credential = credential if credential is not None else self._default_credential()
        self._scope = scope or os.environ.get("CODEXBRIDGE_SCOPE", DEFAULT_SCOPE)
        self._clock = clock
        self._cached: _CachedToken | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _default_credential() -> _Credential:
        from azure.identity import AzureCliCredential

        return AzureCliCredential()

    @property
    def credential_class_name(self) -> str:
        return type(self._credential).__name__

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def cached_expires_on(self) -> int | None:
        return self._cached.expires_on if self._cached else None

    async def token(self) -> str:
        if self._fresh():
            return self._cached.value  # type: ignore[union-attr]
        async with self._lock:
            if self._fresh():
                return self._cached.value  # type: ignore[union-attr]
            access = await anyio.to_thread.run_sync(self._credential.get_token, self._scope)
            self._cached = _CachedToken(value=access.token, expires_on=int(access.expires_on))
            return self._cached.value

    def _fresh(self) -> bool:
        if self._cached is None:
            return False
        return self._cached.expires_on - self._clock() > REFRESH_SKEW_SECONDS
