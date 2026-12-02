"""Admin settings (contract part 2, 2 to 4 Dec 2026).

A. Database: admins, write-only keys, settings, testers. Real Postgres,
   with the dashboard's roles (anon, authenticated) as in Supabase.
B. Choosing the AI: precedence, back-up order, free-tier cap.
C. Switching and fallback against fake AI services on this computer, one
   per request shape (Gemini, Anthropic, OpenAI-compatible).
D. Tester invites against a fake Supabase Admin API and a fake SMTP server.
"""
import dataclasses
import http.server
import json
import re
import threading
import uuid

import psycopg
import pytest

from conftest import ROOT
from databaiz import admin, analyse, notify, providers, run
from databaiz.secrets import Scrubber, doubled_paste
from test_database import as_user, picked, q

ADMIN, EDITOR, OTHER = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
GEMINI_KEY = "AQ.Ab8RN6-FakeGeminiKey-0123456789abcdefghijklmnopqrstuv"     # new 53-ish format, no AIza
SECRET_VALUES = {"GEMINI_API_KEY": GEMINI_KEY, "ANTHROPIC_API_KEY": "sk-ant-api03-ZZZsecretZZZ0123456789",
                 "SMTP_PASSWORD": "abcdefghijklmnop", "SUPABASE_SECRET_KEY": "sb_secret_ZZZtopsecretZZZ012345"}

ADMIN_FUNCS = [("set_secret", "%s, %s", ("GEMINI_API_KEY", GEMINI_KEY)),
               ("clear_secret", "%s", ("GEMINI_API_KEY",)),
               ("secret_status", "", ()),
               ("set_setting", "%s, %s::jsonb", ("contact_email", '"x@nmg.co.ke"')),
               ("add_editor", "%s, %s", ("new@nmg.co.ke", "New")),
               ("remove_editor", "%s", ("bob@nmg.co.ke",)),
               ("set_admin", "%s, %s", ("bob@nmg.co.ke", True)),
               ("editor_list", "", ())]


def sql(db, text, *args):
    with psycopg.connect(db, autocommit=True) as c:
        c.execute(text, args or None)


@pytest.fixture
def team(db):
    """Grace (admin), Bob (editor), both with confirmed logins."""
    sql(db, "insert into public.editors (email, name, newsroom, is_admin) values "
            "('grace@nmg.co.ke', 'Grace', 'NMG', true), ('bob@nmg.co.ke', 'Bob', 'NMG', false)")
    for uid, e in ((ADMIN, "grace@nmg.co.ke"), (EDITOR, "bob@nmg.co.ke"), (OTHER, "eve@gmail.com")):
        sql(db, "insert into auth.users (id, email, email_confirmed_at) values (%s, %s, now())", uid, e)
    return db


def call(db, uid, email, fn, argsql="", args=(), role="authenticated"):
    """Call public.fn as a dashboard user. Returns (rows, error)."""
    c = as_user(db, uid, email, role)
    try:
        cur = c.execute(f"select * from public.{fn}({argsql})", args or None)
        rows = cur.fetchall() if cur.description else []
        c.commit()
        return rows, None
    except psycopg.Error as e:
        c.rollback()
        return None, e
    finally:
        c.close()


def as_admin(db, fn, argsql="", args=()):
    rows, err = call(db, ADMIN, "grace@nmg.co.ke", fn, argsql, args)
    if err:
        raise err
    return rows


# ============================================================ A. database
def test_schema_version_and_runs_twice(db):
    sql(db, (ROOT / "supabase" / "schema.sql").read_text())
    assert q(db, "select value from public.app_meta where key='schema_version'")[0]["value"] == "2026-12-04"
    from databaiz import doctor
    assert doctor.SCHEMA_VERSION == "2026-12-04"


@pytest.mark.parametrize("old", ["schema_2026-11-19.sql", "schema_2026-12-03.sql"])
def test_schema_upgrades_from_older_versions_twice(old):
    import os
    admin_url = os.getenv("TEST_DATABASE_ADMIN_URL")
    if not admin_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL not set")
    name = "dbz_up_" + uuid.uuid4().hex[:8]
    sql(admin_url, f'create database "{name}"')
    url = admin_url.rsplit("/", 1)[0] + "/" + name
    try:
        sql(url, (ROOT / "tests" / "supabase_stub.sql").read_text())
        sql(url, (ROOT / "tests" / "fixtures" / old).read_text())
        sql(url, "insert into public.editors (email) values ('grace@nmg.co.ke')")
        new = (ROOT / "supabase" / "schema.sql").read_text()
        sql(url, new)
        sql(url, new)
        assert q(url, "select is_admin from public.editors")[0]["is_admin"] is False
        sql(url, "select public.make_first_admin('Grace@NMG.co.ke ')")
        assert q(url, "select email, is_admin from public.editors") == [{"email": "grace@nmg.co.ke", "is_admin": True}]
        assert q(url, "select value from public.app_meta where key='schema_version'")[0]["value"] == "2026-12-04"
        assert len(q(url, "select * from public.ai_providers")) == len(providers.PROVIDERS)
    finally:
        sql(admin_url, f'drop database "{name}" with (force)')


def test_schema_seed_matches_the_python_registry(db):
    """One source of truth: schema.sql's seed and providers.py agree."""
    rows = q(db, "select id, label, key_name, key_url, models, free, notes, position from public.ai_providers order by position")
    assert rows == providers.registry_rows()
    assert providers.schema_seed_sql() in (ROOT / "supabase" / "schema.sql").read_text()


def test_secret_names_match_everywhere():
    text = (ROOT / "supabase" / "schema.sql").read_text()
    names = re.search(r"select array\[([^\]]+)\];\s*\$\$;\s*revoke all on function private.secret_names", text).group(1)
    sql_names = set(re.findall(r"'([A-Z_]+)'", names))
    assert sql_names == set(admin.SECRET_NAMES)
    assert {p.key_name for p in providers.PROVIDERS.values()} <= sql_names
    from databaiz.secrets import SECRET_VARS
    assert set(admin.SECRET_NAMES) <= set(SECRET_VARS)


def test_admin_can_set_and_never_read_a_key(team):
    for name, value in SECRET_VALUES.items():
        as_admin(team, "set_secret", "%s, %s", (name, "  " + value + "\n"))
    stored = {r["name"]: r["value"] for r in q(team, "select name, value from private.secrets")}
    assert stored == SECRET_VALUES                                       # trimmed
    status = as_admin(team, "secret_status")
    assert {r["name"] for r in status} == set(SECRET_VALUES)
    g = next(r for r in status if r["name"] == "GEMINI_API_KEY")
    assert g["hint"] == "…" + GEMINI_KEY[-4:] and g["updated_by"] == "g***@nmg.co.ke"
    # No function ever returns a key, whatever an admin calls.
    outputs = json.dumps([as_admin(team, "secret_status"), as_admin(team, "editor_list")], default=str)
    outputs += json.dumps(q(team, "select * from public.app_settings"), default=str)
    for v in SECRET_VALUES.values():
        assert v not in outputs and v[:-4] not in outputs
    # And statically: only set_secret, clear_secret and secret_status touch private.secrets,
    # and secret_status never selects the value column.
    funcs = q(team, """select p.proname, p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                       where n.nspname = 'public' and p.prosrc ilike '%%private.secrets%%'""")
    assert {f["proname"] for f in funcs} == {"set_secret", "clear_secret", "secret_status", "set_setting"}
    ss = next(f["prosrc"] for f in funcs if f["proname"] == "set_setting")
    assert re.findall(r"\w+ (?:from|into) private\.secrets", ss) == ["delete from private.secrets"] * 2   # forgets only
    src = next(f["prosrc"] for f in funcs if f["proname"] == "secret_status")
    assert "s.value" not in src
    as_admin(team, "clear_secret", "%s", ("GEMINI_API_KEY",))
    assert "GEMINI_API_KEY" not in {r["name"] for r in as_admin(team, "secret_status")}


@pytest.mark.parametrize("name,value,message", [
    ("GEMINI_API_KEY", GEMINI_KEY + GEMINI_KEY, "pasted twice"),
    ("GEMINI_API_KEY", "   ", "Paste a value first"),
    ("GEMINI_API_KEY", "abc def ghi jkl", "no spaces"),
    ("NOT_A_KEY", "abcdefghijklmnop", "does not use a key called"),
    ("GITHUB_MODELS_TOKEN", "ghp_abcdefghijklmnop", "does not use a key called"),
    ("SUPABASE_SECRET_KEY", "sb_publishable_abcdefghijkl", "SECRET key"),
    ("VAPID_PRIVATE_KEY", "short", "private notification key"),
    ("TELEGRAM_BOT_TOKEN", "not-a-token", "bot token"),
    ("ANTHROPIC_API_KEY", "x" * 4001, "too long"),
    ("ANTHROPIC_API_KEY", "sk-ant-a\u200bbcdefghijklmnop", "invisible character"),      # R2 M-4
])
def test_set_secret_refuses_bad_values(team, name, value, message):
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_secret", "%s, %s", (name, value))
    assert err is not None and message in str(err), err
    assert q(team, "select count(*) n from private.secrets")[0]["n"] == 0


def test_smtp_app_password_spaces_are_removed(team):
    as_admin(team, "set_secret", "%s, %s", ("SMTP_PASSWORD", "abcd efgh ijkl mnop"))
    assert q(team, "select value from private.secrets")[0]["value"] == "abcdefghijklmnop"


def test_key_paste_joins_the_ai_order(team):
    as_admin(team, "set_setting", "%s, %s::jsonb", ("ai.provider_order", '["gemini"]'))
    as_admin(team, "set_secret", "%s, %s", ("ANTHROPIC_API_KEY", "sk-ant-api03-abcdefghijklmnop"))
    as_admin(team, "set_secret", "%s, %s", ("GEMINI_API_KEY", GEMINI_KEY))           # already in: not twice
    assert q(team, "select value from public.app_settings where key='ai.provider_order'")[0]["value"] == \
        ["gemini", "anthropic"]
    as_admin(team, "set_secret", "%s, %s", ("SMTP_PASSWORD", "abcdefghijklmnop"))     # not an AI key
    assert q(team, "select value from public.app_settings where key='ai.provider_order'")[0]["value"] == \
        ["gemini", "anthropic"]


@pytest.mark.parametrize("key,value,stored", [
    ("ai.provider_order", '["anthropic", "gemini"]', ["anthropic", "gemini"]),
    ("ai.models", '{"gemini": "gemini-3.5-flash", "anthropic": "claude-sonnet-5-5"}',
     {"gemini": "gemini-3.5-flash", "anthropic": "claude-sonnet-5-5"}),
    ("ai.custom_base_url", '"https://api.example.org/v1"', "https://api.example.org/v1"),
    ("ai.max_calls_per_run", "20", 20),
    ("ai.max_calls_per_run", '"35"', 35),
    ("email.smtp_host", '" smtp.gmail.com "', "smtp.gmail.com"),
    ("email.smtp_port", "465", 465),
    ("email.smtp_user", '"desk@gmail.com"', "desk@gmail.com"),
    ("email.smtp_from", '"desk@gmail.com"', "desk@gmail.com"),
    ("email.alert_email", '"a@nmg.co.ke, b@nmg.co.ke"', "a@nmg.co.ke, b@nmg.co.ke"),
    ("push.vapid_public_key", '"B' + "a" * 86 + '"', "B" + "a" * 86),
    ("telegram.chat_id", '"-123456789"', "-123456789"),
    ("contact_email", '"desk@nmg.co.ke"', "desk@nmg.co.ke"),
])
def test_set_setting_accepts_good_values(team, key, value, stored):
    as_admin(team, "set_setting", "%s, %s::jsonb", (key, value))
    row = q(team, "select value, updated_by from public.app_settings where key=%s", key)[0]
    assert row["value"] == stored and row["updated_by"] == "grace@nmg.co.ke"


@pytest.mark.parametrize("key,value,message", [
    ("ai.provider_order", '["github"]', "Unknown AI service"),
    ("ai.provider_order", '["gemini", "gemini"]', "once"),
    ("ai.provider_order", '"gemini"', "must be a list"),
    ("ai.models", '{"gemini": "bad model id!"}', "not a model id"),
    ("ai.models", '{"nobody": "x"}', "not a model id"),
    ("ai.custom_base_url", '"http://api.example.org"', "https://"),
    ("ai.max_calls_per_run", "0", "1 to 100"),
    ("ai.max_calls_per_run", "101", "1 to 100"),
    ("ai.max_calls_per_run", "2.5", "1 to 100"),
    ("email.smtp_port", '"five"', "port"),
    ("email.smtp_host", '"smtp gmail com"', "mail server"),
    ("email.smtp_from", '"not-an-email"', "email address"),
    ("email.alert_email", '"a@nmg.co.ke, nope"', "separated by commas"),
    ("push.vapid_public_key", '"abc"', "public notification key"),
    ("telegram.chat_id", '"-100abc"', "chat id"),
    ("llm.secret_backdoor", '"x"', "no setting called"),
])
def test_set_setting_refuses_bad_values(team, key, value, message):
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_setting", "%s, %s::jsonb", (key, value))
    assert err is not None and message in str(err), err
    assert q(team, "select count(*) n from public.app_settings")[0]["n"] == 0


def test_empty_setting_removes_it(team):
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_host", '"smtp.gmail.com"'))
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_host", '""'))
    as_admin(team, "set_setting", "%s, %s", ("ai.models", None))
    assert q(team, "select count(*) n from public.app_settings")[0]["n"] == 0


def test_editor_cannot_use_admin_functions_or_read_admin_tables(team):
    as_admin(team, "set_secret", "%s, %s", ("GEMINI_API_KEY", GEMINI_KEY))
    sql(team, "insert into public.connection_status (name, ok, message) values ('ai:gemini', true, 'ok')")
    as_admin(team, "add_editor", "%s, %s", ("tester@nmg.co.ke", "Tess"))
    for fn, argsql, args in ADMIN_FUNCS:
        _, err = call(team, EDITOR, "bob@nmg.co.ke", fn, argsql, args)
        assert err is not None and "Only an admin" in str(err), fn
    rows, _ = call(team, EDITOR, "bob@nmg.co.ke", "is_admin")
    assert rows[0]["is_admin"] is False
    c = as_user(team, EDITOR, "bob@nmg.co.ke")
    try:
        assert c.execute("select count(*) n from public.connection_status").fetchone()["n"] == 0
        assert c.execute("select count(*) n from public.editor_invites").fetchone()["n"] == 0
        assert c.execute("select count(*) n from public.ai_providers").fetchone()["n"] == len(providers.PROVIDERS)
        c.execute("select count(*) from public.app_settings")                       # editors may read settings
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select * from private.secrets")
    finally:
        c.close()
    c = as_user(team, EDITOR, "bob@nmg.co.ke")
    try:
        with pytest.raises(psycopg.Error):                   # an invite row needs an admin
            c.execute("insert into public.editor_invites (email) values ('x@nmg.co.ke')")
    finally:
        c.close()
    c = as_user(team, EDITOR, "bob@nmg.co.ke")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update public.app_settings set value = '1'")
    finally:
        c.close()
    # The admin sees what the editor cannot.
    c = as_user(team, ADMIN, "grace@nmg.co.ke")
    try:
        assert c.execute("select count(*) n from public.connection_status").fetchone()["n"] == 1
        assert c.execute("select count(*) n from public.editor_invites").fetchone()["n"] == 1
    finally:
        c.close()


def test_signed_in_stranger_and_anon_get_nothing(team):
    for fn, argsql, args in ADMIN_FUNCS:
        _, err = call(team, OTHER, "eve@gmail.com", fn, argsql, args)          # signed in, not an editor
        assert err is not None and "Only an admin" in str(err), fn
        _, err = call(team, None, "", fn, argsql, args, role="anon")
        assert isinstance(err, psycopg.errors.InsufficientPrivilege), (fn, err)
    _, err = call(team, None, "", "is_admin", role="anon")
    assert isinstance(err, psycopg.errors.InsufficientPrivilege)
    for t in ("app_settings", "connection_status", "editor_invites", "ai_providers"):
        c = as_user(team, None, "", "anon")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"select * from public.{t}")
        finally:
            c.close()
    privs = q(team, """select has_schema_privilege('authenticated', 'private', 'usage') a,
                              has_schema_privilege('anon', 'private', 'usage') b,
                              has_function_privilege('authenticated', 'public.make_first_admin(text)', 'execute') c""")[0]
    assert privs == {"a": False, "b": False, "c": False}


def test_every_admin_function_is_hardened(team):
    """security definer, a fixed search_path, no execute for anon or public."""
    rows = q(team, """select p.proname, p.prosecdef, p.proconfig,
                             has_function_privilege('anon', p.oid, 'execute') anon_x,
                             has_function_privilege('authenticated', p.oid, 'execute') auth_x
                      from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                      where n.nspname = 'public' and p.proname = any(%s)""",
             ["is_admin"] + [f for f, _, _ in ADMIN_FUNCS])
    assert len(rows) == 9
    for r in rows:
        assert r["prosecdef"] and "search_path=public, pg_temp" in r["proconfig"], r
        assert r["auth_x"] and not r["anon_x"], r


def test_add_list_remove_testers(team):
    as_admin(team, "add_editor", "%s, %s", (" Tess@NMG.co.ke ", "Tess"))
    as_admin(team, "add_editor", "%s, %s, %s", ("ann@nmg.co.ke", "Ann", True))
    assert q(team, "select email, name, newsroom, is_admin from public.editors where email='tess@nmg.co.ke'") == \
        [{"email": "tess@nmg.co.ke", "name": "Tess", "newsroom": "NMG", "is_admin": False}]
    assert [r["email"] for r in q(team, "select email from public.editor_invites order by id")] == \
        ["tess@nmg.co.ke", "ann@nmg.co.ke"]
    as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))            # no second pending invite
    assert q(team, "select count(*) n from public.editor_invites")[0]["n"] == 2
    sql(team, "update auth.users set last_sign_in_at = '2026-12-01 08:00+03' where email = 'bob@nmg.co.ke'")
    sql(team, "update public.editor_invites set error = 'Waiting: email is not set up.' where email = 'ann@nmg.co.ke'")
    lst = {r["email"]: r for r in as_admin(team, "editor_list")}
    assert lst["grace@nmg.co.ke"]["invite_state"] == "none" and lst["grace@nmg.co.ke"]["is_admin"]
    assert lst["tess@nmg.co.ke"]["invite_state"] == "pending"
    assert lst["ann@nmg.co.ke"]["invite_state"] == "waiting"
    assert lst["ann@nmg.co.ke"]["invite_error"] == "Waiting: email is not set up."
    assert lst["bob@nmg.co.ke"]["last_sign_in_at"] is not None
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "add_editor", "%s, %s", ("not an email", "X"))
    assert "email address" in str(err)

    # Remove: access ends at once, prefs and devices go, login queued for deletion
    sql(team, "insert into public.notification_prefs (editor_email) values ('bob@nmg.co.ke')")
    sql(team, "insert into public.push_subscriptions (editor_email, endpoint, p256dh, auth) "
              "values ('bob@nmg.co.ke', 'https://fcm.googleapis.com/x', 'p', 'a')")
    as_admin(team, "remove_editor", "%s", ("BOB@nmg.co.ke",))
    assert q(team, "select count(*) n from public.editors where email='bob@nmg.co.ke'")[0]["n"] == 0
    assert q(team, "select count(*) n from public.notification_prefs")[0]["n"] == 0
    assert q(team, "select count(*) n from public.push_subscriptions")[0]["n"] == 0
    assert q(team, "select email from private.login_deletions") == [{"email": "bob@nmg.co.ke"}]
    rows, _ = call(team, EDITOR, "bob@nmg.co.ke", "is_admin")
    c = as_user(team, EDITOR, "bob@nmg.co.ke")
    try:
        assert c.execute("select count(*) n from public.leads").fetchone()["n"] == 0    # no access now
        assert c.execute("select public.is_editor() e").fetchone()["e"] is False
    finally:
        c.close()
    # Added back before the next run: the login is kept
    as_admin(team, "add_editor", "%s, %s", ("bob@nmg.co.ke", "Bob"))
    assert q(team, "select count(*) n from private.login_deletions")[0]["n"] == 0


def test_last_admin_cannot_be_removed_or_demoted(team):
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "remove_editor", "%s", ("grace@nmg.co.ke",))
    assert "last admin" in str(err)
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_admin", "%s, %s", ("grace@nmg.co.ke", False))
    assert "last admin" in str(err)
    as_admin(team, "set_admin", "%s, %s", ("bob@nmg.co.ke", True))
    rows, _ = call(team, EDITOR, "bob@nmg.co.ke", "is_admin")
    assert rows[0]["is_admin"] is True
    as_admin(team, "set_admin", "%s, %s", ("grace@nmg.co.ke", False))            # now allowed: Bob is admin
    _, err = call(team, EDITOR, "bob@nmg.co.ke", "remove_editor", "%s", ("bob@nmg.co.ke",))
    assert "last admin" in str(err)
    assert q(team, "select count(*) n from public.editors where is_admin")[0]["n"] == 1


def test_make_first_admin_is_for_the_database_owner_only(team):
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "make_first_admin", "%s", ("eve@gmail.com",))
    assert isinstance(err, psycopg.errors.InsufficientPrivilege)
    sql(team, "select public.make_first_admin('eve@gmail.com')")
    assert q(team, "select is_admin from public.editors where email='eve@gmail.com'")[0]["is_admin"] is True


# ============================================================ B. choosing the AI
def test_plan_precedence_dashboard_then_github_then_automatic():
    env = {"GEMINI_API_KEY": "g-env-key-123456", "ANTHROPIC_API_KEY": "a-env-key-123456"}
    p = providers.plan(env)
    assert [c.id for c in p.chosen] == ["gemini", "anthropic"] and p.order_from == "automatic"
    assert p.chosen[0].model == "gemini-3.5-flash-lite" and p.chosen[1].model == "claude-haiku-5-5"
    assert p.first_is_free and providers.calls_cap(p, env) == 20
    p = providers.plan({**env, "LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-sonnet-5-5"})
    assert [(c.id, c.model) for c in p.chosen] == [("anthropic", "claude-sonnet-5-5"), ("gemini", "gemini-3.5-flash-lite")]
    assert providers.calls_cap(p, env) == 40
    # Dashboard wins over GitHub: its order, models and keys
    p = providers.plan({**env, "LLM_PROVIDER": "anthropic"},
                       {"ai.provider_order": ["groq", "gemini"], "ai.models": {"gemini": "gemini-3.5-flash"}},
                       {"GEMINI_API_KEY": "g-dash-key-123456", "GROQ_API_KEY": "gq-dash-key-12345"})
    assert [(c.id, c.model, c.key_from) for c in p.chosen] == [
        ("groq", "openai/gpt-oss-120b", "Settings"), ("gemini", "gemini-3.5-flash", "Settings"),
        ("anthropic", "claude-haiku-5-5", "GitHub")]
    assert p.chosen[1].key == "g-dash-key-123456" and p.order_from == "Settings"
    assert "Groq" in p.describe() and "key from Settings" in p.describe()
    assert providers.calls_cap(p, {"MAX_AI_CALLS_PER_RUN": "7"}) == 7
    assert providers.calls_cap(p, {}, explicit=3) == 3


def test_plan_skips_providers_without_a_key_with_a_note():
    p = providers.plan({"ANTHROPIC_API_KEY": "a-env-key-123456"}, {"ai.provider_order": ["gemini", "anthropic"]})
    assert [c.id for c in p.chosen] == ["anthropic"]
    assert any("Google Gemini is in the AI order but has no key" in n for n in p.notes)
    p = providers.plan({"LLM_PROVIDER": "github"})
    assert not p.chosen and any("'github' is not an AI service" in n for n in p.notes)
    p = providers.plan({"CUSTOM_AI_KEY": "c-key-123456789"})
    assert not p.chosen and any("no https:// address" in n for n in p.notes)
    p = providers.plan({}, {"ai.custom_base_url": "https://llm.example.org/v1", "ai.models": {"custom": "my-model"}},
                       {"CUSTOM_AI_KEY": "c-key-123456789"})
    assert [(c.id, c.model, c.base_url) for c in p.chosen] == [("custom", "my-model", "https://llm.example.org/v1")]


def test_registry_is_complete_and_github_models_is_gone():
    assert list(providers.PROVIDERS) == ["gemini", "anthropic", "openai", "openrouter", "groq", "custom"]
    assert "github" not in providers.PROVIDERS
    for p in providers.PROVIDERS.values():
        assert p.label and p.key_name.endswith(("_API_KEY", "_AI_KEY")) and p.style in ("gemini", "anthropic", "openai")
        assert p.max_input_tokens > 0 and p.daily_calls > 0
        if p.id != "custom":
            assert p.models and p.key_url.startswith("https://") and p.url.startswith("https://")
    assert providers.PROVIDERS["gemini"].free and providers.PROVIDERS["gemini"].default_model == "gemini-3.5-flash-lite"
    assert providers.PROVIDERS["anthropic"].default_model == "claude-haiku-5-5"
    table = providers.markdown_table()
    for p in providers.PROVIDERS.values():
        assert p.label in table and p.key_name in table and (p.key_url or "from your provider") in table


def test_doubled_paste_and_scrubbing_of_dashboard_keys():
    assert doubled_paste(GEMINI_KEY + GEMINI_KEY) and not doubled_paste(GEMINI_KEY) and not doubled_paste("abab")
    env, origin = admin.effective_env({"SMTP_HOST": "smtp.env", "GEMINI_API_KEY": "env-key-1234567"},
                                      {"email.smtp_host": "smtp.gmail.com", "email.smtp_port": 465,
                                       "ai.max_calls_per_run": 12},
                                      {"GEMINI_API_KEY": "dash-key-1234567", "NOT_ALLOWED": "zzz"})
    assert env["SMTP_HOST"] == "smtp.gmail.com" and env["SMTP_PORT"] == "465" and env["MAX_AI_CALLS_PER_RUN"] == "12"
    assert env["GEMINI_API_KEY"] == "dash-key-1234567" and "NOT_ALLOWED" not in env
    assert origin["SMTP_HOST"] == "Settings" and origin["GEMINI_API_KEY"] == "Settings"
    assert "dash-key" not in Scrubber({})("Gemini said dash-key-1234567 is bad")       # registered


def test_compact_prompt_and_request_sizing():
    g = analyse.Analyst("groq", None, "gq-key-1234567")
    full = analyse.Analyst("gemini", None, "g-key-1234567")
    assert len(g.system) < len(full.system) and "shortened" in g.system
    assert "{" not in re.sub(r"\{[^{}]*\}", "", "") and "severity" in g.system.lower()
    assert analyse.tokens(g.system) + analyse.OVERHEAD_TOKENS + analyse.tokens("x" * g.max_doc_chars()) \
        <= providers.PROVIDERS["groq"].max_input_tokens + 2
    assert full.max_doc_chars() > 60000
    parts = analyse.split_for("Para one. " * 500 + "\n\n" + "Para two. " * 500, 3000)
    assert all(len(p) <= 3000 for p in parts) and "".join(parts) == "Para one. " * 500 + "\n\n" + "Para two. " * 500


def test_long_document_is_split_and_each_piece_is_checked(db, web):
    """A service with a small limit gets the document in pieces;
    every piece gets its own lead and its own level-2 quote check."""
    from test_pipeline_fixes import run_with

    class Small(analyse.Analyst):
        seen = []

        def __init__(self):
            super().__init__("mock", None, None)

        def max_doc_chars(self):
            return 200

        def analyse(self, meta, text):
            type(self).seen.append((meta["part_label"], len(text)))
            return super().analyse(meta, text)
    run_with(db, web, picked("hansard_na"), Small())
    assert len(Small.seen) >= 2 and all(n <= 200 for _, n in Small.seen)
    assert [l for l, _ in Small.seen][:2] == ["Part 1 of 3", "Part 2 of 3"]
    labels = [r["part_label"] for r in q(db, "select part_label from public.leads")]
    assert labels and all(l.startswith("Part ") for l in labels)
    assert all(r["quote_verified"] for r in q(db, "select quote_verified from public.leads"))


# ============================================================ C. fake AI services
class FakeAI:
    """One local server playing Gemini, Anthropic and the OpenAI format.
    `fail[name] = (status, body)` makes that service refuse every call."""

    def __init__(self):
        self.calls, self.fail, self.fail_paths = [], {}, {}
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name = self.path.strip("/").split("/")[0]
                outer.calls.append({"name": name, "path": self.path, "headers": dict(self.headers), "body": body})
                if name in outer.fail:
                    status, payload = outer.fail[name]
                    return self.reply(status, payload)
                for frag, (status, payload) in outer.fail_paths.items():
                    if frag in self.path:
                        return self.reply(status, payload)
                if name == "gemini":
                    user = body["contents"][0]["parts"][0]["text"]
                elif name == "anthropic":
                    user = body["messages"][0]["content"]
                else:
                    user = body["messages"][1]["content"]
                lead = json.dumps(analyse._mock("m", "k", "s", user))
                if name == "gemini":
                    return self.reply(200, {"candidates": [{"content": {"parts": [{"text": lead}]},
                                                            "finishReason": "STOP"}]})
                if name == "anthropic":
                    return self.reply(200, {"model": body["model"], "stop_reason": "end_turn",
                                            "content": [{"type": "text", "text": lead}]})
                return self.reply(200, {"choices": [{"message": {"content": lead}, "finish_reason": "stop"}]})

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_ai(monkeypatch):
    srv = FakeAI()
    for pid, path in (("gemini", "/gemini/v1beta/models/{model}:generateContent"), ("anthropic", "/anthropic/v1/messages"),
                      ("openai", "/openai/v1/chat/completions"), ("groq", "/groq/openai/v1/chat/completions"),
                      ("openrouter", "/openrouter/api/v1/chat/completions")):
        monkeypatch.setitem(providers.PROVIDERS, pid, dataclasses.replace(providers.PROVIDERS[pid], url=srv.base + path))
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(analyse, "_GEMINI_SKIP", {"schema": False})
    monkeypatch.setattr(analyse, "_OAI_SKIP", {})
    yield srv
    srv.stop()


AI_ENV = ["LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
          "OPENROUTER_API_KEY", "CUSTOM_AI_KEY", "CUSTOM_AI_BASE_URL", "MAX_AI_CALLS_PER_RUN", "SMTP_HOST",
          "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL", "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN",
          "TELEGRAM_CHAT_ID", "SUPABASE_SECRET_KEY", "SUPABASE_URL", "DATABASE_URL"]


@pytest.fixture
def clean(monkeypatch, web):
    for k in AI_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(run, "Web", lambda *a, **k: web)
    return monkeypatch


@pytest.mark.parametrize("pid,model", [("gemini", "gemini-3.5-flash-lite"), ("anthropic", "claude-haiku-5-5"),
                                       ("openai", "gpt-6-luna"), ("groq", "openai/gpt-oss-120b"),
                                       ("openrouter", "openai/gpt-5-nano")])
def test_each_request_shape(fake_ai, pid, model):
    key = f"{pid}-key-0123456789"
    a = analyse.Analyst(pid, None, key)
    lead = a.analyse({"source_name": "S", "url": "https://x", "title": "T"},
                     "The Cabinet Secretary announced a review of KES 2 billion in contracts on Monday.")
    assert lead["headline"].startswith("[MOCK]") and a.last_label == f"{pid}:{model}"
    c = fake_ai.calls[-1]
    if pid == "gemini":
        assert c["path"] == f"/gemini/v1beta/models/{model}:generateContent"
        assert c["headers"]["x-goog-api-key"] == key
        gen = c["body"]["generationConfig"]
        assert gen["responseMimeType"] == "application/json" and gen["responseJsonSchema"] == analyse.LEAD_SCHEMA
        assert c["body"]["systemInstruction"]["parts"][0]["text"]
    elif pid == "anthropic":
        assert c["headers"]["x-api-key"] == key and c["body"]["model"] == model
        assert "anthropic-beta" not in c["headers"] and "fallbacks" not in c["body"]      # never on Haiku
    else:
        assert c["headers"]["Authorization"] == f"Bearer {key}" and c["body"]["model"] == model
        assert c["body"]["response_format"]["type"] == "json_schema"


def test_openai_compatible_service_without_schema_support_gets_plain_json(fake_ai):
    a = analyse.Analyst("custom", "local-model", "c-key-0123456789", base_url=fake_ai.base + "/custom/v1")
    fake_ai.fail["custom"] = (400, {"error": {"message": "response_format json_schema is not supported"}})
    with pytest.raises(analyse.AnalysisError):
        a.analyse({"source_name": "S", "url": "u"}, "Some text that is long enough to quote from here.")
    assert [c["body"].get("response_format", {}).get("type") for c in fake_ai.calls] == ["json_schema", "json_object", None]
    assert fake_ai.calls[0]["path"] == "/custom/v1/chat/completions"


@pytest.mark.parametrize("status,body,expect", [
    (402, {"error": {"code": 402, "status": "RESOURCE_EXHAUSTED",
                     "message": "Your prepayment credits are depleted. Please go to AI Studio at https://ai.studio/projects"}},
     "prepaid billing with no credit left"),
    (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}},
     "free allowance for today is used up"),
    (401, {"error": {"code": 401, "status": "UNAUTHENTICATED", "details": [{"reason": "ACCESS_TOKEN_TYPE_UNSUPPORTED"}]}},
     "Google says this key is not valid"),
    (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid. API_KEY_INVALID"}},
     "Google says this key is not valid"),
])
def test_gemini_account_errors_switch_to_the_back_up(db, clean, fake_ai, capsys, status, body, expect):
    """Gemini refuses: the same documents go to Claude, the lead records who
    wrote it, Settings shows why, and nothing is retried in a loop."""
    fake_ai.fail["gemini"] = (status, body)
    sql(db, "insert into private.secrets (name, value) values ('GEMINI_API_KEY', %s), ('ANTHROPIC_API_KEY', %s)",
        GEMINI_KEY, "sk-ant-api03-backupkey0123456789")
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    assert len([c for c in fake_ai.calls if c["name"] == "gemini"]) == 1          # no retries, then never again
    models = {r["model"] for r in q(db, "select model from public.leads")}
    assert models == {"anthropic:claude-haiku-5-5"}
    st = {r["name"]: r for r in q(db, "select * from public.connection_status")}
    assert st["ai:gemini"]["ok"] is False and expect in st["ai:gemini"]["message"]
    assert st["ai:anthropic"]["ok"] is True
    notes = q(db, "select notes from public.runs")[0]["notes"]
    assert any("Switched to Anthropic Claude" in n for n in notes)
    out = capsys.readouterr().out
    assert GEMINI_KEY not in out and "backupkey" not in out
    assert q(db, "select model from public.runs")[0]["model"].startswith("gemini:gemini-3.5-flash-lite (back-ups:")


BUSY = (503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "The model is overloaded due to high demand."}})
GONE = (404, {"error": {"code": 404, "status": "NOT_FOUND",
                        "message": "This model models/gemini-3.5-flash-lite is no longer available to new users."}})


def gemini_models_called(fake_ai):
    return [c["path"].split("/")[-1].split(":")[0] for c in fake_ai.calls if c["name"] == "gemini"]


def test_busy_model_is_retried_then_the_next_model_for_that_call_only(db, clean, fake_ai):
    """Live run, 2 Dec: 503 "high demand". The same model is asked twice more
    (after 5 s and 15 s), then the next model, for that call only: the next
    document starts again at the chosen model."""
    waits = []
    clean.setattr("time.sleep", lambda s: waits.append(s))
    fake_ai.fail_paths["gemini-3.5-flash-lite:"] = BUSY
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    called = gemini_models_called(fake_ai)
    assert called == ["gemini-3.5-flash-lite"] * 3 + ["gemini-flash-lite-latest"] \
        + ["gemini-3.5-flash-lite"] * 3 + ["gemini-flash-lite-latest"]           # two documents, same path each
    assert waits[:2] == [5, 15]
    assert {r["model"] for r in q(db, "select model from public.leads")} == {"gemini:gemini-flash-lite-latest"}
    assert q(db, "select status from public.runs")[0]["status"] == "ok"
    assert analyse.GEMINI_TIMEOUT == 60


def test_retired_model_is_skipped_for_the_run_with_one_note(db, clean, fake_ai):
    """A 404 'no longer available' marks only that model unusable, even when
    it was picked in Settings, and is never an account error."""
    fake_ai.fail_paths["gemini-3.5-flash:"] = GONE                     # the model chosen in Settings
    sql(db, "insert into public.app_settings (key, value) values ('ai.models', '{\"gemini\": \"gemini-3.5-flash\"}')")
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    assert gemini_models_called(fake_ai) == ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash-lite"]
    assert {r["model"] for r in q(db, "select model from public.leads")} == {"gemini:gemini-3.5-flash-lite"}
    notes = q(db, "select notes from public.runs")[0]["notes"]
    gone = [n for n in notes if "no longer offered" in n]
    assert gone == ["Gemini model gemini-3.5-flash is no longer offered; using gemini-3.5-flash-lite. "
                    "Choose another model in Settings > AI."]


def test_every_gemini_model_busy_uses_the_back_up_for_that_call(db, clean, fake_ai):
    clean.setattr("time.sleep", lambda s: None)
    fake_ai.fail["gemini"] = BUSY
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-backupkey0123456789")
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    assert {r["model"] for r in q(db, "select model from public.leads")} == {"anthropic:claude-haiku-5-5"}
    assert len(gemini_models_called(fake_ai)) == 2 * 4 * 3           # each document tries Gemini again first


def test_every_gemini_model_retired_moves_to_the_next_provider(db, clean, fake_ai):
    fake_ai.fail["gemini"] = GONE
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-backupkey0123456789")
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    assert len(gemini_models_called(fake_ai)) == 4                  # each model once, then never again
    assert {r["model"] for r in q(db, "select model from public.leads")} == {"anthropic:claude-haiku-5-5"}


def test_busy_service_with_no_back_up_gives_the_attempt_back(db, clean, fake_ai):
    fake_ai.fail["gemini"] = BUSY
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    clean.setattr(notify, "safe_notify_after_run", lambda *a, **k: [])
    run.main(["--only", "odpp"])
    docs = q(db, "select attempts from public.documents")
    assert docs and all(d["attempts"] == 0 for d in docs)


def test_last_provider_out_of_quota_stops_and_keeps_documents(db, clean, fake_ai):
    fake_ai.fail["gemini"] = (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}})
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    sent = []
    clean.setattr(notify, "safe_notify_after_run", lambda *a, **k: sent.append(k.get("reason")) or [])
    assert run.main(["--only", "odpp"]) == 1
    assert q(db, "select status from public.runs")[0]["status"] == "failed"
    assert all(d["attempts"] == 0 for d in q(db, "select attempts from public.documents"))
    assert sent and "free allowance" in sent[0]


def test_free_tier_caps_calls_and_settings_override(db, clean, fake_ai):
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    sql(db, "insert into public.app_settings (key, value) values ('ai.max_calls_per_run', '1')")
    run.main(["--only", "odpp"])
    assert len(fake_ai.calls) == 1
    notes = q(db, "select notes from public.runs")[0]["notes"]
    assert any("AI budget for this run reached (1 calls)" in n for n in notes)


def test_no_ai_at_all_stops_before_fetching(db, clean, web, capsys):
    clean.setenv("DATABASE_URL", db)
    sent = []
    clean.setattr(notify, "safe_notify_after_run", lambda *a, **k: sent.append((a[2], k.get("reason"))) or [])
    assert run.main(["--only", "odpp"]) == 1
    out = capsys.readouterr().out
    assert "No AI is set up: add a Gemini key in Settings > AI" in out
    assert not web.requested                                                  # nothing fetched
    r = q(db, "select status, notes from public.runs")[0]
    assert r["status"] == "failed" and "No AI is set up" in r["notes"][0]
    assert sent and sent[0][0] == "failed"


def test_cleared_first_provider_falls_through_to_the_next(db, clean, fake_ai):
    sql(db, "insert into public.app_settings (key, value) values ('ai.provider_order', '[\"anthropic\", \"gemini\"]')")
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)          # Anthropic's key was cleared: skipped with a note
    clean.setenv("DATABASE_URL", db)
    assert run.main(["--only", "odpp"]) == 0
    assert {c["name"] for c in fake_ai.calls} == {"gemini"}
    notes = q(db, "select notes from public.runs")[0]["notes"]
    assert any("Anthropic Claude is in the AI order but has no key" in n for n in notes)


def test_run_publishes_the_provider_list(db, clean, fake_ai):
    sql(db, "delete from public.ai_providers")
    sql(db, "insert into public.ai_providers (id, label, key_name) values ('github', 'GitHub Models', 'X')")
    clean.setenv("GEMINI_API_KEY", GEMINI_KEY)
    clean.setenv("DATABASE_URL", db)
    run.main(["--only", "odpp"])
    assert q(db, "select id, label, key_name, key_url, models, free, notes, position from public.ai_providers "
                 "order by position") == providers.registry_rows()


# ============================================================ D. tester invites
class FakeAdminAPI:
    """Supabase Auth Admin API: POST/DELETE /auth/v1/admin/users (shapes from
    the V1 fact-check: apikey header, 200 + user object, 422 email_exists)."""

    def __init__(self, key="sb_secret_ZZZtopsecretZZZ012345", existing=()):
        self.calls, self.users, self.key = [], {}, key
        self.existing = set(existing)
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _ok_key(self):
                return self.headers.get("apikey") == outer.key and "Authorization" not in self.headers

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append(("POST", self.path, dict(self.headers), body))
                if not self._ok_key():
                    return self.reply(401, {"code": 401, "error_code": "no_authorization", "msg": "Invalid API key"})
                if body["email"] in outer.existing:
                    return self.reply(422, {"code": 422, "error_code": "email_exists",
                                            "msg": "A user with this email address has already been registered"})
                uid = str(uuid.uuid4())
                outer.users[uid] = body
                self.reply(200, {"id": uid, "email": body["email"], "role": "authenticated",
                                 "email_confirmed_at": "2026-12-04T06:00:00Z", "user_metadata": body["user_metadata"]})

            def do_DELETE(self):
                outer.calls.append(("DELETE", self.path, dict(self.headers), None))
                uid = self.path.rsplit("/", 1)[1]
                if not self._ok_key():
                    return self.reply(401, {"msg": "Invalid API key"})
                if outer.users.pop(uid, None) is None:
                    return self.reply(404, {"code": 404, "error_code": "user_not_found", "msg": "User not found"})
                self.reply(200, {})

            def do_PUT(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append(("PUT", self.path, dict(self.headers), body))
                uid = self.path.rsplit("/", 1)[1]
                if not self._ok_key():
                    return self.reply(401, {"msg": "Invalid API key"})
                outer.users.setdefault(uid, {}).update(body)
                self.reply(200, {"id": uid})

            def do_GET(self):
                outer.calls.append(("GET", self.path, dict(self.headers), None))
                self.reply(200 if self._ok_key() else 401, {"users": [], "aud": "authenticated"})

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def smtp(tmp_path, monkeypatch):
    pytest.importorskip("aiosmtpd")
    from test_notify import FakeSmtp, make_cert, trust
    cert, key = make_cert(tmp_path)
    trust(monkeypatch, cert)
    srv = FakeSmtp(cert, key)
    yield srv
    srv.stop()


def invite_env(api, smtp=None, **over):
    env = {"SUPABASE_URL": api.url, "SUPABASE_SECRET_KEY": api.key, "DASHBOARD_URL": "https://hotsecretz.github.io/lead-desk/"}
    if smtp:
        env.update({"SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(smtp.port), "SMTP_USER": "desk@nmg.example",
                    "SMTP_PASSWORD": "pw-secret"})
    env.update(over)
    return {k: v for k, v in env.items() if v is not None}


def test_invite_creates_login_and_emails_a_temporary_password(team, smtp, capsys):
    from databaiz.store import Store
    api = FakeAdminAPI(existing={"old@nmg.co.ke"})
    try:
        as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))
        as_admin(team, "add_editor", "%s, %s", ("old@nmg.co.ke", "Old"))
        store = Store(team)
        notes = admin.process_invites(store, invite_env(api, smtp))
        # Exact request shape: apikey header only, email/password/email_confirm/user_metadata
        posts = [c for c in api.calls if c[0] == "POST"]
        assert [c[1] for c in posts] == ["/auth/v1/admin/users"] * 2
        method, path, headers, body = posts[0]
        assert headers["apikey"] == api.key and "Authorization" not in headers
        assert set(body) == {"email", "password", "email_confirm", "user_metadata"}
        assert body["email"] == "tess@nmg.co.ke" and body["email_confirm"] is True
        assert body["user_metadata"] == {"name": "Tess"} and len(body["password"]) >= 20
        password = body["password"]
        # The email: dashboard link, their email, the temporary password, "Change password"
        assert len(smtp.messages) == 1 and smtp.messages[0]["to"] == ["tess@nmg.co.ke"]
        text = smtp.parsed(0).get_body(("plain",)).get_content()
        assert "https://hotsecretz.github.io/lead-desk/" in text and "tess@nmg.co.ke" in text
        assert password in text and "Change password" in text
        # Never printed, never stored, emails masked in the public log
        out = capsys.readouterr().out + json.dumps(notes)
        assert password not in out and "tess@nmg.co.ke" not in out and "t***@nmg.co.ke" in out
        dump = json.dumps(q(team, "select * from public.editor_invites"), default=str)
        dump += json.dumps(q(team, "select * from public.runs"), default=str)
        assert password not in dump
        lst = {r["email"]: r for r in as_admin(team, "editor_list")}
        assert lst["tess@nmg.co.ke"]["invite_state"] == "sent"
        assert lst["old@nmg.co.ke"]["invite_state"] == "existing"
        assert "already had a login" in lst["old@nmg.co.ke"]["invite_error"].lower()
        # Second run: nothing left to do
        api.calls.clear()
        admin.process_invites(store, invite_env(api, smtp))
        assert api.calls == [] and len(smtp.messages) == 1
        # Remove Tess: her login is deleted by the next run
        sql(team, "insert into auth.users (id, email, email_confirmed_at) values (%s, 'tess@nmg.co.ke', now())",
            next(iter(api.users)))
        as_admin(team, "remove_editor", "%s", ("tess@nmg.co.ke",))
        admin.process_invites(store, invite_env(api, smtp))
        dels = [c for c in api.calls if c[0] == "DELETE"]
        assert len(dels) == 1 and dels[0][2]["apikey"] == api.key and not api.users
        assert q(team, "select count(*) n from private.login_deletions")[0]["n"] == 0
        store.close()
    finally:
        api.stop()


@pytest.mark.parametrize("missing,reason", [("SUPABASE_SECRET_KEY", "Supabase secret key is not set up"),
                                            ("SMTP_HOST", "email is not set up")])
def test_invite_waits_with_a_plain_reason(team, missing, reason):
    from databaiz.store import Store
    api = FakeAdminAPI()
    try:
        as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))
        env = invite_env(api, None, SMTP_HOST="smtp.gmail.com", SMTP_USER="desk@gmail.com",
                         SMTP_PASSWORD="abcdefghijklmnop")
        env.pop(missing)
        store = Store(team)
        admin.process_invites(store, env)
        store.close()
        assert not [c for c in api.calls if c[0] == "POST"]
        row = {r["email"]: r for r in as_admin(team, "editor_list")}["tess@nmg.co.ke"]
        assert row["invite_state"] == "waiting" and reason in row["invite_error"]
    finally:
        api.stop()


def test_wrong_secret_key_keeps_invites_waiting(team, smtp):
    from databaiz.store import Store
    api = FakeAdminAPI()
    try:
        as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))
        store = Store(team)
        admin.process_invites(store, invite_env(api, smtp, SUPABASE_SECRET_KEY="sb_secret_wrongwrongwrong"))
        store.close()
        row = {r["email"]: r for r in as_admin(team, "editor_list")}["tess@nmg.co.ke"]
        assert row["invite_state"] == "waiting" and "refused the secret key (HTTP 401)" in row["invite_error"]
        assert not smtp.messages
    finally:
        api.stop()


def test_failed_email_deletes_the_new_login_so_the_next_run_starts_clean(team, monkeypatch):
    from databaiz.store import Store
    api = FakeAdminAPI()
    try:
        as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))

        def boom(*a, **k):
            raise notify.NotifyError("the email server refused SMTP_USER / SMTP_PASSWORD")
        monkeypatch.setattr(notify, "send_email", boom)
        store = Store(team)
        admin.process_invites(store, invite_env(api, None, SMTP_HOST="smtp.gmail.com", SMTP_USER="desk@gmail.com",
                                                SMTP_PASSWORD="abcdefghijklmnop"))
        store.close()
        assert not api.users and [c[0] for c in api.calls] == ["POST", "DELETE"]
        row = {r["email"]: r for r in as_admin(team, "editor_list")}["tess@nmg.co.ke"]
        assert row["invite_state"] == "waiting" and "email failed" in row["invite_error"]
    finally:
        api.stop()


def test_invites_workflow_has_no_inputs_and_reads_secrets():
    import yaml
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "send-invites.yml").read_text())
    on = wf.get("on", wf.get(True))
    assert on == {"workflow_dispatch": None} or on == {"workflow_dispatch": {}} or on == "workflow_dispatch"
    assert wf["permissions"] == {"contents": "read"}
    text = (ROOT / ".github" / "workflows" / "send-invites.yml").read_text()
    assert "inputs" not in text and "secrets.DATABASE_URL" in text and "secrets.SUPABASE_SECRET_KEY" in text
    assert "python -m databaiz.admin" in text


def test_supabase_url_comes_from_config_js(monkeypatch, tmp_path):
    cfg = tmp_path / "config.js"
    cfg.write_text('window.DATABAIZ_CONFIG = { supabaseUrl: "https://abcdefghijkl.supabase.co/" };')
    monkeypatch.setattr(admin, "REPO", tmp_path)
    assert admin.supabase_url({}) == "https://abcdefghijkl.supabase.co"
    assert admin.supabase_url({"SUPABASE_URL": "https://x.supabase.co"}) == "https://x.supabase.co"


# ============================================================ E. setup check
from test_doctor import FakeHTTP, Resp, base_env, run_one, text_of   # noqa: E402
from databaiz.doctor import NOT_SET_UP, OK, PROBLEM, Doctor          # noqa: E402


@pytest.mark.parametrize("status,body,expect", [
    (402, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Your prepayment credits are depleted."}},
     "prepaid billing with no credit left"),
    (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}}, "free allowance for today"),
    (401, {"error": {"status": "UNAUTHENTICATED", "details": [{"reason": "ACCESS_TOKEN_TYPE_UNSUPPORTED"}]}},
     "Google says this key is not valid"),
])
def test_doctor_explains_gemini_errors(tmp_path, status, body, expect):
    http = FakeHTTP({"generativelanguage": Resp(status, body)})
    res = run_one("check_ai", env=base_env(LLM_PROVIDER=None, ANTHROPIC_API_KEY=None, GEMINI_API_KEY=GEMINI_KEY),
                  http=http, tmp_path=tmp_path)
    assert res[-1].status == PROBLEM and expect in res[-1].detail, text_of(res)
    assert GEMINI_KEY not in text_of(res)
    assert "gemini-3.5-flash-lite:generateContent" in http.calls[0][0]


def test_doctor_flags_a_key_pasted_twice(tmp_path):
    http = FakeHTTP()
    res = run_one("check_ai", env=base_env(LLM_PROVIDER=None, ANTHROPIC_API_KEY=None,
                                           GEMINI_API_KEY=GEMINI_KEY + GEMINI_KEY), http=http, tmp_path=tmp_path)
    assert res[-1].status == PROBLEM and "pasted twice" in res[-1].detail and not http.calls


def test_doctor_reads_dashboard_settings_and_says_where_keys_came_from(team, tmp_path):
    sql(team, "insert into private.secrets (name, value) values ('GEMINI_API_KEY', %s), ('SUPABASE_SECRET_KEY', %s)",
        GEMINI_KEY, "sb_secret_ZZZtopsecretZZZ012345")
    sql(team, "insert into public.app_settings (key, value) values ('ai.provider_order', '[\"gemini\", \"anthropic\"]'), "
              "('ai.models', '{\"gemini\": \"gemini-3.5-flash\"}'), ('email.smtp_host', '\"smtp.gmail.com\"')")
    from test_doctor import write_config_js
    http = FakeHTTP({"/auth/v1/admin/users": Resp(200, {"users": []})})
    d = Doctor(env=base_env(DATABASE_URL=team, LLM_PROVIDER="anthropic"), config_js=write_config_js(tmp_path / "config.js"),
               http=http, smtp_timeout=5, log=lambda *a: None)
    d.load_dashboard()
    d._db_ok = True
    d.check_ai()
    d.check_dashboard_settings()
    d.check_supabase_admin()
    t = text_of(d.results)
    assert "Google Gemini (gemini-3.5-flash, key from Settings), then Anthropic Claude (claude-haiku-5-5, key from GitHub)" in t
    assert "order from Settings" in t
    assert "2 key(s) saved in Settings" in t and "3 setting(s)" in t
    sup = next(r for r in d.results if r.name == "Testers (Supabase secret key)")
    assert sup.status == OK and "from Settings" in sup.detail
    url, kw = next(c for c in http.calls if "/auth/v1/admin/users" in c[0])
    assert kw["headers"] == {"apikey": "sb_secret_ZZZtopsecretZZZ012345"} and kw["params"] == {"per_page": 1}
    assert GEMINI_KEY not in t and "ZZZtopsecret" not in t
    st = {r["name"]: r for r in q(team, "select * from public.connection_status")}
    assert st["ai:gemini"]["ok"] and st["supabase_admin"]["ok"]


@pytest.mark.parametrize("key,status,expect", [
    (None, None, NOT_SET_UP), ("sb_secret_wrongkey0123456789", 401, PROBLEM),
    ("sb_publishable_abcdefghijkl", None, PROBLEM), ("sb_secret_goodkey0123456789", 200, OK)])
def test_doctor_checks_the_supabase_secret_key(tmp_path, key, status, expect):
    http = FakeHTTP({"/auth/v1/admin/users": Resp(status or 200, {})})
    res = run_one("check_supabase_admin", env=base_env(SUPABASE_SECRET_KEY=key), http=http, tmp_path=tmp_path)
    assert res[0].status == expect, text_of(res)
    if key and expect == PROBLEM and status:
        assert "HTTP 401" in res[0].detail


def test_doctor_needs_an_admin(db, tmp_path):
    from test_doctor import _add_editor
    _add_editor(db)
    res = run_one("check_database", env=base_env(DATABASE_URL=db), tmp_path=tmp_path)
    a = next(r for r in res if r.name == "Admins")
    assert a.status == PROBLEM and "make_first_admin" in a.fix


# ============================================================ F. new names, public checks
def test_new_names_and_both_robots_tokens():
    from databaiz import robots
    from databaiz.web import Web
    assert Web("desk@nmg.co.ke").session.headers["User-Agent"].startswith("LeadDesk/1.0 (newsroom research tool")
    for token in ("databaiz", "leaddesk"):
        r = robots.parse_all(f"User-agent: {token}\nDisallow: /private/\n\nUser-agent: *\nAllow: /\n")
        assert not r.can_fetch("https://x.example/private/a") and r.can_fetch("https://x.example/public")
    r = robots.parse_all("User-agent: databaiz\nContent-Signal: ai-input=no\nAllow: /\n")
    assert r.ai_input_allowed is False
    daily = (ROOT / ".github" / "workflows" / "daily-pipeline.yml").read_text()
    assert "leaddesk-bot" in daily and "databaiz-bot" not in daily and "|| 'anthropic'" not in daily


def test_checks_workflow_and_readme():
    import yaml
    text = (ROOT / ".github" / "workflows" / "checks.yml").read_text()
    wf = yaml.safe_load(text)
    assert set(wf[True]) == {"push", "pull_request", "workflow_dispatch"}
    job = wf["jobs"]["tests"]
    assert job["services"]["postgres"]["image"] == "postgres" and "secrets." not in text
    uses = {s["uses"] for s in job["steps"] if "uses" in s}
    assert uses == {"actions/checkout@v7", "actions/setup-python@v7"}
    assert "supabase-js@2.119.1" in text and "playwright install --with-deps chromium" in text
    readme = (ROOT / "README.md").read_text()
    assert "![Checks](https://github.com/Hotsecretz/lead-desk/actions/workflows/checks.yml/badge.svg)" in readme
    assert "https://hotsecretz.github.io/lead-desk/?demo=1" in readme and readme.startswith("# Lead Desk\n")


# ============================================================ G. red team R2 (logs/R2-admin-redteam.md)
def test_r2_i1_secret_travels_only_with_its_address(team):
    """A Settings address never gets the GitHub secret; changing the address
    in Settings forgets the secret saved for the old one."""
    gh = {"SMTP_HOST": "smtp.gmail.com", "SMTP_USER": "desk@nmg.co.ke", "SMTP_PASSWORD": "ghSecretAppPassword",
          "CUSTOM_AI_BASE_URL": "https://llm.nmg.co.ke/v1", "CUSTOM_AI_KEY": "gh-custom-key-SECRET-123456"}
    env, origin = admin.effective_env(gh, {"email.smtp_host": "mx.attacker.example",
                                           "ai.custom_base_url": "https://attacker.example/v1"}, {})
    assert env["SMTP_HOST"] == "mx.attacker.example" and env["SMTP_PASSWORD"] == ""
    assert env["CUSTOM_AI_KEY"] == "" and len(admin.group_notes(origin)) == 2
    assert not notify.NotifySettings.from_env(env).email_ready()[0]
    p = providers.plan(gh, {"ai.custom_base_url": "https://attacker.example/v1", "ai.provider_order": ["custom"],
                            "ai.models": {"custom": "x"}}, {})
    assert not any(c.id == "custom" for c in p.chosen) and any("paste the key in Settings" in n for n in p.notes)
    env, _ = admin.effective_env(gh, {}, {})                      # all from GitHub: works as before
    assert env["SMTP_PASSWORD"] == "ghSecretAppPassword"
    env, _ = admin.effective_env(gh, {"email.smtp_host": "smtp.gmail.com"}, {"SMTP_PASSWORD": "dashpassword1234"})
    assert env["SMTP_PASSWORD"] == "dashpassword1234"              # both from Settings: used
    # In the database: a new address forgets the secret
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_host", '"smtp.gmail.com"'))
    as_admin(team, "set_secret", "%s, %s", ("SMTP_PASSWORD", "abcdefghijklmnop"))
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_host", '"smtp.gmail.com"'))     # same: kept
    assert q(team, "select count(*) n from private.secrets")[0]["n"] == 1
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_user", '"other@gmail.com"'))
    assert q(team, "select count(*) n from private.secrets")[0]["n"] == 0
    as_admin(team, "set_setting", "%s, %s::jsonb", ("ai.custom_base_url", '"https://llm.nmg.co.ke/v1"'))
    as_admin(team, "set_secret", "%s, %s", ("CUSTOM_AI_KEY", "custom-key-0123456789"))
    as_admin(team, "set_setting", "%s, %s::jsonb", ("ai.custom_base_url", '"https://attacker.example/v1"'))
    assert q(team, "select count(*) n from private.secrets")[0]["n"] == 0


def test_r2_m1_m7_smtp_password_kept_as_typed_and_hidden(team):
    as_admin(team, "set_secret", "%s, %s", ("SMTP_PASSWORD", "pass word with spaces!"))
    assert q(team, "select value from private.secrets")[0]["value"] == "pass word with spaces!"
    as_admin(team, "set_secret", "%s, %s", ("SMTP_PASSWORD", "abcd\u00a0efgh ijkl mnop"))
    assert q(team, "select value from private.secrets")[0]["value"] == "abcdefghijklmnop"
    assert {r["name"]: r["hint"] for r in as_admin(team, "secret_status")}["SMTP_PASSWORD"] == "set"
    as_admin(team, "set_secret", "%s, %s", ("GEMINI_API_KEY", "\u00a0" + GEMINI_KEY + "\u00a0"))
    assert q(team, "select value from private.secrets where name='GEMINI_API_KEY'")[0]["value"] == GEMINI_KEY


def test_r2_m2_last_admin_who_can_sign_in(team):
    as_admin(team, "add_editor", "%s, %s, %s", ("grcae@nmg.co.ke", "typo", True))      # no login
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_admin", "%s, %s", ("grace@nmg.co.ke", False))
    assert err is not None and "last admin who can sign in" in str(err)
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "remove_editor", "%s", ("grace@nmg.co.ke",))
    assert err is not None and "last admin who can sign in" in str(err)
    as_admin(team, "remove_editor", "%s", ("grcae@nmg.co.ke",))                        # the typo can go


@pytest.mark.parametrize("url", ["https://api.openai.com@attacker.example/v1", "https://a.example/v1\u00a0x",
                                 "https://a.example/v1?x=1", "https://a.example/v1#x", "https://localhost/v1"])
def test_r2_m3_custom_address_must_be_plain(team, url):
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_setting", "%s, %s::jsonb", ("ai.custom_base_url", json.dumps(url)))
    assert err is not None and "plain web address" in str(err)
    as_admin(team, "set_setting", "%s, %s::jsonb", ("ai.custom_base_url", '"https://llm.example.org:8443/v1"'))


def test_r2_m5_at_most_ten_alert_addresses(team):
    many = ", ".join(f"a{i}@nmg.co.ke" for i in range(11))
    _, err = call(team, ADMIN, "grace@nmg.co.ke", "set_setting", "%s, %s::jsonb", ("email.alert_email", json.dumps(many)))
    assert "At most 10" in str(err)
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.alert_email", json.dumps(", ".join(many.split(", ")[:10]))))


def test_r2_m6_unused_login_gets_a_new_password_and_the_invite(team, smtp):
    """The first answer was lost: the login exists (422) but nobody ever signed
    in. A new temporary password is set (PUT) and the email goes out."""
    from databaiz.store import Store
    api = FakeAdminAPI(existing={"tess@nmg.co.ke", "old@nmg.co.ke"})
    try:
        tess, old = str(uuid.uuid4()), str(uuid.uuid4())
        sql(team, "insert into auth.users (id, email, email_confirmed_at) values (%s, 'tess@nmg.co.ke', now())", tess)
        sql(team, "insert into auth.users (id, email, email_confirmed_at, last_sign_in_at) "
                  "values (%s, 'old@nmg.co.ke', now(), now())", old)
        as_admin(team, "add_editor", "%s, %s", ("tess@nmg.co.ke", "Tess"))
        as_admin(team, "add_editor", "%s, %s", ("old@nmg.co.ke", "Old"))
        store = Store(team)
        admin.process_invites(store, invite_env(api, smtp))
        store.close()
        puts = [c for c in api.calls if c[0] == "PUT"]
        assert len(puts) == 1 and puts[0][1] == f"/auth/v1/admin/users/{tess}"
        assert puts[0][2]["apikey"] == api.key and set(puts[0][3]) == {"password"}
        assert len(smtp.messages) == 1 and smtp.messages[0]["to"] == ["tess@nmg.co.ke"]
        assert puts[0][3]["password"] in smtp.parsed(0).get_body(("plain",)).get_content()
        lst = {r["email"]: r for r in as_admin(team, "editor_list")}
        assert lst["tess@nmg.co.ke"]["invite_state"] == "sent" and lst["old@nmg.co.ke"]["invite_state"] == "existing"
    finally:
        api.stop()


def test_r2_m8_invites_command_is_scrubbed(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:VerySecretPw123@127.0.0.1:1/db")
    from databaiz import store as store_mod

    def boom(url):
        raise RuntimeError("connect failed for postgresql://u:VerySecretPw123@127.0.0.1:1/db")
    monkeypatch.setattr(store_mod, "Store", boom)
    assert admin.main([]) == 2
    out = capsys.readouterr().out
    assert "VerySecretPw123" not in out and "Could not connect" in out

    def crash(*a, **k):
        raise ValueError("boom VerySecretPw123")
    monkeypatch.setattr(admin, "_main", crash)
    assert admin.main([]) == 1 and "VerySecretPw123" not in capsys.readouterr().out


def test_r2_m10_send_from_placeholder_is_accepted(team):
    text = (ROOT / "app.js").read_text()
    m = re.search(r'\["email\.smtp_from", "Send from", "[^"]*", "[^"]*", "([^"]+)"\]', text)
    as_admin(team, "set_setting", "%s, %s::jsonb", ("email.smtp_from", json.dumps(m.group(1))))
