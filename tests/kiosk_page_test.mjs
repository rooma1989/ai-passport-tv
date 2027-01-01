// Tests for Milestone 8 (v0.5.6) LAN Guest Kiosk page (#32).
// Run: node tests/kiosk_page_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const kioskPath = new URL("../server/relay/assets/kiosk.html", import.meta.url);
const src = fs.readFileSync(kioskPath, "utf8");

// ---- 1. Extract and syntax-check all inline <script> blocks via vm.Script ----
const scriptRe = /<script(?:\s+[^>]*)?>([\s\S]*?)<\/script>/gi;
const inlineScripts = [];
let match;
while ((match = scriptRe.exec(src)) !== null) {
  const openTag = match[0].slice(0, match[0].indexOf(">") + 1);
  assert.ok(!/\bsrc\s*=/i.test(openTag), `kiosk.html must not load external script: ${openTag}`);
  inlineScripts.push(match[1]);
}
assert.ok(inlineScripts.length > 0, "kiosk.html should contain at least one inline <script>");
inlineScripts.forEach((code, idx) => {
  new vm.Script(code, { filename: `kiosk.html#script-${idx}` });
});

// ---- 2. Assert required API, UX, CSP, and security markers ----
for (const marker of [
  "api/kiosk/catalog",
  "api/kiosk/request",
  "?t=",
  "X-Kiosk-Token",
  "rootv.kioskGuest",
  "电影",
  "剧集",
  "直播",
  "已点列表",
  "点播 / 想看",
  "派对点播链接已失效，请向主人重新扫码",
  "prefers-color-scheme",
  "#ff6b3d",
  "guest_name",
]) {
  assert.ok(src.includes(marker), `kiosk.html missing required marker: ${marker}`);
}

// No inline event handlers, no eval, no innerHTML, no external CDN script/link tags
assert.ok(!/\bonclick\s*=/i.test(src), "kiosk.html must not contain inline onclick=");
assert.ok(!/\bon(change|input|load|error|submit|keyup|keydown)\s*=/i.test(src), "kiosk.html must not contain inline event handlers");
assert.ok(!/<script[^>]+src\s*=/i.test(src), "kiosk.html must not contain external <script src=>");
assert.ok(!/<link[^>]+href\s*=\s*["']https?:/i.test(src), "kiosk.html must not load external CDN stylesheets");
assert.ok(!/\beval\s*\(/.test(src), "kiosk.html must not call eval()");
assert.ok(!/\bnew\s+Function\b/.test(src), "kiosk.html must not use new Function");
assert.ok(!/\.innerHTML\b/.test(src), "kiosk.html must avoid innerHTML for zero-XSS safety");
assert.ok(!/document\.write\s*\(/.test(src), "kiosk.html must not call document.write");

// ---- 3. Verify escaping & DOM/data helper functions inside node:vm ----
const begin = src.indexOf("// ---- 点播台安全与数据辅助函数 ----");
const end = src.indexOf("// ---- 点播台安全与数据辅助函数到此 ----");
assert.ok(begin > 0 && end > begin, "helper block markers missing in kiosk.html");

const ctx = { Date, Set, Array, Number, String, Math, Object };
vm.runInNewContext(src.slice(begin, end), ctx);

const {
  esc,
  safeImageUrl,
  normalizeKind,
  formatCountdown,
  computeRemainingSeconds,
  normalizeCatalog,
  filterItems,
  buildRequestPayload,
  prependUniqueRequest,
  formatCooldownMessage,
} = ctx;

// esc() XSS escaping
assert.equal(
  esc(`<img src=x onerror="alert('xss')">&`),
  "&lt;img src=x onerror=&quot;alert(&#39;xss&#39;)&quot;&gt;&amp;"
);
assert.equal(esc(null), "");
assert.equal(esc(undefined), "");

// safeImageUrl() rejects external origins (CSP) and dangerous schemes, allows same-origin /tv/ & kiosk art with token
assert.equal(safeImageUrl("https://example.com/poster.jpg"), "");
assert.equal(safeImageUrl("http://192.168.1.2:8080/p.png"), "");
assert.equal(safeImageUrl("/tv/icon-180.png"), "/tv/icon-180.png");
assert.equal(safeImageUrl("api/kiosk/art?id=42", "tok 1"), "api/kiosk/art?id=42&t=tok%201");
assert.equal(safeImageUrl("/tv/api/kiosk/art?id=42", "tok1"), "/tv/api/kiosk/art?id=42&t=tok1");
assert.equal(safeImageUrl("api/kiosk/art?id=42&t=keep", "tok1"), "api/kiosk/art?id=42&t=keep");
assert.equal(safeImageUrl("//evil.example/a.png"), "");
assert.equal(safeImageUrl("javascript:alert(1)"), "");
assert.equal(safeImageUrl("data:image/svg+xml,<svg onload=alert(1)>"), "");

// normalizeKind()
assert.equal(normalizeKind("movie"), "movie");
assert.equal(normalizeKind("series"), "show");
assert.equal(normalizeKind("tv"), "show");
assert.equal(normalizeKind("channel"), "live");
assert.equal(normalizeKind("live"), "live");

// formatCountdown()
assert.equal(formatCountdown(0), "00:00");
assert.equal(formatCountdown(65), "01:05");
assert.equal(formatCountdown(3661), "1:01:01");
assert.equal(formatCountdown(-10), "00:00");

// computeRemainingSeconds()
assert.equal(computeRemainingSeconds({ expires_in: 120 }, 1000), 120);
assert.equal(computeRemainingSeconds({ session: { expires_at: 1100 } }, 1000 * 1000), 100);
assert.equal(computeRemainingSeconds({ expires_at: "2026-01-01T00:01:00Z" }, Date.parse("2026-01-01T00:00:00Z")), 60);

// normalizeCatalog() handles grouped + flat payloads, reads raw.art, and sanitizes image URLs
const catalog = normalizeCatalog({
  label: "周五观影夜",
  movies: [
    { title: "流浪地球2", key: "m1", year: 2023, poster: "javascript:alert(1)" },
    { title: "星际穿越", key: "m2", year: 2014, art: "api/kiosk/art?id=m2" },
  ],
  shows: [{ name: "三体", id: "s1", episodes: 30, art: "/tv/api/kiosk/art?id=s1" }],
  channels: [{ name: "CCTV-5", channel_id: "c5", group: "体育" }],
  requests: [{ title: "三体", kind: "show", key: "s1", guest_name: "阿明", ts: 1700000000 }],
}, "tok123");
assert.equal(catalog.label, "周五观影夜");
assert.equal(catalog.movies.length, 2);
assert.equal(catalog.movies[0].img, "");
assert.equal(catalog.movies[1].img, "api/kiosk/art?id=m2&t=tok123");
assert.equal(catalog.shows.length, 1);
assert.equal(catalog.shows[0].img, "/tv/api/kiosk/art?id=s1&t=tok123");
assert.equal(catalog.live.length, 1);
assert.equal(catalog.requests.length, 1);
assert.equal(catalog.requests[0].guest_name, "阿明");

// filterItems()
assert.equal(filterItems(catalog.movies, "流浪").length, 1);
assert.equal(filterItems(catalog.live, "体育").length, 1);
assert.equal(filterItems(catalog.shows, "不存在").length, 0);

// buildRequestPayload()
assert.deepEqual(
  JSON.parse(JSON.stringify(buildRequestPayload({ title: "星际穿越", kind: "movie", key: "mv-1" }, "  小王  "))),
  { title: "星际穿越", kind: "movie", key: "mv-1", guest_name: "小王" }
);
assert.deepEqual(
  JSON.parse(JSON.stringify(buildRequestPayload({ title: "CCTV-1", kind: "channel", key: "c1" }, ""))),
  { title: "CCTV-1", kind: "live", key: "c1", guest_name: "来宾" }
);

// prependUniqueRequest()
const updated = prependUniqueRequest(catalog.requests, {
  id: "new-1",
  title: "流浪地球2",
  kind: "movie",
  key: "m1",
  guest_name: "小王",
});
assert.equal(updated.length, 2);
assert.equal(updated[0].title, "流浪地球2");

// formatCooldownMessage()
assert.equal(formatCooldownMessage({ message: "请 12 秒后再点播" }, null), "请 12 秒后再点播");
assert.match(formatCooldownMessage({}, "15"), /15/);
assert.match(formatCooldownMessage(null, null), /频繁/);

console.log("kiosk_page_test.mjs: all checks passed");
