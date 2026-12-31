// Combo 14 tests: lazy-loaded console bundles (companion & libtools), Service Worker caching rules, and wiring.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const compSrc = fs.readFileSync(new URL("../server/relay/assets/console-companion.js", import.meta.url), "utf8");
const ltSrc = fs.readFileSync(new URL("../server/relay/assets/console-libtools.js", import.meta.url), "utf8");
const swSrc = fs.readFileSync(new URL("../server/relay/assets/sw.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const pySrc = fs.readFileSync(new URL("../server/relay/console.py", import.meta.url), "utf8");

// 1. Syntax check via vm.Script for all four scripts.
for (const [name, src] of [
  ["console.js", jsSrc],
  ["console-companion.js", compSrc],
  ["console-libtools.js", ltSrc],
  ["sw.js", swSrc],
]) {
  assert.doesNotThrow(() => new vm.Script(src, { filename: name }), `${name} must parse cleanly`);
}

// 2. Non-empty extracted bundles with real runtime logic (not stubs).
assert.ok(Buffer.byteLength(compSrc, "utf8") >= 5000, "console-companion.js should hold real extracted logic (>=5KB)");
for (const marker of [
  "AudioContext",
  "createBiquadFilter",
  "startAmbientNoise",
  "stopAmbientNoise",
  "renderCompanionCard",
  "renderShortcutsCard",
  "openPhotoFrame",
  "photoFrameOverlay",
  "SHORTCUT_DEFS",
  "window.__rootvCompanion",
]) {
  assert.ok(compSrc.includes(marker), `console-companion.js missing ${marker}`);
}

assert.ok(Buffer.byteLength(ltSrc, "utf8") >= 20000, "console-libtools.js should hold real extracted logic (>=20KB)");
for (const marker of [
  "renderWatchRulesHTML",
  "handleWatchRuleClick",
  "renderStats",
  "exportStatsPng",
  'cv.getContext("2d")',
  "toDataURL",
  "libCollectionsHTML",
  "handleCollCreateSubmit",
  "libCacheHTML",
  "handleLibToolsClick",
  "renderVaultTab",
  "openVaultSheet",
  "window.__rootvLibTools",
]) {
  assert.ok(ltSrc.includes(marker), `console-libtools.js missing ${marker}`);
}

// 3. Behaviorally test sw.js in a sandboxed VM context.
const listeners = new Map();
const deletedCaches = [];
const openedCaches = new Map();
const fetchCalls = [];
let skipWaitingCalled = false;
let clientsClaimCalled = false;

function mockCache(name) {
  if (!openedCaches.has(name)) {
    const store = new Map();
    openedCaches.set(name, {
      store,
      async match(req) { return store.get(typeof req === "string" ? req : req.url) || null; },
      async put(req, res) { store.set(typeof req === "string" ? req : req.url, res); },
    });
  }
  return openedCaches.get(name);
}

const initialKeys = ["rootv-shell-v0", "rootv-shell-v1", "other-app-v1"];
const swCtx = {
  URL,
  Response: class MockResponse {
    constructor(body, init = {}) {
      this.body = body;
      this.status = init.status ?? 200;
      this.statusText = init.statusText || "OK";
      this.ok = this.status >= 200 && this.status < 300;
      this.type = init.type || "basic";
    }
    clone() { return new swCtx.Response(this.body, { status: this.status, statusText: this.statusText, type: this.type }); }
  },
  caches: {
    async keys() { return initialKeys.slice(); },
    async delete(k) { deletedCaches.push(k); return true; },
    async open(name) { return mockCache(name); },
  },
  fetch: async (req) => {
    fetchCalls.push(req.url);
    return new swCtx.Response(`net:${req.url}`, { status: 200, type: "basic" });
  },
  self: {
    location: { origin: "https://rootv.example" },
    skipWaiting() { skipWaitingCalled = true; },
    clients: { claim() { clientsClaimCalled = true; return Promise.resolve(); } },
    addEventListener(type, fn) { listeners.set(type, fn); },
  },
};

vm.runInNewContext(swSrc, swCtx, { filename: "sw.js" });
assert.ok(listeners.has("install"), "sw.js must listen for install");
assert.ok(listeners.has("activate"), "sw.js must listen for activate");
assert.ok(listeners.has("fetch"), "sw.js must listen for fetch");

// Test install
listeners.get("install")({});
assert.equal(skipWaitingCalled, true, "install must call self.skipWaiting()");

// Test activate cache cleanup
let activatePromise = null;
listeners.get("activate")({ waitUntil(p) { activatePromise = p; } });
await activatePromise;
assert.deepEqual(deletedCaches, ["rootv-shell-v0"], "activate must delete stale rootv-shell-* caches only");
assert.equal(clientsClaimCalled, true, "activate must call self.clients.claim()");

function dispatchFetch(url, opts = {}) {
  let responded = null;
  const req = {
    url,
    method: opts.method || "GET",
    mode: opts.mode || "cors",
    headers: { get(k) { return (opts.headers && opts.headers[k.toLowerCase()]) || ""; } },
  };
  listeners.get("fetch")({
    request: req,
    respondWith(p) { responded = p; },
  });
  return responded;
}

// Bypass rules
for (const url of [
  "https://rootv.example/api/state",
  "https://rootv.example/tv/api/home",
  "https://rootv.example/tv/console.js?v=abc123&token=secret",
  "https://rootv.example/stream/live.m3u8",
  "https://rootv.example/tv/stream/live.m3u8",
  "https://rootv.example/media/123",
  "https://rootv.example/tv/console",
  "https://rootv.example/login",
  "https://rootv.example/tv/login",
  "https://rootv.example/l/ABCDEF",
  "https://rootv.example/p/ABCDEF",
  "https://rootv.example/tv/sw.js",
  "https://other.example/tv/console.js?v=1234567890ab",
]) {
  assert.equal(dispatchFetch(url), null, `sw.js must bypass ${url}`);
}
assert.equal(dispatchFetch("https://rootv.example/tv/console.js?v=1234567890ab", { method: "POST" }), null, "sw.js must bypass non-GET");
assert.equal(dispatchFetch("https://rootv.example/tv/console", { mode: "navigate", headers: { accept: "text/html" } }), null, "sw.js must bypass navigate HTML");

// Cache-First for versioned static asset (?v=)
const verUrl = "https://rootv.example/tv/console-libtools.js?v=aabbccddeeff";
fetchCalls.length = 0;
const r1 = await dispatchFetch(verUrl);
assert.equal(r1.body, `net:${verUrl}`);
assert.equal(fetchCalls.length, 1);
const r2 = await dispatchFetch(verUrl);
assert.equal(r2.body, `net:${verUrl}`);
assert.equal(fetchCalls.length, 1, "versioned asset should be served Cache-First without refetch");

// Stale-While-Revalidate for unversioned static asset
const plainUrl = "https://rootv.example/tv/player/loading.png";
const r3 = await dispatchFetch(plainUrl);
assert.equal(r3.body, `net:${plainUrl}`);
const r4 = await dispatchFetch(plainUrl);
assert.equal(r4.body, `net:${plainUrl}`);
assert.ok(fetchCalls.filter((u) => u === plainUrl).length >= 2, "unversioned asset should revalidate in background");

// 4. Wiring checks in console.py, console.html, console.js
for (const marker of ["__COMPANION_JS__", "__LIBTOOLS_JS__", "/console-companion.js", "/console-libtools.js", "worker-src 'self'"]) {
  assert.ok(pySrc.includes(marker), `console.py missing ${marker}`);
}
for (const marker of ["data-companion=", "data-libtools=", 'id="swUpdBar"']) {
  assert.ok(htmlSrc.includes(marker), `console.html missing ${marker}`);
}
for (const marker of [
  "loadCompanionBundle",
  "loadLibToolsBundle",
  "document.currentScript.dataset.companion",
  "document.currentScript.dataset.libtools",
  'navigator.serviceWorker.register("sw.js"',
  "updatefound",
  "swUpdBar",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo14_test: ok");
