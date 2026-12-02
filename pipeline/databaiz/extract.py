"""Step 2 - EXTRACT: turn a fetched page or PDF into plain text.

PDF text keeps page markers like  [[page 4]]  so that the pipeline (not the
AI) can work out which page a quote came from.
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import logging

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)   # damaged-but-readable PDFs are common; keep the log readable

PAGE_MARK = re.compile(r"\[\[page (\d+)\]\]")


@dataclass
class Extracted:
    text: str
    method: str              # 'html', 'pdf-text', 'none'
    sha256: str
    bytes: int
    content_type: str
    file_url: str | None = None
    pages: int | None = None
    note: str | None = None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        tag.decompose()
    main = (soup.select_one(".content__akn") or soup.select_one("#document_content")
            or soup.select_one("article") or soup.select_one("main") or soup.body or soup)
    text = main.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text)


def pdf_to_text(data: bytes) -> tuple[str, int]:
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        parts.append(f"[[page {i}]]\n{t.strip()}")
    return "\n\n".join(parts), len(reader.pages)


def has_text_layer(text: str, pages: int) -> bool:
    """Scanned PDFs give (almost) no text. Fewer than ~25 letters per page
    on average means there is no usable text layer."""
    letters = sum(ch.isalpha() for ch in PAGE_MARK.sub("", text))
    return letters >= 25 * max(pages, 1)


def find_pdf_link(html: str, base_url: str) -> str | None:
    """Kenya Law pages that display a PDF say so in data-pdf; other sites
    usually just link to it."""
    soup = BeautifulSoup(html, "lxml")
    holder = soup.select_one("[data-pdf]")
    if holder and holder.get("data-pdf"):
        return urljoin(base_url, holder["data-pdf"])
    return None


def is_pdf(resp) -> bool:
    return "pdf" in (resp.content_type or "").lower() or resp.content[:5] == b"%PDF-"


def extract(url: str, web, max_pdf_bytes: int, inline_html: str | None = None, allow=None) -> Extracted:
    """`allow(url)` is the permission gate; it is applied to the page, every
    redirect, and any PDF the page points to."""
    if inline_html:      # e.g. WordPress API already gave us the article body
        text = html_to_text(f"<article>{inline_html}</article>")
        data = inline_html.encode()
        return Extracted(text, "html", sha256(data), len(data), "text/html")

    resp = web.get(url, max_bytes=max_pdf_bytes, allow=allow)
    if resp.status != 200:
        raise ConnectionError(f"HTTP {resp.status} for {url}")
    if is_pdf(resp):
        text, pages = pdf_to_text(resp.content)
        method = "pdf-text" if has_text_layer(text, pages) else "none"
        note = None if method != "none" else "PDF has no text layer (scanned). Needs OCR."
        return Extracted(text, method, sha256(resp.content), len(resp.content),
                         resp.content_type, url, pages, note)

    html = resp.text
    pdf_url = find_pdf_link(html, resp.url)
    if pdf_url:
        pdf = web.get(pdf_url, max_bytes=max_pdf_bytes, allow=allow)
        if pdf.status == 200 and is_pdf(pdf):
            text, pages = pdf_to_text(pdf.content)
            method = "pdf-text" if has_text_layer(text, pages) else "none"
            return Extracted(text, method, sha256(pdf.content), len(pdf.content),
                             pdf.content_type, pdf_url, pages,
                             None if method != "none" else "PDF has no text layer (scanned). Needs OCR.")
    text = html_to_text(html)
    return Extracted(text, "html", sha256(resp.content), len(resp.content), resp.content_type)


def page_of(text: str, position: int) -> int | None:
    """Which [[page N]] marker comes before this position?"""
    page = None
    for m in PAGE_MARK.finditer(text):
        if m.start() > position:
            break
        page = int(m.group(1))
    return page
