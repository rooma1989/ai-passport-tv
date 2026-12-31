// Tests for RooTV Combo 11 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo11_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");
const remoteSrc = fs.readFileSync(new URL("../server/relay/assets/remote.html", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合11纯函数");
const end = jsSrc.indexOf("// ---- 组合11纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 11 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const { sleepTimerFormat, sleepFadeVolume, remoteNormalizeTheme } = ctx;

// ---- sleepTimerFormat ----
assert.equal(sleepTimerFormat("off", 120), "");
assert.equal(sleepTimerFormat("", 120), "");
assert.equal(sleepTimerFormat(null, 120), "");
assert.equal(sleepTimerFormat(undefined, 0), "");
assert.equal(sleepTimerFormat("unknown", 30), "");
assert.equal(sleepTimerFormat("ep", 0), "播完本集");
assert.equal(sleepTimerFormat("ep", 999), "播完本集");
assert.equal(sleepTimerFormat("min", 0), "00:00");
assert.equal(sleepTimerFormat("min", -5), "00:00");
assert.equal(sleepTimerFormat("min", 4.2), "00:05");
assert.equal(sleepTimerFormat("min", 60), "01:00");
assert.equal(sleepTimerFormat("min", 90), "01:30");
assert.equal(sleepTimerFormat("min", 1800), "30:00");
assert.equal(sleepTimerFormat("min", 3600), "60:00");
assert.equal(sleepTimerFormat("min", "65.1"), "01:06");
assert.equal(sleepTimerFormat("min", NaN), "00:00");

// ---- sleepFadeVolume ----
assert.equal(sleepFadeVolume(0.8, 10), 0.8);
assert.equal(sleepFadeVolume(0.8, 5), 0.8);
assert.equal(sleepFadeVolume(0.8, 2.5), 0.4);
assert.equal(sleepFadeVolume(1, 1, 5), 0.2);
assert.equal(sleepFadeVolume(0.8, 0), 0);
assert.equal(sleepFadeVolume(0.8, -3), 0);
assert.equal(sleepFadeVolume(1.5, 10), 1);
assert.equal(sleepFadeVolume(-0.4, 10), 0);
assert.equal(sleepFadeVolume(1.5, 2.5, 5), 0.5);
assert.equal(sleepFadeVolume(0.6, 5, 10), 0.3);
assert.equal(sleepFadeVolume(0.6, 10, 10), 0.6);
assert.equal(sleepFadeVolume(0.6, 0, 10), 0);
assert.equal(sleepFadeVolume(0.7, 3, 0), 0.7);
assert.equal(sleepFadeVolume(0.7, NaN, 5), 0.7);

// ---- remoteNormalizeTheme ----
assert.equal(remoteNormalizeTheme("light"), "light");
assert.equal(remoteNormalizeTheme("dark"), "dark");
assert.equal(remoteNormalizeTheme(""), "dark");
assert.equal(remoteNormalizeTheme(null), "dark");
assert.equal(remoteNormalizeTheme(undefined), "dark");
assert.equal(remoteNormalizeTheme("auto"), "dark");
assert.equal(remoteNormalizeTheme("LIGHT"), "dark");

// ---- ETag / 304 cache behavior (isolated smoke test of call()) ----
{
  const callStart = jsSrc.indexOf("class SignedOut extends Error {}");
  const callEnd = jsSrc.indexOf("async function busy(");
  assert.ok(callStart > 0 && callEnd > callStart, "call() block found in console.js");

  const calls = [];
  let seq = 0;
  const mockFetch = async (path, options) => {
    calls.push({ path, options });
    if (path === "api/signedout") return { status: 404, headers: { get: () => "" }, json: async () => ({}) };
    if (path === "api/noetag") return { status: 200, headers: { get: () => "" }, json: async () => ({ ok: true, plain: true }) };
    if (options.method === "POST") return { status: 200, headers: { get: () => '"p1"' }, json: async () => ({ ok: true, post: true }) };
    const inm = options.headers["If-None-Match"];
    if (inm === '"e-' + path + '"') {
      return { status: 304, headers: { get: () => "" }, text: async () => "", json: async () => ({}) };
    }
    seq += 1;
    const payload = { ok: true, path, seq };
    return {
      status: 200,
      headers: { get: (k) => (k === "ETag" ? '"e-' + path + '"' : "") },
      text: async () => JSON.stringify(payload),
      json: async () => payload,
    };
  };

  const apiCtx = { fetch: mockFetch, Map, JSON };
  vm.runInNewContext(jsSrc.slice(callStart, callEnd), apiCtx);

  const a1 = await apiCtx.call("GET", "api/item/1");
  assert.equal(a1.seq, 1);
  a1.mutated = true;

  const a2 = await apiCtx.call("GET", "api/item/1");
  assert.equal(calls[1].options.headers["If-None-Match"], '"e-api/item/1"');
  assert.equal(a2.seq, 1);
  assert.equal(a2.mutated, undefined, "304 returns a fresh clone");

  const plain = await apiCtx.call("GET", "api/noetag");
  assert.equal(plain.plain, true);

  const posted = await apiCtx.call("POST", "api/item/1", { x: 1 });
  assert.equal(posted.post, true);
  assert.equal(calls[calls.length - 1].options.headers["If-None-Match"], undefined);

  // Fill past 32 entries -> FIFO eviction drops oldest (api/item/1)
  for (let i = 2; i <= 33; i++) {
    await apiCtx.call("GET", `api/item/${i}`);
  }
  const beforeRefetch = calls.length;
  await apiCtx.call("GET", "api/item/1");
  assert.equal(calls[beforeRefetch].options.headers["If-None-Match"], undefined, "oldest ETag evicted at cap 32");

  // 404 clears cache
  await assert.rejects(() => apiCtx.call("GET", "api/signedout"), (err) => err.name === "Error" && err.message === "登录已失效");
  const afterClear = calls.length;
  await apiCtx.call("GET", "api/item/33");
  assert.equal(calls[afterClear].options.headers["If-None-Match"], undefined, "404 clears ETag cache");
}

// ---- console.html / console.css / console.js wiring ----
assert.ok(htmlSrc.includes('id="pcSleepTag"'), "console.html missing #pcSleepTag");
assert.ok(cssSrc.includes(".pcsleep"), "console.css missing .pcsleep");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");

for (const marker of [
  "GET_ETAG_CACHE",
  "clearApiEtagCache",
  "If-None-Match",
  "pcSleep",
  "setPcSleepTimer",
  "clearPcSleepTimer",
  "sleepTimerFormat",
  "sleepFadeVolume",
  "定时休眠",
  "定时休眠已到，已暂停播放",
  "已播完本集，已停止连播",
  "设置播放器定时休眠（30 分钟）",
  "关闭播放器定时休眠",
  'addEventListener("rootv-system-lock"',
  "pcSleepTag",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

// ---- remote.html wiring ----
for (const marker of [
  'id="netBanner"',
  'id="netBannerText"',
  "当前网络已断开，恢复后将自动重连",
  "网络已恢复，正在同步…",
  "hapticTap",
  "navigator.vibrate",
  'id="themeToggle"',
  "rootv.theme",
  ":root[data-theme=light]",
  "api/vault/lock",
  "all_sessions: true",
  "已锁定保险箱",
  "一键锁保险箱",
  "完整控制台",
  "noguest",
  'addEventListener("offline"',
  'addEventListener("online"',
]) {
  assert.ok(remoteSrc.includes(marker), `remote.html missing ${marker}`);
}

console.log("console_combo11_test: OK");
