# Lead Desk (formerly DatabAIz) · live pipeline · standing orders for Claude

This folder is the complete, tested build that turns Grace Kerongo's static DatabAIz / Lead Desk prototype into a working tool:
a daily pipeline (GitHub Actions) that fetches public documents, writes AI story leads, verifies them, and stores them in Supabase,
plus her dashboard rewired to read from that database.

It was built offline on 19 Nov 2026 by Claude for Dickson Otieno, Grace's mentor, then checked against the live sources and reworked the same day.
**Read `docs/LIVE_CHECKS.md` first.** It lists what could not be tested offline and how to finish it.

If this folder sits inside Dickson's mentorship workspace, also read `../../../CLAUDE.md` (role, writing rules) and
`../../CLAUDE.md` (Grace's project context) before doing anything for Grace.

## Who you are talking to

- **Dickson** (mentor, Mac): wants the live checks run and anything broken fixed, with a plain report.
- **Grace** (fellow, Windows, Claude desktop app Code tab): a journalist, not a developer. Explain every step in plain language, one checkpoint at a time, no terminal jargon without explanation. She edits files through GitHub's website.

## Layout

```
index.html, app.js, config.js     the dashboard (GitHub Pages serves the repo root)
demo-data.json                    invented examples used when config.js has no Supabase settings
pipeline/databaiz/                the pipeline: web.py robots.py fetchers.py extract.py segments.py
                                  analyse.py verify.py store.py run.py export.py notify.py doctor.py
                                  providers.py (the AI services: one list for pipeline, dashboard, docs)
                                  admin.py (dashboard Settings over GitHub values; tester invites)
pipeline/config/                  sources.yaml, house_rules.md (Grace's own text), severity_rubric.md,
                                  checklist.yaml (ladder boxes, levels 3-5), red_flags.md
pipeline/prompts/lead_prompt.md   instructions to the AI
supabase/schema.sql               tables, view, row level security (run once in Supabase SQL Editor)
.github/workflows/                daily-pipeline.yml (06:17 Nairobi daily + monthly keep-alive), setup-check.yml,
                                  send-invites.yml (tester logins, no inputs), checks.yml (all tests on every push)
tests/                            212 tests: units, Postgres + RLS, browser (Playwright)
scripts/wire_dashboard.py         how index.html was produced from Grace's prototype
docs/STEP_BY_STEP.md              Grace's guide (also built as a PDF for her)
docs/LIVE_CHECKS.md               what to confirm on a real connection
docs/KENYA_LAW_PERMISSION_REQUEST.md
```

## How to run things

```bash
cd pipeline && python3 -m pip install -r requirements.txt && cd ..
python3 -m pytest tests/test_units.py -q                         # fast, offline
cd pipeline
python3 -m databaiz.run --live-check                             # read-only: each source reachable? parses?
python3 -m databaiz.run --dry-run --provider mock --max-new-docs 2   # whole pipeline, fake AI, no database
python3 -m databaiz.run --dry-run --only odpp --max-new-docs 1       # real AI (needs GEMINI_API_KEY or another key)
python3 -m databaiz.providers                                    # the AI table for the guide
```

Database tests need a PostgreSQL you can create databases on: set `TEST_DATABASE_ADMIN_URL=postgresql://user@localhost:5432/postgres`.
Browser tests need `pip install playwright && python3 -m playwright install chromium` and a local copy of supabase-js 2.119.1
(`npm pack @supabase/supabase-js@2.119.1`, then set `SUPABASE_JS=<path>/package/dist/umd/supabase.js`).

## Rules that must not be broken

1. **robots.txt and AI content signals are obeyed.** `robots.py` + `Runner.gate()` skip any page a site disallows and any site that says `ai-input=no`, unless the source in `sources.yaml` has a `permission:` note recording real written permission. Never add a fake permission, never change the user agent to dodge rules, never get around a CAPTCHA.
2. **Kenya Law judgments and Gazette stay `enabled: false`** until Grace has written permission from Kenya Law (NCLR). Its platform's robots.txt disallows `/judgments/`, `/gazettes/`, `/akn/ke/judgment/`, `/akn/ke/officialGazette/` and declares `Content-Signal: ai-input=no`.
3. **Level 2 of the ladder is the computer's check, not the AI's.** `verify.py` string-matches the quote and every figure. Do not loosen it to make leads "pass".
4. **No secrets in the repo.** `config.js` holds only the Supabase URL and the *publishable* key. The database URL lives in GitHub Secrets. Other keys are pasted by an admin in Settings (stored in `private.secrets`, write-only: no function returns a value) or kept in GitHub Secrets as the fallback.
5. **History is append-only.** Editors may insert decisions/checks/links, never update or delete (enforced by RLS in `schema.sql`; tested in `tests/test_database.py`).
6. **Everything shown in the browser is escaped** (`esc()` and `safeUrl()` in `app.js`). Document text and AI output are untrusted.
7. After any change: run the tests. Keep them passing. Add a test for every bug you fix.
8. **Admin rights are checked in the database** (`public.is_admin()` inside every admin function), never only in the browser. The last admin cannot be removed.
9. **The pipeline identifies itself as `LeadDesk/1.0`** and obeys robots.txt rules for both `leaddesk` and `databaiz`.

## Writing rules for anything you write for Grace or Dickson

British English. KES for money. No em-dashes. Short sentences. Explain technical words the first time. No signposting or clever closing lines. Give confidence levels on uncertain claims and full URLs for facts about the outside world.

## When a source breaks

Run `--live-check --only <id>`. Four usual causes: the site changed (fix `link_pattern` / `link_scope` / parser), one odd document (it is logged and skipped), the site is down (it shows Down; try later), or the AI's output drifted (re-test against saved examples; pin `LLM_MODEL`).
