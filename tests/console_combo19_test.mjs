// Tests for RooTV Milestone 6 (v0.5.4) Combo 19 pure helpers, CSS rules, and JS wiring.
// Run: node tests/console_combo19_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const compSrc = fs.readFileSync(new URL("../server/relay/assets/console-companion.js", import.meta.url), "utf8");
const ltSrc = fs.readFileSync(new URL("../server/relay/assets/console-libtools.js", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 19 pure block ----
const b19 = jsSrc.indexOf("// ---- 组合19纯函数");
const e19 = jsSrc.indexOf("// ---- 组合19纯函数到此 ----");
assert.ok(b19 > 0 && e19 > b19, "pure block for Combo 19 is marked in console.js");
const ctx19 = {};
vm.runInNewContext(
  jsSrc.slice(b19, e19) + "\nObject.assign(globalThis, { VALID_CLOCK_STYLES, normalizeClockStyle, formatMonthParam, buildRecentMonths, formatDvrDuration, sanitizeShortReview });",
  ctx19,
);
const {
  VALID_CLOCK_STYLES,
  normalizeClockStyle,
  formatMonthParam,
  buildRecentMonths,
  formatDvrDuration,
  sanitizeShortReview,
} = ctx19;

// ---- VALID_CLOCK_STYLES & normalizeClockStyle ----
assert.deepEqual([...VALID_CLOCK_STYLES], ["pixel", "neon", "retro", "minimal"]);
assert.equal(normalizeClockStyle("pixel"), "pixel");
assert.equal(normalizeClockStyle("NEON"), "neon");
assert.equal(normalizeClockStyle("  Retro "), "retro");
assert.equal(normalizeClockStyle("minimal"), "minimal");
assert.equal(normalizeClockStyle("unknown"), "pixel");
assert.equal(normalizeClockStyle(""), "pixel");
assert.equal(normalizeClockStyle(null), "pixel");
assert.equal(normalizeClockStyle(42), "pixel");

// ---- formatMonthParam ----
assert.equal(formatMonthParam(2026, 1), "2026-01");
assert.equal(formatMonthParam(2026, 12), "2026-12");
assert.equal(formatMonthParam(2025, 9), "2025-09");
assert.equal(formatMonthParam(2026, 0), "");
assert.equal(formatMonthParam(2026, 13), "");
assert.equal(formatMonthParam(2026, 2.5), "");
assert.equal(formatMonthParam("bad", 5), "");

// ---- buildRecentMonths ----
const months = buildRecentMonths(new Date(2026, 1, 15), 6);
assert.equal(months.length, 6);
assert.deepEqual(JSON.parse(JSON.stringify(months)), [
  { value: "2026-02", label: "2026 年 2 月" },
  { value: "2026-01", label: "2026 年 1 月" },
  { value: "2025-12", label: "2025 年 12 月" },
  { value: "2025-11", label: "2025 年 11 月" },
  { value: "2025-10", label: "2025 年 10 月" },
  { value: "2025-09", label: "2025 年 9 月" },
]);
assert.equal(buildRecentMonths(new Date(2026, 5, 1)).length, 6, "default count is 6");
assert.equal(buildRecentMonths(new Date(2026, 5, 1), 3).length, 3);
assert.deepEqual([...buildRecentMonths("invalid-date", 6)], []);

// ---- formatDvrDuration ----
assert.equal(formatDvrDuration(0), "00:00");
assert.equal(formatDvrDuration(-5), "00:00");
assert.equal(formatDvrDuration(NaN), "00:00");
assert.equal(formatDvrDuration(65), "01:05");
assert.equal(formatDvrDuration(599), "09:59");
assert.equal(formatDvrDuration(3661), "1:01:01");
assert.equal(formatDvrDuration(7200), "2:00:00");
assert.equal(formatDvrDuration(125.9), "02:05");

// ---- sanitizeShortReview ----
assert.equal(sanitizeShortReview("  很棒的一部电影！  "), "很棒的一部电影！");
assert.equal(sanitizeShortReview(null), "");
assert.equal(sanitizeShortReview(undefined), "");
assert.equal(sanitizeShortReview("   "), "");
assert.equal(sanitizeShortReview("x".repeat(350)).length, 300, "capped at 300 chars");

// ---- CSS assertions ----
for (const sel of [
  ".comp-clock-preview",
  ".clock-pixel",
  ".clock-neon",
  ".clock-retro",
  ".clock-minimal",
  ".dvr-panel",
  ".dvr-rec-dot",
  ".dvr-item",
  ".pl-shared-badge",
  ".lib-review-box",
  ".st-month-pick",
]) {
  assert.ok(cssSrc.includes(sel), `console.css must define ${sel}`);
}
assert.ok(cssSrc.includes(':root[data-power-save="1"] .comp-clock-preview'), "power-save disables clock glow/animation");
assert.ok(cssSrc.includes(':root[data-power-save="1"] .dvr-rec-dot'), "power-save disables DVR dot animation");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

// ---- console-companion.js assertions (#22) ----
for (const marker of [
  '["clock", "像素时钟看板"]',
  "api/companion/clock",
  "stopClockPreviewTimer",
  "hour24",
  "show_seconds",
  "show_date",
  "show_now_playing",
  "compClockCity",
  "像素",
  "霓虹",
  "复古",
  "极简",
]) {
  assert.ok(compSrc.includes(marker), `console-companion.js missing ${marker}`);
}

// ---- console-libtools.js assertions (#15) ----
for (const marker of [
  'id="stMonthPick"',
  "月度报告",
  "buildRecentMonths",
  "观影月报",
  "RooTV-观影月报-",
]) {
  assert.ok(ltSrc.includes(marker), `console-libtools.js missing ${marker}`);
}

// ---- console.js wiring assertions (#9, #14, #15) ----
for (const marker of [
  "api/dvr",
  "api/dvr/start",
  "api/dvr/stop",
  "api/dvr/delete",
  "录制 (DVR)",
  "停止录制",
  "我的录播",
  "api/playlists/shared",
  "家庭共享片单",
  "家庭共享",
  "pl-shared-badge",
  "api/library/tags/set",
  "保存短评",
  "lib-review-box",
  "api/stats/watch?month=",
  "vaultFilterList(",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo19_test: OK");
