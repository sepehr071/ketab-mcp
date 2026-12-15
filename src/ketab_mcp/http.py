"""Read-only HTTP transport for Ketab.ir. No ambient proxies or cross-site redirects."""

import asyncio
import os
import random
import time

import httpx
from curl_cffi import CurlError
from curl_cffi.const import CurlOpt
from httpx_curl_cffi import AsyncCurlTransport
from mcp.server.mcpserver.exceptions import ToolError

SITE = "https://ketab.ir"
MAX_BODY = 8_000_000
MAX_RETRIES = 2
MAX_RETRY_AFTER = 10
CACHE_TTL = 180
JITTER = (0.25, 0.65)
RETRY_DELAY = 0.5
_transport: httpx.AsyncBaseTransport | None = None
_client: httpx.AsyncClient | None = None
_limit: asyncio.Semaphore | None = None
_cache: dict[str, tuple[float, bytes]] = {}


class ApiError(ToolError):
    """The upstream site was unreachable or its response could not be used."""


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Replace the transport for tests and drop loop-bound state."""
    global _client, _limit, _transport
    _client, _limit, _transport = None, None, transport
    _cache.clear()


def _get_client() -> tuple[httpx.AsyncClient, asyncio.Semaphore]:
    global _client, _limit
    if _client is None:
        proxy = os.getenv("KETAB_MCP_PROXY") or None
        _client = httpx.AsyncClient(
            transport=_transport
            or AsyncCurlTransport(
                impersonate="chrome",
                default_headers=True,
                proxy=proxy,
                curl_options={CurlOpt.NOPROXY: "" if proxy else "*"},
                max_connections=4,
            ),
            headers={"Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"},
            timeout=httpx.Timeout(30, connect=10),
            follow_redirects=False,
            trust_env=False,
        )
        _limit = asyncio.Semaphore(2)
    assert _limit is not None
    return _client, _limit


async def fetch(path: str, params: dict | None = None) -> str:
    """Fetch a local path. Retry only transient failures and cache successful reads briefly."""
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise ApiError("Expected a site-relative path.")
    url = httpx.URL(SITE + path, params={k: v for k, v in (params or {}).items() if v is not None})
    key = str(url)
    if (hit := _cache.get(key)) and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1].decode("utf-8-sig", "replace")
    client, limit = _get_client()
    redirected = False
    for attempt in range(MAX_RETRIES + 1):
        wait = RETRY_DELAY * 2**attempt
        try:
            async with limit:
                await asyncio.sleep(random.uniform(*JITTER))
                async with client.stream("GET", url) as response:
                    code = response.status_code
                    if code == 307 and not redirected and attempt < MAX_RETRIES:
                        # The public catalogue can initialise a session by redirecting to the same URL.
                        if response.headers.get("location") == str(url):
                            redirected = True
                            continue
                    if code == 200:
                        body = bytearray()
                        async for part in response.aiter_bytes():
                            body.extend(part)
                            if len(body) > MAX_BODY:
                                raise ApiError("Ketab.ir response exceeds 8 MB.")
                        if not body:
                            raise ApiError("Ketab.ir returned an empty response.")
                        if len(_cache) >= 24:
                            _cache.pop(next(iter(_cache)))
                        _cache[key] = time.monotonic(), bytes(body)
                        return body.decode("utf-8-sig", "replace")
                    retry = response.headers.get("Retry-After")
                    if retry is not None and (code == 429 or code >= 500):
                        delay = retry.strip()
                        if (
                            not delay.isascii()
                            or not delay.isdecimal()
                            or len(delay) > 8
                            or int(delay) > MAX_RETRY_AFTER
                            or attempt == MAX_RETRIES
                        ):
                            raise ApiError(f"HTTP {code}. Please wait and retry later as requested by the site.")
                        wait = max(wait, int(delay))
                    if code != 429 and code < 500 or attempt == MAX_RETRIES:
                        raise ApiError(f"Ketab.ir returned HTTP {code}. Check the input or try again later.")
        except (httpx.RequestError, CurlError) as exc:
            if attempt == MAX_RETRIES:
                raise ApiError(
                    f"Could not reach ketab.ir ({type(exc).__name__}). Check KETAB_MCP_PROXY or retry later."
                ) from exc
        await asyncio.sleep(wait)
    raise AssertionError("unreachable")
