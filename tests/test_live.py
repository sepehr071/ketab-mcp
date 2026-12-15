import pytest

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_ketab_catalogue(client):
    search = (await client.call_tool("kib_search", {"query": "شازده کوچولو"})).structured_content
    assert search["reported_total"] >= 10 and "شازده" in search["editions"][0]["title"]
    book = (await client.call_tool("kib_book", {"book": "0b3ba174-2519-4d07-84bc-963e51480108"})).structured_content
    assert book["dewey"] == "843.912" and book["published"] == "13640101"
    name = next(person["name"] for person in book["contributors"] if person["role"] == "مترجم")
    credits = (await client.call_tool("kib_author", {"name": name})).structured_content
    assert credits["editions"]
    publisher = (await client.call_tool("kib_publisher", {"publisher": book["publisher_id"]})).structured_content
    assert publisher["name"] == book["publisher"] and publisher["isbn_prefix"] == "964-303"
    editions = (await client.call_tool("kib_publisher_books", {"name": publisher["name"]})).structured_content[
        "editions"
    ]
    assert any(row["publisher"] == publisher["name"] for row in editions)
