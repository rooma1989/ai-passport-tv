// Tests for PanSou pure helpers in server/relay/assets/console.js
// Run: node tests/console_pansou_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 盘搜的几个纯函数');
const end = source.indexOf('// ---- 盘搜的纯函数到此');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { psPlatformLabel, psCopyText, psMatchesPlatform } = new Function(
  source.slice(begin, end) + '\nreturn { psPlatformLabel, psCopyText, psMatchesPlatform };'
)();

assert.equal(psPlatformLabel('quark'), '夸克网盘');
assert.equal(psPlatformLabel('ali'), '阿里云盘');
assert.equal(psPlatformLabel('baidupan'), '百度网盘');
assert.equal(psPlatformLabel('115pan'), '115 网盘');
assert.equal(psPlatformLabel(''), '网盘');

assert.equal(psCopyText('https://pan.quark.cn/s/abc', ''), 'https://pan.quark.cn/s/abc');
assert.equal(psCopyText('https://pan.quark.cn/s/abc', '1234'), 'https://pan.quark.cn/s/abc 提取码：1234');
assert.equal(psCopyText('', '1234'), '1234');

assert.equal(psMatchesPlatform({ platform: 'quark' }, ''), true);
assert.equal(psMatchesPlatform({ platform: 'quark' }, 'quark'), true);
assert.equal(psMatchesPlatform({ platform: 'baidu' }, 'quark'), false);
assert.equal(psMatchesPlatform({ platform: 'baidu', links: [{ platform: 'quark' }] }, 'quark'), true);

console.log('console_pansou_test: ok');
