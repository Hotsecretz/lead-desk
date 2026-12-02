"""Regression tests for the red-team review of 2 Dec 2026 (logs/R1-redteam.md).

Each test names the finding it guards against (F1 ... F10).
"""
import json

import psycopg
import pytest
import requests

from databaiz import analyse, doctor, notify, run
from databaiz.config import Settings
from databaiz.doctor import NOT_SET_UP, OK, PROBLEM
from databaiz.secrets import Scrubber, password_problem
from databaiz.store import Store
from test_database import admin, as_user, q, EDITOR, seeded, two_editors  # noqa: F401 (fixtures)
from test_doctor import FakeHTTP, Resp, base_env, run_one, text_of, write_config_js, _add_editor
from test_notify import FakeStore, TG_TOKEN, lead, new_vapid_private, ns, person, sub

NOTIFY_ENV = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "ALERT_EMAIL",
              "DASHBOARD_URL", "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
              "CONTACT_EMAIL", "GITHUB_REPOSITORY", "LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY",
              "OPENAI_API_KEY", "GEMINI_API_KEY", "DATABASE_URL"]


@pytest.fixture
def clean_env(monkeypatch):
    for k in NOTIFY_ENV:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


# ============================================================ F1 secrets
BAD_DSNS = [  # (address, pieces of the password that must never be printed)
    ("postgresql://postgres.abcdefghij:MyS3cret%Pw@127.0.0.1:1/postgres", ["MyS3cret%Pw", "MyS3cret"]),
    ("postgresql://postgres.abcdefghij:MyS3cret@Pw99@127.0.0.1:1/postgres", ["MyS3cret", "Pw99"]),
    ("postgresql://postgres.abcdefghij:Sec ret99@127.0.0.1:1/postgres", ["Sec ret99", "ret99"]),
    ("postgresql://postgres.abcdefghij:Secr3t#Pass@127.0.0.1:1/postgres", ["Secr3t", "Pass@"]),
]


@pytest.mark.parametrize("dsn,pieces", BAD_DSNS)
def test_f1_run_never_prints_database_password(clean_env, capsys, dsn, pieces):
    clean_env.setenv("DATABASE_URL", dsn)
    code = run.main(["--provider", "mock", "--only", "odpp"])
    out = capsys.readouterr()
    text = out.out + out.err
    assert code == 2
    assert "Could not connect to the database" in text and "letters and numbers" in text
    for p in pieces:
        assert p not in text, (p, text)


def test_f1_scrubber_hides_every_fragment_of_the_password():
    env = {"DATABASE_URL": "postgresql://postgres.abc:MyS3cret@Pw99@host.example:5432/postgres"}
    s = Scrubber(env)
    for msg in ['failed to resolve host "Pw99@aws-0.pooler.invalid"', 'invalid token "MyS3cret@Pw99"',
                "password MyS3cret rejected"]:
        assert "Pw99" not in s(msg) and "MyS3cret" not in s(msg)
    pct = Scrubber({"DATABASE_URL": "postgresql://u:p%40ssw0rdX@h/db"})
    assert "p@ssw0rdX" not in pct("the password p@ssw0rdX") and "p%40ssw0rdX" not in pct("p%40ssw0rdX")
    keys = Scrubber({"ANTHROPIC_API_KEY": "sk-ant-api03-SECRETVALUE\n", "TELEGRAM_BOT_TOKEN": TG_TOKEN,
                     "SMTP_PASSWORD": "AppPw-123456", "VAPID_PRIVATE_KEY": "v" * 43})
    t = keys(f"header value 'sk-ant-api03-SECRETVALUE\\n' bot{TG_TOKEN} AppPw-123456 {'v' * 43} a@b.org")
    assert "SECRETVALUE" not in t and TG_TOKEN.split(":")[1] not in t and "AppPw" not in t and "v" * 43 not in t
    assert "a***@b.org" in t


def test_f1_ai_key_never_reaches_documents_or_run_notes(db, web, clean_env):
    key = "sk-ant-api03-SECRETVALUE"
    clean_env.setenv("ANTHROPIC_API_KEY", key + "\n")
    clean_env.setenv("DATABASE_URL", db)
    clean_env.setattr(run, "Web", lambda *a, **k: web)

    class Leaky(analyse.Analyst):
        def analyse(self, meta, text):
            raise requests.exceptions.InvalidHeader(f"Invalid leading whitespace in header value: '{key}\\n'")
    clean_env.setattr(analyse, "Analyst", lambda p, m, k: Leaky("mock", None, None))
    run.main(["--provider", "mock", "--only", "odpp"])
    blob = json.dumps(q(db, "select error from public.documents")) + json.dumps(q(db, "select notes from public.runs"))
    assert key not in blob and "SECRETVALUE" not in blob
    assert "[hidden]" in blob


def test_f1_notify_notes_and_log_never_hold_a_secret(clean_env):
    clean_env.setenv("DATABASE_URL", "postgresql://u:DbPassw0rd99@h/db")

    def bad(*a, **k):
        raise notify.NotifyError("server said DbPassw0rd99 is wrong")
    clean_env.setattr(notify, "send_email", bad)
    st = FakeStore([lead(1)], [person("grace@nmg.co.ke")])
    notes = notify.notify_after_run(st, ns(), 1, "ok", [], log=lambda *a: None)
    assert not any("DbPassw0rd99" in n for n in notes)
    assert not any("DbPassw0rd99" in str(r) for r in st.log)


@pytest.mark.parametrize("pw", ["MyS3cret%Pw", "My%40Pw", "Sec ret", "a@b", "a/b", "a#b", "a?b"])
def test_f1_doctor_flags_password_symbols_before_connecting(tmp_path, monkeypatch, pw):
    import psycopg as pg
    monkeypatch.setattr(pg, "connect", lambda *a, **k: pytest.fail("must not connect"))
    url = f"postgresql://postgres.abcdefghijklmnopqrst:{pw}@aws-0-eu-west-2.pooler.supabase.com:5432/postgres"
    res = run_one("check_database", env=base_env(DATABASE_URL=url), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and len(res) == 1
    assert "use only letters and numbers" in res[0].fix.lower()
    assert "Reset database password" in res[0].fix
    assert password_problem(url)


def test_f1_plain_password_is_not_flagged():
    assert password_problem("postgresql://postgres.abc:S3cretDbPass99@aws-0.pooler.supabase.com:5432/postgres") is None


# ============================================================ F2 AI outage
class Dead(analyse.Analyst):
    message = "Anthropic API 400: Your credit balance is too low"
    calls = 0

    def analyse(self, meta, text):
        type(self).calls += 1
        raise analyse.AnalysisError(self.message)


def _ai_env(env, db, web, analyst_cls):
    env.setenv("DATABASE_URL", db)
    env.setenv("ALERT_EMAIL", "boss@nmg.co.ke")
    for k, v in {"SMTP_HOST": "127.0.0.1", "SMTP_USER": "desk@nmg.co.ke", "SMTP_PASSWORD": "pw-123456"}.items():
        env.setenv(k, v)
    env.setattr(run, "Web", lambda *a, **k: web)
    env.setattr(analyse, "Analyst", lambda p, m, k: analyst_cls("mock", None, None))
    sent = []
    env.setattr(notify, "send_email", lambda n, to, subj, text, html=None: sent.append((to, subj, text)))
    return sent


@pytest.mark.parametrize("message,reason", [
    ("Anthropic API 400: Your credit balance is too low", "no credit"),
    ("Anthropic API 401: invalid x-api-key", "The AI key was refused: check ANTHROPIC_API_KEY"),
    ("Anthropic API 404: model: claude-nope not_found_error", "does not know the model"),
])
def test_f2_account_error_is_loud_and_loses_no_document(db, web, clean_env, capsys, message, reason):
    Dead.message, Dead.calls = message, 0
    sent = _ai_env(clean_env, db, web, Dead)
    for day in range(4):
        code = run.main(["--provider", "mock", "--only", "odpp"])
        assert code == 1                                         # GitHub emails the owner
    assert Dead.calls == 4                                       # one call per run, then it stops asking
    runs = q(db, "select status from public.runs order by id")
    assert [r["status"] for r in runs] == ["failed"] * 4
    docs = q(db, "select status, attempts from public.documents")
    assert docs and all(d["attempts"] < 3 for d in docs)        # never given up on
    assert not any(d["status"] == "analysed" for d in docs)
    alerts = [s for s in sent if s[0] == ["boss@nmg.co.ke"]]
    assert len(alerts) == 4 and alerts[0][1] == "Lead Desk: the daily run failed" and reason in alerts[0][2]
    assert reason in capsys.readouterr().out


def test_f2_ai_comes_back_and_documents_are_analysed(db, web, clean_env):
    Dead.message, Dead.calls = "Anthropic API 401: invalid x-api-key", 0
    _ai_env(clean_env, db, web, Dead)
    for _ in range(3):
        run.main(["--provider", "mock", "--only", "odpp"])
    clean_env.setattr(analyse, "Analyst", lambda p, m, k: _RealMock())
    assert run.main(["--provider", "mock", "--only", "odpp"]) == 0
    assert q(db, "select count(*) n from public.leads")[0]["n"] > 0


class _RealMock(analyse.Analyst):
    def __init__(self):
        super().__init__("mock", None, None)


class AllFailService(analyse.Analyst):
    calls = 0

    def analyse(self, meta, text):
        type(self).calls += 1
        raise RuntimeError("ConnectionError: AI service unreachable")


def test_f2_every_call_failing_is_an_outage(db, web, clean_env):
    AllFailService.calls = 0
    sent = _ai_env(clean_env, db, web, AllFailService)
    assert run.main(["--provider", "mock", "--only", "odpp"]) == 1
    assert AllFailService.calls == 2                                  # both ODPP documents tried
    assert q(db, "select status from public.runs")[0]["status"] == "failed"
    assert all(d["attempts"] == 0 for d in q(db, "select attempts from public.documents"))
    assert any("failed for every document" in s[2] for s in sent)


def test_f2_outage_stops_asking_after_three_failures(db, web):
    from test_database import picked
    from test_pipeline_fixes import run_with
    AllFailService.calls = 0
    r = run_with(db, web, picked("odpp", "hansard_na"), AllFailService("mock", None, None))
    assert AllFailService.calls == run.Runner.OUTAGE_AFTER == 3
    assert r.ai_down and "failed for every document" in r.ai_down
    assert all(d["attempts"] == 0 for d in q(db, "select attempts from public.documents"))


class Flaky(_RealMock):
    """The first call is busy (HTTP 529 after retries); the rest work."""
    calls = 0

    def analyse(self, meta, text):
        type(self).calls += 1
        if type(self).calls == 1:
            raise analyse.AnalysisError("Anthropic API 529: overloaded")
        return super().analyse(meta, text)


def test_f2_transient_error_keeps_todays_behaviour(db, web, clean_env):
    Flaky.calls = 0
    _ai_env(clean_env, db, web, lambda *a: Flaky())
    assert run.main(["--provider", "mock", "--only", "odpp"]) == 0
    assert q(db, "select status from public.runs")[0]["status"] == "ok"
    errs = q(db, "select attempts from public.documents where status='error'")
    # 4 Dec: a busy service (503/529, timeout) is temporary, so the attempt is
    # given back; the document is still tried again next run.
    assert len(errs) == 1 and errs[0]["attempts"] == 0


def test_f2_classify():
    assert run.classify_ai_error("Anthropic API 403: permission_error", "ANTHROPIC_API_KEY")[0] == "account"
    assert run.classify_ai_error("OpenAI API 429: insufficient_quota")[0] == "account"
    assert run.classify_ai_error("InvalidHeader: Invalid trailing whitespace")[0] == "account"
    assert run.classify_ai_error("Anthropic API 529: overloaded")[0] == "service"
    assert run.classify_ai_error("Anthropic API 400: prompt is too long")[0] == "document"
    assert run.classify_ai_error("The AI declined this document (safety filter)")[0] == "document"


# ============================================================ F3 whitespace
def test_f3_pipeline_and_doctor_read_the_same_values(clean_env):
    clean_env.setenv("LLM_PROVIDER", " Anthropic\n")
    clean_env.setenv("LLM_MODEL", "claude-sonnet-5-5 ")
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-ant-xyz\n")
    clean_env.setenv("DATABASE_URL", "postgresql://u:p@h/postgres\n")
    clean_env.setenv("CONTACT_EMAIL", " desk@nmg.co.ke ")
    s = Settings.from_env()
    assert (s.provider, s.model, s.api_key, s.database_url, s.contact_email) == \
        ("anthropic", "claude-sonnet-5-5", "sk-ant-xyz", "postgresql://u:p@h/postgres", "desk@nmg.co.ke")
    analyse.Analyst(s.provider, s.model, s.api_key)                    # no "Unknown LLM_PROVIDER"
    clean_env.setenv("SMTP_PASSWORD", "app-password\n")
    clean_env.setenv("TELEGRAM_CHAT_ID", " -100123\n")
    n = notify.NotifySettings.from_env()
    assert n.smtp_password == "app-password" and n.telegram_chat_id == "-100123"


# ============================================================ F4 config.js, ALERT_EMAIL, DASHBOARD_URL
def _broken(tmp_path):
    p = write_config_js(tmp_path / "config.js")
    p.write_text(p.read_text().replace('.supabase.co",', '.supabase.co"', 1))   # the missing comma
    return p


@pytest.mark.parametrize("node", [True, False])
def test_f4_broken_config_js_is_a_problem(tmp_path, monkeypatch, node):
    import shutil
    if not node:
        monkeypatch.setattr(shutil, "which", lambda *a, **k: None)
    elif not shutil.which("node"):
        pytest.skip("Node.js not installed")
    res = run_one("check_config_js", cfg=_broken(tmp_path), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and len(res) == 1
    assert "config.js has a typing mistake (often a missing comma or quotation mark)" in res[0].detail
    good = run_one("check_config_js", tmp_path=tmp_path)
    assert good[0].status == OK


def test_f4_shipped_config_js_is_valid_without_node():
    from conftest import ROOT
    assert doctor._config_js_fallback((ROOT / "config.js").read_text()) is None
    assert doctor.config_js_error(ROOT / "config.js") is None


@pytest.mark.parametrize("value,status", [
    (None, NOT_SET_UP), ("grace@nmg.co.ke", OK), ("grace@nmg.co.ke, desk@nmg.co.ke", OK),
    ("grace at nmg", PROBLEM), ("grace@nmg.co.ke, oops", PROBLEM)])
def test_f4_alert_email_check(tmp_path, value, status):
    res = run_one("check_alert_email", env=base_env(ALERT_EMAIL=value), tmp_path=tmp_path)
    assert res[0].status == status
    assert "grace@" not in text_of(res)


@pytest.mark.parametrize("value,status", [
    (None, OK), ("https://grace.github.io/lead-desk/", OK), ("grace.github.io/lead-desk", PROBLEM),
    ("http://grace.github.io/lead-desk/", PROBLEM)])
def test_f4_dashboard_url_check(tmp_path, value, status):
    res = run_one("check_dashboard_url", env=base_env(DASHBOARD_URL=value), tmp_path=tmp_path)
    assert res[0].status == status
    if status == PROBLEM:
        assert "https://" in res[0].fix


def test_f4_new_checks_run_in_the_full_doctor():
    names = [n for n, _ in doctor.Doctor(env={}).checks()]
    assert "Alert email" in names and "Dashboard address" in names


# ============================================================ F5 per-person delivery
def test_f5_one_failed_email_costs_nobody_else_and_is_retried(monkeypatch):
    st = FakeStore([lead(1, "High"), lead(2, "Low")], [person("alice@nmg.co.ke"), person("bob@nmg.co.ke")])
    got = []

    def send(n, to, subj, text, html=None):
        if to[0].startswith("bob") and len(got) < 5:
            raise notify.NotifyError("could not send through h:587: timed out")
        got.append((to[0], subj))
    monkeypatch.setattr(notify, "send_email", send)
    notify.notify_after_run(st, ns(), 1, "ok", [], log=lambda *a: None)
    assert got == [("alice@nmg.co.ke", "Lead Desk: 2 new leads (1 High)")]
    got.extend([None] * 5)                                           # bob's mailbox works again
    notify.notify_after_run(st, ns(), 2, "ok", [], log=lambda *a: None)
    assert got[-1] == ("bob@nmg.co.ke", "Lead Desk: 2 new leads (1 High)")
    assert sum(1 for g in got if g and g[0] == "alice@nmg.co.ke") == 1      # no duplicate for alice


def test_f5_telegram_success_does_not_swallow_failed_email(monkeypatch):
    st = FakeStore([lead(1)], [person("bob@nmg.co.ke")])
    tg, mails = [], []
    monkeypatch.setattr(notify, "telegram_send", lambda n, text: tg.append(text))
    monkeypatch.setattr(notify, "send_email", lambda *a, **k: (_ for _ in ()).throw(notify.NotifyError("down")))
    s = ns(telegram_token=TG_TOKEN, telegram_chat_id="-100123")
    notify.notify_after_run(st, s, 1, "ok", [], log=lambda *a: None)
    monkeypatch.setattr(notify, "send_email", lambda n, to, *a, **k: mails.append(to))
    notify.notify_after_run(st, s, 2, "ok", [], log=lambda *a: None)
    assert mails == [["bob@nmg.co.ke"]] and len(tg) == 1                     # telegram not repeated


def test_f5_delivery_recorded_right_after_each_send(monkeypatch):
    """A run killed half-way does not resend to the people already served."""
    st = FakeStore([lead(1)], [person("alice@nmg.co.ke"), person("bob@nmg.co.ke")])

    def send(n, to, *a, **k):
        if to[0].startswith("bob"):
            raise KeyboardInterrupt                                   # the job is cancelled here
    monkeypatch.setattr(notify, "send_email", send)
    with pytest.raises(KeyboardInterrupt):
        notify.notify_after_run(st, ns(), 1, "ok", [], log=lambda *a: None)
    assert (1, "email", "alice@nmg.co.ke") in st.delivered


def test_f5_database_per_person_delivery(two_editors, monkeypatch):
    db = two_editors
    store = Store(db)
    ids = [r["id"] for r in q(db, "select id from public.leads order by id")]
    calls = []

    def send(n, to, subj, text, html=None):
        calls.append(to[0])
        if to[0] == "otieno@example.org" and calls.count(to[0]) == 1:
            raise notify.NotifyError("mailbox full")
    monkeypatch.setattr(notify, "send_email", send)
    notify.notify_after_run(store, ns(), None, "ok", [], log=lambda *a: None)
    rows = q(db, "select lead_id, channel, recipient from public.lead_deliveries order by 1")
    assert {r["recipient"] for r in rows} == {"grace@example.org"} and len(rows) == len(ids)
    assert all(r["notified_at"] for r in q(db, "select notified_at from public.leads"))
    notify.notify_after_run(store, ns(), None, "ok", [], log=lambda *a: None)
    assert calls == ["grace@example.org", "otieno@example.org", "otieno@example.org"]
    notify.notify_after_run(store, ns(), None, "ok", [], log=lambda *a: None)
    assert len(calls) == 3                                                  # nobody twice
    # legacy: a lead marked notified before lead_deliveries existed is not resent
    admin(db, "delete from public.lead_deliveries")
    assert store.leads_to_notify() == []
    store.close()


def test_f5_lead_deliveries_is_closed_to_the_dashboard(two_editors):
    admin(two_editors, "insert into public.lead_deliveries (lead_id, channel, recipient) "
                       "select min(id), 'email', 'grace@example.org' from public.leads")
    c = as_user(two_editors, EDITOR, "grace@example.org")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("select * from public.lead_deliveries")
    c.close()
    anon = as_user(two_editors, None, "", role="anon")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        anon.execute("insert into public.lead_deliveries (lead_id, channel, recipient) values (1, 'email', 'x')")
    anon.close()
    assert q(two_editors, "select relrowsecurity from pg_class where relname='lead_deliveries'")[0]["relrowsecurity"]


def test_f5_schema_version_everywhere():
    from conftest import ROOT
    assert doctor.SCHEMA_VERSION == "2026-12-04"
    assert "'schema_version', '2026-12-04'" in (ROOT / "supabase" / "schema.sql").read_text()


def test_f5_schema_runs_twice(db):
    from conftest import ROOT
    admin(db, (ROOT / "supabase" / "schema.sql").read_text())
    admin(db, (ROOT / "supabase" / "schema.sql").read_text())
    assert q(db, "select value from public.app_meta where key='schema_version'")[0]["value"] == "2026-12-04"


# ============================================================ F6 dashboard url, vapid subject
@pytest.mark.parametrize("raw,want", [
    ("hotsecretz.github.io/databaiz", "https://hotsecretz.github.io/databaiz/"),
    ("https://hotsecretz.github.io/databaiz", "https://hotsecretz.github.io/databaiz/"),
    (" https://x.example/app/ \n", "https://x.example/app/")])
def test_f6_dashboard_url_normalised(clean_env, raw, want):
    clean_env.setenv("DASHBOARD_URL", raw)
    n = notify.NotifySettings.from_env()
    assert n.dashboard_url == want
    assert notify.lead_link(n, 7) == want + "#lead-7"


def test_f6_vapid_subject_is_never_an_example_address(clean_env):
    clean_env.setenv("VAPID_PRIVATE_KEY", new_vapid_private())
    clean_env.setenv("CONTACT_EMAIL", "newsroom@example.com")
    clean_env.setenv("DASHBOARD_URL", "https://x.example/")
    n = notify.NotifySettings.from_env()
    assert n.vapid_subject == "" and "example.com" not in n.vapid_subject
    ok, why = n.push_ready()
    assert not ok and "SMTP_FROM, SMTP_USER or ALERT_EMAIL" in why
    clean_env.setenv("ALERT_EMAIL", "boss@nmg.co.ke, x@nmg.co.ke")
    assert notify.NotifySettings.from_env().vapid_subject == "mailto:boss@nmg.co.ke"
    clean_env.setenv("SMTP_USER", "desk@nmg.co.ke")
    assert notify.NotifySettings.from_env().vapid_subject == "mailto:desk@nmg.co.ke"


# ============================================================ F7 Telegram length
def test_f7_telegram_message_fits_and_never_cuts_an_entity():
    s = ns(telegram_token=TG_TOKEN, telegram_chat_id="-100")
    big = [{"id": i, "severity": "High", "headline": "A&B <Co> " * 30, "source_short_name": "S&P"}
           for i in range(10)]
    t = notify.telegram_text(s, big)
    assert len(t) <= notify.TELEGRAM_MAX
    assert t.count("<a ") == t.count("</a>") and t.count("<i>") == t.count("</i>")
    assert "more on the dashboard." in t and t.endswith("</i>")
    import re
    assert not re.search(r"&[a-z]*$", t.split("\n")[-4])                  # no half entity
    shown = t.count("<a ")
    assert f"and {10 - shown} more on the dashboard" in t


def test_f7_telegram_send_does_not_slice(monkeypatch):
    seen = {}

    class R:
        status_code = 200

        def json(self):
            return {"ok": True}
    monkeypatch.setattr(notify.requests, "post", lambda url, json=None, **k: seen.update(json) or R())
    notify.telegram_send(ns(telegram_token=TG_TOKEN, telegram_chat_id="-1"), "x" * 10)
    assert seen["text"] == "x" * 10


# ============================================================ F8 provenance
def test_f8_fallback_model_is_recorded(monkeypatch):
    good = {"is_newsworthy": True, "skip_reason": "", "headline": "h", "summary": "s", "quote": "q",
            "figures": [], "category": "Other", "severity": "Low", "severity_rule": "r", "angle_title": "a",
            "angle_body": "b", "more_angles": [], "follow_ups": [], "legal_flags": "",
            "human_checks": {"3": [], "4": [], "5": []}}

    class R:
        status_code = 200
        text = ""

        def __init__(self, model):
            self.model = model

        def json(self):
            return {"model": self.model, "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": json.dumps(good)}]}
    a = analyse.Analyst("anthropic", "claude-sonnet-5-5", "k")
    monkeypatch.setattr(analyse, "_post_with_retry", lambda *x, **k: R("claude-sonnet-5"))
    lead_ = a.analyse({"source_name": "S", "url": "u"}, "text")
    assert "_answered_by" not in lead_
    assert a.last_label == "anthropic:claude-sonnet-5 (fallback from claude-sonnet-5-5)"
    monkeypatch.setattr(analyse, "_post_with_retry", lambda *x, **k: R("claude-sonnet-5-5"))
    a.analyse({"source_name": "S", "url": "u"}, "text")
    assert a.last_label == "anthropic:claude-sonnet-5-5"


def test_f8_runner_stores_the_answering_model(db, web):
    from test_pipeline_fixes import run_with
    from test_database import picked

    class Fallback(_RealMock):
        def analyse(self, meta, text):
            out = super().analyse(meta, text)
            self.last_label = "anthropic:claude-sonnet-5 (fallback from claude-sonnet-5-5)"
            return out
    run_with(db, web, picked("odpp"), Fallback())
    models = {r["model"] for r in q(db, "select model from public.leads")}
    assert models == {"anthropic:claude-sonnet-5 (fallback from claude-sonnet-5-5)"}


# ============================================================ F9 doctor false OKs
def test_f9_telegram_getchat_network_error_is_not_ok(tmp_path):
    http = FakeHTTP({"/getChat": requests.ConnectionError("no route")})
    res = run_one("check_telegram", env=base_env(TELEGRAM_BOT_TOKEN=TG_TOKEN, TELEGRAM_CHAT_ID="-1001234"),
                  http=http, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "could not be checked" in res[0].detail


@pytest.mark.parametrize("account,ok", [("confirmed", True), ("unconfirmed", False), (None, False)])
def test_f9_editors_need_a_confirmed_account(db, tmp_path, account, ok):
    _add_editor(db, "grace@nmg.co.ke", account=account)
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    ed = next(r for r in res if r.name == "Editors list")
    assert (ed.status == OK) is ok
    if not ok:
        assert "g***@nmg.co.ke" in ed.detail and "grace@" not in text_of(res)
        assert ("no account" if account is None else "not confirmed") in ed.detail


# ============================================================ F10 push hardening
@pytest.mark.parametrize("endpoint,ok", [
    ("https://fcm.googleapis.com/fcm/send/abc", True),
    ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("https://wns2-db5p.notify.windows.com/w/?token=x", True),
    ("https://web.push.apple.com/QGx", True),
    ("https://api.push.apple.com/x", True),
    ("http://fcm.googleapis.com/fcm/send/abc", False),
    ("https://169.254.169.254/latest", False),
    ("https://evilfcm.googleapis.com.attacker.example/x", False),
    ("https://notfcm.googleapis.com.evil/x", False)])
def test_f10_known_push_services(endpoint, ok):
    assert notify.known_push_service(endpoint) is ok


def test_f10_unknown_endpoint_is_skipped_with_a_note(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_push", lambda n, s, p: sent.append(s["id"]) or 201)
    bad = dict(sub(2), endpoint="https://169.254.169.254/latest")
    st = FakeStore([lead(1)], [], [sub(1), bad])
    notes = notify.notify_after_run(st, ns(smtp_host="", vapid_private_key=new_vapid_private()), 1, "ok", [],
                                    log=lambda *a: None)
    assert sent == [1]
    assert any("not on a known push service" in n for n in notes)


def test_f10_push_request_has_a_10_second_timeout(monkeypatch):
    import pywebpush
    seen = {}

    class R:
        status_code = 201
    monkeypatch.setattr(pywebpush, "webpush", lambda *a, **k: seen.update(k) or R())
    from test_notify import new_subscriber
    _, p256dh, auth = new_subscriber()
    notify.send_push(ns(vapid_private_key=new_vapid_private()),
                     {"endpoint": "https://fcm.googleapis.com/x", "p256dh": p256dh, "auth": auth}, {"t": 1})
    assert seen["timeout"] == 10


def test_f10_at_most_10_devices_per_editor(two_editors):
    c = as_user(two_editors, EDITOR, "grace@example.org")
    for i in range(10):
        c.execute("insert into public.push_subscriptions (endpoint, p256dh, auth) values (%s, 'p', 'a')",
                  (f"https://fcm.googleapis.com/fcm/send/{i}",))
    with pytest.raises(psycopg.errors.CheckViolation, match="10 devices"):
        c.execute("insert into public.push_subscriptions (endpoint, p256dh, auth) values "
                  "('https://fcm.googleapis.com/fcm/send/x', 'p', 'a')")
    c.close()


def test_f1_tiny_secret_does_not_mangle_notes():
    assert notify._scrub("Push notifications not set up: empty", "p") == "Push notifications not set up: empty"
