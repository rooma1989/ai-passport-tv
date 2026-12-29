// Tests for cross-platform same-title comparison pure helpers in server/relay/assets/console.js
// Run: node tests/console_search_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 聚合比源纯函数');
const end = source.indexOf('// ---- 聚合比源纯函数到此');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { normCompareTitle, groupCrossPlatformMatches } = new Function(
  source.slice(begin, end) + '\nreturn { normCompareTitle, groupCrossPlatformMatches };'
)();

// normCompareTitle tests
assert.equal(normCompareTitle('庆余年 (2024)'), '庆余年');
assert.equal(normCompareTitle('庆余年'), '庆余年');
assert.equal(normCompareTitle('庆余年（2024）4K HDR'), '庆余年');
assert.equal(normCompareTitle('庆余年 第1季'), '庆余年');
assert.equal(normCompareTitle('庆余年 S01'), '庆余年');
assert.equal(normCompareTitle('三体 [全30集]'), '三体');
assert.equal(normCompareTitle('流浪地球2'), '流浪地球2');
assert.notEqual(normCompareTitle('流浪地球2'), normCompareTitle('流浪地球'));
assert.equal(normCompareTitle('2046'), '2046');
assert.equal(normCompareTitle('  '), '');
assert.equal(normCompareTitle('The Matrix (1999)'), 'thematrix');

// groupCrossPlatformMatches tests
assert.deepEqual(groupCrossPlatformMatches(null), []);
assert.deepEqual(groupCrossPlatformMatches({}), []);

const groups = {
  lib: {
    state: 'done',
    items: [
      { id: 'l1', title: '庆余年', art: '/art/qyn.jpg', kind: 'show' },
      { id: 'l2', title: '独有片库剧', art: '', kind: 'show' },
    ],
  },
  youku: {
    state: 'done',
    items: [
      { id: 'y1', title: '庆余年 (2024)', art: '/art/y-qyn.jpg' },
      { id: 'y2', title: '三体 S01', art: '/art/y-3b.jpg' },
      { id: 'y3', title: '狂飙', art: '/art/y-kb.jpg' },
    ],
  },
  qq: {
    state: 'done',
    items: [
      { id: 'q1', title: '庆余年 第1季', art: '/art/q-qyn.jpg' },
      { id: 'q2', title: '庆余年 4K', art: '/art/q-qyn-dup.jpg' }, // duplicate platform skipped
      { id: 'q3', title: '三体 (2023)', art: '/art/q-3b.jpg' },
      { id: 'q4', title: '狂飙 4K', art: '/art/q-kb.jpg' },
    ],
  },
  iqiyi: {
    state: 'done',
    items: [
      { id: 'i1', title: '狂飙 [全39集]', art: '/art/i-kb.jpg' },
    ],
  },
  pan: {
    state: 'done',
    items: [
      { id: 'p1', title: '三体 4K HDR' },
    ],
  },
  bili: {
    state: 'done',
    items: [
      { id: 'b1', title: '独有片库剧' }, // ignored noise source
    ],
  },
  mgtv: {
    state: 'loading', // not done -> ignored
    items: [{ id: 'm1', title: '独有片库剧' }],
  },
};

const matches = groupCrossPlatformMatches(groups);
// Three matched titles: 庆余年 (3: lib, youku, qq), 三体 (3: youku, qq, pan), 狂飙 (3: youku, qq, iqiyi)
// 庆余年 must come first because lib is present!
assert.equal(matches.length, 3);
assert.equal(matches[0].key, '庆余年');
assert.equal(matches[0].art, '/art/qyn.jpg');
assert.deepEqual(matches[0].sources.map((s) => s.key), ['lib', 'youku', 'qq']);
assert.deepEqual(matches[0].sources.map((s) => s.label), ['片库已有', '优酷', '腾讯视频']);
assert.ok(matches.every((m) => m.key !== '独有片库剧'));

// Verify cap at 6 groups
const manyGroups = { youku: { state: 'done', items: [] }, qq: { state: 'done', items: [] } };
for (let i = 0; i < 10; i++) {
  manyGroups.youku.items.push({ id: 'y' + i, title: `测试影片${i}` });
  manyGroups.qq.items.push({ id: 'q' + i, title: `测试影片${i}` });
}
assert.equal(groupCrossPlatformMatches(manyGroups).length, 6);

console.log('console_search_test: ok');
