// Tests for RooTV Milestone 7 (v0.5.5) Combo 20 pure helpers, CSS rules, HTML markup, and JS wiring.
// Run: node tests/console_combo20_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 20 pure block ----
const b20 = jsSrc.indexOf("// ---- 组合20纯函数");
const e20 = jsSrc.indexOf("// ---- 组合20纯函数到此 ----");
assert.ok(b20 > 0 && e20 > b20, "pure block for Combo 20 is marked in console.js");
const ctx20 = {};
vm.runInNewContext(
  jsSrc.slice(b20, e20) +
    "\nObject.assign(globalThis, { QUEUE_LOOP_MODES, normalizeQueueLoopMode, nextQueueIndex, reorderQueueList, pickTonightCandidate, shouldShowHandoff });",
  ctx20,
);
const {
  QUEUE_LOOP_MODES,
  normalizeQueueLoopMode,
  nextQueueIndex,
  reorderQueueList,
  pickTonightCandidate,
  shouldShowHandoff,
} = ctx20;

// ---- QUEUE_LOOP_MODES & normalizeQueueLoopMode ----
assert.deepEqual([...QUEUE_LOOP_MODES], ["off", "list", "single", "shuffle"]);
assert.equal(normalizeQueueLoopMode("off"), "off");
assert.equal(normalizeQueueLoopMode("LIST"), "list");
assert.equal(normalizeQueueLoopMode("  Single "), "single");
assert.equal(normalizeQueueLoopMode("shuffle"), "shuffle");
assert.equal(normalizeQueueLoopMode("bogus"), "off");
assert.equal(normalizeQueueLoopMode(""), "off");
assert.equal(normalizeQueueLoopMode(null), "off");
assert.equal(normalizeQueueLoopMode(123), "off");

// ---- nextQueueIndex ----
assert.equal(nextQueueIndex(0, 0, "list"), -1);
assert.equal(nextQueueIndex(-2, 0, "off"), -1);
assert.equal(nextQueueIndex(3, 0, "off"), 1);
assert.equal(nextQueueIndex(3, 2, "off"), -1);
assert.equal(nextQueueIndex(3, -1, "off"), 0);
assert.equal(nextQueueIndex(3, 0, "list"), 1);
assert.equal(nextQueueIndex(3, 2, "list"), 0);
assert.equal(nextQueueIndex(3, -1, "list"), 0);
assert.equal(nextQueueIndex(3, 1, "single"), 1);
assert.equal(nextQueueIndex(3, -1, "single"), 0);
assert.equal(nextQueueIndex(1, 0, "shuffle", () => 0.9), 0);
assert.equal(nextQueueIndex(4, 1, "shuffle", () => 0.0), 0);
assert.equal(nextQueueIndex(4, 1, "shuffle", () => 0.5), 2, "shuffle avoids current index");
assert.equal(nextQueueIndex(4, 1, "shuffle", () => 0.99), 3);
assert.equal(nextQueueIndex(4, -1, "shuffle", () => 0.5), 2);

// ---- reorderQueueList ----
const orig = ["a", "b", "c", "d"];
const movedDown = reorderQueueList(orig, 0, 2);
assert.deepEqual([...movedDown], ["b", "c", "a", "d"]);
assert.deepEqual([...orig], ["a", "b", "c", "d"], "reorderQueueList must be immutable");
assert.deepEqual([...reorderQueueList(orig, 3, 1)], ["a", "d", "b", "c"]);
assert.deepEqual([...reorderQueueList(orig, 2, 2)], ["a", "b", "c", "d"]);
assert.deepEqual([...reorderQueueList(orig, -1, 2)], ["a", "b", "c", "d"]);
assert.deepEqual([...reorderQueueList(orig, 1, 9)], ["a", "b", "c", "d"]);
assert.deepEqual([...reorderQueueList(null, 0, 1)], []);

// ---- pickTonightCandidate ----
const pool = [
  { id: "m1", kind: "movie", duration: 5400, watched: false, title: "Short Movie" },
  { id: "m2", kind: "movie", duration: 7800, watched: false, title: "Long Movie" },
  { id: "m3", kind: "movie", duration: 4800, watched: true, title: "Watched Movie" },
  { id: "s1", kind: "show", duration: 2700, watched: false, title: "Drama Show" },
  { id: "a1", kind: "anime", duration: 1440, watched: false, title: "Anime Ep" },
];
assert.equal(pickTonightCandidate([], { kind: "all" }), null);
assert.equal(pickTonightCandidate(pool, { kind: "movie", maxMin: 100, unwatchedOnly: true }, () => 0).id, "m1");
assert.equal(pickTonightCandidate(pool, { kind: "anime" }, () => 0).id, "a1");
assert.equal(pickTonightCandidate(pool, { kind: "show" }, () => 0).id, "s1");
assert.equal(pickTonightCandidate(pool, { kind: "movie", maxMin: 100, unwatchedOnly: false, lastId: "m1" }, () => 0).id, "m3", "avoids lastId when >1 candidate");
assert.equal(pickTonightCandidate(pool, { kind: "movie", maxMin: 100, unwatchedOnly: true, lastId: "m1" }, () => 0).id, "m1", "keeps single candidate even if matches lastId");
assert.equal(pickTonightCandidate(pool, { kind: "movie", maxMin: 60, unwatchedOnly: true }), null);

// ---- shouldShowHandoff ----
assert.equal(shouldShowHandoff(null, ""), false);
assert.equal(shouldShowHandoff({}, ""), false);
assert.equal(shouldShowHandoff({ title: "A" }, ""), false, "missing updated_at");
assert.equal(shouldShowHandoff({ updated_at: 100 }, ""), false, "missing target");
assert.equal(shouldShowHandoff({ updated_at: 100, title: "A", position: 10, duration: 100 }, ""), true);
assert.equal(shouldShowHandoff({ updated_at: 100, title: "A", position: 10, duration: 100 }, "100"), false);
assert.equal(shouldShowHandoff({ updated_at: 100, title: "A", position: 10, duration: 100 }, "120"), false);
assert.equal(shouldShowHandoff({ updated_at: 150, title: "A", position: 10, duration: 100 }, "120"), true);
assert.equal(shouldShowHandoff({ updated_at: 150, title: "A", position: 95, duration: 100 }, ""), false, "already finished");
assert.equal(shouldShowHandoff({ updated_at: "2026-12-31T12:00:00Z", title: "A" }, "2026-12-31T12:00:00Z"), false);
assert.equal(shouldShowHandoff({ updated_at: "2026-12-31T12:05:00Z", title: "A" }, "2026-12-31T12:00:00Z"), true);

// ---- CSS assertions ----
for (const sel of [
  "#tonightSheet",
  "#handoffBanner",
  "#pcQueuePanel",
  ".q-drag-over",
  ':root[data-power-save="1"] #tonightSheet',
  ':root[data-power-save="1"] #handoffBanner',
  ':root[data-power-save="1"] #pcQueuePanel',
]) {
  assert.ok(cssSrc.includes(sel), `console.css must define ${sel}`);
}
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

// ---- HTML assertions ----
for (const id of [
  'id="handoffBanner"',
  'id="tonightSheet"',
  'id="pcQueueBtn"',
  'id="pcQueuePanel"',
  'id="pcLoopModeBtn"',
  'id="pcQueueSaveBtn"',
  'id="tonightRollBtn"',
  'id="tonightPlayBtn"',
  'id="tonightQueueBtn"',
  'id="handoffResumeBtn"',
  'id="handoffDismissBtn"',
]) {
  assert.ok(htmlSrc.includes(id), `console.html missing ${id}`);
}

// ---- JS wiring assertions ----
for (const marker of [
  "api/subs/transform",
  "api/handoff/latest",
  "rootv.playQueue",
  "rootv.queueLoop",
  "rootv.handoffDismissed",
  "今晚看什么",
  "今晚看什么盲盒",
  "繁转简并导出 SRT",
  "应用偏移导出 VTT",
  "接着看",
  "保存为片单",
  "api/playlists/create",
  "api/playlists/add",
  "vaultFilterList(",
  "kidsItemAllowed(",
  "nextQueueIndex(",
  "reorderQueueList(",
  "pickTonightCandidate(",
  "shouldShowHandoff(",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo20_test: OK");
