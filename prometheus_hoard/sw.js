// Prometheus offline. The shell comes from this build's cache; readings come from the network and, when it does not answer, from the
// last ones kept here, marked with their time so the page can say it. Nothing that changes a Spark is ever kept or repeated.
const MARK = __MARK__;
const ASSETS = __ASSETS__;
const READS = new Set(__READS__);
const SHELL = "prometheus-shell-" + MARK;
const DATA = "prometheus-data-1";
const PATIENCE_MS = 5000;          // a network slower than this and an answer already kept: show the kept one
const EVERY_MS = 5000;             // a reading asked every two seconds is not written every two seconds
const KEPT = 120;
const written = new Map();

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL);
    await Promise.allSettled([...["/", "/vigilancia"].map((path) => cache.add(new Request(path, { cache: "no-cache" }))), ...ASSETS.map((path) => cache.add(path))]);
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter((n) => n.startsWith("prometheus-") && n !== SHELL && n !== DATA).map((n) => caches.delete(n)));
    await self.clients.claim();
  })());
});

const offline = () => new Response(JSON.stringify({ error: "offline", code: "offline" }), { status: 503, headers: { "Content-Type": "application/json" } });

async function keep(key, response) {
  const now = Date.now();
  if (now - (written.get(key) || 0) < EVERY_MS) return;
  written.set(key, now);
  const cache = await caches.open(DATA);
  const headers = new Headers(response.headers);
  for (const name of ["content-encoding", "content-length", "transfer-encoding"]) headers.delete(name);     // the kept body is already open
  headers.set("X-Prometheus-Kept", String(now));
  await cache.put(key, new Response(await response.blob(), { status: response.status, headers }));
  if (Math.random() < 0.05) {
    const keys = await cache.keys();
    await Promise.all(keys.slice(0, Math.max(0, keys.length - KEPT)).map((k) => cache.delete(k)));
  }
}

async function fresh(request, key) {
  const kept = await (await caches.open(DATA)).match(key);
  const asked = fetch(request).then((response) => {
    if (response.ok && !response.redirected) keep(key, response.clone()).catch(() => {});
    return response;
  });
  if (!kept) return asked.catch(offline);
  const late = new Promise((resolve) => setTimeout(resolve, PATIENCE_MS, "late"));
  try {
    const first = await Promise.race([asked, late]);
    if (first !== "late" && ![502, 503, 504].includes(first.status)) return first;
    asked.catch(() => {});
    return kept;
  } catch {
    return kept;
  }
}

async function shell(request, key) {
  const cache = await caches.open(SHELL);
  const kept = await cache.match(key);
  if (kept) return kept;
  const response = await fetch(request);
  if (response.ok && !response.redirected) cache.put(key, response.clone());
  return response;
}

async function page(request, key) {
  const cache = await caches.open(SHELL);
  const late = new Promise((resolve) => setTimeout(resolve, 2500, null));
  const asked = fetch(request).then((response) => {
    if (response.ok && !response.redirected) cache.put(key, response.clone());
    return response;
  });
  const kept = await cache.match(key);
  if (!kept) return asked;
  try { return (await Promise.race([asked, late])) || (asked.catch(() => {}), kept); } catch { return kept; }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  const path = url.pathname;
  if (request.mode === "navigate") {
    if (request.method === "GET" && (path === "/" || path === "/vigilancia")) event.respondWith(page(request, path));
    return;
  }
  if (request.method === "GET") {
    if (path.startsWith("/assets/") || /^\/(workshop|house)\/.+\.(js|css|woff2)$/.test(path) || /^\/[\w.-]+\.(png|ico)$/.test(path) || /^\/api\/(family\/(theme\.css|fonts\/|[\w-]+\.js$)|copilot\/launcher\.js$)/.test(path)) {
      event.respondWith(shell(request, path));
    } else if (/^\/api\/(overview|serving|alerts|history|thermal|endpoints|router|health|nodes\/[^/]+\/history)$/.test(path)) {
      event.respondWith(fresh(request, path + url.search));
    }
    return;
  }
  if (request.method === "POST" && path === "/api/ui/call") {
    event.respondWith((async () => {
      const body = await request.clone().text();
      let name = "";
      try { name = JSON.parse(body).name; } catch { /* not ours to keep */ }
      if (!READS.has(name)) return fetch(request).catch(offline);
      return fresh(request, path + "?read=" + encodeURIComponent(body));
    })());
  }
});
