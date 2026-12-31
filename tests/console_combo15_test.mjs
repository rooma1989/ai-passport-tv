// Tests for RooTV Combo 15 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo15_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合15纯函数");
const end = jsSrc.indexOf("// ---- 组合15纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 15 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const {
  clampAudioDelayMs,
  computeSkipPrompt,
  pickDefaultDualSubs,
  normalizeSubPosStroke,
} = ctx;

// ---- clampAudioDelayMs ----
assert.equal(clampAudioDelayMs(0), 0);
assert.equal(clampAudioDelayMs(24), 0);
assert.equal(clampAudioDelayMs(25), 50);
assert.equal(clampAudioDelayMs(120), 100);
assert.equal(clampAudioDelayMs(130), 150);
assert.equal(clampAudioDelayMs(500), 500);
assert.equal(clampAudioDelayMs(750), 500, "clamped to max 500");
assert.equal(clampAudioDelayMs(-50), 0, "clamped to min 0");
assert.equal(clampAudioDelayMs("225"), 250);
assert.equal(clampAudioDelayMs("bad"), 0);
assert.equal(clampAudioDelayMs(NaN), 0);
assert.equal(clampAudioDelayMs(Infinity), 0);
assert.equal(clampAudioDelayMs(null), 0);

// ---- computeSkipPrompt ----
assert.deepEqual(
  { ...computeSkipPrompt(0, 1200, 90, 60, true) },
  { kind: "intro", target: 90, label: "跳过片头" },
);
assert.deepEqual(
  { ...computeSkipPrompt(89.4, 1200, 90, 60, false) },
  { kind: "intro", target: 90, label: "跳过片头" },
);
assert.equal(computeSkipPrompt(89.6, 1200, 90, 60, true), null, "within 0.5s of intro end");
assert.equal(computeSkipPrompt(-1, 1200, 90, 60, true), null);
assert.equal(computeSkipPrompt(10, 1200, 0, 60, true), null);
assert.deepEqual(
  { ...computeSkipPrompt(1140, 1200, 0, 60, true) },
  { kind: "outro", target: 1200, label: "跳过片尾 · 下一集" },
);
assert.deepEqual(
  { ...computeSkipPrompt(1199.4, 1200, 0, 60, true) },
  { kind: "outro", target: 1200, label: "跳过片尾 · 下一集" },
);
assert.equal(computeSkipPrompt(1199.6, 1200, 0, 60, true), null, "within 0.5s of end");
assert.equal(computeSkipPrompt(1150, 1200, 0, 60, false), null, "no next episode");
assert.equal(computeSkipPrompt(10, 25, 0, 20, true), null, "duration <= 30 ignored for outro");
assert.equal(computeSkipPrompt(500, 1200, 90, 60, true), null);

// ---- pickDefaultDualSubs ----
assert.deepEqual(
  { ...pickDefaultDualSubs([
    { n: 0, lang: "eng", label: "English", ok: true },
    { n: 1, lang: "zh-CN", label: "简体中文", ok: true },
  ]) },
  { primary: 1, secondary: 0 },
);
assert.deepEqual(
  { ...pickDefaultDualSubs([
    { n: 0, lang: "zh", label: "中文", ok: false },
    { n: 1, lang: "chs", label: "简中", ok: true },
    { n: 2, lang: "fr", label: "French", ok: true },
    { n: 3, lang: "en-US", label: "English [CC]", ok: true },
  ]) },
  { primary: 1, secondary: 3 },
  "filters ok !== false and avoids matching French as English",
);
assert.deepEqual(
  { ...pickDefaultDualSubs([
    { n: 0, lang: "tc", label: "繁体", ok: true },
    { n: 1, lang: "ja", label: "日本語", ok: true },
  ]) },
  { primary: 0, secondary: -1 },
);
assert.deepEqual(
  { ...pickDefaultDualSubs([
    { n: 2, lang: "ja", label: "Japanese" },
    { n: 5, lang: "", label: "英文" },
  ]) },
  { primary: 2, secondary: 5 },
);
assert.deepEqual(
  { ...pickDefaultDualSubs([{ n: 0, lang: "en", label: "English", ok: true }]) },
  { primary: 0, secondary: -1 },
  "secondary must differ from primary",
);
assert.deepEqual({ ...pickDefaultDualSubs([]) }, { primary: -1, secondary: -1 });
assert.deepEqual({ ...pickDefaultDualSubs([{ n: 0, lang: "zh", ok: false }]) }, { primary: -1, secondary: -1 });
assert.deepEqual({ ...pickDefaultDualSubs(null) }, { primary: -1, secondary: -1 });

// ---- normalizeSubPosStroke ----
assert.deepEqual({ ...normalizeSubPosStroke("low", "normal") }, { pos: "low", stroke: "normal" });
assert.deepEqual({ ...normalizeSubPosStroke("mid", "bold") }, { pos: "mid", stroke: "bold" });
assert.deepEqual({ ...normalizeSubPosStroke("high", "bold") }, { pos: "high", stroke: "bold" });
assert.deepEqual({ ...normalizeSubPosStroke("top", "thick") }, { pos: "low", stroke: "normal" });
assert.deepEqual({ ...normalizeSubPosStroke(null, undefined) }, { pos: "low", stroke: "normal" });

// ---- HTML / CSS / JS wiring markers ----
assert.ok(htmlSrc.includes('id="pcSkipPill"'), "console.html missing pcSkipPill");
assert.ok(htmlSrc.includes("pc-skip-pill"), "console.html missing pc-skip-pill class");

for (const marker of [
  ".pc-skip-pill",
  "subpos-low",
  "subpos-mid",
  "subpos-high",
  "substk-normal",
  "substk-bold",
]) {
  assert.ok(cssSrc.includes(marker), `console.css missing ${marker}`);
}

assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

for (const marker of [
  "clampAudioDelayMs",
  "computeSkipPrompt",
  "pickDefaultDualSubs",
  "normalizeSubPosStroke",
  "createDelay",
  "createStereoPanner",
  'channelCountMode = pcAudioMono ? "explicit"',
  "audioDelayMs",
  "mono",
  "声画延迟",
  "单声道混音",
  "声道平衡",
  "pcSkipPill",
  "updateSkipPill",
  "把当前时间设为片头终点",
  "把剩余时间设为片尾长度",
  "autoDualSub",
  "自动挂载双语副字幕",
  "字幕高度",
  "文字描边",
  "subpos-",
  "substk-",
  "api/admin/library/export-nfo",
  "导出 .nfo",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo15_test: OK");
