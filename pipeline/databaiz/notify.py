"""Step 7 - NOTIFY: tell editors about new leads after each real run.

Three channels, each optional. A channel with missing settings is skipped
with one plain note. Nothing here can change the run's result: every
failure becomes a note, never a crash.

  Email digest   any SMTP server (Gmail with an App Password works).
                 Settings: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
                 SMTP_FROM, ALERT_EMAIL
  Push           browser and phone notifications (Web Push).
                 Setting: VAPID_PRIVATE_KEY (make one with tools/keys.html)
  Telegram       one message to the newsroom chat.
                 Settings: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

GitHub Actions logs are public for a public repository, so every email
address printed here is masked: grace@nmg.co.ke becomes g***@nmg.co.ke.
"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import smtplib
import ssl
import urllib.parse
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

import requests

SEVERITY_RANK = {"High": 3, "Medium": 2, "Low": 1}
AI_LABEL = "AI-generated. Verify before assigning."
TIMEOUT = 30            # seconds, for every network call here
PUSH_TIMEOUT = 10       # seconds per push request: one slow device never stalls the run
TELEGRAM_MAX = 4096     # Telegram refuses longer messages
# Browsers and phones get their push address from one of these services.
# Anything else in push_subscriptions is skipped (an editor could otherwise
# make the daily run send requests to any address).
PUSH_SERVICES = ("fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com",
                 "push.apple.com", "web.push.apple.com")
PUSH_TTL = 12 * 3600    # a push waits up to 12 hours for a phone that is off
SSL_PORTS = {465}       # these ports use SSL from the start; others use STARTTLS


class NotifyError(Exception):
    """A notification could not be sent. The message is safe to print."""


# ---------------------------------------------------------------- masking
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def mask_email(e: str) -> str:
    """grace@nmg.co.ke -> g***@nmg.co.ke (safe for public logs)."""
    e = (e or "").strip()
    if "@" not in e:
        return "***"
    local, domain = e.rsplit("@", 1)
    return f"{local[:1]}***@{domain}"


def _scrub(text: str, *secrets: str) -> str:
    """Mask every email address and remove any secret from a message
    (the ones passed in, and every secret setting in the environment)."""
    from .secrets import Scrubber
    text = str(text)
    for s in secrets:
        if s and len(s) >= 4:          # a 1-letter test value would mangle every word
            text = text.replace(s, "***")
    text = Scrubber()(text)
    text = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), text)
    return text[:500]


def known_push_service(endpoint: str) -> bool:
    """True if a push address is https on one of the PUSH_SERVICES."""
    try:
        u = urllib.parse.urlsplit(endpoint or "")
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == d or host.endswith("." + d) for d in PUSH_SERVICES)


def normalise_dashboard_url(url: str) -> str:
    """'grace.github.io/lead-desk' -> 'https://grace.github.io/lead-desk/'."""
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url.lstrip("/")
    if not url.endswith("/") and "#" not in url and "?" not in url:
        url += "/"
    return url


# ---------------------------------------------------------------- settings
def _b64url_decode(s: str) -> bytes:
    s = s.strip().replace("+", "-").replace("/", "_").rstrip("=")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64url_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _default_dashboard_url(environ=None) -> str:
    """https://<owner>.github.io/<repo>/ from GITHUB_REPOSITORY (set by GitHub)."""
    repo = ((environ if environ is not None else os.environ).get("GITHUB_REPOSITORY") or "").strip()
    if "/" not in repo:
        return ""
    owner, name = repo.split("/", 1)
    owner = owner.lower()
    if name.lower() == f"{owner}.github.io":
        return f"https://{owner}.github.io/"
    return f"https://{owner}.github.io/{name}/"


@dataclass
class NotifySettings:
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    alert_email: str = ""
    dashboard_url: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""

    @classmethod
    def from_env(cls, environ=None) -> "NotifySettings":
        """From the environment, or from `environ` (a dict, e.g. the
        environment with the dashboard's Settings laid over it)."""
        src = os.environ if environ is None else environ
        env = lambda k: (src.get(k) or "").strip()
        port_text = env("SMTP_PORT") or "587"
        try:
            port = int(port_text)
        except ValueError:
            port = 0                      # email_ready() explains
        user = env("SMTP_USER")
        sender = env("SMTP_FROM") or user
        dash = normalise_dashboard_url(env("DASHBOARD_URL") or _default_dashboard_url(environ))
        # The push services want a real contact address for whoever sends.
        # Never an example address: with none, push says it is not set up.
        subject = ""
        alerts = [a for a in re.split(r"[,;\s]+", env("ALERT_EMAIL")) if "@" in a]
        for cand in [env("CONTACT_EMAIL"), sender, user] + alerts[:1]:
            if "@" in cand and not re.search(r"@example\.(com|org|net)$", cand, re.I):
                subject = "mailto:" + cand
                break
        return cls(smtp_host=env("SMTP_HOST"), smtp_port=port, smtp_user=user,
                   smtp_password=env("SMTP_PASSWORD"), smtp_from=sender,
                   alert_email=env("ALERT_EMAIL"), dashboard_url=dash,
                   vapid_private_key=env("VAPID_PRIVATE_KEY"), vapid_subject=subject,
                   telegram_token=env("TELEGRAM_BOT_TOKEN"), telegram_chat_id=env("TELEGRAM_CHAT_ID"))

    def email_ready(self) -> tuple[bool, str]:
        if not self.smtp_host:
            return False, "Email digest not set up: SMTP_HOST is empty"
        if not self.smtp_port or not 0 < self.smtp_port < 65536:
            return False, "Email digest not set up: SMTP_PORT must be a number, usually 587 (or 465)"
        if not self.smtp_user:
            return False, "Email digest not set up: SMTP_USER is empty"
        if not self.smtp_password:
            return False, "Email digest not set up: the SMTP_PASSWORD secret is empty"
        if "@" not in self.smtp_from:
            return False, "Email digest not set up: SMTP_FROM (or SMTP_USER) must be an email address"
        return True, ""

    def push_ready(self) -> tuple[bool, str]:
        if not self.vapid_private_key:
            return False, "Push notifications not set up: the VAPID_PRIVATE_KEY secret is empty"
        try:
            _vapid_key(self.vapid_private_key)
        except NotifyError as e:
            return False, f"Push notifications not set up: {e}"
        if not self.vapid_subject:
            return False, ("Push notifications not set up: there is no contact address for the push "
                           "services. Set SMTP_FROM, SMTP_USER or ALERT_EMAIL to a real email address")
        return True, ""

    def telegram_ready(self) -> tuple[bool, str]:
        if not self.telegram_token and not self.telegram_chat_id:
            return False, "Telegram not set up: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are empty"
        if not self.telegram_token:
            return False, "Telegram not set up: the TELEGRAM_BOT_TOKEN secret is empty"
        if not self.telegram_chat_id:
            return False, "Telegram not set up: TELEGRAM_CHAT_ID is empty"
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", self.telegram_token):
            return False, ("Telegram not set up: TELEGRAM_BOT_TOKEN does not look like a bot token "
                           "(it should look like 123456789:ABC... from @BotFather)")
        if not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]{5,}", self.telegram_chat_id):
            return False, ("Telegram not set up: TELEGRAM_CHAT_ID should be a number such as "
                           "-1001234567890 (or @channelname)")
        return True, ""


# ---------------------------------------------------------------- email
def _tls_context() -> ssl.SSLContext:
    return ssl.create_default_context()      # checks the server's certificate


def send_email(ns: NotifySettings, to: list[str], subject: str, text: str, html: str | None = None) -> None:
    """Send one email. Port 465 uses SSL from the start; any other port
    (normally 587) uses STARTTLS. Raises NotifyError with a plain reason."""
    to = [t.strip() for t in to if t and t.strip()]
    if not to:
        raise NotifyError("no recipient")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Lead Desk", ns.smtp_from))
    msg["To"] = ", ".join(to)
    msg["Message-ID"] = make_msgid(domain=ns.smtp_from.rsplit("@", 1)[-1] or None)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        if ns.smtp_port in SSL_PORTS:
            server = smtplib.SMTP_SSL(ns.smtp_host, ns.smtp_port, timeout=TIMEOUT, context=_tls_context())
        else:
            server = smtplib.SMTP(ns.smtp_host, ns.smtp_port, timeout=TIMEOUT)
        with server:
            if ns.smtp_port not in SSL_PORTS:
                server.ehlo()
                server.starttls(context=_tls_context())
                server.ehlo()
            if ns.smtp_user and ns.smtp_password:
                server.login(ns.smtp_user, ns.smtp_password)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise NotifyError("the email server refused SMTP_USER / SMTP_PASSWORD. For Gmail, SMTP_PASSWORD "
                          "must be a 16-letter App Password, not your normal password "
                          f"({_scrub(e, ns.smtp_password)})") from None
    except smtplib.SMTPNotSupportedError as e:
        if "STARTTLS" in str(e):
            raise NotifyError(f"the email server does not offer STARTTLS on port {ns.smtp_port}. "
                              f"Try SMTP_PORT 465 ({_scrub(e, ns.smtp_password)})") from None
        raise NotifyError(f"the email server on port {ns.smtp_port} does not accept a password "
                          f"(no SMTP AUTH). Check SMTP_HOST and SMTP_PORT ({_scrub(e, ns.smtp_password)})") from None
    except smtplib.SMTPRecipientsRefused as e:
        raise NotifyError(f"the email server refused the address(es) "
                          f"{', '.join(mask_email(a) for a in e.recipients)}") from None
    except ssl.SSLError as e:
        raise NotifyError(f"secure connection to {ns.smtp_host}:{ns.smtp_port} failed. Gmail uses port 587 "
                          f"(or 465). ({_scrub(e, ns.smtp_password)})") from None
    except (OSError, smtplib.SMTPException) as e:
        raise NotifyError(f"could not send through {ns.smtp_host}:{ns.smtp_port}: "
                          f"{_scrub(e, ns.smtp_password) or type(e).__name__}") from None


# ---------------------------------------------------------------- push
def _vapid_key(private_key: str):
    """The private key as a cryptography object. Expects base64url of the
    raw 32-byte number (the JWK 'd' value that tools/keys.html makes)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        raw = _b64url_decode(private_key)
    except Exception:
        raise NotifyError("VAPID_PRIVATE_KEY is not valid base64url text. Make a new key pair "
                          "with tools/keys.html") from None
    if len(raw) != 32:
        raise NotifyError(f"VAPID_PRIVATE_KEY should be 43 characters (32 bytes); this one is "
                          f"{len(raw)} bytes. Copy the PRIVATE key from tools/keys.html") from None
    try:
        return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    except Exception:
        raise NotifyError("VAPID_PRIVATE_KEY is not a valid P-256 key. Make a new key pair "
                          "with tools/keys.html") from None


def vapid_public_key(private_key: str) -> str:
    """The public key for config.js (vapidPublicKey): base64url of the
    65-byte uncompressed point, starting with byte 0x04."""
    from cryptography.hazmat.primitives import serialization
    pub = _vapid_key(private_key).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url_encode(pub)


def send_push(ns: NotifySettings, sub: dict, payload: dict) -> int:
    """Send one encrypted push message to one browser or phone.
    Returns the push service's HTTP status (201 = accepted, 404/410 = this
    subscription no longer exists). Raises NotifyError on network failure."""
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush
    vapid = Vapid(private_key=_vapid_key(ns.vapid_private_key))
    info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
    try:
        r = webpush(info, data=json.dumps(payload), vapid_private_key=vapid,
                    vapid_claims={"sub": ns.vapid_subject}, timeout=PUSH_TIMEOUT, ttl=PUSH_TTL,
                    headers={"Urgency": "normal"})
        return r.status_code
    except WebPushException as e:
        if e.response is not None and getattr(e.response, "status_code", None):
            return e.response.status_code
        raise NotifyError(f"push failed: {_scrub(e.message)}") from None
    except requests.RequestException as e:
        raise NotifyError(f"could not reach the push service: {type(e).__name__}") from None
    except Exception as e:
        raise NotifyError(f"push failed: {type(e).__name__}: {_scrub(e)}") from None


# ---------------------------------------------------------------- telegram
def telegram_send(ns: NotifySettings, text: str) -> None:
    """Post one message (HTML formatting; callers escape their text)."""
    url = f"https://api.telegram.org/bot{ns.telegram_token}/sendMessage"
    try:
        r = requests.post(url, json={"chat_id": ns.telegram_chat_id, "text": text,
                                     "parse_mode": "HTML", "disable_web_page_preview": True},
                          timeout=TIMEOUT)
    except requests.RequestException as e:
        # The URL holds the token: never print the exception text as it is.
        raise NotifyError(f"could not reach Telegram: {type(e).__name__}") from None
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code != 200 or not data.get("ok"):
        why = _scrub(data.get("description") or r.text[:200], ns.telegram_token)
        hint = {401: " Check TELEGRAM_BOT_TOKEN.",
                400: " Check TELEGRAM_CHAT_ID, and that the bot was added to that chat.",
                403: " The bot is not allowed to post there: add it to the chat (as admin for a channel)."
                }.get(r.status_code, "")
        raise NotifyError(f"Telegram said {r.status_code}: {why}.{hint}")


# ---------------------------------------------------------------- messages
def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def lead_link(ns: NotifySettings, lead_id) -> str:
    base = ns.dashboard_url or ""
    return f"{base.split('#', 1)[0]}#lead-{lead_id}"


def _one_line(s: str, n: int = 240) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def filter_leads(leads: list[dict], min_severity: str) -> list[dict]:
    """Leads at or above the editor's chosen severity."""
    floor = SEVERITY_RANK.get(min_severity or "Low", 1)
    return [l for l in leads if SEVERITY_RANK.get(l.get("severity"), 1) >= floor]


def digest_email(ns: NotifySettings, leads: list[dict]) -> tuple[str, str, str]:
    """(subject, plain text, HTML) for one editor's digest. Every piece of
    lead text is escaped in the HTML: AI output is untrusted."""
    subject = f"Lead Desk: {_plural(len(leads), 'new lead')}"
    high = sum(1 for l in leads if l.get("severity") == "High")
    if high:
        subject += f" ({high} High)"
    lines = [f"{_plural(len(leads), 'new lead')} on Lead Desk.", ""]
    for l in leads:
        lines += [f"[{l.get('severity')}] {l.get('source_short_name') or ''}: {_one_line(l.get('headline'), 200)}",
                  f"  {_one_line(l.get('summary'))}",
                  f"  {lead_link(ns, l['id'])}",
                  f"  {AI_LABEL}", ""]
    lines += [f"Open the dashboard: {ns.dashboard_url}" if ns.dashboard_url else "",
              "You get this because you are an editor on Lead Desk. Change or stop it under "
              "Notifications on the dashboard."]
    text = "\n".join(lines)

    e = lambda s: html.escape(str(s or ""), quote=True)
    # House style ("paper and blue pencil"): table layout and inline styles only,
    # so Gmail, Outlook and Apple Mail all draw it the same. Severity is a word in
    # ink, never a colour: red is kept for legal risk and failures.
    sev_style = {"High": "color:#1B1813;font-weight:bold", "Medium": "color:#1B1813;font-weight:bold",
                 "Low": "color:#62594D;font-weight:normal"}
    items = []
    for l in leads:
        link = e(lead_link(ns, l["id"]))
        items.append(
            '<tr><td style="padding:20px 0 22px;border-bottom:1px solid #DCD2C2">'
            '<div style="font-family:Arial,Helvetica,sans-serif;font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#62594D">'
            f'<span style="font-family:Georgia,\'Times New Roman\',serif;font-size:15px;font-style:italic;letter-spacing:0;text-transform:none;'
            f'{sev_style.get(l.get("severity"), "color:#62594D")}">{e(l.get("severity"))}</span>'
            f'&nbsp;&nbsp;|&nbsp;&nbsp;{e(l.get("source_short_name"))}</div>'
            '<div style="font-family:Georgia,\'Times New Roman\',serif;font-size:21px;line-height:27px;margin:8px 0 8px">'
            f'<a href="{link}" style="color:#1B1813;text-decoration:none">{e(_one_line(l.get("headline"), 200))}</a></div>'
            '<div style="font-family:Georgia,\'Times New Roman\',serif;font-size:16px;line-height:24px;color:#37312A">'
            f'{e(_one_line(l.get("summary")))}</div>'
            '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;font-weight:bold;margin-top:10px">'
            f'<a href="{link}" style="color:#1F3D93;text-decoration:underline">Open the lead</a></div>'
            '<div style="font-family:\'Courier New\',Courier,monospace;font-size:11px;color:#62594D;margin-top:8px;text-transform:uppercase;letter-spacing:.5px">'
            f'{e(AI_LABEL)}</div>'
            '</td></tr>')
    button = (
        '<tr><td style="padding:26px 0 6px"><table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        '<td bgcolor="#1B1813" style="background:#1B1813;border-radius:6px">'
        f'<a href="{e(ns.dashboard_url)}" style="display:inline-block;padding:13px 22px;font-family:Arial,Helvetica,sans-serif;'
        'font-size:15px;font-weight:bold;color:#FBF8F2;text-decoration:none">Open the dashboard</a></td></tr></table></td></tr>'
        if ns.dashboard_url else "")
    body = (
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light">'
        '<title>Lead Desk</title></head>'
        '<body style="margin:0;padding:0;background:#F4EFE6">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#F4EFE6" style="background:#F4EFE6">'
        '<tr><td align="center" style="padding:28px 16px 36px">'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px">'
        '<tr><td style="padding:0 0 12px;border-bottom:2px solid #1B1813">'
        '<div style="font-family:Georgia,\'Times New Roman\',serif;font-size:28px;line-height:32px;color:#1B1813">Lead Desk</div>'
        '<div style="font-family:\'Courier New\',Courier,monospace;font-size:12px;color:#62594D;margin-top:6px;text-transform:uppercase;letter-spacing:1px">'
        f'Morning digest &middot; {e(_plural(len(leads), "new lead"))}</div></td></tr>'
        f'{"".join(items)}'
        + button
        + '<tr><td style="padding:22px 0 0;font-family:Arial,Helvetica,sans-serif;font-size:12px;line-height:18px;color:#62594D">'
          'You get this because you are an editor on Lead Desk. '
          'Change or stop it under Notifications on the dashboard.</td></tr>'
          '</table></td></tr></table></body></html>')
    return subject, text, body


def alert_email(ns: NotifySettings, run_id, run_status: str, down: list[str],
                reason: str = "") -> tuple[str, str, str]:
    if run_status == "failed":
        subject = "Lead Desk: the daily run failed"
        first = f"Run {run_id} failed: {reason or 'no source could be processed.'}"
    else:
        subject = f"Lead Desk: {_plural(len(down), 'source')} down"
        first = f"Run {run_id} finished, but {_plural(len(down), 'source')} could not be read."
    lines = [first, ""]
    if down:
        lines += ["Down: " + ", ".join(sorted(down)), ""]
    lines += ["The other sources were still read and saved. A site that is down usually comes back by "
              "the next run. If it stays down, see 'When a source breaks' in the guide.",
              f"Source health: {ns.dashboard_url}" if ns.dashboard_url else ""]
    text = "\n".join(lines)
    # Same house style as the digest. Red marks the failure (red is for failures only).
    paras = [x for x in lines if x]
    body = (
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Lead Desk</title></head>'
        '<body style="margin:0;padding:0;background:#F4EFE6">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#F4EFE6" style="background:#F4EFE6">'
        '<tr><td align="center" style="padding:28px 16px 36px">'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px">'
        '<tr><td style="padding:0 0 12px;border-bottom:2px solid #1B1813">'
        '<div style="font-family:Georgia,\'Times New Roman\',serif;font-size:28px;line-height:32px;color:#1B1813">Lead Desk</div>'
        '<div style="font-family:\'Courier New\',Courier,monospace;font-size:12px;color:#A3231A;margin-top:6px;text-transform:uppercase;letter-spacing:1px">'
        'Source health alert</div></td></tr>'
        '<tr><td style="padding:20px 0 0">'
        + "".join(
            (f'<p style="margin:0 0 14px;padding:12px 14px;border-left:4px solid #A3231A;background:#FBF8F2;'
             f'font-family:Georgia,\'Times New Roman\',serif;font-size:18px;line-height:26px;color:#1B1813">{html.escape(x)}</p>')
            if i == 0 else
            (f'<p style="margin:0 0 12px;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:22px;color:#37312A">'
             f'{html.escape(x)}</p>')
            for i, x in enumerate(paras))
        + '</td></tr></table></td></tr></table></body></html>')
    return subject, text, body


def push_payload(ns: NotifySettings, leads: list[dict]) -> dict:
    top = leads[0]
    url = lead_link(ns, top["id"])
    return {"title": f"Lead Desk: {_plural(len(leads), 'new lead')}",
            "body": _one_line(top.get("headline"), 140),
            "tag": "lead-desk-digest",
            "url": url,
            "data": {"url": url}}


def telegram_text(ns: NotifySettings, leads: list[dict], limit: int = 10,
                  max_chars: int = TELEGRAM_MAX) -> str:
    """The Telegram message. Whole lead lines are left out (never cut in
    the middle, which could split an HTML tag or &amp;) so the message stays
    under Telegram's limit; the last line then says how many more there are."""
    e = lambda s: html.escape(str(s or ""), quote=True)
    head = [f"<b>Lead Desk: {_plural(len(leads), 'new lead')}</b>", ""]
    tail = ["", f"<i>{e(AI_LABEL)}</i>"]
    lines = []
    for l in leads[:limit]:
        line = f"[{e(l.get('severity'))}] {e(_one_line(l.get('headline'), 200))}"
        if ns.dashboard_url:
            line += f'\n<a href="{e(lead_link(ns, l["id"]))}">Open</a> · {e(l.get("source_short_name"))}'
        lines.append(line)

    def build(k):
        more = len(leads) - k
        extra = [f"…and {more} more on the dashboard."] if more > 0 else []
        return "\n".join(head + lines[:k] + extra + tail)
    k = len(lines)
    while k > 0 and len(build(k)) > max_chars:
        k -= 1
    return build(k)


def _sort(leads: list[dict]) -> list[dict]:
    return sorted(leads, key=lambda l: (-SEVERITY_RANK.get(l.get("severity"), 1), -(l.get("id") or 0)))


# ---------------------------------------------------------------- after a run
def notify_after_run(store, ns, run_id, run_status, down_sources: list[str], log=print,
                     reason: str = "") -> list[str]:
    """Send the digest, pushes, Telegram message and alerts for one run.
    Delivery is tracked per person and channel (lead_deliveries): each
    editor gets every lead from the last 3 days that matches their choices
    and has not yet reached them on that channel, so one person's failed
    send never costs anyone else their leads, and nobody gets a lead twice.
    Each delivery is recorded right after its send succeeds.
    Returns plain notes (already masked). Never raises."""
    notes: list[str] = []

    def note(msg: str) -> None:
        msg = _scrub(msg, ns.smtp_password, ns.telegram_token, ns.vapid_private_key)
        notes.append(msg)
        try:
            log(f"  notify: {msg}")
        except Exception:
            pass

    def record(channel, recipient, count, status, error=None):
        try:
            store.log_notification(run_id, channel, recipient, count, status,
                                   _scrub(error, ns.smtp_password, ns.telegram_token,
                                          ns.vapid_private_key) if error else None)
        except Exception as e:
            note(f"could not write the notifications log: {type(e).__name__}")

    def delivered(channel, recipient, ids, who):
        try:
            store.record_delivery(channel, recipient, sorted(ids))
        except Exception as e:
            note(f"Could not record what reached {who} by {channel} ({type(e).__name__}); "
                 "they may get those leads again.")

    try:
        leads = _sort(store.leads_to_notify())
        people = store.notification_recipients()
        done = set(store.deliveries([l["id"] for l in leads])) if leads else set()
    except Exception as e:
        note(f"Notifications skipped: could not read the database ({type(e).__name__}: {e})")
        return notes

    waiting = []          # anything at all still to send this run?

    def todo(channel, recipient, floor):
        mine = [l for l in filter_leads(leads, floor) if (l["id"], channel, recipient) not in done]
        waiting.extend(mine[:1])
        return mine

    if not leads:
        note("No new leads, so no digest, push or Telegram message.")

    # ---- email digest
    ok_email, why_email = ns.email_ready()
    if leads and not ok_email:
        note(why_email)
    elif leads:
        sent = 0
        for p in people:
            if not p.get("email_digest", True):
                continue
            addr = (p["email"] or "").strip().lower()
            mine = todo("email", addr, p.get("min_severity"))
            if not mine:
                continue
            who = mask_email(addr)
            try:
                subject, text, body = digest_email(ns, mine)
                send_email(ns, [addr], subject, text, body)
            except Exception as e:
                note(f"Email digest to {who} failed: {e}. Those leads go to them in a later run.")
                record("email", who, len(mine), "failed", str(e))
                continue
            sent += 1
            delivered("email", addr, [l["id"] for l in mine], who)
            record("email", who, len(mine), "sent")
        if waiting:
            note(f"Email digest sent to {_plural(sent, 'editor')}.")

    # ---- push: one message per device, delivered to an editor when at
    # least one of their devices accepted it
    ok_push, why_push = ns.push_ready()
    if leads and not ok_push:
        note(why_push)
    elif leads:
        try:
            subs = store.push_targets()
        except Exception as e:
            subs = []
            note(f"Push skipped: could not read subscriptions ({type(e).__name__})")
        by_editor: dict[str, list[dict]] = {}
        for s in subs:
            by_editor.setdefault((s["editor_email"] or "").strip().lower(), []).append(s)
        sent = 0
        for addr, devices in by_editor.items():
            who = mask_email(addr)
            mine = todo("push", addr, devices[0].get("min_severity"))
            if not mine:
                continue
            accepted = False
            for s in devices:
                if not known_push_service(s.get("endpoint")):
                    note(f"Skipped a device of {who}: its push address is not on a known push service.")
                    record("push", who, len(mine), "skipped", "not a known push service")
                    continue
                try:
                    status = send_push(ns, s, push_payload(ns, mine))
                except Exception as e:
                    status, err = None, str(e)
                else:
                    err = f"push service answered {status}"
                try:
                    if status in (200, 201, 202):
                        accepted = True
                        sent += 1
                        store.push_succeeded(s["id"])
                        record("push", who, len(mine), "sent")
                    elif status in (404, 410):
                        store.delete_push_subscription(s["id"])
                        note(f"Removed an expired push subscription for {who} (HTTP {status}).")
                        record("push", who, len(mine), "failed", f"{err}: subscription expired, removed")
                    else:
                        store.push_failed(s["id"])
                        note(f"Push to a device of {who} failed: {err}")
                        record("push", who, len(mine), "failed", err)
                except Exception as e:
                    note(f"Push bookkeeping failed for {who}: {type(e).__name__}")
            if accepted:
                delivered("push", addr, [l["id"] for l in mine], who)
        if subs and waiting:
            note(f"Push sent to {_plural(sent, 'device')}.")

    # ---- Telegram: delivery tracked per chat
    ok_tg, why_tg = ns.telegram_ready()
    if leads and not ok_tg:
        if ns.telegram_token or ns.telegram_chat_id:      # half set up: worth saying
            note(why_tg)
    elif leads:
        chat = ns.telegram_chat_id.strip()
        mine = todo("telegram", chat, "Low")
        if mine:
            try:
                telegram_send(ns, telegram_text(ns, mine))
            except Exception as e:
                note(f"Telegram failed: {e}")
                record("telegram", "newsroom chat", len(mine), "failed", str(e))
            else:
                delivered("telegram", chat, [l["id"] for l in mine], "the newsroom chat")
                record("telegram", "newsroom chat", len(mine), "sent")
                note("Telegram message sent.")

    if leads and not waiting and (ok_email or ok_push or ok_tg):
        note("No new leads: everyone already has every lead from the last 3 days.")

    # ---- alerts: a source is Down, or the run failed
    if run_status == "failed" or down_sources:
        to = []
        if "@" in (ns.alert_email or ""):
            to += [a.strip() for a in re.split(r"[,;\s]+", ns.alert_email) if "@" in a]
        to += [p["email"] for p in people if p.get("source_alerts")]
        to = list(dict.fromkeys(a.lower() for a in to))
        if not to:
            note("Source alert not sent: ALERT_EMAIL is empty and no editor asked for source alerts.")
        elif not ok_email:
            note(f"Source alert not sent. {why_email}")
        else:
            subject, text, body = alert_email(ns, run_id, run_status, list(down_sources or []), reason=reason)
            for a in to:
                try:
                    send_email(ns, [a], subject, text, body)
                    record("email", mask_email(a), 0, "sent")
                except Exception as e:
                    note(f"Source alert to {mask_email(a)} failed: {e}")
                    record("email", mask_email(a), 0, "failed", str(e))
            note(f"Source alert emailed to {_plural(len(to), 'address')}.")
    return notes


def safe_notify_after_run(store, run_id, run_status, down_sources, log=print, reason: str = "") -> list[str]:
    """What run.py calls: reads the settings and never raises."""
    try:
        ns = NotifySettings.from_env()
        return notify_after_run(store, ns, run_id, run_status, down_sources, log=log, reason=reason)
    except Exception as e:          # belt and braces: notifications never break a run
        msg = f"Notifications failed: {type(e).__name__}: {_scrub(e)}"
        try:
            log(f"  notify: {msg}")
        except Exception:
            pass
        return [msg]
