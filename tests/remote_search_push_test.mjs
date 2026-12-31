// Tests for Milestone 4 (v0.5.2) Mobile Remote #21: voice & text search push to PC/TV.
// Run: node tests/remote_search_push_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const remotePath = new URL("../server/relay/assets/remote.html", import.meta.url);
const remoteSrc = fs.readFileSync(remotePath, "utf8");

// ---- 1. Extract and syntax-check all inline <script> blocks ----
const scriptRe = /<script(?:\s+[^>]*)?>([\s\S]*?)<\/script>/gi;
const scripts = [];
let match;
while ((match = scriptRe.exec(remoteSrc)) !== null) {
  const openTag = match[0].slice(0, match[0].indexOf(">") + 1);
  if (/\bsrc\s*=/i.test(openTag)) continue;
  scripts.push(match[1]);
}
assert.ok(scripts.length > 0, "remote.html should contain at least one inline <script>");
scripts.forEach((code, idx) => {
  new vm.Script(code, { filename: `remote.html#script-${idx}` });
});

// ---- 2. HTML / CSS / JS markers & existing search behavior intact ----
for (const marker of [
  'id="rVoiceBtn"',
  'id="rPushSearchBtn"',
  'id="rVoiceStatus"',
  "推到电脑搜",
  "SpeechRecognition",
  "webkitSpeechRecognition",
  'rec.lang = "zh-CN"',
  "hapticTap",
  'call("POST", "api/pc/command", { action: "search", query })',
  ".rvoice-btn[hidden] { display: none; }",
  ".rvoice-btn.listening",
  'id="q"',
  'id="castbox"',
  'id="play"',
  "api/search/local",
  "api/cast",
  "nolite",
  "noguest",
  "data-ic=\"mic\"",
]) {
  assert.ok(remoteSrc.includes(marker), `remote.html missing ${marker}`);
}

// ---- 3. Extract and exercise voice & search-push helper functions in node:vm ----
const begin = remoteSrc.indexOf("// ---- 语音与推送搜索辅助函数");
const end = remoteSrc.indexOf("// ---- 语音与推送搜索辅助函数到此 ----");
assert.ok(begin > 0 && end > begin, "voice/search-push helper block markers missing in remote.html");

const ctx = {};
vm.runInNewContext(remoteSrc.slice(begin, end), ctx);

const {
  getSpeechRecognitionCtor,
  normalizeSearchQuery,
  formatVoiceError,
  pushSearchQueryToPc,
} = ctx;

// getSpeechRecognitionCtor
const StdCtor = function SpeechRec() {};
const WebkitCtor = function WebkitSpeechRec() {};
assert.equal(getSpeechRecognitionCtor({ SpeechRecognition: StdCtor, webkitSpeechRecognition: WebkitCtor }), StdCtor);
assert.equal(getSpeechRecognitionCtor({ webkitSpeechRecognition: WebkitCtor }), WebkitCtor);
assert.equal(getSpeechRecognitionCtor({}), null);
assert.equal(getSpeechRecognitionCtor(null), null);

// normalizeSearchQuery
assert.equal(normalizeSearchQuery("  流浪地球 2  "), "流浪地球 2");
assert.equal(normalizeSearchQuery(""), "");
assert.equal(normalizeSearchQuery(null), "");
assert.equal(normalizeSearchQuery(undefined), "");
assert.equal(normalizeSearchQuery("a".repeat(200)).length, 120);

// formatVoiceError
assert.match(formatVoiceError("not-allowed"), /麦克风权限/);
assert.match(formatVoiceError("service-not-allowed"), /麦克风权限/);
assert.match(formatVoiceError("no-speech"), /没听到/);
assert.match(formatVoiceError("audio-capture"), /麦克风/);
assert.match(formatVoiceError("network"), /网络/);
assert.equal(formatVoiceError("aborted"), "");
assert.match(formatVoiceError("something-else"), /文字输入/);

// pushSearchQueryToPc: empty query
{
  const toasts = [];
  let called = 0;
  let vibrated = 0;
  const res = await pushSearchQueryToPc("   ", {
    pc: { online: true, name: "客厅电脑" },
    call: async () => { called++; return { ok: true }; },
    toast: (msg, bad) => toasts.push({ msg, bad }),
    haptic: () => { vibrated++; },
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "empty");
  assert.equal(called, 0);
  assert.equal(vibrated, 0);
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0].bad, true);
}

// pushSearchQueryToPc: lite mode
{
  const toasts = [];
  let called = 0;
  const res = await pushSearchQueryToPc("CCTV1", {
    lite: true,
    pc: { online: true, name: "客厅电脑" },
    call: async () => { called++; return { ok: true }; },
    toast: (msg, bad) => toasts.push({ msg, bad }),
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "lite");
  assert.equal(called, 0);
  assert.equal(toasts[0].bad, true);
  assert.match(toasts[0].msg, /精简版/);
}

// pushSearchQueryToPc: offline PC
{
  const toasts = [];
  let called = 0;
  const res = await pushSearchQueryToPc("三体", {
    pc: { online: false, name: "书房 Mac" },
    call: async () => { called++; return { ok: true }; },
    toast: (msg, bad) => toasts.push({ msg, bad }),
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "offline");
  assert.equal(called, 0);
  assert.equal(toasts[0].bad, true);
  assert.match(toasts[0].msg, /书房 Mac/);
  assert.match(toasts[0].msg, /未在线/);
}

// pushSearchQueryToPc: missing PC object
{
  const toasts = [];
  const res = await pushSearchQueryToPc("新闻联播", {
    pc: null,
    call: async () => { throw new Error("should not call"); },
    toast: (msg, bad) => toasts.push({ msg, bad }),
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "offline");
  assert.equal(toasts[0].bad, true);
  assert.match(toasts[0].msg, /电脑端/);
}

// pushSearchQueryToPc: success
{
  const toasts = [];
  const calls = [];
  let vibrated = 0;
  const res = await pushSearchQueryToPc("  黑神话 悟空  ", {
    pc: { online: true, name: "书房 Mac" },
    call: async (method, path, body) => {
      calls.push({ method, path, body });
      return { ok: true };
    },
    toast: (msg, bad) => toasts.push({ msg, bad }),
    haptic: () => { vibrated++; },
  });
  assert.equal(res.ok, true);
  assert.equal(vibrated, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    { method: "POST", path: "api/pc/command", body: { action: "search", query: "黑神话 悟空" } },
  ]);
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0].bad, undefined);
  assert.equal(toasts[0].msg, "已推到电脑搜索：黑神话 悟空");
}

// pushSearchQueryToPc: server rejected
{
  const toasts = [];
  const res = await pushSearchQueryToPc("漫长的季节", {
    pc: { online: true, name: "书房 Mac" },
    call: async () => ({ ok: false, error: "不支持的操作" }),
    toast: (msg, bad) => toasts.push({ msg, bad }),
  });
  assert.equal(res.ok, false);
  assert.equal(toasts[0].bad, true);
  assert.equal(toasts[0].msg, "不支持的操作");
}

// pushSearchQueryToPc: network error
{
  const toasts = [];
  const res = await pushSearchQueryToPc("奥本海默", {
    pc: { online: true, name: "书房 Mac" },
    call: async () => { throw new Error("网络断开"); },
    toast: (msg, bad) => toasts.push({ msg, bad }),
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "error");
  assert.equal(toasts[0].bad, true);
  assert.equal(toasts[0].msg, "网络断开");
}

console.log("remote_search_push_test: OK");
