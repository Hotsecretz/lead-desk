"""Browser tests for the dashboard (headless Chrome via Playwright).

Demo mode: the page reads demo-data.json.
Live mode: the page runs the REAL supabase-js library; Supabase's servers
are simulated by intercepting network requests, so we can check that
sign-in works and that every button writes the right row.

Needs:  pip install playwright && python -m playwright install chromium
        and a local copy of supabase-js (see SUPABASE_JS below).
"""
import base64
import functools
import http.server
import json
import os
import threading
import time
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent
SUPABASE_JS = Path(os.getenv("SUPABASE_JS", "/tmp/package/dist/umd/supabase.js"))
CDN = "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.119.1/dist/umd/supabase.js"
SB = "https://test-project.supabase.co"


@pytest.fixture(scope="module")
def server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *a: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        exe = "/usr/bin/google-chrome" if Path("/usr/bin/google-chrome").exists() else None
        b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        yield b
        b.close()


def open_page(browser, server, routes=None, warnings=None, path="/index.html", init_script=None, **page_opts):
    page = browser.new_page(**page_opts)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    if warnings is not None:
        page.on("console", lambda m: warnings.append(m.text) if m.type == "warning" else None)
    page.route("**/fonts.googleapis.com/**", lambda r: r.fulfill(status=200, body="", content_type="text/css"))
    page.route("**/fonts.gstatic.com/**", lambda r: r.fulfill(status=200, body=""))
    if SUPABASE_JS.exists():
        page.route(CDN, lambda r: r.fulfill(status=200, body=SUPABASE_JS.read_bytes(), content_type="application/javascript",
                                            headers={"access-control-allow-origin": "*"}))  # jsDelivr sends this too
    for pattern, fn in (routes or {}).items():
        page.route(pattern, fn)
    page.add_init_script("try{sessionStorage.setItem('leaddesk.tourSeen','1')}catch(e){}")
    if init_script:
        page.add_init_script(init_script)
    page.goto(server + path)
    return page, errors


def tick_all(page, n):
    """Tick every box on a card the way an editor would: work through the
    open level, and the next level opens by itself."""
    for _ in range(20):
        box = page.locator(f"#lead{n} .lvl.open input[type=checkbox]:not(:checked)")
        left = page.locator(f"#lead{n} input[type=checkbox]:not(:checked)").count()
        if box.count() == 0:
            break
        h = box.first.element_handle()
        h.click()
        page.wait_for_function("h => !h.isConnected", arg=h)   # wait for the card to redraw
    assert page.locator(f"#lead{n} input[type=checkbox]:not(:checked)").count() == 0


# ======================= demo mode ==========================================
class TestDemo:
    def test_renders_cards_sorted_with_banner(self, browser, server):
        page, errors = open_page(browser, server)
        page.wait_for_selector("#leadList .lead")
        heads = page.locator("#leadList .lead h2").all_inner_texts()
        assert len(heads) == 3 and "214 parcels" in heads[0]          # High first
        assert page.locator("#demoBanner").is_visible()
        assert page.inner_text("#statNew") == "3"
        assert page.inner_text("#statFlags") == "2"    # ODPP figure + Kenya Law no quote
        assert "Off" in page.inner_text("#sourceHealth")
        assert page.locator("#needsEditor .qitem").count() == 3
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_ladder_unlocks_assign_then_docket_flow(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        assert page.locator("#assign1").is_disabled()
        assert page.inner_text("#score1").startswith("2 / 5")        # L1 + L2 automatic; level 3 has 1 of 2 ticks
        tick_all(page, 1)
        assert page.locator("#assign1").is_enabled()
        assert page.inner_text("#score1").startswith("5 / 5")
        page.click("#assign1")
        assert "assigned" in page.inner_text("#chip1").lower()
        page.click("#lead2 .actions .btn >> nth=0")                  # Docket
        page.click("button.tab[data-page=docket]")
        dock = page.inner_text("#dockBody")
        assert "in docket" in dock.lower() and "assigned" in dock.lower()
        page.close()

    def test_ladder_shows_newsroom_boxes_ai_marked_and_settings_links(self, browser, server):
        page, errors = open_page(browser, server)
        page.wait_for_selector("#lead1")
        body = page.inner_text("#lead1")
        assert "Source authority confirmed" in body and "Corroboration" in body and "Legal" in body
        assert page.locator("#lead1 label.ai-box").count() >= 1
        assert all(t.strip().startswith("AI suggests:") for t in page.locator("#lead1 label.ai-box").all_inner_texts())
        assert "LEGAL:" in body
        page.click("button.tab[data-page=settings]")
        page.wait_for_function("document.getElementById('cfgChecklist').value.includes('always')")
        hrefs = page.eval_on_selector_all(".cfg-edit", "els => els.map(e => e.getAttribute('href'))")
        assert [h.rsplit('/', 1)[-1] for h in hrefs] == ["house_rules.md", "severity_rubric.md", "checklist.yaml", "red_flags.md"]
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_untick_on_assigned_lead_is_refused_in_the_page(self, browser, server):
        # Grace-simulation finding, 19 Nov 2026: the demo let an editor untick
        # a box after Assign; the database refuses that, so the page must too.
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        tick_all(page, 1)
        page.click("#assign1")
        h = page.locator("#lead1 input[type=checkbox]:checked").last.element_handle()
        h.evaluate("e => e.click()")          # the level may be folded; click it as the browser would
        page.wait_for_function("() => document.body.innerText.includes('Untick refused')")
        assert page.inner_text("#score1").startswith("5 / 5")
        page.close()

    def test_flag_must_be_resolved_before_assign(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead2")
        assert "Figures not found: KES 480 million" in page.inner_text("#lead2 .fc")
        for lv in page.locator("#lead2 .lvl[data-human] .lvl-h").all():
            lv.click()                                                # open levels 3-5 by hand
        tick_all(page, 2)
        assert page.locator("#assign2").is_disabled()                 # still flagged
        page.click("#lead2 .resolve-btn")
        assert page.locator("#assign2").is_enabled()
        page.close()

    def test_filters_and_keyboard(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.select_option("#fSrc", "ODPP")
        assert page.locator("#leadList .lead:not(.hidden)").count() == 1
        page.select_option("#fSrc", "")
        page.fill("#fSearch", "finance act")
        assert page.locator("#leadList .lead:not(.hidden)").count() == 1
        page.fill("#fSearch", "")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("j")
        page.keyboard.press("h")
        assert "on hold" in page.inner_text("#chip1").lower()
        page.close()

    def test_settings_show_real_config_files(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        page.wait_for_function("document.getElementById('cfgRules').value.includes('Never state or imply guilt')")
        assert "HIGH:" in page.input_value("#cfgRubric")
        assert "github.com/Hotsecretz/lead-desk/edit/main/pipeline/config/house_rules.md" in \
            page.get_attribute(".cfg-edit >> nth=0", "href")
        page.close()

    def test_hostile_content_is_shown_as_text_not_run(self, browser, server):
        demo = json.loads((ROOT / "demo-data.json").read_text())
        demo["leads"][0]["headline"] = '<img src=x onerror="window.__pwned=1">Evil'
        demo["leads"][0]["doc_url"] = "javascript:window.__pwned=2"
        demo["leads"][0]["legal_flags"] = "<script>window.__pwned=3</script>"
        page, _ = open_page(browser, server, {"**/demo-data.json": lambda r: r.fulfill(
            status=200, body=json.dumps(demo), content_type="application/json")})
        page.wait_for_selector("#lead1")
        time.sleep(0.3)
        assert page.evaluate("window.__pwned") is None
        assert "<img src=x" in page.inner_text("#lead1 h2")
        assert page.get_attribute("#lead1 .srcline a", "href") == "#"
        page.close()

    def test_lead_with_no_quote_cannot_be_resolved(self, browser, server):
        # Bug fix: an editor could "resolve" level 2 on a lead with no quote.
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead3")
        assert page.locator("#lead3 .resolve-btn").count() == 0
        assert "no quote" in page.inner_text("#gate3").lower()
        for lv in page.locator("#lead3 .lvl[data-human] .lvl-h").all():
            lv.click()
        tick_all(page, 3)
        assert page.locator("#assign3").is_disabled()
        page.evaluate("resolveFlag(3)")                                # even if called directly
        assert page.locator("#assign3").is_disabled()
        page.close()

    def test_quote_not_found_stays_locked_even_with_old_resolve_tick(self, browser, server):
        # Bug fix: a quote NOT in the document must keep Assign locked.
        demo = json.loads((ROOT / "demo-data.json").read_text())
        demo["leads"][0]["quote_verified"] = False                     # lead 1 has a quote
        demo["checks"].append({"lead_id": 1, "level": 2, "item_index": 0, "checked": True})
        page, _ = open_page(browser, server, {"**/demo-data.json": lambda r: r.fulfill(
            status=200, body=json.dumps(demo), content_type="application/json")})
        page.wait_for_selector("#lead1")
        assert page.locator("#lead1 .resolve-btn").count() == 0
        assert "not found in the document" in page.inner_text("#gate1")
        for lv in page.locator("#lead1 .lvl[data-human] .lvl-h").all():
            lv.click()
        tick_all(page, 1)
        assert page.locator("#assign1").is_disabled()
        assert page.inner_text("#score1").startswith("4 / 5")
        page.close()

    def test_assign_unlocked_toast_fires(self, browser, server):
        # Bug fix: the "Assign unlocked" message never appeared.
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        tick_all(page, 1)
        assert "Assign unlocked" in page.inner_text("#toastMsg")
        page.close()

    def test_resolve_figure_flag_toast(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead2")
        page.click("#lead2 .resolve-btn")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Flag resolved')")
        page.close()

    def test_shortcuts_do_nothing_behind_the_tour(self, browser, server):
        # Bug fix: D/H/X acted on a lead while the guide was open.
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("j")
        page.keyboard.press("?")
        assert page.locator("#tourModal.show").count() == 1
        page.keyboard.press("h")
        page.keyboard.press("d")
        assert page.inner_text("#chip1").strip() == ""
        page.keyboard.press("Escape")
        page.keyboard.press("h")
        assert "on hold" in page.inner_text("#chip1").lower()
        page.close()

    def test_timeline_example_link_opens_demo_card(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=timelines]")
        page.click("#page-timelines a:has-text('Open today') >> nth=1")
        page.wait_for_selector("#lead1.sel")
        page.close()

    def test_link_submissions_show_their_state(self, browser, server):
        # Bug fix: an editor could not see that a link was refused.
        page, errors = open_page(browser, server)
        page.wait_for_selector("#subList .sub-item")
        txt = page.inner_text("#subList")
        assert "Queued" in txt and "Added" in txt and "Refused" in txt and "robots.txt" in txt
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()


# ======================= live mode (real supabase-js) ======================
def iso_ago(**kw):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


def fake_jwt(uid, email):
    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{b64({'alg': 'HS256', 'typ': 'JWT'})}.{b64({'sub': uid, 'email': email, 'role': 'authenticated', 'exp': int(time.time()) + 3600, 'aud': 'authenticated'})}.sig"


PROVIDERS = [
    {"id": "gemini", "label": "Gemini", "key_name": "GEMINI_API_KEY", "key_url": "https://aistudio.google.com/",
     "models": ["gemini-flash-test", "gemini-pro-test"], "free": True, "notes": "Free plan <b>public documents only</b>."},
    {"id": "anthropic", "label": "Claude", "key_name": "ANTHROPIC_API_KEY", "key_url": "https://platform.claude.com/settings/keys",
     "models": ["claude-haiku-5-5", "claude-sonnet-5-5"], "free": False, "notes": "Paid."},
    {"id": "openai", "label": "OpenAI", "key_name": "OPENAI_API_KEY", "key_url": "javascript:alert(1)",
     "models": [], "free": False, "notes": ""},
    {"id": "custom", "label": "Another service", "key_name": "CUSTOM_AI_KEY", "key_url": "",
     "models": [], "free": False, "notes": "OpenAI-compatible."},
]


class AdminBackend:
    """The database functions G1 builds (is_admin, set_secret, editor_list ...),
    simulated in memory so the browser tests can check every call's body."""

    def __init__(self, admin=False, settings=None, secrets=None, status=None, editors=None):
        self.admin = admin
        self.settings = dict(settings or {})
        self.secrets = {s["name"]: s for s in (secrets or [])}
        self.status = list(status or [])
        self.editors = [dict(e) for e in (editors or [
            {"email": "grace@example.org", "name": "Grace", "newsroom": "NMG", "is_admin": True, "added_at": "2026-11-19T08:00:00Z",
             "invite_state": "active", "invite_error": None, "last_sign_in_at": "2026-12-02T07:00:00Z"},
            {"email": "tester@example.org", "name": "Tess <i>Tester</i>", "newsroom": "NMG", "is_admin": False,
             "added_at": "2026-12-01T08:00:00Z", "invite_state": "pending",
             "invite_error": "email is not set up yet: add the SMTP password", "last_sign_in_at": None},
        ])]
        self.rpcs = []           # (name, body) for every write

    def handle(self, req, path):
        name = path.split("?")[0]
        body = json.loads(req.post_data or "{}") if req.method == "POST" else {}
        if name == "/rest/v1/rpc/is_admin":
            return self.admin, 200
        if name == "/rest/v1/app_settings" and req.method == "GET":
            return [{"key": k, "value": v} for k, v in self.settings.items()], 200
        if name == "/rest/v1/push_subscriptions" and req.method == "GET":
            return [], 200
        if not self.admin and name.startswith("/rest/v1/rpc/") and name.rsplit("/", 1)[1] in (
                "set_secret", "clear_secret", "set_setting", "secret_status", "editor_list", "add_editor", "remove_editor", "set_admin"):
            return {"code": "42501", "message": "Only administrators can do this."}, 403
        if name == "/rest/v1/ai_providers":
            return PROVIDERS, 200
        if name == "/rest/v1/connection_status":
            return self.status, 200
        if name == "/rest/v1/rpc/secret_status":
            return [{k: v for k, v in s.items() if k != "value"} for s in self.secrets.values()], 200
        if name == "/rest/v1/rpc/editor_list":
            return self.editors, 200
        rpc = name.rsplit("/", 1)[1] if name.startswith("/rest/v1/rpc/") else None
        if rpc in ("set_secret", "clear_secret", "set_setting", "add_editor", "remove_editor", "set_admin"):
            self.rpcs.append((rpc, body))
        if rpc == "set_secret":
            self.secrets[body["p_name"]] = {"name": body["p_name"], "hint": body["p_value"][-4:], "value": body["p_value"],
                                            "updated_by": "g***@example.org", "updated_at": "2026-12-02T09:00:00Z"}
            return None, 200
        if rpc == "clear_secret":
            self.secrets.pop(body["p_name"], None)
            return None, 200
        if rpc == "set_setting":
            self.settings[body["p_key"]] = body["p_value"]
            return None, 200
        if rpc == "add_editor":
            self.editors.append({"email": body["p_email"], "name": body["p_name"], "newsroom": "NMG", "is_admin": body["p_admin"],
                                 "added_at": "2026-12-02T09:00:00Z", "invite_state": "pending", "invite_error": None,
                                 "last_sign_in_at": None})
            return None, 200
        last_admin = {"code": "P0001", "message": "Lead Desk needs at least one administrator, so this one cannot be removed"}
        if rpc == "remove_editor":
            e = next(x for x in self.editors if x["email"] == body["p_email"])
            if e["is_admin"] and sum(x["is_admin"] for x in self.editors) == 1:
                return last_admin, 400
            self.editors.remove(e)
            return None, 200
        if rpc == "set_admin":
            e = next(x for x in self.editors if x["email"] == body["p_email"])
            if not body["p_admin"] and e["is_admin"] and sum(x["is_admin"] for x in self.editors) == 1:
                return last_admin, 400
            e["is_admin"] = body["p_admin"]
            return None, 200
        return None

    def writes(self, rpc):
        return [b for n, b in self.rpcs if n == rpc]


@pytest.mark.skipif(not SUPABASE_JS.exists(), reason="local supabase-js bundle not found")
class TestLive:
    def make_routes(self, calls, editor=True, method="password", override=None, vapid="", prefs=None, run=None,
                    backend=None, config_body=None):
        backend = backend or AdminBackend()
        demo = json.loads((ROOT / "demo-data.json").read_text())
        token = fake_jwt("11111111-1111-1111-1111-111111111111", "grace@example.org")
        session = {"access_token": token, "token_type": "bearer", "expires_in": 3600,
                   "expires_at": int(time.time()) + 3600, "refresh_token": "r1",
                   "user": {"id": "11111111-1111-1111-1111-111111111111", "email": "grace@example.org",
                            "aud": "authenticated", "role": "authenticated"}}

        def config(route):
            if config_body is not None:
                return route.fulfill(status=200, content_type="application/javascript", body=config_body)
            route.fulfill(status=200, content_type="application/javascript", body=
                f'window.DATABAIZ_CONFIG={{supabaseUrl:"{SB}",supabasePublishableKey:"sb_publishable_TEST",githubRepo:"Hotsecretz/lead-desk",signInMethod:"{method}",vapidPublicKey:"{vapid}"}};')

        def api(route):
            req = route.request
            path = req.url.split(SB, 1)[1]
            calls.append({"method": req.method, "path": path, "headers": req.headers,
                          "body": req.post_data})
            j = lambda data, status=200: route.fulfill(status=status, content_type="application/json", body=json.dumps(data))
            if override:
                hit = override(req, path)
                if hit is not None:
                    data, status = hit
                    return j(data, status)
            if req.method == "OPTIONS":
                return route.fulfill(status=200, headers={"access-control-allow-origin": "*",
                                     "access-control-allow-headers": "*", "access-control-allow-methods": "*"})
            hit = backend.handle(req, path)
            if hit is not None:
                data, status = hit
                return j(data, status)
            if path.startswith("/auth/v1/otp"):
                return j({})
            if path.startswith("/auth/v1/verify"):
                return j(session)
            if path.startswith("/auth/v1/token"):
                body = json.loads(req.post_data or "{}")
                if body.get("password") == "correct horse battery":
                    return j(session)
                return j({"error": "invalid_grant", "error_description": "Invalid login credentials",
                          "code": "invalid_credentials", "msg": "Invalid login credentials"}, 400)
            if path.startswith("/auth/v1/logout"):
                return route.fulfill(status=204)
            if path.startswith("/rest/v1/rpc/is_editor"):
                return j(editor)
            if path.startswith("/rest/v1/lead_feed") and "status=in." in path:
                return j([l for l in demo["leads"] if l.get("status") in ("docket", "hold", "assigned")])
            if path.startswith("/rest/v1/lead_feed"):
                return j(demo["leads"])
            if path.startswith("/rest/v1/manual_submissions") and req.method == "GET":
                return j(demo["submissions"])
            if path.startswith("/rest/v1/sources"):
                return j(demo["sources"])
            if path.startswith("/rest/v1/runs"):
                return j([run] if run else [{"model": "anthropic:claude-sonnet-5-5", "started_at": iso_ago(hours=3),
                                             "finished_at": iso_ago(hours=2.9), "status": "ok"}])
            if path.startswith("/rest/v1/notification_prefs") and req.method == "GET":
                return j(prefs or [])
            if path.startswith("/rest/v1/notification_prefs") and req.method == "POST":
                return route.fulfill(status=201, body="")
            if path.startswith("/rest/v1/push_subscriptions") and req.method == "POST":
                return route.fulfill(status=201, body="")
            if path.startswith("/rest/v1/push_subscriptions") and req.method == "DELETE":
                return route.fulfill(status=204, body="")
            if path.startswith("/rest/v1/latest_checks") and req.method == "GET":
                return j([])
            if req.method == "POST" and path.split("?")[0] in ("/rest/v1/decisions", "/rest/v1/checks", "/rest/v1/manual_submissions"):
                return route.fulfill(status=201, body="")
            return j({"message": "unexpected " + path}, 404)

        return {"**/config.js": config, SB + "/**": api}

    def sign_in(self, browser, server, calls, editor=True, method="password", password="correct horse battery",
                override=None, warnings=None, path="/index.html", init_script=None, page_opts=None, **route_opts):
        page, errors = open_page(browser, server, self.make_routes(calls, editor, method, override, **route_opts), warnings,
                                 path=path, init_script=init_script, **(page_opts or {}))
        page.wait_for_selector("#loginModal.show")
        page.fill("#loginEmail", "Grace@Example.org")
        if method == "password":
            page.fill("#loginCode", password)
            page.click("#loginBtn")
            return page, errors
        page.click("#loginBtn")
        page.wait_for_selector("#loginCode", state="visible")
        page.fill("#loginCode", "123456")
        page.click("#loginBtn")
        return page, errors

    def test_password_sign_in_sends_no_email(self, browser, server):
        calls = []
        page, errors = self.sign_in(browser, server, calls)
        page.wait_for_selector("#leadList .lead")
        tok = next(c for c in calls if c["path"].startswith("/auth/v1/token"))
        assert "grant_type=password" in tok["path"]
        assert json.loads(tok["body"])["email"] == "grace@example.org"
        assert not any(c["path"].startswith("/auth/v1/otp") for c in calls)
        assert page.locator("#pwBtn").is_visible() and page.locator("#signOutBtn").is_visible()
        assert not [e for e in errors if "favicon" not in e and "400" not in e], errors
        page.close()

    def test_wrong_password_is_explained(self, browser, server):
        calls = []
        page, _ = self.sign_in(browser, server, calls, password="wrong")
        page.wait_for_function("document.getElementById('loginMsg').textContent.includes('Invalid login credentials')")
        assert page.locator("#leadList .lead").count() == 0
        page.close()

    def test_sign_in_with_code_then_load(self, browser, server):
        calls = []
        page, errors = self.sign_in(browser, server, calls, method="code")
        page.wait_for_selector("#leadList .lead")
        otp = next(c for c in calls if c["path"].startswith("/auth/v1/otp"))
        body = json.loads(otp["body"])
        assert body["email"] == "grace@example.org" and body.get("create_user") is False
        verify = next(c for c in calls if c["path"].startswith("/auth/v1/verify"))
        assert json.loads(verify["body"])["token"] == "123456"
        feed = next(c for c in calls if c["path"].startswith("/rest/v1/lead_feed"))
        assert "order=created_at.desc" in feed["path"]
        assert feed["headers"]["apikey"] == "sb_publishable_TEST"
        assert feed["headers"]["authorization"].startswith("Bearer ey")    # the user's token, not the key
        assert page.locator("#demoBanner").count() == 0
        assert "claude-sonnet-5-5" in page.inner_text("#pillModel")
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_buttons_write_rows(self, browser, server):
        calls = []
        page, _ = self.sign_in(browser, server, calls)
        page.wait_for_selector("#lead1")
        page.click("#lead1 .actions .btn >> nth=1")                       # Hold
        page.wait_for_function("document.getElementById('chip1').textContent.includes('On hold')")
        h = page.locator("#lead1 .lvl.open input[type=checkbox]:not(:checked)").first.element_handle()
        h.click()
        page.wait_for_function("h => !h.isConnected", arg=h)
        page.click("#lead2 .resolve-btn")
        page.click("#manualAddBtn" if page.locator("#manualAddBtn").count() else ".manual-add")
        page.fill("#addUrl", "https://odpp.go.ke/statement-x/")
        page.click("text=Queue for the next run")
        page.wait_for_timeout(300)
        posts = [(c["path"].split("?")[0], json.loads(c["body"])) for c in calls if c["method"] == "POST" and "/rest/v1/" in c["path"] and "rpc" not in c["path"]]
        assert ("/rest/v1/decisions", {"lead_id": 1, "status": "hold", "note": None}) in posts
        assert ("/rest/v1/checks", {"lead_id": 1, "level": 3, "item_index": 0, "checked": True}) in posts
        assert ("/rest/v1/checks", {"lead_id": 2, "level": 2, "item_index": 0, "checked": True}) in posts
        assert ("/rest/v1/manual_submissions", {"url": "https://odpp.go.ke/statement-x/"}) in posts
        for path, body in posts:
            assert "editor_id" not in body and "editor_email" not in body   # the database fills these in
        page.close()

    def test_older_docket_leads_are_loaded(self, browser, server):
        # Bug fix: only the newest 300 leads loaded, so older docketed leads vanished.
        demo = json.loads((ROOT / "demo-data.json").read_text())
        old = dict(demo["leads"][0], id=99, headline="OLD docketed lead from last year",
                   created_at="2025-11-01T06:00:00+00:00", status="docket")
        dup = dict(demo["leads"][1], status="new")              # also in the newest 300: must not repeat

        def override(req, path):
            if path.startswith("/rest/v1/lead_feed") and "status=in." in path:
                return [old, dup], 200
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        page.wait_for_selector("#lead99")
        assert page.locator("#lead2").count() == 1
        page.click("button.tab[data-page=docket]")
        assert "OLD docketed lead" in page.inner_text("#dockBody")
        q = next(c for c in calls if c["path"].startswith("/rest/v1/lead_feed") and "status=in." in c["path"])
        assert "docket" in q["path"] and "hold" in q["path"] and "assigned" in q["path"]
        chk = next(c for c in calls if c["path"].startswith("/rest/v1/latest_checks"))
        assert "99" in chk["path"]                               # its ticks are loaded too
        page.close()

    def test_failed_resolve_shows_error_not_success(self, browser, server):
        # Bug fix: "Flag resolved" showed even when the save failed.
        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/checks"):
                return {"message": "permission denied for table checks", "code": "42501"}, 403
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        page.wait_for_selector("#lead2")
        page.click("#lead2 .resolve-btn")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Not saved')")
        page.wait_for_timeout(200)
        assert "Flag resolved" not in page.inner_text("#toastMsg")
        assert page.locator("#lead2 .resolve-btn").count() == 1
        page.close()

    def test_failed_undo_shows_error_not_success(self, browser, server):
        # Bug fix: "Undone" showed even when the save failed.
        state = {"fail": False}

        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/decisions") and state["fail"]:
                return {"message": "network trouble", "code": "XX000"}, 500
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        page.wait_for_selector("#lead1")
        page.click("#lead1 .actions .btn >> nth=1")                   # Hold
        page.wait_for_function("document.getElementById('chip1').textContent.includes('On hold')")
        state["fail"] = True
        page.click("#toastUndo")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Not saved')")
        page.wait_for_timeout(200)
        assert "Undone" not in page.inner_text("#toastMsg")
        assert "on hold" in page.inner_text("#chip1").lower()
        page.close()

    def test_database_refusal_of_assign_is_shown(self, browser, server):
        # Bug fix: the database now refuses an incomplete Assign; the page must say why.
        import json as _json
        hc = next(l for l in _json.loads((ROOT / "demo-data.json").read_text())["leads"] if l["id"] == 1)["human_checks"]
        ticks = [{"lead_id": 1, "level": lv, "item_index": i, "checked": True}
                 for lv in (3, 4, 5) for i in range(len(hc[str(lv)]))]
        msg = "Assign refused: this lead has not cleared the fact-check ladder. Still open: level 4 (not every box is ticked)."

        def override(req, path):
            if path.startswith("/rest/v1/latest_checks") and req.method == "GET":
                return ticks, 200
            if req.method == "POST" and path.startswith("/rest/v1/decisions") and '"assigned"' in (req.post_data or ""):
                return {"message": msg, "code": "23514"}, 400
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        page.wait_for_selector("#lead1")
        assert page.locator("#assign1").is_enabled()
        page.click("#assign1")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Assign refused')")
        assert "level 4" in page.inner_text("#toastMsg")
        assert "assigned" not in page.inner_text("#chip1").lower()
        page.close()

    def test_one_client_and_signed_out_session_returns_to_sign_in(self, browser, server):
        # Bug fix: a new client was made on every start; an ended session was ignored.
        calls, warnings = [], []
        page, _ = self.sign_in(browser, server, calls, warnings=warnings)
        page.wait_for_selector("#lead1")
        assert not [w for w in warnings if "Multiple GoTrueClient" in w], warnings
        page.evaluate("db.auth.signOut({ scope: 'local' })")          # as when a session expires
        page.wait_for_selector("#loginModal.show")
        assert "session has ended" in page.inner_text("#loginMsg")
        assert page.locator("#leadList .lead").count() == 0
        page.fill("#loginEmail", "grace@example.org")
        page.fill("#loginCode", "correct horse battery")
        page.click("#loginBtn")
        page.wait_for_selector("#lead1")
        page.close()

    def test_live_submissions_and_timeline_link(self, browser, server):
        # Bug fix: the Timelines example links opened unrelated real leads.
        calls = []
        page, _ = self.sign_in(browser, server, calls)
        page.wait_for_selector("#subList .sub-item")
        assert "Refused" in page.inner_text("#subList")
        sub = next(c for c in calls if c["path"].startswith("/rest/v1/manual_submissions") and c["method"] == "GET")
        assert "error" in sub["path"] and "processed_at" in sub["path"]
        page.click("button.tab[data-page=timelines]")
        page.click("#page-timelines a:has-text('Open today') >> nth=1")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('invented example')")
        assert page.locator("#page-timelines.on").count() == 1
        page.close()

    def test_demo_switch_overrides_live_settings(self, browser, server):
        # ?demo=1 shows the invented examples even when config.js is filled in,
        # and never contacts Supabase.
        calls = []
        page, errors = open_page(browser, server, self.make_routes(calls), path="/index.html?demo=1")
        page.wait_for_selector("#leadList .lead")
        assert page.locator("#demoBanner").is_visible()
        assert "?demo=1" in page.inner_text("#demoBanner")
        assert page.locator("#loginModal.show").count() == 0
        page.click("#lead1 .actions .btn >> nth=1")                   # Hold: nothing may be sent
        page.click("#lead2 .resolve-btn")
        page.wait_for_timeout(300)
        assert calls == [], calls
        assert page.evaluate("db") is None                             # no client was created
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_non_editor_is_told(self, browser, server):
        calls = []
        page, _ = self.sign_in(browser, server, calls, editor=False)
        page.wait_for_function("document.getElementById('loginMsg').textContent.includes('not on the editors list')")
        assert page.locator("#leadList .lead").count() == 0
        assert not any(c["path"].startswith("/rest/v1/lead_feed") for c in calls)
        page.close()


def test_cdn_integrity_hash_matches_pinned_supabase_js():
    """index.html pins supabase-js 2.119.1 with a sha384 hash; a changed file must not run."""
    import hashlib, re
    html = (ROOT / "index.html").read_text()
    m = re.search(r'supabase-js@2\.119\.1/dist/umd/supabase\.js" integrity="sha384-([^"]+)"', html)
    assert m, "integrity attribute missing"
    if SUPABASE_JS.exists():
        digest = base64.b64encode(hashlib.sha384(SUPABASE_JS.read_bytes()).digest()).decode()
        assert digest == m.group(1)


# ======================= notifications, new leads, deep links, CSV (2 Dec 2026) ======
VAPID = base64.urlsafe_b64encode(b"\x04" + bytes(range(1, 65))).rstrip(b"=").decode()   # 65 bytes, starts 0x04
ENDPOINT = "https://push.example.net/send/abc123?x=1&y=2"


def push_stub(permission="default", existing=None, supported=True):
    """Replace the browser's push machinery with a recorder, so the tests can
    check what the page asks for without a real push service."""
    if not supported:
        return "delete window.PushManager;"
    return """(() => {
      const st = window.__push = { subscribed: null, opts: null, unsubscribed: false };
      const mkSub = ep => ({ endpoint: ep,
        toJSON() { return { endpoint: ep, keys: { p256dh: "P256DH-KEY", auth: "AUTH-KEY" } }; },
        unsubscribe: async () => { st.unsubscribed = true; st.unsubCount = (st.unsubCount || 0) + 1; st.subscribed = null;
          if (window.__unsubRecord) await window.__unsubRecord(ep); return true; } });
      if (%(existing)s) st.subscribed = mkSub(%(existing)s);
      const reg = { scope: location.href, pushManager: {
        getSubscription: async () => st.subscribed,
        subscribe: async o => { st.opts = Array.from(new Uint8Array(o.applicationServerKey)); st.count = (st.count || 0) + 1;
          st.userVisibleOnly = o.userVisibleOnly;
          st.subscribed = mkSub(st.count === 1 ? %(endpoint)s : %(endpoint)s + "&n=" + st.count); return st.subscribed; } } };
      Object.defineProperty(navigator, "serviceWorker", { configurable: true,
        value: { register: async () => reg, ready: Promise.resolve(reg), addEventListener() {} } });
      window.PushManager = function () {};
      window.Notification = { permission: %(perm)s,
        requestPermission: async () => { window.Notification.permission = "granted"; return "granted"; } };
    })();""" % {"existing": json.dumps(existing), "endpoint": json.dumps(ENDPOINT), "perm": json.dumps(permission)}


def demo_with(mutate):
    demo = json.loads((ROOT / "demo-data.json").read_text())
    mutate(demo)
    return lambda r: r.fulfill(status=200, body=json.dumps(demo), content_type="application/json")


def read_download(page, selector):
    with page.expect_download() as dl:
        page.click(selector)
    d = dl.value
    return d.suggested_filename, Path(d.path()).read_bytes()


class TestPwaFiles:
    def test_manifest_icons_and_relative_paths(self):
        import re
        import struct
        m = json.loads((ROOT / "manifest.webmanifest").read_text())
        assert m["start_url"] == "./" and m["scope"] == "./" and m["display"] == "standalone"
        sizes = set()
        for icon in m["icons"]:
            assert not icon["src"].startswith(("/", "http")), icon     # GitHub Pages serves from /<repo>/
            png = (ROOT / icon["src"]).read_bytes()
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
            w, h = struct.unpack(">II", png[16:24])
            assert icon["sizes"] == f"{w}x{h}"
            sizes.add(w)
        assert {192, 512} <= sizes
        apple = (ROOT / "icons/apple-touch-icon.png").read_bytes()
        assert struct.unpack(">II", apple[16:24]) == (180, 180)
        html = (ROOT / "index.html").read_text()
        assert 'rel="manifest" href="manifest.webmanifest"' in html
        assert 'rel="apple-touch-icon" href="icons/apple-touch-icon.png"' in html
        for ref in re.findall(r'(?:href|src)="([^"]+)"', html):
            assert not ref.startswith("/"), ref                       # every local path relative
        assert 'register("sw.js", { scope: "./" })' in (ROOT / "app.js").read_text()
        assert 'vapidPublicKey: ""' in (ROOT / "config.js").read_text()

    def test_service_worker_push_and_click(self, browser):
        page = browser.new_page()
        res = page.evaluate("""async src => {
          const shown = [], opened = [], posted = [], L = {};
          let clientsList = [], focused = 0, closed = 0;
          const self = { addEventListener: (t, f) => { L[t] = f; }, skipWaiting() {},
            registration: { scope: "https://hotsecretz.github.io/lead-desk/",
                            showNotification: async (t, o) => { shown.push({ t, o }); } },
            clients: { claim: async () => {}, matchAll: async () => clientsList,
                       openWindow: async u => { opened.push(u); } } };
          new Function("self", src)(self);
          const fire = async (type, ev) => { const ps = []; ev.waitUntil = p => ps.push(p); L[type](ev); await Promise.all(ps); };
          await fire("push", { data: { json: () => ({ title: "Lead Desk: 3 new leads", body: "Top headline",
                               data: { url: "https://hotsecretz.github.io/lead-desk/#lead-42" } }) } });
          await fire("push", { data: { json: () => { throw new Error("not json"); }, text: () => "plain words" } });
          await fire("push", { data: { json: () => ({ title: "x", data: { url: "https://evil.example/#lead-7" } }) } });
          await fire("push", { data: null });
          const note = url => ({ close: () => { closed++; }, data: { url } });
          await fire("notificationclick", { notification: note("https://hotsecretz.github.io/lead-desk/#lead-42") });
          clientsList = [{ url: "https://other.github.io/x/", focus: async () => {}, postMessage() {} },
                         { url: "https://hotsecretz.github.io/lead-desk/index.html",
                           focus: async () => { focused++; }, postMessage: m => posted.push(m) }];
          await fire("notificationclick", { notification: note("https://hotsecretz.github.io/lead-desk/#lead-43") });
          return { types: Object.keys(L).sort(), shown, opened, posted, focused, closed };
        }""", (ROOT / "sw.js").read_text())
        assert res["types"] == ["activate", "install", "notificationclick", "push"]
        assert "fetch" not in res["types"]                                  # never caches: always live data
        first = res["shown"][0]
        assert first["t"] == "Lead Desk: 3 new leads" and first["o"]["body"] == "Top headline"
        assert first["o"]["data"]["url"] == "https://hotsecretz.github.io/lead-desk/#lead-42"
        assert first["o"]["icon"] == "icons/icon-192.png"                   # relative to the repo folder
        assert res["shown"][1]["o"]["body"] == "plain words"
        assert res["shown"][2]["o"]["data"]["url"] == "https://hotsecretz.github.io/lead-desk/#lead-7"   # other sites refused
        assert res["shown"][3]["t"].startswith("Lead Desk")
        assert res["opened"] == ["https://hotsecretz.github.io/lead-desk/#lead-42"]     # no tab open: open one
        assert res["focused"] == 1 and res["posted"] == [{"type": "open-lead", "url": "https://hotsecretz.github.io/lead-desk/#lead-43"}]
        assert res["closed"] == 2
        page.close()

    def test_service_worker_registers_in_the_repo_folder(self, browser, server):
        page, errors = open_page(browser, server)
        page.wait_for_selector("#lead1")
        reg = page.evaluate("navigator.serviceWorker.ready.then(r => ({scope: r.scope, url: r.active.scriptURL}))")
        assert reg["scope"] == server + "/" and reg["url"] == server + "/sw.js"
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()


class TestDemoExtras:
    def test_notifications_card_works_visually_saves_nothing(self, browser, server):
        page, errors = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('Demo mode')")
        assert page.locator("#pushOffBtn").is_disabled()
        page.click("#pushOnBtn")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('look turned on')")
        assert page.locator("#pushOffBtn").is_enabled()
        assert page.get_attribute("#prefEmail", "aria-checked") == "true"
        page.click("#prefEmail")
        assert page.get_attribute("#prefEmail", "aria-checked") == "false"
        assert "nothing was saved" in page.inner_text("#prefMsg")
        page.select_option("#prefSev", "High")
        page.click("#pushOffBtn")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('Nothing is saved')")
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_csv_is_excel_safe(self, browser, server):
        import csv
        import io

        def hostile(d):
            L = d["leads"][0]
            L.update(headline='=HYPERLINK("http://evil.example","click")', summary="+254 700 000 000 called",
                     quote='He said "no"\nthen left', category="-2+3", source_short_name="@SUM(A1:A9)",
                     doc_url="https://example.org/doc?a=1,2")
        page, errors = open_page(browser, server, {"**/demo-data.json": demo_with(hostile)})
        page.wait_for_selector("#lead1")
        name, raw = read_download(page, "#page-digest .csv-btn")
        assert name.startswith("lead-desk-digest-") and name.endswith(".csv")
        assert raw.startswith(b"\xef\xbb\xbf")                            # UTF-8 byte order mark
        text = raw[3:].decode("utf-8")
        assert text.startswith('"Lead ID","Created","Status","Severity","Source"')
        assert '"He said ""no""\nthen left"' in text                      # quotes doubled, newline kept inside
        rows = list(csv.reader(io.StringIO(text)))
        head, body = rows[0], rows[1:]
        assert len(body) == 3 and all(len(r) == len(head) for r in rows)
        row = dict(zip(head, next(r for r in body if r[0] == "1")))
        assert row["Headline"] == "'" + '=HYPERLINK("http://evil.example","click")'
        assert row["Summary"] == "'+254 700 000 000 called"
        assert row["Category"] == "'-2+3" and row["Source"] == "'@SUM(A1:A9)"
        assert row["Source URL"] == "https://example.org/doc?a=1,2"
        assert row["Quote verified"] == "Yes" and row["Status"] == "New" and row["Ladder"].endswith("/ 5")
        for line in text.split("\r\n"):
            if line:
                assert line.startswith('"') and (line.endswith('"') or line.count('"') % 2)   # every field quoted
        lead2 = dict(zip(head, next(r for r in body if r[0] == "2")))
        assert lead2["Figures matched"] == "No" and "480" in lead2["Figures not found"]
        lead3 = dict(zip(head, next(r for r in body if r[0] == "3")))
        assert lead3["Quote verified"] == "No quote"
        # The docket file has only the leads moved out of the digest.
        page.click("#lead2 .actions .btn >> nth=1")                       # Hold
        page.click("button.tab[data-page=docket]")
        name, raw = read_download(page, "#page-docket .csv-btn")
        rows = list(csv.reader(io.StringIO(raw[3:].decode("utf-8"))))
        assert name.startswith("lead-desk-docket-") and [r[0] for r in rows[1:]] == ["2"] and rows[1][2] == "On hold"
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_empty_docket_csv_explains(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=docket]")
        page.click("#page-docket .csv-btn")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('docket is empty')")
        page.close()

    def test_deep_link_opens_the_card(self, browser, server):
        page, errors = open_page(browser, server, path="/index.html#lead-3")
        page.wait_for_selector("#lead3.sel")
        assert page.locator("#tourModal.show").count() == 0
        page.wait_for_function("Math.abs(document.getElementById('lead3').getBoundingClientRect().top) < innerHeight")
        page.evaluate("location.hash = '#lead-2'")                         # a second link in the same tab
        page.wait_for_selector("#lead2.sel")
        page.evaluate("location.hash = '#lead-999'")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Lead 999 was not found')")
        # A tap on a phone alert while the dashboard is open: the service worker posts a message.
        page.evaluate("navigator.serviceWorker.dispatchEvent(new MessageEvent('message', "
                      "{data: {type: 'open-lead', url: location.origin + '/index.html#lead-1'}}))")
        page.wait_for_selector("#lead1.sel")
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_deep_link_shows_a_lead_hidden_by_a_filter(self, browser, server):
        page, _ = open_page(browser, server)
        page.wait_for_selector("#lead1")
        page.select_option("#fSrc", "ODPP")
        hidden = page.evaluate("[...document.querySelectorAll('#leadList .lead.hidden')].map(e => e.id)")[0]
        page.evaluate(f"location.hash = '#lead-{hidden[4:]}'")
        page.wait_for_selector(f"#{hidden}.sel:not(.hidden)")
        page.close()

    def test_new_lead_banner_keeps_the_editors_place(self, browser, server):
        state = {"newer": False}

        def feed(route):
            d = json.loads((ROOT / "demo-data.json").read_text())
            if state["newer"]:
                d["leads"].append(dict(d["leads"][0], id=4, headline="EXAMPLE: brand new lead",
                                       created_at="2026-11-19T07:30:00+00:00", severity="Low"))
            route.fulfill(status=200, body=json.dumps(d), content_type="application/json")
        page, errors = open_page(browser, server, {"**/demo-data.json": feed})
        page.wait_for_selector("#lead1")
        assert page.evaluate("POLL_MS") == 5 * 60 * 1000
        assert page.evaluate("pollNew()") == 0
        assert not page.locator("#newBanner").is_visible() and page.title() == "Lead Desk"
        page.click("#lead1 .actions .btn >> nth=1")                       # Hold: kept after the reload
        page.locator("#lead2 .lvl[data-human] .lvl-h").last.click()        # open level 5 on lead 2
        page.locator("#lead2").click(position={"x": 30, "y": 10})
        page.keyboard.press("j")
        sel_before = page.evaluate("document.querySelector('.lead.sel').id")
        state["newer"] = True
        assert page.evaluate("pollNew()") == 1
        assert page.inner_text("#newBanner").startswith("1 new lead.")
        assert page.title() == "(1) Lead Desk"
        page.click("#newBanner button")
        page.wait_for_selector("#lead4.fresh")
        assert not page.locator("#newBanner").is_visible() and page.title() == "Lead Desk"
        assert "on hold" in page.inner_text("#chip1").lower()
        assert page.evaluate("document.querySelector('.lead.sel').id") == sel_before
        assert page.evaluate("[...document.querySelectorAll('#lead2 .lvl')].at(-1).classList.contains('open')") is True
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_poll_waits_while_the_tab_is_hidden(self, browser, server):
        hits = []

        def feed(route):
            hits.append(1)
            route.fulfill(status=200, body=(ROOT / "demo-data.json").read_bytes(), content_type="application/json")
        page, _ = open_page(browser, server, {"**/demo-data.json": feed})
        page.wait_for_selector("#lead1")
        n = len(hits)
        page.evaluate("Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'})")
        page.evaluate("pollTick()")
        page.wait_for_timeout(300)
        assert len(hits) == n                                              # hidden: no check
        page.evaluate("Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});"
                      "document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(300)
        assert len(hits) == n + 1                                          # visible again: checks at once
        page.close()

    def test_run_warning_in_demo(self, browser, server):
        page, _ = open_page(browser, server)                               # invented demo run: no warning
        page.wait_for_selector("#lead1")
        assert not page.locator("#runWarn").is_visible()
        page.close()

        def late(d):
            d["run"] = {"model": "x", "status": "ok", "started_at": "2026-01-05T03:17:00+00:00",
                        "finished_at": "2026-01-05T03:40:00+00:00"}
        page, _ = open_page(browser, server, {"**/demo-data.json": demo_with(late)})
        page.wait_for_selector("#lead1")
        assert page.locator("#runWarn.warn").is_visible()
        assert "has not happened since 5 Jan 2026" in page.inner_text("#runWarn")
        page.close()


@pytest.mark.skipif(not SUPABASE_JS.exists(), reason="local supabase-js bundle not found")
class TestLiveExtras:
    # The simulated Supabase from TestLive (borrowed, so its tests do not run twice).
    make_routes = TestLive.make_routes
    sign_in = TestLive.sign_in

    def open_settings(self, page):
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")

    def test_prefs_upsert_sends_the_right_body(self, browser, server):
        calls = []
        prefs = [{"email_digest": True, "push": False, "min_severity": "Medium", "source_alerts": False}]
        page, errors = self.sign_in(browser, server, calls, prefs=prefs, vapid=VAPID, init_script=push_stub())
        self.open_settings(page)
        page.wait_for_function("!document.getElementById('prefSrc').disabled")
        assert page.input_value("#prefSev") == "Medium"
        assert page.get_attribute("#prefPush", "aria-checked") == "false"
        page.click("#prefSrc")
        page.wait_for_function("document.getElementById('prefMsg').textContent === 'Saved.'")
        page.select_option("#prefSev", "High")
        page.wait_for_function("() => document.getElementById('prefMsg').textContent === 'Saved.'")
        page.wait_for_timeout(200)
        ups = [c for c in calls if c["method"] == "POST" and c["path"].startswith("/rest/v1/notification_prefs")]
        assert len(ups) == 2
        assert "on_conflict=editor_email" in ups[0]["path"]
        assert "resolution=merge-duplicates" in ups[0]["headers"].get("prefer", "")
        assert json.loads(ups[0]["body"]) == {"email_digest": True, "push": False, "min_severity": "Medium", "source_alerts": True}
        assert json.loads(ups[1]["body"]) == {"email_digest": True, "push": False, "min_severity": "High", "source_alerts": True}
        get = next(c for c in calls if c["method"] == "GET" and c["path"].startswith("/rest/v1/notification_prefs"))
        assert "editor_email" not in get["path"]                           # the database picks the row (RLS)
        assert "switched off below" in page.inner_text("#notifState") or "off for this device" in page.inner_text("#notifState")
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_prefs_save_error_is_shown_and_undone(self, browser, server):
        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/notification_prefs"):
                return {"message": "permission denied for table notification_prefs", "code": "42501"}, 403
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        self.open_settings(page)
        page.wait_for_function("!document.getElementById('prefEmail').disabled")
        page.click("#prefEmail")
        page.wait_for_function("document.getElementById('prefMsg').textContent.includes('permission denied')")
        assert page.get_attribute("#prefEmail", "aria-checked") == "true"   # back as it was
        assert "Not saved" in page.inner_text("#prefMsg")
        page.close()

    def test_prefs_load_error_is_shown(self, browser, server):
        def override(req, path):
            if req.method == "GET" and path.startswith("/rest/v1/notification_prefs"):
                return {"message": 'relation "public.notification_prefs" does not exist', "code": "42P01"}, 404
        calls = []
        page, _ = self.sign_in(browser, server, calls, override=override)
        self.open_settings(page)
        page.wait_for_function("document.getElementById('prefMsg').textContent.includes('does not exist')")
        assert "schema.sql" in page.inner_text("#prefMsg")
        assert page.locator("#prefEmail").is_disabled()
        page.close()

    def test_subscribe_inserts_the_right_row(self, browser, server):
        calls = []
        page, errors = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub())
        self.open_settings(page)
        page.wait_for_function("document.getElementById('notifState').textContent.includes('off for this device')")
        page.click("#pushOnBtn")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('on for this device')")
        post = next(c for c in calls if c["method"] == "POST" and c["path"].startswith("/rest/v1/push_subscriptions"))
        body = json.loads(post["body"])
        assert set(body) == {"endpoint", "p256dh", "auth", "user_agent"}
        assert body["endpoint"] == ENDPOINT and body["p256dh"] == "P256DH-KEY" and body["auth"] == "AUTH-KEY"
        assert body["user_agent"] and "editor_email" not in body
        assert page.evaluate("__push.opts") == [4] + list(range(1, 65))   # the key from config.js, decoded
        assert page.evaluate("__push.userVisibleOnly") is True
        assert page.locator("#pushOffBtn").is_enabled() and page.locator("#pushOnBtn").is_disabled()
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_subscribe_database_error_is_shown_and_device_released(self, browser, server):
        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/push_subscriptions"):
                return {"message": "permission denied for table push_subscriptions", "code": "42501"}, 403
        calls = []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub(), override=override)
        self.open_settings(page)
        page.wait_for_function("!document.getElementById('pushOnBtn').disabled")
        page.click("#pushOnBtn")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('permission denied')")
        assert "Not turned on" in page.inner_text("#notifState")
        assert page.evaluate("__push.unsubscribed") is True
        page.close()

    def test_unsubscribe_deletes_the_row(self, browser, server):
        from urllib.parse import unquote
        calls = []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub("granted", existing=ENDPOINT))
        self.open_settings(page)
        page.wait_for_function("document.getElementById('notifState').textContent.includes('on for this device')")
        page.click("#pushOffBtn")
        page.wait_for_function("document.getElementById('notifState').textContent.includes('off for this device')")
        dels = [c for c in calls if c["method"] == "DELETE"]
        assert len(dels) == 1 and dels[0]["path"].startswith("/rest/v1/push_subscriptions?")
        assert unquote(dels[0]["path"].split("?", 1)[1]) == "endpoint=eq." + ENDPOINT
        assert page.evaluate("__push.unsubscribed") is True
        page.close()

    @pytest.mark.parametrize("case,expect", [
        ("no_key", "Your administrator has not finished notification setup"),
        ("bad_key", "does not look right"),
        ("denied", "blocked for this site"),
        ("unsupported", "This browser cannot show notifications"),
        ("iphone", "Add to Home Screen"),
    ])
    def test_plain_english_states(self, browser, server, case, expect):
        opts = {"vapid": VAPID, "init_script": push_stub()}
        if case == "no_key":
            opts["vapid"] = ""
        elif case == "bad_key":
            opts["vapid"] = "not-a-real-key"
        elif case == "denied":
            opts["init_script"] = push_stub("denied")
        elif case == "unsupported":
            opts["init_script"] = push_stub(supported=False)
        elif case == "iphone":
            opts["init_script"] = None
            opts["page_opts"] = {"user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                                               "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"}
        calls = []
        page, _ = self.sign_in(browser, server, calls, **opts)
        self.open_settings(page)
        page.wait_for_function(f"document.getElementById('notifState').textContent.includes({json.dumps(expect)})")
        assert page.locator("#pushOnBtn").is_disabled()
        if case == "iphone":
            assert "16.4" in page.inner_text("#notifState")
        if case == "denied":
            assert "Allow" in page.inner_text("#notifState") and "reload" in page.inner_text("#notifState")
        if case == "no_key":
            assert page.locator("#prefEmail").is_enabled()                 # email choices still work
        page.close()

    def test_deep_link_fetches_an_older_lead(self, browser, server):
        demo = json.loads((ROOT / "demo-data.json").read_text())
        old = dict(demo["leads"][1], id=77, headline="OLDER lead from an email link", created_at="2026-06-01T06:00:00+00:00")

        def override(req, path):
            if path.startswith("/rest/v1/lead_feed") and "id=eq.77" in path:
                return [old], 200
            if path.startswith("/rest/v1/lead_feed") and "id=eq.555" in path:
                return [], 200
            if path.startswith("/rest/v1/latest_checks") and "lead_id=eq.77" in path:
                return [{"lead_id": 77, "level": 3, "item_index": 0, "checked": True}], 200
        calls = []
        page, errors = self.sign_in(browser, server, calls, override=override, path="/index.html#lead-77")
        page.wait_for_selector("#lead77.sel")
        assert "OLDER lead" in page.inner_text("#lead77 h2")
        assert page.locator("#lead77 input[type=checkbox]:checked").count() == 1
        page.evaluate("location.hash = '#lead-555'")
        page.wait_for_function("document.getElementById('toastMsg').textContent.includes('Lead 555 was not found')")
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_poll_shows_banner_and_reloads(self, browser, server):
        demo = json.loads((ROOT / "demo-data.json").read_text())
        newer = dict(demo["leads"][2], id=50, headline="NEWER lead from the afternoon", created_at="2026-11-19T13:00:00+00:00")
        state = {"newer": False}

        def override(req, path):
            if path.startswith("/rest/v1/lead_feed") and "created_at=gt." in path:
                return ([{"id": 50, "created_at": newer["created_at"]}] if state["newer"] else []), 200
            if path.startswith("/rest/v1/lead_feed") and "status=in." not in path and state["newer"]:
                return demo["leads"] + [newer], 200
        calls = []
        page, errors = self.sign_in(browser, server, calls, override=override)
        page.wait_for_selector("#lead1")
        assert page.evaluate("pollNew()") == 0
        state["newer"] = True
        assert page.evaluate("pollNew()") == 1
        q = [c for c in calls if "created_at=gt." in c["path"]][-1]
        assert "created_at=gt.2026-11-19T06%3A17%3A00" in q["path"] and "select=id%2Ccreated_at" in q["path"]
        assert page.title() == "(1) Lead Desk" and page.locator("#newBanner").is_visible()
        page.click("#newBanner button")
        page.wait_for_selector("#lead50.fresh")
        assert page.title() == "Lead Desk"
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    @pytest.mark.parametrize("run,cls,text", [
        ({"status": "ok", "started_at": iso_ago(hours=40), "finished_at": iso_ago(hours=39)}, "warn", "has not happened since"),
        ({"status": "running", "started_at": iso_ago(hours=31)}, "warn", "has not happened since"),
        ({"status": "failed", "started_at": iso_ago(hours=2), "finished_at": iso_ago(hours=1)}, "fail", "last morning run failed"),
        ({"status": "partial", "started_at": iso_ago(hours=5), "finished_at": iso_ago(hours=4)}, None, None),
    ])
    def test_run_warning(self, browser, server, run, cls, text):
        calls = []
        page, _ = self.sign_in(browser, server, calls, run=dict(run, model="m"))
        page.wait_for_selector("#lead1")
        if cls is None:
            assert not page.locator("#runWarn").is_visible()
        else:
            assert page.locator(f"#runWarn.{cls}").is_visible()
            assert text in page.inner_text("#runWarn") and "Actions tab on GitHub" in page.inner_text("#runWarn")
            assert page.get_attribute("#runWarn a", "href") == "https://github.com/Hotsecretz/lead-desk/actions"
        page.close()


# ======================= Settings > Administration, config.js, sign-out, phone polish (G2, 2 Dec 2026) =====
DESIGN_DIR = ROOT.parent / "logs" / "design"      # screenshots for the design log (outside the repo; skipped on GitHub)
VAPID2 = base64.urlsafe_b64encode(b"\x04" + bytes(range(100, 164))).rstrip(b"=").decode()


def b64url_decode(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def wait_text(page, sel, text):
    page.wait_for_function("([s, t]) => { const e = document.querySelector(s); return !!e && e.textContent.includes(t); }",
                           arg=[sel, text])


@pytest.mark.skipif(not SUPABASE_JS.exists(), reason="local supabase-js bundle not found")
class TestAdmin:
    make_routes = TestLive.make_routes
    sign_in = TestLive.sign_in

    def open_admin(self, browser, server, backend, calls=None, **kw):
        calls = [] if calls is None else calls
        page, errors = self.sign_in(browser, server, calls, backend=backend, **kw)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        if backend.admin:
            page.wait_for_selector("#admAi .ai-row")
        return page, errors, calls

    def test_non_admin_sees_one_line_and_no_admin_calls(self, browser, server):
        backend = AdminBackend(admin=False)
        page, errors, calls = self.open_admin(browser, server, backend)
        wait_text(page, "#adminLead", "Ask an administrator to change these.")
        assert page.inner_text("#adminArea").strip() == ""
        assert page.locator("#adminArea .set-card").count() == 0
        paths = [c["path"] for c in calls]
        assert any(p.startswith("/rest/v1/rpc/is_admin") for p in paths)
        for name in ("secret_status", "editor_list", "ai_providers", "connection_status", "set_secret"):
            assert not any(name in p for p in paths), name
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_admin_sees_cards_everything_escaped(self, browser, server):
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["gemini", "anthropic"]},
                               secrets=[{"name": "GEMINI_API_KEY", "hint": "Wxyz", "updated_by": "g***@example.org",
                                         "updated_at": "2026-12-01T07:00:00Z", "value": "NEVER-SENT"}],
                               status=[{"name": "gemini", "ok": True, "message": "Gemini <b>answered</b>", "checked_at": "2026-12-02T06:20:00Z"}])
        page, errors, _ = self.open_admin(browser, server, backend)
        for card in ("#admAi", "#admEmail", "#admTg", "#admPush", "#admEd"):
            assert page.locator(card).is_visible(), card
        assert page.inner_text("#aiOrder") == "Lead Desk will try Gemini first."
        assert "Claude is in the order but has no key saved here" in page.inner_text("#admAi")
        ai = page.inner_text("#admAi")
        assert "Free plan <b>public documents only</b>." in ai                       # shown as text, not HTML
        assert "Last run: Gemini <b>answered</b>" in ai
        assert "Saved · ends in …Wxyz · by g***@example.org" in ai
        assert page.get_attribute("[data-provider=gemini] a.getkey", "href") == "https://aistudio.google.com/"
        assert page.locator("[data-provider=openai] a.getkey").count() == 0         # javascript: link refused
        assert page.locator("[data-provider=gemini] .cost").inner_text() == "Free"
        assert page.locator("[data-provider=anthropic] .cost").inner_text() == "Paid"
        for inp in page.locator("#adminArea input[id^=key-], #adminArea input[id^=sec-]").all():
            assert inp.get_attribute("type") == "password" and inp.get_attribute("autocomplete") == "off"
        assert page.locator("#admEd i").count() == 0 and "Tess <i>Tester</i>" in page.inner_text("#admEd")
        ed = page.inner_text("#admEd")
        assert "Waiting: email is not set up yet: add the SMTP password" in ed and "Active" in ed
        assert page.locator("#admEd .ed-adm").count() == 1
        assert "NEVER-SENT" not in page.content()
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_save_key_sends_body_empties_field_and_appends_to_order(self, browser, server):
        key = "sk-ant-TEST-SECRET-9876"
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["gemini"]},
                               secrets=[{"name": "GEMINI_API_KEY", "hint": "Wxyz", "updated_by": "g***", "updated_at": "2026-12-01T07:00:00Z"}])
        page, errors, _ = self.open_admin(browser, server, backend)
        console = []
        page.on("console", lambda m: console.append(m.text))
        page.fill("#key-anthropic", "  " + key + "\n")
        page.click("#saveKey-anthropic")
        wait_text(page, "#aiMsg", "Claude key saved.")
        assert backend.writes("set_secret") == [{"p_name": "ANTHROPIC_API_KEY", "p_value": key}]
        assert backend.writes("set_setting") == [{"p_key": "ai.provider_order", "p_value": ["gemini", "anthropic"]}]
        assert "back-up number 2" in page.inner_text("#aiMsg")
        assert page.inner_text("#aiOrder") == "Lead Desk will try Gemini first, then Claude."
        assert page.input_value("#key-anthropic") == ""
        assert key not in page.content() and not any(key in m for m in console)
        assert "ends in …9876" in page.inner_text("[data-provider=anthropic] .key-state")
        # the first provider row is now Claude's neighbour in order: Gemini 1, Claude 2
        assert page.locator(".ai-row[data-provider] .ai-pos").all_inner_texts()[:2] == ["1", "2"]
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_first_key_with_no_order_becomes_first_and_bad_keys_refused(self, browser, server):
        backend = AdminBackend(admin=True)
        page, _, _ = self.open_admin(browser, server, backend)
        assert "No AI is chosen yet" in page.inner_text("#aiOrder")
        page.click("#saveKey-gemini")                                         # empty box
        wait_text(page, "#aiMsg", "Paste it into the box first.")
        page.fill("#key-gemini", "AIza abc")
        page.click("#saveKey-gemini")
        wait_text(page, "#aiMsg", "space or a line break")
        assert page.locator("#aiMsg.fail").count() == 1
        assert backend.writes("set_secret") == []
        page.fill("#key-gemini", "AIzaGOODKEY1234")
        page.press("#key-gemini", "Enter")                                  # Enter saves too
        wait_text(page, "#aiMsg", "Gemini key saved. Gemini is now first in the order.")
        assert backend.writes("set_setting") == [{"p_key": "ai.provider_order", "p_value": ["gemini"]}]
        assert page.inner_text("#aiOrder") == "Lead Desk will try Gemini first."
        page.close()

    def test_save_error_never_echoes_the_key(self, browser, server):
        key = "sk-LEAKY-1234567"

        def override(req, path):
            if path.startswith("/rest/v1/rpc/set_secret"):
                return {"code": "22023", "message": f"value {key} is not allowed"}, 400
        backend = AdminBackend(admin=True)
        page, _, _ = self.open_admin(browser, server, backend, override=override)
        page.fill("#key-gemini", key)
        page.click("#saveKey-gemini")
        wait_text(page, "#aiMsg", "Not saved: value [hidden] is not allowed.")
        assert key not in page.inner_text("#adminArea")
        page.close()

    def test_clear_key_asks_first(self, browser, server):
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["gemini"]},
                               secrets=[{"name": "GEMINI_API_KEY", "hint": "Wxyz", "updated_by": "g***", "updated_at": "2026-12-01T07:00:00Z"}])
        page, _, _ = self.open_admin(browser, server, backend)
        page.click("[data-act=clear-key][data-id=gemini]")
        page.wait_for_selector("#confirmModal.show")
        assert page.inner_text("#confirmTitle") == "Remove the Gemini key?"
        page.click("#confirmNo")
        page.wait_for_timeout(200)
        assert backend.writes("clear_secret") == []
        page.click("[data-act=clear-key][data-id=gemini]")
        page.click("#confirmYes")
        wait_text(page, "#aiMsg", "Gemini key removed.")
        assert backend.writes("clear_secret") == [{"p_name": "GEMINI_API_KEY"}]
        assert page.inner_text("[data-provider=gemini] .key-state") == "No key saved here."
        assert "None of the AI services in the order has a key saved here" in page.inner_text("#aiOrder")
        page.close()

    def test_order_buttons(self, browser, server):
        sec = lambda n: {"name": n, "hint": "abcd", "updated_by": "g***", "updated_at": "2026-12-01T07:00:00Z"}
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["gemini", "anthropic"]},
                               secrets=[sec("GEMINI_API_KEY"), sec("ANTHROPIC_API_KEY")])
        page, _, _ = self.open_admin(browser, server, backend)
        assert page.locator("[data-act=first][data-id=gemini]").is_disabled()
        assert page.locator("[data-act=up][data-id=gemini]").is_disabled()
        assert page.locator("[data-act=down][data-id=anthropic]").is_disabled()
        orders = lambda: [b["p_value"] for b in backend.writes("set_setting") if b["p_key"] == "ai.provider_order"]
        page.click("[data-act=first][data-id=anthropic]")
        wait_text(page, "#aiOrder", "Claude first, then Gemini")
        page.click("[data-act=down][data-id=anthropic]")
        wait_text(page, "#aiOrder", "Gemini first, then Claude")
        page.click("[data-act=up][data-id=anthropic]")
        wait_text(page, "#aiOrder", "Claude first, then Gemini")
        page.click("[data-act=first][data-id=openai]")                      # not in the order yet
        wait_text(page, "#admAi", "OpenAI is in the order but has no key saved here")
        assert orders() == [["anthropic", "gemini"], ["gemini", "anthropic"], ["anthropic", "gemini"], ["openai", "anthropic", "gemini"]]
        assert page.inner_text("#aiOrder") == "Lead Desk will try Claude first, then Gemini."
        assert page.locator(".ai-row[data-provider]").evaluate_all("rs => rs.map(r => r.dataset.provider)")[:3] == ["openai", "anthropic", "gemini"]
        page.close()

    def test_model_choice_and_other_model(self, browser, server):
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["gemini", "anthropic"], "ai.models": {"gemini": "gemini-own-model"}})
        page, _, _ = self.open_admin(browser, server, backend)
        assert page.input_value("#model-anthropic") == "claude-haiku-5-5"               # first in the list = standard
        assert page.input_value("#model-gemini") == "__other"                            # a typed model is kept
        assert page.input_value("#modelOther-gemini") == "gemini-own-model"
        assert page.locator("#modelOther-anthropic").is_hidden()
        page.select_option("#model-anthropic", "claude-sonnet-5-5")
        wait_text(page, "#aiMsg", "Claude will use claude-sonnet-5-5.")
        page.select_option("#model-anthropic", "__other")
        assert page.locator("#modelOther-anthropic").is_visible()
        page.fill("#modelOther-anthropic", "claude opus")
        page.click("#saveModel-anthropic")
        wait_text(page, "#aiMsg", "without spaces")
        page.fill("#modelOther-anthropic", "claude-opus-5-5")
        page.click("#saveModel-anthropic")
        wait_text(page, "#aiMsg", "Claude will use claude-opus-5-5.")
        models = [b["p_value"] for b in backend.writes("set_setting") if b["p_key"] == "ai.models"]
        assert models == [{"gemini": "gemini-own-model", "anthropic": "claude-sonnet-5-5"},
                          {"gemini": "gemini-own-model", "anthropic": "claude-opus-5-5"}]
        assert page.input_value("#model-anthropic") == "__other" and page.input_value("#modelOther-anthropic") == "claude-opus-5-5"
        assert page.locator("#model-openai").count() == 0                               # not in use: key box only
        page.close()

    def test_custom_base_url_and_max_calls(self, browser, server):
        backend = AdminBackend(admin=True, settings={"ai.provider_order": ["custom"], "ai.max_calls_per_run": 20})
        page, _, _ = self.open_admin(browser, server, backend)
        assert page.input_value("#model-custom") == "__other" and page.locator("#modelOther-custom").is_visible()
        page.fill("#aiBaseUrl", "http://ai.example.net/v1")
        page.click("#saveBase")
        wait_text(page, "#aiMsg", "must start with https://")
        page.fill("#aiBaseUrl", "https://ai.example.net/v1")
        page.click("#saveBase")
        wait_text(page, "#aiMsg", "Address saved.")
        assert page.input_value("#aiMaxCalls") == "20"
        page.fill("#aiMaxCalls", "0")
        page.click("#saveMax")
        wait_text(page, "#aiMsg", "whole number from 1 to 100")
        page.fill("#aiMaxCalls", "30")
        page.click("#saveMax")
        wait_text(page, "#aiMsg", "at most 30 AI calls")
        assert backend.writes("set_setting") == [{"p_key": "ai.custom_base_url", "p_value": "https://ai.example.net/v1"},
                                                 {"p_key": "ai.max_calls_per_run", "p_value": 30}]
        page.close()

    def test_email_card_gmail_preset_and_password(self, browser, server):
        backend = AdminBackend(admin=True)
        page, _, _ = self.open_admin(browser, server, backend)
        assert page.get_attribute("#admEmail .howto a", "href") == "https://myaccount.google.com/apppasswords"
        page.click("[data-act=gmail]")
        assert page.input_value("#set-email_smtp_host") == "smtp.gmail.com"
        assert page.input_value("#set-email_smtp_port") == "587"
        assert backend.writes("set_setting") == []                                    # filled, not yet saved
        page.fill("#set-email_smtp_user", "desk@example.org")
        page.fill("#set-email_alert_email", "not an address")
        page.click("[data-act=save-email]")
        wait_text(page, "#emailMsg", "separated by commas")
        page.fill("#set-email_alert_email", "a@example.org, b@example.org")
        page.click("[data-act=save-email]")
        wait_text(page, "#emailMsg", "Saved: mail server, port, sign-in name, who gets the alerts.")
        assert backend.writes("set_setting") == [
            {"p_key": "email.smtp_host", "p_value": "smtp.gmail.com"}, {"p_key": "email.smtp_port", "p_value": 587},
            {"p_key": "email.smtp_user", "p_value": "desk@example.org"},
            {"p_key": "email.alert_email", "p_value": "a@example.org, b@example.org"}]
        page.click("[data-act=save-email]")
        wait_text(page, "#emailMsg", "Nothing changed.")
        page.fill("#sec-SMTP_PASSWORD", "abcd efgh ijkl mnop")                       # Gmail shows app passwords with spaces
        page.click("#saveSec-SMTP_PASSWORD")
        wait_text(page, "#emailMsg", "Email password saved.")
        assert backend.writes("set_secret") == [{"p_name": "SMTP_PASSWORD", "p_value": "abcd efgh ijkl mnop"}]
        assert page.input_value("#sec-SMTP_PASSWORD") == ""
        assert "ends in …mnop" in page.inner_text("#fld-SMTP_PASSWORD")
        page.close()

    def test_telegram_card(self, browser, server):
        backend = AdminBackend(admin=True)
        page, _, _ = self.open_admin(browser, server, backend)
        page.fill("#sec-TELEGRAM_BOT_TOKEN", "123456:ABC-def_ghi")
        page.click("#saveSec-TELEGRAM_BOT_TOKEN")
        wait_text(page, "#tgMsg", "Bot token saved.")
        page.fill("#tgChat", "my group")
        page.click("#saveChat")
        wait_text(page, "#tgMsg", "a number like")
        page.fill("#tgChat", "-1001234567890")
        page.click("#saveChat")
        wait_text(page, "#tgMsg", "Chat id saved.")
        assert backend.writes("set_secret") == [{"p_name": "TELEGRAM_BOT_TOKEN", "p_value": "123456:ABC-def_ghi"}]
        assert backend.writes("set_setting") == [{"p_key": "telegram.chat_id", "p_value": "-1001234567890"}]
        page.close()

    def test_phone_alert_keys_made_in_browser(self, browser, server):
        backend = AdminBackend(admin=True)
        page, errors, _ = self.open_admin(browser, server, backend, vapid="", init_script=push_stub())
        wait_text(page, "#notifState", "has not finished notification setup")
        assert page.inner_text("#admPush button[data-act=vapid]") == "Set up phone alerts"
        page.click("[data-act=vapid]")
        wait_text(page, "#pushAdmMsg", "Phone alerts are set up.")
        assert [n for n, _ in backend.rpcs] == ["set_secret", "set_setting"]          # private first, then public
        priv = backend.writes("set_secret")[0]
        pub = backend.writes("set_setting")[0]
        assert priv["p_name"] == "VAPID_PRIVATE_KEY" and pub["p_key"] == "push.vapid_public_key"
        d, q = priv["p_value"], pub["p_value"]
        for v in (d, q):
            assert "=" not in v and set(v) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        assert len(b64url_decode(d)) == 32
        raw = b64url_decode(q)
        assert len(raw) == 65 and raw[0] == 4
        assert d not in page.content()
        # The two keys are one pair: sign with the private one, check with the public one.
        ok = page.evaluate("""async ([d, q]) => {
          const raw = Uint8Array.from(atob(q.replace(/-/g,'+').replace(/_/g,'/') + '==='.slice((q.length + 3) % 4)), c => c.charCodeAt(0));
          const b = a => btoa(String.fromCharCode(...a)).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,'');
          const jwk = { kty: 'EC', crv: 'P-256', d, x: b(raw.slice(1, 33)), y: b(raw.slice(33)), ext: true };
          const key = await crypto.subtle.importKey('jwk', jwk, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
          const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, new TextEncoder().encode('lead desk'));
          const pubKey = await crypto.subtle.importKey('raw', raw, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
          return crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, pubKey, sig, new TextEncoder().encode('lead desk'));
        }""", [d, q])
        assert ok is True
        # The device card now uses the new key at once.
        wait_text(page, "#notifState", "off for this device")
        page.click("#pushOnBtn")
        wait_text(page, "#notifState", "on for this device")
        assert page.evaluate("__push.opts") == list(raw)
        # Making new keys warns first: every device must turn alerts on again.
        assert "Each person must press Turn on again" in page.inner_text("#admPush")
        page.click("[data-act=vapid]")
        page.wait_for_selector("#confirmModal.show")
        assert "press Turn on again" in page.inner_text("#confirmText")
        page.click("#confirmNo")
        page.wait_for_timeout(200)
        assert len(backend.rpcs) == 2
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    @pytest.mark.parametrize("admin", [True, False])
    def test_device_uses_the_key_from_settings_before_config_js(self, browser, server, admin):
        backend = AdminBackend(admin=admin, settings={"push.vapid_public_key": VAPID})
        page, _, _ = self.open_admin(browser, server, backend, vapid=VAPID2, init_script=push_stub())
        wait_text(page, "#notifState", "off for this device")
        page.click("#pushOnBtn")
        wait_text(page, "#notifState", "on for this device")
        assert page.evaluate("__push.opts") == list(b64url_decode(VAPID))
        page.close()

    def test_testers_add_admin_remove(self, browser, server):
        backend = AdminBackend(admin=True)
        page, errors, _ = self.open_admin(browser, server, backend)
        assert page.content().count("Invites go out at the next morning run, or press") == 1
        page.fill("#edName", "New Person")
        page.fill("#edEmail", "not-an-email")
        page.click("#edAddBtn")
        wait_text(page, "#edMsg", "Type a full email address.")
        page.fill("#edEmail", "New@Example.org")
        page.check("#edAdmin")
        page.click("#edAddBtn")
        wait_text(page, "#edMsg", "New Person added as an administrator.")
        assert backend.writes("add_editor") == [{"p_email": "new@example.org", "p_name": "New Person", "p_admin": True}]
        assert page.locator('.ed-row[data-email="new@example.org"] .ed-adm').count() == 1
        assert "Waiting for the next morning run" in page.inner_text('.ed-row[data-email="new@example.org"]')
        page.click('.ed-row[data-email="tester@example.org"] [data-act=ed-admin]')
        wait_text(page, "#edMsg", "is now an administrator")
        assert backend.writes("set_admin") == [{"p_email": "tester@example.org", "p_admin": True}]
        page.click('.ed-row[data-email="tester@example.org"] [data-act=ed-remove]')
        page.wait_for_selector("#confirmModal.show")
        assert page.inner_text("#confirmTitle") == "Remove Tess <i>Tester</i>?"
        assert "tester@example.org" in page.inner_text("#confirmText")
        page.click("#confirmYes")
        wait_text(page, "#edMsg", "removed.")
        assert backend.writes("remove_editor") == [{"p_email": "tester@example.org"}]
        assert page.locator('.ed-row[data-email="tester@example.org"]').count() == 0
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_last_admin_error_is_shown(self, browser, server):
        backend = AdminBackend(admin=True)
        page, _, _ = self.open_admin(browser, server, backend)
        page.click('.ed-row[data-email="grace@example.org"] [data-act=ed-admin]')
        wait_text(page, "#edMsg", "Not changed: Lead Desk needs at least one administrator")
        assert page.locator("#edMsg.fail").count() == 1
        assert page.locator('.ed-row[data-email="grace@example.org"] .ed-adm').count() == 1
        page.click('.ed-row[data-email="grace@example.org"] [data-act=ed-remove]')
        page.click("#confirmYes")
        wait_text(page, "#edMsg", "Not removed: Lead Desk needs at least one administrator")
        page.close()

    def test_admin_tables_missing_is_explained(self, browser, server):
        def override(req, path):
            if path.startswith("/rest/v1/ai_providers"):
                return {"code": "42P01", "message": 'relation "public.ai_providers" does not exist'}, 404
        backend = AdminBackend(admin=True)
        page, _ = self.sign_in(browser, server, [], backend=backend, override=override)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        wait_text(page, "#adminArea", "did not load")
        assert "schema.sql" in page.inner_text("#adminArea")
        page.close()

    # ---- red-team items
    @pytest.mark.parametrize("broken", ["syntax", "missing"])
    def test_broken_config_js_shows_red_message_not_demo(self, browser, server, broken):
        calls = []
        routes = self.make_routes(calls, config_body='window.DATABAIZ_CONFIG = {\n  supabaseUrl: "https://x.supabase.co"\n  supabasePublishableKey: "sb_publishable_x"\n};')
        if broken == "missing":
            routes["**/config.js"] = lambda r: r.fulfill(status=404, body="Not found")
        page, _ = open_page(browser, server, routes)
        page.wait_for_selector("#cfgBroken")
        assert page.inner_text("#cfgBroken") == "config.js could not be read. Check it for a missing comma or quotation mark."
        bg = page.eval_on_selector("#cfgBroken", "e => getComputedStyle(e).width") 
        assert float(bg[:-2]) >= page.viewport_size["width"] - 1                    # full width
        page.wait_for_timeout(300)
        assert page.locator("#demoBanner").count() == 0 and page.locator("#leadList .lead").count() == 0
        assert not calls                                                             # no database, no demo data
        assert not page.locator("#loginModal.show").count()
        page.close()
        # An explicit ?demo=1 still works.
        page, _ = open_page(browser, server, routes, path="/index.html?demo=1")
        page.wait_for_selector("#lead1")
        assert page.locator("#demoBanner").is_visible() and page.locator("#cfgBroken").count() == 0
        page.close()

    def test_sign_out_releases_this_device_first(self, browser, server):
        from urllib.parse import unquote
        calls, released = [], []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub("granted", existing=ENDPOINT))
        page.wait_for_selector("#lead1")
        page.expose_function("__unsubRecord", lambda ep: released.append(ep))
        page.click("#signOutBtn")
        for _ in range(50):
            if any(c["path"].startswith("/auth/v1/logout") for c in calls):
                break
            page.wait_for_timeout(100)
        paths = [(c["method"], c["path"]) for c in calls]
        dels = [i for i, (m, p) in enumerate(paths) if m == "DELETE" and p.startswith("/rest/v1/push_subscriptions")]
        out = [i for i, (m, p) in enumerate(paths) if p.startswith("/auth/v1/logout")]
        assert dels and out and dels[0] < out[0]                                     # row deleted while still signed in
        assert unquote(paths[dels[0]][1].split("?", 1)[1]) == "endpoint=eq." + ENDPOINT
        assert released == [ENDPOINT]
        page.wait_for_selector("#loginModal.show")
        page.close()

    def test_sign_out_without_alerts_just_signs_out(self, browser, server):
        calls = []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub("granted"))
        page.wait_for_selector("#lead1")
        page.click("#signOutBtn")
        page.wait_for_selector("#loginModal.show")
        assert not [c for c in calls if c["method"] == "DELETE"]
        page.close()

    @pytest.mark.parametrize("case", ["other_editor", "mine", "still_taken"])
    def test_subscribe_23505(self, browser, server, case):
        dup = {"code": "23505", "message": 'duplicate key value violates unique constraint "push_subscriptions_endpoint_key"'}
        state = {"posts": 0}

        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/push_subscriptions"):
                state["posts"] += 1
                if state["posts"] == 1 or case == "still_taken":
                    return dup, 409
            if req.method == "GET" and path.startswith("/rest/v1/push_subscriptions") and case == "mine":
                return [{"endpoint": ENDPOINT}], 200
        calls = []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub(), override=override)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        wait_text(page, "#notifState", "off for this device")
        page.click("#pushOnBtn")
        posts = lambda: [json.loads(c["body"]) for c in calls if c["method"] == "POST" and c["path"].startswith("/rest/v1/push_subscriptions")]
        look = [c for c in calls if c["method"] == "GET" and c["path"].startswith("/rest/v1/push_subscriptions")]
        if case == "still_taken":
            wait_text(page, "#notifState", "still registered to another editor")
            assert page.evaluate("__push.subscribed") is None
        else:
            wait_text(page, "#notifState", "on for this device")
        look = [c for c in calls if c["method"] == "GET" and c["path"].startswith("/rest/v1/push_subscriptions")]
        assert look and "endpoint=eq." in look[0]["path"]
        if case == "mine":
            assert len(posts()) == 1 and page.evaluate("__push.unsubCount") is None
        else:
            assert [p["endpoint"] for p in posts()] == [ENDPOINT, ENDPOINT + "&n=2"]   # a fresh address the second time
        if case == "other_editor":
            assert page.evaluate("__push.unsubCount") == 1
        page.close()

    def test_device_limit_23514_shows_the_database_message(self, browser, server):
        msg = "You can turn notifications on for at most 10 devices. Turn them off on one first."

        def override(req, path):
            if req.method == "POST" and path.startswith("/rest/v1/push_subscriptions"):
                return {"code": "23514", "message": msg}, 400
        calls = []
        page, _ = self.sign_in(browser, server, calls, vapid=VAPID, init_script=push_stub(), override=override)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        wait_text(page, "#notifState", "off for this device")
        page.click("#pushOnBtn")
        wait_text(page, "#notifState", msg)
        assert "Not turned on" in page.inner_text("#notifState")
        assert page.evaluate("__push.unsubscribed") is True
        page.close()


class TestG2Demo:
    def test_demo_admin_cards_usable_and_nothing_sent(self, browser, server):
        page, errors = open_page(browser, server)
        sent = []
        page.on("request", lambda r: sent.append(r.url) if "supabase" in r.url else None)
        page.wait_for_selector("#lead1")
        page.click("button.tab[data-page=settings]")
        page.wait_for_selector("#admAi .ai-row")
        assert page.locator("#adminDemoNote").is_visible()
        assert "Nothing is saved" in page.inner_text("#adminDemoNote")
        page.fill("#key-openai", "demo-key-1234")
        page.click("#saveKey-openai")
        wait_text(page, "#aiMsg", "OpenAI key saved.")
        assert "Demo mode: nothing was saved." in page.inner_text("#aiMsg")
        assert "then OpenAI" in page.inner_text("#aiOrder")
        assert page.input_value("#key-openai") == ""
        page.fill("#edName", "Demo Person")
        page.fill("#edEmail", "demo.person@example.org")
        page.click("#edAddBtn")
        wait_text(page, "#edMsg", "Demo Person added")
        page.click("[data-act=vapid]")
        wait_text(page, "#pushAdmMsg", "Phone alerts are set up.")
        assert "Demo mode: nothing was saved." in page.inner_text("#pushAdmMsg")
        assert not sent
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()

    def test_filter_fold_on_a_phone(self, browser, server):
        page, errors = open_page(browser, server, viewport={"width": 390, "height": 844})
        page.wait_for_selector("#lead1")
        assert page.locator("#filterToggle").is_visible() and page.locator("#filterBox").is_hidden()
        folded = page.eval_on_selector("#leadList .lead", "e => e.getBoundingClientRect().top")
        page.click("#filterToggle")
        assert page.locator("#filterBox").is_visible() and page.get_attribute("#filterToggle", "aria-expanded") == "true"
        opened = page.eval_on_selector("#leadList .lead", "e => e.getBoundingClientRect().top")
        assert opened - folded > 100                                       # folding lifts the first lead
        assert page.locator("#filterCount").is_hidden()
        page.select_option("#fSev", "High")
        assert page.inner_text("#filterCount") == "1" and page.locator("#filterCount").is_visible()
        page.fill("#fSearch", "parcels")
        assert page.inner_text("#filterCount") == "2"
        assert page.get_attribute("#filterToggle", "aria-label") == "Filter: 2 active"
        page.click("#filterToggle")
        assert page.locator("#filterBox").is_hidden() and page.inner_text("#filterCount") == "2"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.close()
        page, _ = open_page(browser, server, viewport={"width": 1280, "height": 800})
        page.wait_for_selector("#lead1")
        assert page.locator("#filterToggle").is_hidden() and page.locator("#fSev").is_visible()
        page.close()

    def test_storage_keys_are_prefixed(self, browser, server):
        import re
        page, _ = open_page(browser, server, init_script="try{sessionStorage.clear();localStorage.clear()}catch(e){}")
        page.wait_for_selector("#tourModal.show")
        keys = page.evaluate("Object.keys(sessionStorage).concat(Object.keys(localStorage))")
        assert "leaddesk.tourSeen" in keys and all(k.startswith("leaddesk.") for k in keys), keys
        page.close()
        src = (ROOT / "app.js").read_text()
        uses = re.findall(r"(?:session|local)Storage\.(?:get|set|remove)Item\(([^,)]*)", src)
        assert uses and all(u.startswith("STORE_PREFIX + ") for u in uses), uses
        assert 'const STORE_PREFIX = "leaddesk.";' in src

    def test_new_names(self):
        cfg = (ROOT / "config.js").read_text()
        assert 'githubRepo: "Hotsecretz/lead-desk"' in cfg and "databaiz" not in cfg.lower().replace("databaiz_config", "")
        assert 'register("sw.js", { scope: "./" })' in (ROOT / "app.js").read_text()

    @pytest.mark.skipif(not DESIGN_DIR.is_dir(), reason="design log folder not present (GitHub checks)")
    @pytest.mark.parametrize("label,scheme", [("desktop", "light"), ("mobile", "dark")])
    def test_screenshots_for_the_design_log(self, browser, server, label, scheme):
        vp, scale = ({"width": 1440, "height": 900}, 1) if label == "desktop" else ({"width": 390, "height": 844}, 2)
        page, errors = open_page(browser, server, viewport=vp, color_scheme=scheme, device_scale_factor=scale)
        page.wait_for_selector("#lead1")
        page.add_style_tag(content=".topbar{position:static!important}")
        page.click("button.tab[data-page=settings]")
        page.wait_for_selector("#admAi .ai-row")
        page.wait_for_timeout(300)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
        page.locator("#adminArea").screenshot(path=str(DESIGN_DIR / f"settings-admin-{label}-{scheme}.png"))
        assert not [e for e in errors if "favicon" not in e], errors
        page.close()
