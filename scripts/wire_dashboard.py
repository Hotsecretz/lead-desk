"""Turns Grace's static prototype (index.html) into the live dashboard.

It keeps her design, styles and wording, and replaces only the parts that
were typed by hand (the three example leads, source-health rows, header
pills, counters, settings lists) with empty containers that app.js fills
from the database. It also swaps her demo <script> for app.js.

Usage:  python scripts/wire_dashboard.py <original index.html> <output index.html>
Each replacement must match exactly once, so if her page changes the script
stops with a clear message instead of producing a broken page.
"""
import re
import sys


def once(html: str, pattern: str, repl: str, label: str, flags=re.S) -> str:
    matches = list(re.finditer(pattern, html, flags))
    if len(matches) != 1:
        sys.exit(f"wire_dashboard: expected 1 match for [{label}], found {len(matches)}")
    m = matches[0]
    return html[:m.start()] + m.expand(repl) + html[m.end():]


def wire(html: str) -> str:
    # 1. header pills -> live values
    html = once(html, r'<span class="pill"><span class="dot"></span> LLM live</span>\s*<span class="pill sans">Run 06:04 · next 14:00</span>',
                '<span class="pill" id="pillModel"><span class="dot"></span> Not connected</span>\n    '
                '<span class="pill sans" id="pillRun">No runs yet</span>\n    '
                '<button class="pill sans" id="pwBtn" style="display:none;cursor:pointer;border:0;color:inherit" onclick="changePassword()">Change password</button>\n    '
                '<button class="pill sans" id="signOutBtn" style="display:none;cursor:pointer;border:0;color:inherit" onclick="signOut()">Sign out</button>',
                "header pills")
    # 2. left rail: source health rows + "needs an editor" items
    html = once(html, r'(<div class="panel-h"><span>Source health</span>)<span[^>]*>8 / 10 active</span></div>.*?(<button class="manual-add")',
                r'\1<span id="activeCount" style="color:#6B7A8C;font-weight:500;text-transform:none;letter-spacing:0">…</span></div>\n'
                r'      <div id="sourceHealth"></div>\n      \2', "source health")
    html = once(html, r'(<div class="panel-h">Needs an editor first</div>).*?(</div>\s*</div>\s*<div class="main">)',
                r'\1\n      <div id="needsEditor"></div>\n    \2', "needs an editor")
    # 3. heading date and counters
    html = once(html, r'<span class="sans">Wednesday 6 August · sorted by severity, then time</span>',
                '<span class="sans" id="digestDate">Loading…</span>', "digest date")
    html = once(html, r'<div class="stat"><div class="n">11</div><div class="l">From official records</div></div>\s*'
                      r'<div class="stat hot"><div class="n">2</div><div class="l">Legal-risk flags</div></div>',
                '<div class="stat"><div class="n" id="statDocs">0</div><div class="l">From official records</div></div>\n'
                '      <div class="stat hot"><div class="n" id="statFlags">0</div><div class="l">Auto-check flags</div></div>',
                "stats")
    html = once(html, r'<div class="n" id="statNew">3</div>', '<div class="n" id="statNew">0</div>', "statNew")
    html = once(html, r'<div class="n" id="statAwait">3</div>', '<div class="n" id="statAwait">0</div>', "statAwait")
    html = once(html, r'<select id="fSev" onchange="applyFilters\(\)"><option value="">Severity: All</option><option>High</option><option>Medium</option></select>',
                '<select id="fSev" onchange="applyFilters()"><option value="">Severity: All</option><option>High</option><option>Medium</option><option>Low</option></select>',
                "severity filter")
    # 4. the three hand-typed lead cards -> one container
    html = once(html, r'<div class="lead" id="lead1".*?(\n  </div>\n</div>\n</div>\n<div class="page" id="page-docket">)',
                r'<div id="leadList"></div>\1', "lead cards")
    # 5. timelines: keep the design, say plainly it is an example
    html = once(html, r'(<div class="dhead"><h1>Timelines</h1><span class="sans">[^<]*</span></div>)',
                r'\1\n  <div class="demo-note"><b>Example layout only.</b> Timelines are not built yet. '
                r'The two stories below are invented to show the idea.</div>', "timelines")
    # 6. settings: show the real config files (read-only) and live sources
    html = once(html, r'(<div class="sc-h">House rules \(config/house_rules.md\)</div>\s*<div class="sc-b">\s*)<textarea>.*?</textarea>',
                r'\1<textarea id="cfgRules" readonly>Loading…</textarea>', "house rules textarea")
    html = once(html, r'(<div class="sc-h">Severity rubric \(config/severity_rubric.md\)</div>\s*<div class="sc-b">\s*)<textarea>.*?</textarea>',
                r'\1<textarea id="cfgRubric" readonly>Loading…</textarea>', "rubric textarea")
    html = once(html, r'(<div class="sc-h">Sources &amp; schedule \(config/sources.yaml\)</div>\s*<div class="sc-b">).*?(<div class="sc-note">Switching a source off)',
                r'\1\n        <div id="settingsSources"></div>\n        \2', "settings sources")
    html = re.sub(r'<button class="savebtn" onclick="toast\(\'[^\']*saved[^\']*\'\)">Save changes</button>',
                  '<a class="savebtn cfg-edit" target="_blank" rel="noopener">Edit in GitHub</a>', html, flags=re.I)
    html = once(html, r"Switching a source off skips it on the next run; its history stays.",
                "To switch a source on or off, edit <b>pipeline/config/sources.yaml</b> in GitHub. "
                "The next run follows it; history stays.", "sources note")
    # 7. add-by-link modal -> real submission
    html = once(html, r'''<button class="savebtn" onclick="closeModal\('addModal'\);toast\('[^']*'\)">Run it through the pipeline</button>''',
                '<button class="savebtn" onclick="submitLink()">Queue for the next run</button>', "add link button")
    html = once(html, r'It runs through the same pipeline as everything else: fetched, frozen, extracted, summarised, verified\.',
                'It goes through the same pipeline at the next run: fetched, fingerprinted, extracted, summarised, '
                'verified. Sites that ask not to be read by AI tools are refused, with the reason shown.', "modal text")
    # 8. the tour: say where checks come from
    html = once(html, r'The tool reads Kenya\'s official record every morning and turns it into story leads\.',
                "The tool reads public official records every morning and turns them into story leads. "
                "Every lead is AI-written and unverified until you clear its ladder.", "tour intro")
    # 9. replace the demo script with the real one (+ supabase-js, config)
    html = once(html, r'<script>\nconst TITLES = .*?</script>',
                '<div class="overlay" id="loginModal"><div class="modal">\n'
                '  <h3>Sign in to DatabAIz</h3>\n'
                '  <p id="loginMsg">Enter your newsroom email. Only invited editors can sign in.</p>\n'
                '  <input type="email" id="loginEmail" placeholder="you@newsroom.co.ke" autocomplete="email">\n'
                '  <input type="text" id="loginCode" placeholder="6-digit code" inputmode="numeric" autocomplete="one-time-code" style="display:none;margin-top:10px">\n'
                '  <div class="mfoot"><button class="savebtn" id="loginBtn" onclick="loginStep()">Continue</button></div>\n'
                '</div></div>\n'
                '<script src="https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.119.1/dist/umd/supabase.js" integrity="sha384-2DeuFKyqIlpZfFmj+jl/+IbM3DwDM4vGKsvK0fI32E0ZDt24W33hB6pka4RAdbz2" crossorigin="anonymous"></script>\n'
                '<script src="config.js"></script>\n'
                '<script src="app.js"></script>', "script")
    # 10a. browser tab title
    html = once(html, r"<title>[^<]*</title>", "<title>DatabAIz · Lead Desk</title>", "title")
    # 10. a few styles the new states need
    html = once(html, r'</style>', '''
/* --- added for the live dashboard --- */
.tag.lo{background:var(--t-grey);color:#5A6B7D}
.demo-note{background:var(--t-amber);color:var(--accent-ink);border-radius:10px;padding:10px 14px;margin:0 0 14px;font-family:'Poppins',sans-serif;font-size:12.5px}
.quote .ref.bad{color:var(--red);font-weight:600}
.lvl.flagged .st{background:var(--t-red);color:var(--red)}
.resolve-btn{margin-top:8px}
#sourceHealth .src,#settingsSources .src{cursor:pointer}
.empty.show{display:block}
textarea[readonly]{background:#F7F9FC}
</style>''', "styles")
    return html


if __name__ == "__main__":
    src, out = sys.argv[1], sys.argv[2]
    html = open(src, encoding="utf-8").read()
    open(out, "w", encoding="utf-8").write(wire(html))
    print("wrote", out)
