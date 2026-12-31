// Tests for RooTV Combo 7 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo7_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 视听黑科技纯函数");
const end = jsSrc.indexOf("// ---- 视听黑科技纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 7 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const {
  parseTimestampChapters,
  activeChapterAt,
  cueAtTime,
  audioFxParams,
  abLoopNext,
  frameStepPos,
  buildVideoFilter,
} = ctx;

// ---- parseTimestampChapters ----
const sampleDesc = [
  "简介：这是一段没有时间戳的说明",
  "02:30 第二章 主体",
  "00:00 开场介绍",
  "00:00 重复同秒应去重",
  "1:02:15 终局之战",
  "[05:10] 高能时刻",
  "99:99 无效时间",
  "01:05:00 超出总时长应过滤",
].join("\n");
const chapters = Array.from(parseTimestampChapters(sampleDesc, 3800));
assert.equal(chapters.length, 4);
assert.deepEqual(
  chapters.map((c) => ({ title: c.title, start: c.start, end: c.end })),
  [
    { title: "开场介绍", start: 0, end: 150 },
    { title: "第二章 主体", start: 150, end: 310 },
    { title: "高能时刻", start: 310, end: 3735 },
    { title: "终局之战", start: 3735, end: 3800 },
  ],
);
assert.deepEqual(Array.from(parseTimestampChapters("", 100)), []);
// Cap at 100 chapters
const manyLines = Array.from({ length: 120 }, (_, i) => {
  const m = String(Math.floor(i / 60)).padStart(2, "0");
  const s = String(i % 60).padStart(2, "0");
  return `${m}:${s} Chapter ${i}`;
}).join("\n");
assert.equal(Array.from(parseTimestampChapters(manyLines, 0)).length, 100);

// ---- activeChapterAt ----
assert.equal(activeChapterAt(chapters, 0).title, "开场介绍");
assert.equal(activeChapterAt(chapters, 149.9).title, "开场介绍");
assert.equal(activeChapterAt(chapters, 150).title, "第二章 主体");
assert.equal(activeChapterAt(chapters, 3750).title, "终局之战");
assert.equal(activeChapterAt(chapters, 3800), null);
assert.equal(activeChapterAt(chapters, -1), null);
assert.equal(activeChapterAt([], 10), null);

// ---- cueAtTime ----
const cues = [
  [1, 4, "第一句"],
  [2, 5, "重叠第二句"],
  [6, 8, "第三句"],
];
assert.equal(cueAtTime(cues, 0.5), "");
assert.equal(cueAtTime(cues, 1.5), "第一句");
assert.equal(cueAtTime(cues, 2.5), "第一句\n重叠第二句");
assert.equal(cueAtTime(cues, 4.5), "重叠第二句");
assert.equal(cueAtTime(cues, 5.5), "");
assert.equal(cueAtTime(cues, 6.0), "第三句");
assert.equal(cueAtTime(cues, 8.0), "");
assert.equal(cueAtTime([], 3), "");

// ---- audioFxParams ----
assert.equal(audioFxParams("off").enabled, false);
assert.equal(audioFxParams("unknown").enabled, false);
for (const preset of ["night", "voice", "bass", "loudness"]) {
  const p = audioFxParams(preset);
  assert.equal(p.enabled, true, preset);
  assert.ok(typeof p.label === "string" && p.label.length > 0, preset + " label");
  assert.ok(Number.isFinite(p.lowGain) && Number.isFinite(p.midGain) && Number.isFinite(p.highGain), preset + " EQ");
  assert.ok(Number.isFinite(p.masterGain) && p.masterGain > 0, preset + " gain");
}

// ---- abLoopNext ----
assert.equal(abLoopNext(10, 5, 10), 5);
assert.equal(abLoopNext(9.96, 5, 10), 5);
assert.equal(abLoopNext(9.9, 5, 10), null);
assert.equal(abLoopNext(10, 5, 5.4), null, "interval <= 0.5s should not loop");
assert.equal(abLoopNext(10, null, 10), null);
assert.equal(abLoopNext(10, 5, null), null);

// ---- frameStepPos ----
assert.equal(frameStepPos(10, 100, 1, 24), 10.042);
assert.equal(frameStepPos(10, 100, -1, 24), 9.958);
assert.equal(frameStepPos(0.01, 100, -1, 24), 0);
assert.equal(frameStepPos(99.99, 100, 1, 24), 100);
assert.equal(frameStepPos(10, 0, 1, 0), 10.042, "invalid fps falls back to 24");

// ---- buildVideoFilter ----
assert.equal(buildVideoFilter(), "");
assert.equal(buildVideoFilter({ brightness: 100, contrast: 100, saturate: 100, sepia: 0 }), "");
assert.equal(buildVideoFilter({ brightness: 100 }), "");
const custom = buildVideoFilter({ brightness: 112, contrast: 105, saturate: 120, sepia: 10 });
assert.equal(custom, "brightness(112%) contrast(105%) saturate(120%) sepia(10%)");
assert.ok(buildVideoFilter({ brightness: 999, contrast: 1, saturate: -5, sepia: 99 }).includes("brightness(140%) contrast(60%) saturate(0%) sepia(40%)"));

// ---- HTML / CSS / JS markers ----
for (const id of ["pcSub2", "pcMarks", "pcAbRange", "pcFx", "pcMark", "subSearchSheet", "bmBox", "pcSubFile2"]) {
  assert.ok(htmlSrc.includes(`id="${id}"`), `console.html should define #${id}`);
}
for (const cls of [".pcmarks", ".pcmark-ch", ".pcmark-bm", ".pcab", ".pcsub2", ".bm-row", ".subsearch-row", ".pcfx-slider"]) {
  assert.ok(cssSrc.includes(cls), `console.css should define ${cls}`);
}
assert.ok(!/#watchVideo[^{]*\{[^}]*filter:\s*brightness/.test(cssSrc), "console.css must not hardcode CSS brightness filter on #watchVideo");
assert.ok(jsSrc.includes('["bookmarks", "书签", "bookmark"]'), "LIB_TABS should include bookmarks");
assert.ok(jsSrc.includes("const RATES = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];"), "RATES should span 0.5x-3.0x");
assert.ok(jsSrc.includes('"subSearchSheet"'), "SHEETS should include subSearchSheet");

console.log("console combo7: ok");
