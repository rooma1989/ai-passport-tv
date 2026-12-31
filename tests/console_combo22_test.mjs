// Tests for RooTV Milestone 9 (v0.5.7) Combo 22 pure helpers, CSS rules, HTML markup, and JS wiring.
// Run: node tests/console_combo22_test.mjs
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

// ---- Load Combo 22 pure block ----
const b22 = jsSrc.indexOf("// ---- 组合22纯函数");
const e22 = jsSrc.indexOf("// ---- 组合22纯函数到此 ----");
assert.ok(b22 > 0 && e22 > b22, "pure block for Combo 22 is marked in console.js");
const ctx22 = { URL };
vm.runInNewContext(
  jsSrc.slice(b22, e22) +
    "\nObject.assign(globalThis, { multiviewAudioStates, validateWebhookUrlClient, filterSpotlightPayload, formatBackupDiffSummary });",
  ctx22,
);
const {
  multiviewAudioStates,
  validateWebhookUrlClient,
  filterSpotlightPayload,
  formatBackupDiffSummary,
} = ctx22;

const sha256 = (s) => crypto.createHash("sha256").update(s, "utf8").digest("hex");

// ---- multiviewAudioStates ----
assert.deepEqual([...multiviewAudioStates(4, -1)], [true, true, true, true], "-1 mutes all slots");
assert.deepEqual([...multiviewAudioStates(4, 0)], [false, true, true, true], "slot 0 unmuted only");
assert.deepEqual([...multiviewAudioStates(4, 2)], [true, true, false, true], "slot 2 unmuted only");
assert.deepEqual([...multiviewAudioStates(4, 3)], [true, true, true, false], "slot 3 unmuted only");
assert.deepEqual([...multiviewAudioStates(4, 9)], [true, true, true, true], "out-of-range mutes all");
assert.deepEqual([...multiviewAudioStates(0, 0)], [], "0 slots returns empty");
assert.deepEqual([...multiviewAudioStates(4, 1.5)], [true, true, true, true], "non-integer mutes all");

// ---- validateWebhookUrlClient ----
assert.equal(validateWebhookUrlClient("https://hooks.example.com/rootv").ok, true);
assert.equal(validateWebhookUrlClient("https://discord.com/api/webhooks/123/abc").ok, true);
assert.equal(validateWebhookUrlClient("http://hooks.example.com/rootv").ok, false, "reject http://");
assert.equal(validateWebhookUrlClient("").ok, false, "reject empty");
assert.equal(validateWebhookUrlClient("not-a-url").ok, false, "reject invalid url");
for (const bad of [
  "https://localhost/hook",
  "https://sub.localhost/hook",
  "https://nas.local/hook",
  "https://127.0.0.1/hook",
  "https://127.1.2.3:8443/hook",
  "https://10.0.0.5/hook",
  "https://192.168.1.10/hook",
  "https://172.16.0.1/hook",
  "https://172.31.255.1/hook",
  "https://169.254.169.254/latest",
  "https://100.64.0.1/hook",
  "https://0.0.0.0/hook",
  "https://[::1]/hook",
  "https://[fc00::1]/hook",
  "https://[fd12:3456::1]/hook",
  "https://[fe80::1]/hook",
  "https://[::ffff:127.0.0.1]/hook",
  "https://[::ffff:192.168.1.1]/hook",
]) {
  const res = validateWebhookUrlClient(bad);
  assert.equal(res.ok, false, `must reject private/local host: ${bad}`);
  assert.ok(res.reason && res.reason.length > 0, `must include reason for ${bad}`);
}
assert.equal(validateWebhookUrlClient("https://172.32.0.1/hook").ok, true, "172.32 is public");

// ---- filterSpotlightPayload ----
const hidden = new Set([
  sha256("secret-id"),
  sha256("lib:m2"),
  sha256("show:s3"),
  sha256("Secret Title"),
  "direct-blocked-key",
]);
const mixed = [
  { id: "m1", key: "lib:m1", title: "Normal Movie", subtitle: "2024 · 电影", kind: "movie", extra: "strip-me" },
  { id: "secret-id", title: "Hidden By Id", kind: "movie" },
  { id: "m2", title: "Hidden By lib Prefix", kind: "movie" },
  { id: "s3", key: "show:s3", title: "Hidden By Key", kind: "show" },
  { id: "m4", title: "Secret Title", kind: "movie" },
  { id: "m5", key: "direct-blocked-key", title: "Direct Key Block", kind: "movie" },
  { id: "m6", title: "Vault Flagged", kind: "movie", vault: true },
  { id: "m7", title: "Hidden Flagged", kind: "movie", hidden: true },
  { id: "", title: "Missing ID", kind: "movie" },
  { id: "m8", title: "", kind: "movie" },
  { id: "lib:m9", key: "lib:m9", title: "Safe Film", subtitle: "2025", kind: "movie" },
];
const filtered = filterSpotlightPayload(mixed, hidden);
assert.equal(filtered.length, 2, "all vault/hidden/invalid items must be stripped");
assert.deepEqual(
  { ...filtered[0] },
  { id: "m1", title: "Normal Movie", subtitle: "2024 · 电影", kind: "movie" },
  "exact output shape without extra fields",
);
assert.deepEqual(
  { ...filtered[1] },
  { id: "lib:m9", title: "Safe Film", subtitle: "2025", kind: "movie" },
);

const many = Array.from({ length: 260 }, (_, i) => ({
  id: `item-${i}`,
  title: `Title ${i}`,
  subtitle: "2025",
  kind: "movie",
}));
const capped = filterSpotlightPayload(many, new Set());
assert.equal(capped.length, 200, "spotlight payload capped at 200 entries");
assert.deepEqual(Object.keys(capped[0]).sort(), ["id", "kind", "subtitle", "title"]);

// ---- formatBackupDiffSummary ----
assert.equal(formatBackupDiffSummary({ empty: true }), "暂无可用备份");
assert.equal(formatBackupDiffSummary(null), "暂无可用备份");
assert.equal(
  formatBackupDiffSummary({ added: 3, modified: 2, unchanged: 40, removed: 1 }),
  "新增 3 · 变更 2 · 未变 40 · 移除 1",
);
assert.equal(
  formatBackupDiffSummary({ added: 1, changed: 4, unchanged: 9, removed: 0 }),
  "新增 1 · 变更 4 · 未变 9 · 移除 0",
);

// ---- CSS assertions ----
for (const sel of [
  "#multiviewOverlay",
  ".mv-head",
  ".mv-grid",
  ".mv-tile",
  ".mv-tile.active-audio",
  ".mv-tile.expanded",
  "@media (max-width: 820px)",
  ':root[data-power-save="1"] #multiviewOverlay',
  "#webhookSettingsBox",
  "#backupDiffCard",
  ':root[data-power-save="1"] #webhookSettingsBox',
  ':root[data-power-save="1"] #backupDiffCard',
]) {
  assert.ok(cssSrc.includes(sel), `console.css must define ${sel}`);
}
assert.ok(!/video\s*\{[^}]*filter\s*:/i.test(cssSrc), "console.css must not apply default filter on <video>");
assert.ok(!/#pcwin video\s*\{[^}]*transform\s*:/i.test(cssSrc), "console.css must not apply default transform on #pcwin video");
const c22CssIdx = cssSrc.indexOf("/* ==== Combo 22");
assert.ok(c22CssIdx > 0, "Combo 22 CSS section present");
const c22Css = cssSrc.slice(c22CssIdx);
assert.ok(!/video\s*\{/i.test(c22Css), "Combo 22 CSS must not target <video>");
assert.ok(!/\.mv-vid\s*\{[^}]*(filter|transform)\s*:/i.test(c22Css), ".mv-vid must have zero default filter/transform");

// ---- HTML assertions ----
for (const token of [
  'id="multiviewOverlay"',
  'id="liveMultiviewBtn"',
  '四分屏 (2×2)',
  '全部静音',
  '退出四分屏',
  'data-mv-slot="0"',
  'data-mv-slot="1"',
  'data-mv-slot="2"',
  'data-mv-slot="3"',
  'id="webhookSettingsBox"',
  'id="whEnabledSw"',
  'id="whProvider"',
  'value="generic"',
  'value="discord"',
  'value="telegram"',
  'value="bark"',
  'id="whUrlInput"',
  'data-wh-event="library_new"',
  'data-wh-event="dvr_done"',
  'data-wh-event="backup_done"',
  'data-wh-event="health_warn"',
  'id="whSaveBtn"',
  'id="whTestBtn"',
  'id="backupDiffCard"',
  'id="backupDiffBtn"',
  '对比最近备份差异',
  'id="backupOffsitePath"',
  'id="backupOffsiteBtn"',
  '归档到本机/NAS 目录',
]) {
  assert.ok(htmlSrc.includes(token), `console.html missing ${token}`);
}

// ---- JS wiring assertions ----
for (const marker of [
  "multiviewAudioStates(",
  "validateWebhookUrlClient(",
  "filterSpotlightPayload(",
  "formatBackupDiffSummary(",
  "api/admin/webhooks",
  "api/admin/webhooks/save",
  "api/admin/webhooks/test",
  "api/admin/backup/diff",
  "api/admin/backup/offsite",
  "target_dir: target",
  'action: "syncSpotlight"',
  'action: "clearSpotlight"',
  '"mv-" + slot + "-" + CLIENT_ID',
  "api/watch/stop",
  'title: "直播四分屏 (2×2)"',
  "hasMacWinBridge()",
  "syncSpotlightFromLib()",
  "clearSpotlightBridge()",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo22_test: OK");
