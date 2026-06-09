"""Async HTTP fetcher with retries and browser TLS fingerprint.

Uses curl_cffi with Chrome impersonation so Cloudflare-fronted sites don't
block us at the TLS-fingerprint layer (which plain httpx trips on).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from curl_cffi.requests import AsyncSession
from curl_cffi.requests.errors import RequestsError

USER_AGENT = "Fleet-Ops-Scanner/1.0 (+devops@example.com)"
DEFAULT_TIMEOUT_SECONDS = 15.0
IMPERSONATE = "chrome"


@dataclass
class FetchResult:
    url: str
    status: int
    text: str
    ok: bool
    error: str = ""


class Fetcher:
    """Async HTTP GET with retry/backoff and Chrome TLS impersonation.

    Usage:
        async with Fetcher() as f:
            result = await f.get(url)
    """

    def __init__(
        self,
        *,
        max_attempts: int = 3,
        backoff_base: float = 1.0,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._max_attempts = max_attempts
        self._backoff_base = backoff_base
        self._timeout = timeout
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> "Fetcher":
        self._session = AsyncSession(
            timeout=self._timeout,
            impersonate=IMPERSONATE,
            headers={"User-Agent": USER_AGENT},
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def get(self, url: str) -> FetchResult:
        if self._session is None:
            raise RuntimeError("Fetcher must be used as an async context manager")
        last_status = 0
        last_error = ""
        for attempt in range(self._max_attempts):
            try:
                resp = await self._session.get(url, allow_redirects=True)
            except RequestsError as e:
                last_error = f"{type(e).__name__}: {e}"
                last_status = 0
            else:
                last_status = resp.status_code
                if 200 <= resp.status_code < 400:
                    return FetchResult(
                        url=url, status=resp.status_code, text=resp.text, ok=True
                    )
                if resp.status_code < 500:
                    return FetchResult(
                        url=url,
                        status=resp.status_code,
                        text="",
                        ok=False,
                        error=f"HTTP {resp.status_code}",
                    )
                last_error = f"HTTP {resp.status_code}"
            if attempt < self._max_attempts - 1 and self._backoff_base > 0:
                await asyncio.sleep(self._backoff_base * (2**attempt))
        return FetchResult(
            url=url,
            status=last_status,
            text="",
            ok=False,
            error=last_error or "fetch failed",
        )
