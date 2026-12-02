"""Tests for the setup check (pipeline/databaiz/doctor.py) and tools/keys.html.

Network services are fakes: a fake HTTP client for Supabase, the AI
services and Telegram, and a small local SMTP server. The database tests
use the real local Postgres (TEST_DATABASE_ADMIN_URL, see conftest.py).
The keys.html test needs Playwright with Chromium, and pywebpush.
"""
import base64
import json
import socketserver
import threading
from pathlib import Path

import psycopg
import pytest

from conftest import ROOT
from databaiz import doctor, notify
from databaiz.doctor import NOT_SET_UP, OK, PROBLEM, Doctor

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

REF = "abcdefghijklmnopqrst"
POOLER = f"postgresql://postgres.{REF}:S3cretDbPass99@aws-0-eu-west-2.pooler.supabase.com:5432/postgres"
PUBLISHABLE = "sb_publishable_TESTtestTESTtest1234"
ANTHROPIC_KEY = "sk-ant-api03-FAKEKEYfakekeyFAKEKEY1234567890"
TG_TOKEN = "123456789:AAFakeTelegramTokenForTests_abcdefghij"
SMTP_PASS = "AppPassw0rdSecret"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def new_vapid_pair():
    k = ec.generate_private_key(ec.SECP256R1())
    d = k.private_numbers().private_value.to_bytes(32, "big")
    pub = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64u(d), b64u(pub)


VAPID_PRIV, VAPID_PUB = new_vapid_pair()


def jwt(payload: dict) -> str:
    return ".".join(b64u(json.dumps(x).encode()) for x in ({"alg": "HS256"}, payload)) + ".sig"


# ------------------------------------------------------------------ fakes
class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text if text is not None else json.dumps(self._body)

    def json(self):
        return self._body


class FakeHTTP:
    """Answers by URL fragment. Records every call."""

    def __init__(self, routes=None):
        self.routes = {
            "/auth/v1/settings": Resp(200, {"disable_signup": True, "external": {"email": True}}),
            "api.anthropic.com": Resp(200, {"content": [{"type": "text", "text": "OK"}]}),
            "api.openai.com": Resp(200, {"choices": [{"message": {"content": "OK"}}]}),
            "generativelanguage": Resp(200, {"candidates": []}),
            "/getMe": Resp(200, {"ok": True, "result": {"username": "leaddesk_bot"}}),
            "/getChat": Resp(200, {"ok": True, "result": {"id": -1001}}),
        }
        self.routes.update(routes or {})
        self.calls = []

    def _answer(self, url, **kw):
        self.calls.append((url, kw))
        for frag, r in self.routes.items():
            if frag in url:
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError(f"unexpected URL {url}")

    def get(self, url, **kw):
        return self._answer(url, **kw)

    def post(self, url, **kw):
        return self._answer(url, **kw)


def write_config_js(path: Path, url=f"https://{REF}.supabase.co", key=PUBLISHABLE, vapid=VAPID_PUB):
    path.write_text(
        "// Example: supabaseUrl: \"https://example.supabase.co\"\n"
        "window.DATABAIZ_CONFIG = {\n"
        f'  supabaseUrl: "{url}",                 // e.g. "https://abcdefghijkl.supabase.co"\n'
        f'  supabasePublishableKey: "{key}",\n'
        '  githubRepo: "Hotsecretz/databaiz",\n'
        f'  vapidPublicKey: "{vapid}",\n'
        '  signInMethod: "password"\n};\n', encoding="utf-8")
    return path


def base_env(**over):
    env = {"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": ANTHROPIC_KEY,
           "CONTACT_EMAIL": "grace.kerongo@nmg.co.ke", "PATH": "/usr/bin"}
    env.update(over)
    return {k: v for k, v in env.items() if v is not None}


def run_one(method, env=None, cfg=None, http=None, send_test=False, tmp_path=None):
    cfg = cfg or write_config_js(tmp_path / "config.js")
    d = Doctor(env=env if env is not None else base_env(), config_js=cfg, send_test=send_test,
               http=http or FakeHTTP(), smtp_timeout=5, log=lambda *a: None)
    getattr(d, method)()
    return d.results


def statuses(results):
    return [(r.status, r.name) for r in results]


def text_of(results):
    return "\n".join(f"{r.status} {r.name} {r.detail} {r.fix}" for r in results)


# ------------------------------------------------------------------ settings files
def test_settings_files_ok(tmp_path):
    res = run_one("check_settings_files", tmp_path=tmp_path)
    assert [r.status for r in res] == [OK, OK]


def test_broken_sources_yaml_is_a_problem(tmp_path, monkeypatch):
    from databaiz import config
    monkeypatch.setattr(config, "load_sources", lambda *a: (_ for _ in ()).throw(ValueError("bad indent on line 7")))
    res = run_one("check_settings_files", tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "line 7" in res[0].detail and "History" in res[0].fix


# ------------------------------------------------------------------ DATABASE_URL shape
@pytest.mark.parametrize("url,expect", [
    ("", "secret is empty"),
    (f"postgresql://postgres.{REF}:[YOUR-PASSWORD]@aws-0-eu-west-2.pooler.supabase.com:5432/postgres",
     "[YOUR-DATABASE-PASSWORD]"),
    (f"postgresql://postgres.{REF}:[YOUR-DATABASE-PASSWORD]@aws-0-eu-west-2.pooler.supabase.com:5432/postgres",
     "[YOUR-DATABASE-PASSWORD]"),
    (f"postgresql://postgres:pw12345@db.{REF}.supabase.co:5432/postgres", "Direct connection"),
    (f"postgresql://postgres.{REF}:pw12345@aws-0-eu-west-2.pooler.supabase.com:6543/postgres", "Transaction pooler"),
    (f"postgresql://postgres:pw12345@aws-0-eu-west-2.pooler.supabase.com:5432/postgres", "postgres.<your project id>"),
    (f"\"{POOLER}\"", "quotation marks"),
    ("https://example.org/db", "postgresql://"),
    (f"postgresql://postgres.{REF}@aws-0-eu-west-2.pooler.supabase.com:5432/postgres", "no password"),
])
def test_bad_database_url_is_explained(tmp_path, url, expect):
    res = run_one("check_database", env=base_env(DATABASE_URL=url), tmp_path=tmp_path)
    assert res[0].status == PROBLEM, res
    assert expect in res[0].detail + res[0].fix
    assert "Session pooler" in res[0].fix or "quotation" in res[0].fix or "password" in res[0].fix
    assert "S3cretDbPass99" not in text_of(res)


def test_unreachable_database_is_a_problem_with_fix(tmp_path):
    url = "postgresql://postgres:pw@127.0.0.1:1/postgres"
    res = run_one("check_database", env=base_env(DATABASE_URL=url), tmp_path=tmp_path)
    assert statuses(res)[0] == (OK, "Database address (DATABASE_URL)")
    assert res[1].status == PROBLEM and res[1].name == "Database connection"
    assert res[1].fix


# ------------------------------------------------------------------ database (real Postgres)
def _add_editor(url, email="grace@nmg.co.ke", account="confirmed"):
    """An editor on the list, with a Supabase Auth account ('confirmed',
    'unconfirmed') or none (None)."""
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("insert into public.editors (email) values (%s) on conflict do nothing", (email,))
        if account:
            c.execute("insert into auth.users (id, email, email_confirmed_at) values (gen_random_uuid(), %s, "
                      + ("now()" if account == "confirmed" else "null") + ")", (email,))


def test_database_current_schema_is_ok(db, tmp_path):
    _add_editor(db)
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("update public.editors set is_admin = true")
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    assert all(r.status == OK for r in res), text_of(res)
    names = [r.name for r in res]
    assert names == ["Database address (DATABASE_URL)", "Database connection", "Database tables",
                     "Editors list", "Admins", "Row level security"]
    assert "g***@nmg.co.ke" in text_of(res) and "grace@" not in text_of(res)


def test_database_old_schema_says_run_schema_again(db, tmp_path):
    _add_editor(db)
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("update public.app_meta set value = '2026-11-19' where key = 'schema_version'")
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    t = next(r for r in res if r.name == "Database tables")
    assert t.status == PROBLEM and "2026-11-19" in t.detail and "schema.sql" in t.fix


def test_database_without_app_meta_says_run_schema_again(db, tmp_path):
    _add_editor(db)
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("drop table public.app_meta")
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    t = next(r for r in res if r.name == "Database tables")
    assert t.status == PROBLEM and "schema.sql" in t.fix


def test_database_empty_schema_and_no_editors_and_rls_off(db, tmp_path):
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    ed = next(r for r in res if r.name == "Editors list")
    assert ed.status == PROBLEM and "Table Editor > editors" in ed.fix
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("alter table public.leads disable row level security")
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    rls = next(r for r in res if r.name == "Row level security")
    assert rls.status == PROBLEM and "leads" in rls.detail


def test_database_with_no_tables(tmp_path):
    import os
    import uuid
    admin = os.getenv("TEST_DATABASE_ADMIN_URL")
    if not admin:
        pytest.skip("TEST_DATABASE_ADMIN_URL not set")
    name = "dbz_" + uuid.uuid4().hex[:10]
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'create database "{name}"')
    try:
        url = admin.rsplit("/", 1)[0] + "/" + name
        res = run_one("check_database", env=base_env(DATABASE_URL=url), tmp_path=tmp_path)
        t = res[-1]
        assert t.name == "Database tables" and t.status == PROBLEM and "SQL Editor" in t.fix
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'drop database "{name}" with (force)')


# ------------------------------------------------------------------ config.js
def test_config_js_ok_and_signups_off(tmp_path):
    http = FakeHTTP()
    res = run_one("check_config_js", http=http, tmp_path=tmp_path)
    assert [r.status for r in res] == [OK, OK, OK], text_of(res)
    url, kw = http.calls[0]
    assert url == f"https://{REF}.supabase.co/auth/v1/settings" and kw["headers"]["apikey"] == PUBLISHABLE


@pytest.mark.parametrize("key", ["sb_secret_ABCDEFGH12345678",
                                 jwt({"role": "service_role", "iss": "supabase"})])
def test_secret_key_in_config_js(tmp_path, key):
    cfg = write_config_js(tmp_path / "config.js", key=key)
    http = FakeHTTP()
    res = run_one("check_config_js", cfg=cfg, http=http, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "SECRET" in res[0].detail
    assert "Remove it now and rotate it" in res[0].fix
    assert http.calls == []           # never send the secret key anywhere
    assert key not in text_of(res)


def test_legacy_anon_jwt_is_accepted(tmp_path):
    cfg = write_config_js(tmp_path / "config.js", key=jwt({"role": "anon"}))
    res = run_one("check_config_js", cfg=cfg, tmp_path=tmp_path)
    assert res[0].status == OK


def test_signups_enabled_is_a_problem(tmp_path):
    http = FakeHTTP({"/auth/v1/settings": Resp(200, {"disable_signup": False})})
    res = run_one("check_config_js", http=http, tmp_path=tmp_path)
    s = res[-1]
    assert s.name == "Supabase sign-ups" and s.status == PROBLEM
    assert "Allow new users to sign up" in s.fix


def test_config_js_demo_mode_and_wrong_key_and_other_project(tmp_path):
    res = run_one("check_config_js", cfg=write_config_js(tmp_path / "c1.js", url="", key=""), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "demo" in res[0].detail
    res = run_one("check_config_js", cfg=write_config_js(tmp_path / "c2.js", key="hello"), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "sb_publishable_" in res[0].fix
    other = POOLER.replace(REF, "zzzzzzzzzzzzzzzzzzzz")
    res = run_one("check_config_js", env=base_env(DATABASE_URL=other), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "different Supabase projects" in res[0].detail


def test_project_refuses_key(tmp_path):
    http = FakeHTTP({"/auth/v1/settings": Resp(401, {"message": "Invalid API key"})})
    res = run_one("check_config_js", http=http, tmp_path=tmp_path)
    assert res[-1].status == PROBLEM and res[-1].name == "Supabase project"


def test_config_js_comments_are_ignored(tmp_path):
    cfg = tmp_path / "config.js"
    cfg.write_text((ROOT / "config.js").read_text(encoding="utf-8"), encoding="utf-8")
    values = doctor.read_config_js(cfg)
    assert values["supabaseUrl"] == "" and values["supabasePublishableKey"] == ""


# ------------------------------------------------------------------ AI key
@pytest.mark.parametrize("status,body,expect", [
    (401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}, "key is wrong"),
    (403, {"error": {"type": "permission_error", "message": "not allowed"}}, "not allowed"),
    (404, {"error": {"type": "not_found_error", "message": "model: claude-nope"}}, "does not know the model"),
    (400, {"error": {"type": "invalid_request_error",
                     "message": "Your credit balance is too low to access the Anthropic API."}}, "no credit"),
    (429, {"error": {"type": "rate_limit_error", "message": "slow down"}}, None),
    (529, {"error": {"type": "overloaded_error"}}, "having trouble"),
])
def test_ai_errors_explained(tmp_path, status, body, expect):
    http = FakeHTTP({"api.anthropic.com": Resp(status, body)})
    res = run_one("check_ai", http=http, tmp_path=tmp_path)
    assert res[0].name == "AI order" and res[0].status == OK
    if expect is None:
        assert res[-1].status == OK
    else:
        assert res[-1].status == PROBLEM and expect in res[-1].detail, text_of(res)
    assert ANTHROPIC_KEY not in text_of(res)


def test_ai_ok_makes_one_tiny_call(tmp_path):
    http = FakeHTTP()
    res = run_one("check_ai", env=base_env(LLM_MODEL="claude-test-1"), http=http, tmp_path=tmp_path)
    assert [r.status for r in res] == [OK, OK]
    assert "Anthropic Claude (claude-test-1, key from GitHub)" in res[0].detail
    (url, kw), = http.calls
    assert url == "https://api.anthropic.com/v1/messages"
    assert kw["json"]["max_tokens"] == 16 and kw["json"]["model"] == "claude-test-1"
    assert kw["json"]["messages"][0]["content"] == "Reply with OK"


def test_ai_default_model_and_other_providers(tmp_path):
    from databaiz.analyse import DEFAULT_MODELS
    http = FakeHTTP()
    run_one("check_ai", http=http, tmp_path=tmp_path)
    assert http.calls[0][1]["json"]["model"] == DEFAULT_MODELS["anthropic"]
    for prov, var in (("openai", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY")):
        http = FakeHTTP()
        res = run_one("check_ai", env=base_env(LLM_PROVIDER=prov, ANTHROPIC_API_KEY=None, **{var: "k-123456789"}),
                      http=http, tmp_path=tmp_path)
        assert all(r.status == OK for r in res), text_of(res)
    http = FakeHTTP({"generativelanguage": Resp(400, {"error": {"status": "INVALID_ARGUMENT",
                                                                "message": "API key not valid."}})})
    res = run_one("check_ai", env=base_env(LLM_PROVIDER="gemini", ANTHROPIC_API_KEY=None,
                                           GEMINI_API_KEY="k-123456789"), http=http, tmp_path=tmp_path)
    assert res[-1].status == PROBLEM and "Google says this key is not valid" in res[-1].detail


def test_ai_missing_key_skips_to_the_next_one(tmp_path):
    env = base_env(ANTHROPIC_API_KEY=None, OPENAI_API_KEY="sk-proj-xyz12345")
    res = run_one("check_ai", env=env, tmp_path=tmp_path)
    assert res[0].status == OK and "Anthropic Claude is in the AI order but has no key" in res[0].detail
    assert res[-1].name == "AI key (OPENAI_API_KEY)" and res[-1].status == OK
    res = run_one("check_ai", env=base_env(LLM_PROVIDER="github", ANTHROPIC_API_KEY=None), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "'github' is not an AI service" in res[0].detail
    assert res[-1].status == PROBLEM and "No AI is set up" in res[-1].detail and "Settings > AI" in res[-1].fix


# ------------------------------------------------------------------ email (local fake SMTP server)
class _SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server
        w = lambda s: self.wfile.write((s + "\r\n").encode())
        w("220 fake ESMTP")
        while True:
            line = self.rfile.readline().decode().strip()
            if not line:
                return
            cmd = line.split(" ", 1)[0].upper()
            if cmd in ("EHLO", "HELO"):
                w("250-fake"); w("250 AUTH PLAIN")
            elif cmd == "AUTH":
                parts = line.split(" ")
                raw = base64.b64decode(parts[2]).split(b"\0")
                user, pw = raw[1].decode(), raw[2].decode()
                srv.logins.append(user)
                if (user, pw) == (srv.user, srv.password):
                    w("235 2.7.0 Authentication successful")
                else:
                    w("535 5.7.8 Username and Password not accepted")
            elif cmd == "QUIT":
                w("221 bye"); return
            else:
                w("250 ok")


@pytest.fixture
def smtp_server():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SMTPHandler)
    srv.daemon_threads = True
    srv.user, srv.password, srv.logins = "grace@gmail.com", SMTP_PASS, []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def smtp_env(srv, password=SMTP_PASS, **over):
    return base_env(SMTP_HOST="127.0.0.1", SMTP_PORT=str(srv.server_address[1]), SMTP_USER="grace@gmail.com",
                    SMTP_PASSWORD=password, **over)


def test_email_not_set_up(tmp_path):
    res = run_one("check_email", tmp_path=tmp_path)
    assert res[0].status == NOT_SET_UP and "SMTP_HOST" in res[0].detail


def test_email_half_set_up(tmp_path):
    res = run_one("check_email", env=base_env(SMTP_HOST="smtp.gmail.com"), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "SMTP_USER" in res[0].detail


def test_email_login_ok(tmp_path, smtp_server):
    res = run_one("check_email", env=smtp_env(smtp_server), tmp_path=tmp_path)
    assert res[0].status == OK, text_of(res)
    assert smtp_server.logins == ["grace@gmail.com"]
    assert "grace@gmail.com" not in text_of(res)


def test_email_auth_failure(tmp_path, smtp_server):
    res = run_one("check_email", env=smtp_env(smtp_server, password="wrong-password"), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "refused" in res[0].detail and "535" in res[0].detail
    assert "SMTP_PASSWORD" in res[0].fix


def test_email_gmail_hint(tmp_path, monkeypatch):
    import smtplib

    class GmailRefuses:
        def __init__(self, *a, **k): pass
        def ehlo(self): pass
        def has_extn(self, x): return True
        def starttls(self, **k): pass
        def login(self, u, p): raise smtplib.SMTPAuthenticationError(534, b"Application-specific password required")
        def quit(self): pass

    monkeypatch.setattr(doctor.smtplib, "SMTP", GmailRefuses)
    env = base_env(SMTP_HOST="smtp.gmail.com", SMTP_USER="grace@gmail.com", SMTP_PASSWORD="normalpass")
    res = run_one("check_email", env=env, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "App Password" in res[0].fix


def test_email_unreachable_server(tmp_path):
    env = base_env(SMTP_HOST="127.0.0.1", SMTP_PORT="1", SMTP_USER="grace@gmail.com", SMTP_PASSWORD="x123456")
    res = run_one("check_email", env=env, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "Could not reach" in res[0].detail


def test_email_send_test_goes_to_alert_email(tmp_path, smtp_server, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda ns, to, subj, text, html=None: sent.append((to, subj)))
    res = run_one("check_email", env=smtp_env(smtp_server, ALERT_EMAIL="desk@nmg.co.ke"), send_test=True,
                  tmp_path=tmp_path)
    assert [r.status for r in res] == [OK, OK]
    assert sent == [(["desk@nmg.co.ke"], "Lead Desk test email")]
    assert "d***@nmg.co.ke" in res[1].detail


def test_email_send_test_failure(tmp_path, smtp_server, monkeypatch):
    def boom(*a, **k):
        raise notify.NotifyError("the email server refused the address(es) d***@nmg.co.ke")
    monkeypatch.setattr(notify, "send_email", boom)
    res = run_one("check_email", env=smtp_env(smtp_server), send_test=True, tmp_path=tmp_path)
    assert res[-1].status == PROBLEM and res[-1].name == "Test email"


# ------------------------------------------------------------------ push keys
def test_push_matching_pair_ok(tmp_path):
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=VAPID_PRIV), tmp_path=tmp_path)
    assert res[0].status == OK, text_of(res)
    assert VAPID_PRIV not in text_of(res)


def test_push_mismatched_halves(tmp_path):
    other_priv, _ = new_vapid_pair()
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=other_priv), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "two halves do not match" in res[0].detail
    assert "tools/keys.html" in res[0].fix and "config.js" in res[0].fix


def test_push_not_set_up_and_half_set_up(tmp_path):
    cfg = write_config_js(tmp_path / "c.js", vapid="")
    assert run_one("check_push", cfg=cfg, tmp_path=tmp_path)[0].status == NOT_SET_UP
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=VAPID_PRIV), cfg=cfg, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "no vapidPublicKey" in res[0].detail
    res = run_one("check_push", tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "VAPID_PRIVATE_KEY secret is empty" in res[0].detail


def test_push_bad_private_key_and_private_key_in_config_js(tmp_path):
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY="not-a-key"), tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "not a valid key" in res[0].detail
    cfg = write_config_js(tmp_path / "c.js", vapid=VAPID_PRIV)
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=VAPID_PRIV), cfg=cfg, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "PRIVATE key" in res[0].detail and "Remove it" in res[0].fix
    cfg = write_config_js(tmp_path / "c2.js", vapid="abc")
    res = run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=VAPID_PRIV), cfg=cfg, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "not a valid public key" in res[0].detail


def test_send_test_push_to_every_subscription(db, tmp_path, monkeypatch):
    _add_editor(db)
    with psycopg.connect(db, autocommit=True) as c:
        for i, who in enumerate(["grace@nmg.co.ke", "grace@nmg.co.ke", "ed@nmg.co.ke"]):
            c.execute("insert into public.push_subscriptions (editor_email, endpoint, p256dh, auth) "
                      "values (%s,%s,'p','a')", (who, f"https://fcm.googleapis.com/fcm/send/{i}"))
    sent = []

    def fake_push(ns, sub, payload):
        sent.append((sub["endpoint"], payload))
        return 410 if sub["endpoint"].endswith("/2") else 201

    monkeypatch.setattr(notify, "send_push", fake_push)
    env = base_env(DATABASE_URL=db, VAPID_PRIVATE_KEY=VAPID_PRIV, DASHBOARD_URL="https://hotsecretz.github.io/databaiz/")
    d = Doctor(env=env, config_js=write_config_js(tmp_path / "config.js"), send_test=True, http=FakeHTTP())
    d.check_database()
    d.check_push()
    t = d.results[-1]
    assert t.name == "Test push" and t.status == OK and "Sent to 2 of 3" in t.detail
    assert len(sent) == 3
    assert sent[0][1]["body"] == "Lead Desk test: notifications work on this device"
    assert sent[0][1]["data"]["url"] == "https://hotsecretz.github.io/databaiz/"
    assert "ed@nmg.co.ke" not in t.detail and "e***@nmg.co.ke" in t.detail


def test_no_test_push_without_send_test(db, tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "send_push", lambda *a: pytest.fail("must not send"))
    env = base_env(DATABASE_URL=db, VAPID_PRIVATE_KEY=VAPID_PRIV)
    d = Doctor(env=env, config_js=write_config_js(tmp_path / "config.js"), http=FakeHTTP())
    d.check_database()
    d.check_push()
    assert d.results[-1].name == "Push notifications"


# ------------------------------------------------------------------ Telegram
def tg_env(**over):
    return base_env(TELEGRAM_BOT_TOKEN=TG_TOKEN, TELEGRAM_CHAT_ID="-1001234567890", **over)


def test_telegram_ok_and_send_test(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "telegram_send", lambda ns, text: sent.append((ns.telegram_chat_id, text)))
    http = FakeHTTP()
    res = run_one("check_telegram", env=tg_env(), http=http, send_test=True, tmp_path=tmp_path)
    assert [r.status for r in res] == [OK, OK], text_of(res)
    assert "@leaddesk_bot" in res[0].detail
    assert sent and sent[0][0] == "-1001234567890"
    assert TG_TOKEN not in text_of(res)


def test_telegram_wrong_token(tmp_path):
    http = FakeHTTP({"/getMe": Resp(401, {"ok": False, "description": "Unauthorized"})})
    res = run_one("check_telegram", env=tg_env(), http=http, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "BotFather" in res[0].fix


def test_telegram_bot_not_in_chat(tmp_path):
    http = FakeHTTP({"/getChat": Resp(400, {"ok": False, "description": "Bad Request: chat not found"})})
    res = run_one("check_telegram", env=tg_env(), http=http, tmp_path=tmp_path)
    assert res[0].status == PROBLEM and "-100" in res[0].fix


def test_telegram_not_set_up_and_half(tmp_path):
    assert run_one("check_telegram", tmp_path=tmp_path)[0].status == NOT_SET_UP
    res = run_one("check_telegram", env=base_env(TELEGRAM_CHAT_ID="-100123"), tmp_path=tmp_path)
    assert res[0].status == PROBLEM


# ------------------------------------------------------------------ contact email
@pytest.mark.parametrize("value,status", [("", PROBLEM), ("newsroom@example.com", PROBLEM),
                                          ("not an email", PROBLEM), ("grace@nmg.co.ke", OK)])
def test_contact_email(tmp_path, value, status):
    res = run_one("check_contact_email", env=base_env(CONTACT_EMAIL=value), tmp_path=tmp_path)
    assert res[0].status == status
    assert "grace@nmg.co.ke" not in text_of(res)


# ------------------------------------------------------------------ whole run, isolation, masking, exit code
def full_doctor(tmp_path, env, http=None, send_test=False):
    return Doctor(env=env, config_js=write_config_js(tmp_path / "config.js"), send_test=send_test,
                  http=http or FakeHTTP(), smtp_timeout=5)


def test_one_crash_does_not_hide_the_others(tmp_path, monkeypatch):
    d = full_doctor(tmp_path, base_env())
    monkeypatch.setattr(d, "check_ai", lambda: 1 / 0)
    res = d.run()
    names = [r.name for r in res]
    assert "AI key" in names and "Contact email (CONTACT_EMAIL)" in names and "Telegram" in names
    crash = res[names.index("AI key")]
    assert crash.status == PROBLEM and "ZeroDivisionError" in crash.detail


def test_nothing_secret_or_email_is_ever_printed(tmp_path, monkeypatch, smtp_server, capsys):
    """Every secret and every full email address is hidden, even when a
    service echoes the key back in its error message."""
    env = smtp_env(smtp_server, password="wrong-password-xyz",
                   DATABASE_URL="postgresql://postgres:VerySecretPw123@127.0.0.1:1/postgres",
                   ALERT_EMAIL="alerts.desk@nmg.co.ke", VAPID_PRIVATE_KEY=VAPID_PRIV,
                   TELEGRAM_BOT_TOKEN=TG_TOKEN, TELEGRAM_CHAT_ID="-1001234567890",
                   CONTACT_EMAIL="grace.kerongo@nmg.co.ke")
    http = FakeHTTP({
        "api.anthropic.com": Resp(401, text=f'{{"error":"invalid x-api-key {ANTHROPIC_KEY} for grace.kerongo@nmg.co.ke"}}'),
        "/getMe": Resp(200, {"result": {"username": "bot"}}),
        "/getChat": __import__("requests").ConnectionError(f"https://api.telegram.org/bot{TG_TOKEN}/getChat failed"),
    })
    d = full_doctor(tmp_path, env, http=http)
    monkeypatch.setattr(d, "check_settings_files",
                        lambda: d.add(PROBLEM, "x", f"echo {ANTHROPIC_KEY} {SMTP_PASS} grace.kerongo@nmg.co.ke"))
    res = d.run()
    out = "\n".join(doctor.render(res, d.scrub)) + doctor.render_markdown(res, d.scrub)
    secrets = [ANTHROPIC_KEY, TG_TOKEN, VAPID_PRIV, "VerySecretPw123", "wrong-password-xyz",
               "grace.kerongo@nmg.co.ke", "alerts.desk@nmg.co.ke", "grace@gmail.com"]
    for s in secrets:
        assert s not in out, s
    assert "g***@nmg.co.ke" in out


def test_main_exit_codes_and_summary(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    for k in list(__import__("os").environ):
        if k in doctor.SECRET_VARS or k.startswith(("SMTP_", "TELEGRAM_", "LLM_")) or k in ("CONTACT_EMAIL", "ALERT_EMAIL"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert doctor.main([]) == 1                       # nothing configured: problems
    out = capsys.readouterr().out
    assert "PROBLEM" in out and "NOT SET UP (optional)" in out
    assert out.strip().splitlines()[-1].endswith("not set up")
    assert "## Lead Desk setup check" in summary.read_text()

    monkeypatch.setattr(Doctor, "run", lambda self: [doctor.Result(OK, "a", "fine"),
                                                     doctor.Result(NOT_SET_UP, "b", "off")])
    assert doctor.main([]) == 0
    assert "1 OK, 0 problems, 1 not set up" in capsys.readouterr().out


def test_summary_line_counts():
    rs = [doctor.Result(OK, "a", "")] * 7 + [doctor.Result(PROBLEM, "b", "")] + [doctor.Result(NOT_SET_UP, "c", "")] * 2
    assert doctor.summary_line(rs) == "7 OK, 1 problem, 2 not set up"


# ------------------------------------------------------------------ workflow file
def test_setup_check_workflow():
    import yaml
    wf = yaml.safe_load((ROOT / ".github/workflows/setup-check.yml").read_text())
    daily = yaml.safe_load((ROOT / ".github/workflows/daily-pipeline.yml").read_text())
    on = wf.get("on") or wf.get(True)
    assert list(on) == ["workflow_dispatch"]
    assert on["workflow_dispatch"]["inputs"]["send_test"]["type"] == "boolean"
    assert wf["permissions"] == {"contents": "read"}
    steps = wf["jobs"]["check"]["steps"]
    uses = [s["uses"] for s in steps if "uses" in s]
    daily_uses = {s["uses"] for s in daily["jobs"]["pipeline"]["steps"] if "uses" in s}
    assert set(uses) <= daily_uses
    env = steps[-1]["env"]
    for name in ("DATABASE_URL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "SMTP_PASSWORD",
                 "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN"):
        assert env[name] == "${{ secrets.%s }}" % name
    for name in ("LLM_MODEL", "CONTACT_EMAIL", "SMTP_HOST", "SMTP_USER", "SMTP_FROM", "ALERT_EMAIL",
                 "DASHBOARD_URL", "TELEGRAM_CHAT_ID"):
        assert env[name] == "${{ vars.%s }}" % name
    assert "--send-test" in steps[-1]["run"] and "databaiz.doctor" in steps[-1]["run"]


# ------------------------------------------------------------------ tools/keys.html (browser)
def test_keys_html_makes_a_working_pair(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    pywebpush = pytest.importorskip("pywebpush")
    import http.server

    page_path = ROOT / "tools" / "keys.html"
    html = page_path.read_text(encoding="utf-8")
    assert "<script src" not in html and "http://" not in html.replace("http://www.w3.org", "")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context()
        page = ctx.new_page()
        external = []
        page.on("request", lambda r: external.append(r.url) if not r.url.startswith(("file:", "data:")) else None)
        page.goto(page_path.as_uri())
        page.click("#make")
        page.wait_for_function("document.getElementById('private').value.length > 0")
        public = page.input_value("#public")
        private = page.input_value("#private")
        assert page.is_visible("text=Public key: paste into config.js as vapidPublicKey")
        assert page.is_visible("text=Private key: paste into GitHub Secrets as VAPID_PRIVATE_KEY")
        assert page.is_visible("text=Never put the private key in config.js.")
        page.click("#make")                               # a second press makes a different pair
        page.wait_for_function(f"document.getElementById('private').value !== {json.dumps(private)}")
        assert page.input_value("#public") != public
        browser.close()
    assert external == []                                 # works offline: nothing fetched

    assert len(base64.urlsafe_b64decode(private + "==")) == 32 and "=" not in private
    raw_pub = base64.urlsafe_b64decode(public + "=" * (-len(public) % 4))
    assert len(raw_pub) == 65 and raw_pub[0] == 4
    assert notify.vapid_public_key(private) == public

    # The doctor agrees the two halves match.
    cfg = write_config_js(tmp_path / "config.js", vapid=public)
    assert run_one("check_push", env=base_env(VAPID_PRIVATE_KEY=private), cfg=cfg, tmp_path=tmp_path)[0].status == OK

    # pywebpush accepts the private key and signs with the matching public key.
    seen = {}

    class Endpoint(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["auth"] = self.headers.get("Authorization", "")
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(201); self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Endpoint)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    browser_key = ec.generate_private_key(ec.SECP256R1())
    sub = {"endpoint": f"http://127.0.0.1:{srv.server_address[1]}/push/abc",
           "keys": {"p256dh": b64u(browser_key.public_key().public_bytes(
               serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
                    "auth": b64u(b"0123456789abcdef")}}
    r = pywebpush.webpush(sub, json.dumps({"title": "t"}), vapid_private_key=private,
                          vapid_claims={"sub": "mailto:test@example.com"})
    srv.server_close()
    assert r.status_code == 201
    assert f"k={public}" in seen["auth"].replace(" ", "")
