// Tests for RooTV Combo 13 pure helpers and HTML/CSS/JS wiring.
// Run: node tests/console_combo13_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合13纯函数");
const end = jsSrc.indexOf("// ---- 组合13纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 13 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const {
  parseJumpTimestamp,
  normalizeShowPref,
  matchPreferredAudioTrack,
  isSubtitleFilename,
} = ctx;

// ---- parseJumpTimestamp ----
assert.equal(parseJumpTimestamp("90"), 90);
assert.equal(parseJumpTimestamp("0"), 0);
assert.equal(parseJumpTimestamp(" 12.5 "), 12.5);
assert.equal(parseJumpTimestamp(45), 45);
assert.equal(parseJumpTimestamp("12:34"), 754);
assert.equal(parseJumpTimestamp("0:05"), 5);
assert.equal(parseJumpTimestamp("12：34"), 754, "fullwidth colon converted");
assert.equal(parseJumpTimestamp("1:02:03"), 3723);
assert.equal(parseJumpTimestamp(" 1：02：03.5 "), 3723.5);
assert.equal(parseJumpTimestamp("10:00", 300), 300, "clamped to duration");
assert.equal(parseJumpTimestamp("10:00", 0), 600, "zero duration does not clamp");
assert.equal(parseJumpTimestamp("10:00", -5), 600, "negative duration ignored");
assert.equal(parseJumpTimestamp("90", 90), 90);
assert.equal(parseJumpTimestamp(""), null);
assert.equal(parseJumpTimestamp("   "), null);
assert.equal(parseJumpTimestamp(null), null);
assert.equal(parseJumpTimestamp(undefined), null);
assert.equal(parseJumpTimestamp(NaN), null);
assert.equal(parseJumpTimestamp("-10"), null);
assert.equal(parseJumpTimestamp("abc"), null);
assert.equal(parseJumpTimestamp("12:60"), null);
assert.equal(parseJumpTimestamp("1:60:00"), null);
assert.equal(parseJumpTimestamp("1:02:60"), null);
assert.equal(parseJumpTimestamp("1:2:3:4"), null);
assert.equal(parseJumpTimestamp("12:"), null);

// ---- normalizeShowPref ----
assert.deepEqual({ ...normalizeShowPref({ rate: 1.5, audio: "jpn" }) }, { rate: 1.5, audio: "jpn" });
assert.deepEqual({ ...normalizeShowPref({ rate: 0.2, audio: "  Mandarin  " }) }, { rate: 0.5, audio: "Mandarin" });
assert.deepEqual({ ...normalizeShowPref({ rate: 5, audio: "en" }) }, { rate: 3, audio: "en" });
assert.deepEqual({ ...normalizeShowPref({ rate: NaN, audio: "" }) }, { rate: null, audio: "" });
assert.deepEqual({ ...normalizeShowPref({ rate: Infinity, audio: "x".repeat(65) }) }, { rate: null, audio: "" });
assert.deepEqual({ ...normalizeShowPref({ rate: 1.25, audio: "a".repeat(64) }) }, { rate: 1.25, audio: "a".repeat(64) });
assert.deepEqual({ ...normalizeShowPref({ rate: "1.5", audio: 123 }) }, { rate: null, audio: "" });
assert.deepEqual({ ...normalizeShowPref(null) }, { rate: null, audio: "" });
assert.deepEqual({ ...normalizeShowPref(undefined) }, { rate: null, audio: "" });
assert.deepEqual({ ...normalizeShowPref([]) }, { rate: null, audio: "" });

// ---- matchPreferredAudioTrack ----
const tracks = [
  { label: "中文国语 (AAC)", lang: "zh-CN", title: "Mandarin" },
  { label: "English Stereo", lang: "en", title: "Original English" },
  { label: "日本語", lang: "ja", title: "Japanese" },
];
assert.equal(matchPreferredAudioTrack(tracks, "en"), 1, "exact lang match");
assert.equal(matchPreferredAudioTrack(tracks, "JAPANESE"), 2, "exact case-insensitive title match");
assert.equal(matchPreferredAudioTrack(tracks, "日本語"), 2, "exact label match");
assert.equal(matchPreferredAudioTrack(tracks, "mandarin"), 0, "exact title match");
assert.equal(matchPreferredAudioTrack(tracks, "stereo"), 1, "substring match fallback");
assert.equal(matchPreferredAudioTrack(tracks, "国语"), 0, "substring label fallback");
// Exact match must take priority over earlier substring match
const prioTracks = [
  { label: "English Commentary", lang: "en-comment" },
  { label: "English", lang: "en" },
];
assert.equal(matchPreferredAudioTrack(prioTracks, "english"), 1, "exact match wins over substring");
assert.equal(matchPreferredAudioTrack(tracks, "fr"), -1);
assert.equal(matchPreferredAudioTrack(tracks, ""), -1);
assert.equal(matchPreferredAudioTrack(tracks, "   "), -1);
assert.equal(matchPreferredAudioTrack([], "en"), -1);
assert.equal(matchPreferredAudioTrack(null, "en"), -1);

// ---- isSubtitleFilename ----
assert.equal(isSubtitleFilename("movie.srt"), true);
assert.equal(isSubtitleFilename("EP01.ASS"), true);
assert.equal(isSubtitleFilename("subs.ssa"), true);
assert.equal(isSubtitleFilename("track.VTT"), true);
assert.equal(isSubtitleFilename("  path/to/demo.zh.srt  "), true);
assert.equal(isSubtitleFilename("movie.mp4"), false);
assert.equal(isSubtitleFilename("movie.mkv"), false);
assert.equal(isSubtitleFilename("notes.txt"), false);
assert.equal(isSubtitleFilename("movie.srt.bak"), false);
assert.equal(isSubtitleFilename(".srt"), true);
assert.equal(isSubtitleFilename(""), false);
assert.equal(isSubtitleFilename(null), false);
assert.equal(isSubtitleFilename(undefined), false);

// ---- HTML / CSS / JS wiring markers ----
for (const marker of [
  'id="pcDropHint"',
  'id="pcJumpPop"',
  'id="pcJumpInput"',
  "松开以挂载主字幕",
]) {
  assert.ok(htmlSrc.includes(marker), `console.html missing ${marker}`);
}

for (const marker of [
  ".pc-drop-hint",
  ".pc-jump-pop",
  ".pl-import-box",
  ":root[data-theme=light] #pcwin .pc-drop-hint",
  ":root[data-theme=light] #pcwin .pc-jump-pop",
  ":root[data-theme=light] .pl-import-box",
  "cursor: pointer",
]) {
  assert.ok(cssSrc.includes(marker), `console.css missing ${marker}`);
}

assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

for (const marker of [
  "pcDropHint",
  "pcJumpPop",
  "pcJumpInput",
  "openPcJumpPop",
  "closePcJumpPop",
  "parseJumpTimestamp",
  "normalizeShowPref",
  "matchPreferredAudioTrack",
  "isSubtitleFilename",
  "showPrefKey",
  "rootv.showPrefs",
  "api/playlists/export",
  "api/playlists/import",
  "pl-import-box",
  "导出 JSON",
  "导出 M3U",
  "导入片单",
  "rootv-open-url",
  "导入片单（JSON / M3U）",
  "跳转到指定时间（G）",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo13_test: OK");
