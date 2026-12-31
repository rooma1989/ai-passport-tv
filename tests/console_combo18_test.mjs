// Tests for RooTV Milestone 5 (v0.5.3) Combo 18 pure helpers, CSS tokens, HTML markup, and JS wiring.
// Run: node tests/console_combo18_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 18 pure block ----
const b18 = jsSrc.indexOf("// ---- 组合18纯函数");
const e18 = jsSrc.indexOf("// ---- 组合18纯函数到此 ----");
assert.ok(b18 > 0 && e18 > b18, "pure block for Combo 18 is marked in console.js");
const ctx18 = {};
vm.runInNewContext(
  jsSrc.slice(b18, e18) + "\nObject.assign(globalThis, { clipRangeValid, normalizeUserTags, clampStarRating, matchQualityChip, removeSearchHistoryItem });",
  ctx18,
);
const {
  clipRangeValid,
  normalizeUserTags,
  clampStarRating,
  matchQualityChip,
  removeSearchHistoryItem,
} = ctx18;

// ---- clipRangeValid ----
assert.deepEqual({ ...clipRangeValid(10, 20) }, { ok: true, duration: 10, reason: "" });
assert.deepEqual({ ...clipRangeValid(0, 1) }, { ok: true, duration: 1, reason: "" });
assert.deepEqual({ ...clipRangeValid(5, 35) }, { ok: true, duration: 30, reason: "" });
assert.equal(clipRangeValid(10, 10.5).ok, false, "shorter than 1s rejected");
assert.equal(clipRangeValid(10, 41).ok, false, "longer than 30s rejected");
assert.equal(clipRangeValid(20, 10).ok, false, "reversed range rejected");
assert.equal(clipRangeValid(10, 10).ok, false, "zero range rejected");
assert.equal(clipRangeValid(null, 10).ok, false, "null start rejected");
assert.equal(clipRangeValid(10, undefined).ok, false, "undefined end rejected");
assert.equal(clipRangeValid(NaN, 15).ok, false, "NaN rejected");
assert.equal(clipRangeValid(-1, 5).ok, false, "negative rejected");

// ---- normalizeUserTags ----
assert.deepEqual([...normalizeUserTags("科幻, 经典  科幻、4K，二刷")], ["科幻", "经典", "4K", "二刷"]);
assert.deepEqual([...normalizeUserTags(["  Action ", "action", "", "  ", "Drama"])], ["Action", "Drama"]);
assert.deepEqual([...normalizeUserTags("1 2 3 4 5 6 7 8 9 10 11 12 13 14")], ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"], "capped at 12 tags");
const longTag = "a".repeat(30);
assert.equal(normalizeUserTags([longTag])[0].length, 20, "each tag truncated to 20 chars");
assert.deepEqual([...normalizeUserTags(null)], []);
assert.deepEqual([...normalizeUserTags(42)], []);

// ---- clampStarRating ----
assert.equal(clampStarRating(0), 0);
assert.equal(clampStarRating(3), 3);
assert.equal(clampStarRating(5), 5);
assert.equal(clampStarRating(9), 5);
assert.equal(clampStarRating(-2), 0);
assert.equal(clampStarRating(3.6), 4);
assert.equal(clampStarRating("4"), 4);
assert.equal(clampStarRating(NaN), 0);
assert.equal(clampStarRating(undefined), 0);

// ---- matchQualityChip ----
assert.equal(matchQualityChip({ title: "普通电影" }, "all"), true);
assert.equal(matchQualityChip({ title: "普通电影" }, ""), true);
assert.equal(matchQualityChip({ title: "流浪地球 4K 原盘" }, "4k"), true);
assert.equal(matchQualityChip({ title: "Movie", badge: "2160P" }, "4k"), true);
assert.equal(matchQualityChip({ title: "Movie", meta: "UHD" }, "4k"), true);
assert.equal(matchQualityChip({ title: "普通电影 720p" }, "4k"), false);
assert.equal(matchQualityChip({ title: "Test 1080p WEB-DL" }, "1080p"), true);
assert.equal(matchQualityChip({ title: "蓝光修复版" }, "1080p"), true);
assert.equal(matchQualityChip({ title: "普通电影" }, "1080p"), false);
assert.equal(matchQualityChip({ title: "Dune HDR10+" }, "hdr"), true);
assert.equal(matchQualityChip({ sub: "臻彩视界" }, "hdr"), true);
assert.equal(matchQualityChip({ title: "Dune SDR" }, "hdr"), false);
assert.equal(matchQualityChip({ title: "杜比视界 典藏版" }, "dolby"), true);
assert.equal(matchQualityChip({ title: "Film Dolby Atmos" }, "dolby"), true);
assert.equal(matchQualityChip({ quality: "DV" }, "dolby"), true);
assert.equal(matchQualityChip({ title: "Film Stereo" }, "dolby"), false);
assert.equal(matchQualityChip(null, "4k"), false);

// ---- removeSearchHistoryItem ----
assert.deepEqual([...removeSearchHistoryItem(["流浪地球", "三体", "沙丘"], "三体")], ["流浪地球", "沙丘"]);
assert.deepEqual([...removeSearchHistoryItem(["a", "b", "a"], "a")], ["b"]);
assert.deepEqual([...removeSearchHistoryItem(["a", "b"], "missing")], ["a", "b"]);
assert.deepEqual([...removeSearchHistoryItem(null, "a")], []);
const origHist = ["x", "y"];
const resHist = removeSearchHistoryItem(origHist, "x");
assert.deepEqual(origHist, ["x", "y"], "does not mutate input array");
assert.deepEqual([...resHist], ["y"]);

// ---- CSS assertions ----
assert.ok(cssSrc.includes("#pcAudioCover"), "console.css must style #pcAudioCover");
assert.ok(cssSrc.includes("#pcBox.audio-only"), "console.css must style #pcBox.audio-only");
assert.ok(cssSrc.includes(':root[data-power-save="1"] #pcAudioCover'), "console.css must disable audio cover blur/animation under power-save");
assert.ok(cssSrc.includes(".star-rating"), "console.css must style .star-rating");
assert.ok(cssSrc.includes(".tag-chips"), "console.css must style .tag-chips");
assert.ok(cssSrc.includes(".tag-chip"), "console.css must style .tag-chip");
assert.ok(cssSrc.includes(".tag-add-btn"), "console.css must style .tag-add-btn");
assert.ok(cssSrc.includes(".hist-del"), "console.css must style .hist-del");
assert.ok(cssSrc.includes(".quality-chips"), "console.css must style .quality-chips");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

// ---- HTML assertions ----
assert.ok(htmlSrc.includes('id="pcAudioCover"'), "console.html missing #pcAudioCover");
assert.ok(htmlSrc.includes('id="pcAudioExit"'), "console.html missing #pcAudioExit");
assert.ok(htmlSrc.includes("退出纯音频"), "console.html missing 退出纯音频 button");
assert.ok(htmlSrc.includes('id="searchQualityChips"'), "console.html missing #searchQualityChips");
for (const q of ["all", "4k", "1080p", "hdr", "dolby"]) {
  assert.ok(htmlSrc.includes(`data-quality="${q}"`), `console.html missing data-quality="${q}"`);
}

// ---- JS wiring assertions ----
for (const marker of [
  "rootv.audioOnly",
  "纯音频 / 播客模式",
  "api/clip/export",
  "导出 MP4 片段",
  "导出 GIF 动图",
  "正在导出片段…",
  "当前播放源暂不支持片段导出",
  "api/library/tags",
  "api/library/tags/set",
  "api/library/batch-watched",
  "批量已看",
  "批量未看",
  "hist-del",
  "removeSearchHistoryItem(",
  "matchQualityChip(",
  "searchQualityChips",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo18_test: OK");
