"""Step 5 - VERIFY: the computer checks the AI's work before an editor sees it.

This is ladder level 2 ("Extraction is verbatim"). It is plain string
matching, so it cannot be fooled by a confident-sounding model:
  - the quote must appear in the document (after tidying spaces and
    curly quotes, nothing else). PDF text often has stray spaces inside
    words ("pension c ontributions", "The C ommittee"), so a second pass
    compares with ALL spaces removed: every letter, digit and punctuation
    mark must still match, in the same order. Found that way, the result
    says quote_match = "spacing";
  - every figure the model used must appear in the document.
The pipeline also works out the page number itself from [[page N]] markers.
"""
from __future__ import annotations

import re
import unicodedata

from .extract import PAGE_MARK

_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                        " ": " ", " ": " ", " ": " "})


def normalise(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_TRANS)
    s = PAGE_MARK.sub(" ", s)
    s = re.sub(r"-\s*\n\s*", "", s)          # words split across lines: "acqui-\nsition"
    return re.sub(r"\s+", " ", s).strip().lower()


def locate_quote(quote: str, text: str) -> tuple[bool, int | None]:
    """Is the quote in the document, and on which page?

    Searches page by page (PDFs carry [[page N]] markers), then the whole
    text, so quotes that run across a page break are still found.
    """
    found, page, _how = match_quote(quote, text)
    return found, page


def _squash(s: str) -> str:
    """normalise() and then remove every space: only for the second pass."""
    return re.sub(r"\s+", "", s)


def match_quote(quote: str, text: str) -> tuple[bool, int | None, str | None]:
    """(found, page, how). how is "exact" (spaces tidied) or "spacing" (found
    only when spaces are ignored, because the PDF text breaks words)."""
    q = normalise(quote).strip(" .\"'")
    if len(q) < 15:
        return False, None, None
    marks = list(PAGE_MARK.finditer(text))
    pages = [(int(m.group(1)), normalise(text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))]))
             for i, m in enumerate(marks)]
    whole = normalise(text)
    for how, qq, conv in (("exact", q, lambda x: x), ("spacing", _squash(q), _squash)):
        for page, ptext in pages:
            if qq in conv(ptext):
                return True, page, how
        if qq in conv(whole):
            return True, None, how
    return False, None, None


# A number: digits with optional thousands groups (",123") and decimals,
# optionally followed by a scale word. A comma only counts as a thousands
# separator when exactly three digits follow, so "1,2,3" is three numbers.
# A number after a full stop counts ("No.228(4)", "Cap.36"), unless a digit
# comes before that full stop (then it is the decimal part of "2.5").
NUM_RE = re.compile(r"(?<!\d)(?<!\d\.)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?!\d)(\s*(million|billion|trillion|bn)\b)?")
MULT = {"million": 10**6, "billion": 10**9, "trillion": 10**12, "bn": 10**9}
CURRENCY_RE = re.compile(r"\b(kes|kshs?|sh|usd)\.?\s*$")


def _value(intpart: str, dec: str | None, scale: str | None) -> str:
    """Plain-digit value: ('480', None, 'million') -> '480000000'; ('2', '.5', 'billion') -> '2500000000'."""
    from decimal import Decimal
    v = Decimal(intpart.replace(",", "") + (dec or ""))
    if scale:
        v *= MULT[scale]
    v = v.normalize()
    return format(v, "f")


def numbers_in(text: str) -> set[str]:
    """Every number in the text as a plain value. '480 million' -> '480000000'.
    A number with a scale word is ONLY stored at its full value, so
    'KES 480 million' does not make a bare '480' look present."""
    out = set()
    for m in NUM_RE.finditer(text):
        out.add(_value(m.group(1), m.group(2), m.group(4)))
    return out


def figure_present(fig: str, norm_text: str, doc_numbers: set[str] | None = None) -> bool:
    """True only if every number in the figure appears in the document at the
    same full value: '21' does not match '214', 'KES 214 billion' does not
    match '214 days', 'KES 48,000,000' does not match 'KES 480,000,000'.
    Figures without digits ('three', 'thirty days') must appear as whole words."""
    f = normalise(fig)
    if not f:
        return True
    doc_numbers = doc_numbers if doc_numbers is not None else numbers_in(norm_text)
    found_any = False
    for m in NUM_RE.finditer(f):
        found_any = True
        if _value(m.group(1), m.group(2), m.group(4)) not in doc_numbers:
            return False
    if found_any:
        return True
    return re.search(r"(?<!\w)" + re.escape(f) + r"(?!\w)", norm_text) is not None


# Figures to check in the headline and summary even if the AI did not list
# them: amounts with a currency or scale word (any size) and plain numbers of
# two or more digits.
HEADLINE_FIG_RE = re.compile(
    r"(?:\b(?:KES|Kshs?|Sh|USD)\.?\s?)?(?<![\d.,])\d[\d,]*(?:\.\d+)?(?:\s*(?:million|billion|trillion|bn)\b)?", re.I)


def headline_figures(text: str) -> list[str]:
    out = []
    for m in HEADLINE_FIG_RE.finditer(text):
        f = m.group(0).strip().rstrip(",.")
        digits = re.sub(r"\D", "", f)
        has_unit = bool(re.search(r"[a-z]", f, re.I))
        if len(digits) >= 2 or has_unit:
            out.append(f)
    return out


TIME_OR_YEAR_RE = re.compile(r"^(?:\d{1,2}[.:]\d{2}(?:\s*[ap]\.?m\.?)?|(?:19|20)\d\d)$", re.I)


def _from_title(fig: str, context: str) -> bool:
    """A figure the document body lacks may come from the publisher's title,
    but ONLY if the figure is itself a clock time ("2.30") or a year ("2026").
    Counts and amounts must be in the body: a title's "12 November" must not
    vouch for "12 MPs walk out"."""
    f = normalise(fig)
    if not context or not TIME_OR_YEAR_RE.match(f):
        return False
    return re.search(r"(?<![\d.])" + re.escape(f) + r"(?![\d])", normalise(context)) is not None


def check(lead: dict, document_text: str, context: str = "") -> dict:
    """`context` is the publisher's title for the document. See _from_title."""
    norm = normalise(document_text)
    doc_numbers = numbers_in(norm)
    found, page, how = match_quote(lead.get("quote", ""), document_text) if lead.get("quote") else (False, None, None)
    figures = [{"figure": f, "found": figure_present(f, norm, doc_numbers)} for f in lead.get("figures", [])]
    # Figures that appear in the headline/summary but were not declared are checked too.
    declared = {normalise(f) for f in lead.get("figures", [])}
    for f in headline_figures(f"{lead.get('headline', '')} {lead.get('summary', '')}"):
        if normalise(f) not in declared and not any(normalise(f) in d for d in declared):
            figures.append({"figure": f, "found": figure_present(f, norm, doc_numbers), "undeclared": True})
    for x in figures:
        if not x["found"] and _from_title(x["figure"], context):
            x["found"], x["from_title"] = True, True
    return {
        "quote_verified": found,
        "quote_page": page,
        "quote_match": how,
        "figures_checked": figures,
        "figures_ok": all(x["found"] for x in figures),
    }
