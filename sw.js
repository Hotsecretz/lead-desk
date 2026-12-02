/* Lead Desk service worker: shows phone and browser notifications.
 *
 * It does one job. When the morning run sends a push message, it shows the
 * notification. When the editor taps it, it opens the dashboard at that lead
 * (or brings an open dashboard tab to the front and moves it to the lead).
 *
 * There is no "fetch" handler on purpose: nothing is cached, so the
 * dashboard always shows the live data.
 *
 * The message the pipeline sends (pipeline/databaiz/notify.py):
 *   {"title": "Lead Desk: 3 new leads", "body": "<top headline>",
 *    "data": {"url": "https://<owner>.github.io/<repo>/#lead-42"}}
 */
"use strict";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

// Only open pages on the dashboard's own site. A link to anywhere else is
// replaced by the dashboard itself, keeping only a "#lead-<id>" part.
function safeTarget(url) {
  const scope = self.registration.scope;
  try {
    const u = new URL(url || "", scope);
    if (u.origin === new URL(scope).origin && /^https?:$/.test(u.protocol)) return u.href;
    const m = /^#lead-\d+$/.exec(u.hash);
    return scope + (m ? m[0] : "");
  } catch (e) {
    return scope;
  }
}

self.addEventListener("push", event => {
  let msg = {};
  if (event.data) {
    try { msg = event.data.json() || {}; }
    catch (e) { msg = { body: event.data.text() }; }
  }
  const title = String(msg.title || "Lead Desk: new leads");
  const body = String(msg.body || "New leads are waiting in the morning digest.");
  const url = safeTarget((msg.data && msg.data.url) || msg.url);
  event.waitUntil(self.registration.showNotification(title, {
    body,
    icon: "icons/icon-192.png",
    badge: "icons/icon-192.png",
    tag: "lead-desk",          // a newer message replaces an older one
    renotify: true,
    data: { url },
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const url = safeTarget(event.notification.data && event.notification.data.url);
  event.waitUntil((async () => {
    const scope = self.registration.scope;
    const tabs = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const tab = tabs.find(c => c.url.startsWith(scope));
    if (tab) {
      await tab.focus();
      tab.postMessage({ type: "open-lead", url });   // app.js moves to the lead
      return;
    }
    await self.clients.openWindow(url);
  })());
});
