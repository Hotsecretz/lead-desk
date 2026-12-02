"""Setup check: tests every key and setting, and says how to fix what is wrong.

Run it from GitHub (Actions tab -> "Setup check" -> Run workflow), or here:
    cd pipeline
    python -m databaiz.doctor               # check only, sends nothing
    python -m databaiz.doctor --send-test   # also send a test email, Telegram
                                            # message and push notification

Every line says OK, PROBLEM (with the exact fix) or NOT SET UP (optional).
The Actions log of a public repository is PUBLIC, so this never prints a key,
a password or a full email address. Exit code 1 if anything is a PROBLEM.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import smtplib
import socket
import ssl
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from .config import ROOT
from .secrets import (DOUBLED_MESSAGE, EMAIL_RE, SECRET_VARS, Scrubber as _Scrubber, doubled_paste,
                      password_problem)

REPO = ROOT.parent                      # the repository root (config.js lives there)
SCHEMA_VERSION = "2026-12-04"           # must match app_meta in supabase/schema.sql
EXAMPLE_EMAILS = {"newsroom@example.com", "you@example.com", "editor@example.com"}

OK, PROBLEM, NOT_SET_UP = "OK", "PROBLEM", "NOT SET UP (optional)"

# The AI services come from providers.py (one list for the pipeline, the
# dashboard and this check). Tests point their addresses at fakes.
from . import providers as _providers  # noqa: E402
AI_KEY_VARS = _providers.AI_KEY_VARS
AI_KEY_PAGES = {p.id: p.key_url for p in _providers.PROVIDERS.values()}
AI_BILLING_PAGES = {
    "anthropic": "https://platform.claude.com/settings/billing",
    "openai": "https://platform.openai.com/settings/organization/billing",
    "gemini": "https://aistudio.google.com/usage",
    "openrouter": "https://openrouter.ai/settings/credits",
    "groq": "https://console.groq.com/settings/billing",
}
TELEGRAM_API = "https://api.telegram.org"

GH_SECRETS = "GitHub: Settings > Secrets and variables > Actions > Secrets tab"
GH_VARS = "GitHub: Settings > Secrets and variables > Actions > Variables tab"
DASH_AI = "the dashboard: Settings > AI"


@dataclass
class Result:
    status: str          # OK | PROBLEM | NOT SET UP (optional)
    name: str            # what was checked, e.g. "Database connection"
    detail: str          # one plain sentence
    fix: str = ""        # only for PROBLEM: exactly what to change, and where


# ---------------------------------------------------------------- masking
def mask_email(e: str) -> str:
    """g***@nmg.co.ke. Uses notify.mask_email when it is there, so the setup
    check and the daily run mask addresses the same way."""
    try:
        from .notify import mask_email as m
        out = m(e)
        if "@" in out and out != e:
            return out
    except Exception:
        pass
    local, _, domain = (e or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def _b64url_decode(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# The Scrubber lives in secrets.py so the daily run, notify.py and this
# setup check hide secrets the same way.
Scrubber = _Scrubber


# ---------------------------------------------------------------- config.js
def read_config_js(path: Path) -> dict[str, str]:
    """The quoted settings in config.js, e.g. {'supabaseUrl': 'https://...'}.
    Comment lines are ignored, so the examples in them never count."""
    text = path.read_text(encoding="utf-8")
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("//"))
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    out: dict[str, str] = {}
    for m in re.finditer(r"""\b(\w+)\s*:\s*(["'`])(.*?)\2""", text):
        out.setdefault(m.group(1), m.group(3).strip())
    return out


def config_js_error(path: Path) -> str | None:
    """None if config.js is valid JavaScript, else a short description.
    Uses `node --check` when Node.js is installed (it is on GitHub's
    runners); otherwise a strict check of the settings object."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if node:
        try:
            r = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            r = None
        if r is not None:
            if r.returncode == 0:
                return None
            m = re.search(r":(\d+)\s*\n", r.stderr or "")
            line = f" near line {m.group(1)}" if m else ""
            what = next((l.strip() for l in (r.stderr or "").splitlines() if "Error" in l), "")
            return f"Problem found{line}: {what[:120]}".rstrip(": ") + "."
    return _config_js_fallback(path.read_text(encoding="utf-8"))


_JS_TOKEN = re.compile(r"""\s+|//[^\n]*|/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`]*`"""
                       r"""|-?\d+(?:\.\d+)?|[A-Za-z_$][\w$]*|[{}():,;.=\[\]]""", re.S)


def _config_js_fallback(text: str) -> str | None:
    """Without Node.js: config.js must be exactly
    window.DATABAIZ_CONFIG = { key: value, key: value };  (comments allowed),
    where each value is a quoted string, a number, true, false or null."""
    toks, pos, line = [], 0, 1
    while pos < len(text):
        m = _JS_TOKEN.match(text, pos)
        if not m:
            return f"Problem found near line {line}: unexpected character {text[pos]!r}."
        t = m.group(0)
        if not (t.isspace() or t.startswith("//") or t.startswith("/*")):
            toks.append((t, line))
        line += t.count("\n")
        pos = m.end()
    want = ["window", ".", "DATABAIZ_CONFIG", "=", "{"]
    if [t for t, _ in toks[:5]] != want:
        return "Problem found near line 1: the file must start with window.DATABAIZ_CONFIG = {."
    i = 5

    def err(k, why):
        ln = toks[k][1] if k < len(toks) else line
        return f"Problem found near line {ln}: {why}."
    while True:
        if i < len(toks) and toks[i][0] == "}":
            break
        if i >= len(toks) or not re.fullmatch(r"[A-Za-z_$][\w$]*|\"[^\"]*\"|'[^']*'", toks[i][0]):
            return err(i, "expected a setting name")
        if i + 1 >= len(toks) or toks[i + 1][0] != ":":
            return err(i + 1, "expected a colon after the setting name")
        v = toks[i + 2][0] if i + 2 < len(toks) else ""
        if not (v[:1] in "\"'`" and v or re.fullmatch(r"-?\d+(\.\d+)?|true|false|null", v)):
            return err(i + 2, "expected a value in quotation marks")
        i += 3
        if i < len(toks) and toks[i][0] == ",":
            i += 1
            continue
        if i < len(toks) and toks[i][0] == "}":
            break
        return err(i, "a comma is missing between two settings")
    rest = [t for t, _ in toks[i + 1:]]
    if rest not in ([], [";"]):
        return err(i + 1, "unexpected text after the closing }")
    return None


def _jwt_role(key: str) -> str | None:
    parts = key.split(".")
    if len(parts) != 3:
        return None
    try:
        return json.loads(_b64url_decode(parts[1])).get("role")
    except Exception:
        return "unreadable"


def _project_ref_from_url(url: str) -> str | None:
    m = re.match(r"^https://([a-z0-9]{10,40})\.supabase\.co/?$", url or "")
    return m.group(1) if m else None


def _project_ref_from_db(db_url: str) -> str | None:
    try:
        u = urllib.parse.urlsplit(db_url)
    except ValueError:
        return None
    host, user = (u.hostname or ""), (u.username or "")
    m = re.match(r"^db\.([a-z0-9]+)\.supabase\.co$", host)
    if m:
        return m.group(1)
    if host.endswith(".pooler.supabase.com") and user.startswith("postgres."):
        return user.split(".", 1)[1]
    return None


def _plain(reason: str) -> str:
    """'Email digest not set up: SMTP_HOST is empty' -> 'SMTP_HOST is empty'."""
    return re.sub(r"^[^:]{0,40} not set up: ", "", (reason or "").strip()).rstrip(".")


# ---------------------------------------------------------------- the checks
class Doctor:
    def __init__(self, env=None, config_js: Path | None = None, send_test: bool = False,
                 http=None, smtp_timeout: float = 20, log: Callable[[str], None] = print):
        self.env = dict(os.environ if env is None else env)
        self.config_js = config_js or (REPO / "config.js")
        self.send_test = send_test
        self.http = http or requests
        self.smtp_timeout = smtp_timeout
        self.log = log
        self.results: list[Result] = []
        self.scrub = Scrubber(self.env)
        self._cfg: dict | None = None
        self._db_ok = False
        self.origin = {k: "GitHub" for k, v in self.env.items() if isinstance(v, str) and v.strip()}
        self.dash_settings: dict = {}
        self.dash_keys: dict = {}
        self._dash_loaded = False

    # -- helpers
    def get(self, name: str) -> str:
        return (self.env.get(name) or "").strip()

    def where(self, name: str) -> str:
        """'from Settings' or 'from GitHub' for a setting that is set."""
        return "from Settings" if self.origin.get(name) == "Settings" else "from GitHub"

    def load_dashboard(self):
        """Read what an admin saved in the dashboard's Settings and lay it
        over the GitHub values (the dashboard wins, as in the daily run)."""
        self._dash_loaded = True
        url = self.get("DATABASE_URL")
        if not url or password_problem(url):
            return
        try:
            import psycopg
            from psycopg.rows import dict_row
            with psycopg.connect(url, autocommit=True, connect_timeout=15, prepare_threshold=None,
                                 row_factory=dict_row) as conn:
                if conn.execute("select to_regclass('public.app_settings') is not null ok").fetchone()["ok"]:
                    self.dash_settings = {r["key"]: r["value"] for r in
                                          conn.execute("select key, value from public.app_settings").fetchall()
                                          if r["value"] is not None}
                if conn.execute("select to_regclass('private.secrets') is not null ok").fetchone()["ok"]:
                    self.dash_keys = {r["name"]: r["value"] for r in
                                      conn.execute("select name, value from private.secrets").fetchall()}
        except Exception:
            return                     # check_database explains connection problems
        from .admin import effective_env
        env, origin = effective_env(self.env, self.dash_settings, self.dash_keys)
        self.env = env
        for k, v in origin.items():
            if v == "Settings":
                self.origin[k] = "Settings"
        self.scrub = Scrubber(self.env)

    def status(self, name: str, ok: bool, message: str):
        """Record what a service said, for Settings (connection_status)."""
        if not self._db_ok:
            return
        try:
            import psycopg
            with psycopg.connect(self.get("DATABASE_URL"), autocommit=True, connect_timeout=15,
                                 prepare_threshold=None) as conn:
                if conn.execute("select to_regclass('public.connection_status')").fetchone()[0] is None:
                    return
                conn.execute("""insert into public.connection_status (name, ok, message, checked_at)
                                values (%s, %s, %s, now()) on conflict (name) do update
                                set ok = excluded.ok, message = excluded.message, checked_at = now()""",
                             (name, ok, self.scrub(message)[:500]))
        except Exception:
            pass

    def add(self, status, name, detail, fix=""):
        self.results.append(Result(status, name, detail, fix))

    def cfg(self) -> dict:
        if self._cfg is None:
            self._cfg = read_config_js(self.config_js)
        return self._cfg

    def notify_settings(self):
        """notify.NotifySettings from THIS doctor's environment."""
        from . import notify
        old = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update({k: v for k, v in self.env.items() if isinstance(v, str)})
            return notify.NotifySettings.from_env(self.env)
        finally:
            os.environ.clear()
            os.environ.update(old)

    def checks(self):
        return [
            ("Settings files", self.check_settings_files),
            ("Database", self.check_database),
            ("config.js", self.check_config_js),
            ("AI key", self.check_ai),
            ("Dashboard settings", self.check_dashboard_settings),
            ("Testers (Supabase secret key)", self.check_supabase_admin),
            ("Email", self.check_email),
            ("Push notifications", self.check_push),
            ("Telegram", self.check_telegram),
            ("Contact email", self.check_contact_email),
            ("Alert email", self.check_alert_email),
            ("Dashboard address", self.check_dashboard_url),
        ]

    def run(self) -> list[Result]:
        if not self._dash_loaded:
            self.load_dashboard()
        for name, fn in self.checks():
            before = len(self.results)
            try:
                fn()
            except Exception as e:   # one broken check never hides the others
                self.add(PROBLEM, name,
                         f"The check itself stopped with an error ({type(e).__name__}: {str(e)[:160]}).",
                         "This may be a fault in Lead Desk rather than your settings. "
                         "Send this log to Dickson.")
            if len(self.results) == before:
                self.add(PROBLEM, name, "The check gave no answer.", "Send this log to Dickson.")
        return self.results

    # 1 ---------------------------------------------------------------
    def check_settings_files(self):
        from .config import load_checklist, load_sources
        try:
            sources = load_sources()
        except Exception as e:
            self.add(PROBLEM, "Settings file sources.yaml",
                     f"It cannot be read: {str(e)[:200]}",
                     "Open pipeline/config/sources.yaml on GitHub, look at the line named above "
                     "(spaces at the start of lines matter), or undo your last edit from the file's History.")
            return
        on = sum(1 for s in sources if s.enabled)
        self.add(OK, "Settings file sources.yaml", f"Read correctly: {len(sources)} sources, {on} switched on.")
        try:
            load_checklist()
            self.add(OK, "Settings file checklist.yaml", "Read correctly.")
        except Exception as e:
            self.add(PROBLEM, "Settings file checklist.yaml", f"It cannot be read: {str(e)[:200]}",
                     "Open pipeline/config/checklist.yaml on GitHub and fix the part named above, "
                     "or undo your last edit from the file's History.")

    # 2 ---------------------------------------------------------------
    def check_database(self):
        name = "Database address (DATABASE_URL)"
        url = self.get("DATABASE_URL")
        where = f"{GH_SECRETS}, DATABASE_URL"
        if not url:
            self.add(PROBLEM, name, "The DATABASE_URL secret is empty, so the daily run cannot save anything.",
                     f"In Supabase press Connect > Session pooler and copy the address. Put your database "
                     f"password in place of [YOUR-DATABASE-PASSWORD]. Save it in {where}.")
            return
        if url[0] in "\"'" or url[-1] in "\"'":
            self.add(PROBLEM, name, "The address is wrapped in quotation marks.",
                     f"Edit {where} and paste the address again without quotation marks.")
            return
        if re.search(r"YOUR-[A-Z-]*PASSWORD", url.upper()):   # Supabase now writes [YOUR-DATABASE-PASSWORD]
            self.add(PROBLEM, name, "The address still contains [YOUR-DATABASE-PASSWORD].",
                     f"Replace [YOUR-DATABASE-PASSWORD], brackets included, with your database password, "
                     f"then save it again in {where}. Forgot the password? Supabase > Project Settings "
                     f"> Database > Reset database password.")
            return
        bad_pw = password_problem(url)
        if bad_pw:
            # Checked before connecting: such an address fails in confusing ways,
            # and the error text would quote part of the password.
            self.add(PROBLEM, name, bad_pw,
                     "Use only letters and numbers: Supabase > Project Settings > Database > Reset "
                     "database password. Then copy the Session pooler address again, put the new "
                     f"password in place of [YOUR-DATABASE-PASSWORD] and save it in {where}.")
            return
        try:
            u = urllib.parse.urlsplit(url)
            port = u.port
        except ValueError:
            self.add(PROBLEM, name, "The address is not in the right shape (it could not be read).",
                     f"Copy it again from Supabase: Connect > Session pooler. Save it in {where}. "
                     "If your password contains @, # or /, reset it to one with only letters and numbers.")
            return
        host, user = (u.hostname or ""), (u.username or "")
        if u.scheme not in ("postgresql", "postgres"):
            self.add(PROBLEM, name, "The address does not start with postgresql://.",
                     f"Copy the Session pooler address from Supabase (Connect > Session pooler) into {where}.")
            return
        if re.match(r"^db\.[a-z0-9]+\.supabase\.co$", host):
            self.add(PROBLEM, name,
                     "This is the 'Direct connection' address (db....supabase.co). GitHub cannot reach it: "
                     "it only works over IPv6.",
                     f"In Supabase press Connect, choose 'Session pooler' (not Direct), copy that address "
                     f"(it ends in pooler.supabase.com:5432) and save it in {where}.")
            return
        if host.endswith(".pooler.supabase.com"):
            if port == 6543:
                self.add(PROBLEM, name, "This is the 'Transaction pooler' address (port 6543).",
                         f"In Supabase press Connect and choose 'Session pooler' (port 5432). Save it in {where}.")
                return
            if port not in (5432, None):
                self.add(PROBLEM, name, f"The port is {port}; the Session pooler uses 5432.",
                         f"Copy the Session pooler address again from Supabase (Connect) into {where}.")
                return
            if not user.startswith("postgres."):
                self.add(PROBLEM, name,
                         "The user name should be postgres.<your project id>, but it is not.",
                         f"Copy the whole Session pooler address again from Supabase (Connect) into {where}.")
                return
            kind = "Session pooler address"
        else:
            kind = "database address (not a Supabase pooler address, so it is used as it is)"
        if not u.password and "supabase" in host:
            self.add(PROBLEM, name, "The address has no password in it.",
                     f"Copy the Session pooler address and put your database password in place of "
                     f"[YOUR-DATABASE-PASSWORD]. Save it in {where}.")
            return
        self.add(OK, name, f"Looks like a {kind}.")

        # connect
        import psycopg
        try:
            conn = psycopg.connect(url, autocommit=True, connect_timeout=15, prepare_threshold=None)
        except Exception as e:
            msg = str(e).lower()
            if "password authentication failed" in msg:
                why = "Supabase refused the password."
                fix = ("Reset it in Supabase > Project Settings > Database > Reset database password "
                       "(letters and numbers only), put it in the address, and save the address in "
                       f"{where}.")
            elif "tenant or user not found" in msg:
                why = "Supabase does not know this project or user name."
                fix = f"Copy the whole Session pooler address again from Supabase (Connect) into {where}."
            elif "timeout" in msg or "timed out" in msg or "could not translate host" in msg \
                    or "name or service not known" in msg or "nodename" in msg:
                why = "The database could not be reached."
                fix = ("Check the project is not paused (Supabase dashboard: press 'Restore project' if "
                       f"shown), then copy the Session pooler address again into {where}.")
            else:
                why = f"Could not connect ({type(e).__name__})."
                fix = ("Check the project is running in Supabase, then copy the Session pooler address "
                       f"again into {where}.")
            detail = " ".join(str(e).split())
            detail = detail.split("failed:", 1)[-1].strip()[:160]
            self.add(PROBLEM, "Database connection", why + " Details: " + detail, fix)
            return
        self._db_ok = True
        self.add(OK, "Database connection", "Connected.")
        rerun = ("In Supabase open SQL Editor > New query, paste the whole of supabase/schema.sql "
                 "from GitHub and press Run. It is safe to run more than once.")
        try:
            with conn.cursor() as cur:
                cur.execute("select to_regclass('public.leads') is not null, to_regclass('public.app_meta') is not null")
                has_leads, has_meta = cur.fetchone()
                if not has_leads:
                    self.add(PROBLEM, "Database tables", "The Lead Desk tables are not there yet.", rerun)
                    return
                version = None
                if has_meta:
                    cur.execute("select value from public.app_meta where key = 'schema_version'")
                    row = cur.fetchone()
                    version = row[0] if row else None
                if version != SCHEMA_VERSION:
                    self.add(PROBLEM, "Database tables",
                             f"The tables are from an older version ({version or 'before December 2026'}); "
                             f"this version needs {SCHEMA_VERSION}.", rerun)
                else:
                    self.add(OK, "Database tables", f"Present and current (version {SCHEMA_VERSION}).")

                cur.execute("select email from public.editors")
                emails = [r[0] for r in cur.fetchall()]
                if not emails:
                    self.add(PROBLEM, "Editors list", "Nobody is on the editors list, so nobody can sign in.",
                             "In Supabase open Table Editor > editors > Insert row, and add each editor's "
                             "email address in small letters.")
                else:
                    shown = ", ".join(mask_email(e) for e in emails[:5]) + (" ..." if len(emails) > 5 else "")
                    self.check_editor_accounts(cur, emails, shown)
                    self.check_admins(cur)

                cur.execute("""select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                               where n.nspname = 'public' and c.relkind in ('r', 'p')
                                 and not c.relrowsecurity order by 1""")
                open_tables = [r[0] for r in cur.fetchall()]
                if open_tables:
                    self.add(PROBLEM, "Row level security",
                             "These tables are not protected, so anyone with the public key could read them: "
                             + ", ".join(open_tables) + ".", rerun)
                else:
                    self.add(OK, "Row level security", "Switched on for every table.")
        finally:
            conn.close()

    def check_admins(self, cur):
        """At least one admin, or nobody can open the admin Settings."""
        cur.execute("""select count(*) from information_schema.columns
                       where table_schema = 'public' and table_name = 'editors' and column_name = 'is_admin'""")
        if not cur.fetchone()[0]:
            return                      # old schema: "Database tables" already says run schema.sql
        cur.execute("select email from public.editors where is_admin order by email")
        admins = [r[0] for r in cur.fetchall()]
        if admins:
            self.add(OK, "Admins", f"{len(admins)} admin(s): " + ", ".join(mask_email(a) for a in admins[:5]) + ".")
        else:
            self.add(PROBLEM, "Admins", "Nobody is an admin, so nobody can open the admin cards in Settings.",
                     "In Supabase open SQL Editor > New query, type  select public.make_first_admin('your "
                     "email address');  with your own address, and press Run.")

    def check_editor_accounts(self, cur, emails, shown):
        """An editor can only sign in with a Supabase Auth account whose email
        is confirmed (that is what is_editor() checks)."""
        try:
            cur.execute("""select lower(email), email_confirmed_at is not null from auth.users
                           where lower(email) = any(%s)""", (emails,))
            accounts = {}
            for e, confirmed in cur.fetchall():
                accounts[e] = accounts.get(e, False) or confirmed
        except Exception as e:
            self.add(OK, "Editors list", f"{len(emails)} editor(s): {shown}. Could not check their sign-in "
                     f"accounts ({type(e).__name__}).")
            return
        missing = [e for e in emails if e not in accounts]
        unconfirmed = [e for e in emails if e in accounts and not accounts[e]]
        if not missing and not unconfirmed:
            self.add(OK, "Editors list", f"{len(emails)} editor(s), each with a confirmed account: {shown}.")
            return
        parts = []
        if missing:
            parts.append("no account: " + ", ".join(mask_email(e) for e in missing))
        if unconfirmed:
            parts.append("email not confirmed: " + ", ".join(mask_email(e) for e in unconfirmed))
        self.add(PROBLEM, "Editors list",
                 f"{len(missing) + len(unconfirmed)} of {len(emails)} editor(s) cannot sign in yet ("
                 + "; ".join(parts) + ").",
                 "In Supabase open Authentication > Users > Add user > Create new user, type the same email "
                 "address as on the editors list, set a password and tick 'Auto Confirm User'. For an "
                 "existing user who is not confirmed, open the user and confirm the email.")

    # 3 ---------------------------------------------------------------
    def check_config_js(self):
        name = "config.js"
        where = "GitHub: open config.js, press the pencil icon"
        if not self.config_js.exists():
            self.add(PROBLEM, name, "config.js is missing from the repository.",
                     "Upload config.js again from the Lead Desk folder.")
            return
        syntax = config_js_error(self.config_js)
        if syntax:
            self.add(PROBLEM, name, "config.js has a typing mistake (often a missing comma or quotation mark). "
                     "The dashboard cannot read it, so it shows invented demo leads. " + syntax,
                     f"{where} and compare each line with the example: every line inside the {{ }} ends "
                     "with a comma, and every value sits between two straight quotation marks \"like this\". "
                     "Or undo your last edit from the file's History.")
            return
        cfg = self.cfg()
        url, key = cfg.get("supabaseUrl", ""), cfg.get("supabasePublishableKey", "")
        if key.startswith("sb_secret_") or _jwt_role(key) == "service_role":
            self.add(PROBLEM, name,
                     "config.js holds your Supabase SECRET key. Anyone on the internet can read config.js.",
                     f"Remove it now and rotate it: {where} and paste the publishable key "
                     "(sb_publishable_...) instead. Then in Supabase > Project Settings > API Keys, "
                     "delete that secret key and create a new one.")
            return
        if not url and not key:
            self.add(PROBLEM, name, "supabaseUrl and supabasePublishableKey are empty, so the dashboard "
                     "shows invented demo leads.",
                     f"{where}. Fill in both from Supabase > Project Settings > API Keys "
                     "(Project URL, and the publishable key sb_publishable_...).")
            return
        if not url:
            self.add(PROBLEM, name, "supabaseUrl is empty.",
                     f"{where} and paste the Project URL from Supabase > Project Settings > Data API.")
            return
        local = re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?/?$", url)
        if not (_project_ref_from_url(url) or local or re.match(r"^https://[^/\s]+/?$", url)):
            self.add(PROBLEM, name, "supabaseUrl does not look like https://<project-id>.supabase.co.",
                     f"{where} and paste the Project URL from Supabase > Project Settings > Data API, "
                     "with nothing after .supabase.co.")
            return
        if not key:
            self.add(PROBLEM, name, "supabasePublishableKey is empty.",
                     f"{where} and paste the publishable key (sb_publishable_...) from Supabase > "
                     "Project Settings > API Keys.")
            return
        if not (key.startswith("sb_publishable_") or _jwt_role(key) == "anon"):
            self.add(PROBLEM, name, "supabasePublishableKey does not look like a publishable key.",
                     f"{where} and paste the key that starts sb_publishable_ (Supabase > Project Settings "
                     "> API Keys).")
            return
        ref_db = _project_ref_from_db(self.get("DATABASE_URL"))
        ref_js = _project_ref_from_url(url)
        if ref_db and ref_js and ref_db != ref_js:
            self.add(PROBLEM, name, "config.js and DATABASE_URL point to two different Supabase projects.",
                     "Use the same project for both: compare the project id in supabaseUrl with the one in "
                     "the DATABASE_URL address (after postgres.).")
            return
        self.add(OK, name, "supabaseUrl and the publishable key are filled in (no secret key).")

        try:
            r = self.http.get(url.rstrip("/") + "/auth/v1/settings", headers={"apikey": key}, timeout=15)
        except requests.RequestException as e:
            self.add(PROBLEM, "Supabase project", f"The project did not answer ({type(e).__name__}).",
                     "Check supabaseUrl in config.js, and that the project is not paused (Supabase "
                     "dashboard: press 'Restore project' if shown).")
            return
        if r.status_code in (401, 403):
            self.add(PROBLEM, "Supabase project", f"The project refused the publishable key (HTTP {r.status_code}).",
                     f"{where} and paste the publishable key again from Supabase > Project Settings > API "
                     "Keys. It must come from the same project as supabaseUrl.")
            return
        if r.status_code != 200:
            self.add(PROBLEM, "Supabase project", f"The project answered with an error (HTTP {r.status_code}).",
                     "Check supabaseUrl in config.js and that the project is running (not paused).")
            return
        self.add(OK, "Supabase project", "The project answers and accepts the publishable key.")
        try:
            disabled = r.json().get("disable_signup")
        except ValueError:
            disabled = None
        if disabled is True:
            self.add(OK, "Supabase sign-ups", "Switched off: only people you create can sign in.")
        else:
            self.add(PROBLEM, "Supabase sign-ups",
                     "Anyone can create an account on your project (they still see no leads unless on the "
                     "editors list, but they should not be able to sign up at all).",
                     "In Supabase open Authentication > Sign In / Providers and switch off "
                     "'Allow new users to sign up', then Save.")

    # 4 ---------------------------------------------------------------
    def check_ai(self):
        """The effective AI order (as the daily run will use it), where each
        key came from, then one tiny real call per service."""
        keys = dict(self.dash_keys)
        env = {k: v for k, v in self.env.items() if not (self.origin.get(k) == "Settings" and k in keys)}
        plan = _providers.plan(env, self.dash_settings, keys)
        name = "AI order"
        bad = [n for n in plan.notes if "is not an AI service" in n]
        if bad:
            self.add(PROBLEM, name, bad[0],
                     f"Choose the AI in {DASH_AI}, or set the LLM_PROVIDER variable to one of "
                     f"{', '.join(_providers.PROVIDERS)} ({GH_VARS}), or delete it.")
        if not plan.chosen:
            hint = ""
            others = [n for n in plan.notes if "no https:// address" in n or "no model id" in n]
            self.add(PROBLEM, name if not bad else "AI key", "No AI is set up, so the daily run stops before "
                     "reading any document." + (" " + others[0] if others else ""),
                     "Add a Gemini key in the dashboard: Settings > AI (a free key from "
                     "https://aistudio.google.com/apikey), or save it as GEMINI_API_KEY in "
                     f"{GH_SECRETS}.{hint}")
            return
        free = " The first one is a free tier, so the run makes at most " \
               f"{_providers.calls_cap(plan, self.env)} AI calls." if plan.first_is_free else ""
        skipped = [n for n in plan.notes if "has no key" in n or "Skipped" in n and n not in bad]
        self.add(OK, name, f"{plan.describe()} (order {'from Settings' if plan.order_from == 'Settings' else 'from GitHub' if plan.order_from == 'GitHub' else 'automatic: every service with a key'})."
                 + free + (" " + " ".join(skipped) if skipped else ""))
        for c in plan.chosen:
            self.check_one_ai(c)

    def check_one_ai(self, c):
        from .analyse import GEMINI_PREPAID, GEMINI_QUOTA
        p = c.provider
        var, key, model = p.key_name, c.key, c.model
        name = f"AI key ({var})"
        where = DASH_AI if c.key_from == "Settings" else f"{GH_SECRETS}, {var}"
        key_page = p.key_url or "your AI provider's website"
        if doubled_paste(key):
            self.add(PROBLEM, name, DOUBLED_MESSAGE, f"Paste the key once in {where}.")
            return
        prompt = "Reply with OK"
        if p.style == "anthropic":
            url = p.url
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
            body = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": prompt}]}
        elif p.style == "gemini":
            url = p.url.format(model=urllib.parse.quote(model, safe=""))
            headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
            body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"maxOutputTokens": 16}}
        else:
            url = p.url
            if p.id == "custom":
                url = c.base_url.rstrip("/")
                url += "" if url.endswith("/chat/completions") else "/chat/completions"
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            body = {"model": model, "max_completion_tokens": 16, "messages": [{"role": "user", "content": prompt}]}
            if p.id != "openai":
                body = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": prompt}]}
        try:
            r = self.http.post(url, headers=headers, json=body, timeout=60)
        except requests.RequestException as e:
            self.add(PROBLEM, name, f"{p.label} could not be reached ({type(e).__name__}).",
                     "Try the setup check again in a few minutes.")
            return
        text = (r.text or "")[:2000].lower()
        code = r.status_code
        model_where = f"the model for {p.label} in {DASH_AI} (or the LLM_MODEL variable)"
        prepaid = p.id == "gemini" and (code == 402 or "prepayment" in text or "prepaid" in text)
        credit = prepaid or code == 402 or any(w in text for w in (
            "credit balance", "insufficient_quota", "billing", "quota", "resource_exhausted", "exceeded your current"))
        bad_key = any(w in text for w in ("invalid x-api-key", "incorrect api key", "api key not valid",
                                           "api_key_invalid", "invalid api key", "invalid_api_key",
                                           "access_token_type_unsupported"))
        token_limit = "max_tokens" in text or "output limit" in text or "max_completion_tokens" in text
        label = f"{p.label} ({model}, key {self.where(var) if c.key_from == 'GitHub' else 'from Settings'})"
        if code == 200 or (code == 400 and token_limit and not bad_key and not credit):
            self.add(OK, name, f"{label} answered a test message.")
            self.status(f"ai:{p.id}", True, f"{p.label} answered the setup check ({model}).")
            return
        if code == 401 or bad_key:
            if p.id == "gemini":
                detail = "Google says this key is not valid: copy it again from aistudio.google.com > Get API key, paste once."
            else:
                detail = f"{p.label} says the key is wrong (HTTP {code})."
            self.add(PROBLEM, name, detail if p.id != "gemini" else f"{detail} (HTTP {code})",
                     f"Create a new key at {key_page} and paste it once, with no spaces, in {where}.")
            self.status(f"ai:{p.id}", False, detail)
        elif prepaid:
            self.add(PROBLEM, name, f"{p.label}: {GEMINI_PREPAID} (HTTP {code})",
                     "Add credit at https://aistudio.google.com (Billing), or create a key in a Google project "
                     f"without billing and paste it in {where}.")
            self.status(f"ai:{p.id}", False, f"{p.label}: {GEMINI_PREPAID}")
        elif credit:
            if p.id == "gemini":
                self.add(PROBLEM, name, f"{GEMINI_QUOTA} (HTTP {code}). The key works.",
                         "Wait until tomorrow, or add a back-up AI (for example Claude) in " + DASH_AI + ".")
                self.status(f"ai:{p.id}", False, GEMINI_QUOTA)
            else:
                self.add(PROBLEM, name, f"{p.label} accepted the key but the account has no credit left "
                         f"(HTTP {code}).",
                         f"Add credit or raise the spending limit at {AI_BILLING_PAGES.get(p.id, key_page)}, then "
                         "run this check again.")
                self.status(f"ai:{p.id}", False, f"{p.label}: the account has no credit left.")
        elif code == 403:
            self.add(PROBLEM, name, f"{p.label} accepted the key but it is not allowed to use this service "
                     f"or model (HTTP 403).",
                     f"Check the key's permissions at {key_page}, or ask whoever gave you the key to allow "
                     "it to call the API.")
        elif code == 404 or "not_found" in text or "model not found" in text or "does not exist" in text:
            self.add(PROBLEM, name, f"{p.label} does not know the model '{model}' (HTTP {code}).",
                     f"The model id is wrong. Fix {model_where}.")
            self.status(f"ai:{p.id}", False, f"{p.label}: the model {model} is not known.")
        elif code == 429:
            self.add(OK, name, f"{label}: the key works but the service is busy right now (HTTP 429). "
                     "The daily run waits and retries.")
        elif code >= 500:
            self.add(PROBLEM, name, f"{p.label} is having trouble right now (HTTP {code}), so the key "
                     "could not be tested.", "Run this check again in an hour.")
        else:
            self.add(PROBLEM, name, f"{p.label} refused the test message (HTTP {code}).",
                     f"Check the key at {key_page} and {model_where}. Send this log to Dickson if it still fails.")

    def check_dashboard_settings(self):
        name = "Dashboard settings"
        if not self.get("DATABASE_URL") or not (self.dash_settings or self.dash_keys):
            self.add(OK, name, "Nothing is saved in the dashboard's Settings, so the GitHub secrets and "
                     "variables are used.")
            return
        keys = sorted(k for k in self.dash_keys)
        self.add(OK, name, f"{len(self.dash_settings)} setting(s) and {len(keys)} key(s) saved in Settings "
                 f"({', '.join(keys) or 'no keys'}). They win over GitHub values with the same name.")

    def check_supabase_admin(self):
        """SUPABASE_SECRET_KEY lets the run create testers' logins. A
        harmless GET (list one user) proves it works."""
        name = "Testers (Supabase secret key)"
        key = self.get("SUPABASE_SECRET_KEY")
        where = "the dashboard: Settings > Testers and editors" if self.origin.get("SUPABASE_SECRET_KEY") == "Settings" \
            else f"{GH_SECRETS}, SUPABASE_SECRET_KEY"
        if not key:
            self.add(NOT_SET_UP, name, "SUPABASE_SECRET_KEY is empty. 'Add a tester' saves the tester, but "
                     "their login and email wait until it is set.")
            return
        if doubled_paste(key):
            self.add(PROBLEM, name, DOUBLED_MESSAGE, f"Paste the key once in {where}.")
            return
        if key.startswith("sb_publishable_"):
            self.add(PROBLEM, name, "This is the publishable key, not the secret key.",
                     f"Paste the secret key (sb_secret_..., Supabase > Project Settings > API Keys) in {where}.")
            return
        url = (self.get("SUPABASE_URL") or (self.cfg().get("supabaseUrl", "") if self.config_js.exists() else "")).rstrip("/")
        if not url:
            self.add(PROBLEM, name, "The project address is unknown (supabaseUrl in config.js is empty).",
                     "Fill in supabaseUrl in config.js first.")
            return
        try:
            r = self.http.get(url + "/auth/v1/admin/users", params={"per_page": 1},
                              headers={"apikey": key}, timeout=20)
        except requests.RequestException as e:
            self.add(PROBLEM, name, f"Supabase did not answer ({type(e).__name__}).",
                     "Check the project is not paused, then run this check again.")
            return
        if r.status_code == 200:
            self.add(OK, name, f"The secret key ({self.where('SUPABASE_SECRET_KEY')}) can create testers' logins.")
            self.status("supabase_admin", True, "The Supabase secret key works.")
        elif r.status_code in (401, 403):
            self.add(PROBLEM, name, f"Supabase refused the secret key (HTTP {r.status_code}).",
                     f"Copy the secret key again from Supabase > Project Settings > API Keys (it starts "
                     f"sb_secret_) and paste it once in {where}. It must be from the same project as config.js.")
            self.status("supabase_admin", False, f"Supabase refused the secret key (HTTP {r.status_code}).")
        else:
            self.add(PROBLEM, name, f"Supabase answered with an error (HTTP {r.status_code}).",
                     "Run this check again later. Send this log to Dickson if it stays.")

    # 5 ---------------------------------------------------------------
    def check_email(self):
        name = "Email digest"
        ns = self.notify_settings()
        ok, reason = ns.email_ready()
        reason = _plain(reason)
        if not ok:
            if not any(self.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")):
                self.add(NOT_SET_UP, name, f"{reason or 'SMTP_HOST is empty'}. Editors get no email digest.")
            else:
                self.add(PROBLEM, name, f"Half set up: {reason}.",
                         f"Fill in SMTP_HOST, SMTP_USER ({GH_VARS}) and SMTP_PASSWORD ({GH_SECRETS}), "
                         "or empty all three to switch email off.")
            return
        host, port = ns.smtp_host, int(ns.smtp_port or 587)
        gmail = "gmail" in host.lower() or "google" in host.lower()
        gmail_hint = (" Gmail needs an App Password (Google Account > Security > 2-Step Verification > "
                      "App passwords), not your normal password." if gmail else "")
        try:
            if port == 465:
                s = smtplib.SMTP_SSL(host, port, timeout=self.smtp_timeout,
                                     context=ssl.create_default_context())
            else:
                s = smtplib.SMTP(host, port, timeout=self.smtp_timeout)
                s.ehlo()
                if s.has_extn("starttls"):
                    s.starttls(context=ssl.create_default_context())
                    s.ehlo()
                elif host not in ("localhost", "127.0.0.1"):
                    s.quit()
                    self.add(PROBLEM, name, f"The mail server {host} does not offer encryption on port {port}.",
                             f"Use port 587 or 465 in the SMTP_PORT variable ({GH_VARS}).")
                    return
        except (OSError, smtplib.SMTPException) as e:
            self.add(PROBLEM, name, f"Could not reach the mail server {host} on port {port} "
                     f"({type(e).__name__}).",
                     f"Check SMTP_HOST and SMTP_PORT ({GH_VARS}). Gmail is smtp.gmail.com, port 587.")
            return
        try:
            s.login(ns.smtp_user, ns.smtp_password)
        except smtplib.SMTPAuthenticationError as e:
            self.add(PROBLEM, name, f"The mail server refused the user name or password (code {e.smtp_code}).",
                     f"Check SMTP_USER ({GH_VARS}) and SMTP_PASSWORD ({GH_SECRETS}).{gmail_hint}")
            return
        except smtplib.SMTPNotSupportedError:
            self.add(PROBLEM, name, "The mail server does not accept a login on this port.",
                     f"Use port 587 in the SMTP_PORT variable ({GH_VARS}).")
            return
        finally:
            try:
                s.quit()
            except Exception:
                pass
        self.add(OK, name, f"Signed in to {host} as {mask_email(ns.smtp_user) if '@' in ns.smtp_user else 'the SMTP user'}.")
        if not self.send_test:
            return
        to = self.get("ALERT_EMAIL") or self.get("CONTACT_EMAIL")
        if not to or "@" not in to:
            self.add(PROBLEM, "Test email", "Nowhere to send it: ALERT_EMAIL and CONTACT_EMAIL are empty.",
                     f"Add an ALERT_EMAIL variable ({GH_VARS}).")
            return
        from . import notify
        try:
            notify.send_email(ns, [to], "Lead Desk test email",
                              "This is a test from the Lead Desk setup check. Email works.")
        except Exception as e:
            self.add(PROBLEM, "Test email", f"Sending failed: {str(e)[:200]}",
                     f"Check SMTP_FROM ({GH_VARS}): many mail services only send from the SMTP_USER "
                     "address.")
            return
        self.add(OK, "Test email", f"Sent to {mask_email(to)}. Check that inbox (and its spam folder).")

    # 6 ---------------------------------------------------------------
    def check_push(self):
        name = "Push notifications"
        from . import notify
        private = self.get("VAPID_PRIVATE_KEY")
        public = (self.cfg().get("vapidPublicKey", "") if self.config_js.exists() else "") \
            or self.get("VAPID_PUBLIC_KEY")        # config.js wins; else Settings > Notifications
        keys_page = "tools/keys.html (open it from your GitHub Pages site: <your site>/tools/keys.html)"
        if public:
            try:
                raw = _b64url_decode(public)
            except Exception:
                raw = b""
            if len(raw) == 32:
                self.add(PROBLEM, name, "config.js vapidPublicKey holds a PRIVATE key. Anyone can read config.js.",
                         f"Remove it from config.js now. Make a new pair with {keys_page}: the public key "
                         "goes in config.js, the private key in the VAPID_PRIVATE_KEY secret.")
                return
            if len(raw) != 65 or raw[0] != 4:
                self.add(PROBLEM, name, "config.js vapidPublicKey is not a valid public key.",
                         f"Paste the public key from {keys_page} into config.js as vapidPublicKey.")
                return
        if not private and not public:
            self.add(NOT_SET_UP, name, "VAPID_PRIVATE_KEY and config.js vapidPublicKey are empty. "
                     "Phones and browsers get no alerts.")
            return
        if not private:
            self.add(PROBLEM, name, "config.js has vapidPublicKey but the VAPID_PRIVATE_KEY secret is empty.",
                     f"Save the private key from the same pair as VAPID_PRIVATE_KEY in {GH_SECRETS}. Lost it? "
                     f"Make a new pair with {keys_page} and replace both halves.")
            return
        if not public:
            self.add(PROBLEM, name, "VAPID_PRIVATE_KEY is set but config.js has no vapidPublicKey.",
                     f"Paste the public key from the same pair into config.js as vapidPublicKey. Lost it? "
                     f"Make a new pair with {keys_page} and replace both halves.")
            return
        try:
            derived = notify.vapid_public_key(private)
        except Exception:
            self.add(PROBLEM, name, "VAPID_PRIVATE_KEY is not a valid key.",
                     f"Make a new pair with {keys_page}. Save the private key as VAPID_PRIVATE_KEY in "
                     f"{GH_SECRETS} and the public key in config.js.")
            return
        if derived.rstrip("=") != public.rstrip("="):
            self.add(PROBLEM, name, "The two halves do not match.",
                     f"Paste the public key from {keys_page} into config.js (vapidPublicKey) from the SAME "
                     "pair as VAPID_PRIVATE_KEY. If unsure, make a new pair and replace both.")
            return
        ns = self.notify_settings()
        ready, reason = ns.push_ready()
        reason = _plain(reason)
        if not ready:
            self.add(PROBLEM, name, f"The keys match, but: {reason}.", f"Fix that setting ({GH_VARS}).")
            return
        self.add(OK, name, "VAPID_PRIVATE_KEY and config.js vapidPublicKey are a matching pair.")
        if self.send_test:
            self.send_test_pushes(ns)

    def send_test_pushes(self, ns):
        from . import notify
        name = "Test push"
        if not self._db_ok:
            self.add(PROBLEM, name, "Not sent: the database is not reachable, so the devices are unknown.",
                     "Fix the database lines above first.")
            return
        import psycopg
        with psycopg.connect(self.get("DATABASE_URL"), autocommit=True, connect_timeout=15,
                             prepare_threshold=None) as conn:
            if conn.execute("select to_regclass('public.push_subscriptions')").fetchone()[0] is None:
                self.add(PROBLEM, name, "Not sent: the push_subscriptions table is missing.",
                         "Run supabase/schema.sql again in Supabase SQL Editor.")
                return
            subs = conn.execute("select endpoint, p256dh, auth, editor_email from public.push_subscriptions "
                                "order by id").fetchall()
        if not subs:
            self.add(OK, name, "No device has switched on notifications yet. On the dashboard, open "
                     "Settings > Notifications and press 'Turn on' on each phone or computer.")
            return
        url = ns.dashboard_url or ""
        payload = {"title": "Lead Desk test", "body": "Lead Desk test: notifications work on this device",
                   "url": url, "data": {"url": url}}
        sent, failed = 0, []
        for endpoint, p256dh, auth, who in subs:
            if not notify.known_push_service(endpoint):
                failed.append(f"{mask_email(who or '')}: not sent, the address is not a known push service")
                continue
            try:
                status = notify.send_push(ns, {"endpoint": endpoint, "p256dh": p256dh, "auth": auth}, payload)
            except Exception as e:
                failed.append(f"{mask_email(who or '')}: {type(e).__name__}")
                continue
            if 200 <= status < 300:
                sent += 1
            elif status in (404, 410):
                failed.append(f"{mask_email(who or '')}: that device has switched notifications off "
                              "(the next daily run removes it)")
            else:
                failed.append(f"{mask_email(who or '')}: HTTP {status}")
        if failed and not sent:
            self.add(PROBLEM, name, f"Sent to 0 of {len(subs)} device(s). " + "; ".join(failed) + ".",
                     "On each device open the dashboard, Settings > Notifications, turn notifications off "
                     "and on again. If every device fails, make a new key pair with tools/keys.html.")
        else:
            extra = (" Not delivered: " + "; ".join(failed) + ".") if failed else ""
            self.add(OK, name, f"Sent to {sent} of {len(subs)} device(s). Each should show a notification "
                     f"now.{extra}")

    # 7 ---------------------------------------------------------------
    def check_telegram(self):
        name = "Telegram"
        token, chat = self.get("TELEGRAM_BOT_TOKEN"), self.get("TELEGRAM_CHAT_ID")
        if not token and not chat:
            self.add(NOT_SET_UP, name, "TELEGRAM_BOT_TOKEN is empty. No Telegram messages.")
            return
        if not token:
            self.add(PROBLEM, name, "TELEGRAM_CHAT_ID is set but the TELEGRAM_BOT_TOKEN secret is empty.",
                     f"In Telegram, ask @BotFather for your bot's token and save it as TELEGRAM_BOT_TOKEN in "
                     f"{GH_SECRETS}.")
            return
        if not chat:
            self.add(PROBLEM, name, "TELEGRAM_BOT_TOKEN is set but the TELEGRAM_CHAT_ID variable is empty.",
                     f"Add the bot to your newsroom group, then save the group's id (it starts with -100) as "
                     f"TELEGRAM_CHAT_ID in {GH_VARS}.")
            return
        ready, reason = self.notify_settings().telegram_ready()
        if not ready:
            self.add(PROBLEM, name, _plain(reason) + ".",
                     f"Check TELEGRAM_BOT_TOKEN ({GH_SECRETS}) and TELEGRAM_CHAT_ID ({GH_VARS}).")
            return
        base = f"{TELEGRAM_API}/bot{token}"
        try:
            r = self.http.get(base + "/getMe", timeout=20)
        except requests.RequestException as e:
            self.add(PROBLEM, name, f"Telegram could not be reached ({type(e).__name__}).",
                     "Run this check again in a few minutes.")
            return
        if r.status_code in (401, 404):
            self.add(PROBLEM, name, "Telegram says the bot token is wrong.",
                     f"In Telegram, open @BotFather > /mybots > your bot > API Token, copy it and save it "
                     f"as TELEGRAM_BOT_TOKEN in {GH_SECRETS}.")
            return
        if r.status_code != 200:
            self.add(PROBLEM, name, f"Telegram answered with an error (HTTP {r.status_code}).",
                     "Run this check again later.")
            return
        bot = ((r.json() or {}).get("result") or {}).get("username", "your bot")
        try:
            c = self.http.get(base + "/getChat", params={"chat_id": chat}, timeout=20)
        except requests.RequestException as e:
            self.add(PROBLEM, name, f"The bot @{bot} works, but whether it can see chat {chat} could not be "
                     f"checked (Telegram did not answer: {type(e).__name__}).",
                     "Run this check again in a few minutes.")
            return
        if c.status_code != 200:
            self.add(PROBLEM, name, f"The bot @{bot} works, but it cannot see chat {chat}.",
                     f"Add @{bot} to your newsroom group, then check TELEGRAM_CHAT_ID ({GH_VARS}). "
                     "Group ids start with -100.")
            return
        self.add(OK, name, f"Bot @{bot} works and can see the newsroom chat.")
        if self.send_test:
            from . import notify
            ns = self.notify_settings()
            try:
                notify.telegram_send(ns, "Lead Desk test: Telegram messages work in this chat.")
            except Exception as e:
                self.add(PROBLEM, "Test Telegram message", f"Sending failed: {str(e)[:160]}",
                         f"Make sure @{bot} is allowed to post in the group (group settings > "
                         "Administrators, or allow members to send messages).")
                return
            self.add(OK, "Test Telegram message", "Sent. Check the newsroom chat.")

    # 8 ---------------------------------------------------------------
    def check_contact_email(self):
        name = "Contact email (CONTACT_EMAIL)"
        e = self.get("CONTACT_EMAIL")
        fix = (f"Set the CONTACT_EMAIL variable ({GH_VARS}) to a real address that website owners can "
               "write to about your tool.")
        if not e:
            self.add(PROBLEM, name, "It is empty, so websites see an example address that reaches nobody.", fix)
        elif e.lower() in EXAMPLE_EMAILS or e.lower().endswith(("@example.com", "@example.org")):
            self.add(PROBLEM, name, "It is still the example address.", fix)
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
            self.add(PROBLEM, name, "It does not look like an email address.", fix)
        else:
            self.add(OK, name, f"Set ({mask_email(e)}).")


    # 9 ---------------------------------------------------------------
    def check_alert_email(self):
        name = "Alert email (ALERT_EMAIL)"
        raw = self.get("ALERT_EMAIL")
        if not raw:
            self.add(NOT_SET_UP, name, "It is empty. Nobody is emailed when a source is down or the daily run "
                     "fails (GitHub still emails the repository owner about a failed run).")
            return
        parts = [p for p in re.split(r"[,;\s]+", raw) if p]
        bad = [p for p in parts if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", p)]
        if bad or not parts:
            self.add(PROBLEM, name, f"{len(bad) or 1} part(s) do not look like an email address.",
                     f"Set the ALERT_EMAIL variable ({GH_VARS}) to one address, or several separated by "
                     "commas, for example newsdesk@nmg.co.ke, editor@nmg.co.ke.")
            return
        self.add(OK, name, "Set: " + ", ".join(mask_email(p) for p in parts) + ".")

    # 10 --------------------------------------------------------------
    def check_dashboard_url(self):
        name = "Dashboard address (DASHBOARD_URL)"
        raw = self.get("DASHBOARD_URL")
        if not raw:
            self.add(OK, name, "Not set, so links use https://<owner>.github.io/<repo>/ (the usual "
                     "GitHub Pages address).")
            return
        if not re.fullmatch(r"https://[^\s/]+\.[^\s/]+(/\S*)?", raw):
            self.add(PROBLEM, name, "It must start with https:// (links in emails and notifications use it).",
                     f"Set the DASHBOARD_URL variable ({GH_VARS}) to the full address of the dashboard, "
                     "for example https://grace.github.io/lead-desk/, or delete the variable to use the "
                     "GitHub Pages address.")
            return
        self.add(OK, name, f"Set ({raw}).")


# ---------------------------------------------------------------- output
def summary_line(results: list[Result]) -> str:
    ok = sum(r.status == OK for r in results)
    bad = sum(r.status == PROBLEM for r in results)
    off = sum(r.status == NOT_SET_UP for r in results)
    return f"{ok} OK, {bad} problem{'s' if bad != 1 else ''}, {off} not set up"


def render(results: list[Result], scrub: Callable[[str], str]) -> list[str]:
    lines = ["Lead Desk setup check", "=" * 21]
    for r in results:
        lines.append(scrub(f"{r.status:<9} {r.name}: {r.detail}"))
        if r.status == PROBLEM and r.fix:
            lines.append(scrub(f"          Fix: {r.fix}"))
    lines += ["", summary_line(results)]
    return lines


def render_markdown(results: list[Result], scrub: Callable[[str], str]) -> str:
    icon = {OK: "OK", PROBLEM: "**PROBLEM**", NOT_SET_UP: "not set up (optional)"}
    out = ["## Lead Desk setup check", "", f"**{summary_line(results)}**", "",
           "| Result | Check | What it found, and the fix |", "|---|---|---|"]
    for r in results:
        text = r.detail + (f"<br>**Fix:** {r.fix}" if r.status == PROBLEM and r.fix else "")
        out.append(scrub(f"| {icon[r.status]} | {r.name} | {text.replace('|', '/')} |"))
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check every Lead Desk key and setting.")
    ap.add_argument("--send-test", action="store_true",
                    help="also send a test email, Telegram message and push to every subscribed device")
    args = ap.parse_args(argv)
    socket.setdefaulttimeout(60)
    doc = Doctor(send_test=args.send_test)
    results = doc.run()
    for line in render(results, doc.scrub):
        print(line)
    summary_file = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_file:
        try:
            with open(summary_file, "a", encoding="utf-8") as f:
                f.write(render_markdown(results, doc.scrub))
        except OSError:
            pass
    return 1 if any(r.status == PROBLEM for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
