"""Notifications (notify.py): email digest, push, Telegram, alerts.

Unit tests use fakes and need no internet. Two tests talk real protocols on
this computer only: a fake email server (STARTTLS / SSL, with a password)
and a fake push service that decrypts the message with the phone's key,
which proves a real phone could read it.
"""
import base64
import datetime as dt
import http.server
import ipaddress
import json
import os
import socket
import ssl
import threading

import pytest

from databaiz import notify
from databaiz.notify import NotifyError, NotifySettings, mask_email

ENV_KEYS = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "ALERT_EMAIL",
            "DASHBOARD_URL", "VAPID_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
            "CONTACT_EMAIL", "GITHUB_REPOSITORY"]
TG_TOKEN = "123456789:AAH-fake_token_for_tests_only_abcdefghij"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def new_vapid_private() -> str:
    """What tools/keys.html produces: the JWK 'd' value (raw 32 bytes, base64url)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    return b64u(k.private_numbers().private_value.to_bytes(32, "big"))


def new_subscriber():
    """A browser's push keys: (private key object, p256dh, auth)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return k, b64u(pub), b64u(os.urandom(16))


def ns(**kw) -> NotifySettings:
    base = dict(smtp_host="127.0.0.1", smtp_port=587, smtp_user="desk@nmg.example", smtp_password="pw-secret",
                smtp_from="desk@nmg.example", alert_email="", dashboard_url="https://grace.github.io/databaiz/",
                vapid_private_key="", vapid_subject="mailto:desk@nmg.example",
                telegram_token="", telegram_chat_id="")
    base.update(kw)
    return NotifySettings(**base)


def lead(i, sev="High", headline="Headline", summary="Summary"):
    return {"id": i, "severity": sev, "headline": headline, "summary": summary,
            "source_short_name": "ODPP", "source_name": "ODPP", "category": "Courts"}


# ---------------------------------------------------------------- local TLS
def make_cert(tmp_path):
    """A self-signed certificate for 127.0.0.1, trusted only by these tests."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, False, False, False), True)
            .add_extension(ski, False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), False)
            .sign(key, hashes.SHA256()))
    cf, kf = tmp_path / "cert.pem", tmp_path / "key.pem"
    cf.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    kf.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    return str(cf), str(kf)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeSmtp:
    """A real SMTP server on 127.0.0.1 (aiosmtpd) that insists on TLS and a password."""

    def __init__(self, cert, key, implicit_tls=False, user="desk@nmg.example", password="pw-secret"):
        from aiosmtpd.controller import Controller
        from aiosmtpd.smtp import AuthResult
        self.messages = []
        outer = self

        class Handler:
            async def handle_DATA(self, server, session, envelope):
                outer.messages.append({"to": list(envelope.rcpt_tos), "raw": envelope.content,
                                       "tls": session.ssl is not None})
                return "250 OK"

        def auth(server, session, envelope, mechanism, data):
            ok = data.login == user.encode() and data.password == password.encode()
            return AuthResult(success=ok, handled=False)      # handled=False: aiosmtpd answers 535 itself

        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
        self.port = free_port()
        # With SSL from the start aiosmtpd does not count the link as TLS, so it would hide AUTH.
        kw = dict(hostname="127.0.0.1", port=self.port, authenticator=auth, auth_require_tls=not implicit_tls)
        if implicit_tls:
            self.ctl = Controller(Handler(), ssl_context=ctx, **kw)
        else:
            self.ctl = Controller(Handler(), tls_context=ctx, require_starttls=True, **kw)
        self.ctl.start()

    def stop(self):
        self.ctl.stop()

    def parsed(self, i):
        import email
        from email import policy
        return email.message_from_bytes(self.messages[i]["raw"], policy=policy.default)


class FakePushService:
    """An HTTPS push service on 127.0.0.1. It checks the VAPID signature and
    decrypts each message with the subscriber's private key (RFC 8291)."""

    def __init__(self, cert, key, subscribers: dict, statuses: dict | None = None):
        self.received, self.errors = [], []
        outer = self
        statuses = statuses or {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path
                status = statuses.get(path, 201)
                try:
                    if status == 201:
                        outer.received.append(outer.open(path, body, self.headers))
                except Exception as e:          # recorded so the test can show it
                    outer.errors.append(repr(e))
                    status = 400
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.subscribers = subscribers
        self.port = free_port()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), H)
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path):
        return f"https://127.0.0.1:{self.port}{path}"

    def open(self, path, body, headers):
        import http_ece
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        priv, auth = self.subscribers[path]
        # 1. VAPID: "vapid t=<JWT>, k=<public key>"; the JWT must be signed by that key
        authz = headers.get("Authorization") or headers.get("authorization")
        parts = dict(p.strip().split("=", 1) for p in authz[len("vapid "):].split(","))
        token, k = parts["t"], parts["k"]
        h, c, sig = token.split(".")
        pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pad(k))
        raw = pad(sig)
        der = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        pub.verify(der, f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))   # raises if forged
        claims = json.loads(pad(c))
        # 2. decrypt with the phone's private key
        clear = http_ece.decrypt(body, private_key=priv, auth_secret=pad(auth), version="aes128gcm")
        return {"path": path, "k": k, "claims": claims, "payload": json.loads(clear),
                "encoding": headers.get("Content-Encoding"), "ttl": headers.get("TTL")}

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def trust(monkeypatch, cert):
    """Make email and push code trust the test certificate (and only for this test)."""
    monkeypatch.setattr(notify, "_tls_context", lambda: ssl.create_default_context(cafile=cert))
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", cert)


# ======================= masking ===========================================
@pytest.mark.parametrize("raw,masked", [
    ("grace@nmg.co.ke", "g***@nmg.co.ke"),
    ("  Grace.Kerongo@NMG.co.ke ", "G***@NMG.co.ke"),
    ("a@b.org", "a***@b.org"),
    ("", "***"),
    ("not-an-email", "***"),
    (None, "***"),
])
def test_mask_email(raw, masked):
    assert mask_email(raw) == masked


def test_scrub_masks_every_address_and_secret():
    out = notify._scrub("550 <grace@nmg.co.ke> and ed@x.org refused; password pw-secret", "pw-secret")
    assert "grace@" not in out and "g***@nmg.co.ke" in out and "e***@x.org" in out
    assert "pw-secret" not in out


def test_run_log_masks_editor_link_email(monkeypatch):
    from databaiz import run
    logged = []
    store = type("S", (), {"pending_submissions": lambda self: [{"id": 1, "url": "https://x.example/a",
                                                                  "editor_email": "grace@nmg.co.ke"}],
                           "finished_document": lambda self, u: 5, "document_state": lambda self, d: None,
                           "submission_done": lambda self, *a: None})()
    r = run.Runner.__new__(run.Runner)
    r.store, r.log, r.ai_calls, r.max_ai_calls, r.budget_hit = store, logged.append, 0, 5, False
    r.ai_down = None
    r.process = lambda *a, **k: 5
    r.run_manual()
    assert logged and "grace@nmg.co.ke" not in logged[0] and "g***@nmg.co.ke" in logged[0]


# ======================= settings ==========================================
def clear_env(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


def test_nothing_set_gives_plain_reasons(monkeypatch):
    clear_env(monkeypatch)
    s = NotifySettings.from_env()
    assert s.smtp_port == 587
    assert s.email_ready() == (False, "Email digest not set up: SMTP_HOST is empty")
    ok, why = s.push_ready()
    assert not ok and "VAPID_PRIVATE_KEY" in why and "empty" in why
    ok, why = s.telegram_ready()
    assert not ok and "TELEGRAM_BOT_TOKEN" in why


@pytest.mark.parametrize("env,expect", [
    ({"SMTP_HOST": "smtp.gmail.com"}, "SMTP_USER is empty"),
    ({"SMTP_HOST": "smtp.gmail.com", "SMTP_USER": "a@b.org"}, "SMTP_PASSWORD"),
    ({"SMTP_HOST": "smtp.gmail.com", "SMTP_USER": "a@b.org", "SMTP_PASSWORD": "x", "SMTP_PORT": "five"}, "SMTP_PORT"),
    ({"SMTP_HOST": "smtp.gmail.com", "SMTP_USER": "apikey", "SMTP_PASSWORD": "x"}, "SMTP_FROM"),
])
def test_email_readiness_messages(monkeypatch, env, expect):
    clear_env(monkeypatch)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ok, why = NotifySettings.from_env().email_ready()
    assert not ok and expect in why and why.startswith("Email digest not set up")


def test_email_ready_and_defaults(monkeypatch):
    clear_env(monkeypatch)
    for k, v in {"SMTP_HOST": "smtp.gmail.com", "SMTP_USER": "desk@nmg.co.ke", "SMTP_PASSWORD": "abcd efgh",
                 "GITHUB_REPOSITORY": "Hotsecretz/databaiz"}.items():
        monkeypatch.setenv(k, v)
    s = NotifySettings.from_env()
    assert s.email_ready() == (True, "")
    assert s.smtp_from == "desk@nmg.co.ke"                          # SMTP_FROM defaults to SMTP_USER
    assert s.dashboard_url == "https://hotsecretz.github.io/databaiz/"
    assert s.vapid_subject == "mailto:desk@nmg.co.ke"


def test_dashboard_url_override_and_user_site(monkeypatch):
    clear_env(monkeypatch)
    monkeypatch.setenv("GITHUB_REPOSITORY", "grace/grace.github.io")
    assert NotifySettings.from_env().dashboard_url == "https://grace.github.io/"
    monkeypatch.setenv("DASHBOARD_URL", "https://desk.example.org/lead")
    assert NotifySettings.from_env().dashboard_url == "https://desk.example.org/lead/"


def test_vapid_key_format_and_public_key():
    priv = new_vapid_private()
    assert len(priv) == 43
    pub = notify.vapid_public_key(priv)
    raw = base64.urlsafe_b64decode(pub + "=" * (-len(pub) % 4))
    assert len(raw) == 65 and raw[0] == 4
    assert ns(vapid_private_key=priv).push_ready() == (True, "")
    assert notify.vapid_public_key(priv + "=") == pub              # stray padding is fine


@pytest.mark.parametrize("bad", ["hello", "BAD key with spaces!", b64u(b"x" * 65), b64u(b"\x00" * 32)])
def test_bad_vapid_key_is_explained(bad):
    ok, why = ns(vapid_private_key=bad).push_ready()
    assert not ok and why.startswith("Push notifications not set up") and "keys.html" in why


def test_vapid_key_works_with_py_vapid():
    """The same raw key, read by py_vapid itself, gives the same public key."""
    from py_vapid import Vapid
    priv = new_vapid_private()
    v = Vapid.from_string(priv)
    from cryptography.hazmat.primitives import serialization
    pub = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    assert b64u(pub) == notify.vapid_public_key(priv)


@pytest.mark.parametrize("tok,chat,expect", [
    (TG_TOKEN, "", "TELEGRAM_CHAT_ID is empty"),
    ("", "-100123", "TELEGRAM_BOT_TOKEN secret is empty"),
    ("not-a-token", "-100123", "does not look like a bot token"),
    (TG_TOKEN, "my chat", "TELEGRAM_CHAT_ID should be a number"),
])
def test_telegram_readiness_messages(tok, chat, expect):
    ok, why = ns(telegram_token=tok, telegram_chat_id=chat).telegram_ready()
    assert not ok and expect in why


def test_telegram_ready():
    assert ns(telegram_token=TG_TOKEN, telegram_chat_id="-1001234567890").telegram_ready() == (True, "")
    assert ns(telegram_token=TG_TOKEN, telegram_chat_id="@nmg_desk").telegram_ready() == (True, "")


# ======================= content ===========================================
def test_severity_filter():
    leads = [lead(1, "High"), lead(2, "Medium"), lead(3, "Low")]
    assert [l["id"] for l in notify.filter_leads(leads, "High")] == [1]
    assert [l["id"] for l in notify.filter_leads(leads, "Medium")] == [1, 2]
    assert [l["id"] for l in notify.filter_leads(leads, "Low")] == [1, 2, 3]
    assert [l["id"] for l in notify.filter_leads(leads, None)] == [1, 2, 3]


def test_email_body_escapes_ai_text():
    evil = lead(7, headline='<script>alert(1)</script> "Land" & <b>grab</b>',
                summary='<img src=x onerror=alert(2)> KES 2,000,000')
    subject, text, body = notify.digest_email(ns(), [evil])
    assert "<script>" not in body and "<img" not in body and "<b>grab" not in body
    assert "&lt;script&gt;" in body and "&amp;" in body and "&quot;Land&quot;" in body
    assert 'href="https://grace.github.io/databaiz/#lead-7"' in body
    assert notify.AI_LABEL in body and notify.AI_LABEL in text
    assert "https://grace.github.io/databaiz/#lead-7" in text
    assert subject == "Lead Desk: 1 new lead (1 High)"


def test_email_has_no_document_text_beyond_summary():
    l = lead(1); l["quote"] = "SECRET QUOTE"; l["text"] = "FULL DOCUMENT"
    _, text, body = notify.digest_email(ns(), [l])
    assert "SECRET QUOTE" not in text + body and "FULL DOCUMENT" not in text + body


def test_push_payload_shape():
    p = notify.push_payload(ns(), [lead(9, headline="Top"), lead(3)])
    assert p["title"] == "Lead Desk: 2 new leads" and p["body"] == "Top"
    assert p["data"] == {"url": "https://grace.github.io/databaiz/#lead-9"}


# ======================= Telegram ==========================================
class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._d, self.text = status, data, json.dumps(data)

    def json(self):
        return self._d


def test_telegram_request_shape(monkeypatch):
    sent = []
    monkeypatch.setattr(notify.requests, "post",
                        lambda url, json=None, timeout=None: sent.append((url, json, timeout)) or FakeResp(200, {"ok": True}))
    s = ns(telegram_token=TG_TOKEN, telegram_chat_id="-100123")
    notify.telegram_send(s, notify.telegram_text(s, [lead(4, headline="Fees <up> & 'away'")]))
    url, body, timeout = sent[0]
    assert url == f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    assert body["chat_id"] == "-100123" and body["parse_mode"] == "HTML"
    assert body["disable_web_page_preview"] is True and timeout == 30
    assert "Fees &lt;up&gt; &amp; &#x27;away&#x27;" in body["text"]
    assert '<a href="https://grace.github.io/databaiz/#lead-4">' in body["text"]


def test_telegram_errors_never_show_the_token(monkeypatch):
    s = ns(telegram_token=TG_TOKEN, telegram_chat_id="-100123")
    monkeypatch.setattr(notify.requests, "post", lambda *a, **k: FakeResp(401, {"ok": False, "description": "Unauthorized"}))
    with pytest.raises(NotifyError) as e:
        notify.telegram_send(s, "x")
    assert "401" in str(e.value) and "TELEGRAM_BOT_TOKEN" in str(e.value) and TG_TOKEN not in str(e.value)

    def boom(url, **k):
        raise notify.requests.ConnectionError(f"Max retries exceeded with url: {url}")
    monkeypatch.setattr(notify.requests, "post", boom)
    with pytest.raises(NotifyError) as e:
        notify.telegram_send(s, "x")
    assert TG_TOKEN not in str(e.value) and "could not reach Telegram" in str(e.value)


# ======================= notify_after_run with a fake store ================
class FakeStore:
    def __init__(self, leads=(), people=(), subs=()):
        self.leads, self.people, self.subs = list(leads), list(people), list(subs)
        self.log, self.marked, self.deleted, self.ok, self.failed = [], [], [], [], []
        self.delivered = set()                  # (lead_id, channel, recipient), like lead_deliveries

    def deliveries(self, ids):
        return {d for d in self.delivered if d[0] in ids}

    def record_delivery(self, channel, recipient, ids):
        self.delivered |= {(i, channel, recipient) for i in ids}
        self.marked += [i for i in ids if i not in self.marked]      # notified_at: first delivery only

    def leads_to_notify(self):
        return list(self.leads)

    def notification_recipients(self):
        return list(self.people)

    def push_targets(self):
        return list(self.subs)

    def push_succeeded(self, i):
        self.ok.append(i)

    def push_failed(self, i):
        self.failed.append(i)

    def delete_push_subscription(self, i):
        self.deleted.append(i)

    def mark_notified(self, ids):
        self.marked += ids

    def log_notification(self, *row):
        self.log.append(row)


def person(email, **kw):
    return {"email": email, "email_digest": True, "push": True, "min_severity": "Low",
            "source_alerts": False, **kw}


def sub(i, email="grace@nmg.co.ke", sev="Low"):
    return {"id": i, "editor_email": email, "endpoint": f"https://fcm.googleapis.com/fcm/send/{i}", "p256dh": "x",
            "auth": "y", "min_severity": sev}


def test_push_410_deletes_and_500_counts_a_failure(monkeypatch):
    codes = {1: 201, 2: 410, 3: 404, 4: 500}
    monkeypatch.setattr(notify, "send_push", lambda n, s, p: codes[s["id"]])
    st = FakeStore([lead(1)], [], [sub(1), sub(2), sub(3), sub(4)])
    notes = notify.notify_after_run(st, ns(smtp_host="", vapid_private_key=new_vapid_private()), 5, "ok", [],
                                    log=lambda *a: None)
    assert st.ok == [1] and st.deleted == [2, 3] and st.failed == [4]
    assert st.marked == [1]
    assert any("Push sent to 1 device" in n for n in notes)
    assert all("grace@" not in n for n in notes)
    assert [r[1] for r in st.log] == ["push"] * 4 and all(r[2] == "g***@nmg.co.ke" for r in st.log)


def test_push_respects_min_severity(monkeypatch):
    seen = []
    monkeypatch.setattr(notify, "send_push", lambda n, s, p: seen.append((s["id"], p["title"])) or 201)
    st = FakeStore([lead(1, "Low"), lead(2, "Medium")], [], [sub(1, "ann@nmg.co.ke", sev="High"), sub(2, sev="Medium")])
    notify.notify_after_run(st, ns(smtp_host="", vapid_private_key=new_vapid_private()), 1, "ok", [], log=lambda *a: None)
    assert seen == [(2, "Lead Desk: 1 new lead")]
    assert st.marked == [2]                     # the Low lead went nowhere, so it may still go later


def test_email_digest_per_editor_with_filter(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda n, to, subj, text, html=None: sent.append((to, subj)))
    st = FakeStore([lead(1, "High"), lead(2, "Low")],
                   [person("grace@nmg.co.ke"), person("ed@nmg.co.ke", min_severity="High"),
                    person("off@nmg.co.ke", email_digest=False)])
    notes = notify.notify_after_run(st, ns(), 3, "ok", [], log=lambda *a: None)
    assert sent == [(["grace@nmg.co.ke"], "Lead Desk: 2 new leads (1 High)"),
                    (["ed@nmg.co.ke"], "Lead Desk: 1 new lead (1 High)")]
    assert sorted(st.marked) == [1, 2]
    assert ("Email digest sent to 2 editors." in notes)
    assert {r[2] for r in st.log} == {"g***@nmg.co.ke", "e***@nmg.co.ke"}


def test_no_new_leads_no_email(monkeypatch):
    monkeypatch.setattr(notify, "send_email", lambda *a, **k: pytest.fail("no email expected"))
    st = FakeStore([], [person("grace@nmg.co.ke")])
    notes = notify.notify_after_run(st, ns(), 3, "ok", [], log=lambda *a: None)
    assert st.marked == [] and any("No new leads" in n for n in notes)


def test_missing_settings_give_one_note_each():
    st = FakeStore([lead(1)], [person("grace@nmg.co.ke")], [sub(1)])
    notes = notify.notify_after_run(st, ns(smtp_host=""), 1, "ok", [], log=lambda *a: None)
    assert "Email digest not set up: SMTP_HOST is empty" in notes
    assert any(n.startswith("Push notifications not set up") for n in notes)
    assert not any("Telegram" in n for n in notes)          # never started: no nagging
    assert st.marked == []


def test_alerts_go_to_alert_email_and_opted_in_editors(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda n, to, subj, text, html=None: sent.append((to, subj, text)))
    st = FakeStore([], [person("grace@nmg.co.ke", source_alerts=True), person("ed@nmg.co.ke")])
    notify.notify_after_run(st, ns(alert_email="Grace@nmg.co.ke, boss@nmg.co.ke"), 8, "partial",
                            ["hansard_na"], log=lambda *a: None)
    assert [s[0] for s in sent] == [["grace@nmg.co.ke"], ["boss@nmg.co.ke"]]     # no duplicate
    assert sent[0][1] == "Lead Desk: 1 source down" and "hansard_na" in sent[0][2]


def test_failed_run_alert(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda n, to, subj, text, html=None: sent.append(subj))
    notify.notify_after_run(FakeStore(), ns(alert_email="a@b.org"), 9, "failed", [], log=lambda *a: None)
    assert sent == ["Lead Desk: the daily run failed"]


class Explodes:
    def __getattr__(self, name):
        def f(*a, **k):
            raise RuntimeError(f"database gone (grace@nmg.co.ke) in {name}")
        return f


def test_failures_never_raise_out_of_notify_after_run(monkeypatch):
    # the database fails
    notes = notify.notify_after_run(Explodes(), ns(), 1, "ok", [], log=lambda *a: None)
    assert notes and "could not read the database" in notes[0] and "grace@" not in notes[0]

    # every sender fails, the bookkeeping fails, and even the log function fails
    def bad(*a, **k):
        raise RuntimeError("boom pw-secret")
    monkeypatch.setattr(notify, "send_email", bad)
    monkeypatch.setattr(notify, "send_push", bad)
    monkeypatch.setattr(notify, "telegram_send", bad)
    st = FakeStore([lead(1)], [person("grace@nmg.co.ke", source_alerts=True)], [sub(1)])
    st.log_notification = bad
    st.push_failed = bad
    st.record_delivery = bad

    def bad_log(*a):
        raise OSError("stdout closed")
    notes = notify.notify_after_run(st, ns(vapid_private_key=new_vapid_private(), telegram_token=TG_TOKEN,
                                           telegram_chat_id="-1"), 1, "failed", ["x"], log=bad_log)
    assert any("failed" in n for n in notes)
    assert all("pw-secret" not in n for n in notes)


def test_safe_wrapper_survives_broken_settings(monkeypatch):
    def broken():
        raise ValueError("bad env")
    monkeypatch.setattr(NotifySettings, "from_env", classmethod(lambda cls: broken()))
    notes = notify.safe_notify_after_run(FakeStore(), 1, "ok", [], log=lambda *a: None)
    assert notes and notes[0].startswith("Notifications failed")


def test_run_py_notify_errors_do_not_escape(monkeypatch, capsys):
    from databaiz import run
    monkeypatch.setattr(notify, "safe_notify_after_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    run.send_notifications(FakeStore(), 1, "ok", [])          # must not raise
    assert "notifications skipped" in capsys.readouterr().out


# ======================= real protocols on this computer ===================
def test_email_over_starttls_with_password(tmp_path, monkeypatch):
    pytest.importorskip("aiosmtpd")
    cert, key = make_cert(tmp_path)
    trust(monkeypatch, cert)
    srv = FakeSmtp(cert, key)
    try:
        s = ns(smtp_port=srv.port)
        subject, text, body = notify.digest_email(s, [lead(1, headline="<b>x</b>")])
        notify.send_email(s, ["grace@nmg.co.ke"], subject, text, body)
        assert len(srv.messages) == 1 and srv.messages[0]["to"] == ["grace@nmg.co.ke"]
        assert srv.messages[0]["tls"] is True
        m = srv.parsed(0)
        assert m["Subject"] == "Lead Desk: 1 new lead (1 High)"
        assert "desk@nmg.example" in m["From"]
        kinds = [p.get_content_type() for p in m.walk()]
        assert "text/plain" in kinds and "text/html" in kinds
        html_part = next(p for p in m.walk() if p.get_content_type() == "text/html").get_content()
        assert "&lt;b&gt;x&lt;/b&gt;" in html_part

        with pytest.raises(NotifyError) as e:          # wrong password: plain reason, no password shown
            notify.send_email(ns(smtp_port=srv.port, smtp_password="wrong-one"), ["a@b.org"], "s", "t")
        assert "App Password" in str(e.value) and "wrong-one" not in str(e.value)
    finally:
        srv.stop()


def test_email_over_ssl_port(tmp_path, monkeypatch):
    pytest.importorskip("aiosmtpd")
    cert, key = make_cert(tmp_path)
    trust(monkeypatch, cert)
    srv = FakeSmtp(cert, key, implicit_tls=True)
    monkeypatch.setattr(notify, "SSL_PORTS", {465, srv.port})
    try:
        notify.send_email(ns(smtp_port=srv.port), ["grace@nmg.co.ke"], "Hello", "Body")
        assert srv.messages[0]["to"] == ["grace@nmg.co.ke"]
    finally:
        srv.stop()


def test_untrusted_certificate_is_refused(tmp_path):
    pytest.importorskip("aiosmtpd")
    cert, key = make_cert(tmp_path)
    srv = FakeSmtp(cert, key)                  # we do NOT trust this certificate
    try:
        with pytest.raises(NotifyError) as e:
            notify.send_email(ns(smtp_port=srv.port), ["a@b.org"], "s", "t")
        assert "secure connection" in str(e.value) or "could not send" in str(e.value)
        assert srv.messages == []
    finally:
        srv.stop()


def test_unreachable_email_server_is_a_plain_error():
    with pytest.raises(NotifyError, match="could not send through 127.0.0.1"):
        notify.send_email(ns(smtp_port=free_port()), ["a@b.org"], "s", "t")


def test_push_is_really_encrypted_and_signed(tmp_path, monkeypatch):
    pytest.importorskip("http_ece")
    cert, key = make_cert(tmp_path)
    trust(monkeypatch, cert)
    priv_key, p256dh, auth = new_subscriber()
    svc = FakePushService(cert, key, {"/sub/a": (priv_key, auth)}, statuses={"/sub/gone": 410})
    try:
        vapid = new_vapid_private()
        s = ns(vapid_private_key=vapid)
        payload = notify.push_payload(s, [lead(42, headline="Land grab in Kiambu")])
        status = notify.send_push(s, {"endpoint": svc.url("/sub/a"), "p256dh": p256dh, "auth": auth}, payload)
        assert status == 201, svc.errors
        got = svc.received[0]
        assert got["payload"] == payload                             # the phone can read it
        assert got["encoding"] == "aes128gcm"
        assert got["k"] == notify.vapid_public_key(vapid)            # signed with OUR key (config.js shows this one)
        assert got["claims"]["aud"] == f"https://127.0.0.1:{svc.port}"
        assert got["claims"]["sub"] == "mailto:desk@nmg.example"
        assert int(got["ttl"]) == notify.PUSH_TTL
        gone = notify.send_push(s, {"endpoint": svc.url("/sub/gone"), "p256dh": p256dh, "auth": auth}, payload)
        assert gone == 410
    finally:
        svc.stop()


def test_push_network_failure_raises_notify_error(monkeypatch):
    _, p256dh, auth = new_subscriber()
    s = ns(vapid_private_key=new_vapid_private())
    with pytest.raises(NotifyError):
        notify.send_push(s, {"endpoint": f"https://127.0.0.1:{free_port()}/x", "p256dh": p256dh, "auth": auth},
                         {"title": "t"})
