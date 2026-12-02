"""Step 1 - FETCH: turn a source's listing page or feed into a list of items.

An "item" is one document we might want: its web address, title and date.
Each `kind` in sources.yaml has one function here.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import feedparser
from bs4 import BeautifulSoup

from .config import Source

# Kenya Law document addresses carry their own date, e.g.
#   /akn/ke/judgment/keca/2026/198/eng@2026-02-06
#   /akn/ke/officialGazette/2025-08-25/179/eng@2025-08-25
AKN_RE = re.compile(r"^/akn/ke/(judgment|officialGazette)/[^\s\"'#?]+?@(\d{4}-\d{2}-\d{2})/?$")


@dataclass
class Item:
    source_id: str
    url: str
    title: str
    published_on: dt.date | None = None
    inline_html: str | None = None   # some feeds include the full text already


FOLDER_DATE_RE = re.compile(r"/(20\d\d)[-/](0[1-9]|1[0-2])/")


def _date_from_path(url: str) -> dt.date | None:
    """Upload folders like /files/2026-11/ or /uploads/2026/08/ give the month."""
    m = FOLDER_DATE_RE.search(urlparse(url).path)
    return dt.date(int(m.group(1)), int(m.group(2)), 1) if m else None


MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
TITLE_DATE_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r"),?\s+(20\d\d)\b", re.I)


def _date_from_title(title: str) -> dt.date | None:
    """Parliament titles carry the sitting date: 'The Hansard - Thursday,
    12 November 2026', 'Thursday, 12th November, 2026 at 2.30 p.m.',
    'STATEMENTS TRACKER AS AT THURSDAY, 22ND OCTOBER 2026'."""
    m = TITLE_DATE_RE.search(title or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    except ValueError:
        return None


GENERIC_TITLE_RE = re.compile(r"^(view|download|view\s*/\s*download|read more|click here|pdf)$", re.I)


def _title_from_file(url: str) -> str:
    from urllib.parse import unquote
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    return " ".join(re.sub(r"[-_]+", " ", name).split()) or url


class LayoutChanged(ValueError):
    """The page no longer has the area (link_scope) we read links from."""


def _date(s: str | None) -> dt.date | None:
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def kenyalaw_listing(src: Source, html: str, base_url: str) -> list[Item]:
    soup = BeautifulSoup(html, "lxml")
    items: dict[str, Item] = {}
    for a in soup.find_all("a", href=True):
        path = urlparse(urljoin(base_url, a["href"])).path
        m = AKN_RE.match(path)
        if not m:
            continue
        url = urljoin("https://new.kenyalaw.org", path)
        title = " ".join(a.get_text(" ", strip=True).split())
        if not title or url in items:
            continue
        items[url] = Item(src.id, url, title, _date(m.group(2)))
    ordered = sorted(items.values(), key=lambda i: (i.published_on or dt.date.min), reverse=True)
    return ordered[: src.max_items]


def rss(src: Source, body: str, base_url: str) -> list[Item]:
    feed = feedparser.parse(body)
    out = []
    for e in feed.entries[: src.max_items]:
        published = None
        if getattr(e, "published_parsed", None):
            published = dt.date(*e.published_parsed[:3])
        content = None
        if getattr(e, "content", None):
            content = e.content[0].get("value")
        out.append(Item(src.id, e.link, e.get("title", "").strip(), published,
                        content or e.get("summary")))
    return out


def wordpress_api_url(src: Source) -> str:
    base = src.url.rstrip("/") + "/"
    return urljoin(base, f"wp-json/wp/v2/posts?per_page={src.max_items}&_fields=date,link,title,content")


def wordpress(src: Source, body: str, base_url: str) -> list[Item]:
    posts = json.loads(body)
    out = []
    for p in posts:
        title = BeautifulSoup(p["title"]["rendered"], "lxml").get_text(" ", strip=True)
        out.append(Item(src.id, p["link"], title, _date(p.get("date")),
                        p.get("content", {}).get("rendered")))
    return out


def html_links(src: Source, html: str, base_url: str) -> list[Item]:
    """Collect document links from a page.

    `link_scope` is a CSS selector for the part of the page that holds the
    real list (every match is searched, in page order). If the selector
    matches nothing, the site's layout has changed: we stop with an error
    so the source shows Down, rather than quietly reading the whole page
    and picking up menus and "latest documents" boxes from elsewhere.
    """
    if not src.link_pattern:
        raise ValueError(f"{src.id}: html_links needs link_pattern")
    pat = re.compile(src.link_pattern, re.I)
    soup = BeautifulSoup(html, "lxml")
    if src.link_scope:
        scopes = soup.select(src.link_scope)
        if not scopes:
            raise LayoutChanged(
                f"{src.id}: the page layout has changed (could not find '{src.link_scope}'). "
                f"Update link_scope in sources.yaml.")
    else:
        scopes = [soup]
    out, seen = [], set()
    for scope in scopes:
        for a in scope.find_all("a", href=True):
            url = urljoin(base_url, a["href"].strip())
            if not pat.search(url) or url in seen:
                continue
            seen.add(url)
            title = " ".join(a.get_text(" ", strip=True).split())
            if not title or GENERIC_TITLE_RE.match(title):    # "VIEW/DOWNLOAD", "Download"
                title = _title_from_file(url)
            out.append(Item(src.id, url, title, _date_from_title(title) or _date_from_path(url)))
            if len(out) >= src.max_items:
                return out
    if src.link_scope and not out:
        raise LayoutChanged(
            f"{src.id}: the page area '{src.link_scope}' is there, but it has no links matching "
            f"link_pattern. The site may have changed. Update sources.yaml.")
    return out


PARSERS = {
    "kenyalaw_listing": kenyalaw_listing,
    "rss": rss,
    "wordpress": wordpress,
    "html_links": html_links,
}


def listing_url(src: Source, today: dt.date | None = None) -> str:
    if src.kind == "wordpress":
        return wordpress_api_url(src)
    return src.resolved_url(today)


def list_items(src: Source, web, today: dt.date | None = None, allow=None) -> list[Item]:
    if src.kind not in PARSERS:
        raise ValueError(f"{src.id}: unknown kind '{src.kind}'")
    url = listing_url(src, today)
    resp = web.get(url, allow=allow)
    if resp.status != 200:
        raise ConnectionError(f"{src.id}: listing returned HTTP {resp.status} ({url})")
    return PARSERS[src.kind](src, resp.text, resp.url)
