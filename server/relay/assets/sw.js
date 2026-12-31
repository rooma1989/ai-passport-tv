/* RooTV Console Service Worker (v0.4.9)
 * 仅缓存同源 GET 的静态壳资源；严格绕过 API、流媒体、带 token 的请求与动态 HTML 页面。
 */
"use strict";

const CACHE_PREFIX = "rootv-shell-";
const CACHE = "rootv-shell-v1";

const BYPASS_PREFIXES = [
  "/api/",
  "/tv/api/",
  "/stream",
  "/tv/stream",
  "/media",
  "/tv/media",
  "/login",
  "/tv/login",
  "/l/",
  "/tv/l/",
  "/p/",
  "/tv/p/",
  "/TV/L/",
  "/TV/P/",
  "/TV/R/",
];

const STATIC_EXACT = new Set([
  "console.css",
  "console.js",
  "console-admin.css",
  "console-admin.js",
  "console-companion.js",
  "console-libtools.js",
  "console-i18n.js",
  "manifest.webmanifest",
  "apple-touch-icon.png",
]);

function normalizeAssetName(pathname) {
  let p = pathname || "";
  if (p.startsWith("/tv/")) p = p.slice(4);
  else if (p.startsWith("/")) p = p.slice(1);
  return p;
}

function shouldBypass(url, request) {
  if (request.method !== "GET") return true;
  if (url.origin !== self.location.origin) return true;
  if (url.searchParams.has("token") || url.search.includes("token=")) return true;

  const p = url.pathname;
  if (p === "/tv/console" || p === "/tv/console/" || p === "/console" || p === "/console/") return true;
  if (p === "/tv/sw.js" || p === "/sw.js") return true;
  for (const prefix of BYPASS_PREFIXES) {
    if (p.startsWith(prefix)) return true;
  }

  const accept = (request.headers.get("accept") || "").toLowerCase();
  if (request.mode === "navigate" || accept.includes("text/html")) return true;

  return false;
}

function isStaticShellAsset(pathname) {
  const name = normalizeAssetName(pathname);
  if (!name) return false;
  if (STATIC_EXACT.has(name)) return true;
  if (/^icon-[a-z0-9-]+\.png$/i.test(name)) return true;
  if (/^favicon\.[a-z0-9]+$/i.test(name)) return true;
  if (/^player\/[^/]+\.png$/i.test(name)) return true;
  if (/^pets\/[^/]+\.png$/i.test(name)) return true;
  return false;
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response && response.ok && response.type === "basic") {
    cache.put(request, response.clone()).catch(() => {});
  }
  return response;
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  const netPromise = fetch(request)
    .then((response) => {
      if (response && response.ok && response.type === "basic") {
        cache.put(request, response.clone()).catch(() => {});
      }
      return response;
    })
    .catch(() => null);
  if (cached) {
    netPromise.catch(() => {});
    return cached;
  }
  const fresh = await netPromise;
  if (fresh) return fresh;
  return new Response("", { status: 504, statusText: "Offline" });
}

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE)
          .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  let url;
  try {
    url = new URL(request.url);
  } catch (_) {
    return;
  }
  if (shouldBypass(url, request)) return;
  if (!isStaticShellAsset(url.pathname)) return;

  if (url.searchParams.has("v")) {
    event.respondWith(cacheFirst(request));
  } else {
    event.respondWith(staleWhileRevalidate(request));
  }
});
