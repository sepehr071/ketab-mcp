import httpx
import pytest
from conftest import page

pytestmark = pytest.mark.anyio
BOOK = "0b3ba174-2519-4d07-84bc-963e51480108"
PUBLISHER = "434e2ccb-58ec-441d-903b-f7e7fcfc65a6"


async def test_multiple_editions_and_pagination(client, api):
    api["/search/شازده کوچولو"] = page("list.html")
    args = {"query": "  شازده   کوچولو  ", "page": 2, "limit": 1}
    data = (await client.call_tool("kib_search", args)).structured_content
    assert data["reported_total"] == 1000 and data["on_page"] == 2
    assert data["next_page"] == 3 and data["next_offset"] == 1
    assert data["editions"] == [
        {
            "id": BOOK,
            "title": "شازده کوچولو",
            "url": f"https://ketab.ir/book/{BOOK}",
            "printing": 11,
            "year": 1364,
            "pages": 116,
            "publisher": "کتاب های جیبی",
        }
    ]
    assert dict(api.calls[0].url.params) == {"PageId": "2", "ActivePage": "2", "Type": "1"}
    second = (await client.call_tool("kib_search", {**args, "offset": 1})).structured_content
    assert second["next_offset"] is None
    assert second["editions"][0]["year"] == 1366 and second["editions"][0]["binding"] == "شومیز"
    assert len(api.calls) == 1


async def test_edition_with_credits(client, api):
    api[f"/book/{BOOK}"] = page("book.html")
    book = (await client.call_tool("kib_book", {"book": BOOK})).structured_content
    assert book["publisher_id"] == PUBLISHER
    assert book["contributors"] == [{"name": "قاضی ، محمد", "role": "مترجم"}]
    assert book["dewey"] == "843.912" and book["published"] == "13640101"
    assert book["subjects"] == ["داستان\u200cهای تخیلی", "ادبیات کودک"]


async def test_alternate_publisher_prefixes(client, api):
    key = "1547eec3-2780-4e13-84f7-02d5f782ad5d"
    api[f"/Publisher/{key}"] = page("prefixes.html")
    data = (await client.call_tool("kib_publisher", {"publisher": key})).structured_content
    assert data["isbn_prefixes"] == ["600-7435", "600-94142", "600-94433", "622-4611"]
    assert data["isbn_prefix"] == data["isbn_prefixes"][0]


async def test_publisher_whitelisted_fields(client, api):
    api[f"/Publisher/{PUBLISHER}"] = page("publisher.html")
    profile = (await client.call_tool("kib_publisher", {"publisher": PUBLISHER})).structured_content
    assert profile["name"] == "کتاب های جیبی" and profile["isbn_prefix"] == "964-303"
    assert profile["licence"] == "8651" and profile["founded"] == 1387
    assert "hidden@" not in str(profile)


@pytest.mark.parametrize(
    ("tool", "prefix", "name"),
    [("kib_author", "author", "قاضی ، محمد"), ("kib_publisher_books", "publisher", "کتاب های جیبی")],
)
async def test_exact_credit_route(client, api, tool, prefix, name):
    api[f"/search/{prefix}/{name}"] = page("list.html")
    results = (await client.call_tool(tool, {"name": name, "page": 2})).structured_content
    assert results["editions"][0]["id"] == BOOK


async def test_empty_and_changed_results(client, api):
    api["/search/none"] = lambda _: httpx.Response(
        200, text='<body><div class="alert-warning"><h5>نتیجه\u200cای یافت نشد</h5></div></body>'
    )
    assert (await client.call_tool("kib_search", {"query": "none"})).structured_content["editions"] == []
    api["/search/changed"] = page("book.html")
    assert (await client.call_tool("kib_search", {"query": "changed"})).is_error
    api["/search/wrongpage"] = page("list.html")
    assert (await client.call_tool("kib_search", {"query": "wrongpage"})).is_error


async def test_input_boundaries(client, api):
    for tool, args in [
        ("kib_book", {"book": "../other"}),
        ("kib_publisher", {"publisher": "abc"}),
        ("kib_author", {"name": ".."}),
        ("kib_search", {"query": " "}),
        ("kib_search", {"query": "a/b"}),
        ("kib_search", {"query": "a", "limit": 0}),
    ]:
        assert (await client.call_tool(tool, args)).is_error
    assert not api.calls
