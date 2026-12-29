// Tests for mobile native HLS origin & touch seek commit helpers in server/relay/assets/console.js
// Run: node tests/console_mobile_seek_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 手机原生 HLS 与拖动进度纯函数');
const end = source.indexOf('// ---- 手机原生 HLS 与拖动进度纯函数到此 ----');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { nativeHlsOrigin, seekCommitTarget } = new Function(
  source.slice(begin, end) + '\nreturn { nativeHlsOrigin, seekCommitTarget };')();

// nativeHlsOrigin
assert.equal(nativeHlsOrigin(0, 0, 1200), 0, '0-based AVPlayer must ignore large tfdt origin');
assert.equal(nativeHlsOrigin(0, 0, 3.2), 0, '0-based AVPlayer starting near 0 ignores shifted origin >= 1.5');
assert.equal(nativeHlsOrigin(0, 0, 0.8), 0.8, 'small keyframe offset within [0, 1.5) is kept');
assert.equal(nativeHlsOrigin(1200, 1200, 1204.5), 1204.5, 'tfdt-based AVPlayer keeps matching m3u8 origin');
assert.equal(nativeHlsOrigin(1200, 1200, 1200), 1200, 'exact tfdt match');
assert.equal(nativeHlsOrigin(1200, 1200, 9999), 1200, 'wildly mismatched origin falls back to bufStart');
assert.equal(nativeHlsOrigin(NaN, 15.5, NaN), 15.5, 'falls back to curTime when bufStart is NaN');
assert.equal(nativeHlsOrigin(NaN, NaN, NaN), 0, 'falls back to 0 when all are NaN');
assert.equal(nativeHlsOrigin(600, 601, NaN), 600, 'uses bufStart when m3u8 origin unavailable');

// seekCommitTarget
assert.equal(seekCommitTarget(420, 0, 'lostpointercapture'), 420, 'lostpointercapture keeps preview instead of 0');
assert.equal(seekCommitTarget(420, NaN, 'pointerup'), 420, 'NaN event target keeps preview');
assert.equal(seekCommitTarget(420, 0, 'pointerup'), 420, 'pointerup with valid preview commits preview');
assert.equal(seekCommitTarget(null, 300, 'pointerup'), 300, 'falls back to eventTarget when no preview');
assert.equal(seekCommitTarget(null, NaN, 'lostpointercapture'), null, 'null when neither is finite');

console.log('console mobile seek: ok');
