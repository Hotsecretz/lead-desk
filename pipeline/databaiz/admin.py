"""What an admin sets in the dashboard's Settings, used by the pipeline.

1. Settings and keys: the dashboard stores plain settings in
   public.app_settings and keys in private.secrets (write-only from the
   browser). `effective_env` lays them over the GitHub secrets and
   variables: the dashboard wins when both are set, GitHub is the fallback.
2. Testers: "Add a tester" queues a row in public.editor_invites. Here we
   create the tester's Supabase login with the Admin API (secret key
   SUPABASE_SECRET_KEY), email them a temporary password, and delete the
   logins of removed editors. Run at the start of every real run and by
   the "Send tester invites" workflow (python -m databaiz.admin).

GitHub Actions logs are public: tester emails are always masked and the
temporary password is never printed or stored.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets as _secrets
import sys

import requests

from . import secrets as sec
from .config import ROOT

REPO = ROOT.parent

# Dashboard setting -> the GitHub variable it replaces.
SETTING_ENV = {
    "email.smtp_host": "SMTP_HOST",
    "email.smtp_port": "SMTP_PORT",
    "email.smtp_user": "SMTP_USER",
    "email.smtp_from": "SMTP_FROM",
    "email.alert_email": "ALERT_EMAIL",
    "telegram.chat_id": "TELEGRAM_CHAT_ID",
    "contact_email": "CONTACT_EMAIL",
    "push.vapid_public_key": "VAPID_PUBLIC_KEY",
    "ai.custom_base_url": "CUSTOM_AI_BASE_URL",
    "ai.max_calls_per_run": "MAX_AI_CALLS_PER_RUN",
}
# Keys an admin may paste in Settings (the same list is in schema.sql's set_secret).
SECRET_NAMES = ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
                "GROQ_API_KEY", "CUSTOM_AI_KEY", "SMTP_PASSWORD", "TELEGRAM_BOT_TOKEN",
                "VAPID_PRIVATE_KEY", "SUPABASE_SECRET_KEY")
ADMIN_TIMEOUT = 30
# A secret travels only with the address it was saved with: if any address
# field of a group comes from Settings, the secret must come from Settings too
# (never the GitHub one), so a dashboard admin cannot send a GitHub-only
# password to a server of their choice.
SECRET_GROUPS = {
    "SMTP_PASSWORD": ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_FROM"),
    "CUSTOM_AI_KEY": ("CUSTOM_AI_BASE_URL",),
}
GROUP_NOTES = {
    "SMTP_PASSWORD": "The mail server or sign-in was changed in Settings, so the email password saved in GitHub "
                     "is not used: paste the password in Settings > Email too.",
    "CUSTOM_AI_KEY": "The address of the 'Other' AI service was changed in Settings, so the key saved in GitHub "
                     "is not used: paste the key in Settings > AI too.",
}


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(int(v)) if float(v).is_integer() else str(v)
    if isinstance(v, (list, dict)):
        return json.dumps(v)
    return str(v).strip()


def effective_env(env, settings: dict | None, secrets: dict | None) -> tuple[dict, dict]:
    """(env with dashboard values laid over it, {name: 'Settings'|'GitHub'})."""
    out = {k: v for k, v in dict(env).items() if isinstance(v, str)}
    origin = {k: "GitHub" for k, v in out.items() if v.strip()}
    for key, name in SETTING_ENV.items():
        v = _text((settings or {}).get(key))
        if v:
            out[name], origin[name] = v, "Settings"
    for name, v in (secrets or {}).items():
        if name in SECRET_NAMES and (v or "").strip():
            out[name], origin[name] = v.strip(), "Settings"
            sec.register(v)
    for secret, fields in SECRET_GROUPS.items():
        if any(origin.get(f) == "Settings" for f in fields) and origin.get(secret) == "GitHub":
            out[secret] = ""
            origin[secret] = "dropped"
    return out, origin


def group_notes(origin: dict) -> list[str]:
    """Plain notes for secrets left out by the rule above."""
    return [GROUP_NOTES[k] for k, v in origin.items() if v == "dropped" and k in GROUP_NOTES]


@contextlib.contextmanager
def overlay_env(values: dict):
    """Use these values as the environment for the duration of a run."""
    old = dict(os.environ)
    try:
        os.environ.update({k: v for k, v in values.items() if isinstance(v, str)})
        yield
    finally:
        os.environ.clear()
        os.environ.update(old)


def supabase_url(env) -> str:
    """The project address: SUPABASE_URL, else supabaseUrl in config.js."""
    url = (env.get("SUPABASE_URL") or "").strip()
    if not url:
        try:
            from .doctor import read_config_js
            url = read_config_js(REPO / "config.js").get("supabaseUrl", "")
        except Exception:
            url = ""
    return url.rstrip("/")


def admin_headers(key: str) -> dict:
    # Supabase: send secret keys on the apikey header only (V1 fact-check, item 5).
    return {"apikey": key, "Content-Type": "application/json"}


def invite_email(dashboard_url: str, email: str, password: str, name: str = "") -> tuple[str, str]:
    hello = f"Hello {name.strip()}," if (name or "").strip() else "Hello,"
    text = "\n".join([
        hello, "",
        "You have been added as a tester on Lead Desk, the newsroom's story-lead tool.", "",
        f"Open the dashboard: {dashboard_url or '(ask the person who added you for the address)'}",
        f"Your email: {email}",
        f"Your temporary password: {password}", "",
        "Sign in, then change it under Change password (in Settings).",
        "Keep this password private. Delete this email once you have changed it.", "",
        "Lead Desk shows AI-generated leads. Verify before assigning.",
    ])
    return "You are invited to Lead Desk", text


def process_invites(store, env, http=None, log=print) -> list[str]:
    """Create logins for pending testers and email them; delete the logins
    of removed editors. Returns plain notes (emails masked). Never raises."""
    from . import notify
    http = http or requests
    notes: list[str] = []

    def note(msg):
        msg = sec.scrub(msg, env)
        notes.append(msg)
        try:
            log(f"  testers: {msg}")
        except Exception:
            pass

    try:
        invites = store.pending_invites()
        deletions = store.login_deletions()
    except Exception as e:
        note(f"Could not read the tester list ({type(e).__name__}).")
        return notes
    if not invites and not deletions:
        return notes
    key = (env.get("SUPABASE_SECRET_KEY") or "").strip()
    base = supabase_url(env)
    waiting = ""
    if not key:
        waiting = ("Waiting: the Supabase secret key is not set up. Paste it in Settings > Testers "
                   "(Supabase > Project Settings > API Keys > secret key).")
    elif not base.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        waiting = "Waiting: the Supabase project address is missing (supabaseUrl in config.js)."
    ns = notify.NotifySettings.from_env(env)
    ok_email, why = ns.email_ready()
    if invites and not waiting and not ok_email:
        waiting = f"Waiting: email is not set up, so the tester cannot get their password. {why}."
    if waiting:
        for inv in invites:
            store.invite_waiting(inv["id"], waiting)
        if invites:
            note(f"{len(invites)} tester invite(s) waiting. {waiting}")
        if not key or not base:
            if deletions:
                note(f"{len(deletions)} removed editor login(s) wait for the secret key to be deleted.")
            return notes
        invites = []

    url = f"{base}/auth/v1/admin/users"
    for inv in invites:
        email, who = inv["email"], notify.mask_email(inv["email"])
        password = _secrets.token_urlsafe(18)     # never printed, never stored
        sec.register(password)
        body = {"email": email, "password": password, "email_confirm": True,
                "user_metadata": {"name": inv.get("name") or ""}}
        try:
            r = http.post(url, headers=admin_headers(key), json=body, timeout=ADMIN_TIMEOUT)
        except requests.RequestException as e:
            store.invite_waiting(inv["id"], f"Waiting: Supabase could not be reached ({type(e).__name__}). "
                                            "Tried again next run.")
            note(f"Invite for {who}: Supabase could not be reached.")
            continue
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 422 and (data.get("error_code") == "email_exists" or "already" in r.text):
            user = None
            try:
                user = store.auth_user(email)
            except Exception:
                pass
            if not user or user.get("last_sign_in_at"):
                store.invite_done(inv["id"], "existing", "Already had a login, so no email was sent. "
                                                         "They sign in with their own password.")
                note(f"{who} already had a login: added, no email sent.")
                continue
            # A login nobody has used (for example the first try's answer was
            # lost): give it a new temporary password and send the invite.
            try:
                r2 = http.put(f"{url}/{user['id']}", headers=admin_headers(key), json={"password": password},
                              timeout=ADMIN_TIMEOUT)
            except requests.RequestException as e:
                store.invite_waiting(inv["id"], f"Waiting: Supabase could not be reached ({type(e).__name__}). "
                                                "Tried again next run.")
                continue
            if r2.status_code != 200:
                store.invite_waiting(inv["id"], f"Waiting: Supabase could not set a new password "
                                                f"(HTTP {r2.status_code}).")
                note(f"Invite for {who}: could not reset the unused login (HTTP {r2.status_code}).")
                continue
            data = {"id": user["id"], "reset": True}
            r = r2
        if r.status_code in (401, 403):
            msg = (f"Waiting: Supabase refused the secret key (HTTP {r.status_code}). Paste the secret key "
                   "(sb_secret_...) again in Settings > Testers.")
            for rest in invites[invites.index(inv):]:
                store.invite_waiting(rest["id"], msg)
            note(msg)
            break
        if r.status_code != 200 or not data.get("id"):
            why_ = sec.scrub(data.get("msg") or r.text[:200], env)
            store.invite_waiting(inv["id"], f"Waiting: Supabase could not create the login "
                                            f"(HTTP {r.status_code}: {why_}).")
            note(f"Invite for {who} failed (HTTP {r.status_code}).")
            continue
        subject, text = invite_email(ns.dashboard_url, email, password, inv.get("name") or "")
        try:
            notify.send_email(ns, [email], subject, text)
        except Exception as e:
            # Nobody knows the password now: delete the login so the next
            # run starts again cleanly (a reset login is kept: the next run
            # resets it again).
            if not data.get("reset"):
                try:
                    http.delete(f"{url}/{data['id']}", headers=admin_headers(key), timeout=ADMIN_TIMEOUT)
                except requests.RequestException:
                    pass
            store.invite_waiting(inv["id"], sec.scrub(f"Waiting: the login was made but the email failed ({e}). "
                                                      "Tried again next run.", env))
            note(f"Invite email to {who} failed: {e}")
            continue
        store.invite_done(inv["id"], "sent")
        note(f"Invite sent to {who}.")

    for d in deletions:
        email, who = d["email"], notify.mask_email(d["email"])
        if not d.get("user_id"):
            store.login_deleted(email)            # no login to delete
            continue
        try:
            r = http.delete(f"{url}/{d['user_id']}", headers=admin_headers(key), timeout=ADMIN_TIMEOUT)
        except requests.RequestException as e:
            store.login_deletion_failed(email, f"Supabase could not be reached ({type(e).__name__})")
            note(f"Could not delete the login of {who} yet (Supabase unreachable).")
            continue
        if r.status_code in (200, 204, 404):
            store.login_deleted(email)
            note(f"Login of removed editor {who} deleted.")
        else:
            store.login_deletion_failed(email, f"HTTP {r.status_code}")
            note(f"Could not delete the login of {who} (HTTP {r.status_code}). Tried again next run.")
    return notes


def main(argv=None) -> int:
    """The "Send tester invites" workflow: no inputs, reads the queue. Any
    unexpected error is printed scrubbed, as in the daily run."""
    try:
        return _main()
    except SystemExit:
        raise
    except Exception as e:
        import traceback
        print(sec.scrub(f"The invite step stopped with an error: {type(e).__name__}: {e}"))
        print(sec.scrub("".join(traceback.format_exception(type(e), e, e.__traceback__, limit=3))))
        return 1


def _main() -> int:
    from .run import ScrubbedStore
    from .store import Store
    db = (os.getenv("DATABASE_URL") or "").strip()
    if not db:
        print("DATABASE_URL is not set, so the tester list cannot be read.")
        return 2
    try:
        raw = Store(db)
    except Exception as e:
        print(sec.scrub(f"Could not connect to the database ({type(e).__name__}: {e})"))
        return 2
    store = ScrubbedStore(raw, lambda t: sec.scrub(t))
    settings, keys = store.dashboard_settings()
    env, origin = effective_env(os.environ, settings, keys)
    for n in group_notes(origin):
        print(f"  note: {n}")
    with overlay_env(env):
        notes = process_invites(store, env)
    if not notes:
        print("No tester invites or removals waiting.")
    raw.close()
    return 0      # a waiting invite is shown on the Settings card, with its reason


if __name__ == "__main__":
    sys.exit(main())
