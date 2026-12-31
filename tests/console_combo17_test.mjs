// Tests for RooTV Milestone 4 (v0.5.2) Combo 17 pure helpers, CSS tokens, HTML markup, and JS wiring.
// Run: node tests/console_combo17_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 17 pure block ----
const b17 = jsSrc.indexOf("// ---- 组合17纯函数");
const e17 = jsSrc.indexOf("// ---- 组合17纯函数到此 ----");
assert.ok(b17 > 0 && e17 > b17, "pure block for Combo 17 is marked in console.js");
const ctx17 = {};
vm.runInNewContext(
  jsSrc.slice(b17, e17) + "\nObject.assign(globalThis, { VALID_ACCENTS, VALID_DENSITIES, normalizeAccent, normalizeDensity, kidsItemAllowed, pickNextFailoverLine, formatReminderLead });",
  ctx17,
);
const {
  VALID_ACCENTS,
  VALID_DENSITIES,
  normalizeAccent,
  normalizeDensity,
  kidsItemAllowed,
  pickNextFailoverLine,
  formatReminderLead,
} = ctx17;

// ---- VALID_ACCENTS & normalizeAccent ----
assert.deepEqual([...VALID_ACCENTS], ["coral", "ocean", "emerald", "violet", "amber", "rose"]);
for (const id of VALID_ACCENTS) assert.equal(normalizeAccent(id), id);
assert.equal(normalizeAccent("  OCEAN  "), "ocean");
assert.equal(normalizeAccent("unknown"), "coral");
assert.equal(normalizeAccent(""), "coral");
assert.equal(normalizeAccent(null), "coral");
assert.equal(normalizeAccent(undefined), "coral");

// ---- VALID_DENSITIES & normalizeDensity ----
assert.deepEqual([...VALID_DENSITIES], ["compact", "comfortable", "spacious"]);
for (const id of VALID_DENSITIES) assert.equal(normalizeDensity(id), id);
assert.equal(normalizeDensity(" Compact "), "compact");
assert.equal(normalizeDensity("SPACIOUS"), "spacious");
assert.equal(normalizeDensity("tiny"), "comfortable");
assert.equal(normalizeDensity(""), "comfortable");
assert.equal(normalizeDensity(null), "comfortable");

// ---- kidsItemAllowed ----
assert.equal(kidsItemAllowed({ title: "Horror Movie" }, []), true, "empty allowedTags allows all");
assert.equal(kidsItemAllowed({ title: "Horror Movie" }, null), true, "non-array allowedTags allows all");
assert.equal(kidsItemAllowed({ title: "小猪佩奇", genres: ["动画", "Comedy"] }, ["动画"]), true);
assert.equal(kidsItemAllowed({ title: "Kids Show", tags: "Animation, Family" }, ["family"]), true);
assert.equal(kidsItemAllowed({ group: "少儿频道", channel: "CCTV-14" }, ["少儿"]), true);
assert.equal(kidsItemAllowed({ category: "纪录片" }, ["纪录片"]), true);
assert.equal(kidsItemAllowed({ channel: "CCTV-14 少儿" }, ["cctv-14"]), true);
assert.equal(kidsItemAllowed({ title: "Tom & Jerry" }, ["jerry"]), true);
assert.equal(kidsItemAllowed({ title: "深夜惊悚片", genres: ["恐怖"] }, ["动画", "少儿"]), false);
assert.equal(kidsItemAllowed({}, ["动画"]), false);
assert.equal(kidsItemAllowed(null, ["动画"]), false);

// ---- pickNextFailoverLine ----
assert.equal(pickNextFailoverLine([], [], 0), -1);
assert.equal(pickNextFailoverLine([{}], [], 0), -1);
assert.equal(pickNextFailoverLine([{}, {}, {}], [], 0), 1);
assert.equal(pickNextFailoverLine([{}, {}, {}], [1], 0), 2);
assert.equal(pickNextFailoverLine([{}, {}, {}], [1, 2], 0), -1);
assert.equal(
  pickNextFailoverLine(
    [
      { ok: true, ms: 400 },
      { ok: false, ms: 50 },
      { ok: true, ms: 200 },
      { status: "ok", latency_ms: 120 },
    ],
    [],
    0,
  ),
  3,
  "prefers healthy line with lowest latency",
);
assert.equal(
  pickNextFailoverLine(
    [
      { status: "ok", ms: 300 },
      { bad: true, ms: 20 },
      { ms: 100 },
    ],
    [],
    0,
  ),
  2,
  "prefers unknown line over bad line",
);
assert.equal(
  pickNextFailoverLine(
    [
      { status: "ok", ms: 300 },
      { status: "ok", ms: 120 },
      { status: "ok", ms: 250 },
    ],
    [1],
    0,
  ),
  2,
);

// ---- formatReminderLead ----
assert.equal(formatReminderLead(1000, 1000), "已开播");
assert.equal(formatReminderLead(950, 1000), "已开播");
assert.equal(formatReminderLead(1030, 1000), "即将开播");
assert.equal(formatReminderLead(1060, 1000), "即将开播");
assert.equal(formatReminderLead(1061, 1000), "还有 2 分钟");
assert.equal(formatReminderLead(1300, 1000), "还有 5 分钟");
assert.equal(formatReminderLead(NaN, 1000), "");

// ---- console.css accent & density tokens + guardrails ----
const expectedAccents = {
  coral: ["#ff6b3d", "#ffb05a"],
  ocean: ["#2f8cff", "#6bc5ff"],
  emerald: ["#22b573", "#6be3a6"],
  violet: ["#8b5cf6", "#c084fc"],
  amber: ["#f59e0b", "#fcd34d"],
  rose: ["#f43f5e", "#fb7185"],
};
for (const [id, [b1, b2]] of Object.entries(expectedAccents)) {
  const re = new RegExp(`:root\\[data-accent="${id}"\\]\\s*\\{[^}]*--brand:\\s*${b1}[^}]*--brand-2:\\s*${b2}`, "i");
  assert.ok(re.test(cssSrc), `console.css missing accent token for ${id}`);
}
const expectedDensities = {
  compact: ["144px", "216px", "22px", "16px"],
  comfortable: ["176px", "260px", "34px", "24px"],
  spacious: ["212px", "310px", "40px", "30px"],
};
for (const [id, [pm, wm, gy, gx]] of Object.entries(expectedDensities)) {
  const re = new RegExp(
    `:root\\[data-density="${id}"\\]\\s*\\{[^}]*--pgrid-min:\\s*${pm}[^}]*--wgrid-min:\\s*${wm}[^}]*--grid-gap-y:\\s*${gy}[^}]*--grid-gap-x:\\s*${gx}`,
    "i",
  );
  assert.ok(re.test(cssSrc), `console.css missing density token for ${id}`);
}
assert.ok(/\.pgrid\s*\{[^}]*var\(--pgrid-min/.test(cssSrc), ".pgrid must use --pgrid-min");
assert.ok(/\.wgrid\s*\{[^}]*var\(--wgrid-min/.test(cssSrc), ".wgrid must use --wgrid-min");
assert.ok(/\.pgrid\s*\{[^}]*var\(--grid-gap-y/.test(cssSrc), ".pgrid must use --grid-gap-y");
assert.ok(/\.wgrid\s*\{[^}]*var\(--grid-gap-x/.test(cssSrc), ".wgrid must use --grid-gap-x");
assert.ok(cssSrc.includes("#kidsLockOverlay"), "console.css must style #kidsLockOverlay");
assert.ok(cssSrc.includes("html.rootv-kids-mode"), "console.css must style html.rootv-kids-mode");
assert.ok(cssSrc.includes("#epgReminderToast"), "console.css must style #epgReminderToast");
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");

// ---- console.html markers ----
for (const id of VALID_ACCENTS) {
  assert.ok(htmlSrc.includes(`data-accent-pick="${id}"`), `console.html missing data-accent-pick="${id}"`);
}
for (const id of VALID_DENSITIES) {
  assert.ok(htmlSrc.includes(`data-density-pick="${id}"`), `console.html missing data-density-pick="${id}"`);
}
for (const marker of [
  'id="kidsModeRow"',
  'id="kidsModeSummary"',
  'id="kidsSetupBtn"',
  'id="kidsSheet"',
  'id="kidsEnabledSw"',
  'id="kidsDailyLimit"',
  'id="kidsTagsInput"',
  'id="kidsCurPin"',
  'id="kidsNewPin"',
  'id="kidsSaveBtn"',
  'id="kidsResetTodayBtn"',
  'id="kidsLockOverlay"',
  'id="kidsUnlockPin"',
  'id="kidsUnlockBtn"',
  'id="kidsDisableBtn"',
  'id="epgReminderToast"',
  'id="epgRemSwitch"',
  'value="30"',
  'value="60"',
  'value="90"',
  'value="120"',
  'value="0"',
]) {
  assert.ok(htmlSrc.includes(marker), `console.html missing ${marker}`);
}

// ---- handlePcRemoteCmd "search" action runtime test ----
const fnStart = jsSrc.indexOf("async function handlePcRemoteCmd(cmd) {");
const fnEnd = jsSrc.indexOf('\n  } else if (a === "volume") {', fnStart);
assert.ok(fnStart > 0 && fnEnd > fnStart, "handlePcRemoteCmd search branch found");
const searchBranchStart = jsSrc.indexOf('} else if (a === "search") {', fnStart);
assert.ok(searchBranchStart > fnStart && searchBranchStart < fnEnd, "search branch sits inside handlePcRemoteCmd");
const opened = [];
const toasts = [];
const cmdCtx = {
  openCmdk: (q) => opened.push(q),
  toast: (m) => toasts.push(m),
  cmd: null,
};
const runnerSrc = `
async function run(cmd) {
  const a = cmd.action, p = cmd.payload || {};
  if (false) {
  ${jsSrc.slice(searchBranchStart, fnEnd)}
  }
}
`;
vm.runInNewContext(runnerSrc, cmdCtx);
await cmdCtx.run({ action: "search", payload: { query: "  流浪地球  " } });
assert.deepEqual(opened, ["流浪地球"]);
assert.deepEqual(toasts, ["手机推送搜索：「流浪地球」"]);
await cmdCtx.run({ action: "search", payload: { query: "   " } });
assert.equal(opened.length, 1, "blank query should be ignored");

// ---- JS wiring markers ----
for (const marker of [
  'rootv.accent',
  'rootv.density',
  'document.documentElement.dataset.accent',
  'document.documentElement.dataset.density',
  'api/kids/status',
  'api/kids/heartbeat',
  'api/kids/config',
  'api/kids/reset-today',
  'rootv-kids-mode',
  '线路卡顿，已自动切换至备用线路',
  'api/epg/reminders/add',
  'api/epg/reminders/delete',
  'api/epg/reminders/ack',
  'data-poprem',
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo17_test: OK");
