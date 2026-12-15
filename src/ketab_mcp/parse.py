"""Small parsers shared by the public Ketab.ir tools."""

import re

from bs4 import BeautifulSoup
from mcp.server.mcpserver.exceptions import ToolError

from .http import ApiError, fetch

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def clean(value: str) -> str:
    return " ".join(value.translate(_DIGITS).split())


def text(node, selector: str = "") -> str:
    if selector and node:
        node = node.select_one(selector)
    return clean(node.get_text(" ", strip=True)) if node else ""


def number(value: str) -> int | None:
    match = re.search(r"\d+", clean(value).replace(",", "").replace("٬", ""))
    return int(match[0]) if match else None


def term(query: str) -> str:
    value = " ".join(query.split())
    if not value:
        raise ToolError("Enter a non-empty search query.")
    return value


async def page(path: str, params: dict | None = None) -> BeautifulSoup:
    soup = BeautifulSoup(await fetch(path, params), "html.parser")
    if not soup.select_one("body"):
        raise ApiError("Expected a Ketab.ir page.")
    return soup
