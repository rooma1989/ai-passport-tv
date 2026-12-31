// Tests for RooTV Combo 12 pure helpers, remote.html ETag/304 cache, and HTML/CSS/JS wiring.
// Run: node tests/console_combo12_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");
const remoteSrc = fs.readFileSync(new URL("../server/relay/assets/remote.html", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合12纯函数");
const end = jsSrc.indexOf("// ---- 组合12纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 12 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const { buildVideoTransform, normalizeSubStyle, healthLevelLabel } = ctx;

// ---- buildVideoTransform ----
assert.equal(buildVideoTransform(0, false), "");
assert.equal(buildVideoTransform(undefined, false), "");
assert.equal(buildVideoTransform(null, false), "");
assert.equal(buildVideoTransform(NaN, false), "");
assert.equal(buildVideoTransform(360, false), "");
assert.equal(buildVideoTransform(-360, false), "");
assert.equal(buildVideoTransform(90, false), "rotate(90deg)");
assert.equal(buildVideoTransform(180, false), "rotate(180deg)");
assert.equal(buildVideoTransform(270, false), "rotate(270deg)");
assert.equal(buildVideoTransform(-90, false), "rotate(270deg)");
assert.equal(buildVideoTransform(450, false), "rotate(90deg)");
assert.equal(buildVideoTransform(88, false), "rotate(90deg)");
assert.equal(buildVideoTransform(0, true), "scaleX(-1)");
assert.equal(buildVideoTransform(360, true), "scaleX(-1)");
assert.equal(buildVideoTransform(90, true), "rotate(90deg) scaleX(-1)");
assert.equal(buildVideoTransform(180, true), "rotate(180deg) scaleX(-1)");
assert.equal(buildVideoTransform(-90, true), "rotate(270deg) scaleX(-1)");

// ---- normalizeSubStyle ----
assert.deepEqual({ ...normalizeSubStyle("white", "soft") }, { color: "white", bg: "soft" });
assert.deepEqual({ ...normalizeSubStyle("yellow", "solid") }, { color: "yellow", bg: "solid" });
assert.deepEqual({ ...normalizeSubStyle("cyan", "none") }, { color: "cyan", bg: "none" });
assert.deepEqual({ ...normalizeSubStyle("red", "heavy") }, { color: "white", bg: "soft" });
assert.deepEqual({ ...normalizeSubStyle("", "") }, { color: "white", bg: "soft" });
assert.deepEqual({ ...normalizeSubStyle(null, undefined) }, { color: "white", bg: "soft" });

// ---- healthLevelLabel ----
assert.equal(healthLevelLabel("ok"), "正常");
assert.equal(healthLevelLabel("warn"), "注意");
assert.equal(healthLevelLabel("bad"), "异常");
assert.equal(healthLevelLabel("unknown"), "未知");
assert.equal(healthLevelLabel(""), "未知");
assert.equal(healthLevelLabel(null), "未知");
assert.equal(healthLevelLabel(undefined), "未知");

// ---- remote.html ETag / 304 cache behavior (isolated smoke test of call()) ----
{
  const callStart = remoteSrc.indexOf("const REMOTE_ETAG_CACHE = new Map();");
  const callEnd = remoteSrc.indexOf("let gatePollTimer = 0");
  assert.ok(callStart > 0 && callEnd > callStart, "remote.html call() ETag block found");

  const calls = [];
  let seq = 0;
  const gateEl = { className: "gate" };
  const mockFetch = async (path, options) => {
    calls.push({ path, options });
    if (path === "api/signedout") return { status: 404, headers: { get: () => "" }, json: async () => ({}) };
    if (path === "api/noetag") return { status: 200, headers: { get: () => "" }, json: async () => ({ ok: true, plain: true }) };
    if (options.method === "POST") return { status: 200, headers: { get: () => '"p1"' }, json: async () => ({ ok: true, post: true }) };
    const inm = options.headers["If-None-Match"];
    if (inm === '"r-' + path + '"') {
      return { status: 304, headers: { get: () => "" }, text: async () => "", json: async () => ({}) };
    }
    seq += 1;
    const payload = { ok: true, path, seq };
    return {
      status: 200,
      headers: { get: (k) => (k === "ETag" ? '"r-' + path + '"' : "") },
      text: async () => JSON.stringify(payload),
      json: async () => payload,
    };
  };

  const apiCtx = {
    fetch: mockFetch,
    Map,
    JSON,
    $: (id) => (id === "gate" ? gateEl : null),
  };
  vm.runInNewContext(remoteSrc.slice(callStart, callEnd), apiCtx);

  const a1 = await apiCtx.call("GET", "api/item/1");
  assert.equal(a1.seq, 1);
  a1.mutated = true;

  const a2 = await apiCtx.call("GET", "api/item/1");
  assert.equal(calls[1].options.headers["If-None-Match"], '"r-api/item/1"');
  assert.equal(a2.seq, 1);
  assert.equal(a2.mutated, undefined, "304 returns a fresh clone");

  const plain = await apiCtx.call("GET", "api/noetag");
  assert.equal(plain.plain, true);

  const posted = await apiCtx.call("POST", "api/item/1", { x: 1 });
  assert.equal(posted.post, true);
  assert.equal(calls[calls.length - 1].options.headers["If-None-Match"], undefined);

  // Fill past 16 entries -> FIFO eviction drops oldest (api/item/1)
  for (let i = 2; i <= 17; i++) {
    await apiCtx.call("GET", `api/item/${i}`);
  }
  const beforeRefetch = calls.length;
  await apiCtx.call("GET", "api/item/1");
  assert.equal(calls[beforeRefetch].options.headers["If-None-Match"], undefined, "oldest ETag evicted at cap 16");

  // 404 clears cache and opens login gate
  await assert.rejects(() => apiCtx.call("GET", "api/signedout"), (err) => err.message === "登录已失效");
  assert.equal(gateEl.className, "gate on");
  const afterClear = calls.length;
  await apiCtx.call("GET", "api/item/17");
  assert.equal(calls[afterClear].options.headers["If-None-Match"], undefined, "404 clears remote ETag cache");
}

// ---- console.html / console.css / console.js / remote.html wiring ----
for (const marker of ['id="healthRow"', 'id="healthBox"', 'id="healthCheckBtn"', "系统健康体检", "一键体检"]) {
  assert.ok(htmlSrc.includes(marker), `console.html missing ${marker}`);
}

for (const marker of [
  ".subc-white",
  ".subc-yellow",
  ".subc-cyan",
  ".subbg-none",
  ".subbg-soft",
  ".subbg-solid",
  "#pcSub2",
  ".health-box",
  ".health-head",
  ".health-item",
  ".health-dot",
  ":root[data-theme=light] .health-box",
]) {
  assert.ok(cssSrc.includes(marker), `console.css missing ${marker}`);
}

assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");
assert.ok(!/#pcwin\.rail \.pcbox video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin.rail .pcbox video");

for (const marker of [
  "buildVideoTransform",
  "normalizeSubStyle",
  "healthLevelLabel",
  "pcTransform",
  "画面变换",
  "水平镜像",
  "字幕配色",
  "底框浓度",
  "rootv.subColor",
  "rootv.subBg",
  "playbackSleep",
  "api/health/summary",
  "loadHealthSummary",
  "healthBox",
  "healthCheckBtn",
  "系统健康体检",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

for (const marker of ["REMOTE_ETAG_CACHE", "clearRemoteEtagCache", "If-None-Match"]) {
  assert.ok(remoteSrc.includes(marker), `remote.html missing ${marker}`);
}

console.log("console_combo12_test: OK");
