import httpx
import pytest
from curl_cffi.requests.exceptions import Timeout

from ketab_mcp import http
from ketab_mcp.registry import TOOLS

pytestmark = pytest.mark.anyio


async def test_public_tool_contract(client):
    tools = (await client.list_tools()).tools
    assert {tool.name for tool in tools} == {fn.__name__ for fn, _ in TOOLS}
    assert tools and all(t.annotations.read_only_hint and not t.annotations.destructive_hint for t in tools)


async def test_transport_boundaries(api, monkeypatch):
    with pytest.raises(http.ApiError):
        await http.fetch("//other.invalid/example")
    assert api.calls == []
    with pytest.raises(http.ApiError, match="404"):
        await http.fetch("/missing")
    assert len(api.calls) == 1
    api["/moved"] = lambda _: httpx.Response(302, headers={"location": "https://other.invalid"})
    with pytest.raises(http.ApiError, match="302"):
        await http.fetch("/moved")
    monkeypatch.setattr(http, "MAX_BODY", 3)
    api["/large"] = lambda _: httpx.Response(200, text="oversize")
    with pytest.raises(http.ApiError, match="exceeds"):
        await http.fetch("/large")


async def test_bounded_retries_and_cache(api):
    api["/slow"] = lambda _: httpx.Response(503) if len(api.calls) < 3 else httpx.Response(200, text="ok")
    assert await http.fetch("/slow") == "ok"
    assert await http.fetch("/slow") == "ok"
    assert len(api.calls) == 3
    assert all(call.url.host == "ketab.ir" and call.method == "GET" for call in api.calls)


@pytest.fixture
def delays(monkeypatch):
    delays = []

    async def record_delay(seconds):
        if seconds:
            delays.append(seconds)

    monkeypatch.setattr(http.asyncio, "sleep", record_delay)
    return delays


@pytest.mark.parametrize(("status", "retry"), [(429, "11"), (503, "Sat, 31 Dec 2095 23:59:59 GMT"), (503, "9" * 50)])
async def test_retry_after_over_budget_stops_immediately(api, delays, status, retry):
    api["/busy"] = lambda _: httpx.Response(status, headers={"Retry-After": retry})
    with pytest.raises(http.ApiError, match=f"HTTP {status}.*[Ww]ait"):
        await http.fetch("/busy")
    assert len(api.calls) == 1 and not delays


async def test_retry_after_short_delay_is_honored(api, delays):
    api["/busy"] = lambda _: (
        httpx.Response(503, headers={"Retry-After": "10"}) if len(api.calls) == 1 else httpx.Response(200, text="ok")
    )
    assert await http.fetch("/busy") == "ok"
    assert len(api.calls) == 2 and delays == [10]


async def test_stream_interruption_retries_without_caching_partial_data(api):
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial"
            raise Timeout("timed out")

    api["/stream"] = lambda _: httpx.Response(200, stream=BrokenStream())
    with pytest.raises(http.ApiError, match="Timeout"):
        await http.fetch("/stream")
    assert len(api.calls) == http.MAX_RETRIES + 1
    api["/stream"] = lambda _: httpx.Response(200, text="complete")
    assert await http.fetch("/stream") == "complete"


async def test_single_self_redirect_only(api):
    def redirect(request):
        if request.headers.get("cookie") == "visitor=ok":
            return httpx.Response(200, text="catalogue")
        return httpx.Response(307, headers={"location": str(request.url), "set-cookie": "visitor=ok; path=/; secure"})

    api["/search/book"] = redirect
    assert await http.fetch("/search/book") == "catalogue"
    assert len(api.calls) == 2
    api["/loop"] = lambda request: httpx.Response(307, headers={"location": str(request.url)})
    with pytest.raises(http.ApiError, match="307"):
        await http.fetch("/loop")
    assert len(api.calls) == 4
    api["/external"] = lambda _: httpx.Response(307, headers={"location": "https://other.invalid"})
    with pytest.raises(http.ApiError, match="307"):
        await http.fetch("/external")
    assert len(api.calls) == 5
