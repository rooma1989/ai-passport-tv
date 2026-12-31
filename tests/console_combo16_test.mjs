// Tests for RooTV Milestone 3 (v0.5.1) Combo 16 pure helpers, CSS mini mode, and JS/bridge wiring.
// Run: node tests/console_combo16_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const compSrc = fs.readFileSync(new URL("../server/relay/assets/console-companion.js", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 16 pure block ----
const b16 = jsSrc.indexOf("// ---- 组合16纯函数");
const e16 = jsSrc.indexOf("// ---- 组合16纯函数到此 ----");
assert.ok(b16 > 0 && e16 > b16, "pure block for Combo 16 is marked in console.js");
const ctx16 = {};
vm.runInNewContext(jsSrc.slice(b16, e16), ctx16);
const { formatMenuPomoLabel, parseSearchActionQuery } = ctx16;

// ---- Load Combo 9 pure block for parseActionRoute ----
const b9 = jsSrc.indexOf("// ---- 组合9纯函数");
const e9 = jsSrc.indexOf("// ---- 组合9纯函数到此 ----");
assert.ok(b9 > 0 && e9 > b9, "pure block for Combo 9 is marked in console.js");
const ctx9 = {};
vm.runInNewContext(jsSrc.slice(b9, e9), ctx9);
const { parseActionRoute } = ctx9;

// ---- formatMenuPomoLabel ----
assert.equal(formatMenuPomoLabel({ running: true, remainSec: 1499 }), "🍅 24:59");
assert.equal(formatMenuPomoLabel({ running: true, remaining_sec: 65 }), "🍅 01:05");
assert.equal(formatMenuPomoLabel({ running: true, remainSec: 0 }), "🍅 00:00");
assert.equal(formatMenuPomoLabel({ running: false, remainSec: 1200 }), "");
assert.equal(formatMenuPomoLabel({ running: true, remainSec: -1 }), "");
assert.equal(formatMenuPomoLabel({ running: true, remainSec: NaN }), "");
assert.equal(formatMenuPomoLabel(null), "");
assert.equal(formatMenuPomoLabel({}), "");

// ---- parseSearchActionQuery ----
assert.equal(parseSearchActionQuery("#/action/search?q=hello%20world"), "hello world");
assert.equal(parseSearchActionQuery("#/action/search?foo=1&q=%E4%B8%89%E4%BD%93&bar=2"), "三体");
assert.equal(parseSearchActionQuery("q=sci+fi"), "sci fi");
assert.equal(parseSearchActionQuery("  matrix  "), "matrix");
assert.equal(parseSearchActionQuery("#/action/search"), "");
assert.equal(parseSearchActionQuery("#/action/search?foo=bar"), "");
assert.equal(parseSearchActionQuery("q=%E0%A4%A"), "%E0%A4%A", "handles malformed URI gracefully");
assert.equal(parseSearchActionQuery("a".repeat(200)).length, 120, "caps query length at 120");
assert.equal(parseSearchActionQuery(null), "");

// ---- parseActionRoute (Combo 16 routes + existing) ----
assert.deepEqual({ ...parseActionRoute("#/action/play-clipboard") }, { type: "action", name: "play-clipboard" });
assert.deepEqual({ ...parseActionRoute("#/action/pomodoro-toggle") }, { type: "action", name: "pomodoro-toggle" });
assert.deepEqual({ ...parseActionRoute("#/action/mini-mode") }, { type: "action", name: "mini-mode" });
assert.deepEqual({ ...parseActionRoute("#/action/search?q=%E6%B5%81%E6%B5%AA%E5%9C%B0%E7%90%83") }, { type: "action", name: "search", q: "流浪地球" });
assert.deepEqual({ ...parseActionRoute("#/action/search") }, { type: "action", name: "search", q: "" });
assert.deepEqual({ ...parseActionRoute("#/action/search?q=a+b") }, { type: "action", name: "search", q: "a b" });
assert.deepEqual({ ...parseActionRoute("#/action/search?q=%E0%A4%A") }, { type: "action", name: "search", q: "%E0%A4%A" });
assert.deepEqual({ ...parseActionRoute("#/action/continue") }, { type: "action", name: "continue" });
assert.equal(parseActionRoute("#/action/unknown"), null);

// ---- console.css rootv-macos-mini rules & Safari/WKWebView black-screen guard ----
const miniStart = cssSrc.indexOf("html.rootv-macos-mini");
assert.ok(miniStart >= 0, "console.css missing html.rootv-macos-mini section");
const miniSection = cssSrc.slice(miniStart, cssSrc.indexOf("/* ---- 推荐页", miniStart));
assert.ok(miniSection.includes("#pcBox"), "rootv-macos-mini should style #pcBox");
assert.ok(/position:\s*fixed/.test(miniSection), "rootv-macos-mini should use fixed positioning");
assert.ok(/100vw/.test(miniSection) && /100vh/.test(miniSection), "rootv-macos-mini should fill viewport");
assert.ok(miniSection.includes("video::cue"), "rootv-macos-mini should keep subtitle cue styling");
assert.ok(miniSection.includes("#pcSub2"), "rootv-macos-mini should keep secondary subtitle styling");
assert.ok(miniSection.includes(".pcparty-danmu"), "rootv-macos-mini should keep danmaku layer styling");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(miniSection), "rootv-macos-mini must not apply filter to <video>");
assert.ok(!/video\s*\{[^}]*transform\s*:/i.test(miniSection), "rootv-macos-mini must not apply transform to <video>");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

// ---- console-companion.js emits pomodoroTick with deduplication ----
assert.ok(compSrc.includes('action: "pomodoroTick"'), "console-companion.js must emit pomodoroTick");
const sent = [];
const compCtx = {
  window: {
    webkit: {
      messageHandlers: {
        rootvWindow: {
          postMessage(msg) { sent.push(msg); },
        },
      },
    },
  },
  comp: { state: null, lastPomoTickKey: "" },
  formatMenuPomoLabel,
  $: () => null,
};
vm.runInNewContext(compSrc, compCtx);
assert.equal(typeof compCtx.window.__rootvCompanion.emitPomodoroTick, "function");
assert.equal(compCtx.window.__rootvCompanion.emitPomodoroTick({ mode: "pomodoro", pomodoro: { running: true, remaining_sec: 1499 } }), true);
assert.equal(compCtx.window.__rootvCompanion.emitPomodoroTick({ mode: "pomodoro", pomodoro: { running: true, remaining_sec: 1499 } }), false, "unchanged tick should be deduplicated");
assert.equal(compCtx.window.__rootvCompanion.emitPomodoroTick({ mode: "pomodoro", pomodoro: { running: true, remaining_sec: 1498 } }), true);
assert.equal(compCtx.window.__rootvCompanion.emitPomodoroTick({ mode: "pomodoro", pomodoro: { running: false, remaining_sec: 1498 } }), true);
assert.equal(compCtx.window.__rootvCompanion.emitPomodoroTick({ mode: "off", pomodoro: { running: false, remaining_sec: 1498 } }), false, "paused/off with empty label deduplicated");
assert.deepEqual(
  Array.from(sent.map((x) => ({ action: x.action, running: x.running, label: x.label }))),
  [
    { action: "pomodoroTick", running: true, label: "🍅 24:59" },
    { action: "pomodoroTick", running: true, label: "🍅 24:58" },
    { action: "pomodoroTick", running: false, label: "" },
  ],
);

// ---- console.js wiring ----
for (const marker of [
  'window.addEventListener("rootv-mini-mode"',
  'window.addEventListener("rootv-open-local-file"',
  'api/local/open-file',
  'action: "toggleMiniMode"',
  'action: "pomodoroTick"',
  "悬浮迷你置顶窗",
  'act.name === "play-clipboard"',
  'act.name === "pomodoro-toggle"',
  'act.name === "mini-mode"',
  'act.name === "search"',
  "parseSearchActionQuery",
  "formatMenuPomoLabel",
  "postRootvWindow",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo16_test: OK");
