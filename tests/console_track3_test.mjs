// Comprehensive tests for RooTV v0.5.9 Track 3 hardening fixes.
// Run: node tests/console_track3_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const consoleJs = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const companionJs = fs.readFileSync(new URL("../server/relay/assets/console-companion.js", import.meta.url), "utf8");
const remoteHtml = fs.readFileSync(new URL("../server/relay/assets/remote.html", import.meta.url), "utf8");

// ---- C4: SHEETS includes vaultSheet, partySheet, kidsSheet ----
const sheetsMatch = consoleJs.match(/const SHEETS = \[([^\]]+)\]/);
assert.ok(sheetsMatch, "SHEETS array exists");
for (const name of ["vaultSheet", "partySheet", "kidsSheet", "keyMapSheet"]) {
  assert.ok(sheetsMatch[1].includes(`"${name}"`), `SHEETS missing ${name}`);
}

// ---- C3: Multiview 2×2 + WatchPlayer ended & objUrl revoke ----
assert.ok(consoleJs.includes('if (this.alive && opts.ended) opts.ended();'), "WatchPlayer guards opts.ended");
assert.ok(consoleJs.includes("this.objUrl = URL.createObjectURL(this.ms);"), "WatchPlayer stores objUrl");
assert.ok(consoleJs.includes("URL.revokeObjectURL(this.objUrl);"), "WatchPlayer revokes objUrl in stop()");
const mvStartIdx = consoleJs.indexOf("async function mvStartSlot(");
const mvOpenIdx = consoleJs.indexOf("function multiviewOpen()", mvStartIdx);
assert.ok(mvStartIdx > 0 && mvOpenIdx > mvStartIdx);
const mvStartBody = consoleJs.slice(mvStartIdx, mvOpenIdx);
assert.ok(mvStartBody.includes('ended: () => { if (mySeq === slot.seq) mvSay(slotIdx, "直播已结束"); }'), "mvStartSlot passes ended");
assert.ok(mvStartBody.includes("slot.player.start();"), "mvStartSlot calls slot.player.start()");
const mvCloseIdx = consoleJs.indexOf("function multiviewClose()", mvOpenIdx);
const mvOpenBody = consoleJs.slice(mvOpenIdx, mvCloseIdx);
assert.ok(mvOpenBody.includes('const mainVideo = $("watchVideo");') && mvOpenBody.includes("mainVideo.pause()"), "multiviewOpen pauses #watchVideo");

// ---- H1: Zero ReferenceErrors (copyQuickText, openBlockedAuthorsModal, applyTvMode) ----
assert.ok(consoleJs.includes("function copyQuickText(text, label)"), "copyQuickText defined directly in console.js");
assert.ok(!/\bopenModal\s*\(/.test(consoleJs), "openModal must not be called in console.js");
assert.ok(!/\bcloseModal\s*\(/.test(consoleJs), "closeModal must not be called in console.js");
assert.ok(!/\bsetTvMode\s*\(/.test(consoleJs), "setTvMode must not be called in console.js");
assert.ok(consoleJs.includes("modal(title, hint, body, acts);"), "openBlockedAuthorsModal uses modal()");
assert.ok(consoleJs.includes("closeOverlays()"), "openBlockedAuthorsModal uses closeOverlays()");
assert.ok(consoleJs.includes('if (act.name === "tv-mode") {\n    const next = !isTvMode();\n    applyTvMode(next);'), "runActionRoute uses applyTvMode");

// ---- H2: Custom Keymap holdSpeed & Tab/Enter blocked & modifier guard ----
assert.ok(consoleJs.includes("holdSpeed.key = event.key;"), "keydown stores holdSpeed.key");
assert.ok(consoleJs.includes('holdSpeed.key = "";'), "stopHoldSpeed clears holdSpeed.key");
assert.ok(consoleJs.includes('(event.key !== holdSpeed.key && event.key !== "ArrowRight") || holdSpeed.source !== "key"'), "keyup checks holdSpeed.key");
const capIdx = consoleJs.indexOf('addEventListener("keydown", (event) => {\n  if (!keyMapCaptureAct) return;');
const capSlice = consoleJs.slice(capIdx, capIdx + 400);
const modGuardPos = capSlice.indexOf("if (event.metaKey || event.ctrlKey || event.altKey) return;");
const prevDefPos = capSlice.indexOf("event.preventDefault();");
assert.ok(capIdx > 0 && modGuardPos > 0 && prevDefPos > modGuardPos, "modifier guard runs before preventDefault in keyMapCaptureAct");

const b23 = consoleJs.indexOf("// ---- 组合23纯函数");
const e23 = consoleJs.indexOf("// ---- 组合23纯函数到此 ----");
const ctx23 = {};
vm.runInNewContext(
  consoleJs.slice(b23, e23) + "\nObject.assign(globalThis, { DEFAULT_KEYMAP, isValidKeyBinding, resolveKeyAction });",
  ctx23,
);
assert.equal(ctx23.isValidKeyBinding("Tab"), false, "Tab must be blocked");
assert.equal(ctx23.isValidKeyBinding("Enter"), false, "Enter must be blocked");
assert.equal(ctx23.resolveKeyAction("M", true, ctx23.DEFAULT_KEYMAP), null, "shifted key must not fall back to lowercase");
assert.equal(ctx23.resolveKeyAction("k", false, { ...ctx23.DEFAULT_KEYMAP, seekFwd: "k" }), "seekFwd");

// ---- C6: Spotlight Vault/Kids leak & pcStateSnapshot key ----
assert.ok(consoleJs.includes("allHashesSet: new Set()"), "vault tracks allHashesSet");
assert.ok(consoleJs.includes('fetch("api/vault/all-hashes"'), "all-hashes fetched without call() 404 signout");
const spotIdx = consoleJs.indexOf("function syncSpotlightFromLib()");
const spotBody = consoleJs.slice(spotIdx, consoleJs.indexOf("// #36 Live Multiview", spotIdx));
assert.ok(spotBody.includes("clearSpotlightBridge();"), "syncSpotlightFromLib clears spotlight for guest/kids");
assert.ok(spotBody.includes("vault.allHashesSet"), "syncSpotlightFromLib excludes vault.allHashesSet even when unlocked");
const snapIdx = consoleJs.indexOf("function pcStateSnapshot()");
const snapBody = consoleJs.slice(snapIdx, consoleJs.indexOf("let nowPlayingLastPush", snapIdx));
assert.ok(snapBody.includes("key: snapKey,"), "pcStateSnapshot includes key");

// ---- H7: macOS appReady handshake & #/lib/local?open=<id> ----
assert.ok(consoleJs.includes('action: "appReady"'), "showApp posts appReady");
assert.ok(consoleJs.includes("notifyMacAppReady();"), "showApp invokes notifyMacAppReady()");
assert.ok(consoleJs.includes("clean.match(/^lib\\/local\\?open=([^&]+)/)"), "rootv-navigate handles #/lib/local?open=<id>");

// ---- M4: kind: "video" instead of "vod" ----
assert.ok(!consoleJs.includes('kind: "vod"'), 'console.js must not use kind: "vod"');
const openLocalIdx = consoleJs.indexOf('window.addEventListener("rootv-open-local-file"');
assert.ok(consoleJs.slice(openLocalIdx, openLocalIdx + 700).includes('kind: "video"'), "rootv-open-local-file uses kind: video");
const dvrIdx = consoleJs.indexOf("function playDvrRecording(");
assert.ok(consoleJs.slice(dvrIdx, dvrIdx + 500).includes('kind: "video"'), "playDvrRecording uses kind: video");

// ---- M10: safeSameOriginArt rejects external URLs ----
const artStart = consoleJs.indexOf("function safeSameOriginArt(u)");
const artEnd = consoleJs.indexOf("function plCoverHTML(", artStart);
const artCtx = {};
vm.runInNewContext(consoleJs.slice(artStart, artEnd), artCtx);
assert.equal(artCtx.safeSameOriginArt("api/poster?id=1"), "api/poster?id=1");
assert.equal(artCtx.safeSameOriginArt("/tv/api/poster?id=1"), "/tv/api/poster?id=1");
assert.equal(artCtx.safeSameOriginArt("data:image/png;base64,AAA="), "data:image/png;base64,AAA=");
assert.equal(artCtx.safeSameOriginArt("https://cdn.example.com/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("http://example.com/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("//evil.example/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("javascript:alert(1)"), "");
assert.equal(artCtx.safeSameOriginArt("data:image/svg+xml,<svg/>"), "");

// ---- M1: Webhook test sends { provider, url } & displays server message ----
const whTestIdx = consoleJs.indexOf("async function whTest()");
const whTestBody = consoleJs.slice(whTestIdx, whTestIdx + 1200);
assert.ok(whTestBody.includes("{ provider: payload.provider, url: payload.url }"), "whTest sends { provider, url }");
assert.ok(whTestBody.includes('(ans && ans.message) || "测试通知已发送"'), "whTest shows server response message");

// ---- H3: setLocale async race guard ----
assert.ok(consoleJs.includes('if (currentLocale() === "en" && mod && typeof mod.applyLocale === "function") mod.applyLocale("en");'), "setLocale guards async race");

// ---- L3: showLogin hides #photoFrameOverlay ----
const loginIdx = consoleJs.indexOf("function showLogin()");
const loginBody = consoleJs.slice(loginIdx, consoleJs.indexOf("function signedOut()", loginIdx));
assert.ok(loginBody.includes('if ($("photoFrameOverlay")) $("photoFrameOverlay").hidden = true;'), "showLogin hides #photoFrameOverlay");

// ---- console-companion.js Escape closes #photoFrameOverlay ----
{
  let handler = null;
  const overlay = { hidden: false };
  let stopped = false;
  const compCtx = {
    window: {},
    document: { addEventListener: (ev, fn) => { if (ev === "keydown") handler = fn; } },
    comp: { state: null, lastPomoTickKey: "" },
    formatMenuPomoLabel: () => "",
    $: (id) => (id === "photoFrameOverlay" ? overlay : null),
  };
  vm.runInNewContext(companionJs, compCtx);
  assert.equal(typeof handler, "function", "companion registers keydown listener");
  handler({ key: "Escape", preventDefault: () => { stopped = true; }, stopPropagation: () => {} });
  assert.equal(overlay.hidden, true, "Escape closes visible #photoFrameOverlay");
  assert.equal(stopped, true, "Escape calls preventDefault when closing overlay");
}

// ---- M5: GET_ETAG_CACHE & REMOTE_ETAG_CACHE mid-flight eviction & missing-ETag delete ----
async function verifyEtagCache(blockSrc, extraCtx, mapName) {
  let step = 0;
  const reqs = [];
  const mockFetch = async (path, options) => {
    reqs.push({ path, options });
    step += 1;
    // Step 1: initial 200 with ETag
    if (path === "api/evict" && step === 1) {
      return { status: 200, headers: { get: (k) => (k === "ETag" ? '"v1"' : "") }, text: async () => '{"v":1}', json: async () => ({ v: 1 }) };
    }
    // Step 2: mid-flight cache clear + 304 -> must still return cachedEntry snapshot { v: 1 }
    if (path === "api/evict" && step === 2) {
      extraCtx[mapName].clear();
      return { status: 304, headers: { get: () => "" }, text: async () => "", json: async () => ({}) };
    }
    // Step 3: 200 with ETag for shrink test
    if (path === "api/shrink" && step === 3) {
      return { status: 200, headers: { get: (k) => (k === "ETag" ? '"s1"' : "") }, text: async () => '{"s":1}', json: async () => ({ s: 1 }) };
    }
    // Step 4: 200 WITHOUT ETag (<2KB shrink) -> must delete stale entry
    if (path === "api/shrink" && step === 4) {
      return { status: 200, headers: { get: () => "" }, text: async () => '{"s":2}', json: async () => ({ s: 2 }) };
    }
    // Step 5: subsequent GET must NOT send If-None-Match
    if (path === "api/shrink" && step === 5) {
      return { status: 200, headers: { get: () => "" }, text: async () => '{"s":3}', json: async () => ({ s: 3 }) };
    }
    throw new Error(`unexpected fetch step ${step} ${path}`);
  };
  extraCtx.fetch = mockFetch;
  extraCtx.Map = Map;
  extraCtx.JSON = JSON;
  vm.runInNewContext(blockSrc + `\nglobalThis.${mapName} = ${mapName};`, extraCtx);

  const r1 = await extraCtx.call("GET", "api/evict");
  assert.equal(r1.v, 1);
  const r2 = await extraCtx.call("GET", "api/evict");
  assert.equal(reqs[1].options.headers["If-None-Match"], '"v1"');
  assert.equal(r2.v, 1, `${mapName} mid-flight eviction must return captured cachedEntry`);

  const s1 = await extraCtx.call("GET", "api/shrink");
  assert.equal(s1.s, 1);
  assert.equal(extraCtx[mapName].has("api/shrink"), true);
  const s2 = await extraCtx.call("GET", "api/shrink");
  assert.equal(s2.s, 2);
  assert.equal(extraCtx[mapName].has("api/shrink"), false, `${mapName} must delete entry when 200 lacks ETag`);
  const s3 = await extraCtx.call("GET", "api/shrink");
  assert.equal(s3.s, 3);
  assert.equal(reqs[4].options.headers["If-None-Match"], undefined);
}

const cCallStart = consoleJs.indexOf("class SignedOut extends Error {}");
const cCallEnd = consoleJs.indexOf("async function busy(");
await verifyEtagCache(consoleJs.slice(cCallStart, cCallEnd), {}, "GET_ETAG_CACHE");

const rCallStart = remoteHtml.indexOf("const REMOTE_ETAG_CACHE = new Map();");
const rCallEnd = remoteHtml.indexOf("let gatePollTimer = 0");
await verifyEtagCache(remoteHtml.slice(rCallStart, rCallEnd), { $: () => ({ className: "" }) }, "REMOTE_ETAG_CACHE");

// Test uncached 304 retry with cache: "no-store"
{
  const reqs = [];
  const ctx = {
    Map,
    JSON,
    fetch: async (path, options) => {
      reqs.push({ path, options });
      if (reqs.length === 1) return { status: 304, headers: { get: () => "" }, json: async () => ({}) };
      return { status: 200, headers: { get: () => "" }, json: async () => ({ ok: true, retried: true }) };
    },
  };
  vm.runInNewContext(consoleJs.slice(cCallStart, cCallEnd), ctx);
  const ans = await ctx.call("GET", "api/ghost304");
  assert.equal(ans.retried, true);
  assert.equal(reqs[1].options.cache, "no-store");
  assert.equal(reqs[1].options.headers["If-None-Match"], undefined);
}

console.log("console_track3_test: OK");
