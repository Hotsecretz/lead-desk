/* Lead Desk live dashboard (code name DatabAIz).
 *
 * Reads leads from Supabase (or demo-data.json in demo mode), draws them in
 * the original card design, and saves every editor action to the database:
 *   Docket / Hold / Dismiss / Assign  -> decisions table
 *   ladder ticks                       -> checks table
 *   "Add a document by link"           -> manual_submissions table
 *   Settings > Notifications           -> notification_prefs, push_subscriptions
 *   Settings > Administration (admins) -> set_secret, set_setting, add_editor ...
 *                                          (keys are write-only: never read back)
 * History is append-only: "Undo" adds a new decision, it never deletes.
 *
 * Also: a check for new leads every 5 minutes while the tab is visible,
 * "#lead-<id>" links (from emails and phone alerts), a warning when the
 * morning run is late or failed, and "Download CSV".
 */
"use strict";

// config.js with a typing mistake (a missing comma or quotation mark) does
// not run at all, so DATABAIZ_CONFIG is missing. That must never look like
// demo mode: the dashboard says so in red instead (see start()).
const CFG_MISSING = typeof window.DATABAIZ_CONFIG === "undefined";
const CFG = window.DATABAIZ_CONFIG || {};
// Demo mode: no Supabase settings in config.js, or "?demo=1" in the link.
// The switch lets Grace show the invented examples (training sessions, or a
// fallback) on a dashboard that is connected. In demo mode no Supabase
// client is created, so nothing is read from or saved to the database.
const FORCED_DEMO = (() => { try { return new URLSearchParams(location.search).get("demo") === "1"; } catch (e) { return false; } })();
const DEMO = FORCED_DEMO || (!CFG_MISSING && (!CFG.supabaseUrl || !CFG.supabasePublishableKey));
// Browser storage is shared by every site on hotsecretz.github.io, so every
// key this dashboard stores starts with "leaddesk.".
const STORE_PREFIX = "leaddesk.";
let db = null;                 // supabase client
let LEADS = [];                // rows from lead_feed
let SOURCES = [];
let CHECKS = {};               // lead_id -> {"3:0": true, ...}
let lastAction = null, toastTimer = null, sel = -1;
let RUN = null;                // newest row from runs
let LOADED = false;            // leads are on screen (signed in, loaded)
const BASE_TITLE = document.title;
const SEV_ORDER = { High: 0, Medium: 1, Low: 2 };

// ---------------------------------------------------------------- helpers
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function safeUrl(u) { return /^https?:\/\//i.test(u || "") ? u : "#"; }
function fmtDate(d) {
  if (!d) return "";
  const x = new Date(d.length === 10 ? d + "T00:00:00" : d);
  return x.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}
function fmtTime(d) { return d ? new Date(d).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : ""; }
function fmtDateTime(d) { return d ? fmtDate(d) + ", " + fmtTime(d) : "never"; }
function arr(x) { return Array.isArray(x) ? x : (typeof x === "string" ? safeJson(x, []) : []); }
function obj(x) { return x && typeof x === "object" && !Array.isArray(x) ? x : (typeof x === "string" ? safeJson(x, {}) : {}); }
function safeJson(s, dflt) { try { return JSON.parse(s); } catch (e) { return dflt; } }
function $(id) { return document.getElementById(id); }

function toast(msg, undoable) {
  const t = $("toast");
  $("toastMsg").textContent = msg;
  $("toastUndo").style.display = undoable ? "inline" : "none";
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), undoable ? 4200 : 2800);
}
function labelFor(s) { return { new: "New", docket: "In docket", hold: "On hold", dismissed: "Dismissed", assigned: "Assigned" }[s] || s; }

// ---------------------------------------------------------------- data layer
const Data = {
  async init() {
    if (DEMO) {
      const r = await fetch("demo-data.json", { cache: "no-store" });
      const d = await r.json();
      this.demo = d;
      return true;
    }
    if (!db) {
      db = window.supabase.createClient(CFG.supabaseUrl, CFG.supabasePublishableKey);
      // Signed out elsewhere, or the session expired and could not be renewed.
      // Keep this callback short: supabase-js asks that no other auth call
      // is awaited inside it, so the work runs on the next tick.
      db.auth.onAuthStateChange((event, session) => {
        if (event === "SIGNED_OUT" || (!session && event !== "INITIAL_SESSION")) setTimeout(sessionEnded, 0);
      });
    }
    const { data } = await db.auth.getSession();
    return !!(data && data.session);
  },
  async load() {
    if (DEMO) {
      return { leads: this.demo.leads, sources: this.demo.sources, run: this.demo.run, checks: this.demo.checks || [] };
    }
    const [l, s, r] = await Promise.all([
      db.from("lead_feed").select("*").order("created_at", { ascending: false }).limit(300),
      db.from("sources").select("*").order("name"),
      db.from("runs").select("*").order("started_at", { ascending: false }).limit(1),
    ]);
    for (const res of [l, s, r]) if (res.error) throw res.error;
    // The digest shows the newest 300 leads, but the Docket must show every
    // lead still in play, however old. Fetch those too, in pages of 1,000
    // (Supabase's default maximum per request), and drop duplicates.
    const leads = l.data.slice(), seen = new Set(leads.map(x => x.id));
    for (let from = 0; ; from += 1000) {
      const k = await db.from("lead_feed").select("*").in("status", ["docket", "hold", "assigned"])
        .order("created_at", { ascending: false }).order("id", { ascending: false }).range(from, from + 999);
      if (k.error) throw k.error;
      for (const x of k.data) if (!seen.has(x.id)) { seen.add(x.id); leads.push(x); }
      if (k.data.length < 1000) break;
    }
    // Latest tick per (lead, level, item), fetched in pages: Supabase returns
    // at most 1,000 rows per request by default.
    let checks = [];
    const ids = leads.map(x => x.id);
    for (let i = 0; i < ids.length; i += 100) {
      const chunk = ids.slice(i, i + 100);
      for (let from = 0; ; from += 1000) {
        const c = await db.from("latest_checks").select("lead_id,level,item_index,checked")
          .in("lead_id", chunk).order("lead_id").order("level").order("item_index").range(from, from + 999);
        if (c.error) throw c.error;
        checks = checks.concat(c.data);
        if (c.data.length < 1000) break;
      }
    }
    return { leads, sources: s.data, run: r.data[0] || null, checks };
  },
  async submissions() {
    if (DEMO) return this.demo.submissions || [];
    const { data, error } = await db.from("manual_submissions")
      .select("id,url,editor_email,created_at,processed_at,document_id,error")
      .order("created_at", { ascending: false }).limit(10);
    if (error) throw error;
    return data;
  },
  async isEditor() {
    if (DEMO) return true;
    const { data, error } = await db.rpc("is_editor");
    return !error && data === true;
  },
  async decide(leadId, status, note) {
    if (DEMO) return;
    const { error } = await db.from("decisions").insert({ lead_id: leadId, status, note: note || null });
    if (error) throw error;
  },
  async check(leadId, level, item, checked) {
    if (DEMO) return;
    const { error } = await db.from("checks").insert({ lead_id: leadId, level, item_index: item, checked });
    if (error) throw error;
  },
  async addLink(url) {
    if (DEMO) return;
    const { error } = await db.from("manual_submissions").insert({ url });
    if (error) throw error;
  },
  // Leads created after `newest` (an ISO time string from the database).
  async newSince(newest) {
    if (DEMO) {
      const r = await fetch("demo-data.json", { cache: "no-store" });
      this.demo = await r.json();
      return this.demo.leads;
    }
    let q = db.from("lead_feed").select("id,created_at");
    if (newest) q = q.gt("created_at", newest);
    const { data, error } = await q.order("created_at", { ascending: false }).limit(100);
    if (error) throw error;
    return data;
  },
  // One lead (and its ticks) that is not among the leads loaded, for a "#lead-<id>" link.
  async leadById(id) {
    if (DEMO) return null;
    const { data, error } = await db.from("lead_feed").select("*").eq("id", id).limit(1);
    if (error) throw error;
    if (!data.length) return null;
    const c = await db.from("latest_checks").select("lead_id,level,item_index,checked").eq("lead_id", id);
    if (c.error) throw c.error;
    return { lead: data[0], checks: c.data };
  },
  // Notification choices. The database fills in editor_email from the
  // signed-in account, and only lets an editor see and change their own row.
  async prefs() {
    if (DEMO) return null;
    const { data, error } = await db.from("notification_prefs")
      .select("email_digest,push,min_severity,source_alerts").limit(1);
    if (error) throw error;
    return data[0] || null;
  },
  async savePrefs(p) {
    if (DEMO) return;
    const { error } = await db.from("notification_prefs").upsert({
      email_digest: p.email_digest, push: p.push, min_severity: p.min_severity, source_alerts: p.source_alerts,
    }, { onConflict: "editor_email" });
    if (error) throw error;
  },
  // Errors are thrown with their code: 23505 means the device address is
  // already registered (subscribeDevice handles it), 23514 means the
  // database's device limit, whose message is already plain English.
  async addSubscription(row) {
    if (DEMO) return;
    const { error } = await db.from("push_subscriptions").insert(row);
    if (error) throw error;
  },
  // Can this editor see the row for that address? Editors only see their own.
  async ownsSubscription(endpoint) {
    if (DEMO) return true;
    const { data, error } = await db.from("push_subscriptions").select("endpoint").eq("endpoint", endpoint).limit(1);
    if (error) throw error;
    return data.length > 0;
  },
  async removeSubscription(endpoint) {
    if (DEMO) return;
    const { error } = await db.from("push_subscriptions").delete().eq("endpoint", endpoint);
    if (error) throw error;
  },
};

// ---------------------------------------------------------------- sign-in
// Two ways (see config.js): email + password (default, sends no email), or an
// emailed 6-digit code (needs custom SMTP in Supabase).
const METHOD = CFG.signInMethod === "code" ? "code" : "password";
let loginEmail = "";
function setupLoginForm() {
  if (METHOD === "password") {
    $("loginMsg").textContent = "Sign in with the email and password your administrator gave you. Only invited editors can sign in.";
    $("loginCode").type = "password";
    $("loginCode").placeholder = "Password";
    $("loginCode").setAttribute("autocomplete", "current-password");
    $("loginCode").removeAttribute("inputmode");
    $("loginCode").style.display = "block";
    $("loginBtn").textContent = "Sign in";
  }
}
async function loginStep() {
  const btn = $("loginBtn"), msg = $("loginMsg");
  try {
    btn.disabled = true;
    const email = $("loginEmail").value.trim().toLowerCase();
    if (METHOD === "password") {
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { msg.textContent = "Please enter a valid email address."; return; }
      const { error } = await db.auth.signInWithPassword({ email, password: $("loginCode").value });
      if (error) { msg.textContent = "Could not sign in: " + error.message; return; }
      closeModal("loginModal");
      await start();
      return;
    }
    if (!loginEmail) {
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { msg.textContent = "Please enter a valid email address."; return; }
      const { error } = await db.auth.signInWithOtp({ email, options: { shouldCreateUser: false } });
      if (error) { msg.textContent = "Could not send a code: " + error.message + ". Only invited editors can sign in."; return; }
      loginEmail = email;
      $("loginCode").style.display = "block";
      $("loginCode").focus();
      btn.textContent = "Sign in";
      msg.textContent = "We sent a 6-digit code to " + email + ". It expires in one hour.";
    } else {
      const token = $("loginCode").value.trim();
      const { error } = await db.auth.verifyOtp({ email: loginEmail, token, type: "email" });
      if (error) { msg.textContent = "That code did not work: " + error.message; return; }
      closeModal("loginModal");
      await start();
    }
  } finally { btn.disabled = false; }
}
let signingOut = false;
async function signOut() {
  signingOut = true;
  // A shared newsroom computer must not keep showing this editor's alerts:
  // remove this device's row (while still signed in), then stop listening.
  try { await releaseDevice(); } catch (e) { /* signing out matters more */ }
  if (db) await db.auth.signOut();
  location.reload();
}
async function releaseDevice() {
  if (DEMO || !db || !pushSupported() || !swReg) return;
  const sub = await currentSubscription();
  if (!sub) return;
  const endpoint = sub.endpoint;
  try { await Data.removeSubscription(endpoint); }
  finally { await sub.unsubscribe().catch(() => {}); }
}
function sessionEnded() {
  if (signingOut || DEMO) return;
  LOADED = false;
  LEADS = []; CHECKS = {};
  clearNewBanner();
  $("leadList").innerHTML = "";
  $("signOutBtn").style.display = "none"; $("pwBtn").style.display = "none";
  closeModal("addModal"); closeModal("tourModal");
  loginEmail = "";
  $("loginEmail").style.display = "block";
  $("loginBtn").onclick = loginStep;
  $("loginBtn").textContent = "Continue";
  $("loginCode").value = "";
  $("loginCode").style.display = "none";
  setupLoginForm();
  $("loginMsg").textContent = "You have been signed out, or your session has ended. Please sign in again to keep working.";
  openModal("loginModal");
}
async function changePassword() {
  const pw = prompt("New password (at least 12 characters):");
  if (!pw) return;
  if (pw.length < 12) { toast("Too short: use at least 12 characters."); return; }
  const { error } = await db.auth.updateUser({ password: pw });
  toast(error ? "Not changed: " + error.message : "Password changed.");
}

// ---------------------------------------------------------------- ladder logic
function ladderState(L) {
  const hc = obj(L.human_checks);
  const fallback = defaultChecklist();
  const items = {};
  for (const lv of [3, 4, 5]) {
    const list = arr(hc[String(lv)]);
    items[lv] = list.length ? list : [fallback[lv]];
  }
  const ticks = CHECKS[L.id] || {};
  const l1 = !!L.doc_sha256;
  // Level 2. The quote must be found in the document: an editor can never
  // overrule that. Only a figure mismatch can be resolved by an editor.
  // supabase/schema.sql (ladder_missing) applies the same rules.
  const hasQuote = !!String(L.quote || "").trim();
  const quoteOk = hasQuote && !!L.quote_verified;
  const autoOk = quoteOk && !!L.figures_ok;
  const resolvable = quoteOk && !L.figures_ok;
  const l2resolved = resolvable && !!ticks["2:0"];
  const l2 = autoOk || l2resolved;
  const human = {};
  for (const lv of [3, 4, 5]) human[lv] = items[lv].every((_, i) => !!ticks[lv + ":" + i]);
  const cleared = [l1, l2, human[3], human[4], human[5]].filter(Boolean).length;
  return { items, ticks, l1, l2, hasQuote, quoteOk, autoOk, resolvable, l2resolved, human, cleared, all: cleared === 5 };
}
// Only for a lead stored without boxes (none should exist: the pipeline
// always applies config/checklist.yaml). One box per level, as the
// database counts it (supabase/schema.sql, ladder_missing).
function defaultChecklist() {
  return { 3: "Source authority: issuing body, dates and places confirmed against the source",
           4: "Corroboration: a second document or source supports the lead",
           5: "Legal and ethics: court orders, sub judice, naming and data protection checked" };
}

// ---------------------------------------------------------------- rendering
function sevClass(s) { return s === "High" ? "hi" : s === "Medium" ? "md" : "lo"; }

// Legal flags arrive as lines like "LEGAL: ...", "VERIFY: ...". Each kind
// gets its own label; the text itself is escaped like everything else.
function flagsHtml(text) {
  const lines = String(text || "").split(/\n+/).map(s => s.trim()).filter(Boolean);
  if (!lines.length) return `<ul class="flags"><li class="fl-none">None raised by the model. That is not a legal clearance.</li></ul>`;
  return `<ul class="flags">` + lines.map(line => {
    const m = /^(LEGAL|VERIFY|PUBLIC INTEREST)\s*:\s*/i.exec(line);
    return m ? `<li class="fl-${esc(m[1].toLowerCase().split(" ")[0])}"><b>${esc(m[1])}:</b><span>${esc(line.slice(m[0].length))}</span></li>`
      : `<li><b></b><span>${esc(line)}</span></li>`;
  }).join("") + `</ul>`;
}

function cardHtml(L) {
  const st = ladderState(L);
  const raw = obj(L.raw), chk = obj(raw._checks);
  const page = chk.quote_page ? "Page " + chk.quote_page : "";
  const figs = arr(L.figures_checked);
  const badFigs = figs.filter(f => !f.found).map(f => f.figure);
  const n = L.id;
  const search = [L.headline, L.summary, L.doc_title, L.part_label, L.source_short_name, L.category].join(" ").toLowerCase();
  const when = [L.part_label, fmtDate(L.doc_published_on)].filter(Boolean).join(" · ");
  const quoteRef = L.quote_verified
    ? `<span class="ref"><span class="vtick">✓ Verified in document</span>${page ? `<span>${esc(page)}</span>` : ""}<span>Copied, not paraphrased</span></span>`
    : `<span class="ref bad">⚠ NOT found in the document. Treat this quote as unverified.</span>`;
  const more = arr(L.more_angles).map(a => `<li><b>${esc(a.type)}:</b> ${esc(a.text)}</li>`).join("");
  const follow = arr(L.follow_ups).map(q => `<li>${esc(q)}</li>`).join("");
  const fileLink = L.doc_file_url && L.doc_file_url !== L.doc_url
    ? ` · <a href="${esc(safeUrl(L.doc_file_url))}" target="_blank" rel="noopener">PDF</a>` : "";
  const figNote = badFigs.length ? " Figures not found: " + esc(badFigs.join(", ")) + "." : "";
  const l2body = st.autoOk
    ? `Quote and ${figs.length} figure(s) string-matched against the extracted text.`
    : st.l2resolved
      ? `Quote found in the document.${figNote} An editor checked the figures against the source and resolved the flag.`
      : !st.hasQuote
        ? `The AI gave no quote from the document, so the computer had nothing to check.${figNote} This cannot be resolved here: Assign stays locked. Read the source yourself and treat the summary as unverified.`
        : !st.quoteOk
          ? `The quote was not found in the document.${figNote} This cannot be resolved here: Assign stays locked. Read the source yourself and treat the lead as unverified.`
          : `Quote found in the document.${figNote || " A figure could not be matched."}
         <br><button class="btn resolve-btn" onclick="resolveFlag(${n})">I checked the figures against the source: resolve</button>`;
  // Like the prototype: the next level the editor has to work on is open and pulsing.
  const nextHuman = st.l2 ? [3, 4, 5].find(lv => !st.human[lv]) : null;
  const lvl = (num, title, done, kind, body, human) => {
    const label = kind === "human" ? (done ? "Cleared" : "Your check")
      : kind === "flag" ? (num === 2 && !st.resolvable ? "Auto · failed" : "Auto · flagged")
      : st.l2resolved && num === 2 ? "Resolved by editor" : "Auto · passed";
    const cls = kind === "flag" ? "fail" : kind === "human" && !done ? "human" : done ? "ok" : "";
    return `<div class="lvl ${done ? "cleared" : ""} ${kind === "flag" ? "flagged open" : ""} ${num === nextHuman ? "open pulse" : ""}" ${human ? "data-human" : ""}>
       <button type="button" class="lvl-h" onclick="fold(this)"><span class="lvl-n">${num}</span><span class="lvl-t">${title}</span>
       <span class="st ${cls}">${label}</span></button>
       <div class="lvl-b">${body}</div></div>`;
  };
  const humanBody = lv => st.items[lv].map((t, i) =>
    `<label${String(t).startsWith("AI suggests: ") ? ' class="ai-box" title="Suggested by the AI for this document. It must be ticked too."' : ""}><input type="checkbox" ${st.ticks[lv + ":" + i] ? "checked" : ""} onchange="tick(${n},${lv},${i},this.checked)"> <span>${esc(t)}</span></label>`).join("");
  const gate = st.all ? "All five levels cleared. Assign is open."
    : !st.l2 ? (!st.hasQuote ? "Level 2 failed: no quote to check. Assign stays locked."
      : !st.quoteOk ? "Level 2 failed: quote not found in the document. Assign stays locked."
      : "Level 2 flagged: check the figures and resolve before assigning.")
    : !st.l1 ? "Level 1 failed: no fingerprint stored. Assign stays locked."
    : (left => `Clear level${left.length === 1 ? "" : "s"} ${left.join(", ").replace(/, (\d)$/, " and $1")} to unlock Assign.`)([3, 4, 5].filter(lv => !st.human[lv]));
  const gateCls = st.all ? "ok" : (!st.l2 || !st.l1) ? "fail" : "wait";
  const steps = [st.l1, st.l2, st.human[3], st.human[4], st.human[5]];
  const meter = steps.map((ok, i) => `<i class="${ok ? "ok" : (i === 0 && !st.l1) || (i === 1 && !st.l2) ? "bad" : ""}"></i>`).join("");
  return `
  <article class="lead" id="lead${n}" tabindex="0" data-id="${n}" data-cat="${esc(L.category)}" data-src="${esc(L.source_short_name)}" data-sev="${esc(L.severity)}" data-search="${esc(search)}">
    <div class="lead-top">
      <span class="tag sev ${sevClass(L.severity)}" title="Severity">${esc(L.severity)}</span><span class="tag src-t">${esc(L.source_short_name)}</span><span class="tag cat">${esc(L.category)}</span>
      <span class="status-chip ${L.status !== "new" ? "show " + esc(L.status) : ""}" id="chip${n}">${L.status !== "new" ? esc(labelFor(L.status)) : ""}</span>
      <span class="when">${esc(when)}</span>
    </div>
    <div class="lead-body">
      <div class="story">
        <h2>${esc(L.headline)}</h2>
        <p class="summary">${esc(L.summary)}</p>
        ${L.quote ? `<div class="eyebrow">Verbatim extract</div><blockquote class="quote"><p class="qtext">${esc(L.quote)}</p>${quoteRef}</blockquote>` : ""}
        ${L.angle_title ? `<div class="eyebrow">Suggested angle</div>
        <details class="fold" open><summary>${esc(L.angle_title)}</summary><div class="fb">${esc(L.angle_body)}</div></details>` : ""}
        ${more ? `<details class="fold"><summary>More angles</summary><div class="fb"><ul>${more}</ul></div></details>` : ""}
        ${follow ? `<details class="fold"><summary>Follow-up questions</summary><div class="fb"><ul>${follow}</ul></div></details>` : ""}
        <div class="eyebrow">Flags: legal, verify, public interest</div>
        ${flagsHtml(L.legal_flags)}
        <div class="srcline"><span>Primary source</span><a href="${esc(safeUrl(L.doc_url))}" target="_blank" rel="noopener">${esc(L.doc_title || L.doc_url)}</a>${fileLink}</div>
        <details class="prov"><summary>Provenance: where this lead came from</summary>
          <div class="pb"><table>
            <tr><td>Fetched</td><td><b>${esc(fmtDateTime(L.doc_fetched_at))}</b>${L.doc_manual ? " · added by an editor" : ""}</td></tr>
            <tr><td>Fingerprint</td><td>${L.doc_sha256 ? "sha256 " + esc(L.doc_sha256.slice(0, 16)) + "…" : "none"}${L.doc_bytes ? " · " + Math.round(L.doc_bytes / 1024) + " KB" : ""}</td></tr>
            <tr><td>Extraction</td><td>${esc(L.doc_extraction)}${L.part_label ? " · " + esc(L.part_label) : ""}</td></tr>
            <tr><td>Summary by</td><td>${esc(L.model)} · prompt ${esc(L.prompt_version)} · house rules ${esc((L.rules_sha256 || "").slice(0, 8))}</td></tr>
            <tr><td>Severity rule</td><td>${esc(L.severity_rule)}</td></tr>
          </table></div></details>
      </div>
      <aside class="fc" data-lead="${n}" aria-label="Fact-check ladder">
        <div class="fc-h"><span class="t">Fact-check<br>ladder</span><span class="fc-score ${st.all ? "pass" : !st.l2 ? "flag" : ""}" id="score${n}"><b>${st.cleared}</b> / 5 ${st.l2 ? "cleared" : "· flagged"}</span></div>
        <div class="meter" aria-hidden="true">${meter}</div>
        <div class="lvls">
        ${lvl(1, "Source retrieved &amp; logged", st.l1, "auto", st.l1 ? "Document fetched from the link above and fingerprinted (sha256) at " + esc(fmtTime(L.doc_fetched_at)) + "." : "No fingerprint stored.", false)}
        ${lvl(2, "Verbatim match", st.l2, st.l2 ? "auto" : "flag", l2body, false)}
        ${lvl(3, "Source authority confirmed", st.human[3], "human", humanBody(3), true)}
        ${lvl(4, "Corroboration", st.human[4], "human", humanBody(4), true)}
        ${lvl(5, "Legal &amp; ethics clearance", st.human[5], "human", humanBody(5), true)}
        </div>
        <div class="fc-note">Levels 1 and 2 are the computer's checks. Levels 3 to 5 are yours. <b>Assign unlocks at 5 / 5.</b> Every tick is saved with your name.</div>
      </aside>
    </div>
    <div class="actions">
      <button class="btn" onclick="setStatus(${n},'docket')"><u>D</u>ocket</button>
      <button class="btn" onclick="setStatus(${n},'hold')"><u>H</u>old</button>
      <button class="btn" onclick="setStatus(${n},'dismissed')">Dismiss (<u>X</u>)</button>
      <button class="btn assign" id="assign${n}" ${st.all ? "" : "disabled"} onclick="setStatus(${n},'assigned')"><span class="lock" aria-hidden="true"></span>${st.all ? "Assign to a reporter" : "Assign (locked)"}</button>
      <span class="gate ${gateCls}" id="gate${n}">${gate}</span>
    </div>
    <div class="ai-label">AI-generated summary from the primary document. Verify against the source before assigning.</div>
  </article>`;
}

function sortLeads(list) {
  return list.slice().sort((a, b) => (SEV_ORDER[a.severity] - SEV_ORDER[b.severity]) || (new Date(b.created_at) - new Date(a.created_at)));
}

function renderLeads() {
  const list = sortLeads(LEADS);
  $("leadList").innerHTML = list.map(cardHtml).join("") ||
    `<div class="empty show"><b>Nothing on the desk yet.</b>The morning run reads the sources every day at 06:17. The first leads appear after its first successful run.</div>`;
  fillFilter("fCat", "Category", [...new Set(LEADS.map(l => l.category).filter(Boolean))].sort());
  fillFilter("fSrc", "Source", [...new Set(LEADS.map(l => l.source_short_name).filter(Boolean))].sort());
  applyFilters();
  renderNeeds();
  renderDocket();
}

function fillFilter(id, label, values) {
  const el = $(id), cur = el.value;
  el.innerHTML = `<option value="">${label}: All</option>` + values.map(v => `<option>${esc(v)}</option>`).join("");
  if (values.includes(cur)) el.value = cur;
}

function badgeFor(s) {
  if (!s.enabled) return ["off", "Off"];
  return { ok: ["ok", "Fresh"], stale: ["stale", "Stale"], down: ["down", "Down"], never: ["off", "Not run"] }[s.last_status] || ["stale", s.last_status];
}
function sourceRow(s) {
  const [cls, label] = badgeFor(s);
  const meta = s.enabled
    ? `Checked ${esc(fmtDateTime(s.last_checked_at))}${s.last_new_count ? " · " + s.last_new_count + " new" : ""}`
    : "Switched off in sources.yaml";
  return `<div class="src" data-source-id="${esc(s.id)}"><div class="grow"><div class="nm">${esc(s.name)}</div><div class="meta">${meta}</div></div><span class="badge ${cls}">${esc(label)}</span></div>`;
}
function renderSources(run) {
  const real = SOURCES.filter(s => s.id !== "manual");
  $("sourceHealth").innerHTML = real.map(sourceRow).join("") || `<div class="meta">No sources yet: the pipeline adds them on its first run.</div>`;
  $("settingsSources").innerHTML = real.map(sourceRow).join("");
  $("activeCount").textContent = `${real.filter(s => s.enabled).length} / ${real.length} active`;
  // The same news as a one-line wire strip (shown on phones, where the source list sits below the leads).
  const on = real.filter(s => s.enabled), tally = {};
  for (const s of on) { const [cls, label] = badgeFor(s); (tally[cls] = tally[cls] || { label, n: 0 }).n++; }
  const lastRead = on.map(s => s.last_checked_at).filter(Boolean).sort().pop();
  $("wireStrip").innerHTML = on.length ? `<span class="wire-k">Wire</span>` + ["ok", "stale", "down", "off"].filter(c => tally[c])
    .map(c => `<span class="wire-i ${c}"><i></i>${tally[c].n} <em>${esc(tally[c].label)}</em></span>`).join("")
    + (lastRead ? `<span class="wire-i" title="Last read">${esc(fmtTime(lastRead))}</span>` : "") : "";
  $("edition").textContent = run && run.started_at ? fmtTime(run.started_at) + " edition" : "";
  if (run) {
    $("pillModel").innerHTML = `<span class="dot"></span> ${esc(run.model || "model")}`;
    $("pillRun").textContent = `Run ${fmtDateTime(run.started_at)} · ${run.status}`;
  } else {
    $("pillModel").innerHTML = `<span class="dot"></span> ${DEMO ? "Demo data" : "Connected"}`;
    $("pillRun").textContent = DEMO ? "Demo mode" : "No runs yet";
  }
}
document.addEventListener("click", e => {
  const row = e.target.closest("[data-source-id]");
  if (row) sourceInfo(row.dataset.sourceId);
});
function sourceInfo(id) {
  const s = SOURCES.find(x => x.id === id);
  if (!s) return;
  toast(s.last_error ? `${s.name}: ${s.last_error}` : `${s.name}: ${s.enabled ? "last checked " + fmtDateTime(s.last_checked_at) : "switched off"}`);
}

function renderNeeds() {
  const waiting = sortLeads(LEADS.filter(l => l.status === "new")).slice(0, 6);
  $("needsEditor").innerHTML = waiting.map(l => {
    const st = ladderState(l);
    const why = !st.l2 ? (st.resolvable ? "<b>Level 2 flagged</b> · check the figures" : "<b>Level 2 failed</b> · quote not verified") : `${esc(l.severity)} · <b>${5 - st.cleared} check level(s) waiting</b>`;
    return `<div class="qitem" onclick="jumpTo('lead${l.id}')"><div class="qt">${esc(l.source_short_name)}: ${esc(l.headline.slice(0, 60))}</div><div class="qm">${why}</div></div>`;
  }).join("") || `<div class="meta">Nothing waiting.</div>`;
}

function renderDocket() {
  const groups = { docket: "In docket", assigned: "Assigned", hold: "On hold", dismissed: "Dismissed" };
  let html = "";
  for (const [key, label] of Object.entries(groups)) {
    const items = LEADS.filter(l => l.status === key);
    if (!items.length) continue;
    html += `<div class="dock-group"><div class="dock-h">${label}<span class="cnt">${items.length}</span></div>`;
    for (const l of items) {
      html += `<div class="dock-item"><div class="dt"><div class="t">${esc(l.headline)}</div><div class="m">${esc(l.source_short_name)} · ${esc(l.category)} · ${esc(l.severity)} · moved ${esc(fmtDateTime(l.status_at))}${l.status_by ? " by " + esc(l.status_by) : ""}</div></div>
        <button class="btn" onclick="jumpTo('lead${l.id}')">Open card</button>
        <button class="btn" onclick="setStatus(${l.id},'new')">Return to digest</button></div>`;
    }
    html += "</div>";
  }
  $("dockBody").innerHTML = html || '<div class="dock-empty"><b>The docket is empty.</b>In the Digest, press <b>Docket</b> on any lead (or the D key). It will appear here, grouped by status.</div>';
  const c = LEADS.filter(l => l.status !== "new" && l.status !== "dismissed").length;
  const b = $("dockBub");
  if (b) { b.textContent = c; b.classList.toggle("show", c > 0); }
}

// ---------------------------------------------------------------- actions
// Each action returns true only when the database saved it.
async function setStatus(id, status) {
  const L = LEADS.find(l => l.id === id);
  if (!L) return false;
  if (status === "assigned" && !ladderState(L).all) { toast("Assign is locked until all five levels are cleared."); return false; }
  const prev = L.status;
  try {
    await Data.decide(id, status);
  } catch (e) { toast("Not saved: " + (e.message || e)); return false; }
  L.status = status; L.status_at = new Date().toISOString();
  lastAction = { id, prev };
  rerenderCard(id);
  renderNeeds(); renderDocket(); applyFilters();
  const extra = status === "assigned" ? " · tell the reporter" : status === "docket" ? " · find it in the Docket tab" : "";
  toast(labelFor(status) + ': "' + L.headline.slice(0, 44) + '…"' + extra, true);
  return true;
}
async function undo() {
  if (!lastAction) return;
  const action = lastAction;
  lastAction = null;
  if (await setStatus(action.id, action.prev)) {
    lastAction = null;          // the undo itself is not undoable
    toast("Undone · back to " + labelFor(action.prev) + " (both steps stay in the history)");
  } else {
    lastAction = action;        // nothing changed, so it can be tried again
  }
}
async function tick(id, level, item, checked) {
  const L = LEADS.find(l => l.id === id);
  if (!L) return false;
  if (!checked && L.status === "assigned") {     // same rule as the database (guard_untick)
    toast("Untick refused: this lead is already assigned. Move it to Hold first, then untick the box.");
    rerenderCard(id, true);
    return false;
  }
  try { await Data.check(id, level, item, checked); }
  catch (e) { toast("Not saved: " + (e.message || e)); rerenderCard(id); return false; }
  const before = ladderState(L).all;
  CHECKS[id] = CHECKS[id] || {};
  CHECKS[id][level + ":" + item] = checked;
  rerenderCard(id, true);
  renderNeeds();
  if (ladderState(L).all && !before) toast('Ladder cleared on "' + L.headline.slice(0, 40) + '…" · Assign unlocked');
  return true;
}
async function resolveFlag(id) {
  const L = LEADS.find(l => l.id === id);
  if (!L || !ladderState(L).resolvable) { toast("Only a figure flag can be resolved. A quote that is not in the document keeps Assign locked."); return; }
  const before = ladderState(L).all;
  if (!(await tick(id, 2, 0, true))) return;
  if (!ladderState(L).all || before) toast("Flag resolved · saved with your name and the time");
}
function rerenderCard(id, keepOpen) {
  const L = LEADS.find(l => l.id === id), el = $("lead" + id);
  if (!L || !el) return;
  const open = keepOpen ? [...el.querySelectorAll(".lvl")].map(x => x.classList.contains("open")) : null;
  const wasSel = el.classList.contains("sel");
  el.outerHTML = cardHtml(L);
  const now = $("lead" + id);
  if (open) now.querySelectorAll(".lvl").forEach((x, i) => { if (open[i]) x.classList.add("open"); });
  if (wasSel) now.classList.add("sel");
  applyFilters();
}
async function submitLink() {
  const url = $("addUrl").value.trim();
  if (!/^https?:\/\/\S+$/i.test(url)) { toast("Please paste a full link starting with https://"); return; }
  try { await Data.addLink(url); }
  catch (e) { toast("Not saved: " + (e.message || e)); return; }
  closeModal("addModal");
  $("addUrl").value = "";
  toast(DEMO ? "Demo mode: nothing was saved" : "Queued · it will be processed at the next run (every morning, or when someone runs the workflow)");
  if (!DEMO) renderSubmissions();
}
// The latest links added by any editor, with what happened to each.
function submissionState(x) {
  if (!x.processed_at) return ["stale", "Queued", "Waiting for the next run."];
  if (x.error) return ["down", /^refused/i.test(x.error) ? "Refused" : "Failed", x.error];
  return ["ok", "Added", "Processed " + fmtDateTime(x.processed_at) + (x.document_id ? "." : ", but no document was stored.")];
}
async function renderSubmissions() {
  const el = $("subList");
  if (!el) return;
  let rows;
  try { rows = await Data.submissions(); }
  catch (e) { el.innerHTML = `<div class="meta sub-meta">Could not load the links: ${esc(e.message || e)}</div>`; return; }
  if (!rows.length) { el.innerHTML = ""; return; }
  el.innerHTML = `<div class="sub-h">Links added recently</div>` + rows.map(x => {
    const [cls, label, detail] = submissionState(x);
    return `<div class="sub-item"><div class="grow"><a href="${esc(safeUrl(x.url))}" target="_blank" rel="noopener">${esc(x.url)}</a>
      <div class="meta">${esc(fmtDateTime(x.created_at))}${x.editor_email ? " · " + esc(x.editor_email) : ""}</div>
      <div class="meta">${esc(detail)}</div></div><span class="badge ${cls}">${label}</span></div>`;
  }).join("");
}

// ---------------------------------------------------------------- UI glue (from the prototype)
function go(p) {
  document.querySelectorAll(".page").forEach(x => x.classList.remove("on"));
  $("page-" + p).classList.add("on");
  document.querySelectorAll(".tab").forEach(x => x.classList.toggle("on", x.dataset.page === p));
  if (p === "docket") renderDocket();
  window.scrollTo({ top: 0 });
}
function jumpTo(id) {
  go("digest");
  setTimeout(() => {
    const el = $(id);
    if (!el) return;
    el.classList.remove("hidden");
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    select(cards().indexOf(el));
  }, 60);
}
function fold(h) { h.parentElement.classList.toggle("open"); h.parentElement.classList.remove("pulse"); }
function cards() { return [...document.querySelectorAll("#leadList .lead")]; }
function applyFilters() {
  const cat = $("fCat").value, src = $("fSrc").value, sev = $("fSev").value, st = $("fStat").value,
    q = $("fSearch").value.trim().toLowerCase();
  let shown = 0, docs = new Set(), flags = 0, waiting = 0;
  cards().forEach(el => {
    const L = LEADS.find(l => l.id === +el.dataset.id);
    const ok = (!cat || el.dataset.cat === cat) && (!src || el.dataset.src === src) && (!sev || el.dataset.sev === sev)
      && (!st || L.status === st) && (!q || el.dataset.search.includes(q));
    el.classList.toggle("hidden", !ok);
    if (ok) {
      shown++; docs.add(L.document_id);
      const s = ladderState(L);
      if (!s.l2) flags++;
      if (!s.all && L.status === "new") waiting++;
    }
  });
  $("statNew").textContent = shown;
  $("statDocs").textContent = docs.size;
  $("statFlags").textContent = flags;
  $("statFlags").parentElement.classList.toggle("hot", flags > 0);   // red only when a check failed
  $("statAwait").textContent = waiting;
  $("emptyMsg").classList.toggle("show", shown === 0 && LEADS.length > 0);
  const active = [cat, src, sev, st, q].filter(Boolean).length;
  $("filterCount").textContent = active ? String(active) : "";
  $("filterCount").classList.toggle("show", active > 0);
  $("filterToggle").setAttribute("aria-label", active ? `Filter: ${active} active` : "Filter");
}
// On phones the four filters and the search fold behind one "Filter" button,
// so the first lead sits higher on the screen.
function toggleFilters(force) {
  const box = $("filterBox"), open = typeof force === "boolean" ? force : !box.classList.contains("open");
  box.classList.toggle("open", open);
  $("filterToggle").setAttribute("aria-expanded", open ? "true" : "false");
}
function select(i) {
  const vis = cards().filter(l => !l.classList.contains("hidden"));
  if (!vis.length) return;
  cards().forEach(c => c.classList.remove("sel"));
  i = Math.max(0, Math.min(vis.length - 1, i));
  sel = cards().indexOf(vis[i]);
  vis[i].classList.add("sel");
  vis[i].scrollIntoView({ block: "center", behavior: "smooth" });
}
document.addEventListener("keydown", e => {
  if (e.target.matches("input,select,textarea")) return;
  if (e.key === "Escape") { closeModal("addModal"); closeModal("tourModal"); if ($("confirmModal").classList.contains("show")) confirmAnswer(false); return; }
  if (document.querySelector(".overlay.show")) return;   // no shortcuts behind an open dialog
  const k = e.key.toLowerCase();
  const all = cards(), vis = all.filter(l => !l.classList.contains("hidden"));
  const idx = vis.indexOf(all[sel]);
  if (k === "j") select(idx + 1);
  else if (k === "k") select(idx - 1);
  else if (k === "?") openTour();
  else if (sel >= 0 && all[sel]) {
    const id = +all[sel].dataset.id;
    if (k === "d") setStatus(id, "docket");
    else if (k === "h") setStatus(id, "hold");
    else if (k === "x") setStatus(id, "dismissed");
  }
});
// The Timelines page is an invented example. Its "open the lead" links only
// make sense with the demo data; on live data they would open an unrelated lead.
function exampleJump(id) {
  if (DEMO) jumpTo(id);
  else toast("This timeline is an invented example, so it has no real lead card to open.");
}
function openModal(id) { $(id).classList.add("show"); }
function closeModal(id) { const m = $(id); if (m) m.classList.remove("show"); }
function openTour() { openModal("tourModal"); }

async function loadConfigFiles() {
  const pairs = [["cfgRules", "pipeline/config/house_rules.md"], ["cfgRubric", "pipeline/config/severity_rubric.md"],
                 ["cfgChecklist", "pipeline/config/checklist.yaml"], ["cfgFlags", "pipeline/config/red_flags.md"]];
  for (const [id, path] of pairs) {
    try {
      const r = await fetch(path, { cache: "no-store" });
      $(id).value = r.ok ? await r.text() : "Could not load " + path;
    } catch (e) { $(id).value = "Could not load " + path; }
  }
  const repo = CFG.githubRepo;
  document.querySelectorAll(".cfg-edit[data-path]").forEach(a => {
    if (repo) a.href = `https://github.com/${repo}/edit/main/${a.dataset.path}`;
  });
}

// ---------------------------------------------------------------- morning run warning
// Amber when the run is late (a person must go and look). Red only when it failed.
const STALE_HOURS = 30;
function renderRunWarning(run) {
  const el = $("runWarn");
  el.className = "banner";
  el.textContent = "";
  if (run && run.status === "demo") return;                // invented demo data has no real run
  if (DEMO && !run) return;
  const repo = CFG.githubRepo;
  const actions = repo ? `<a href="${esc(safeUrl("https://github.com/" + repo + "/actions"))}" target="_blank" rel="noopener">Actions tab on GitHub</a>` : "Actions tab on GitHub";
  if (!run) {
    el.innerHTML = `<span>No morning run has finished yet. Check the ${actions}.</span>`;
    el.classList.add("show", "warn");
    return;
  }
  const when = run.finished_at || run.started_at;
  if (run.status === "failed") {
    el.innerHTML = `<span><b>The last morning run failed</b> (${esc(fmtDateTime(when))}). Check the ${actions}.</span>`;
    el.classList.add("show", "fail");
    return;
  }
  const age = Date.now() - new Date(when).getTime();
  if (!(age <= STALE_HOURS * 3600e3)) {
    el.innerHTML = `<span><b>The morning run has not happened since ${esc(fmtDateTime(when))}.</b> Check the ${actions}.</span>`;
    el.classList.add("show", "warn");
  }
}

// ---------------------------------------------------------------- loading, and reloading without losing the editor's place
function currentPage() { const p = document.querySelector(".page.on"); return p ? p.id.replace("page-", "") : "digest"; }
function savePlace() {
  const topbar = document.querySelector(".topbar").getBoundingClientRect().bottom;
  const vis = cards().filter(c => !c.classList.contains("hidden"));
  const anchor = vis.find(c => c.getBoundingClientRect().bottom > topbar + 4);
  const open = {};
  for (const c of cards()) open[c.dataset.id] = [...c.querySelectorAll(".lvl")].map(x => x.classList.contains("open"));
  const selEl = cards()[sel];
  return {
    anchor: anchor ? { id: anchor.id, top: anchor.getBoundingClientRect().top } : null,
    sel: selEl ? selEl.id : null, open, page: currentPage(),
  };
}
function restorePlace(place, freshIds) {
  for (const c of cards()) {
    const o = place.open[c.dataset.id];
    if (o) c.querySelectorAll(".lvl").forEach((x, i) => x.classList.toggle("open", !!o[i]));
    if (freshIds && freshIds.has(+c.dataset.id)) c.classList.add("fresh");
  }
  if (place.sel && $(place.sel)) { sel = cards().indexOf($(place.sel)); $(place.sel).classList.add("sel"); } else sel = -1;
  if (place.page === "digest" && place.anchor && $(place.anchor.id)) {
    const shift = $(place.anchor.id).getBoundingClientRect().top - place.anchor.top;
    window.scrollTo({ top: window.scrollY + shift, behavior: "instant" });
  }
}
async function loadData(keepPlace) {
  const place = keepPlace ? savePlace() : null;
  const before = new Map(LEADS.map(l => [l.id, l]));
  const beforeChecks = CHECKS;
  const d = await Data.load();
  LEADS = d.leads.map(l => ({ ...l, status: l.status || "new" }));
  SOURCES = d.sources;
  RUN = d.run;
  CHECKS = {};
  for (const c of d.checks) { (CHECKS[c.lead_id] = CHECKS[c.lead_id] || {})[c.level + ":" + c.item_index] = c.checked; }
  if (DEMO && keepPlace) {
    // Demo mode saves nothing, so keep what the editor did on this page.
    for (const L of LEADS) { const b = before.get(L.id); if (b) { L.status = b.status; L.status_at = b.status_at; } }
    for (const [id, t] of Object.entries(beforeChecks)) CHECKS[id] = { ...(CHECKS[id] || {}), ...t };
  }
  renderSources(d.run);
  renderRunWarning(d.run);
  renderLeads();
  if (place) restorePlace(place, keepPlace ? new Set(LEADS.filter(l => !before.has(l.id)).map(l => l.id)) : null);
  if (currentPage() === "docket") renderDocket();
  clearNewBanner();
  LOADED = true;
}

// ---------------------------------------------------------------- new leads while the page is open
const POLL_MS = 5 * 60 * 1000;
let pollTimer = null, polling = false;
function newestCreated() {
  let best = null;
  for (const l of LEADS) if (l.created_at && (!best || new Date(l.created_at) > new Date(best))) best = l.created_at;
  return best;
}
async function pollNew() {
  if (!LOADED || polling) return 0;
  polling = true;
  try {
    const newest = newestCreated();
    const have = new Set(LEADS.map(l => l.id));
    const rows = await Data.newSince(newest);
    const fresh = rows.filter(r => !have.has(r.id) && (!newest || new Date(r.created_at) > new Date(newest)));
    if (fresh.length) showNewBanner(fresh.length); else clearNewBanner();
    return fresh.length;
  } catch (e) {
    console.warn("Could not check for new leads:", e.message || e);   // try again at the next check
    return 0;
  } finally { polling = false; }
}
function pollTick() { if (document.visibilityState === "visible") pollNew(); }
function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(pollTick, POLL_MS);
  document.addEventListener("visibilitychange", pollTick);
}
function showNewBanner(n) {
  $("newBannerText").textContent = n === 1 ? "1 new lead." : `${n} new leads.`;
  $("newBanner").classList.add("show");
  document.title = `(${n}) Lead Desk`;
}
function clearNewBanner() {
  $("newBanner").classList.remove("show");
  document.title = BASE_TITLE;
}
async function showNewLeads() {
  try { await loadData(true); toast("New leads added. They have a blue edge."); }
  catch (e) { toast("Could not load the new leads: " + (e.message || e)); }
}

// ---------------------------------------------------------------- "#lead-<id>" links (emails and phone alerts)
async function openDeepLink(hash) {
  const m = /^#lead-(\d+)$/.exec(hash || location.hash);
  if (!m || !LOADED) return false;
  const id = +m[1];
  if (!LEADS.find(l => l.id === id)) {
    let got = null;
    try { got = await Data.leadById(id); }
    catch (e) { toast("Could not open lead " + id + ": " + (e.message || e)); return false; }
    if (!got) { toast("Lead " + id + " was not found. It may have been removed, or this account cannot see it."); return false; }
    if (!LEADS.find(l => l.id === id)) {
      LEADS.push({ ...got.lead, status: got.lead.status || "new" });
      for (const c of got.checks) { (CHECKS[c.lead_id] = CHECKS[c.lead_id] || {})[c.level + ":" + c.item_index] = c.checked; }
      renderLeads();
    }
  }
  jumpTo("lead" + id);
  return true;
}
window.addEventListener("hashchange", () => openDeepLink());

// ---------------------------------------------------------------- Download CSV
// Lead text comes from documents and the AI, so it is untrusted. A cell that
// starts with = + - @ (or a tab or return) could run as a formula in Excel:
// it gets a ' in front. Every field is quoted; the file starts with a UTF-8
// byte order mark so Excel shows accents and the KES sign correctly.
function csvCell(v) {
  let s = String(v ?? "");
  if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return '"' + s.replace(/"/g, '""') + '"';
}
function csvTime(d) {
  if (!d) return "";
  const x = new Date(d), p = n => String(n).padStart(2, "0");
  if (isNaN(x)) return String(d);
  return `${x.getFullYear()}-${p(x.getMonth() + 1)}-${p(x.getDate())} ${p(x.getHours())}:${p(x.getMinutes())}`;
}
const CSV_HEAD = ["Lead ID", "Created", "Status", "Severity", "Source", "Category", "Headline", "Summary", "Quote",
  "Quote verified", "Figures matched", "Figures not found", "Ladder", "Source URL", "Last decision by", "Last decision at"];
function leadsCsv(list) {
  const rows = [CSV_HEAD];
  for (const L of list) {
    const st = ladderState(L);
    const figs = arr(L.figures_checked);
    rows.push([L.id, csvTime(L.created_at), labelFor(L.status), L.severity, L.source_short_name || L.source_name, L.category,
      L.headline, L.summary, L.quote,
      !st.hasQuote ? "No quote" : L.quote_verified ? "Yes" : "No",
      L.figures_ok ? "Yes" : st.l2resolved ? "No (resolved by an editor)" : "No",
      figs.filter(f => !f.found).map(f => f.figure).join("; "),
      `${st.cleared} / 5`, L.doc_url, L.status_by, csvTime(L.status_at)]);
  }
  return "﻿" + rows.map(r => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
}
function csvLeads(which) {
  const list = sortLeads(LEADS);
  return which === "docket" ? list.filter(l => l.status !== "new") : list;
}
function downloadCsv(which) {
  const list = csvLeads(which);
  if (!list.length) { toast(which === "docket" ? "The docket is empty: nothing to download." : "No leads loaded: nothing to download."); return; }
  const blob = new Blob([leadsCsv(list)], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `lead-desk-${which}-${csvTime(new Date()).slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  toast(`Downloaded ${list.length} lead(s). Open the file in Excel or Google Sheets.`);
}

// ---------------------------------------------------------------- notifications on this device (Web Push)
let swReg = null;              // Promise of the service worker registration
function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  swReg = navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(e => { console.warn("Service worker not registered:", e.message || e); return null; });
  // A tap on a notification while the dashboard is open: move to that lead.
  navigator.serviceWorker.addEventListener("message", ev => {
    const d = ev.data || {};
    if (d.type !== "open-lead") return;
    let hash = "";
    try { hash = new URL(d.url, location.href).hash; } catch (e) { return; }
    if (!/^#lead-\d+$/.test(hash)) return;
    if (location.hash === hash) openDeepLink(hash);
    else location.hash = hash;            // fires hashchange, which opens the lead
  });
}
const DEFAULT_PREFS = { email_digest: true, push: true, min_severity: "Low", source_alerts: false };
let PREFS = { ...DEFAULT_PREFS }, prefsReady = false, demoPushOn = false;

function isIOS() {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}
function isInstalled() {
  return navigator.standalone === true || (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
}
function pushSupported() { return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window; }
// The public notification key: the one an administrator made in Settings
// (stored in app_settings), or else the one pasted into config.js.
function vapidPublicKey() {
  const fromSettings = SETTINGS["push.vapid_public_key"];
  if (typeof fromSettings === "string" && fromSettings.trim()) return fromSettings.trim();
  return String(CFG.vapidPublicKey || "").trim();
}
function b64urlBytes(k) {
  return Uint8Array.from(atob(k.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((k.length + 3) % 4)), c => c.charCodeAt(0));
}
function vapidBytes() {
  const k = vapidPublicKey();
  if (!k) return null;
  try {
    const out = b64urlBytes(k);
    return out.length === 65 && out[0] === 4 ? out : "bad";
  } catch (e) { return "bad"; }
}
// After an administrator makes new keys, a device that subscribed with the
// old public key no longer receives anything. Browsers that tell us which
// key a subscription used let us say so plainly.
function subscribedWithOtherKey(sub, key) {
  try {
    const used = sub && sub.options && sub.options.applicationServerKey;
    if (!used || !(key instanceof Uint8Array)) return false;
    const a = new Uint8Array(used);
    return a.length !== key.length || a.some((x, i) => x !== key[i]);
  } catch (e) { return false; }
}
async function currentSubscription() {
  if (!pushSupported() || !swReg) return null;
  const reg = await swReg;
  return reg ? reg.pushManager.getSubscription() : null;
}
function setNotifState(kind, html, canOn, canOff) {
  const el = $("notifState");
  el.className = "notif-state" + (kind ? " " + kind : "");
  el.innerHTML = html;
  $("pushOnBtn").disabled = !canOn;
  $("pushOffBtn").disabled = !canOff;
}
// Every case gets a plain sentence. Order matters: the first that applies wins.
async function renderDeviceState() {
  if (DEMO) {
    return demoPushOn
      ? setNotifState("ok", "<b>Demo mode.</b> Notifications look turned on, but nothing was saved and nothing will be sent.", false, true)
      : setNotifState("", "<b>Demo mode.</b> The buttons work so you can see them. Nothing is saved and nothing will be sent.", true, false);
  }
  const key = vapidBytes();
  if (key === null) return setNotifState("warn", "<b>Your administrator has not finished notification setup.</b> An administrator can do it here in Settings, under Administration: <b>Set up phone alerts</b>. Email choices below still work.", false, false);
  if (key === "bad") return setNotifState("fail", "<b>The notification key does not look right.</b> It should be about 87 characters and start with B. Ask your administrator to press <b>Set up phone alerts</b> in Settings again.", false, false);
  if (isIOS() && !isInstalled()) return setNotifState("warn", "<b>On iPhone and iPad, add Lead Desk to your Home Screen first.</b> In Safari, tap the Share button, then <b>Add to Home Screen</b>. Open Lead Desk from the new icon and come back to this page. This needs iOS 16.4 or later.", false, false);
  if (!pushSupported()) return setNotifState("warn", "<b>This browser cannot show notifications.</b> Try Chrome, Edge or Firefox on a computer or Android phone.", false, false);
  if (Notification.permission === "denied") return setNotifState("fail", "<b>Notifications are blocked for this site in this browser.</b> To undo it: click the padlock or settings icon to the left of the web address, find <b>Notifications</b>, choose <b>Allow</b>, then reload this page. On a phone, look under the browser's Site settings.", false, false);
  let sub = null;
  try { sub = await currentSubscription(); }
  catch (e) { return setNotifState("fail", "Could not check this device: " + esc(e.message || e), true, false); }
  if (!swReg || !(await swReg)) return setNotifState("fail", "<b>This page could not set up its notification helper (service worker).</b> Reload the page. If it keeps happening, the site must be opened over https.", false, false);
  if (sub && subscribedWithOtherKey(sub, key)) return setNotifState("warn", "<b>Your administrator set up phone alerts again.</b> This device still listens with the old key, so nothing arrives. Press <b>Turn on</b> once more.", true, true);
  if (sub) return setNotifState("ok", "<b>Notifications are on for this device.</b>" + (PREFS.push ? "" : " Phone and browser alerts are switched off below, so none will arrive until you switch them on."), false, true);
  setNotifState("", "Notifications are off for this device.", true, false);
}
async function pushOn() {
  $("pushOnBtn").disabled = true;
  try {
    if (DEMO) { demoPushOn = true; toast("Demo mode: nothing was saved"); }
    else await subscribeDevice();
  } catch (e) {
    setNotifState("fail", "Not turned on: " + esc(e.message || e), true, false);
    toast("Not turned on: " + (e.message || e));
    return;
  }
  await renderDeviceState();
}
async function subscribeDevice() {
  const key = vapidBytes();
  if (!key || key === "bad" || !pushSupported()) return;
  const perm = await Notification.requestPermission();
  if (perm !== "granted") { toast(perm === "denied" ? "Notifications were blocked." : "Notifications were not allowed."); return; }
  const reg = await swReg;
  if (!reg) throw new Error("the notification helper (service worker) is not running. Reload the page and try again");
  const opts = { userVisibleOnly: true, applicationServerKey: key };
  // A subscription made with an older key cannot be reused: drop it first.
  const old = await reg.pushManager.getSubscription();
  if (old && subscribedWithOtherKey(old, key)) {
    await Data.removeSubscription(old.endpoint).catch(() => {});
    await old.unsubscribe().catch(() => {});
  }
  let sub = await reg.pushManager.subscribe(opts);
  try {
    await Data.addSubscription(subscriptionRow(sub));
  } catch (e) {
    if (!e || e.code !== "23505") {
      await sub.unsubscribe().catch(() => {});      // keep the device and the database in step
      throw e;                                      // 23514 (device limit) and others: the database's own words
    }
    // 23505: this browser's address is already registered. If it is this
    // editor's own row, all is well. If not (another editor on a shared
    // computer did not sign out), drop the address and ask for a new one.
    let mine = false;
    try { mine = await Data.ownsSubscription(sub.endpoint); } catch (e2) { mine = false; }
    if (!mine) {
      await sub.unsubscribe().catch(() => {});
      sub = await reg.pushManager.subscribe(opts);
      try { await Data.addSubscription(subscriptionRow(sub)); }
      catch (e3) {
        await sub.unsubscribe().catch(() => {});
        if (e3 && e3.code === "23505") throw new Error("this browser is still registered to another editor's account. Ask them to sign in here and turn notifications off, then try again");
        throw e3;
      }
    }
  }
  toast("Notifications are on for this device.");
}
function subscriptionRow(sub) {
  const j = sub.toJSON();
  return { endpoint: j.endpoint || sub.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth, user_agent: navigator.userAgent.slice(0, 300) };
}
async function pushOff() {
  $("pushOffBtn").disabled = true;
  let stopped = false;
  try {
    if (DEMO) { demoPushOn = false; toast("Demo mode: nothing was saved"); }
    else {
      const sub = await currentSubscription();
      if (sub) {
        const endpoint = sub.endpoint;
        await sub.unsubscribe();
        stopped = true;
        await Data.removeSubscription(endpoint);
        toast("Notifications are off for this device.");
      }
    }
  } catch (e) {
    toast("Not fully turned off: " + (e.message || e));
    if (stopped) setNotifState("fail", "This device stopped listening, but the database said: " + esc(e.message || e) +
      ". The morning run removes devices that no longer listen, so no alerts will arrive here.", true, false);
    else setNotifState("fail", "Not turned off: " + esc(e.message || e), false, true);
    return;
  }
  await renderDeviceState();
}
function renderPrefs() {
  for (const [id, k] of [["prefEmail", "email_digest"], ["prefPush", "push"], ["prefSrc", "source_alerts"]]) {
    $(id).classList.toggle("on", !!PREFS[k]);
    $(id).setAttribute("aria-checked", PREFS[k] ? "true" : "false");
    $(id).disabled = !prefsReady;
  }
  $("prefSev").value = PREFS.min_severity;
  $("prefSev").disabled = !prefsReady;
}
function prefMsg(text, fail) { const el = $("prefMsg"); el.textContent = text; el.classList.toggle("fail", !!fail); }
async function savePrefs(prev) {
  renderPrefs();
  try {
    await Data.savePrefs(PREFS);
    prefMsg(DEMO ? "Demo mode: nothing was saved." : "Saved.");
  } catch (e) {
    PREFS = prev;
    renderPrefs();
    prefMsg("Not saved: " + (e.message || e), true);
    toast("Not saved: " + (e.message || e));
  }
  renderDeviceState();
}
function togglePref(k) {
  if (!prefsReady) return;
  const prev = { ...PREFS };
  PREFS[k] = !PREFS[k];
  return savePrefs(prev);
}
function setSeverityPref(v) {
  if (!prefsReady || !["High", "Medium", "Low"].includes(v)) return;
  const prev = { ...PREFS };
  PREFS.min_severity = v;
  return savePrefs(prev);
}
async function initNotifications() {
  prefsReady = false;
  renderPrefs();
  await loadAppSettings();
  try {
    const row = await Data.prefs();
    PREFS = { ...DEFAULT_PREFS, ...(row || {}) };
    prefsReady = true;
    prefMsg(DEMO ? "Demo mode: changes here are not saved." : row ? "" : "These are the standard choices. Change any of them to save your own.");
  } catch (e) {
    prefMsg("Could not load your notification choices: " + (e.message || e) +
      ". Your administrator may need to run the latest supabase/schema.sql in Supabase.", true);
  }
  renderPrefs();
  await renderDeviceState();
}

// ---------------------------------------------------------------- Settings > Administration
// Only administrators see these cards, and the database checks it again on
// every call (is_admin, set_secret, set_setting, add_editor ...): hiding a
// card is a convenience, not the protection.
//
// Keys are WRITE-ONLY. A pasted key goes to the database once (set_secret)
// and is never read back: afterwards the page only knows its last four
// characters (secret_status). It is never logged, the box is emptied as soon
// as it is saved, and error messages are scrubbed of it.
let SETTINGS = {};             // app_settings, key -> value (any editor may read)
let ADMIN = false;
const AS = { providers: [], secrets: {}, status: {}, editors: [] };
const EMAIL_RE = /^[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+$/;

// Invented examples for demo mode, so the public try-out link shows every
// card working. Nothing here is real and nothing is saved.
const DEMO_ADMIN = {
  settings: {
    "ai.provider_order": ["gemini", "anthropic"], "ai.models": { anthropic: "claude-haiku-5-5" }, "ai.max_calls_per_run": 20,
    "email.smtp_host": "smtp.gmail.com", "email.smtp_port": 587, "email.smtp_user": "desk@example.org",
    "email.smtp_from": "desk@example.org", "email.alert_email": "news.editor@example.org",
    "contact_email": "desk@example.org",
  },
  secrets: [
    { name: "GEMINI_API_KEY", hint: "Q7xe", updated_by: "a***@example.org", updated_at: "2026-12-01T07:12:00Z" },
    { name: "SMTP_PASSWORD", hint: "wxyz", updated_by: "a***@example.org", updated_at: "2026-12-01T07:15:00Z" },
  ],
  status: [
    { name: "gemini", ok: true, message: "Answered every request in the last morning run.", checked_at: "2026-12-02T06:21:00Z" },
    { name: "anthropic", ok: false, message: "No key yet, so the run skipped it.", checked_at: "2026-12-02T06:21:00Z" },
  ],
  providers: [
    { id: "gemini", label: "Google Gemini", key_name: "GEMINI_API_KEY", key_url: "https://aistudio.google.com/", models: ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-3.6-flash"], free: true,
      notes: "Free plan. Google may let its staff read what you send on the free plan, so use it for public documents only." },
    { id: "anthropic", label: "Anthropic Claude", key_name: "ANTHROPIC_API_KEY", key_url: "https://platform.claude.com/settings/keys", models: ["claude-haiku-5-5", "claude-sonnet-5-5"], free: false,
      notes: "Paid, from USD 5 of credit. Haiku costs about USD 3 to 5 a month at full use." },
    { id: "openai", label: "OpenAI", key_name: "OPENAI_API_KEY", key_url: "https://platform.openai.com/api-keys", models: [], free: false, notes: "Paid." },
    { id: "openrouter", label: "OpenRouter", key_name: "OPENROUTER_API_KEY", key_url: "https://openrouter.ai/settings/keys", models: [], free: true,
      notes: "Some models are free, with a small daily limit." },
    { id: "groq", label: "Groq", key_name: "GROQ_API_KEY", key_url: "https://console.groq.com/keys", models: [], free: true,
      notes: "Free plan, but its limits are too small for long documents." },
    { id: "custom", label: "Other (OpenAI-compatible)", key_name: "CUSTOM_AI_KEY", key_url: "", models: [], free: false,
      notes: "Any AI service that works like OpenAI's. Type its web address and the model name." },
  ],
  editors: [
    { email: "a.editor@example.org", name: "Amina (invented)", newsroom: "Demo desk", is_admin: true, added_at: "2026-11-19T08:00:00Z",
      invite_state: "active", invite_error: null, last_sign_in_at: "2026-12-02T07:02:00Z" },
    { email: "reporter.one@example.org", name: "Brian (invented)", newsroom: "Demo desk", is_admin: false, added_at: "2026-12-01T09:00:00Z",
      invite_state: "sent", invite_error: null, last_sign_in_at: null },
    { email: "intern@example.org", name: "Wanjiru (invented)", newsroom: "Demo desk", is_admin: false, added_at: "2026-12-02T08:30:00Z",
      invite_state: "pending", invite_error: "the Supabase secret key is not saved yet", last_sign_in_at: null },
  ],
};

const AdminData = {
  async isAdmin() {
    if (DEMO) return true;
    const { data, error } = await db.rpc("is_admin");
    return !error && data === true;
  },
  async settings() {
    if (DEMO) return JSON.parse(JSON.stringify(DEMO_ADMIN.settings));
    const { data, error } = await db.from("app_settings").select("key,value");
    if (error) throw error;
    const out = {};
    for (const r of data || []) out[r.key] = r.value;
    return out;
  },
  async load() {
    if (DEMO) return JSON.parse(JSON.stringify({ providers: DEMO_ADMIN.providers, secrets: DEMO_ADMIN.secrets, status: DEMO_ADMIN.status, editors: DEMO_ADMIN.editors }));
    const [p, s, c, e] = await Promise.all([
      db.from("ai_providers").select("id,label,key_name,key_url,models,free,notes").order("position"),
      db.rpc("secret_status"),
      db.from("connection_status").select("name,ok,message,checked_at"),
      db.rpc("editor_list"),
    ]);
    for (const r of [p, s, c, e]) if (r.error) throw r.error;
    return { providers: p.data || [], secrets: s.data || [], status: c.data || [], editors: e.data || [] };
  },
  async secrets() {
    if (DEMO) return JSON.parse(JSON.stringify(DEMO_ADMIN.secrets));
    const { data, error } = await db.rpc("secret_status");
    if (error) throw error;
    return data || [];
  },
  async editors() {
    if (DEMO) return JSON.parse(JSON.stringify(DEMO_ADMIN.editors));
    const { data, error } = await db.rpc("editor_list");
    if (error) throw error;
    return data || [];
  },
  async setSecret(name, value) {
    if (DEMO) {
      DEMO_ADMIN.secrets = DEMO_ADMIN.secrets.filter(x => x.name !== name)
        .concat({ name, hint: String(value).slice(-4), updated_by: "you (demo)", updated_at: new Date().toISOString() });
      return;
    }
    const { error } = await db.rpc("set_secret", { p_name: name, p_value: value });
    if (error) throw error;
  },
  async clearSecret(name) {
    if (DEMO) { DEMO_ADMIN.secrets = DEMO_ADMIN.secrets.filter(x => x.name !== name); return; }
    const { error } = await db.rpc("clear_secret", { p_name: name });
    if (error) throw error;
  },
  async setSetting(key, value) {
    if (DEMO) { DEMO_ADMIN.settings[key] = JSON.parse(JSON.stringify(value)); return; }
    const { error } = await db.rpc("set_setting", { p_key: key, p_value: value });
    if (error) throw error;
  },
  async addEditor(email, name, admin) {
    if (DEMO) {
      DEMO_ADMIN.editors.push({ email, name, newsroom: "Demo desk", is_admin: admin, added_at: new Date().toISOString(),
        invite_state: "pending", invite_error: null, last_sign_in_at: null });
      return;
    }
    const { error } = await db.rpc("add_editor", { p_email: email, p_name: name, p_admin: admin });
    if (error) throw error;
  },
  async removeEditor(email) {
    if (DEMO) {
      const e = DEMO_ADMIN.editors.find(x => x.email === email);
      if (e && e.is_admin && DEMO_ADMIN.editors.filter(x => x.is_admin).length === 1) throw new Error("Lead Desk needs at least one administrator. Make someone else an administrator first");
      DEMO_ADMIN.editors = DEMO_ADMIN.editors.filter(x => x.email !== email);
      return;
    }
    const { error } = await db.rpc("remove_editor", { p_email: email });
    if (error) throw error;
  },
  async setAdmin(email, admin) {
    if (DEMO) {
      const e = DEMO_ADMIN.editors.find(x => x.email === email);
      if (!admin && DEMO_ADMIN.editors.filter(x => x.is_admin).length === 1 && e && e.is_admin) throw new Error("Lead Desk needs at least one administrator. Make someone else an administrator first");
      if (e) e.is_admin = admin;
      return;
    }
    const { error } = await db.rpc("set_admin", { p_email: email, p_admin: admin });
    if (error) throw error;
  },
};

// app_settings is read once per page (phone alerts need the public key) and
// shared by the notification card and the administrator cards.
let settingsLoad = null;
function loadAppSettings(force) {
  if (!settingsLoad || force) {
    settingsLoad = AdminData.settings().then(s => { SETTINGS = s || {}; })
      .catch(e => { console.warn("Could not read app_settings:", e.message || e); });
  }
  return settingsLoad;
}

// ---- small helpers
function errText(e) { return String((e && (e.message || e.error_description || e.msg)) || e || "unknown error").replace(/\.$/, ""); }
function hideValue(text, value) { return value && value.length >= 4 ? String(text).split(value).join("[hidden]") : String(text); }
function domId(s) { return String(s).replace(/[^A-Za-z0-9_-]/g, "_"); }
function demoSuffix() { return DEMO ? " Demo mode: nothing was saved." : ""; }
function admMsg(id, text, fail) { const el = $(id); if (!el) return; el.textContent = text; el.classList.toggle("fail", !!fail); }
function secretLine(sec) {
  return `Saved · ends in …${esc(sec.hint || "????")} · by ${esc(sec.updated_by || "an administrator")} · ${esc(fmtDate(sec.updated_at))}`;
}
// Keys and tokens never contain spaces; a password might.
function secretProblem(value, allowSpaces) {
  const v = String(value || "").trim();
  if (!v) return "Paste it into the box first.";
  if (!allowSpaces && /\s/.test(v)) return "There is a space or a line break in the middle of it. Copy it again from the provider's page.";
  if (v.length > 1000) return "That is too long. Copy only the key itself.";
  return "";
}
async function refreshSecrets() {
  try { AS.secrets = Object.fromEntries((await AdminData.secrets()).map(x => [x.name, x])); }
  catch (e) { /* the saved line may be out of date; the next reload fixes it */ }
}
async function refreshEditors() {
  try { AS.editors = await AdminData.editors(); } catch (e) { /* shown at the next reload */ }
}

// ---- confirm dialog (Promise of true/false)
let confirmResolve = null;
function confirmDialog(title, text, yes) {
  $("confirmTitle").textContent = title;
  $("confirmText").textContent = text;
  $("confirmYes").textContent = yes || "Yes";
  openModal("confirmModal");
  setTimeout(() => $("confirmNo").focus(), 0);
  return new Promise(res => { confirmResolve = res; });
}
function confirmAnswer(ok) {
  closeModal("confirmModal");
  const r = confirmResolve;
  confirmResolve = null;
  if (r) r(!!ok);
}

// ---- secret field used by the email, Telegram and testers cards
function secretFieldHtml(name, label, hint, msgId) {
  const sec = AS.secrets[name], sid = domId(name);
  return `<div class="field" id="fld-${sid}"><label for="sec-${sid}">${esc(label)} <span class="k">· ${esc(name)}</span></label>
    <div class="field-row"><input class="inp" type="password" id="sec-${sid}" autocomplete="off" autocapitalize="off" spellcheck="false"
      placeholder="${sec ? "Paste a new one to replace it" : "Paste it here"}" data-enter="saveSec-${sid}">
    <button class="savebtn" id="saveSec-${sid}" data-act="save-secret" data-secret="${esc(name)}" data-msg="${esc(msgId)}">Save</button>
    <button class="btn" data-act="clear-secret" data-secret="${esc(name)}" data-msg="${esc(msgId)}" ${sec ? "" : "disabled"}>Clear</button></div>
    <div class="key-state${sec ? " saved" : ""}">${sec ? secretLine(sec) : "Not saved here."}</div>${hint ? `<div class="ai-note">${hint}</div>` : ""}</div>`;
}
const SECRET_LABELS = {
  SMTP_PASSWORD: ["Email password", "For Gmail, the 16-character app password, not your normal password."],
  TELEGRAM_BOT_TOKEN: ["Bot token", ""],
  SUPABASE_SECRET_KEY: ["Supabase secret key", "Needed to create each tester's sign-in. In Supabase: Project Settings, then API Keys. It starts with sb_secret_."],
};
function rerenderSecretField(name, msgId) {
  const el = $("fld-" + domId(name));
  const [label, hint] = SECRET_LABELS[name] || [name, ""];
  if (el) el.outerHTML = secretFieldHtml(name, label, esc(hint), msgId);
}
async function saveSecret(name, msgId) {
  if (!SECRET_LABELS[name]) return;
  const box = $("sec-" + domId(name));
  const problem = secretProblem(box.value, name === "SMTP_PASSWORD");
  if (problem) { admMsg(msgId, problem, true); return; }
  const value = box.value.trim();
  try { await AdminData.setSecret(name, value); }
  catch (e) { admMsg(msgId, "Not saved: " + hideValue(errText(e), value) + ".", true); return; }
  box.value = "";
  await refreshSecrets();
  rerenderSecretField(name, msgId);
  admMsg(msgId, SECRET_LABELS[name][0] + " saved. Only its last four characters are shown from now on." + demoSuffix());
}
async function clearSecret(name, msgId) {
  if (!SECRET_LABELS[name]) return;
  const label = SECRET_LABELS[name][0];
  if (!(await confirmDialog(`Remove the ${label.toLowerCase()}?`, `It is deleted from the database. If the same value is also in GitHub Secrets, the morning run uses that one instead.`, "Remove it"))) return;
  try { await AdminData.clearSecret(name); }
  catch (e) { admMsg(msgId, "Not removed: " + errText(e) + ".", true); return; }
  await refreshSecrets();
  rerenderSecretField(name, msgId);
  admMsg(msgId, label + " removed." + demoSuffix());
}
async function saveOneSetting(key, value, msgId, done) {
  try { await AdminData.setSetting(key, value); }
  catch (e) { admMsg(msgId, "Not saved: " + errText(e) + ".", true); return false; }
  SETTINGS[key] = value;
  admMsg(msgId, done + demoSuffix());
  return true;
}

// ---- AI card
function provById(id) { return AS.providers.find(p => p.id === id); }
function orderList() { return [...new Set(arr(SETTINGS["ai.provider_order"]))].filter(id => provById(id)); }
function hasKey(p) { return !!(p && AS.secrets[p.key_name]); }
function connStatus(p) {
  for (const k of [p.id, "ai." + p.id, "ai:" + p.id, p.key_name]) if (AS.status[k]) return AS.status[k];
  return null;
}
function orderSentenceHtml() {
  const ids = orderList(), withKey = ids.filter(id => hasKey(provById(id)));
  const lab = id => esc(provById(id).label);
  let main;
  if (withKey.length) {
    const n = withKey.map(lab);
    main = `Lead Desk will try ${n[0]} first${n.length > 1 ? ", then " + n.slice(1).join(", then ") : ""}.`;
  } else if (ids.length) {
    main = "None of the AI services in the order has a key saved here. The morning run works only if the keys are in GitHub Secrets.";
  } else {
    main = "No AI is chosen yet. Paste a key below and press Save key: Gemini has a free plan.";
  }
  const skipped = ids.filter(id => !withKey.includes(id));
  const one = skipped.length === 1;
  const skip = withKey.length && skipped.length
    ? `<p class="ai-skip">${skipped.map(lab).join(" and ")} ${one ? "is" : "are"} in the order but ${one ? "has" : "have"} no key saved here, so the run skips ${one ? "it" : "them"} unless the key is in GitHub Secrets.</p>` : "";
  return `<p class="ai-order" id="aiOrder">${main}</p>${skip}`;
}
function aiRowHtml(p, pos, total) {
  const id = esc(p.id), sid = domId(p.id), sec = AS.secrets[p.key_name];
  const models = arr(p.models).map(String).filter(Boolean);
  const cur = obj(SETTINGS["ai.models"])[p.id] || models[0] || "";
  const other = !models.length || (!!cur && !models.includes(cur));
  const opts = models.map((m, i) => `<option value="${esc(m)}"${!other && m === cur ? " selected" : ""}>${esc(m)}${i === 0 ? " (standard)" : ""}</option>`).join("")
    + `<option value="__other"${other ? " selected" : ""}>Other model…</option>`;
  const st = connStatus(p);
  // A service that is neither in the order nor has a key shows only what is
  // needed to start using it: the key box. Model and status appear once it is in use.
  const inUse = pos >= 0 || !!sec;
  const link = p.key_url && safeUrl(p.key_url) !== "#" ? `<a class="getkey" href="${esc(safeUrl(p.key_url))}" target="_blank" rel="noopener">Get a key</a>` : "";
  const base = p.id === "custom" ? `<div class="field"><label for="aiBaseUrl">Web address of the service <span class="k">· base URL</span></label>
      <div class="field-row"><input class="inp" type="url" id="aiBaseUrl" value="${esc(SETTINGS["ai.custom_base_url"] || "")}" placeholder="https://api.example.com/v1" autocomplete="off" spellcheck="false" data-enter="saveBase">
      <button class="btn" id="saveBase" data-act="save-base">Save address</button></div>
      <div class="ai-note">The service's own instructions give this address. It usually ends in /v1.${baseHost() ? ` Its key goes to <b>${esc(baseHost())}</b>.` : ""}</div></div>` : "";
  return `<div class="ai-row" data-provider="${id}">
    <div class="ai-head">
      <span class="ai-pos${pos < 0 ? " off" : ""}" title="${pos < 0 ? "Not in the order" : "Place in the order"}">${pos < 0 ? "–" : pos + 1}</span>
      <span class="ai-name">${esc(p.label)}</span><span class="cost${p.free ? "" : " paid"}">${p.free ? "Free" : "Paid"}</span>
      ${pos < 0 ? '<span class="ai-where">Not in use</span>' : ""}${link}
      <span class="ai-move">
        <button class="btn sm" data-act="first" data-id="${id}" ${pos === 0 ? "disabled" : ""}>Use this first</button>
        <button class="btn icon" data-act="up" data-id="${id}" aria-label="Move ${esc(p.label)} up" ${pos <= 0 ? "disabled" : ""}>↑</button>
        <button class="btn icon" data-act="down" data-id="${id}" aria-label="Move ${esc(p.label)} down" ${pos < 0 || pos === total - 1 ? "disabled" : ""}>↓</button>
      </span>
    </div>
    ${p.notes ? `<p class="ai-note">${esc(p.notes)}</p>` : ""}
    <div class="field"><label for="key-${sid}">${esc(p.label)} key <span class="k">· ${esc(p.key_name)}</span></label>
      <div class="field-row"><input class="inp" type="password" id="key-${sid}" autocomplete="off" autocapitalize="off" spellcheck="false"
        placeholder="${sec ? "Paste a new key to replace it" : "Paste the key here"}" data-enter="saveKey-${sid}">
      <button class="savebtn" id="saveKey-${sid}" data-act="save-key" data-id="${id}">Save key</button>
      <button class="btn" data-act="clear-key" data-id="${id}" ${sec ? "" : "disabled"}>Clear</button></div>
      <div class="key-state${sec ? " saved" : ""}">${sec ? secretLine(sec) : "No key saved here."}</div></div>
    ${base}
    ${inUse ? `<div class="field"><label for="model-${sid}">Model</label>
      <div class="field-row"><select class="inp" id="model-${sid}" data-act="model" data-id="${id}">${opts}</select>
      <input class="inp" type="text" id="modelOther-${sid}" placeholder="Type the exact model name" value="${other ? esc(cur) : ""}" ${other ? "" : "hidden"} autocomplete="off" spellcheck="false" data-enter="saveModel-${sid}">
      <button class="btn" id="saveModel-${sid}" data-act="save-model" data-id="${id}" ${other ? "" : "hidden"}>Save model</button></div></div>
    ${st ? `<div class="conn ${st.ok ? "ok" : "fail"}"><span>Last run: ${esc(st.message || (st.ok ? "working" : "not working"))}</span><time>${esc(fmtDateTime(st.checked_at))}</time></div>`
         : `<div class="conn"><span>Not used by a morning run yet.</span></div>`}` : ""}
  </div>`;
}
function renderAiCard() {
  const order = orderList();
  const shown = order.map(provById).concat(AS.providers.filter(p => !order.includes(p.id)));
  const max = SETTINGS["ai.max_calls_per_run"];
  $("admAi").innerHTML = `<div class="sc-h">AI<span class="file">Which AI writes the leads, and its back-ups</span></div>
    <div class="sc-b">
      ${orderSentenceHtml()}
      <p class="sc-note">Paste a key and press Save key: that is all. Lead Desk asks the first service in the order. If it fails or runs out of free requests, the run moves to the next one. A saved key cannot be read back, not even by you: only its last four characters are shown.</p>
      ${shown.map(p => aiRowHtml(p, order.indexOf(p.id), order.length)).join("") || '<p class="sc-note">The list of AI services did not load.</p>'}
      <div class="field ai-row"><label for="aiMaxCalls">Most AI calls per morning run</label>
        <div class="field-row"><input class="inp num" type="number" id="aiMaxCalls" min="1" max="100" step="1" value="${esc(max ?? "")}" placeholder="20" data-enter="saveMax">
        <button class="btn" id="saveMax" data-act="save-max">Save</button></div>
        <div class="ai-note">Free plans allow only a few requests a day. After this many in one run, Lead Desk stops asking the AI and keeps the remaining documents for the next morning. Any number from 1 to 100. Empty means the safe standard of 20.</div></div>
      <div class="adm-msg" id="aiMsg" role="status"></div>
    </div>`;
}
async function saveOrder(ids) {
  await AdminData.setSetting("ai.provider_order", ids);
  SETTINGS["ai.provider_order"] = ids.slice();
}
async function aiSaveKey(id) {
  const p = provById(id);
  if (!p) return;
  const box = $("key-" + domId(id));
  const problem = secretProblem(box.value, false);
  if (problem) { admMsg("aiMsg", problem, true); return; }
  const value = box.value.trim();
  try { await AdminData.setSecret(p.key_name, value); }
  catch (e) { admMsg("aiMsg", "Not saved: " + hideValue(errText(e), value) + ".", true); return; }
  box.value = "";
  // One paste is enough: a provider not yet in the order joins at the end.
  let note = "", fail = false;
  const order = orderList();
  if (!order.includes(p.id)) {
    try { await saveOrder([...order, p.id]); note = order.length ? ` ${p.label} is added to the order as back-up number ${order.length + 1}.` : ` ${p.label} is now first in the order.`; }
    catch (e) { note = ` But it could not be added to the order: ${errText(e)}.`; fail = true; }
  }
  await refreshSecrets();
  renderAiCard();
  admMsg("aiMsg", `${p.label} key saved.${note}${demoSuffix()}`, fail);
}
async function aiClearKey(id) {
  const p = provById(id);
  if (!p) return;
  if (!(await confirmDialog(`Remove the ${p.label} key?`, `Lead Desk stops using ${p.label} at once. If another service with a key is in the order, the next run uses that one.`, "Remove the key"))) return;
  try { await AdminData.clearSecret(p.key_name); }
  catch (e) { admMsg("aiMsg", "Not removed: " + errText(e) + ".", true); return; }
  await refreshSecrets();
  renderAiCard();
  admMsg("aiMsg", `${p.label} key removed.${demoSuffix()}`);
}
async function aiMove(id, how) {
  let ids = orderList();
  const i = ids.indexOf(id);
  if (how === "first") ids = [id, ...ids.filter(x => x !== id)];
  else {
    const j = how === "up" ? i - 1 : i + 1;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
  }
  try { await saveOrder(ids); }
  catch (e) { admMsg("aiMsg", "Order not saved: " + errText(e) + ".", true); return; }
  renderAiCard();
  admMsg("aiMsg", "Order saved." + demoSuffix());
  const again = document.querySelector(`#admAi [data-act="${how}"][data-id="${CSS.escape(id)}"]:not(:disabled)`);
  if (again) again.focus();
}
function aiModelChange(id, sel) {
  const sid = domId(id), other = sel.value === "__other";
  $("modelOther-" + sid).hidden = !other;
  $("saveModel-" + sid).hidden = !other;
  if (other) { $("modelOther-" + sid).focus(); return; }
  return saveModel(id, sel.value);
}
async function saveModel(id, model) {
  const p = provById(id);
  model = String(model || "").trim();
  if (!p) return;
  if (!model || /\s/.test(model) || model.length > 200) { admMsg("aiMsg", "Type the model name exactly as the provider writes it, without spaces.", true); return; }
  const next = { ...obj(SETTINGS["ai.models"]), [id]: model };
  if (await saveOneSetting("ai.models", next, "aiMsg", `${p.label} will use ${model}.`)) {
    renderAiCard();
    admMsg("aiMsg", `${p.label} will use ${model}.${demoSuffix()}`);
  }
}
// Same rule as set_setting: https://, a plain host (no user@), optional port and path.
const BASE_URL_RE = /^https:\/\/[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:[0-9]{1,5})?(\/[A-Za-z0-9._~%\/-]*)?$/;
function baseHost() {
  const v = String(SETTINGS["ai.custom_base_url"] || "");
  return BASE_URL_RE.test(v) ? v.replace(/^https:\/\//, "").split(/[/:]/)[0] : "";
}
async function saveBaseUrl() {
  const v = $("aiBaseUrl").value.trim();
  if (!BASE_URL_RE.test(v) || v.length > 300) { admMsg("aiMsg", "The address must start with https:// and be a plain web address (no spaces, no @).", true); return; }
  const changed = String(SETTINGS["ai.custom_base_url"] || "") !== v;
  if (await saveOneSetting("ai.custom_base_url", v, "aiMsg", "Address saved.")) {
    if (changed) {           // the database forgets the key when the address changes: paste it again
      await refreshSecrets();
      renderAiCard();
      admMsg("aiMsg", `Address saved. Its key goes to ${baseHost()}. Paste the key for this service again.${demoSuffix()}`);
    }
  }
}
async function saveMaxCalls() {
  const n = Number($("aiMaxCalls").value);
  if (!Number.isInteger(n) || n < 1 || n > 100) { admMsg("aiMsg", "Type a whole number from 1 to 100.", true); return; }
  await saveOneSetting("ai.max_calls_per_run", n, "aiMsg", `Saved: at most ${n} AI calls per morning run.`);
}

// ---- email card
const EMAIL_FIELDS = [
  ["email.smtp_host", "Mail server", "SMTP host", "text", "smtp.gmail.com"],
  ["email.smtp_port", "Port", "usually 587", "number", "587"],
  ["email.smtp_user", "Sign-in name", "usually the email address", "email", "desk@yournewsroom.co.ke"],
  ["email.smtp_from", "Send from", "the address people see", "email", "desk@yournewsroom.co.ke"],
  ["email.alert_email", "Who gets the alerts", "when a run fails; separate several with commas", "text", "editor@yournewsroom.co.ke"],
];
function renderEmailCard() {
  const f = ([key, label, k, type, ph]) => `<div class="field"><label for="set-${domId(key)}">${esc(label)} <span class="k">· ${esc(k)}</span></label>
    <input class="inp" style="width:100%" type="${type}" id="set-${domId(key)}" value="${esc(SETTINGS[key] ?? "")}" placeholder="${esc(ph)}" autocomplete="off" spellcheck="false"${type === "number" ? ' min="1" max="65535"' : ""}></div>`;
  $("admEmail").innerHTML = `<div class="sc-h">Email<span class="file">The morning digest and alerts are sent from this account</span></div>
    <div class="sc-b">
      <div class="howto"><b>Using Gmail?</b> Press <b>Use Gmail</b>, then make an app password at <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">myaccount.google.com/apppasswords</a> and paste it as the password below.<br>Google offers app passwords only when 2-Step Verification is on for that account.</div>
      <button class="btn sm" data-act="gmail">Use Gmail</button>
      ${EMAIL_FIELDS.map(f).join("")}
      <div class="field"><button class="savebtn" data-act="save-email">Save email settings</button></div>
      ${secretFieldHtml("SMTP_PASSWORD", SECRET_LABELS.SMTP_PASSWORD[0], esc(SECRET_LABELS.SMTP_PASSWORD[1]), "emailMsg")}
      <div class="adm-msg" id="emailMsg" role="status"></div>
    </div>`;
}
function gmailPreset() {
  $("set-" + domId("email.smtp_host")).value = "smtp.gmail.com";
  $("set-" + domId("email.smtp_port")).value = "587";
  admMsg("emailMsg", "Gmail's server is filled in. Type the Gmail address as the sign-in name, press Save email settings, then paste the app password.");
}
async function saveEmail() {
  const changes = [];
  for (const [key, label] of EMAIL_FIELDS) {
    let v = $("set-" + domId(key)).value.trim();
    if (!v) continue;                              // empty: GitHub's value (if any) is used
    if (key === "email.smtp_port") {
      v = Number(v);
      if (!Number.isInteger(v) || v < 1 || v > 65535) { admMsg("emailMsg", "The port must be a whole number, usually 587.", true); return; }
    } else if (key === "email.smtp_host" && !/^[A-Za-z0-9.-]+$/.test(v)) { admMsg("emailMsg", "The mail server looks wrong: letters, numbers, dots and dashes only, like smtp.gmail.com.", true); return; }
    else if (key === "email.alert_email" && !v.split(",").map(x => x.trim()).every(x => EMAIL_RE.test(x))) { admMsg("emailMsg", "Who gets the alerts: type email addresses separated by commas.", true); return; }
    else if (key === "email.smtp_from" && !/@/.test(v)) { admMsg("emailMsg", "Send from must contain an email address.", true); return; }
    else if (key === "email.smtp_user" && /\s/.test(v)) { admMsg("emailMsg", "The sign-in name has a space in it.", true); return; }
    if (String(SETTINGS[key] ?? "") !== String(v)) changes.push([key, v, label]);
  }
  if (!changes.length) { admMsg("emailMsg", "Nothing changed."); return; }
  for (const [key, v] of changes) {
    try { await AdminData.setSetting(key, v); SETTINGS[key] = v; }
    catch (e) { admMsg("emailMsg", "Not saved: " + errText(e) + ".", true); return; }
  }
  const moved = changes.some(c => ["email.smtp_host", "email.smtp_port", "email.smtp_user"].includes(c[0]));
  if (moved) {               // the database forgets the password when the server or sign-in changes
    await refreshSecrets();
    rerenderSecretField("SMTP_PASSWORD", "emailMsg");
  }
  admMsg("emailMsg", "Saved: " + changes.map(c => c[2].toLowerCase()).join(", ") + "."
    + (moved && !AS.secrets.SMTP_PASSWORD ? " Paste the email password again: it is only sent to the server it was saved with." : "")
    + demoSuffix());
}

// ---- Telegram card
function renderTgCard() {
  $("admTg").innerHTML = `<div class="sc-h">Telegram<span class="file">Optional: the digest in a Telegram group too</span></div>
    <div class="sc-b">
      <div class="howto">In Telegram, message <b>@BotFather</b> to make a bot and copy its token.<br>Add the bot to your newsroom group, then type the group's chat id below: a number that starts with a minus sign, such as -123456789 (larger groups: -100…).</div>
      ${secretFieldHtml("TELEGRAM_BOT_TOKEN", SECRET_LABELS.TELEGRAM_BOT_TOKEN[0], "", "tgMsg")}
      <div class="field"><label for="tgChat">Chat id <span class="k">· telegram.chat_id</span></label>
        <div class="field-row"><input class="inp" type="text" id="tgChat" value="${esc(SETTINGS["telegram.chat_id"] ?? "")}" placeholder="-123456789" autocomplete="off" spellcheck="false" data-enter="saveChat">
        <button class="btn" id="saveChat" data-act="save-chat">Save</button></div></div>
      <div class="adm-msg" id="tgMsg" role="status"></div>
    </div>`;
}
async function saveChat() {
  const v = $("tgChat").value.trim();
  if (!/^-?\d{3,20}$/.test(v) && !/^@[A-Za-z0-9_]{4,64}$/.test(v)) { admMsg("tgMsg", "The chat id is a number like -123456789, minus sign included (or @name for a public channel).", true); return; }
  await saveOneSetting("telegram.chat_id", v, "tgMsg", "Chat id saved.");
}

// ---- phone and browser alerts (administrator part)
function b64url(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
// The same format as tools/keys.html: public = the 65-byte uncompressed point,
// private = the JWK "d" value, both base64url without padding.
async function makeVapidPair() {
  const subtle = window.crypto && window.crypto.subtle;
  if (!subtle) throw new Error("this browser cannot make keys here (it needs a secure https page)");
  const pair = await subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const jwk = await subtle.exportKey("jwk", pair.privateKey);
  const raw = new Uint8Array(await subtle.exportKey("raw", pair.publicKey));
  if (raw.length !== 65 || raw[0] !== 4 || !jwk.d) throw new Error("unexpected key shape");
  return { pub: b64url(raw), priv: jwk.d.replace(/=+$/, "") };
}
function renderPushAdmCard() {
  const pub = typeof SETTINGS["push.vapid_public_key"] === "string" ? SETTINGS["push.vapid_public_key"] : "";
  const priv = AS.secrets.VAPID_PRIVATE_KEY;
  const state = pub && priv ? `<div class="notif-state ok"><b>Phone alerts are set up.</b> Public key ends in …${esc(pub.slice(-6))}. Private key ${secretLine(priv).replace(/^Saved/, "saved")}.</div>`
    : pub || priv ? `<div class="notif-state warn"><b>Only half set up.</b> The ${pub ? "private" : "public"} key is missing. Press the button to make a new matching pair.</div>`
    : `<div class="notif-state"><b>Not set up yet.</b> Press the button: this browser makes a matching pair of keys and saves them. It takes a second.${CFG.vapidPublicKey ? " config.js has a public key from tools/keys.html; keys made here replace it." : ""}</div>`;
  $("admPush").innerHTML = `<div class="sc-h">Phone and browser alerts<span class="file">The keys that let Lead Desk send alerts</span></div>
    <div class="sc-b">
      ${state}
      <button class="savebtn" data-act="vapid">${pub || priv ? "Set up phone alerts again" : "Set up phone alerts"}</button>
      ${pub || priv ? '<div class="warnline">Making new keys switches off alerts on every phone and computer that has them on. Each person must press <b>Turn on</b> again in Settings.</div>' : ""}
      <div class="field"><label for="contactEmail">Contact address <span class="k">· contact_email</span></label>
        <div class="field-row"><input class="inp" type="email" id="contactEmail" value="${esc(SETTINGS.contact_email ?? "")}" placeholder="desk@yournewsroom.co.ke" autocomplete="off" spellcheck="false" data-enter="saveContact">
        <button class="btn" id="saveContact" data-act="save-contact">Save</button></div>
        <div class="ai-note">The phone companies' alert services ask for a way to reach the sender. Usually the newsroom's email.</div></div>
      <div class="adm-msg" id="pushAdmMsg" role="status"></div>
    </div>`;
}
async function setupVapid() {
  const had = !!(SETTINGS["push.vapid_public_key"] || AS.secrets.VAPID_PRIVATE_KEY);
  if (had && !(await confirmDialog("Make new phone alert keys?", "Every phone and computer that has alerts on stops receiving them. Each person must open Settings and press Turn on again.", "Make new keys"))) return;
  let pair;
  try { pair = await makeVapidPair(); }
  catch (e) { admMsg("pushAdmMsg", "Could not make keys: " + errText(e) + ".", true); return; }
  try { await AdminData.setSecret("VAPID_PRIVATE_KEY", pair.priv); }
  catch (e) { admMsg("pushAdmMsg", "Not saved: " + hideValue(errText(e), pair.priv) + ".", true); return; }
  try { await AdminData.setSetting("push.vapid_public_key", pair.pub); }
  catch (e) {
    await refreshSecrets(); renderPushAdmCard();
    admMsg("pushAdmMsg", "Only half saved: the private key is stored, the public key is not (" + errText(e) + "). Press the button again.", true);
    return;
  }
  SETTINGS["push.vapid_public_key"] = pair.pub;
  pair = null;
  await refreshSecrets();
  renderPushAdmCard();
  renderDeviceState();
  admMsg("pushAdmMsg", "Phone alerts are set up. Each person can now press Turn on in the Notifications card." + (had ? " Devices that had alerts on must press it again." : "") + demoSuffix());
}
async function saveContact() {
  const v = $("contactEmail").value.trim();
  if (!EMAIL_RE.test(v)) { admMsg("pushAdmMsg", "Type one email address.", true); return; }
  await saveOneSetting("contact_email", v, "pushAdmMsg", "Contact address saved.");
}

// ---- testers and editors
function inviteLabel(e) {
  const s = String(e.invite_state || "").toLowerCase();
  if (e.invite_error) return ["wait", "Waiting: " + e.invite_error];
  if (s === "active" || e.last_sign_in_at) return ["ok", "Active"];
  if (s === "none") return ["", "Added directly, no invite"];
  if (s === "existing") return ["", "Already had a sign-in: no invite needed"];
  if (["sent", "emailed", "invited"].includes(s)) return ["", "Invite emailed"];
  if (["pending", "queued", "waiting"].includes(s)) return ["wait", "Waiting for the next morning run"];
  if (["failed", "error"].includes(s)) return ["wait", "Waiting: the invite could not be sent"];
  return ["", s ? s.charAt(0).toUpperCase() + s.slice(1) : "No invite needed"];
}
function renderEdCard() {
  const repo = CFG.githubRepo;
  const gh = repo ? `<a href="${esc(safeUrl("https://github.com/" + repo + "/actions"))}" target="_blank" rel="noopener">Send tester invites</a>` : "<b>Send tester invites</b>";
  const rows = AS.editors.map((e, i) => {
    const [cls, label] = inviteLabel(e);
    return `<div class="ed-row" data-email="${esc(e.email)}"><div class="grow">
      <div class="ed-name">${esc(e.name || e.email)}${e.is_admin ? '<span class="ed-adm">Admin</span>' : ""}</div>
      <div class="ed-mail">${esc(e.email)}</div>
      <div class="ed-state${cls ? " " + cls : ""}">${esc(label)}</div>
      <div class="ed-when">${e.last_sign_in_at ? "Last signed in " + esc(fmtDateTime(e.last_sign_in_at)) : "Has not signed in yet"}${e.added_at ? " · added " + esc(fmtDate(e.added_at)) : ""}</div></div>
      <div class="ed-acts"><button class="btn sm" data-act="ed-admin" data-i="${i}">${e.is_admin ? "Remove admin" : "Make admin"}</button>
      <button class="btn sm" data-act="ed-remove" data-i="${i}">Remove</button></div></div>`;
  }).join("");
  $("admEd").innerHTML = `<div class="sc-h">Testers and editors<span class="file">Who can sign in to Lead Desk</span></div>
    <div class="sc-b">
      <p class="sc-note" style="margin-top:0">Invites go out at the next morning run, or press ${gh} on GitHub to send them now. Each new person gets an email with a temporary password.</p>
      <div id="edList">${rows || '<p class="sc-note">Nobody yet.</p>'}</div>
      <div class="ed-add"><h3>Add a tester</h3>
        <div class="field-row" style="margin-top:10px">
          <input class="inp" type="text" id="edName" placeholder="Name" aria-label="Tester's name" autocomplete="off">
          <input class="inp" type="email" id="edEmail" placeholder="Email address" aria-label="Tester's email address" autocomplete="off" spellcheck="false" data-enter="edAddBtn">
        </div>
        <label class="check"><input type="checkbox" id="edAdmin"> Make them an administrator too</label>
        <button class="savebtn" id="edAddBtn" data-act="ed-add">Add tester</button>
      </div>
      ${secretFieldHtml("SUPABASE_SECRET_KEY", SECRET_LABELS.SUPABASE_SECRET_KEY[0], esc(SECRET_LABELS.SUPABASE_SECRET_KEY[1]), "edMsg")}
      <div class="adm-msg" id="edMsg" role="status"></div>
    </div>`;
}
async function edAdd() {
  const name = $("edName").value.trim(), email = $("edEmail").value.trim().toLowerCase(), admin = $("edAdmin").checked;
  if (!name) { admMsg("edMsg", "Type the tester's name.", true); return; }
  if (!EMAIL_RE.test(email)) { admMsg("edMsg", "Type a full email address.", true); return; }
  if (AS.editors.some(e => String(e.email).toLowerCase() === email)) { admMsg("edMsg", email + " is already on the list.", true); return; }
  try { await AdminData.addEditor(email, name, admin); }
  catch (e) { admMsg("edMsg", "Not added: " + errText(e) + ".", true); return; }
  await refreshEditors();
  renderEdCard();
  admMsg("edMsg", `${name} added${admin ? " as an administrator" : ""}. The invite goes out at the next morning run.${demoSuffix()}`);
}
async function edRemove(i) {
  const e = AS.editors[i];
  if (!e) return;
  const who = e.name || e.email;
  if (!(await confirmDialog(`Remove ${who}?`, `${who} (${e.email}) loses access to Lead Desk at once. Their sign-in is deleted at the next morning run. Their past decisions stay in the history.`, "Remove"))) return;
  try { await AdminData.removeEditor(e.email); }
  catch (err) { admMsg("edMsg", "Not removed: " + errText(err) + ".", true); return; }
  await refreshEditors();
  renderEdCard();
  admMsg("edMsg", `${who} removed.${demoSuffix()}`);
}
async function edToggleAdmin(i) {
  const e = AS.editors[i];
  if (!e) return;
  const who = e.name || e.email, make = !e.is_admin;
  try { await AdminData.setAdmin(e.email, make); }
  catch (err) { admMsg("edMsg", "Not changed: " + errText(err) + ".", true); return; }
  await refreshEditors();
  renderEdCard();
  admMsg("edMsg", (make ? `${who} is now an administrator.` : `${who} is no longer an administrator.`) + demoSuffix());
}

// ---- wiring
function onAdminClick(ev) {
  const b = ev.target.closest("button[data-act]");
  if (!b || b.disabled) return;
  const id = b.dataset.id, i = +b.dataset.i;
  const acts = {
    "save-key": () => aiSaveKey(id), "clear-key": () => aiClearKey(id),
    first: () => aiMove(id, "first"), up: () => aiMove(id, "up"), down: () => aiMove(id, "down"),
    "save-model": () => saveModel(id, $("modelOther-" + domId(id)).value),
    "save-base": saveBaseUrl, "save-max": saveMaxCalls,
    gmail: gmailPreset, "save-email": saveEmail,
    "save-secret": () => saveSecret(b.dataset.secret, b.dataset.msg), "clear-secret": () => clearSecret(b.dataset.secret, b.dataset.msg),
    "save-chat": saveChat, vapid: setupVapid, "save-contact": saveContact,
    "ed-add": edAdd, "ed-remove": () => edRemove(i), "ed-admin": () => edToggleAdmin(i),
  };
  const fn = acts[b.dataset.act];
  if (!fn) return;
  b.disabled = true;                              // one click, one save
  Promise.resolve().then(fn).catch(e => toast("Something went wrong: " + errText(e))).finally(() => { if (b.isConnected) b.disabled = false; });
}
function onAdminKey(ev) {
  const target = ev.target.dataset && ev.target.dataset.enter;
  if (ev.key !== "Enter" || !target) return;
  ev.preventDefault();
  const b = $(target);
  if (b && !b.disabled) b.click();
}
async function initAdmin() {
  const area = $("adminArea");
  ADMIN = await AdminData.isAdmin().catch(() => false);
  if (!ADMIN) {
    $("adminLead").textContent = "AI keys, email, phone alerts and testers. Ask an administrator to change these.";
    area.innerHTML = "";
    return;
  }
  $("adminLead").textContent = "Keys and addresses for the morning run, and who can sign in. Saved here, they take the place of GitHub Secrets. Only administrators see this part.";
  area.innerHTML = `<div class="loading" role="status"><p>Loading the administrator settings…</p></div>`;
  try {
    await loadAppSettings();
    const d = await AdminData.load();
    AS.providers = d.providers.map(p => ({ ...p, models: arr(p.models) }));
    AS.secrets = Object.fromEntries(d.secrets.map(x => [x.name, x]));
    AS.status = Object.fromEntries(d.status.map(x => [x.name, x]));
    AS.editors = d.editors;
  } catch (e) {
    area.innerHTML = `<div class="empty show err"><b>The administrator settings did not load.</b>${esc(errText(e))}. The database may need the latest supabase/schema.sql: run it once in Supabase's SQL Editor, then reload.</div>`;
    return;
  }
  area.innerHTML = (DEMO ? '<div class="demo-note" id="adminDemoNote"><b>Demo mode</b> <span>These administrator cards work so you can try them. Nothing is saved, and keys typed here go nowhere.</span></div>' : "")
    + `<div class="set-grid">
        <div class="set-card wide" id="admAi"></div>
        <div class="set-card" id="admEmail"></div>
        <div class="set-col"><div class="set-card" id="admTg"></div><div class="set-card" id="admPush"></div></div>
        <div class="set-card wide" id="admEd"></div>
      </div>`;
  renderAiCard(); renderEmailCard(); renderTgCard(); renderPushAdmCard(); renderEdCard();
  if (!area.dataset.wired) {
    area.addEventListener("click", onAdminClick);
    area.addEventListener("keydown", onAdminKey);
    area.addEventListener("change", ev => { const s = ev.target.closest("select[data-act=model]"); if (s) aiModelChange(s.dataset.id, s); });
    area.dataset.wired = "1";
  }
}

// ---------------------------------------------------------------- start
function showConfigBroken() {
  if (!$("cfgBroken")) document.querySelector(".topbar").insertAdjacentHTML("afterend",
    '<div class="cfg-broken" id="cfgBroken" role="alert"><span><b>config.js could not be read.</b> Check it for a missing comma or quotation mark.</span></div>');
  $("leadList").innerHTML = `<div class="empty show err"><b>The digest did not load.</b>The settings file config.js has a typing mistake, so the dashboard cannot reach the database. Open config.js in GitHub, compare it with the example lines in it, and fix the missing comma or quotation mark. The page works again a minute after you save. To look around meanwhile, add ?demo=1 to the end of the link.</div>`;
  $("pillModel").textContent = "Not connected";
  $("pillRun").textContent = "";
  $("digestDate").textContent = "Not connected";
  $("activeCount").textContent = "";
  $("adminLead").textContent = "Not available until config.js can be read.";
}
async function start() {
  if (CFG_MISSING && !FORCED_DEMO) { showConfigBroken(); return; }
  try {
    const signedIn = await Data.init();
    if (!signedIn) { setupLoginForm(); openModal("loginModal"); return; }
    if (!DEMO) {
      $("signOutBtn").style.display = "inline-flex";
      if (METHOD === "password") $("pwBtn").style.display = "inline-flex";
      if (!(await Data.isEditor())) {
        openModal("loginModal");
        $("loginMsg").textContent = "You are signed in, but your email is not on the editors list. Ask the administrator to add you.";
        $("loginEmail").style.display = "none"; $("loginBtn").textContent = "Sign out"; $("loginBtn").onclick = signOut;
        return;
      }
    }
    $("digestDate").textContent = new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
    if (DEMO && !$("demoBanner")) {
      document.querySelector("#page-digest .main").insertAdjacentHTML("afterbegin",
        '<div class="demo-note" id="demoBanner"><b>Demo mode</b> <span>These leads are invented examples to show the design. Nothing you do here is saved. ' +
        (FORCED_DEMO ? 'Remove <b>?demo=1</b> from the link to see the live leads.' : 'Add the Supabase settings to config.js to go live.') + '</span></div>');
    }
    await loadData(false);
    renderSubmissions();
    loadConfigFiles();
    initNotifications();
    initAdmin();
    startPolling();
    const deep = /^#lead-\d+$/.test(location.hash);
    if (deep) openDeepLink();
    else if (!sessionStorageGet("tourSeen")) { setTimeout(openTour, 500); sessionStorageSet("tourSeen", "1"); }
  } catch (e) {
    console.error(e);
    toast("Could not load the dashboard: " + (e.message || e));
    $("leadList").innerHTML = `<div class="empty show err"><b>The digest did not load.</b>Could not load leads: ${esc(e.message || e)}. Reload the page. If it happens again, tell your administrator.</div>`;
  }
}
// The only way this page touches browser storage: every key gets the prefix.
function sessionStorageGet(k) { try { return sessionStorage.getItem(STORE_PREFIX + k); } catch (e) { return null; } }
function sessionStorageSet(k, v) { try { sessionStorage.setItem(STORE_PREFIX + k, v); } catch (e) { /* ignore */ } }
document.addEventListener("keydown", e => { if (e.key === "Enter" && $("loginModal").classList.contains("show")) loginStep(); });
registerServiceWorker();
start();
