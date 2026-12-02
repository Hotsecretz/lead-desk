"""The conductor: runs every step for every enabled source.

Examples (run from the `pipeline` folder):
  python -m databaiz.run --live-check              # read-only: can we reach each source?
  python -m databaiz.run --dry-run --provider mock # full run, no database, fake AI
  python -m databaiz.run --dry-run                 # full run, no database, real AI
  python -m databaiz.run                           # the real thing (what GitHub runs daily)
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import inspect
import json
import re
import os
import sys
import traceback

from . import admin, analyse, fetchers, providers, robots, segments, verify
from .notify import mask_email
from .config import AI_KEY_VARS, Settings, Source, env, load_checklist, load_sources, rules_fingerprint
from .secrets import Scrubber, scrub as _live_scrub
from .extract import extract
from .web import Blocked, Web

MANUAL = Source(id="manual", name="Added by an editor", short_name="Manual",
                kind="manual", url="(editor link)", enabled=True)


class DryStore:
    """Used with --dry-run: prints instead of writing to a database."""

    def __init__(self):
        self.leads, self._id = [], 0

    def __getattr__(self, name):
        return lambda *a, **k: None

    def known_urls(self, urls):
        return set()

    def stale_status(self, *a, **k):
        return "ok"

    def pending_submissions(self):
        return []

    def add_document(self, *a, **k):
        self._id += 1
        return self._id

    def add_lead(self, doc_id, part_label, lead, checks, *a, **k):
        self.leads.append({"part": part_label, **lead, **checks})
        return len(self.leads)

    def start_run(self, *a):
        return 0

    def existing_parts(self, doc_id):
        return set()

    def submission_try_again(self, sub_id):
        return 1

    def finished_document(self, url):
        return None


class ScrubbedStore:
    """Wraps a Store so no secret reaches the database: every error text
    and run note passes through the Scrubber first (document errors and run
    notes are readable by every editor, and are printed in the public log)."""

    FIELDS = {"error", "notes"}

    def __init__(self, store, scrub):
        self._store, self._scrub = store, scrub

    def __getattr__(self, name):
        fn = getattr(self._store, name)
        if not callable(fn):
            return fn
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return fn
        if not self.FIELDS & set(sig.parameters):
            return fn

        @functools.wraps(fn)
        def call(*a, **k):
            bound = sig.bind_partial(*a, **k)
            for f in self.FIELDS & set(bound.arguments):
                v = bound.arguments[f]
                if isinstance(v, str):
                    bound.arguments[f] = self._scrub(v)
                elif isinstance(v, (list, tuple)):
                    bound.arguments[f] = [self._scrub(x) if isinstance(x, str) else x for x in v]
            return fn(*bound.args, **bound.kwargs)
        return call


# ---- AI failures --------------------------------------------------------
# Sorting errors into account / document / service lives in analyse.py,
# next to the back-up chain that uses it.
classify_ai_error = analyse.classify_ai_error


AI_PREFIX = "AI suggests: "


def _matches(when: dict, src: Source, lead: dict) -> bool:
    return (src.id in (when.get("source") or [])
            or lead.get("category") in (when.get("category") or [])
            or lead.get("severity") in (when.get("severity") or []))


_WORD = re.compile(r"[a-z]{3,}")
_SMALL = {"the", "and", "not", "any", "are", "has", "for", "with", "this", "that", "was", "from",
          "its", "all", "who", "what", "can", "say", "lead", "story", "check", "checked", "confirm"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _SMALL}


def _same_as(text: str, boxes: list[str]) -> bool:
    """True if an AI suggestion just repeats one of the fixed boxes
    (at least half of its words are already in that box)."""
    words = _words(text)
    if not words:
        return True
    return any(len(words & _words(b)) >= 0.5 * len(words) for b in boxes)


def apply_checklist(src: Source, lead: dict, checklist: dict) -> None:
    """Levels 3 to 5 always carry the newsroom's own boxes (checklist.yaml),
    whatever the AI wrote. The AI's own suggestions follow, marked as such.
    Assign stays locked until every box is ticked."""
    ai = lead.get("human_checks") or {}
    cap = int(checklist.get("ai_suggestions_per_level", 2))
    out = {}
    for lv, spec in (checklist.get("levels") or {}).items():
        boxes = list(spec.get("always") or [])
        boxes += [x["box"] for x in (spec.get("extra") or []) if _matches(x.get("when") or {}, src, lead)]
        seen = {b.lower() for b in boxes}
        added = 0
        for item in (ai.get(lv) or []):
            text = str(item).strip()
            if text.startswith(AI_PREFIX):
                text = text[len(AI_PREFIX):]
            if not text or text.lower() in seen or added >= cap or _same_as(text, boxes):
                continue
            seen.add(text.lower())
            boxes.append(AI_PREFIX + text)
            added += 1
        out[lv] = boxes
    lead["human_checks"] = out


class Runner:
    def __init__(self, settings: Settings, store, web, analyst, log=print,
                 max_new_docs: int = 5, max_ai_calls: int = 40):
        self.s, self.store, self.web, self.analyst, self.log = settings, store, web, analyst, log
        self.robots = robots.RobotsCache(web)
        self.max_new_docs, self.max_ai_calls = max_new_docs, max_ai_calls
        self.docs_new = self.leads_new = self.ai_calls = 0
        self.budget_hit = False
        self.ai_answers = 0                  # AI calls that got an answer (even "not newsworthy")
        self.ai_down: str | None = None      # plain reason once the AI is known to be unusable
        self.ai_failed_docs: list[int] = []  # documents whose AI step failed before any answer
        self.ai_first_error = ""
        self.refunded: set[int] = set()      # documents whose attempt was already given back
        self.down: set[str] = set()          # sources that ended this run Down
        self.notes: list[str] = []
        self.rules_sha = rules_fingerprint()
        self.checklist = load_checklist()

    # ---- permission gate ---------------------------------------------
    def gate(self, src: Source, url: str) -> str | None:
        """Return a reason to skip, or None if we may fetch and analyse."""
        rules = self.robots.rules_for(url)
        if rules.unreachable:
            return "Could not read this site's robots.txt (site down or blocked). Will try again next run."
        if not rules.can_fetch(url):
            if src.permission:
                return None
            return (f"robots.txt asks automated tools not to fetch {url}. "
                    f"Ask the site for permission, then record it as `permission:` in sources.yaml.")
        if not rules.ai_input_allowed and not src.permission:
            return ("This site's robots.txt says ai-input=no (do not feed its content to AI). "
                    "Ask for written permission, then record it as `permission:` in sources.yaml.")
        if rules.crawl_delay and rules.crawl_delay > getattr(self.web, "delay", 0):
            self.web.delay = rules.crawl_delay
        return None

    # ---- one document -------------------------------------------------
    @staticmethod
    def temporary(reason: str) -> bool:
        return reason.startswith("Could not read")

    def process(self, src: Source, item: fetchers.Item, manual: bool = False) -> int | None:
        """Fetch, extract, analyse and store one document.
        Returns the document id, or None if nothing was stored (blocked, or
        waiting for the next run)."""
        allow = lambda u: self.gate(src, u)      # applied to the page, redirects and PDFs
        if manual:
            done = self.store.finished_document(item.url)
            if done:                              # already read (e.g. by a regular source)
                self.log(f"   already in the database as document {done}; not analysed again")
                return done
        reason = allow(item.url)
        if reason:
            self.notes.append(f"{src.id}: not fetched {item.url}: {reason}")
            if manual:
                raise Blocked(reason)
            return None
        try:
            ex = extract(item.url, self.web, self.s.max_pdf_bytes, item.inline_html, allow=allow)
        except Blocked as e:
            self.notes.append(f"{src.id}: not fetched {item.url}: {e}")
            if manual:
                raise
            return None
        except Exception as e:
            doc_id = self.store.add_document(src.id, item.url, item.title, item.published_on,
                                             None, manual=manual, status="error", error=str(e)[:500])
            self.notes.append(f"{src.id}: could not read {item.url}: {e}")
            return doc_id
        doc_id = self.store.add_document(src.id, item.url, item.title, item.published_on, ex,
                                         manual=manual, error=ex.note)
        self.docs_new += 1
        if ex.method == "none":
            self.store.set_document_status(doc_id, "skipped", ex.note)
            self.log(f"   {item.title[:70]} -> skipped: {ex.note}")
            return doc_id

        keywords = [] if manual else src.triage
        chosen = segments.select(ex.text, keywords, src.split)
        if not chosen:
            self.store.set_document_status(doc_id, "skipped", "No triage keywords found")
            self.log(f"   {item.title[:70]} -> skipped: no triage keywords")
            return doc_id

        made = 0
        done_parts = self.store.existing_parts(doc_id)   # a retry does not pay twice
        limit_fn = getattr(self.analyst, "max_doc_chars", None)
        pieces = []
        for seg in chosen:
            text = seg.text[: self.s.max_text_chars]
            limit = limit_fn() if callable(limit_fn) else len(text)
            parts = analyse.split_for(text, max(limit, 200))
            for k, part in enumerate(parts, 1):
                if len(parts) == 1:
                    label = seg.label
                else:   # too long for one request to this AI service: one lead per piece
                    label = f"{seg.label} (piece {k} of {len(parts)})" if seg.label else f"Part {k} of {len(parts)}"
                pieces.append((label, part))
        for label, part in pieces:
            if (label or "") in done_parts:
                continue
            if self.ai_down:
                self.store.set_document_status(doc_id, "new", "AI service unusable this run; tried again next run")
                self.store.refund_attempt(doc_id)
                return doc_id
            if self.ai_calls >= self.max_ai_calls:
                self.budget_hit = True
                self.store.set_document_status(doc_id, "new", "AI budget reached; finishes next run")
                self.store.refund_attempt(doc_id)
                return doc_id
            self.ai_calls += 1
            meta = {"source_name": src.name, "title": item.title, "url": item.url,
                    "published_on": item.published_on, "part_label": label}
            try:
                lead = self.analyst.analyse(meta, part)
            except Exception as e:
                self.store.set_document_status(doc_id, "error", f"AI step failed: {e}"[:500])
                self.notes.append(f"{src.id}: AI failed on {item.url}: {e}")
                self.ai_failed(doc_id, e)
                return doc_id
            self.ai_answers += 1
            if not lead["is_newsworthy"]:
                continue
            apply_checklist(src, lead, self.checklist)
            # Figures may also come from the publisher's own title (e.g. the
            # sitting time "2.30 p.m."); the quote must still be in the text.
            title = item.title if item.title and item.title != item.url else ""   # editor links have no real title
            checks = verify.check(lead, part, context=title)       # level 2 on the very text the AI saw
            if self.store.add_lead(doc_id, label, lead, checks,
                                   getattr(self.analyst, "last_label", None) or self.analyst.label,
                                   analyse.PROMPT_VERSION, self.rules_sha):
                self.leads_new += 1
                made += 1
        self.store.set_document_status(doc_id, "analysed")
        self.log(f"   {item.title[:70]} -> {made} lead(s)")
        return doc_id

    OUTAGE_AFTER = 3     # this many failures in a row with no answer at all = the AI is down

    def ai_failed(self, doc_id: int, e: Exception) -> None:
        """Decide whether this AI failure means the AI is unusable for the
        whole run (then stop asking, and give back the attempts so the
        documents are not lost after 3 days)."""
        text = f"{type(e).__name__}: {e}"
        if isinstance(e, analyse.AIExhausted):    # every AI in the order refused: stop now
            self.ai_failed_docs.append(doc_id)
            self.stop_ai(e.reason)
            return
        key_var = getattr(self.analyst, "key_var", None) or AI_KEY_VARS.get(self.s.provider) or next(
            (v for p, v in AI_KEY_VARS.items() if p in text.lower()), "the AI key")
        kind, reason = classify_ai_error(text, key_var,
                                         getattr(self.analyst, "model", "") or self.s.model)
        if kind == "document":
            self.ai_answers += 1          # the service answered; only this document is the problem
            return
        if analyse.temporary_error(text) and doc_id not in self.refunded:
            self.store.refund_attempt(doc_id)   # busy or slow service (503, timeout): not a failed attempt
            self.refunded.add(doc_id)
        if not self.ai_answers or kind == "account":
            self.ai_failed_docs.append(doc_id)
            self.ai_first_error = self.ai_first_error or str(e)
        if kind == "account":
            self.stop_ai(reason)
        elif not self.ai_answers and len(self.ai_failed_docs) >= self.OUTAGE_AFTER:
            self.stop_ai("The AI service failed for every document this run (it may be down). "
                         "The documents are tried again next run.")

    def stop_ai(self, reason: str) -> None:
        if self.ai_down:
            return
        self.ai_down = reason
        for d in dict.fromkeys(self.ai_failed_docs):
            if d not in self.refunded:
                self.store.refund_attempt(d)
                self.refunded.add(d)
        self.ai_failed_docs = []
        self.notes.append(f"AI stopped for this run: {reason}")
        self.log(f"   AI stopped for this run: {reason}")

    def finish_ai_check(self) -> None:
        """At the end of the run: every AI call failed (fewer than
        OUTAGE_AFTER of them) = the AI is down too."""
        if not self.ai_down and self.ai_failed_docs and not self.ai_answers:
            self.stop_ai("The AI step failed for every document this run. The documents are tried "
                         "again next run.")

    # ---- one source ---------------------------------------------------
    def run_source(self, src: Source) -> None:
        self.log(f"-> {src.name}")
        listing = fetchers.listing_url(src)
        reason = self.gate(src, listing)
        if reason:
            self.store.source_checked(src.id, "down", 0, reason)
            self.down.add(src.id)
            self.notes.append(f"{src.id}: {reason}")
            self.log(f"   skipped: {reason}")
            return
        try:
            items = fetchers.list_items(src, self.web, allow=lambda u: self.gate(src, u))
        except Exception as e:
            self.store.source_checked(src.id, "down", 0, str(e)[:500])
            self.down.add(src.id)
            self.notes.append(f"{src.id}: listing failed: {e}")
            self.log(f"   DOWN: {e}")
            return
        known = self.store.known_urls([i.url for i in items])
        new = [i for i in items if i.url not in known][: self.max_new_docs]
        self.log(f"   {len(items)} listed, {len(new)} new")
        for item in new:
            if self.ai_down:
                break                                  # not stored: picked up next run
            if self.ai_calls >= self.max_ai_calls:
                self.budget_hit = True
                break                                  # not stored: picked up next run
            self.process(src, item)
        status = "ok" if new else self.store.stale_status(src.id)
        self.store.source_checked(src.id, status, len(new), None)

    def run_manual(self) -> None:
        for sub in self.store.pending_submissions():
            if self.ai_down:
                return                                 # stays queued for the next run
            if self.ai_calls >= self.max_ai_calls:
                self.budget_hit = True
                return                                 # stays queued for the next run
            item = fetchers.Item("manual", sub["url"], sub["url"], dt.date.today())
            self.log(f"-> Editor link from {mask_email(sub['editor_email'] or '')}: {sub['url']}")
            try:
                doc_id = self.process(MANUAL, item, manual=True)
                state = self.store.document_state(doc_id) if doc_id else None
                if state is None or state["status"] == "analysed":
                    self.store.submission_done(sub["id"], doc_id, None)
                elif state["status"] == "skipped":         # e.g. a scanned PDF: tell the editor why
                    self.store.submission_done(sub["id"], doc_id, f"Not analysed: {state['error']}"[:500])
                elif state["attempts"] >= 3:
                    self.store.submission_done(sub["id"], doc_id,
                                               f"Gave up after 3 attempts: {state['error'] or state['status']}"[:500])
                # otherwise (AI failed, budget reached, could not read): stays queued for the next run
            except Blocked as e:
                if not self.temporary(str(e)):
                    self.store.submission_done(sub["id"], None, f"Refused: {e}"[:500])
                elif self.store.submission_try_again(sub["id"]) >= 3:
                    self.store.submission_done(sub["id"], None,
                                               "Gave up after 3 attempts: the site (or its robots.txt) "
                                               "could not be reached. Check the link.")
            except Exception as e:
                self.store.submission_done(sub["id"], None, str(e)[:500])

    def describe_disabled(self, src: Source) -> None:
        """Switched-off sources are not fetched, but we still read their
        robots.txt so Source health can show what the site allows."""
        url = fetchers.listing_url(src)
        rules = self.robots.rules_for(url)
        if rules.unreachable:
            msg = "Switched off. Could not read its robots.txt."
        else:
            msg = (f"Switched off. Its robots.txt says: automated fetching of this page "
                   f"{'allowed' if rules.can_fetch(url) else 'NOT allowed'}; feeding content to AI "
                   f"{'allowed' if rules.ai_input_allowed else 'NOT allowed (ai-input=no)'}."
                   f"{' Permission recorded: ' + src.permission if src.permission else ''}")
        self.store.source_checked(src.id, "never", 0, msg)


def live_check(sources: list[Source], web) -> int:
    """Read-only test of every source: robots, listing, items. No AI, no database."""
    cache = robots.RobotsCache(web)
    failures = 0
    _delay = web.delay if hasattr(web, "delay") else None
    for src in sources:
        url = fetchers.listing_url(src)
        rules = cache.rules_for(url)
        print(f"\n=== {src.id} ({'enabled' if src.enabled else 'disabled'})\n    {url}")
        if rules.unreachable:
            print("    FAILED: could not read robots.txt (site down, or this network cannot reach it)")
            failures += int(src.enabled)   # switched-off sources are reported, not failed
            continue
        print(f"    robots.txt found: {rules.found} | may fetch: {rules.can_fetch(url)} "
              f"| ai-input allowed: {rules.ai_input_allowed} | crawl-delay: {rules.crawl_delay}"
              f"{' | PERMISSION RECORDED' if src.permission else ''}")
        if hasattr(web, "delay"):     # obey Crawl-delay here too
            web.delay = max(_delay or 0, rules.crawl_delay or 0)
        if not rules.can_fetch(url) and not src.permission:
            print("    NOT FETCHED: robots.txt asks automated tools not to visit this page. "
                  "(Expected for Kenya Law until permission is recorded.)")
            continue
        try:
            items = fetchers.list_items(src, web)
            print(f"    OK: {len(items)} items")
            for i in items[:3]:
                print(f"      - {i.published_on} | {i.title[:80]}\n        {i.url}")
            if not items:
                failures += int(src.enabled)   # switched-off sources are reported, not failed
                print("    WARNING: page loaded but no items matched. The parser needs adjusting.")
        except Exception as e:
            failures += int(src.enabled)   # switched-off sources are reported, not failed
            print(f"    FAILED: {e}")
    print(f"\nLive check finished: {failures} switched-on source(s) need attention."
          if failures else "\nLive check finished: every switched-on source is reachable and parses.")
    return failures


def send_notifications(store, run_id, status, down, reason: str = "") -> None:
    """Email digest, push, Telegram and alerts. Whatever happens here, the
    run's status and exit code stay as they are."""
    try:
        from .notify import safe_notify_after_run
        print("\nNotifications:")
        notes = safe_notify_after_run(store, run_id, status, down, reason=reason)
        try:
            store.add_run_notes(run_id, [f"notify: {n}" for n in notes])
        except Exception:
            pass
    except Exception as e:                   # e.g. a missing package
        print(f"  notify: notifications skipped ({type(e).__name__})")


DB_FIX = ("Check the DATABASE_URL secret: in Supabase press Connect > Session pooler and copy the address "
          "again. If your database password has symbols in it, reset it to letters and numbers only: "
          "Supabase > Project Settings > Database > Reset database password.")


NO_AI = ("No AI is set up: add a Gemini key in Settings > AI (a free key from "
         "https://aistudio.google.com/apikey).")


def main(argv=None) -> int:
    """Runs the pipeline. Any unexpected error is printed as one plain,
    scrubbed message: the Actions log is public and a database or AI error
    can quote part of a password or key."""
    scrub = lambda t: _live_scrub(t)       # rebuilt each time: keys read from Settings count too
    try:
        return _main(argv, scrub)
    except SystemExit:
        raise
    except Exception as e:
        print(scrub(f"\nThe run stopped with an error: {type(e).__name__}: {e}"))
        print(scrub("".join(traceback.format_exception(type(e), e, e.__traceback__, limit=3))))
        return 1


def build_analyst(args_provider: str | None, env: dict, settings: dict, keys: dict, store, log=print):
    """(analyst or None, plan). --provider mock is the fake AI; any other
    --provider puts that service first. Otherwise Settings, then GitHub."""
    if args_provider and args_provider.strip().lower() == "mock":
        return analyse.Analyst("mock", None, None), providers.Plan()
    if args_provider:
        env = {**env, "LLM_PROVIDER": args_provider.strip().lower()}
        settings = {k: v for k, v in settings.items() if k != "ai.provider_order"}
    plan = providers.plan(env, settings, keys)
    analysts = []
    for c in plan.chosen:
        try:
            if c.id == "custom":
                analysts.append(analyse.Analyst(c.id, c.model, c.key, base_url=c.base_url))
            else:
                analysts.append(analyse.Analyst(c.id, c.model, c.key))
        except ValueError as e:
            plan.notes.append(str(e))
    if not analysts:
        return None, plan

    def status(name, ok, message):
        try:
            store.set_connection_status(name, ok, message)
        except Exception:
            pass
    return analyse.Chain(analysts, on_status=status, log=log), plan


def _main(argv, scrub) -> int:
    ap = argparse.ArgumentParser(description="Lead Desk pipeline")
    ap.add_argument("--dry-run", action="store_true", help="no database; print leads")
    ap.add_argument("--live-check", action="store_true", help="read-only test of each source")
    ap.add_argument("--provider", help="put this AI service first (e.g. gemini), or 'mock' for the fake AI")
    ap.add_argument("--only", help="run just this source id")
    ap.add_argument("--json", action="store_true", help="with --dry-run: print every lead in full")
    ap.add_argument("--include-disabled", action="store_true", help="with --only/--live-check")
    ap.add_argument("--max-new-docs", type=int, default=int(env("MAX_NEW_DOCS_PER_SOURCE") or "5"))
    ap.add_argument("--max-ai-calls", type=int, default=None,
                    help="spending cap: AI calls per run (default: Settings, MAX_AI_CALLS_PER_RUN, "
                         "or 20 on a free tier / 40 on a paid one)")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    sources = load_sources()
    if args.only:
        sources = [s for s in sources if s.id == args.only]
        if not sources:
            print(f"No source with id '{args.only}' in sources.yaml")
            return 2
    disabled = []
    if not (args.include_disabled or args.only or args.live_check):
        disabled = [s for s in sources if not s.enabled]
        sources = [s for s in sources if s.enabled]

    if args.live_check:
        web = Web(settings.contact_email, delay=settings.request_delay, max_bytes=settings.max_pdf_bytes)
        return 1 if live_check(sources, web) else 0

    try:
        load_checklist()                       # a broken checklist stops here, before anything is fetched
    except ValueError as e:
        print(scrub(f"Setup problem: {e}"))
        return 2
    if args.dry_run:
        store = DryStore()
        dash, keys = {}, {}
    else:
        if not settings.database_url:
            print("DATABASE_URL is not set. Use --dry-run, or see docs/STEP_BY_STEP.md Step 8.")
            return 2
        from .store import Store
        try:
            store = Store(settings.database_url)
        except Exception as e:
            print(scrub(f"Could not connect to the database ({type(e).__name__}: {' '.join(str(e).split())[:300]})"))
            print(DB_FIX)
            return 2
        store = ScrubbedStore(store, scrub)
        try:
            dash, keys = store.dashboard_settings()      # Settings on the dashboard win over GitHub
        except Exception as e:
            dash, keys = {}, {}
            print(scrub(f"  note: could not read the dashboard's Settings ({type(e).__name__}); "
                        "using GitHub's secrets and variables only."))
    eff, origin = admin.effective_env(os.environ, dash, keys)
    for n in admin.group_notes(origin):
        print(f"  note: {n}")
    with admin.overlay_env(eff):
        return _run(args, store, eff, dash, keys, sources, disabled, scrub)


def _run(args, store, eff, dash, keys, sources, disabled, scrub) -> int:
    settings = Settings.from_env()                       # again: now with the dashboard's values
    log = lambda m: print(scrub(m))
    analyst, plan = build_analyst(args.provider, eff, dash, keys, store, log=log)
    for n in plan.notes:
        log(f"  note: {n}")
    if not args.dry_run:
        store.sync_sources(load_sources() + [MANUAL])
        try:
            store.sync_ai_providers(providers.registry_rows())
        except Exception as e:
            log(f"  note: could not update the AI list for Settings ({type(e).__name__})")
        try:
            admin.process_invites(store, eff, log=log)    # testers added in Settings
        except Exception as e:
            log(f"  note: tester invites skipped ({type(e).__name__})")
    if analyst is None:
        # Nothing is fetched: without an AI every document would wait anyway.
        print(NO_AI)
        if args.dry_run:
            return 2
        run_id = store.start_run("none")
        store.finish_run(run_id, "failed", 0, 0, [scrub(n) for n in [NO_AI] + plan.notes])
        send_notifications(store, run_id, "failed", [], reason=NO_AI)
        return 1

    web = Web(settings.contact_email, delay=settings.request_delay, max_bytes=settings.max_pdf_bytes)
    max_ai_calls = providers.calls_cap(plan, eff, args.max_ai_calls)
    run_id = store.start_run(analyst.label)
    runner = Runner(settings, store, web, analyst, log=log,
                    max_new_docs=args.max_new_docs, max_ai_calls=max_ai_calls)
    runner.notes += plan.notes
    print(f"Lead Desk run {run_id} | AI {analyst.label} | up to {max_ai_calls} AI calls | "
          f"{len(sources)} source(s)")
    failed = 0
    if not args.dry_run and not args.only:
        runner.run_manual()          # editors' links first: they asked for these
    for src in sources:
        try:
            runner.run_source(src)
        except Exception:
            failed += 1
            runner.down.add(src.id)
            runner.notes.append(f"{src.id}: crashed: {traceback.format_exc(limit=2)}")
    if not args.dry_run and not args.only:
        for src in disabled:
            try:
                runner.describe_disabled(src)
            except Exception as e:
                runner.notes.append(f"{src.id}: could not describe: {e}")
    runner.finish_ai_check()
    runner.notes += list(getattr(analyst, "switches", []) or []) + list(getattr(analyst, "notes", []) or [])
    if runner.budget_hit:
        runner.notes.append(f"AI budget for this run reached ({runner.max_ai_calls} calls). "
                            "Remaining documents wait for the next run.")
    status = "ok" if not failed and not runner.down else "partial"
    if (failed == len(sources) and sources) or runner.ai_down:
        status = "failed"
    runner.notes = [scrub(n) for n in runner.notes]
    store.finish_run(run_id, status, runner.docs_new, runner.leads_new, runner.notes)
    for n in runner.notes:
        print(f"  note: {n}")
    if not args.dry_run:
        send_notifications(store, run_id, status, sorted(runner.down), reason=runner.ai_down or "")
    if args.dry_run:
        if args.json:
            print(json.dumps(store.leads, indent=2, default=str))
        else:
            print("\nExample leads from this dry run (nothing saved):")
            for ld in store.leads:
                print(f"  - quote {'found' if ld.get('quote_verified') else 'NOT found'}"
                      f" | figures {'ok' if ld.get('figures_ok') else 'flagged'} | {ld.get('headline', '')[:70]}")
    print(f"\nDone: {runner.docs_new} new document(s), {runner.ai_calls} AI call(s), "
          f"{runner.leads_new} new lead(s), status {status}")
    if runner.ai_down:
        print(f"\nATTENTION: {runner.ai_down} No document was lost: each one is tried again next run. "
              "The run is marked as failed so that GitHub emails you.")
    if runner.down:
        print(f"\nATTENTION: {len(runner.down)} source(s) are DOWN: {', '.join(sorted(runner.down))}. "
              "The run is marked as failed so that GitHub emails you. The other sources were still "
              "processed and saved. See the notes above for the reason.")
    return 1 if status == "failed" or runner.down else 0


if __name__ == "__main__":
    sys.exit(main())
