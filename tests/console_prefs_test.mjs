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
const { SHOW_PREFS_MAX, watchPrefKey, prefGet, prefPut, shouldPrereadNext, shouldSkipIntro, shouldTriggerOutro } = new Function(
  source.slice(begin, end) + '\nreturn { SHOW_PREFS_MAX, watchPrefKey, prefGet, prefPut, shouldPrereadNext, shouldSkipIntro, shouldTriggerOutro };')();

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

// intro / outro / subsOffset persistence in prefPut / prefGet
let showMap = {};
showMap = prefPut(showMap, 'libshow:良医', { intro: 90, outro: 60 }, 100, 5);
assert.equal(prefGet(showMap, 'libshow:良医', 'intro'), 90);
assert.equal(prefGet(showMap, 'libshow:良医', 'outro'), 60);
showMap = prefPut(showMap, 'libshow:良医', { subsOffset: -1.5 }, 200, 5);
assert.equal(prefGet(showMap, 'libshow:良医', 'intro'), 90, 'existing intro preserved');
assert.equal(prefGet(showMap, 'libshow:良医', 'outro'), 60, 'existing outro preserved');
assert.equal(prefGet(showMap, 'libshow:良医', 'subsOffset'), -1.5, 'subsOffset saved');

// shouldSkipIntro
assert.equal(shouldSkipIntro(0, 1200, 90, false), 90, 'skips from start');
assert.equal(shouldSkipIntro(45, 1200, 90, false), 90, 'skips inside intro');
assert.equal(shouldSkipIntro(89.2, 1200, 90, false), 0, 'within 1s of intro end');
assert.equal(shouldSkipIntro(10, 1200, 90, true), 0, 'already skipped');
assert.equal(shouldSkipIntro(10, 100, 90, false), 0, 'video too short for intro');
assert.equal(shouldSkipIntro(10, 0, 90, false), 90, 'unknown duration allowed');
assert.equal(shouldSkipIntro(10, 1200, 0, false), 0, 'disabled when 0');
assert.equal(shouldSkipIntro(-5, 1200, 90, false), 0, 'negative position ignored');

// shouldTriggerOutro
assert.equal(shouldTriggerOutro(2350, 2400, 90, true, false), true, 'triggers inside outro');
assert.equal(shouldTriggerOutro(2310, 2400, 90, true, false), true, 'triggers at exact outro boundary');
assert.equal(shouldTriggerOutro(2300, 2400, 90, true, false), false, 'before outro');
assert.equal(shouldTriggerOutro(2399.5, 2400, 90, true, false), false, 'less than 1s left');
assert.equal(shouldTriggerOutro(2350, 2400, 90, false, false), false, 'no next episode');
assert.equal(shouldTriggerOutro(2350, 2400, 90, true, true), false, 'already triggered');
assert.equal(shouldTriggerOutro(100, 110, 90, true, false), false, 'video too short for outro');
assert.equal(shouldTriggerOutro(2350, 2400, 0, true, false), false, 'disabled when 0');

console.log('console prefs: ok');
