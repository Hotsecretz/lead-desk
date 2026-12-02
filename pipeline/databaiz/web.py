"""Polite HTTP: identifies itself, waits between requests, retries, caps size.

Government sites are slow and sometimes down. This module makes sure the
pipeline (a) never hammers a site, (b) gives up cleanly instead of hanging,
and (c) never downloads a file bigger than the cap.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import requests
from urllib.parse import urljoin


@dataclass
class Response:
    url: str
    status: int
    content: bytes
    content_type: str
    location: str | None = None

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


class TooLarge(Exception):
    pass


class Blocked(Exception):
    """A page (or a redirect or PDF it leads to) that we may not fetch."""


class Web:
    def __init__(self, contact_email: str, delay: float = 2.0, timeout: int = 45,
                 max_bytes: int = 40 * 1024 * 1024, retries: int = 2):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = (
            f"LeadDesk/1.0 (newsroom research tool; contact: {contact_email})"
        )
        self.delay = delay
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.retries = retries
        self._last = 0.0

    def _wait(self) -> None:
        gap = time.monotonic() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.monotonic()

    def get(self, url: str, max_bytes: int | None = None, allow=None) -> Response:
        """Fetch a URL. Redirects are followed one hop at a time, and if
        `allow` is given, every hop is checked with allow(url) first (it
        returns a reason to refuse, or None)."""
        for _hop in range(6):
            if allow:
                reason = allow(url)
                if reason:
                    raise Blocked(reason)
            resp = self._get_once(url, max_bytes)
            if resp.status in (301, 302, 303, 307, 308) and resp.location:
                url = urljoin(url, resp.location)
                continue
            return resp
        raise ConnectionError(f"Too many redirects starting from {url}")

    def _get_once(self, url: str, max_bytes: int | None = None) -> Response:
        cap = max_bytes or self.max_bytes
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            self._wait()
            try:
                with self.session.get(url, timeout=self.timeout, stream=True, allow_redirects=False) as r:
                    declared = int(r.headers.get("Content-Length") or 0)
                    if declared and declared > cap:
                        raise TooLarge(f"{url} is {declared} bytes (cap {cap})")
                    chunks, size = [], 0
                    for chunk in r.iter_content(64 * 1024):
                        size += len(chunk)
                        if size > cap:
                            raise TooLarge(f"{url} exceeded {cap} bytes")
                        chunks.append(chunk)
                    if r.status_code >= 500 and attempt < self.retries:
                        last_err = RuntimeError(f"HTTP {r.status_code}")
                        time.sleep(3 * (attempt + 1))
                        continue
                    return Response(r.url, r.status_code, b"".join(chunks),
                                    r.headers.get("Content-Type", ""), r.headers.get("Location"))
            except TooLarge:
                raise
            except requests.RequestException as e:
                last_err = e
                time.sleep(3 * (attempt + 1))
        raise ConnectionError(f"Could not fetch {url}: {last_err}")


class FixtureWeb:
    """Stands in for Web during tests: serves saved files instead of the internet."""

    def __init__(self, mapping: dict[str, tuple[bytes, str]]):
        self.mapping = mapping
        self.requested: list[str] = []

    def get(self, url: str, max_bytes: int | None = None, allow=None) -> Response:
        for _hop in range(6):
            if allow:
                reason = allow(url)
                if reason:
                    raise Blocked(reason)
            self.requested.append(url)
            if url not in self.mapping:
                return Response(url, 404, b"not found", "text/plain")
            body, ctype = self.mapping[url]
            if ctype == "REDIRECT":                  # test helper: body is the target
                url = body.decode()
                continue
            if max_bytes and len(body) > max_bytes:
                raise TooLarge(url)
            return Response(url, 200, body, ctype)
        raise ConnectionError("Too many redirects")
