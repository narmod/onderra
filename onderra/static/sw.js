/* Onderra : coquille de l'app hors ligne. L'audio et l'API passent toujours par le réseau. */
const CACHE = "onderra-__VERSION__";
const SHELL = ["./", "index.html", "app.css", "app.js", "poste.css", "poste.js", "vendor/hls.light.min.js", "manifest.webmanifest",
  "icons/icon-192.png", "icons/icon-512.png", "favicon.png"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.includes("/api/") || u.pathname.includes("/feed/") || u.pathname.includes("/media/")) return;
  // réseau d'abord (versions à jour), cache si hors ligne
  e.respondWith(fetch(e.request).then((r) => { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); return r; })
    .catch(() => caches.match(e.request).then((r) => r || caches.match("index.html"))));
});
