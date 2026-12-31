// Tests for RooTV Milestone 8 (v0.5.6) Combo 21 pure helpers, CSS rules, HTML markup, and JS wiring.
// Run: node tests/console_combo21_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 21 pure block ----
const b21 = jsSrc.indexOf("// ---- 组合21纯函数");
const e21 = jsSrc.indexOf("// ---- 组合21纯函数到此 ----");
assert.ok(b21 > 0 && e21 > b21, "pure block for Combo 21 is marked in console.js");
const ctx21 = {};
vm.runInNewContext(
  jsSrc.slice(b21, e21) +
    "\nObject.assign(globalThis, { healthBadgeClass, sortLiveByHealth, formatUpgradeLabel, formatKioskRemain });",
  ctx21,
);
const {
  healthBadgeClass,
  sortLiveByHealth,
  formatUpgradeLabel,
  formatKioskRemain,
} = ctx21;

// ---- healthBadgeClass ----
assert.equal(healthBadgeClass(100), "ok");
assert.equal(healthBadgeClass(80), "ok");
assert.equal(healthBadgeClass(79), "warn");
assert.equal(healthBadgeClass(50), "warn");
assert.equal(healthBadgeClass(49), "dead");
assert.equal(healthBadgeClass(0), "dead");
assert.equal(healthBadgeClass(-10), "dead");
assert.equal(healthBadgeClass(null), "dead");
assert.equal(healthBadgeClass(NaN), "dead");
assert.equal(healthBadgeClass("85"), "ok");

// ---- sortLiveByHealth ----
const chans = [
  { id: "c1", name: "CCTV-1" },
  { id: "c2", name: "CCTV-2" },
  { id: "c3", name: "CCTV-3" },
  { id: "c4", name: "CCTV-4" },
];
const hMap = {
  c1: { score: 65, best_ms: 420 },
  c2: { score: 95, best_ms: 180 },
  c3: { score: 40, best_ms: 90 },
  // c4 intentionally unknown
};
assert.deepEqual(
  sortLiveByHealth(chans, hMap, "default").map((c) => c.id),
  ["c1", "c2", "c3", "c4"],
  "default preserves original order",
);
assert.deepEqual(
  sortLiveByHealth(chans, hMap, "fastest").map((c) => c.id),
  ["c3", "c2", "c1", "c4"],
  "fastest puts lowest best_ms first and unknown last",
);
assert.deepEqual(
  sortLiveByHealth(chans, hMap, "health").map((c) => c.id),
  ["c2", "c1", "c3", "c4"],
  "health puts highest score first and unknown last",
);
assert.deepEqual(
  chans.map((c) => c.id),
  ["c1", "c2", "c3", "c4"],
  "sortLiveByHealth must not mutate input array",
);
assert.deepEqual(
  sortLiveByHealth(chans, new Map(Object.entries(hMap)), "fastest").map((c) => c.id),
  ["c3", "c2", "c1", "c4"],
  "supports Map healthMap",
);
assert.deepEqual([...sortLiveByHealth(null, hMap, "health")], []);

// ---- formatUpgradeLabel ----
assert.equal(formatUpgradeLabel({ height: 720 }), "720p · 建议升 4K");
assert.equal(formatUpgradeLabel({ resolution: "1280x720" }), "720p · 建议升 4K");
assert.equal(formatUpgradeLabel({ resolution: "720x480", target_res: "1080p" }), "480p · 建议升 1080p");
assert.equal(formatUpgradeLabel({ current_res: "540p" }), "540p · 建议升 4K");
assert.equal(formatUpgradeLabel({}), "建议升 4K");

// ---- formatKioskRemain ----
const now = 1700000000;
assert.equal(formatKioskRemain(now + 5 * 3600 + 40 * 60, now), "剩余 5 小时 40 分");
assert.equal(formatKioskRemain(now + 2 * 3600, now), "剩余 2 小时");
assert.equal(formatKioskRemain(now + 25 * 60, now), "剩余 25 分");
assert.equal(formatKioskRemain(now + 45, now), "剩余不足 1 分");
assert.equal(formatKioskRemain(now, now), "已过期");
assert.equal(formatKioskRemain(now - 60, now), "已过期");
assert.equal(formatKioskRemain((now + 3600) * 1000, now), "剩余 1 小时", "handles millisecond timestamps");
assert.equal(formatKioskRemain(null, now), "已过期");
assert.equal(formatKioskRemain("", now), "已过期");

// ---- CSS assertions ----
for (const sel of [
  "#personSheet",
  "#upgradeRadarPanel",
  ".live-health-badge",
  ".live-health-badge.ok",
  ".live-health-badge.warn",
  ".live-health-badge.dead",
  "#kioskHostSheet",
  ':root[data-power-save="1"] #upgradeRadarPanel',
  ':root[data-power-save="1"] #personSheet',
  ':root[data-power-save="1"] .live-health-badge',
  ':root[data-power-save="1"] #kioskHostSheet',
]) {
  assert.ok(cssSrc.includes(sel), `console.css must define ${sel}`);
}
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");
const c21Idx = cssSrc.indexOf("/* ==== Combo 21");
assert.ok(c21Idx > 0, "Combo 21 CSS section present");
assert.ok(!/video\s*\{/i.test(cssSrc.slice(c21Idx)), "Combo 21 CSS must not touch <video>");

// ---- HTML assertions ----
for (const id of [
  'id="personSheet"',
  'id="personSheetTitle"',
  'id="personSheetBody"',
  'id="kioskHostSheet"',
  'id="kioskHostTitle"',
  'id="kioskHostBody"',
  'id="liveSort"',
  'id="liveExportCleanBtn"',
  'id="kioskOpenBtn"',
]) {
  assert.ok(htmlSrc.includes(id), `console.html missing ${id}`);
}

// ---- JS wiring assertions ----
for (const marker of [
  '"personSheet"',
  '"kioskHostSheet"',
  "api/library/upgrade-radar",
  "api/library/person",
  "api/live/health",
  "api/live/export-clean.m3u",
  "api/kiosk/status",
  "api/kiosk/create",
  "api/kiosk/revoke",
  "healthBadgeClass(",
  "sortLiveByHealth(",
  "formatUpgradeLabel(",
  "formatKioskRemain(",
  "data-person-name",
  "洗版雷达",
  "去网盘找 4K",
  "导出净化 M3U",
  "访客点播台",
  "生成 6 小时派对链接",
  "立即撤销",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

// Verify personSheet & kioskHostSheet are registered in SHEETS
const sheetsMatch = jsSrc.match(/const SHEETS = \[([^\]]+)\]/);
assert.ok(sheetsMatch, "SHEETS array found");
assert.ok(sheetsMatch[1].includes('"personSheet"'), "SHEETS must include personSheet");
assert.ok(sheetsMatch[1].includes('"kioskHostSheet"'), "SHEETS must include kioskHostSheet");

console.log("console_combo21_test: OK");
