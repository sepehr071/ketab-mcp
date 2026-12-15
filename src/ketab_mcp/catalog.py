"""Public edition and publisher records on Ketab.ir."""

import re
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from pydantic import Field

from .http import SITE, ApiError
from .parse import number, term, text
from .parse import page as read_page
from .registry import tool

Page = Annotated[int, Field(ge=1, le=500, description="One-based site page.")]
Offset = Annotated[int, Field(ge=0, le=3000, description="Skip this many editions on the selected page.")]
Limit = Annotated[int, Field(ge=1, le=50, description="Maximum number of editions to return.")]
Name = Annotated[str, Field(min_length=1, max_length=160, description="Exact name and punctuation from the catalogue.")]


def _uuid(link, root):
    if not link:
        return None
    if match := re.fullmatch(rf"/{root}/([a-fA-F0-9-]{{36}})/?", link.get("href", "")):
        try:
            return str(UUID(match[1]))
        except ValueError:
            pass
    return None


def _edition(card):
    key = _uuid(card.select_one("h4.card-title a[href]"), "book")
    if not key:
        return None
    facts = [text(item) for item in card.select(".card-body .my-1:not(.d-none)")]
    publisher = next((x.partition(":")[2].strip() for x in facts if x.startswith("ناشر")), None)
    printing = next((x for x in facts if x.startswith("چاپ")), "")
    pages = next((x for x in facts if "صفحه" in x), "")
    return {
        "id": key,
        "title": text(card, ".card-title"),
        "url": f"{SITE}/book/{key}",
        "publisher": publisher,
        "printing": number(printing.partition("سال")[0]),
        "year": number(printing.partition("سال")[2]),
        "pages": number(pages),
        "binding": pages.partition("صفحه")[2].strip(),
    }


async def _search(prefix, value, page, offset, limit):
    value = term(value)
    if value in (".", "..") or "/" in value or "\\" in value:
        raise ApiError("Use a title or a catalogue name without path separators.")
    path = prefix + quote(value, safe="")
    params = {"PageId": page, "ActivePage": page, "Type": 1} if page > 1 else None
    doc = await read_page(path, params)
    records = [entry for card in doc.select("#topic-book .card") if (entry := _edition(card))]
    if not records:
        if "یافت نشد" in text(doc, ".alert-warning h5"):
            return {"page": page, "editions": [], "on_page": 0, "reported_total": 0}
        raise ApiError("Ketab.ir returned no readable edition list.")
    active = number(text(doc, ".pagination li.active"))
    if active and active != page:
        raise ApiError("The catalogue returned a different page. Try an earlier page.")
    following = doc.select_one('.pagination li:not(.disabled) a[onclick^="ArrowPage(1,"]')
    return {
        "page": page,
        "on_page": len(records),
        "reported_total": number(text(doc, "#topic-book-span")),
        "next_page": page + 1 if following else None,
        "next_offset": offset + limit if len(records) > offset + limit else None,
        "editions": records[offset : offset + limit],
    }


@tool("Search Iran’s book catalogue")
async def kib_search(
    query: Annotated[str, Field(min_length=1, max_length=160, description="Book title or phrase, e.g. شازده کوچولو.")],
    page: Page = 1,
    offset: Offset = 0,
    limit: Limit = 10,
) -> dict:
    """Search Ketab.ir for editions, publisher names and printing years.

    Multiple editions may share a title. Use next_offset on this page before next_page.
    The catalogue can cap the reported total at 1,000.
    """
    return await _search("/search/", query, page, offset, limit)


@tool("Read a bibliographic record")
async def kib_book(book: Annotated[UUID, Field(description="Edition UUID returned by kib_search.")]) -> dict:
    """Read an edition's credits, publisher UUID, subject headings and Dewey code.

    Publication dates are Iranian calendar dates, usually given as YYYYMMDD.
    """
    path = f"/book/{book}"
    doc = await read_page(path)
    fields = {text(node.find_previous_sibling()): text(node) for node in doc.select("div.boldTr")}
    if not text(doc, "h1.card-title") or not fields:
        raise ApiError("No matching book in the Ketab.ir catalogue.")
    publisher = doc.select_one('a[href^="/Publisher/"]')
    creators = [
        {"name": text(a), "role": text(a.parent).partition(":")[0].strip()}
        for a in doc.select('div.boldTr a[href^="/search/author/"]')
    ]
    return {
        "id": str(book),
        "url": SITE + path,
        "title": text(doc, "h1.card-title"),
        "contributors": creators,
        "publisher": text(publisher) or fields.get("ناشر"),
        "publisher_id": _uuid(publisher, "Publisher"),
        "subjects": list(dict.fromkeys(text(node) for node in doc.select("h1 + .card-text small span") if text(node))),
        "published": fields.get("تاریخ نشر"),
        "dewey": fields.get("کد دیویی"),
        "language": fields.get("زبان کتاب"),
        "place": fields.get("محل نشر"),
        "specification": fields.get("مشخصات"),
        "isbn": fields.get("شابک"),
    }


@tool("Browse a contributor’s editions")
async def kib_author(name: Name, page: Page = 1, offset: Offset = 0, limit: Limit = 10) -> dict:
    """Find Ketab.ir editions credited to a contributor, including translations.

    Pass a name such as قاضی ، محمد from kib_book.
    """
    return await _search("/search/author/", name, page, offset, limit)


@tool("Read publisher information")
async def kib_publisher(publisher: Annotated[UUID, Field(description="Publisher UUID from kib_book.")]) -> dict:
    """Read a publishing house's catalogue name, ISBN prefixes and licence information."""
    path = f"/Publisher/{publisher}"
    doc = await read_page(path)
    fields = {text(node.find_previous_sibling()): text(node) for node in doc.select("table tr td.boldTr")}
    if not fields or not text(doc, "h1.card-title"):
        raise ApiError("No matching Ketab.ir publisher.")
    prefixes = re.findall(r"\d+(?:-\d+)+", fields.get("شناسه شابک", ""))
    return {
        "id": str(publisher),
        "url": SITE + path,
        "name": text(doc, "h1.card-title"),
        "location": fields.get("استان - شهرستان"),
        "founded": number(fields.get("تاریخ تاسیس", "")),
        "isbn_prefix": prefixes[0] if prefixes else None,
        "isbn_prefixes": prefixes,
        "licence": fields.get("شماره پروانه نشر"),
        "last_updated": fields.get("تاریخ آخرین روزآوری اطلاعات"),
    }


@tool("Browse a publisher’s editions")
async def kib_publisher_books(name: Name, page: Page = 1, offset: Offset = 0, limit: Limit = 10) -> dict:
    """Find books attributed to the publisher using its exact catalogue name."""
    return await _search("/search/publisher/", name, page, offset, limit)
