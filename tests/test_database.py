"""Database tests against a real PostgreSQL with Supabase's auth helpers.

Part A runs the WHOLE pipeline (fixture web + mock AI) into the database.
Part B proves the access rules (RLS): who can see and do what.
In Supabase, the dashboard's requests run as role `authenticated` with the
user's token in `request.jwt.claims`; we reproduce exactly that here.
"""
import json
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import HANSARD_12, KL
from databaiz import analyse, notify
from databaiz.config import Settings, load_sources
from databaiz.run import MANUAL, Runner
from databaiz.store import Store


def settings():
    s = Settings.from_env()
    s.max_text_chars, s.max_pdf_bytes = 60000, 10**7
    return s


def run_once(db, web, sources, max_ai_calls=40):
    store = Store(db)
    store.sync_sources(sources + [MANUAL])
    runner = Runner(settings(), store, web, analyse.Analyst("mock", None, None),
                    log=lambda *a: None, max_ai_calls=max_ai_calls)
    run_id = store.start_run("mock")
    for s in sources:
        runner.run_source(s)
    runner.run_manual()
    store.finish_run(run_id, "ok", runner.docs_new, runner.leads_new, runner.notes)
    store.close()
    return runner


def q(db, sql, *args):
    with psycopg.connect(db, row_factory=dict_row) as c:
        return c.execute(sql, args).fetchall()


def picked(*ids, enable_kenya_law=False):
    out = []
    for s in load_sources():
        if s.id in ids:
            if s.id.startswith("kenya_"):
                s.enabled = enable_kenya_law
            out.append(s)
    return out


# ======================= A. full pipeline ==================================
class TestPipeline:
    def test_odpp_and_hansard_end_to_end(self, db, web):
        r = run_once(db, web, picked("odpp", "hansard_na"))
        leads = q(db, "select * from public.lead_feed order by id")
        by_src = {}
        for l in leads:
            by_src.setdefault(l["source_id"], []).append(l)
        assert len(by_src["odpp"]) == 2                     # both press releases
        assert len(by_src["hansard_na"]) == 1               # 12 Nov has triage hits; 11 Nov does not
        h = by_src["hansard_na"][0]
        assert h["doc_url"] == HANSARD_12
        assert h["quote_verified"] is True                  # mock copies a real sentence
        assert h["status"] == "new" and h["source_short_name"] == "Hansard NA"
        assert h["rules_sha256"] and h["prompt_version"] == analyse.PROMPT_VERSION
        skipped = q(db, "select status, error from public.documents where url like '%%Wednesday%%'")
        assert skipped[0]["status"] == "skipped" and "triage" in skipped[0]["error"]
        src = q(db, "select * from public.sources where id='hansard_na'")[0]
        assert src["last_status"] == "ok" and src["last_new_count"] == 2
        assert r.leads_new == 3

    def test_second_run_adds_nothing(self, db, web):
        run_once(db, web, picked("odpp", "hansard_na"))
        before = q(db, "select count(*) n from public.leads")[0]["n"]
        r2 = run_once(db, web, picked("odpp", "hansard_na"))
        assert r2.leads_new == 0 and r2.docs_new == 0
        assert q(db, "select count(*) n from public.leads")[0]["n"] == before

    def test_kenya_law_blocked_by_robots_even_if_enabled(self, db, web):
        run_once(db, web, picked("kenya_law_judgments", "kenya_gazette", enable_kenya_law=True))
        src = q(db, "select id, last_status, last_error from public.sources where id like 'kenya_%%' order by id")
        assert all(s["last_status"] == "down" for s in src)
        assert all("robots.txt" in s["last_error"] for s in src)
        assert q(db, "select count(*) n from public.leads")[0]["n"] == 0
        assert not any("/akn/" in u for u in web.requested)  # never touched a document

    def test_kenya_law_with_recorded_permission(self, db, web):
        sources = picked("kenya_gazette", enable_kenya_law=True)
        sources[0].permission = "TEST ONLY: pretend letter from Kenya Law"
        sources[0].max_items = 1
        run_once(db, web, sources)
        leads = q(db, "select * from public.lead_feed")
        assert len(leads) == 1 and leads[0]["part_label"] == "Gazette Notice No. 15002"
        assert leads[0]["doc_file_url"].endswith("source.pdf")
        assert leads[0]["quote_verified"]
        assert leads[0]["severity"] == "High"

    def test_budget_limits_ai_calls_and_nothing_is_lost(self, db, web):
        r = run_once(db, web, picked("odpp", "hansard_na"), max_ai_calls=1)
        assert r.leads_new == 1 and r.ai_calls == 1 and r.budget_hit
        # documents beyond the budget were not marked as done...
        done = q(db, "select count(*) n from public.documents where status in ('analysed','skipped')")[0]["n"]
        assert done == 1
        # ...so later runs pick them up, until everything is processed
        for _ in range(4):
            run_once(db, web, picked("odpp", "hansard_na"), max_ai_calls=1)
        assert q(db, "select count(*) n from public.leads")[0]["n"] == 3
        assert q(db, "select count(*) n from public.documents where status = 'new'")[0]["n"] == 0

    def test_listing_down_is_recorded(self, db, web):
        s = picked("hansard_senate")             # no fixture for it -> 404
        run_once(db, web, s)
        row = q(db, "select last_status, last_error from public.sources where id='hansard_senate'")[0]
        assert row["last_status"] == "down" and "404" in row["last_error"]

    def test_manual_link_processed(self, db, web):
        with psycopg.connect(db, autocommit=True) as c:
            c.execute("insert into public.manual_submissions (url, editor_email) values (%s, 'grace@example.org')",
                      (HANSARD_12,))
        run_once(db, web, [])
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] and sub["document_id"] and sub["error"] is None
        lead = q(db, "select * from public.lead_feed")[0]
        assert lead["source_id"] == "manual" and lead["doc_manual"] is True

    def test_manual_link_to_blocked_site_is_refused(self, db, web):
        with psycopg.connect(db, autocommit=True) as c:
            c.execute("insert into public.manual_submissions (url) values (%s)",
                      (KL + "/akn/ke/judgment/kehc/2026/9001/eng@2026-11-18",))
        run_once(db, web, [])
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] and sub["error"].startswith("Refused") and "robots.txt" in sub["error"]
        assert q(db, "select count(*) n from public.documents")[0]["n"] == 0     # nothing fetched or stored
        assert not any("/akn/" in u for u in web.requested)

    def test_short_link_redirecting_to_blocked_site_is_refused(self, db, web):
        web.mapping["https://bit.ly/robots.txt"] = (b"User-agent: *\nAllow: /\n", "text/plain")
        web.mapping["https://bit.ly/abc"] = ((KL + "/akn/ke/judgment/kehc/2026/9001/eng@2026-11-18").encode(), "REDIRECT")
        with psycopg.connect(db, autocommit=True) as c:
            c.execute("insert into public.manual_submissions (url) values ('https://bit.ly/abc')")
        run_once(db, web, [])
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["error"].startswith("Refused")
        assert q(db, "select count(*) n from public.leads")[0]["n"] == 0
        assert not any("/akn/ke/judgment" in u for u in web.requested)          # never fetched

    def test_pdf_link_to_blocked_host_is_refused(self, db, web):
        web.mapping["https://a.example/robots.txt"] = (b"User-agent: *\nAllow: /\n", "text/plain")
        web.mapping["https://a.example/page"] = (
            ('<div data-pdf="' + KL + '/akn/ke/officialGazette/2026-11-13/221/eng@2026-11-13/source.pdf"></div>').encode(),
            "text/html")
        with psycopg.connect(db, autocommit=True) as c:
            c.execute("insert into public.manual_submissions (url) values ('https://a.example/page')")
        run_once(db, web, [])
        assert q(db, "select count(*) n from public.leads")[0]["n"] == 0
        assert not any("source.pdf" in u for u in web.requested)

    def test_failed_document_is_retried_then_given_up(self, db, web):
        src = picked("hansard_na")
        from conftest import HANSARD_11
        good = web.mapping.pop(HANSARD_11)                                     # 404 for now
        run_once(db, web, src)
        assert q(db, "select status from public.documents where url=%s", HANSARD_11)[0]["status"] == "error"
        web.mapping[HANSARD_11] = good                                         # site is back
        run_once(db, web, src)
        row = q(db, "select status, attempts from public.documents where url=%s", HANSARD_11)[0]
        assert row["status"] == "skipped" and row["attempts"] == 2            # retried, then triaged

    def test_switched_off_sources_report_their_robots(self, db, web):
        from databaiz.run import Runner
        store = Store(db)
        sources = load_sources()
        store.sync_sources(sources)
        runner = Runner(settings(), store, web, analyse.Analyst("mock", None, None), log=lambda *a: None)
        for s in sources:
            if s.id.startswith("kenya_"):
                runner.describe_disabled(s)
        store.close()
        rows = q(db, "select last_status, last_error from public.sources where id like 'kenya_%%'")
        assert all(r["last_status"] == "never" and "ai-input=no" in r["last_error"] for r in rows)
        assert all("NOT allowed" in r["last_error"] for r in rows)

    def test_export_csv(self, db, web, tmp_path):
        from databaiz.export import export
        run_once(db, web, picked("odpp"))
        files = {p.name: p for p in export(db, tmp_path)}
        assert set(files) == {"leads.csv", "decisions.csv", "checks.csv", "summary.csv"}
        assert "ODPP" in files["summary.csv"].read_text()
        assert len(files["leads.csv"].read_text().strip().splitlines()) == 3   # header + 2


# ======================= B. access rules (RLS) ============================
EDITOR = str(uuid.uuid4())
STRANGER = str(uuid.uuid4())


def as_user(db, uid, email, role="authenticated"):
    c = psycopg.connect(db, row_factory=dict_row, autocommit=False)
    claims = json.dumps({"sub": uid, "email": email, "role": role}) if uid else ""
    c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
    c.execute(f"set local role {role}")
    return c


@pytest.fixture
def seeded(db, web):
    run_once(db, web, picked("odpp"))
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into public.editors (email, name) values ('grace@example.org', 'Grace')")
        c.execute("insert into auth.users (id, email, email_confirmed_at) values (%s, 'grace@example.org', now())", (EDITOR,))
    return db


def admin(db, sql, *args):
    with psycopg.connect(db, autocommit=True) as c:
        c.execute(sql, args or None)


def tick(c, lid, level, item, checked=True):
    c.execute("insert into public.checks (lead_id, level, item_index, checked) values (%s, %s, %s, %s)",
              (lid, level, item, checked))


def clear_ladder(c, lid):
    """Tick every human item of levels 3-5, as the dashboard would."""
    hc = c.execute("select human_checks from public.leads where id=%s", (lid,)).fetchone()["human_checks"]
    for lv in (3, 4, 5):
        for i in range(max(len(hc.get(str(lv)) or []), 1)):
            tick(c, lid, lv, i)


def try_assign(c, lid):
    """Insert an 'assigned' decision. Returns None if saved, else the error."""
    c.execute("savepoint a")
    try:
        c.execute("insert into public.decisions (lead_id, status) values (%s, 'assigned')", (lid,))
        c.execute("release savepoint a")
        return None
    except psycopg.errors.CheckViolation as e:
        c.execute("rollback to savepoint a")
        return str(e)


class TestAccess:
    def test_visitor_sees_nothing(self, seeded):
        c = as_user(seeded, None, None, role="anon")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select * from public.lead_feed")
        c.close()

    def test_signed_in_stranger_sees_nothing(self, seeded):
        c = as_user(seeded, STRANGER, "someone@else.com")
        assert c.execute("select count(*) n from public.lead_feed").fetchone()["n"] == 0
        assert c.execute("select count(*) n from public.sources").fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("insert into public.decisions (lead_id, status) values (1, 'docket')")
        c.close()

    def test_editor_reads_and_decides(self, seeded):
        c = as_user(seeded, EDITOR, "Grace@Example.org")       # case-insensitive match
        leads = c.execute("select id, status from public.lead_feed order by id").fetchall()
        assert len(leads) == 2 and leads[0]["status"] == "new"
        c.execute("insert into public.decisions (lead_id, status, note) values (%s, 'docket', 'strong')", (leads[0]["id"],))
        c.execute("insert into public.checks (lead_id, level, item_index, checked) values (%s, 3, 0, true)", (leads[0]["id"],))
        row = c.execute("select status, status_by from public.lead_feed where id=%s", (leads[0]["id"],)).fetchone()
        assert row["status"] == "docket" and row["status_by"] == "grace@example.org"
        d = c.execute("select editor_id from public.decisions").fetchone()
        assert str(d["editor_id"]) == EDITOR                    # filled in from the sign-in
        c.commit()
        c.close()

    def test_latest_decision_wins(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
        clear_ladder(c, lid)
        for st in ("docket", "hold", "assigned"):
            c.execute("insert into public.decisions (lead_id, status) values (%s, %s)", (lid, st))
        assert c.execute("select status from public.lead_feed where id=%s", (lid,)).fetchone()["status"] == "assigned"
        c.close()

    def test_editor_cannot_impersonate(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("insert into public.decisions (lead_id, status, editor_id) values (1, 'docket', %s)", (STRANGER,))
        c.close()

    @pytest.mark.parametrize("sql", [
        "update public.leads set headline = 'changed'",
        "delete from public.decisions",
        "update public.decisions set status = 'dismissed'",
        "delete from public.leads",
        "insert into public.leads (document_id, headline, summary, severity) values (1,'x','y','Low')",
        "select * from public.editors",
        "insert into public.editors (email) values ('me@evil.com')",
    ])
    def test_editor_cannot_rewrite_history_or_add_editors(self, seeded, sql):
        c = as_user(seeded, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql)
        c.close()

    def test_editor_can_submit_link_but_not_junk(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        c.execute("insert into public.manual_submissions (url) values ('https://odpp.go.ke/some-statement/')")
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("insert into public.manual_submissions (url) values ('javascript:alert(1)')")
        c.close()

    def test_editor_reads_link_states(self, seeded):
        # Bug fix: the dashboard now shows queued / processed / refused links.
        admin(seeded, "insert into public.manual_submissions (url, editor_email, processed_at, error) "
                      "values ('https://a.example/x', 'other@example.org', now(), 'Refused: robots.txt')")
        c = as_user(seeded, EDITOR, "grace@example.org")
        rows = c.execute("select url, editor_email, processed_at, error from public.manual_submissions").fetchall()
        assert len(rows) == 1 and rows[0]["error"].startswith("Refused")
        c.close()
        s = as_user(seeded, STRANGER, "x@y.z")
        assert s.execute("select count(*) n from public.manual_submissions").fetchone()["n"] == 0
        s.close()

    # ---- Assign is refused by the database unless the ladder is complete
    def test_assign_refused_when_ladder_incomplete(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
        err = try_assign(c, lid)
        assert err and err.startswith("Assign refused") and "level 3" in err and "level 5" in err
        hc = c.execute("select human_checks from public.leads where id=%s", (lid,)).fetchone()["human_checks"]
        for lv in (3, 4):                       # every box: the newsroom's fixed ones and the AI's
            for i in range(len(hc[str(lv)])):
                tick(c, lid, lv, i)
        err = try_assign(c, lid)
        assert "level 5" in err and "level 3" not in err
        c.close()

    def test_assign_allowed_when_ladder_complete(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
        clear_ladder(c, lid)
        assert try_assign(c, lid) is None
        assert c.execute("select status from public.lead_feed where id=%s", (lid,)).fetchone()["status"] == "assigned"
        c.close()

    def test_assign_refused_after_untick(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
        clear_ladder(c, lid)
        tick(c, lid, 4, 0, False)                               # someone unticks
        err = try_assign(c, lid)
        assert err and "level 4" in err
        c.close()

    def test_figure_flag_needs_resolve_then_allows(self, seeded):
        lid = q(seeded, "select min(id) i from public.leads")[0]["i"]
        admin(seeded, "update public.leads set figures_ok = false where id=%s", lid)
        c = as_user(seeded, EDITOR, "grace@example.org")
        clear_ladder(c, lid)
        assert "level 2" in try_assign(c, lid)
        tick(c, lid, 2, 0)                                      # editor resolves the figure flag
        assert try_assign(c, lid) is None
        c.close()

    def test_quote_not_found_cannot_be_resolved(self, seeded):
        lid = q(seeded, "select min(id) i from public.leads")[0]["i"]
        admin(seeded, "update public.leads set quote_verified = false where id=%s", lid)
        c = as_user(seeded, EDITOR, "grace@example.org")
        clear_ladder(c, lid)
        tick(c, lid, 2, 0)                                      # a "resolve" tick must not help
        err = try_assign(c, lid)
        assert err and "quote was not found" in err
        c.close()

    def test_assign_needs_fingerprint(self, seeded):
        lid = q(seeded, "select min(id) i from public.leads")[0]["i"]
        admin(seeded, "update public.documents set sha256 = null where id=(select document_id from public.leads where id=%s)", lid)
        c = as_user(seeded, EDITOR, "grace@example.org")
        clear_ladder(c, lid)
        assert "level 1" in try_assign(c, lid)
        c.close()

    def test_empty_checklist_counts_as_one_item_per_level(self, seeded):
        lid = q(seeded, "select min(id) i from public.leads")[0]["i"]
        admin(seeded, """update public.leads set human_checks = '{"3":[],"4":[],"5":[]}' where id=%s""", lid)
        c = as_user(seeded, EDITOR, "grace@example.org")
        assert try_assign(c, lid)                               # nothing ticked: refused
        for lv in (3, 4, 5):
            tick(c, lid, lv, 0)
        assert try_assign(c, lid) is None
        c.close()

    def test_two_item_level_needs_both(self, seeded):
        lid = q(seeded, "select min(id) i from public.leads")[0]["i"]
        admin(seeded, """update public.leads set human_checks = '{"3":["a","b"],"4":["c"],"5":["d"]}' where id=%s""", lid)
        c = as_user(seeded, EDITOR, "grace@example.org")
        tick(c, lid, 3, 0); tick(c, lid, 4, 0); tick(c, lid, 5, 0)
        assert "level 3" in try_assign(c, lid)
        tick(c, lid, 3, 1)
        assert try_assign(c, lid) is None
        c.close()

    def test_other_decisions_not_affected(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
        for st in ("docket", "hold", "dismissed", "new"):
            c.execute("insert into public.decisions (lead_id, status) values (%s, %s)", (lid, st))
        c.close()

    # ---- email must be confirmed
    def test_unconfirmed_email_is_not_an_editor(self, seeded):
        admin(seeded, "update auth.users set email_confirmed_at = null where id=%s", EDITOR)
        c = as_user(seeded, EDITOR, "grace@example.org")
        assert c.execute("select public.is_editor() e").fetchone()["e"] is False
        assert c.execute("select count(*) n from public.lead_feed").fetchone()["n"] == 0
        c.close()

    def test_email_must_match_the_account(self, seeded):
        # a token naming an allow-listed email, for an account with another email
        other = str(uuid.uuid4())
        admin(seeded, "insert into auth.users (id, email, email_confirmed_at) values (%s, 'mallory@example.org', now())", other)
        c = as_user(seeded, other, "grace@example.org")
        assert c.execute("select public.is_editor() e").fetchone()["e"] is False
        c.close()

    def test_editor_cannot_read_auth_users_or_call_ladder_helper(self, seeded):
        c = as_user(seeded, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select public.ladder_missing(1)")
        c.close()

    # ---- schema.sql is safe to run again
    def test_schema_reruns_after_new_lead_column_and_keeps_data(self, seeded):
        from conftest import ROOT
        before = q(seeded, "select count(*) n from public.leads")[0]["n"]
        admin(seeded, "alter table public.leads add column extra_note text")
        admin(seeded, (ROOT / "supabase" / "schema.sql").read_text())
        admin(seeded, (ROOT / "supabase" / "schema.sql").read_text())
        assert q(seeded, "select count(*) n from public.leads")[0]["n"] == before
        assert q(seeded, "select count(*) n from public.editors")[0]["n"] == 1
        c = as_user(seeded, EDITOR, "grace@example.org")
        assert c.execute("select count(*) n from public.lead_feed").fetchone()["n"] == before
        c.close()


def test_latest_checks_view_returns_newest_tick_only(seeded):
    c = as_user(seeded, EDITOR, "grace@example.org")
    lid = c.execute("select min(id) i from public.leads").fetchone()["i"]
    for v in (True, False, True, False):
        c.execute("insert into public.checks (lead_id, level, item_index, checked) values (%s, 3, 0, %s)", (lid, v))
    rows = c.execute("select * from public.latest_checks where lead_id=%s", (lid,)).fetchall()
    assert len(rows) == 1 and rows[0]["checked"] is False
    c.close()
    stranger = as_user(seeded, STRANGER, "x@y.z")
    assert stranger.execute("select count(*) n from public.latest_checks").fetchone()["n"] == 0
    stranger.close()


# ======================= C. notifications (2 Dec 2026) ======================
OTHER_ED = str(uuid.uuid4())


@pytest.fixture
def two_editors(seeded):
    """Grace (from `seeded`) plus a second editor, Otieno."""
    admin(seeded, "insert into public.editors (email, name) values ('otieno@example.org', 'Otieno')")
    admin(seeded, "insert into auth.users (id, email, email_confirmed_at) values (%s, 'otieno@example.org', now())",
          OTHER_ED)
    return seeded


def add_sub(c, endpoint, **kw):
    cols = {"endpoint": endpoint, "p256dh": "BPkey", "auth": "authkey", **kw}
    c.execute(f"insert into public.push_subscriptions ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))})",
              tuple(cols.values()))


class TestNotificationAccess:
    def test_editor_upserts_and_reads_own_prefs_only(self, two_editors):
        admin(two_editors, "insert into public.notification_prefs (editor_email, min_severity) "
                           "values ('otieno@example.org', 'High')")
        c = as_user(two_editors, EDITOR, "Grace@Example.org")
        # what supabase-js upsert({...}, {onConflict: 'editor_email'}) sends, twice
        for sev in ("Medium", "High"):
            c.execute("""insert into public.notification_prefs (email_digest, push, min_severity, source_alerts)
                         values (true, false, %s, true)
                         on conflict (editor_email) do update set email_digest = excluded.email_digest,
                           push = excluded.push, min_severity = excluded.min_severity,
                           source_alerts = excluded.source_alerts""", (sev,))
        rows = c.execute("select * from public.notification_prefs").fetchall()
        assert len(rows) == 1 and rows[0]["editor_email"] == "grace@example.org"   # Otieno's row is invisible
        assert rows[0]["min_severity"] == "High" and rows[0]["push"] is False
        c.commit(); c.close()

    def test_editor_upsert_with_email_in_payload(self, two_editors):
        c = as_user(two_editors, EDITOR, "grace@example.org")
        sql = """insert into public.notification_prefs (editor_email, min_severity) values (%s, 'Low')
                 on conflict (editor_email) do update set editor_email = excluded.editor_email,
                   min_severity = excluded.min_severity"""
        c.execute(sql, ("grace@example.org",))
        c.execute(sql, ("grace@example.org",))
        c.close()

    @pytest.mark.parametrize("sql", [
        "insert into public.notification_prefs (editor_email) values ('otieno@example.org')",
        "update public.notification_prefs set editor_email = 'otieno@example.org'",
    ])
    def test_editor_cannot_write_someone_elses_prefs(self, two_editors, sql):
        admin(two_editors, "insert into public.notification_prefs (editor_email) values ('grace@example.org')")
        c = as_user(two_editors, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql)
        c.close()

    def test_editor_cannot_change_others_prefs_rows(self, two_editors):
        admin(two_editors, "insert into public.notification_prefs (editor_email, push) values ('otieno@example.org', true)")
        c = as_user(two_editors, EDITOR, "grace@example.org")
        cur = c.execute("update public.notification_prefs set push = false where editor_email = 'otieno@example.org'")
        assert cur.rowcount == 0
        c.commit(); c.close()
        assert q(two_editors, "select push from public.notification_prefs")[0]["push"] is True

    @pytest.mark.parametrize("sql", [
        "delete from public.notification_prefs",
        "update public.notification_prefs set updated_at = now() - interval '1 year'",
        "update public.push_subscriptions set failures = 0",
        "update public.push_subscriptions set editor_email = 'grace@example.org'",
        "insert into public.push_subscriptions (endpoint, p256dh, auth, failures) values ('https://p.example/1','a','b',5)",
        "insert into public.notifications_log (channel, status) values ('email', 'sent')",
        "insert into public.app_meta (key, value) values ('schema_version', 'x')",
        "update public.app_meta set value = 'x'",
        "update public.leads set notified_at = now()",
    ])
    def test_editor_cannot_tamper(self, two_editors, sql):
        c = as_user(two_editors, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql)
        c.close()

    def test_updated_at_is_set_by_the_database(self, two_editors):
        admin(two_editors, "insert into public.notification_prefs (editor_email, updated_at) "
                           "values ('grace@example.org', now() - interval '2 days')")
        c = as_user(two_editors, EDITOR, "grace@example.org")
        c.execute("update public.notification_prefs set push = false")
        c.commit(); c.close()
        assert q(two_editors, "select updated_at > now() - interval '1 minute' fresh from public.notification_prefs")[0]["fresh"]

    def test_editor_adds_reads_and_removes_own_devices_only(self, two_editors):
        o = as_user(two_editors, OTHER_ED, "otieno@example.org")
        add_sub(o, "https://push.example/otieno")
        o.commit(); o.close()
        c = as_user(two_editors, EDITOR, "grace@example.org")
        add_sub(c, "https://push.example/grace", user_agent="Chrome on Android")
        rows = c.execute("select endpoint, editor_email, failures from public.push_subscriptions").fetchall()
        assert [r["endpoint"] for r in rows] == ["https://push.example/grace"]
        assert rows[0]["editor_email"] == "grace@example.org" and rows[0]["failures"] == 0
        cur = c.execute("delete from public.push_subscriptions where endpoint = 'https://push.example/otieno'")
        assert cur.rowcount == 0                                       # not hers: nothing removed
        cur = c.execute("delete from public.push_subscriptions where endpoint = 'https://push.example/grace'")
        assert cur.rowcount == 1                                         # "turn off" on her device
        c.commit(); c.close()
        assert [r["endpoint"] for r in q(two_editors, "select endpoint from public.push_subscriptions")] == \
            ["https://push.example/otieno"]

    def test_editor_cannot_add_device_for_someone_else(self, two_editors):
        c = as_user(two_editors, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            add_sub(c, "https://push.example/x", editor_email="otieno@example.org")
        c.close()

    def test_push_endpoint_must_be_https(self, two_editors):
        c = as_user(two_editors, EDITOR, "grace@example.org")
        with pytest.raises(psycopg.errors.CheckViolation):
            add_sub(c, "http://169.254.169.254/latest")
        c.close()

    def test_editor_reads_log_and_schema_version(self, two_editors):
        admin(two_editors, "insert into public.notifications_log (channel, recipient, lead_count, status) "
                           "values ('email', 'g***@example.org', 2, 'sent')")
        c = as_user(two_editors, EDITOR, "grace@example.org")
        assert c.execute("select recipient from public.notifications_log").fetchone()["recipient"] == "g***@example.org"
        assert c.execute("select value from public.app_meta where key='schema_version'").fetchone()["value"] == "2026-12-04"
        c.close()

    @pytest.mark.parametrize("table", ["notification_prefs", "push_subscriptions", "notifications_log", "app_meta"])
    def test_visitor_gets_nothing(self, two_editors, table):
        c = as_user(two_editors, None, None, role="anon")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(f"select * from public.{table}")
        c.close()

    @pytest.mark.parametrize("table", ["notification_prefs", "push_subscriptions", "notifications_log", "app_meta"])
    def test_non_editor_sees_nothing(self, two_editors, table):
        admin(two_editors, "insert into public.notification_prefs (editor_email) values ('grace@example.org')")
        admin(two_editors, "insert into public.push_subscriptions (editor_email, endpoint, p256dh, auth) "
                           "values ('grace@example.org', 'https://push.example/g', 'a', 'b')")
        admin(two_editors, "insert into public.notifications_log (channel, status) values ('push', 'sent')")
        c = as_user(two_editors, STRANGER, "someone@else.com")
        assert c.execute(f"select count(*) n from public.{table}").fetchone()["n"] == 0
        c.close()

    def test_non_editor_cannot_save_prefs_or_devices(self, two_editors):
        c = as_user(two_editors, STRANGER, "someone@else.com")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("insert into public.notification_prefs (push) values (true)")
        c.close()
        c = as_user(two_editors, STRANGER, "someone@else.com")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            add_sub(c, "https://push.example/s")
        c.close()


class TestNotifyEndToEnd:
    """notify_after_run against the real database, a real (local) email
    server and a local push service that decrypts what it receives."""

    @pytest.fixture
    def rig(self, two_editors, tmp_path, monkeypatch):
        pytest.importorskip("aiosmtpd")
        monkeypatch.setattr(notify, "PUSH_SERVICES", notify.PUSH_SERVICES + ("127.0.0.1",))   # local fake
        from test_notify import FakePushService, FakeSmtp, make_cert, new_subscriber, new_vapid_private, trust
        cert, key = make_cert(tmp_path)
        trust(monkeypatch, cert)
        smtp = FakeSmtp(cert, key)
        grace_phone = new_subscriber()
        push = FakePushService(cert, key, {"/grace": (grace_phone[0], grace_phone[2])},
                               statuses={"/expired": 410, "/flaky": 500})
        admin(two_editors, "insert into public.notification_prefs (editor_email, min_severity, push) "
                           "values ('otieno@example.org', 'High', false)")
        for path in ("/grace", "/expired", "/flaky"):
            admin(two_editors, "insert into public.push_subscriptions (editor_email, endpoint, p256dh, auth) "
                               "values ('grace@example.org', %s, %s, %s)", push.url(path), grace_phone[1], grace_phone[2])
        admin(two_editors, "insert into public.push_subscriptions (editor_email, endpoint, p256dh, auth) "
                           "values ('otieno@example.org', %s, %s, %s)", push.url("/otieno"), grace_phone[1], grace_phone[2])
        ns = notify.NotifySettings(smtp_host="127.0.0.1", smtp_port=smtp.port, smtp_user="desk@nmg.example",
                                   smtp_password="pw-secret", smtp_from="desk@nmg.example", alert_email="",
                                   dashboard_url="https://grace.github.io/databaiz/",
                                   vapid_private_key=new_vapid_private(), vapid_subject="mailto:desk@nmg.example",
                                   telegram_token="", telegram_chat_id="")
        run_id = q(two_editors, "select max(id) i from public.runs")[0]["i"]
        yield two_editors, ns, smtp, push, run_id
        smtp.stop()
        push.stop()

    def test_digest_push_and_bookkeeping(self, rig):
        db, ns, smtp, push, run_id = rig
        leads = q(db, "select id, severity from public.leads order by id")
        high = [l["id"] for l in leads if l["severity"] == "High"]
        store = Store(db)
        printed = []
        notes = notify.notify_after_run(store, ns, run_id, "ok", [], log=printed.append)

        # email: Grace gets every lead; Otieno (High only) gets just the High ones, or nothing
        to = sorted(m["to"][0] for m in smtp.messages)
        assert to == (["grace@example.org", "otieno@example.org"] if high else ["grace@example.org"])
        grace_mail = smtp.parsed([m["to"][0] for m in smtp.messages].index("grace@example.org"))
        body = grace_mail.get_body(("plain",)).get_content()
        for l in leads:
            assert f"https://grace.github.io/databaiz/#lead-{l['id']}" in body
        assert "AI-generated. Verify before assigning." in body

        # push: Grace's phone decrypts it; the expired one is removed; the flaky one counted; Otieno said no push
        assert push.errors == []
        assert [r["path"] for r in push.received] == ["/grace"]
        assert push.received[0]["payload"]["title"] == f"Lead Desk: {len(leads)} new leads"
        subs = {r["endpoint"].rsplit("/", 1)[1]: r for r in q(db, "select * from public.push_subscriptions")}
        assert "expired" not in subs
        assert subs["flaky"]["failures"] == 1 and subs["grace"]["last_ok_at"] is not None
        assert subs["otieno"]["last_ok_at"] is None

        # every lead marked once; log rows masked; nothing printed shows a full address
        assert all(r["notified_at"] for r in q(db, "select notified_at from public.leads"))
        log = q(db, "select channel, recipient, status from public.notifications_log order by id")
        assert {(r["channel"], r["status"]) for r in log} >= {("email", "sent"), ("push", "sent"), ("push", "failed")}
        assert all("@" not in (r["recipient"] or "") or "***@" in r["recipient"] for r in log)
        assert not any("grace@example.org" in p or "otieno@example.org" in p for p in printed + notes)

        # second run: nothing new, nothing sent
        before = len(smtp.messages)
        notes2 = notify.notify_after_run(store, ns, run_id, "ok", [], log=lambda *a: None)
        assert len(smtp.messages) == before and len(push.received) == 1
        assert any("No new leads" in n for n in notes2), notes2
        store.close()

    def test_old_leads_are_not_sent(self, rig):
        db, ns, smtp, push, run_id = rig
        old = q(db, "select min(id) i from public.leads")[0]["i"]
        admin(db, "update public.leads set created_at = now() - interval '4 days' where id=%s", old)
        store = Store(db)
        notify.notify_after_run(store, ns, run_id, "ok", [], log=lambda *a: None)
        store.close()
        body = smtp.parsed(0).get_body(("plain",)).get_content()
        assert f"#lead-{old}\n" not in body
        assert q(db, "select notified_at from public.leads where id=%s", old)[0]["notified_at"] is None

    def test_alert_when_source_down(self, rig):
        db, ns, smtp, push, run_id = rig
        admin(db, "update public.leads set notified_at = now()")          # no digest this time
        admin(db, "insert into public.notification_prefs (editor_email, source_alerts) values ('grace@example.org', true)")
        ns.alert_email = "boss@example.org"
        store = Store(db)
        notify.notify_after_run(store, ns, run_id, "partial", ["hansard_na"], log=lambda *a: None)
        store.close()
        assert sorted(m["to"][0] for m in smtp.messages) == ["boss@example.org", "grace@example.org"]
        assert smtp.parsed(0)["Subject"] == "Lead Desk: 1 source down"


class TestRunWiring:
    def fixture_web(self, monkeypatch, web):
        from databaiz import run
        monkeypatch.setattr(run, "Web", lambda *a, **k: web)

    def test_real_run_notifies_and_records_notes(self, db, web, monkeypatch):
        from databaiz import run
        self.fixture_web(monkeypatch, web)
        calls = []
        monkeypatch.setattr(notify, "safe_notify_after_run",
                            lambda store, run_id, status, down, log=print, **k: calls.append((run_id, status, down)) or ["hello"])
        monkeypatch.setenv("DATABASE_URL", db)
        code = run.main(["--provider", "mock", "--only", "odpp"])
        assert code == 0 and len(calls) == 1 and calls[0][1] == "ok"
        notes = q(db, "select notes from public.runs where id=%s", calls[0][0])[0]["notes"]
        assert "notify: hello" in notes

    def test_notify_crash_changes_nothing(self, db, web, monkeypatch):
        from databaiz import run
        self.fixture_web(monkeypatch, web)

        def boom(*a, **k):
            raise RuntimeError("smtp exploded")
        monkeypatch.setattr(notify, "safe_notify_after_run", boom)
        monkeypatch.setenv("DATABASE_URL", db)
        assert run.main(["--provider", "mock", "--only", "odpp"]) == 0
        assert q(db, "select status from public.runs")[0]["status"] == "ok"

    def test_notify_with_real_settings_but_nothing_set_up(self, db, web, monkeypatch):
        from databaiz import run
        self.fixture_web(monkeypatch, web)
        for k in ("SMTP_HOST", "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ALERT_EMAIL"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("DATABASE_URL", db)
        assert run.main(["--provider", "mock", "--only", "odpp"]) == 0
        notes = q(db, "select notes from public.runs")[0]["notes"]
        assert "notify: Email digest not set up: SMTP_HOST is empty" in notes

    def test_dry_run_and_live_check_do_not_notify(self, web, monkeypatch):
        from databaiz import run
        self.fixture_web(monkeypatch, web)
        monkeypatch.setattr(notify, "safe_notify_after_run", lambda *a, **k: pytest.fail("must not notify"))
        assert run.main(["--dry-run", "--provider", "mock", "--only", "odpp"]) == 0
        run.main(["--live-check", "--only", "odpp"])


# ======================= D. upgrading from the 19 Nov schema =================
def test_schema_upgrades_from_19_nov_twice_and_keeps_data(web):
    import os
    from conftest import ROOT
    admin_url = os.getenv("TEST_DATABASE_ADMIN_URL")
    if not admin_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL not set")
    name = "dbz_old_" + uuid.uuid4().hex[:8]
    with psycopg.connect(admin_url, autocommit=True) as c:
        c.execute(f'create database "{name}"')
    url = admin_url.rsplit("/", 1)[0] + "/" + name
    try:
        admin(url, (ROOT / "tests" / "supabase_stub.sql").read_text())
        admin(url, (ROOT / "tests" / "fixtures" / "schema_2026-11-19.sql").read_text())
        # the 19 Nov store had no notified_at; a run on the old schema
        with psycopg.connect(url, autocommit=True) as c:
            c.execute("insert into public.sources (id, name, short_name, kind, url) values ('s','S','S','html','https://s.example')")
            c.execute("insert into public.documents (source_id, url, sha256) values ('s', 'https://s.example/1', 'abc')")
            c.execute("insert into public.leads (document_id, headline, summary, severity) values (1, 'h', 's', 'High')")
            c.execute("insert into public.editors (email) values ('grace@example.org')")
        new = (ROOT / "supabase" / "schema.sql").read_text()
        admin(url, new)
        admin(url, new)
        assert q(url, "select count(*) n from public.leads")[0]["n"] == 1
        assert q(url, "select notified_at from public.leads")[0]["notified_at"] is None
        assert q(url, "select value from public.app_meta where key='schema_version'")[0]["value"] == "2026-12-04"
        assert q(url, "select count(*) n from public.app_meta")[0]["n"] == 1
        pols = {r["policyname"] for r in q(url, "select policyname from pg_policies where tablename='notification_prefs'")}
        assert pols == {"editors read own prefs", "editors add own prefs", "editors change own prefs"}
        # the new store works on the upgraded database
        store = Store(url)
        assert [l["headline"] for l in store.leads_to_notify()] == ["h"]
        assert store.notification_recipients()[0]["email_digest"] is True
        lid = q(url, "select id from public.leads")[0]["id"]
        store.record_delivery("email", "grace@example.org", [lid])          # lead_deliveries exists (3 Dec)
        assert store.deliveries([lid]) == {(lid, "email", "grace@example.org")}
        store.close()
    finally:
        with psycopg.connect(admin_url, autocommit=True) as c:
            c.execute(f'drop database "{name}" with (force)')
