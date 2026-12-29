// Tests for recommendation & custom context menu pure helpers in server/relay/assets/console.js
// Run: node tests/console_feed_ux_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 推荐与右键菜单的纯函数');
const end = source.indexOf('// ---- 推荐与右键菜单的纯函数到此 ----');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { fmtViews, filterFeedByDuration, pickHeroRecs, ctxMenuPos } = new Function(
  source.slice(begin, end) + '\nreturn { fmtViews, filterFeedByDuration, pickHeroRecs, ctxMenuPos };')();

// fmtViews
assert.equal(fmtViews(0, 'bilibili'), '');
assert.equal(fmtViews(950, 'bilibili'), '950播放');
assert.equal(fmtViews(12345, 'bilibili'), '1.2万播放');
assert.equal(fmtViews(200000000, 'bilibili'), '2亿播放');
assert.equal(fmtViews(420000, 'youtube'), '42万次观看');
assert.equal(fmtViews(320, 'youtube'), '320次观看');

// filterFeedByDuration
const sample = [
  { id: 'short', duration: 30 },
  { id: 'mid', duration: 300 },
  { id: 'long', duration: 900 },
  { id: 'unknown', duration: 0 },
];
assert.deepEqual(filterFeedByDuration(sample, 'all').map((x) => x.id), ['short', 'mid', 'long', 'unknown']);
assert.deepEqual(filterFeedByDuration(sample, 'long').map((x) => x.id), ['long']);
assert.deepEqual(filterFeedByDuration(sample, 'mid').map((x) => x.id), ['mid']);
assert.deepEqual(filterFeedByDuration(sample, 'noshort').map((x) => x.id), ['mid', 'long', 'unknown']);

// pickHeroRecs
const bili = [
  { id: 'b0', title: 'B0', source: 'bilibili', duration: 30, art: { url: 'u0' } },
  { id: 'b1', title: 'B1', source: 'bilibili', duration: 600, art: { url: 'u1' } },
  { id: 'b2', title: 'B2', source: 'bilibili', duration: 400, art: { url: 'u2' } },
  { id: 'b3', title: 'B3', source: 'bilibili', duration: 500, art: { url: '' } },
];
const yt = [
  { id: 'y1', title: 'Y1', source: 'youtube', duration: 900, art: { url: 'y1' } },
  { id: 'y2', title: 'Y2', source: 'youtube', duration: 700, art: { url: 'y2' } },
];
const fallback = [{ id: 'fb', title: 'Fallback' }];
const picked = pickHeroRecs(bili, yt, fallback);
assert.deepEqual(picked.map((x) => x.id), ['b1', 'y1', 'b2', 'y2']);
assert.equal(picked[0].kicker, 'B 站推荐');
assert.equal(picked[1].kicker, 'YouTube 推荐');
assert.equal(picked[0].heroRec, true);
assert.deepEqual(pickHeroRecs([], [], fallback), fallback);

// ctxMenuPos
assert.deepEqual(ctxMenuPos(100, 120, 200, 150, 1280, 720), { left: 100, top: 120 });
assert.deepEqual(ctxMenuPos(1200, 680, 200, 150, 1280, 720), { left: 1072, top: 562 });
assert.deepEqual(ctxMenuPos(-20, 2, 200, 150, 1280, 720), { left: 8, top: 8 });

console.log('console feed ux: ok');
