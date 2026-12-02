"""Regression tests for problems found on 19 Nov 2026 (live check and review).

Each test names the problem it guards against.
"""
import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import HANSARD_12
from databaiz import analyse, verify
from databaiz.config import load_sources
from databaiz.run import MANUAL, Runner
from databaiz.store import Store
from test_database import picked, q, settings


class FailingAnalyst(analyse.Analyst):
    """Behaves like an AI service that is down."""

    def __init__(self):
        super().__init__("mock", None, None)
        self.calls = 0

    def analyse(self, meta, segment_text):
        self.calls += 1
        raise RuntimeError("AI service unavailable (test)")


class CountingAnalyst(analyse.Analyst):
    def __init__(self):
        super().__init__("mock", None, None)
        self.calls = 0

    def analyse(self, meta, segment_text):
        self.calls += 1
        return super().analyse(meta, segment_text)


def run_with(db, web, sources, analyst, max_ai_calls=40):
    store = Store(db)
    store.sync_sources(sources + [MANUAL])
    runner = Runner(settings(), store, web, analyst, log=lambda *a: None, max_ai_calls=max_ai_calls)
    for s in sources:
        runner.run_source(s)
    runner.run_manual()
    store.close()
    return runner


def add_link(db, url):
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into public.manual_submissions (url, editor_email) values (%s, 'grace@example.org')", (url,))


# ---- editor links must never vanish silently --------------------------
class TestManualLinks:
    def test_ai_failure_keeps_link_queued_then_reports(self, db, web):
        add_link(db, HANSARD_12)
        run_with(db, web, [], FailingAnalyst())
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] is None                 # still queued, not "done"
        run_with(db, web, [], FailingAnalyst())
        run_with(db, web, [], FailingAnalyst())
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] is not None
        assert "Gave up after 3 attempts" in sub["error"] and "AI" in sub["error"]

    def test_ai_recovers_on_next_run(self, db, web):
        add_link(db, HANSARD_12)
        run_with(db, web, [], FailingAnalyst())
        run_with(db, web, [], analyse.Analyst("mock", None, None))
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] and sub["error"] is None
        assert q(db, "select count(*) n from public.leads")[0]["n"] >= 1

    def test_budget_reached_keeps_link_queued(self, db, web):
        add_link(db, HANSARD_12)
        # budget of 1 is spent on the Hansard source first
        run_with(db, web, picked("hansard_na"), analyse.Analyst("mock", None, None), max_ai_calls=1)
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] is None

    def test_link_already_read_by_a_source_is_not_reanalysed(self, db, web):
        run_with(db, web, picked("hansard_na"), analyse.Analyst("mock", None, None))
        before = q(db, "select id, status from public.documents where url=%s", HANSARD_12)[0]
        add_link(db, HANSARD_12)
        counting = CountingAnalyst()
        run_with(db, web, [], counting)
        after = q(db, "select id, status, manual from public.documents where url=%s", HANSARD_12)[0]
        sub = q(db, "select * from public.manual_submissions")[0]
        assert counting.calls == 0
        assert after["status"] == "analysed" and after["id"] == before["id"]
        assert sub["document_id"] == before["id"] and sub["error"] is None

    def test_scanned_pdf_link_tells_the_editor_why(self, db, web):
        add_link(db, "https://example.org/scanned.pdf")
        run_with(db, web, [], analyse.Analyst("mock", None, None))
        sub = q(db, "select * from public.manual_submissions")[0]
        assert sub["processed_at"] and "OCR" in sub["error"]


# ---- retries must not pay the AI twice for the same part --------------
class TestRetries:
    def test_retry_skips_parts_that_already_have_a_lead(self, db, web):
        src = picked("hansard_na")
        run_with(db, web, src, analyse.Analyst("mock", None, None))
        with psycopg.connect(db, autocommit=True) as c:      # pretend the run stopped half-way
            c.execute("update public.documents set status='new' where url=%s", (HANSARD_12,))
        counting = CountingAnalyst()
        run_with(db, web, src, counting)
        assert counting.calls == 0


# ---- level 2 must not raise false alarms on the publisher's own title --
class TestTitleFigures:
    LEAD = {"quote": "The Cabinet Secretary will respond within 14 days.",
            "figures": [], "headline": "Senate sitting at 2.30 p.m. hears roads statement", "summary": ""}
    TEXT = "Hon. Speaker: The Cabinet Secretary will respond within 14 days."
    TITLE = "Thursday, 12th November, 2026 at 2.30 p.m."

    def test_time_from_title_is_found(self):
        c = verify.check(self.LEAD, self.TEXT, context=self.TITLE)
        assert c["figures_ok"] and c["quote_verified"]

    def test_without_title_it_is_flagged(self):
        assert verify.check(self.LEAD, self.TEXT)["figures_ok"] is False

    def test_quote_in_title_only_does_not_verify(self):
        lead = dict(self.LEAD, quote=self.TITLE)
        assert verify.check(lead, self.TEXT, context=self.TITLE)["quote_verified"] is False

    # Red-team findings, 19 Nov 2026: the title must never vouch for a count or an amount.
    def test_title_day_does_not_vouch_for_a_count(self):
        text = "The committee heard that twenty-one Members of Parliament walked out of the sitting on the land report."
        lead = {"quote": "twenty-one Members of Parliament walked out of the sitting", "figures": ["12"],
                "headline": "12 MPs walk out over land compensation", "summary": ""}
        assert verify.check(lead, text, context="Hansard Report - Thursday, 12th November 2026 (P)")["figures_ok"] is False

    def test_title_year_does_not_vouch_for_an_amount(self):
        text = "The Cabinet Secretary told the House that KES 1,950 was paid per acre in compensation for the land."
        lead = {"quote": "KES 1,950 was paid per acre in compensation for the land", "figures": [],
                "headline": "KES 2026 per acre paid in land compensation", "summary": ""}
        assert verify.check(lead, text, context="Hansard Report - Thursday, 12th November 2026 (P)")["figures_ok"] is False

    def test_bare_year_from_title_is_accepted(self):
        lead = dict(self.LEAD, headline="Roads statement in the Senate, 2026")
        assert verify.check(lead, self.TEXT, context=self.TITLE)["figures_ok"] is True


# ---- source settings as checked live on 19 Nov 2026 --------------------
def test_scanned_bills_sources_are_off():
    by_id = {s.id: s for s in load_sources()}
    assert by_id["na_bills"].enabled is False and by_id["senate_bills"].enabled is False
    for sid in ("hansard_na", "hansard_senate", "statement_tracker_na"):
        assert by_id[sid].link_scope == "#block-gavias-vinor-content"


# ---- the real AI call (offline: a fake server stands in for Anthropic) ---
class FakeResp:
    def __init__(self, status, payload=None, text="", headers=None):
        self.status_code, self._p, self.text, self.headers = status, payload, text, headers or {}

    def json(self):
        return self._p


GOOD_LEAD = {"is_newsworthy": True, "skip_reason": "", "headline": "H", "summary": "S", "quote": "Q",
             "figures": [], "category": "Parliament", "severity": "Low", "severity_rule": "r",
             "angle_title": "a", "angle_body": "b", "more_angles": [], "follow_ups": [],
             "legal_flags": "", "human_checks": {"3": [], "4": [], "5": []}}


def ok(payload=GOOD_LEAD, stop="end_turn"):
    import json as _j
    return FakeResp(200, {"stop_reason": stop, "content": [{"type": "text", "text": _j.dumps(payload)}]})


class TestAnthropicCall:
    def run(self, monkeypatch, responses):
        sent = []

        def fake_post(url, headers=None, json=None, timeout=None):
            import copy
            sent.append(copy.deepcopy(json))
            return responses.pop(0)
        monkeypatch.setattr(analyse.requests, "post", fake_post)
        monkeypatch.setattr("time.sleep", lambda s: None)
        return sent

    def test_request_shape(self, monkeypatch):
        monkeypatch.setattr(analyse, "_SKIP", {"effort": False, "format": False})
        sent = self.run(monkeypatch, [ok()])
        out = analyse._anthropic("claude-sonnet-5-5", "k", "SYSTEM", "USER")
        body = sent[0]
        assert out["headline"] == "H"
        assert body["max_tokens"] >= 16000                         # room for thinking + answer
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert body["output_config"]["effort"] == "medium"
        assert body["output_config"]["format"]["type"] == "json_schema"
        assert "temperature" not in body and "thinking" not in body

    def test_cut_off_answer_is_a_clear_error(self, monkeypatch):
        self.run(monkeypatch, [ok(stop="max_tokens")])
        with pytest.raises(analyse.AnalysisError, match="cut off"):
            analyse._anthropic("m", "k", "S", "U")

    def test_refusal_is_a_clear_error(self, monkeypatch):
        r = ok(stop="refusal"); r._p["stop_details"] = {"category": "general_harms"}
        self.run(monkeypatch, [r])
        with pytest.raises(analyse.AnalysisError, match="declined"):
            analyse._anthropic("m", "k", "S", "U")

    def test_busy_service_is_retried(self, monkeypatch):
        sent = self.run(monkeypatch, [FakeResp(529, text="overloaded"), FakeResp(429, headers={"retry-after": "2"}), ok()])
        assert analyse._anthropic("m", "k", "S", "U")["headline"] == "H" and len(sent) == 3

    def test_model_without_effort_falls_back(self, monkeypatch):
        monkeypatch.setattr(analyse, "_SKIP", {"effort": False, "format": False})
        sent = self.run(monkeypatch, [FakeResp(400, text="output_config.effort: Extra inputs are not permitted"), ok(), ok()])
        analyse._anthropic("m", "k", "S", "U")
        assert "effort" not in sent[1]["output_config"] and "format" in sent[1]["output_config"]
        analyse._anthropic("m", "k", "S", "U")            # remembered: no doomed first request
        assert len(sent) == 3 and "effort" not in sent[2]["output_config"]

    def test_schema_error_drops_only_format_and_keeps_effort(self, monkeypatch):
        monkeypatch.setattr(analyse, "_SKIP", {"effort": False, "format": False})
        sent = self.run(monkeypatch, [FakeResp(400, text="output_config.format.schema: 'minItems' is not supported"), ok()])
        analyse._anthropic("m", "k", "S", "U")
        assert sent[1]["output_config"] == {"effort": "medium"}

    def test_unrelated_400_is_not_hidden(self, monkeypatch):
        monkeypatch.setattr(analyse, "_SKIP", {"effort": False, "format": False})
        sent = self.run(monkeypatch, [FakeResp(400, text="messages: text content blocks must be non-empty; format")])
        with pytest.raises(analyse.AnalysisError, match="400"):
            analyse._anthropic("m", "k", "S", "U")
        assert len(sent) == 1

    def test_other_errors_surface(self, monkeypatch):
        self.run(monkeypatch, [FakeResp(401, text="invalid x-api-key")])
        with pytest.raises(analyse.AnalysisError, match="401"):
            analyse._anthropic("m", "k", "S", "U")


class TestRefusalFallback:
    """Server-side refusal fallback (2 Dec 2026): on Sonnet 5.5 / Opus 5.5 a
    declined document is retried on Anthropic's fallback model."""

    def run(self, monkeypatch, responses):
        sent = []

        def fake_post(url, headers=None, json=None, timeout=None):
            import copy
            sent.append((dict(headers), copy.deepcopy(json)))
            return responses.pop(0)
        monkeypatch.setattr(analyse.requests, "post", fake_post)
        monkeypatch.setattr(analyse, "_SKIP", {"effort": False, "format": False, "fallbacks": False})
        return sent

    @pytest.mark.parametrize("model", ["claude-sonnet-5-5", "claude-opus-5-5"])
    def test_fallback_sent_for_new_models(self, monkeypatch, model):
        sent = self.run(monkeypatch, [ok()])
        analyse._anthropic(model, "k", "S", "U")
        headers, body = sent[0]
        assert headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
        assert body["fallbacks"] == "default"
        assert body["output_config"]["effort"] == "medium"        # nothing else changed

    def test_default_model_is_haiku_5_5_without_fallback(self, monkeypatch):
        # Owner's decision 2 Dec: Haiku 5.5 is the paid back-up. Haiku has no
        # server-side fallback (V1 fact-check), so none is sent for it.
        assert analyse.DEFAULT_MODELS["anthropic"] == "claude-haiku-5-5"
        sent = self.run(monkeypatch, [ok()])
        analyse._anthropic("claude-haiku-5-5", "k", "S", "U")
        assert "anthropic-beta" not in sent[0][0] and "fallbacks" not in sent[0][1]

    def test_no_fallback_for_other_models(self, monkeypatch):
        sent = self.run(monkeypatch, [ok()])
        analyse._anthropic("claude-haiku-4-5", "k", "S", "U")
        headers, body = sent[0]
        assert "anthropic-beta" not in headers and "fallbacks" not in body

    @pytest.mark.parametrize("err", ["fallbacks: Extra inputs are not permitted",
                                     "Unexpected value(s) `server-side-fallback-2026-07-01` for the `anthropic-beta` header"])
    def test_rejected_fallback_is_dropped_for_the_rest_of_the_run(self, monkeypatch, err):
        sent = self.run(monkeypatch, [FakeResp(400, text=err), ok(), ok()])
        assert analyse._anthropic("claude-sonnet-5-5", "k", "S", "U")["headline"] == "H"
        assert "anthropic-beta" not in sent[1][0] and "fallbacks" not in sent[1][1]
        assert "output_config" in sent[1][1]                         # only the fallback was dropped
        analyse._anthropic("claude-sonnet-5-5", "k", "S", "U")       # remembered: no doomed first request
        assert len(sent) == 3 and "fallbacks" not in sent[2][1]

    def test_unrelated_400_still_surfaces(self, monkeypatch):
        sent = self.run(monkeypatch, [FakeResp(400, text="messages: text content blocks must be non-empty")])
        with pytest.raises(analyse.AnalysisError, match="400"):
            analyse._anthropic("claude-sonnet-5-5", "k", "S", "U")
        assert len(sent) == 1

    def test_refusal_even_after_fallback_is_a_clear_error(self, monkeypatch):
        r = ok(stop="refusal")
        self.run(monkeypatch, [r])
        with pytest.raises(analyse.AnalysisError, match="declined"):
            analyse._anthropic("claude-sonnet-5-5", "k", "S", "U")


# ---- red-team findings, 19 Nov 2026 (each reproduced, then fixed) -------
from conftest import HANSARD_11, PARL
from databaiz.web import Response


class DeadHostWeb:
    def __init__(self, inner):
        self.inner, self.delay = inner, 0

    def get(self, url, max_bytes=None, allow=None):
        if "typo-host.invalid" in url:
            raise ConnectionError("Name or service not known")
        return self.inner.get(url, max_bytes=max_bytes, allow=allow)


class TestRedTeam:
    def test_dead_host_link_gives_up_after_three_runs(self, db, web):
        add_link(db, "https://typo-host.invalid/report.pdf")
        w = DeadHostWeb(web)
        for _ in range(2):
            run_with(db, w, [], analyse.Analyst("mock", None, None))
        assert q(db, "select processed_at from public.manual_submissions")[0]["processed_at"] is None
        run_with(db, w, [], analyse.Analyst("mock", None, None))
        sub = q(db, "select processed_at, error from public.manual_submissions")[0]
        assert sub["processed_at"] and "could not be reached" in sub["error"]

    def test_editor_link_to_triage_skipped_doc_is_analysed(self, db, web):
        run_with(db, web, picked("hansard_na"), analyse.Analyst("mock", None, None))
        assert q(db, "select status from public.documents where url=%s", HANSARD_11)[0]["status"] == "skipped"
        add_link(db, HANSARD_11)
        run_with(db, web, [], analyse.Analyst("mock", None, None))
        sub = q(db, "select processed_at, error from public.manual_submissions")[0]
        n = q(db, "select count(*) n from public.leads l join public.documents d on d.id=l.document_id "
                  "where d.url=%s", HANSARD_11)[0]["n"]
        assert sub["processed_at"] and n >= 1

    def test_scope_found_but_no_links_is_down(self, db, web):
        web.mapping[PARL + "/the-national-assembly/house-business/hansard"] = (
            b"<html><body><div id='block-gavias-vinor-content'><a href='/documents/h'>Hansard</a></div></body></html>",
            "text/html")
        r = run_with(db, web, picked("hansard_na"), analyse.Analyst("mock", None, None))
        src = q(db, "select last_status, last_error from public.sources where id='hansard_na'")[0]
        assert src["last_status"] == "down" and "changed" in src["last_error"] and "hansard_na" in r.down

    def test_robots_unreachable_counts_as_down(self, db, web):
        class W:
            delay = 0

            def get(s, url, max_bytes=None, allow=None):
                if url.endswith("/robots.txt") and "parliament" in url:
                    return Response(url, 503, b"busy", "text/plain")
                return web.get(url, max_bytes=max_bytes, allow=allow)
        r = run_with(db, W(), picked("hansard_na"), analyse.Analyst("mock", None, None))
        assert "hansard_na" in r.down          # main() then reports the run as 'partial'

    def test_never_new_source_turns_stale_after_first_check(self, db, web):
        from databaiz.store import Store
        st = Store(db)
        st.sync_sources(picked("odpp"))
        assert st.stale_status("odpp") == "ok"            # first check ever
        st.source_checked("odpp", "ok", 0, None)
        assert st.stale_status("odpp") == "stale"         # checked before, never anything new
        st.close()

    def test_budget_stop_is_not_a_failed_attempt(self, db, web):
        src = picked("hansard_na")
        for _ in range(4):
            run_with(db, web, src, analyse.Analyst("mock", None, None), max_ai_calls=1)
        doc = q(db, "select status, attempts from public.documents where url=%s", HANSARD_12)[0]
        assert doc["attempts"] <= 2
        run_with(db, web, src, analyse.Analyst("mock", None, None))
        assert q(db, "select status from public.documents where url=%s", HANSARD_12)[0]["status"] == "analysed"


class TestAssignedLeadStaysChecked:
    """Red-team finding: tick all, Assign, then untick left an Assigned lead
    with an open ladder. Now refused until the lead is moved to Hold."""

    def setup_editor(self, db, web):
        from test_database import EDITOR, as_user, clear_ladder
        run_with(db, web, picked("odpp"), analyse.Analyst("mock", None, None))
        with psycopg.connect(db, autocommit=True) as c:
            c.execute("insert into public.editors (email) values ('grace@example.org')")
            c.execute("insert into auth.users (id, email, email_confirmed_at) values (%s, 'grace@example.org', now())",
                      (EDITOR,))
        c = as_user(db, EDITOR, "grace@example.org")
        lid = c.execute("select id from public.leads where quote_verified and figures_ok order by id limit 1"
                        ).fetchone()["id"]
        clear_ladder(c, lid)
        return c, lid

    def test_untick_after_assign_is_refused(self, db, web):
        from test_database import try_assign
        c, lid = self.setup_editor(db, web)
        assert try_assign(c, lid) is None
        with pytest.raises(psycopg.errors.CheckViolation, match="Move it to Hold first"):
            c.execute("insert into public.checks (lead_id, level, item_index, checked) values (%s, 5, 0, false)",
                      (lid,))
        c.rollback()

    def test_hold_then_untick_is_allowed(self, db, web):
        from test_database import try_assign
        c, lid = self.setup_editor(db, web)
        assert try_assign(c, lid) is None
        c.execute("insert into public.decisions (lead_id, status) values (%s, 'hold')", (lid,))
        c.execute("insert into public.checks (lead_id, level, item_index, checked) values (%s, 5, 0, false)", (lid,))
        assert try_assign(c, lid) is not None          # ladder open again: Assign refused
        c.rollback()


# ---- approach review, 19 Nov 2026 -----------------------------------------
from databaiz import run as run_mod
from databaiz.config import Source


class TestApproachReview:
    """The newsroom's own ladder boxes (checklist.yaml) are always applied;
    the AI only adds marked suggestions. Sub judice is a level-5 box, as in
    Grace's ladder design (level 4 is corroboration)."""

    def checklist(self):
        from databaiz.config import load_checklist
        return load_checklist()

    def test_fixed_boxes_on_every_lead_and_ai_marked(self):
        lead = {"category": "Parliament", "severity": "Low",
                "human_checks": {"3": ["Check the CS's title", "Gazette notice number matches", "Third suggestion"],
                                "4": [], "5": ["Ask the county lawyer"]}}
        run_mod.apply_checklist(load_sources_by_id()["hansard_na"], lead, self.checklist())
        hc = lead["human_checks"]
        fixed3 = self.checklist()["levels"]["3"]["always"]
        assert hc["3"][:len(fixed3)] == fixed3
        assert hc["3"][len(fixed3):] == ["AI suggests: Check the CS's title", "AI suggests: Gazette notice number matches"]   # capped at 2
        assert hc["4"] == self.checklist()["levels"]["4"]["always"]
        assert hc["5"][-1] == "AI suggests: Ask the county lawyer"
        assert not any("Sub judice" in x for v in hc.values() for x in v)

    def test_sub_judice_is_level_5_for_odpp(self):
        lead = {"category": "Public Finance", "severity": "Medium", "human_checks": {}}
        run_mod.apply_checklist(load_sources_by_id()["odpp"], lead, self.checklist())
        assert any(x.startswith("Sub judice") for x in lead["human_checks"]["5"])
        assert not any("Sub judice" in x for x in lead["human_checks"]["4"])

    def test_sub_judice_for_court_category_from_any_source(self):
        lead = {"category": "Courts", "severity": "Low", "human_checks": {}}
        run_mod.apply_checklist(load_sources_by_id()["hansard_na"], lead, self.checklist())
        assert any(x.startswith("Sub judice") for x in lead["human_checks"]["5"])

    def test_high_severity_needs_senior_clearance(self):
        lead = {"category": "Land", "severity": "High", "human_checks": {}}
        run_mod.apply_checklist(load_sources_by_id()["hansard_na"], lead, self.checklist())
        assert any("senior editor" in x for x in lead["human_checks"]["5"])

    def test_ai_cannot_duplicate_or_spoof_a_fixed_box(self):
        fixed = self.checklist()["levels"]["4"]["always"][0]
        lead = {"category": "Other", "severity": "Low",
                "human_checks": {"4": [fixed, "AI suggests: Find the cause list"]}}
        run_mod.apply_checklist(load_sources_by_id()["hansard_na"], lead, self.checklist())
        assert lead["human_checks"]["4"] == [fixed, "AI suggests: Find the cause list"]

    def test_checklist_needs_every_level(self, tmp_path, monkeypatch):
        from databaiz import config
        (tmp_path / "checklist.yaml").write_text("levels:\n  '3': {always: [a]}\n  '4': {always: [b]}\n")
        (tmp_path / "sources.yaml").write_text((config.CONFIG_DIR / "sources.yaml").read_text())
        monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
        with pytest.raises(ValueError, match="exactly"):
            config.load_checklist()

    def test_leads_in_database_carry_the_fixed_boxes(self, db, web):
        run_with(db, web, picked("odpp", "hansard_na"), analyse.Analyst("mock", None, None))
        rows = q(db, "select human_checks, source_id from public.lead_feed")
        fixed3 = self.checklist()["levels"]["3"]["always"]
        assert rows and all(r["human_checks"]["3"][:len(fixed3)] == fixed3 for r in rows)
        assert all(any(x.startswith("Sub judice") for x in r["human_checks"]["5"])
                   for r in rows if r["source_id"] == "odpp")

    def test_prompt_carries_red_flags_and_no_placeholders(self):
        sp = analyse.system_prompt()
        assert "PUBLIC INTEREST:" in sp and "LEGAL:" in sp
        assert "{" + "red_flags}" not in sp and "{" + "house_rules}" not in sp

    def test_fingerprint_changes_with_checklist(self, tmp_path, monkeypatch):
        import shutil
        from databaiz import config
        for f in config.CONFIG_DIR.iterdir():
            shutil.copy(f, tmp_path / f.name)
        before = config.rules_fingerprint()
        monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
        (tmp_path / "checklist.yaml").write_text((tmp_path / "checklist.yaml").read_text() + "\n# edited\n")
        assert config.rules_fingerprint() != before

    def test_run_exits_non_zero_when_a_source_is_down(self, monkeypatch, capsys):
        # A run where a switched-on source is Down must not show a green tick.
        def fake_run_source(self, src):
            self.down.add(src.id)
            self.store.source_checked(src.id, "down", 0, "HTTP 403")
        monkeypatch.setattr(run_mod.Runner, "run_source", fake_run_source)
        code = run_mod.main(["--dry-run", "--provider", "mock", "--only", "odpp"])
        assert code == 1 and "DOWN" in capsys.readouterr().out

    def test_live_check_ignores_switched_off_sources(self, web):
        srcs = [s for s in load_sources() if s.id in ("kenya_law_judgments", "kenya_gazette")]
        assert all(not s.enabled for s in srcs)
        assert run_mod.live_check(srcs, web) == 0


def load_sources_by_id():
    return {s.id: s for s in load_sources()}


# ---- every SQL block printed in the guide must run as printed --------------
def test_guide_sql_runs_as_printed(db, web):
    import re
    from pathlib import Path
    run_with(db, web, picked("odpp", "hansard_na"), analyse.Analyst("mock", None, None))
    docs = Path(__file__).resolve().parent.parent / "docs"
    guide = (docs / "STEP_BY_STEP.md").read_text(encoding="utf-8")   # the one complete guide
    blocks = re.findall(r"```sql\n(.*?)```", guide, re.S)
    # Dec 2026: editors and testers are added in Settings, so the setup guide has one
    # SQL block for the first admin plus three "Measuring your success" queries.
    assert len(blocks) >= 4
    with psycopg.connect(db, autocommit=True) as c:
        for sql in blocks:
            c.execute(sql)        # inserts (editors) and the Section 9 queries
