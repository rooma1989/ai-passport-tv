import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");

function extract(name) {
  const re = new RegExp(`function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`);
  const m = src.match(re);
  assert.ok(m, `Could not extract ${name} from console.js`);
  return m[0];
}

const plLabelsMatch = src.match(/const PL_SITE_LABELS = \{[\s\S]*?\};/);
assert.ok(plLabelsMatch, "Could not extract PL_SITE_LABELS");

const ctx = {};
vm.runInNewContext(
  [
    extract("seekPreviewBucket"),
    extract("seekTipLeft"),
    extract("formatBytes"),
    extract("formatBitrate"),
    extract("mediaTechBadges"),
    plLabelsMatch[0],
    extract("plCanonical"),
    extract("plReorderKeys"),
  ].join("\n"),
  ctx,
);

// seekPreviewBucket
assert.equal(ctx.seekPreviewBucket(0, 600), 0);
assert.equal(ctx.seekPreviewBucket(12.2, 600), 10);
assert.equal(ctx.seekPreviewBucket(13.1, 600), 15);
assert.equal(ctx.seekPreviewBucket(600, 600), 600);
assert.equal(ctx.seekPreviewBucket(103, 3600), 100);
assert.equal(ctx.seekPreviewBucket(108, 3600), 110);
assert.equal(ctx.seekPreviewBucket(112, 9000), 105);
assert.equal(ctx.seekPreviewBucket(115, 9000), 120);
assert.equal(ctx.seekPreviewBucket(-5, 600), 0);
assert.equal(ctx.seekPreviewBucket(Number.NaN, 600), 0);

// seekTipLeft
assert.equal(ctx.seekTipLeft(0, 800, 176), 88);
assert.equal(ctx.seekTipLeft(800, 800, 176), 712);
assert.equal(ctx.seekTipLeft(400, 800, 176), 400);
assert.equal(ctx.seekTipLeft(10, 800, 40), 24);
assert.equal(ctx.seekTipLeft(20, 40, 176), 20);

// formatBytes & formatBitrate
assert.equal(ctx.formatBytes(0), "—");
assert.equal(ctx.formatBytes(512), "512 B");
assert.equal(ctx.formatBytes(2048), "2 KB");
assert.equal(ctx.formatBytes(5.25 * 1024 * 1024), "5.3 MB");
assert.equal(ctx.formatBytes(2.5 * 1024 * 1024 * 1024), "2.50 GB");
assert.equal(ctx.formatBytes(14.23 * 1024 * 1024 * 1024), "14.2 GB");
assert.equal(ctx.formatBitrate(0), "");
assert.equal(ctx.formatBitrate(256000), "256 kbps");
assert.equal(ctx.formatBitrate(5400000), "5.40 Mbps");
assert.equal(ctx.formatBitrate(18400000), "18.4 Mbps");

// mediaTechBadges
const badges = ctx.mediaTechBadges({
  ok: true,
  size: 15 * 1024 * 1024 * 1024,
  bitrate: 18400000,
  bitrate_estimated: false,
  video: { resolution: "4K", codec: "hevc", hdr: "HDR10", bit_depth: 10, fps: 23.98 },
  audios: [{ label: "国语 · EAC3 · 5.1" }],
});
assert.deepEqual(Array.from(badges, (b) => b.text), [
  "4K", "HEVC", "HDR10", "10-bit", "23.98 fps", "18.4 Mbps", "15.0 GB", "国语 · EAC3 · 5.1",
]);
assert.equal(badges[0].cls, "res");
assert.equal(badges[2].cls, "hdr");

const estBadges = ctx.mediaTechBadges({
  ok: true, size: 1024 * 1024, bitrate: 1500000, bitrate_estimated: true, video: { codec: "h264", bit_depth: 8 }, audios: [],
});
assert.ok(estBadges.some((b) => b.text === "≈1.50 Mbps"));
assert.ok(!estBadges.some((b) => b.text === "8-bit"));

// plCanonical
const bili = ctx.plCanonical({
  source: "bilibili",
  title: "测试视频",
  subtitle: "UP主",
  art: { url: "https://i0.hdslb.com/a.jpg", ratio: "wide" },
  duration: 123.6,
  play: { kind: "feed", site: "bilibili", id: "BV1xx411c7mD" },
});
assert.equal(bili.key, "bilibili:BV1xx411c7mD");
assert.equal(bili.site, "bilibili");
assert.equal(bili.ratio, "wide");
assert.equal(bili.duration, 124);
assert.equal(ctx.plCanonical({ source: "unknown", id: "1" }), null);

const cn = ctx.plCanonical({
  source: "youku",
  title: "疾风劲草",
  play: { kind: "cnplat", site: "youku", id: "https://v.youku.com/v_show/id_X123.html" },
});
assert.equal(cn.site, "youku");
assert.ok(cn.key.startsWith("youku:"));

// plReorderKeys
const items = [{ key: "a" }, { key: "b" }, { key: "c" }];
assert.deepEqual(Array.from(ctx.plReorderKeys(items, 1, -1)), ["b", "a", "c"]);
assert.deepEqual(Array.from(ctx.plReorderKeys(items, 1, 1)), ["a", "c", "b"]);
assert.deepEqual(Array.from(ctx.plReorderKeys(items, 0, -1)), ["a", "b", "c"]);
assert.deepEqual(Array.from(ctx.plReorderKeys(items, 2, 1)), ["a", "b", "c"]);

console.log("console_combo4_test: ok");
