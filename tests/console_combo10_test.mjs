// Tests for RooTV Combo 10 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo10_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合10纯函数");
const end = jsSrc.indexOf("// ---- 组合10纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 10 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const { cmdkScoreItem, cmdkFilterRank, shouldShowScrollTop } = ctx;

// ---- cmdkScoreItem ----
assert.equal(cmdkScoreItem({ title: "继续观看", subtitle: "", keywords: "" }, ""), 1);
assert.equal(cmdkScoreItem({ title: "继续观看", subtitle: "", keywords: "" }, "   "), 1);

// Prefix match (100)
assert.equal(cmdkScoreItem({ title: "继续观看", subtitle: "续播", keywords: "resume" }, "继续"), 100);
assert.equal(cmdkScoreItem({ title: "YouTube 推荐", subtitle: "", keywords: "" }, "youtube"), 100);

// Contiguous substring match on title (70)
assert.equal(cmdkScoreItem({ title: "打开小电视伴侣 / 番茄钟", subtitle: "", keywords: "" }, "番茄钟"), 70);
assert.equal(cmdkScoreItem({ title: "切换客厅 TV 模式", subtitle: "", keywords: "" }, "tv"), 70);

// All space-separated tokens across title + subtitle + keywords (50)
assert.equal(
  cmdkScoreItem({ title: "切换外观", subtitle: "深色模式", keywords: ["theme", "dark", "light"] }, "theme light"),
  50,
);
assert.equal(
  cmdkScoreItem({ title: "导出观影报告", subtitle: "前往统计", keywords: "stats export" }, "导出 stats"),
  50,
);

// Subsequence fuzzy match on title (25)
assert.equal(cmdkScoreItem({ title: "切换客厅 TV 模式", subtitle: "", keywords: "" }, "切客模"), 25);
assert.equal(cmdkScoreItem({ title: "锁定私密保险箱", subtitle: "", keywords: "" }, "锁险"), 25);

// Non-match (0)
assert.equal(cmdkScoreItem({ title: "首页", subtitle: "#/home", keywords: "shouye" }, "番茄钟"), 0);
assert.equal(cmdkScoreItem({ title: "首页", subtitle: "#/home", keywords: "shouye" }, "home zzz"), 0);
assert.equal(cmdkScoreItem(null, "home"), 0);

// ---- cmdkFilterRank ----
const sample = [
  { id: "subseq", title: "切到换客模样式", subtitle: "", keywords: "" },          // 切换模式 subseq -> 25
  { id: "miss", title: "电影", subtitle: "#/movies", keywords: "dianying" },        // 0
  { id: "tokens", title: "外观设置", subtitle: "切换深浅", keywords: "模式" },       // 切换 + 模式 -> 50 (only with space query)
  { id: "substr", title: "一键切换模式", subtitle: "", keywords: "" },              // 70
  { id: "prefix", title: "切换模式（主）", subtitle: "", keywords: "" },            // 100
  { id: "tieA", title: "切换模式A", subtitle: "", keywords: "" },                   // 100
  { id: "tieB", title: "切换模式B", subtitle: "", keywords: "" },                   // 100
];
assert.deepEqual(
  Array.from(cmdkFilterRank(sample, "切换模式")).map((x) => x.id),
  ["prefix", "tieA", "tieB", "substr", "subseq"],
);

// Space-separated token matching across title + subtitle + keywords
const tokenSample = [
  { id: "miss", title: "外观设置", subtitle: "深浅", keywords: "theme" },
  { id: "tok", title: "外观设置", subtitle: "切换深浅", keywords: "模式" },
  { id: "sub", title: "切换 模式", subtitle: "", keywords: "" }, // prefix 100
];
assert.deepEqual(
  Array.from(cmdkFilterRank(tokenSample, "切换 模式")).map((x) => x.id),
  ["sub", "tok"],
);

// Empty query preserves original curated order
assert.deepEqual(
  Array.from(cmdkFilterRank(sample, "")).map((x) => x.id),
  sample.map((x) => x.id),
);

// Limit cap (default 14 and custom)
const many = Array.from({ length: 20 }, (_, i) => ({ id: i, title: `项 ${i}`, subtitle: "", keywords: "" }));
assert.equal(Array.from(cmdkFilterRank(many, "")).length, 14);
assert.equal(Array.from(cmdkFilterRank(many, "", 5)).length, 5);
assert.equal(Array.from(cmdkFilterRank(many, "", 0)).length, 0);

// ---- shouldShowScrollTop ----
assert.equal(shouldShowScrollTop(0), false);
assert.equal(shouldShowScrollTop(599), false);
assert.equal(shouldShowScrollTop(600), true);
assert.equal(shouldShowScrollTop(1200), true);
assert.equal(shouldShowScrollTop("650"), true);
assert.equal(shouldShowScrollTop(NaN), false);
assert.equal(shouldShowScrollTop(300, 300), true);
assert.equal(shouldShowScrollTop(299, 300), false);

// ---- HTML / CSS / JS wiring ----
for (const id of ["cmdkSheet", "cmdkInput", "cmdkList", "scrollTopBtn", "netBanner"]) {
  assert.ok(htmlSrc.includes(`id="${id}"`), `console.html missing #${id}`);
}
assert.ok(cssSrc.includes("content-visibility"), "console.css missing content-visibility");
assert.ok(cssSrc.includes("contain-intrinsic-size"), "console.css missing contain-intrinsic-size");
for (const marker of [
  "cmdkSheet",
  "cmdkInput",
  "cmdkList",
  "scrollTopBtn",
  "netBanner",
  "rootv-open-cmdk",
  "vaultFilterList",
  "shouldShowScrollTop",
  "cmdkFilterRank",
  "requestAnimationFrame",
  'addEventListener("offline"',
  'addEventListener("online"',
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo10_test: ok");
