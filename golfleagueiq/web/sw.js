/* Service worker: cache the app shell so the scorecard opens without reception.
   API calls always go to the network; unsynced scores live in localStorage (see app.js). */
const CACHE = "gliq-shell-v16";
const SHELL = ["/", "/static/app.js?v=16", "/static/styles.css?v=16", "/static/course.svg?v=16", "/manifest.webmanifest"];

self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then((res) => {
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(e.request, copy));
    return res;
  }).catch(async () => await caches.match(e.request, { ignoreSearch: true })
    || (e.request.mode === "navigate" ? caches.match("/") : Response.error())));  // every page is the same document
});
