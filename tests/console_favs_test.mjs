// Tests for video favorites pure helpers in server/relay/assets/console.js
// Run: node tests/console_favs_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 视频收藏的几个纯函数');
const end = source.indexOf('// ---- 视频收藏的纯函数到此');
assert.ok(begin > 0 && end > begin, 'the pure block is marked in console.js');
const { favCanonical } = new Function(source.slice(begin, end) + '\nreturn { favCanonical };')();

// Bilibili feed card
const bili = favCanonical({
  id: 'bili_rec:bilibili:BV1abcde1234',
  source: 'bilibili',
  title: 'B 站测试',
  subtitle: 'UP主',
  duration: 185,
  art: { url: 'api/bili/thumb?s=w&u=x' },
  creator: { id: '2001', name: 'UP主', face: 'api/bili/thumb?s=f&u=y' },
  play: { kind: 'feed', site: 'bilibili', id: 'BV1abcde1234', part: 2 },
});
assert.equal(bili.key, 'bilibili:BV1abcde1234');
assert.equal(bili.site, 'bilibili');
assert.equal(bili.vid, 'BV1abcde1234');
assert.equal(bili.play.part, 2);
assert.equal(bili.art, 'api/bili/thumb?s=w&u=x');

// YouTube feed card
const yt = favCanonical({
  id: 'yt_rec:youtube:dQw4w9WgXcQ',
  source: 'youtube',
  title: 'YT 测试',
  duration: 212,
  play: { kind: 'feed', site: 'youtube', id: 'dQw4w9WgXcQ' },
});
assert.equal(yt.key, 'youtube:dQw4w9WgXcQ');
assert.equal(yt.site, 'youtube');
assert.equal(yt.vid, 'dQw4w9WgXcQ');

// Library item
const lib = favCanonical({
  id: 'pc:lib:abc123',
  source: 'library',
  title: '盗梦空间',
  play: { kind: 'library', id: 'abc123' },
});
assert.equal(lib.key, 'library:abc123');
assert.equal(lib.site, 'library');
assert.deepEqual(lib.play, { kind: 'library', id: 'abc123' });

// Web / cast item
const web = favCanonical({
  id: 'web:1',
  title: '外站影片',
  play: { kind: 'web', id: 'web_1', url: 'https://example.com/v.m3u8' },
});
assert.equal(web.key, 'web:web_1');
assert.equal(web.site, 'web');

// Watching object (player header star button)
const watchingYt = favCanonical({
  mode: 'direct',
  video: { site: 'youtube', id: 'dQw4w9WgXcQ' },
  title: '正在播放 YT',
  name: '频道名',
  poster: 'https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg',
  duration: 212,
});
assert.equal(watchingYt.key, 'youtube:dQw4w9WgXcQ');
assert.equal(watchingYt.title, '正在播放 YT');

// Live TV channel is not favoritable
assert.equal(favCanonical({ kind: 'live', id: 'cctv1', title: 'CCTV1', play: { kind: 'channel', id: 'cctv1' } }), null);
assert.equal(favCanonical({ mode: 'direct', kind: 'live', title: 'CCTV1' }), null);
assert.equal(favCanonical(null), null);

console.log('console_favs_test: ok');
