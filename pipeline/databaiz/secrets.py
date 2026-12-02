"""Keeps secrets out of anything printed or stored.

GitHub Actions logs of a public repository are PUBLIC, and run notes and
document errors are readable by every editor. GitHub masks a secret only
when the exact value appears, not a piece of it, and database drivers like
to quote the piece of an address they could not understand (for example
the part of a password after an '@'). So every message that may hold an
error text goes through Scrubber before it is printed or saved.
"""
from __future__ import annotations

import os
import re
import urllib.parse

SECRET_VARS = ("DATABASE_URL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
               "OPENROUTER_API_KEY", "CUSTOM_AI_KEY", "SUPABASE_SECRET_KEY",
               "SMTP_PASSWORD", "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# Characters that break a postgresql:// address when they appear in the password.
BAD_PASSWORD_CHARS = re.compile(r"[%@/#?\s]")


def mask_email(e: str) -> str:
    """grace@nmg.co.ke -> g***@nmg.co.ke (safe for public logs)."""
    e = (e or "").strip()
    if "@" not in e:
        return "***"
    local, domain = e.rsplit("@", 1)
    return f"{local[:1]}***@{domain}"


def database_password(url: str) -> str | None:
    """The password part of a postgresql:// address, read the way a person
    wrote it: everything between the first ':' after the user name and the
    LAST '@'. Works even when the password holds '@', '/', '#', '?' or a
    space, which break the normal URL parser."""
    m = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://([^:@/]*):(.*)@[^@]*$", (url or "").strip(), re.S)
    if m:
        return m.group(2)
    try:
        return urllib.parse.urlsplit((url or "").strip()).password
    except ValueError:
        return None


def password_problem(url: str) -> str | None:
    """A plain reason if the database password has a character that breaks
    the address, else None."""
    pw = database_password(url)
    if pw and BAD_PASSWORD_CHARS.search(pw):
        return "The database password contains a symbol (such as % @ / # ? or a space) that breaks the address."
    return None


def _pieces(value: str, minimum: int = 3) -> set[str]:
    """The value plus every fragment a driver might quote on its own."""
    out = {value}
    for sep in (r"@", r"[@/#?\s:%]"):
        out.update(p for p in re.split(sep, value) if len(p) >= minimum)
    return out


# Values that must be hidden although they are not in the environment: keys
# read from the dashboard's Settings, temporary passwords made for testers.
EXTRA: set[str] = set()


def register(value: str) -> None:
    """Hide this value in everything any Scrubber prints from now on."""
    v = (value or "").strip()
    if len(v) >= 6:
        EXTRA.add(v)


class Scrubber:
    """Removes every secret value (and masks every full email address) in a
    piece of text. Build it from os.environ (or any dict of settings)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        vals: set[str] = set()
        for k in SECRET_VARS:
            raw = env.get(k) or ""
            for v in (raw, raw.strip()):
                if len(v.strip()) >= 6:
                    vals.add(v)
        token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if ":" in token and len(token.split(":", 1)[1]) >= 6:
            vals.add(token.split(":", 1)[1])
        db = (env.get("DATABASE_URL") or "").strip()
        pw = database_password(db) if db else None
        if pw and len(pw) >= 3:
            for v in (pw, urllib.parse.unquote(pw)):
                vals.update(_pieces(v))
            for v in (pw, urllib.parse.unquote(pw)):
                # urlsplit (and some drivers) read the password up to the FIRST '@'
                if "@" in v:
                    vals.add(v.split("@", 1)[0])
        vals.update(EXTRA)
        self.values = sorted((v for v in vals if v.strip()), key=len, reverse=True)

    def __call__(self, text) -> str:
        text = "" if text is None else str(text)
        for v in self.values:
            text = text.replace(v, "[hidden]")
        return EMAIL_RE.sub(lambda m: mask_email(m.group(0)), text)


def scrub(text, env=None) -> str:
    """One-off scrub with the current environment."""
    return Scrubber(env)(text)


def doubled_paste(value: str) -> bool:
    """True when a key was pasted twice (two identical halves), which
    services reject with confusing errors."""
    v = (value or "").strip()
    n = len(v)
    return n >= 16 and n % 2 == 0 and v[: n // 2] == v[n // 2:]


DOUBLED_MESSAGE = "This looks like the key pasted twice. Paste it once."
