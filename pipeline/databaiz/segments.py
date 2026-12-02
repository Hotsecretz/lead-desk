"""Step 3 - TRIAGE: decide which parts of a document are worth the AI's time.

A Gazette issue can hold hundreds of notices; a Hansard can run to 100
pages. Sending all of that to the AI is slow, costly and gives vague leads.
So we cut documents into segments and score each one with the source's
`triage` keywords. Only the best-scoring segments go to the AI.

This step is plain keyword matching. It is cheap, predictable and easy for
an editor to understand and adjust in sources.yaml.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NOTICE_RE = re.compile(r"(GAZETTE\s+NOTICE\s+NO\.?\s*\d+)", re.I)


@dataclass
class Segment:
    label: str | None
    text: str
    offset: int            # where the segment starts in the full text
    score: int = 0
    hits: tuple[str, ...] = ()


def split_gazette(text: str) -> list[Segment]:
    marks = list(NOTICE_RE.finditer(text))
    if not marks:
        return []
    segs = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        label = " ".join(m.group(1).split()).title().replace("No.", "No.")
        segs.append(Segment(label, text[m.start():end], m.start()))
    return segs


def split_windows(text: str, size: int = 8000) -> list[Segment]:
    segs, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):                        # cut at a paragraph break
            cut = text.rfind("\n\n", start + size // 2, end)
            end = cut if cut > 0 else end
        segs.append(Segment(None, text[start:end], start))
        start = end
    return segs


def score(seg: Segment, keywords: list[str]) -> Segment:
    low = seg.text.lower()
    hits = tuple(k for k in keywords if k.lower() in low)
    seg.hits = hits
    seg.score = sum(low.count(k.lower()) for k in hits) + 3 * len(hits)
    return seg


def select(text: str, keywords: list[str], split: str | None,
           max_segments: int = 3, window: int = 8000) -> list[Segment]:
    """Return the segments to analyse, best first.

    - No keywords: analyse the start of the document (fine for short press
      releases and judgments).
    - Keywords: analyse only segments with at least one hit.
    """
    segs = split_gazette(text) if split == "gazette_notices" else []
    if not segs:
        segs = split_windows(text, window)
    if len(segs) > 1 and segs[0].label is None:
        # whole-document segments get a part label like "Part 2 of 9"
        for i, s in enumerate(segs, 1):
            s.label = f"Part {i} of {len(segs)}"
    if not keywords:
        chosen = segs[:1]
        if chosen and len(segs) == 1:
            chosen[0].label = None
        return chosen
    scored = [score(s, keywords) for s in segs]
    hits = [s for s in scored if s.score > 0]
    hits.sort(key=lambda s: s.score, reverse=True)
    chosen = hits[:max_segments]
    if len(segs) == 1 and chosen:
        chosen[0].label = None
    return chosen
