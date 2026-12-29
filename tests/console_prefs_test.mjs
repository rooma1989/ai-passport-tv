// Tests for per-show playback preferences & next-episode pre-buffering helpers in server/relay/assets/console.js
// Run: node tests/console_prefs_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 单剧偏好记忆的纯函数');
const end = source.indexOf('// ---- 单剧偏好记忆的纯函数到此 ----');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { SHOW_PREFS_MAX, watchPrefKey, prefGet, prefPut, shouldPrereadNext } = new Function(
  source.slice(begin, end) + '\nreturn { SHOW_PREFS_MAX, watchPrefKey, prefGet, prefPut, shouldPrereadNext };')();

// watchPrefKey
assert.equal(watchPrefKey(null), '');
assert.equal(watchPrefKey({ parts: { kind: 'library', show: '良医' }, name: '第 1 集' }), 'libshow:良医');
assert.equal(watchPrefKey({ parts: { kind: 'library', name: '信号' } }), 'libshow:信号');
assert.equal(watchPrefKey({ parts: { kind: 'library' }, name: '  老友记  ' }), 'libshow:老友记');
assert.equal(watchPrefKey({ again: { library: 'abc123' } }), 'lib:abc123');
assert.equal(watchPrefKey({ channel: 'sr01' }), 'ch:sr01');
assert.equal(watchPrefKey({ channel: 'up12' }), 'ch:up12');
assert.equal(watchPrefKey({ channel: 'live01' }), '');
assert.equal(watchPrefKey({ video: { site: 'youtube', id: 'dQw4w9WgXcQ' } }), 'vid:youtube:dQw4w9WgXcQ');

// prefGet / prefPut with LRU cap eviction
let map = {};
map = prefPut(map, 'k1', { rate: 1.5 }, 10, 3);
map = prefPut(map, 'k2', { subs: 'zh' }, 20, 3);
map = prefPut(map, 'k3', { rate: 1.25 }, 30, 3);
assert.equal(prefGet(map, 'k1', 'rate'), 1.5);
assert.equal(prefGet(map, 'k2', 'subs'), 'zh');
assert.equal(prefGet(map, 'missing', 'rate'), undefined);

// Touch k1 and add k4 -> k2 (oldest at=20) should be evicted
map = prefPut(map, 'k1', { subs: 'en' }, 40, 3);
map = prefPut(map, 'k4', { rate: 2 }, 50, 3);
assert.equal(Object.keys(map).length, 3);
assert.equal(prefGet(map, 'k1', 'rate'), 1.5);
assert.equal(prefGet(map, 'k1', 'subs'), 'en');
assert.equal(prefGet(map, 'k2', 'subs'), undefined);
assert.equal(prefGet(map, 'k4', 'rate'), 2);
assert.equal(SHOW_PREFS_MAX, 80);

// Empty key no-op
const same = prefPut(map, '', { rate: 1 }, 60, 3);
assert.equal(Object.keys(same).length, 3);

// shouldPrereadNext
assert.equal(shouldPrereadNext(100, 1000, '', 'ep2'), false, 'too early');
assert.equal(shouldPrereadNext(800, 1000, '', 'ep2'), true, 'at 80%');
assert.equal(shouldPrereadNext(2850, 3000, '', 'ep2'), true, '150s remaining');
assert.equal(shouldPrereadNext(2900, 3000, 'ep2', 'ep2'), false, 'already preread');
assert.equal(shouldPrereadNext(50, 55, '', 'ep2'), false, 'short video skipped');
assert.equal(shouldPrereadNext(900, 1000, '', ''), false, 'no next id');

console.log('console prefs: ok');
