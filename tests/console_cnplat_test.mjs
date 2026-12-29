// Tests for Youku & Tencent Video pure helpers in server/relay/assets/console.js
// Run: node tests/console_cnplat_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 优酷腾讯的几个纯函数');
const end = source.indexOf('// ---- 优酷腾讯的纯函数到此');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { cnPlatLabel, cnSafeUrl, cnPlayPayload } = new Function(
  source.slice(begin, end) + '\nreturn { cnPlatLabel, cnSafeUrl, cnPlayPayload };'
)();

assert.equal(cnPlatLabel('qq'), '腾讯视频');
assert.equal(cnPlatLabel('youku'), '优酷');
assert.equal(cnPlatLabel('iqiyi'), '爱奇艺');
assert.equal(cnPlatLabel('mgtv'), '芒果 TV');

assert.equal(cnSafeUrl('qq', 'https://v.qq.com/x/cover/abc/ep1.html'), 'https://v.qq.com/x/cover/abc/ep1.html');
assert.equal(cnSafeUrl('qq', 'https://v.youku.com/v_show/id_1.html'), '');
assert.equal(cnSafeUrl('youku', 'https://v.youku.com/v_show/id_1.html'), 'https://v.youku.com/v_show/id_1.html');
assert.equal(cnSafeUrl('youku', 'javascript:alert(1)'), '');
assert.equal(cnSafeUrl('iqiyi', 'https://www.iqiyi.com/v_123abc.html'), 'https://www.iqiyi.com/v_123abc.html');
assert.equal(cnSafeUrl('iqiyi', 'https://www.mgtv.com/b/1/2.html'), '');
assert.equal(cnSafeUrl('mgtv', 'https://www.mgtv.com/b/912602/24871825.html'), 'https://www.mgtv.com/b/912602/24871825.html');
assert.equal(cnSafeUrl('mgtv', 'https://evil.example/b/1/2.html'), '');

const iqPayload = cnPlayPayload({
  site: 'iqiyi', id: 'iqiyi:123', raw_id: '123', title: '狂飙', art: 'api/cnplat/thumb?u=iq',
  url: 'https://www.iqiyi.com/a_kb.html',
  episodes: [{ title: '第1集', url: 'https://www.iqiyi.com/v_kb1.html' }],
}, 0);
assert.equal(iqPayload.url, 'https://www.iqiyi.com/v_kb1.html');
assert.equal(iqPayload.title, '狂飙 · 第1集');
assert.equal(iqPayload.play.kind, 'cnplat');
assert.equal(iqPayload.play.site, 'iqiyi');

const mgPayload = cnPlayPayload({
  site: 'mgtv', id: 'mgtv:867929', raw_id: '867929', title: '歌手2026', art: 'api/cnplat/thumb?u=mg',
  url: 'https://www.mgtv.com/h/867929.html',
  episodes: [{ title: '第1期', url: 'https://www.mgtv.com/b/867929/24381902.html' }],
}, 0);
assert.equal(mgPayload.url, 'https://www.mgtv.com/b/867929/24381902.html');
assert.equal(mgPayload.play.site, 'mgtv');
assert.equal(cnPlayPayload({ site: 'mgtv', url: 'https://evil.example/x' }, 0), null);

const p = cnPlayPayload({
  site: 'qq', id: 'qq:1', raw_id: 'mzc123', title: '庆余年', art: 'api/cnplat/thumb?u=x',
  url: 'https://v.qq.com/x/cover/mzc123/ep1.html',
  episodes: [
    { title: '第1集', url: 'https://v.qq.com/x/cover/mzc123/ep1.html' },
    { title: '第2集', url: 'https://v.qq.com/x/cover/mzc123/ep2.html' },
  ],
}, 1);
assert.equal(p.url, 'https://v.qq.com/x/cover/mzc123/ep2.html');
assert.equal(p.title, '庆余年 · 第2集');
assert.equal(p.play.kind, 'cnplat');
assert.equal(cnPlayPayload({ site: 'qq', url: 'https://evil.example/x' }, 0), null);

console.log('console_cnplat_test: ok');
