// Speichert nur die App-Hülle, niemals E-Mail-Daten.
const V = "hülle-1", SHELL = ["/", "/static/style.css", "/static/app.js", "/static/icon-192.png", "/static/manifest.webmanifest"];
self.addEventListener("install", e => e.waitUntil(caches.open(V).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== V).map(x => caches.delete(x)))).then(() => self.clients.claim())));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || !(u.pathname === "/" || u.pathname.startsWith("/static/"))) return;
  e.respondWith(fetch(e.request).then(r => { if (r.ok) { const c = r.clone(); caches.open(V).then(x => x.put(u.pathname, c)); } return r; }).catch(() => caches.match(u.pathname)));
});
