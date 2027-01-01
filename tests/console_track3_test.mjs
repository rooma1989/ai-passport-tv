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
assert.ok(
  consoleJs.includes("event.key.toLowerCase() === holdSpeed.key.toLowerCase()")
    && consoleJs.includes('(!sameHoldKey && event.key !== "ArrowRight") || holdSpeed.source !== "key"'),
  "keyup checks holdSpeed.key case-insensitively",
);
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
assert.equal(artCtx.safeSameOriginArt("/api/poster?id=1"), "/api/poster?id=1");
assert.equal(artCtx.safeSameOriginArt("/tv/api/poster?id=1"), "/tv/api/poster?id=1");
assert.equal(artCtx.safeSameOriginArt("data:image/png;base64,AAA="), "data:image/png;base64,AAA=");
assert.equal(artCtx.safeSameOriginArt("https://cdn.example.com/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("http://example.com/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("//evil.example/a.jpg"), "");
assert.equal(artCtx.safeSameOriginArt("//api/evil.jpg"), "");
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

// =====================================================================
// v0.5.10 Track C Audit Remediation Regressions
// =====================================================================

function extractFn(src, signature, nextAnchor) {
  const start = src.indexOf(signature);
  assert.ok(start >= 0, `missing ${signature}`);
  const end = src.indexOf(nextAnchor, start + signature.length);
  assert.ok(end > start, `missing anchor ${nextAnchor} after ${signature}`);
  return src.slice(start, end);
}

// ---- Track C #1: Kids Mode & CoreSpotlight Race + Reload ----
{
  const vaultFnSrc = extractFn(consoleJs, "async function loadVaultStatus(quiet)", "function openVaultTab()");
  const kidsFnSrc = extractFn(consoleJs, "function applyKidsStatus(st)", "function openKidsSheet()");
  const spotFnSrc = extractFn(consoleJs, "function clearSpotlightBridge()", "// #36 Live Multiview");

  const bridgeMsgs = [];
  let apiMode = "kids_on";
  const ctx = {
    Set,
    Array,
    Number,
    Object,
    Promise,
    String,
    route: "home",
    libTab: "local",
    homeData: null,
    channelsSig: "sig",
    libNavHTML: "nav",
    vault: { status: { unlocked: false }, hiddenSet: new Set(), allHashesSet: new Set(), items: [], loaded: false },
    kids: {
      configured: true, enabled: false, daily_limit_min: 0, used_sec: 0,
      remaining_sec: 0, limit_reached: false, allowed_tags: [], loaded: false,
    },
    lib: { data: { movies: [{ id: "m_pub", title: "Public" }, { id: "m_sec", title: "Secret" }], shows: [] } },
    isGuest: () => false,
    hasMacWinBridge: () => true,
    postRootvWindow: (msg) => { bridgeMsgs.push(msg); return true; },
    vaultFilterItems: (list, set, keyFn) => list.filter((x) => !set.has(keyFn(x))),
    filterSpotlightPayload: (list, set) => list.filter((x) => !set.has(x.key)),
    vaultSha256Hex: (s) => "sha:" + s,
    syncKidsUI: () => {},
    enforceKidsLock: () => {},
    scheduleKidsHeartbeat: () => {},
    stopKidsHeartbeat: () => {},
    renderHome: () => {},
    renderChannels: () => {},
    libNav: () => {},
    renderLib: () => {},
    renderFavs: () => {},
    renderVaultTab: () => {},
    toast: () => {},
    SignedOut: class SignedOut extends Error {},
    fetch: async () => ({ ok: true, json: async () => ({ hashes: ["lib:m_sec"] }) }),
    call: async (_method, path) => {
      if (path === "api/vault/status") {
        return apiMode === "kids_on" ? { ok: false, error: "kids_mode" } : { ok: true, unlocked: false };
      }
      if (path === "api/vault/hidden-hashes") {
        return apiMode === "kids_on" ? { ok: false, error: "kids_mode" } : { ok: true, hashes: ["lib:m_sec"] };
      }
      if (path === "api/kids/status") {
        if (apiMode === "lite_404") return { ok: false, status: 404 };
        return { ok: true, configured: true, enabled: apiMode === "kids_on", allowed_tags: ["动画"] };
      }
      throw new Error("unexpected path: " + path);
    },
  };
  vm.runInNewContext(`${vaultFnSrc}\n${kidsFnSrc}\n${spotFnSrc}`, ctx);

  // 1a. Race guard: before kids.loaded is true, syncSpotlightFromLib must refuse to index even if vault.loaded were true
  ctx.vault.loaded = true;
  ctx.kids.loaded = false;
  assert.equal(ctx.syncSpotlightFromLib(), false, "must block Spotlight sync before kids.loaded");
  assert.equal(bridgeMsgs.length, 0);

  // 1b. HTTP 403 / ok:false on loadVaultStatus while Kids Mode is active on server:
  // must reset vault.loaded = false, clear Spotlight, and never index with empty hiddenSet!
  apiMode = "kids_on";
  await ctx.loadVaultStatus(true);
  assert.equal(ctx.vault.loaded, false, "failed vault status must keep vault.loaded = false");
  assert.equal(bridgeMsgs.at(-1)?.action, "clearSpotlight");

  // 1c. loadKidsStatus receives Kids Mode active -> clears Spotlight
  bridgeMsgs.length = 0;
  await ctx.loadKidsStatus(true);
  assert.equal(ctx.kids.loaded, true);
  assert.equal(ctx.kids.enabled, true);
  assert.equal(bridgeMsgs.at(-1)?.action, "clearSpotlight");
  assert.ok(!bridgeMsgs.some((m) => m.action === "syncSpotlight"), "never syncs Spotlight in Kids Mode");

  // 1d. Disabling Kids Mode triggers loadVaultStatus(true) -> loads real hidden hashes -> syncs filtered Spotlight
  bridgeMsgs.length = 0;
  apiMode = "kids_off";
  ctx.applyKidsStatus({ configured: true, enabled: false, allowed_tags: [] });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(ctx.vault.loaded, true, "disabling Kids Mode reloads vault status");
  const synced = bridgeMsgs.find((m) => m.action === "syncSpotlight");
  assert.ok(synced, "Spotlight synced after vault reload completes");
  assert.deepEqual(Array.from(synced.items, (x) => x.id), ["lib:m_pub"], "vault items strictly excluded after Kids->Adult transition");

  // 1e. Cloud/Lite 404 on loadKidsStatus sets kids.loaded = true in finally so Spotlight is never blocked forever
  bridgeMsgs.length = 0;
  ctx.kids.loaded = false;
  ctx.kids.enabled = false;
  apiMode = "lite_404";
  await ctx.loadKidsStatus(true);
  assert.equal(ctx.kids.loaded, true, "kids.loaded set in finally even on 404");
  assert.equal(bridgeMsgs.at(-1)?.action, "syncSpotlight", "Spotlight unblocked after 404 finally");
}

// ---- Track C #2: Full-Screen Modal Overlays Shortcut Guard ----
{
  const anyFullSrc = extractFn(consoleJs, "function anyFullOverlay()", "function openSheet(");
  const openCmdkSrc = extractFn(consoleJs, "function openCmdk(prefill)", "function closeCmdk()");
  const els = {
    app: { hidden: false },
    multiviewOverlay: { hidden: true },
    photoFrameOverlay: { hidden: true },
    kidsLockOverlay: { hidden: true },
    cmdkSheet: { hidden: true },
    cmdkInput: { value: "", focus: () => {} },
  };
  let openedSheet = null;
  const ctx = {
    $: (id) => els[id] || null,
    cmdkState: { items: [], active: 0 },
    cmdkBuildItems: () => ["a"],
    renderCmdkList: () => {},
    openSheet: (s) => { openedSheet = s; s.hidden = false; },
  };
  vm.runInNewContext(`${anyFullSrc}\n${openCmdkSrc}`, ctx);

  assert.equal(ctx.anyFullOverlay(), false);
  els.multiviewOverlay.hidden = false;
  assert.equal(ctx.anyFullOverlay(), true, "multiviewOverlay triggers anyFullOverlay");
  els.multiviewOverlay.hidden = true;
  els.photoFrameOverlay.hidden = false;
  assert.equal(ctx.anyFullOverlay(), true, "photoFrameOverlay triggers anyFullOverlay");
  els.photoFrameOverlay.hidden = true;
  els.kidsLockOverlay.hidden = false;
  assert.equal(ctx.anyFullOverlay(), true, "kidsLockOverlay triggers anyFullOverlay");

  // openCmdk blocked under kidsLockOverlay
  ctx.openCmdk("test");
  assert.equal(openedSheet, null, "openCmdk must be blocked when kidsLockOverlay is visible");
  els.kidsLockOverlay.hidden = true;
  ctx.openCmdk("ok");
  assert.equal(openedSheet, els.cmdkSheet, "openCmdk opens when kidsLockOverlay is hidden");

  // Player capture keydown and document keydown guards check anyFullOverlay()
  assert.ok(
    consoleJs.includes('if (!watching || $("pcwin").hidden || $("app").hidden || anyOverlay() || anyFullOverlay() || !$("gpop").hidden) return;'),
    "player capture keydown checks anyFullOverlay()",
  );
  assert.ok(
    consoleJs.includes('document.addEventListener("keydown", (event) => {\n  if ($("app").hidden || anyFullOverlay()) return;'),
    "document navigation keydown checks anyFullOverlay()",
  );
}

// ---- Track C #4: holdSpeed.key Case-Insensitive keyup & startHoldSpeed abort cleanup ----
{
  let keyupListeners = [];
  let canRun = false;
  const video = { paused: false, ended: false, playbackRate: 1 };
  const ctx = {
    $: (id) => (id === "watchVideo" ? video : { hidden: true, addEventListener: () => {} }),
    watching: { seekable: true, player: null },
    pcRateOk: () => canRun,
    getHoldRate: () => 2,
    rateLabel: (r) => r + "x",
    pcOsdSticky: () => {},
    pcOsdHide: () => {},
    pcKeyRun: () => {},
    addEventListener: (ev, fn) => { if (ev === "keyup") keyupListeners.push(fn); },
    setTimeout,
    clearTimeout,
  };
  const startStopSrc = extractFn(consoleJs, "const holdSpeed =", 'window.addEventListener("blur"');
  const keyupSrc = consoleJs.slice(consoleJs.indexOf("let spaceEaten = false;"), consoleJs.indexOf("// 跟随小电视"));
  vm.runInNewContext(`${startStopSrc}\n${keyupSrc}\nglobalThis.holdSpeed = holdSpeed;`, ctx);

  // Early abort in startHoldSpeed clears holdSpeed.key
  canRun = false;
  ctx.holdSpeed.source = "key";
  ctx.holdSpeed.key = "l";
  ctx.startHoldSpeed("key");
  assert.equal(ctx.holdSpeed.source, "");
  assert.equal(ctx.holdSpeed.key, "", "startHoldSpeed early abort clears holdSpeed.key");

  // Case-insensitive keyup ("l" down -> Shift pressed -> "L" up) stops holdSpeed!
  canRun = true;
  ctx.holdSpeed.source = "key";
  ctx.holdSpeed.key = "l";
  ctx.startHoldSpeed("key");
  assert.equal(ctx.holdSpeed.active, true);
  assert.equal(video.playbackRate, 2);

  const holdKeyup = keyupListeners[1];
  // Unrelated single-char key must not stop holdSpeed
  holdKeyup({ key: "k", preventDefault: () => {}, stopPropagation: () => {} });
  assert.equal(ctx.holdSpeed.active, true, "unrelated keyup does not stop holdSpeed");

  // Shifted uppercase "L" keyup MUST stop holdSpeed started by "l"
  let prevented = false;
  holdKeyup({ key: "L", preventDefault: () => { prevented = true; }, stopPropagation: () => {} });
  assert.equal(prevented, true);
  assert.equal(ctx.holdSpeed.active, false, "uppercase 'L' keyup stops 'l' holdSpeed");
  assert.equal(ctx.holdSpeed.key, "");
  assert.equal(video.playbackRate, 1);
}

// ---- Track C #5: #/lib/local?open=<id> Stale Data, Direct Hash Navigation & routeParts() try/catch ----
{
  const navBlockSrc = extractFn(consoleJs, "function libHasOpenTarget()", "// ---- 自定义首页布局");
  const routePartsSrc = extractFn(consoleJs, "function routeParts()", "function renderVideoPlatBar(");
  const libNavSrc = extractFn(consoleJs, "function libNav()", "const histYt =");

  let navListener = null;
  const loadLibCalls = [];
  let renderLibCount = 0;
  let replacedUrl = "";
  const loc = { pathname: "/tv/", search: "", hash: "#/home" };
  const ctx = {
    String,
    Array,
    decodeURIComponent,
    location: loc,
    history: { replaceState: (_s, _t, u) => { replacedUrl = u; loc.hash = "#" + u.split("#")[1]; } },
    window: { addEventListener: (ev, fn) => { if (ev === "rootv-navigate") navListener = fn; } },
    me: { user: "admin" },
    route: "lib",
    libTab: "local",
    libNavHTML: "",
    LIB_TABS: [["local", "我的片库", "lib"], ["vault", "隐私保险箱", "lock"]],
    kids: { enabled: false },
    lib: {
      data: { movies: [{ id: "m_existing" }], shows: [{ id: "s_existing" }], videos: [] },
      show: "", item: "", season: 2, match: { q: "x" }, more: true,
      ver: "v1", asg: {}, vadj: {}, going: false, view: "all",
    },
    parseActionRoute: () => null,
    runActionRoute: () => {},
    renderLib: () => { renderLibCount++; },
    loadLib: (force) => { loadLibCalls.push(!!force); },
    loadDrive: () => {},
    ic: () => "",
    focusKey: () => null,
    restoreFocus: () => {},
    $: () => ({ innerHTML: "" }),
    qsa: () => [],
  };
  vm.runInNewContext(`${navBlockSrc}\n${routePartsSrc}\n${libNavSrc}`, ctx);

  // 5a. Malformed % in location.hash never crashes routeParts()
  loc.hash = "#/lib/local?open=%E0%A4%A";
  assert.doesNotThrow(() => ctx.routeParts(), "malformed % must not throw URIError");
  assert.deepEqual(Array.from(ctx.routeParts()), ["lib", "local"]);
  loc.hash = "#/%ZZ/bad";
  assert.deepEqual(Array.from(ctx.routeParts()), ["%ZZ", "bad"]);

  // 5b. rootv-navigate with existing item does NOT force-reload, resets transient lib state + going = true
  loc.hash = "#/lib/local";
  navListener({ detail: { route: "#/lib/local?open=lib:m_existing" } });
  assert.equal(ctx.lib.item, "m_existing");
  assert.equal(ctx.lib.show, "");
  assert.equal(ctx.lib.season, 0);
  assert.equal(ctx.lib.match, null);
  assert.equal(ctx.lib.more, false);
  assert.equal(ctx.lib.ver, "");
  assert.equal(ctx.lib.asg, null);
  assert.equal(ctx.lib.vadj, null);
  assert.equal(ctx.lib.going, true);
  assert.deepEqual(loadLibCalls, [], "existing item in lib.data skips forced loadLib(true)");

  // 5c. rootv-navigate with newly added item NOT in stale lib.data MUST call loadLib(true)
  navListener({ detail: { route: "#/lib/local?open=show:s_brand_new" } });
  assert.equal(ctx.lib.show, "s_brand_new");
  assert.equal(ctx.lib.item, "");
  assert.deepEqual(loadLibCalls, [true], "missing show in stale lib.data triggers loadLib(true)");

  // 5d. Direct browser URL #/lib/local?open=m_direct handled in libNav() and cleaned via history.replaceState
  loadLibCalls.length = 0;
  loc.hash = "#/lib/local?open=m_direct";
  ctx.libNav();
  assert.equal(ctx.lib.item, "m_direct");
  assert.equal(replacedUrl, "/tv/#/lib/local", "libNav cleans ?open= query via history.replaceState");
  assert.deepEqual(loadLibCalls, [true], "libNav forces loadLib(true) when direct-opened item is missing from stale lib.data");
}

// ---- Track C #6: safeSameOriginArt across setPoster, syncAudioOnlyCover, plPlayItem, bookmarks & queue ----
{
  const artFnSrc = extractFn(consoleJs, "function safeSameOriginArt(u)", "function plCoverHTML(");
  const posterFnSrc = extractFn(consoleJs, "function setPoster(url)", "function ytIdOfItem(");
  const audioFnSrc = extractFn(consoleJs, "function syncAudioOnlyCover()", "function applyAudioOnly(");
  const queueFnSrc = extractFn(consoleJs, "function renderPcQueuePanel()", "function togglePcQueuePanel(");

  const pcPoster = {
    hidden: false,
    src: "api/old",
    getAttribute(k) { return k === "src" ? this.src : null; },
    removeAttribute(k) { if (k === "src") this.src = ""; },
  };
  const pcAudioArt = {
    hidden: true,
    src: "",
    getAttribute(k) { return k === "src" ? this.src : null; },
    removeAttribute(k) { if (k === "src") this.src = ""; },
  };
  const pcAudioBg = { style: { backgroundImage: "" } };
  const pcQueueList = { innerHTML: "" };
  const els = {
    pcPoster,
    pcBox: { classList: { toggle: () => {} } },
    pcAudioCover: { hidden: true },
    watchVideo: { paused: false },
    pcAudioTitle: { textContent: "" },
    pcAudioSub: { textContent: "" },
    pcAudioArt,
    pcAudioBg,
    pcQueuePanel: { hidden: true },
    pcQueueList,
    pcQueueCount: { textContent: "" },
    pcLoopModeBtn: { textContent: "", classList: { toggle: () => {} } },
    pcQueueSaveBtn: { disabled: false },
    pcQueueClearBtn: { disabled: false },
  };
  let queueItems = [];
  const ctx = {
    $: (id) => els[id] || null,
    isAudioOnly: () => true,
    watching: { title: "Song", poster: "https://evil.example/cover.jpg" },
    watchHeadline: () => "Song",
    sideCurrentArt: () => "",
    QUEUE_LOOP_LABELS: { off: "不循环" },
    pcQueueState: { loop: "off" },
    pcQueueVisibleItems: () => queueItems,
    pcQueueCurrentIndex: () => 0,
    clock: () => "01:00",
    esc: (s) => String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])),
  };
  vm.runInNewContext(`${artFnSrc}\n${posterFnSrc}\n${audioFnSrc}\n${queueFnSrc}`, ctx);

  // setPoster blocks external URLs and allows /api/...
  ctx.setPoster("https://tracker.evil/pixel.png");
  assert.equal(pcPoster.hidden, true);
  assert.equal(pcPoster.src, "");
  ctx.setPoster("/api/library/art?id=42");
  assert.equal(pcPoster.hidden, false);
  assert.equal(pcPoster.src, "/api/library/art?id=42");

  // syncAudioOnlyCover blocks external URLs and escapes backslashes/quotes/newlines on same-origin URLs
  ctx.syncAudioOnlyCover();
  assert.equal(pcAudioArt.hidden, true);
  assert.equal(pcAudioBg.style.backgroundImage, "none");
  ctx.watching.poster = '/api/art?x=a\\"b\nc';
  ctx.syncAudioOnlyCover();
  assert.equal(pcAudioArt.hidden, false);
  assert.ok(!pcAudioBg.style.backgroundImage.includes("\n"), "newlines stripped from CSS url()");
  assert.ok(pcAudioBg.style.backgroundImage.includes('\\\\\\"'), "backslash and quote escaped in CSS url()");

  // renderPcQueuePanel strips external art and renders index fallback instead
  queueItems = [
    { key: "k1", title: "Evil", art: "https://evil.example/q.jpg", duration: 60 },
    { key: "k2", title: "Good", art: "/api/thumb?id=2", duration: 60 },
  ];
  ctx.renderPcQueuePanel();
  assert.ok(!pcQueueList.innerHTML.includes("evil.example"), "external queue art blocked");
  assert.ok(pcQueueList.innerHTML.includes('src="/api/thumb?id=2"'), "same-origin /api/ queue art rendered");

  // plPlayItem and bookmark play sanitize art through safeSameOriginArt
  const plPlaySrc = extractFn(consoleJs, "function plPlayItem(it, queueAfter)", "function renderPlaylists()");
  assert.ok(plPlaySrc.includes("const safeArt = safeSameOriginArt(it.art);"), "plPlayItem sanitizes it.art");
  assert.ok(plPlaySrc.includes("const qArt = safeSameOriginArt(q && q.art);"), "plPlayItem sanitizes queueAfter q.art");
  assert.ok(consoleJs.includes('play(bm.play, PC, bm.title || "", safeSameOriginArt(bm.art));'), "bookmark play sanitizes bm.art");
}

console.log("console_track3_test: OK");
