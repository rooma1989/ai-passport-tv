// Tests for RooTV Combo 8 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo8_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合8纯函数");
const end = jsSrc.indexOf("// ---- 组合8纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 8 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const {
  formatWatchDuration,
  statsHeatLevel,
  collectionRuleDesc,
  cacheBarPct,
  watchRuleDueText,
} = ctx;

// ---- formatWatchDuration ----
assert.equal(formatWatchDuration(0), "0 分钟");
assert.equal(formatWatchDuration(-50), "0 分钟");
assert.equal(formatWatchDuration(30), "1 分钟");
assert.equal(formatWatchDuration(1800), "30 分钟");
assert.equal(formatWatchDuration(3600), "1 小时");
assert.equal(formatWatchDuration(7200), "2 小时");
assert.equal(formatWatchDuration(5400), "1.5 小时");
assert.equal(formatWatchDuration(3660), "1 小时");

// ---- statsHeatLevel ----
assert.equal(statsHeatLevel(0, 10), 0);
assert.equal(statsHeatLevel(5, 0), 0);
assert.equal(statsHeatLevel(1, 10), 1);
assert.equal(statsHeatLevel(3, 10), 2);
assert.equal(statsHeatLevel(5, 10), 3);
assert.equal(statsHeatLevel(8, 10), 4);
assert.equal(statsHeatLevel(10, 10), 4);

// ---- collectionRuleDesc ----
assert.equal(
  collectionRuleDesc({ kind: "movie", min_rating: 8, resolution: "4K", unwatched_only: true, max_minutes: 100 }),
  "电影 · ≥8.0 分 · 4K · 仅未看 · ≤100 分钟",
);
assert.equal(
  collectionRuleDesc({ kind: "show", genre: "科幻", country: "日本", year_from: 2020, year_to: 2024, recent_days: 30 }),
  "剧集 · 科幻 · 日本 · 2020–2024 · 近 30 天",
);
assert.equal(collectionRuleDesc({ year_from: 2015 }), "2015 年起");
assert.equal(collectionRuleDesc({ year_to: 2000 }), "2000 年前");
assert.equal(collectionRuleDesc({}), "全部片库");

// ---- cacheBarPct ----
assert.equal(cacheBarPct(0, 100), 0);
assert.equal(cacheBarPct(50, 0), 0);
assert.equal(cacheBarPct(50, 100), 50);
assert.equal(cacheBarPct(123, 1000), 12.3);
assert.equal(cacheBarPct(250, 100), 100);
assert.equal(cacheBarPct(1, 3), 33.3);

// ---- watchRuleDueText ----
assert.equal(watchRuleDueText(0, 24, 10000), "尚未巡检");
assert.equal(watchRuleDueText(null, 24, 10000), "尚未巡检");
assert.equal(watchRuleDueText(1000, 2, 1000 + 7200), "已到期");
assert.equal(watchRuleDueText(1000, 2, 1000 + 9000), "已到期");
assert.equal(watchRuleDueText(1000, 2, 1000 + 6000), "即将巡检");
assert.equal(watchRuleDueText(1000, 6, 1000 + 7200), "约 4 小时后");

// ---- HTML / CSS / JS wiring markers ----
assert.ok(htmlSrc.includes('data-pane="stats"'), "console.html should have stats pane");
assert.ok(htmlSrc.includes('id="statsBox"'), "console.html should have statsBox");

for (const cls of [".st-", ".coll-", ".lcache-", ".wr-"]) {
  assert.ok(cssSrc.includes(cls), `console.css should define ${cls} styles`);
}

for (const marker of [
  '["stats", "统计", "chart"]',
  '["collections", "合集"]',
  '["cache", "离线缓存"]',
  "api/stats/watch",
  "api/collections",
  "api/collections/create",
  "api/collections/delete",
  "api/library/cache",
  "api/library/cache/prefetch",
  "api/library/cache/drop",
  "api/watchrules",
  "api/watchrules/create",
  "api/watchrules/update",
  "api/watchrules/delete",
  "api/watchrules/run",
  "api/watchrules/ack",
  "RooTV-观影报告.png",
  "data-libcache-pre",
  "data-libcache-season",
]) {
  assert.ok(jsSrc.includes(marker), `console.js should contain ${marker}`);
}

console.log("console_combo8_test: ok");
