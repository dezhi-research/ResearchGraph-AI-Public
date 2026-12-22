"""Bounded UTF-8 Atom parsing. This module has no persistence or network access."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from xml.etree import ElementTree as ET

from pydantic import HttpUrl

from ..schemas import PaperSnapshot

MAX_BYTES = 8 * 1024 * 1024
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
SEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
_ID = re.compile(
    r"https?://(?:www\.|export\.)?arxiv\.org/abs/"
    r"(?P<base>(?:[0-9]{4}\.[0-9]{4,5}|[a-zA-Z][a-zA-Z0-9.-]{0,63}/[0-9]{7}))"
    r"(?:v(?P<version>[1-9][0-9]{0,8}))?"
)


class FeedError(ValueError):
    """Failure with a static diagnostic code, never the remote error body."""


@dataclass(frozen=True)
class Page:
    papers: tuple[PaperSnapshot, ...]
    raw_count: int
    total: int | None
    invalid_dates: int
    fetched_at: datetime


def _text(node: ET.Element, name: str) -> str | None:
    return (node.findtext(ATOM + name) or "").strip() or None


def _has_error(node: ET.Element) -> bool:
    """An explicit API error URI or element takes precedence over article metadata."""
    return any("/api/errors" in (tag.text or "") for tag in node.findall(ATOM + "id")) or any(
        child.tag.rsplit("}", 1)[-1] == "error" for child in node
    )


def parse_atom(body: bytes, fetched_at: datetime, *, limit: int = MAX_BYTES) -> Page:
    """Preserve absent fields, reject dangerous markup before invoking the XML parser."""
    if len(body) > limit:
        raise FeedError("body_limit")
    try:
        text = body.decode("utf-8-sig")
        if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
            raise FeedError("unsafe_xml")
        root = ET.fromstring(text)
    except (UnicodeError, ET.ParseError) as exc:
        raise FeedError("invalid_xml") from exc
    if root.tag != ATOM + "feed" or (_text(root, "title") or "").casefold() == "error":
        raise FeedError("invalid_feed")
    total = root.findtext(SEARCH + "totalResults")
    if total is not None and not re.fullmatch(r"[0-9]{1,12}", total.strip()):
        raise FeedError("invalid_total")
    entries = root.findall(ATOM + "entry")
    if _has_error(root):
        raise FeedError("feed_error")
    if any(
        child.tag.split("}")[-1] == "entry" and child.tag != ATOM + "entry" for child in root
    ):
        raise FeedError("invalid_namespace")
    papers = []
    invalid_dates = 0
    for entry in entries:
        identifier = _text(entry, "id") or ""
        title = _text(entry, "title")
        match = _ID.fullmatch(identifier)
        if _has_error(entry) or (not match and (title or "").casefold() == "error"):
            raise FeedError("error_entry")
        if not match:
            continue
        base, version = match.groups()
        dates = []
        for name in ("published", "updated"):
            raw = _text(entry, name)
            date = None
            if raw:
                try:
                    parsed = datetime.fromisoformat(raw)
                    if parsed.tzinfo is None:
                        raise ValueError
                    date = parsed.astimezone(UTC)
                except (ValueError, OverflowError):
                    invalid_dates += 1
            dates.append(date)
        authors = tuple(
            name for a in entry.findall(ATOM + "author") if (name := _text(a, "name"))
        )
        categories = tuple(
            dict.fromkeys(
                term
                for c in entry.findall(ATOM + "category")
                if (term := c.get("term", "").strip())
            )
        )
        suffix = base + ("v" + version if version else "")
        abstract = entry.findtext(ATOM + "summary")
        papers.append(
            PaperSnapshot(
                source="arxiv",
                paper_id=base,
                version_no=int(version) if version else None,
                title=" ".join(title.split()) if title else None,
                authors=authors,
                abstract=abstract if abstract and abstract.strip() else None,
                published_at=dates[0],
                updated_at=dates[1],
                categories=categories,
                doi=(entry.findtext(ARXIV + "doi") or "").strip() or None,
                paper_url=HttpUrl("https://arxiv.org/abs/" + suffix),
                pdf_url=HttpUrl("https://arxiv.org/pdf/" + suffix),
                fetched_at=fetched_at,
            )
        )
    return Page(
        tuple(papers),
        len(entries),
        int(total) if total is not None else None,
        invalid_dates,
        fetched_at,
    )
