// Tests for RooTV Milestone 10 (v0.5.8) Combo 23 pure helpers, CSS rules, HTML markup, and JS wiring.
// Run: node tests/console_combo23_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 23 pure block ----
const b23 = jsSrc.indexOf("// ---- 组合23纯函数");
const e23 = jsSrc.indexOf("// ---- 组合23纯函数到此 ----");
assert.ok(b23 > 0 && e23 > b23, "pure block for Combo 23 is marked in console.js");
const ctx23 = {};
vm.runInNewContext(
  jsSrc.slice(b23, e23) +
    "\nObject.assign(globalThis, { DEFAULT_KEYMAP, isValidKeyBinding, normalizeKeyMap, resolveKeyAction, formatStatsHudLines, normalizeLocale });",
  ctx23,
);
const {
  DEFAULT_KEYMAP,
  normalizeKeyMap,
  resolveKeyAction,
  formatStatsHudLines,
  normalizeLocale,
} = ctx23;

// ---- DEFAULT_KEYMAP ----
assert.deepEqual(
  { ...DEFAULT_KEYMAP },
  {
    playPause: " ",
    seekBack: "ArrowLeft",
    seekFwd: "ArrowRight",
    volUp: "ArrowUp",
    volDown: "ArrowDown",
    mute: "m",
    fullscreen: "f",
    pip: "p",
    statsHud: "D",
    jumpTime: "g",
  },
);

// ---- normalizeKeyMap ----
assert.deepEqual({ ...normalizeKeyMap(null) }, { ...DEFAULT_KEYMAP });
assert.deepEqual({ ...normalizeKeyMap(undefined) }, { ...DEFAULT_KEYMAP });
assert.deepEqual({ ...normalizeKeyMap("bad") }, { ...DEFAULT_KEYMAP });
assert.deepEqual({ ...normalizeKeyMap([]) }, { ...DEFAULT_KEYMAP });

const merged = normalizeKeyMap({ mute: "z", statsHud: "I" });
assert.equal(merged.mute, "z");
assert.equal(merged.statsHud, "I");
assert.equal(merged.fullscreen, "f");

// Reject modifier-only and invalid keys
const rejected = normalizeKeyMap({
  mute: "Shift",
  fullscreen: "Control",
  pip: "Alt",
  jumpTime: "Meta",
  playPause: "CapsLock",
  seekBack: "",
  seekFwd: "InvalidKeyName",
  volUp: "Escape",
  volDown: 123,
  statsHud: "Unidentified",
});
assert.deepEqual({ ...rejected }, { ...DEFAULT_KEYMAP }, "invalid and modifier-only keys must be rejected");

// Duplicate overrides: drop second duplicate preserving defaults cleanly
const dupOverrides = normalizeKeyMap({ mute: "x", fullscreen: "x" });
assert.equal(dupOverrides.mute, "x");
assert.equal(dupOverrides.fullscreen, "f", "duplicate override falls back to default");

// Override colliding with an un-overridden default preserves the default cleanly
const clashDefault = normalizeKeyMap({ mute: "f" });
assert.equal(clashDefault.fullscreen, "f");
assert.equal(clashDefault.mute, "m", "override colliding with existing default preserves default");

// Explicit swap between two overridden actions succeeds with zero duplicates
const swapped = normalizeKeyMap({ mute: "f", fullscreen: "m" });
assert.equal(swapped.mute, "f");
assert.equal(swapped.fullscreen, "m");
assert.equal(new Set(Object.values(swapped)).size, Object.keys(DEFAULT_KEYMAP).length);

// Unknown action keys ignored
const withUnknown = normalizeKeyMap({ bogusAction: "q", mute: "v" });
assert.equal("bogusAction" in withUnknown, false);
assert.equal(withUnknown.mute, "v");

// ---- resolveKeyAction ----
assert.equal(resolveKeyAction(" ", false, DEFAULT_KEYMAP), "playPause");
assert.equal(resolveKeyAction("ArrowLeft", false, DEFAULT_KEYMAP), "seekBack");
assert.equal(resolveKeyAction("ArrowRight", false, DEFAULT_KEYMAP), "seekFwd");
assert.equal(resolveKeyAction("ArrowUp", false, DEFAULT_KEYMAP), "volUp");
assert.equal(resolveKeyAction("ArrowDown", false, DEFAULT_KEYMAP), "volDown");
assert.equal(resolveKeyAction("m", false, DEFAULT_KEYMAP), "mute");
assert.equal(resolveKeyAction("M", true, DEFAULT_KEYMAP), null, "shifted key must not fall back to lowercase binding");
assert.equal(resolveKeyAction("M", false, DEFAULT_KEYMAP), "mute");
assert.equal(resolveKeyAction("f", false, DEFAULT_KEYMAP), "fullscreen");
assert.equal(resolveKeyAction("p", false, DEFAULT_KEYMAP), "pip");
assert.equal(resolveKeyAction("g", false, DEFAULT_KEYMAP), "jumpTime");
assert.equal(resolveKeyAction("D", true, DEFAULT_KEYMAP), "statsHud", "Shift+D resolves to statsHud");
assert.equal(resolveKeyAction("d", true, DEFAULT_KEYMAP), "statsHud", "shifted lowercase d resolves to statsHud");
assert.equal(resolveKeyAction("D", false, DEFAULT_KEYMAP), "statsHud", "exact uppercase D resolves to statsHud");
assert.equal(resolveKeyAction("d", false, DEFAULT_KEYMAP), null, "plain lowercase d must NOT match shifted D");
assert.equal(resolveKeyAction("x", false, DEFAULT_KEYMAP), null);
assert.equal(resolveKeyAction("", false, DEFAULT_KEYMAP), null);
assert.equal(resolveKeyAction("z", false, merged), "mute");
assert.equal(resolveKeyAction("m", false, merged), null);

// ---- formatStatsHudLines ----
const lines = formatStatsHudLines({
  width: 1920,
  height: 1080,
  bufferedSec: 14.37,
  droppedFrames: 3,
  totalFrames: 1200,
  playbackRate: 1.5,
  volume: 0.72,
  muted: false,
  mode: "HLS",
  quality: "1080p",
  route: 1,
});
assert.equal(Array.isArray(lines), true);
assert.equal(lines.length, 6);
const mapLines = Object.fromEntries(lines);
assert.equal(mapLines["分辨率"], "1920×1080");
assert.equal(mapLines["缓冲时长"], "14.4 秒");
assert.equal(mapLines["丢帧 / 总帧"], "3 / 1200");
assert.equal(mapLines["播放倍速"], "1.5×");
assert.equal(mapLines["音量"], "72%");
assert.equal(mapLines["模式 / 画质"], "HLS · 1080P · 线路 2");

const mutedEmpty = Object.fromEntries(formatStatsHudLines({ muted: true, playbackRate: 1, volume: 0.5 }));
assert.equal(mutedEmpty["分辨率"], "—");
assert.equal(mutedEmpty["缓冲时长"], "0.0 秒");
assert.equal(mutedEmpty["丢帧 / 总帧"], "0 / —");
assert.equal(mutedEmpty["播放倍速"], "1×");
assert.equal(mutedEmpty["音量"], "静音");
assert.equal(mutedEmpty["模式 / 画质"], "—");

// ---- normalizeLocale ----
assert.equal(normalizeLocale("en"), "en");
assert.equal(normalizeLocale(" EN "), "en");
assert.equal(normalizeLocale("zh"), "zh");
assert.equal(normalizeLocale("fr"), "zh");
assert.equal(normalizeLocale(""), "zh");
assert.equal(normalizeLocale(null), "zh");

// ---- CSS assertions ----
for (const sel of [
  "#pcStatsHud",
  ".pc-stats-hud",
  ":root[data-power-save=\"1\"] #pcStatsHud",
  ':root[data-contrast="high"]',
  ':root[data-theme=light][data-contrast="high"]',
  ':root[data-contrast="high"] :focus-visible',
  "#keyMapSheet",
  "#keyMapSheet .km-key.capturing",
]) {
  assert.ok(cssSrc.includes(sel), `console.css must define ${sel}`);
}
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");
const c23CssIdx = cssSrc.indexOf("/* ==== Combo 23");
assert.ok(c23CssIdx > 0, "Combo 23 CSS section present");
const c23Css = cssSrc.slice(c23CssIdx);
assert.ok(!/video\s*\{/i.test(c23Css), "Combo 23 CSS must not target <video>");

// ---- HTML assertions ----
for (const token of [
  'data-i18n="console-i18n.js?v=__I18N_JS__"',
  'id="pcStatsHud"',
  'class="pc-stats-hud"',
  'id="pcStatsHudClose"',
  'id="pcStatsHudBody"',
  'id="highContrastSw"',
  'data-lang-pick="zh"',
  'data-lang-pick="en"',
  'id="keyMapOpenBtn"',
  'id="keyMapSheet"',
  'id="keyMapResetBtn"',
  "高对比度模式",
  "界面语言",
  "自定义快捷键",
  "恢复默认快捷键",
]) {
  assert.ok(htmlSrc.includes(token), `console.html missing ${token}`);
}

// ---- JS wiring assertions ----
const sheetsMatch = jsSrc.match(/const SHEETS = \[([^\]]+)\]/);
assert.ok(sheetsMatch && sheetsMatch[1].includes('"keyMapSheet"'), "SHEETS must include keyMapSheet");
for (const marker of [
  "rootv.keyMap",
  "rootv.contrast",
  "rootv.lang",
  "loadI18nBundle",
  "document.currentScript.dataset.i18n",
  "window.__rootvI18n",
  "applyLocale(",
  "getVideoPlaybackQuality",
  "stopStatsHud()",
  "formatStatsHudLines(",
  "resolveKeyAction(",
  "normalizeKeyMap(",
  "normalizeLocale(",
  '["Shift+D", "视频技术信息面板"]',
  'title: "视频技术信息面板"',
  "document.documentElement.dataset.contrast",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo23_test: OK");
