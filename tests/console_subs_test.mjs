// Tests for external subtitle parsing & offset helpers in server/relay/assets/console.js
// Run: node tests/console_subs_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(join(ROOT, 'server/relay/assets/console.js'), 'utf8');
const begin = source.indexOf('// ---- 字幕解析纯函数');
const end = source.indexOf('// ---- 字幕解析纯函数到此 ----');
assert.ok(begin > 0 && end > begin, 'the subtitle pure block is marked in console.js');
const { parseSrtCues, parseAssCues, parseSubtitleFile, applyCueOffset } = new Function(
  source.slice(begin, end) + '\nreturn { parseSrtCues, parseAssCues, parseSubtitleFile, applyCueOffset };')();

// parseSrtCues: comma & dot ms, HTML/font tags, CRLF, BOM
const srt = `\uFEFF1\r\n00:00:01,500 --> 00:00:04,250\r\n<i>你好</i>，<font color="#fff">世界</font>!\r\n\r\n2\r\n00:01:02.100 --> 00:01:05.600\r\n第二行\r\n第三行\r\n\r\n3\r\n00:02:00,000 --> 00:01:59,000\r\ninvalid order\r\n`;
assert.deepEqual(parseSrtCues(srt), [
  [1.5, 4.25, '你好，世界!'],
  [62.1, 65.6, '第二行\n第三行'],
]);

// parseAssCues: [Events], Format/Dialogue, override tags, \N/\n, commas in Text
const ass = `\uFEFF[Script Info]
Title: Demo

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,ignored comment
Dialogue: 0,0:00:05.20,0:00:08.75,Default,,0,0,0,,{\\an8\\pos(320,40)}Hello, world,\\Nwelcome back!
Dialogue: 0,0:01:10.00,0:01:12.50,Default,,0,0,0,,第一句\\n第二句\\h尾部
Dialogue: 0,0:02:00.00,0:02:03.00,Default,,0,0,0,,{\\fad(100,100)}
`;
assert.deepEqual(parseAssCues(ass), [
  [5.2, 8.75, 'Hello, world,\nwelcome back!'],
  [70, 72.5, '第一句\n第二句 尾部'],
]);

// parseAssCues: reordered Format columns
const assCustom = `[Events]
Format: Text, End, Start
Dialogue: 0:00:10.00,0:00:06.00,foo
`;
const assCustomOk = `[Events]
Format: Start, End, Text
Dialogue: 0:00:06.00,0:00:10.50,a, b, c
`;
assert.deepEqual(parseAssCues(assCustom), []);
assert.deepEqual(parseAssCues(assCustomOk), [[6, 10.5, 'a, b, c']]);

// parseSubtitleFile dispatch
assert.equal(parseSubtitleFile('movie.SRT', srt).length, 2);
assert.equal(parseSubtitleFile('anime.ass', ass).length, 2);
assert.equal(parseSubtitleFile('legacy.ssa', ass).length, 2);
assert.deepEqual(parseSubtitleFile('demo.vtt', 'WEBVTT\n\n00:00:02.000 --> 00:00:05.000\n<b>hi</b>\n'), [
  [2, 5, 'hi'],
]);
assert.equal(parseSubtitleFile('unknown.txt', ass).length, 2, 'content sniff fallback for ASS');

// applyCueOffset: positive, negative clamp to 0, drop fully negative / zero-length cues
const base = [
  [1, 3, 'early'],
  [5, 8, 'mid'],
  [10, 10, 'zero'],
];
assert.deepEqual(applyCueOffset(base, 1.5), [
  [2.5, 4.5, 'early'],
  [6.5, 9.5, 'mid'],
]);
assert.deepEqual(applyCueOffset(base, -2), [
  [0, 1, 'early'],
  [3, 6, 'mid'],
]);
assert.deepEqual(applyCueOffset(base, -5), [
  [0, 3, 'mid'],
]);
assert.deepEqual(applyCueOffset(base, 0), [
  [1, 3, 'early'],
  [5, 8, 'mid'],
]);

console.log('console subs: ok');
