// Tests for pull-to-refresh pure helpers in server/relay/assets/console.js.
//   node tests/console_ptr_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 下拉刷新的几个纯函数');
const end = source.indexOf('// ---- 下拉刷新的纯函数到此');
assert.ok(begin > 0 && end > begin, 'the pull-to-refresh pure block is marked in console.js');

const { ptrPullDistance, ptrWheelDistance, ptrPhase } = new Function(
  source.slice(begin, end) + '\nreturn { ptrPullDistance, ptrWheelDistance, ptrPhase };'
)();

assert.equal(ptrPullDistance(-10), 0);
assert.equal(ptrPullDistance(0), 0);
assert.equal(ptrPullDistance(100), 48);
assert.equal(ptrPullDistance(400), 88);
assert.equal(ptrPullDistance(400, 72), 72);

assert.equal(ptrWheelDistance(-5), 0);
assert.equal(ptrWheelDistance(0), 0);
assert.equal(ptrWheelDistance(100), 34);
assert.equal(ptrWheelDistance(500), 88);
assert.equal(ptrWheelDistance(100, 88, 0.5), 50);

assert.equal(ptrPhase(0, 56, false), 'idle');
assert.equal(ptrPhase(6, 56, false), 'idle');
assert.equal(ptrPhase(7, 56, false), 'pull');
assert.equal(ptrPhase(55, 56, false), 'pull');
assert.equal(ptrPhase(56, 56, false), 'ready');
assert.equal(ptrPhase(88, 56, false), 'ready');
assert.equal(ptrPhase(0, 56, true), 'loading');
assert.equal(ptrPhase(40, 56, true), 'loading');

console.log('console ptr: ok');
