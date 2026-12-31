import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");

function extractFn(name) {
  const re = new RegExp(`function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`);
  const m = jsSrc.match(re);
  assert.ok(m, `Could not extract function ${name} from console.js`);
  return m[0];
}

function extractConst(name) {
  const re = new RegExp(`const ${name} = \\[[\\s\\S]*?\\n\\];`);
  const m = jsSrc.match(re);
  assert.ok(m, `Could not extract const ${name} from console.js`);
  return m[0];
}

const ctx = {};
vm.runInNewContext(
  [
    extractFn("mobileGestureKind"),
    extractFn("clampBrightness"),
    extractFn("clampVolume"),
    extractFn("mediaSessionPosState"),
    extractConst("HOME_SHELF_DEFS"),
    extractConst("HIDEABLE_CHANNELS"),
    extractFn("normalizeHomeLayout"),
    extractFn("moveHomeShelf"),
    "globalThis.__HOME_SHELF_DEFS = HOME_SHELF_DEFS;",
    "globalThis.__HIDEABLE_CHANNELS = HIDEABLE_CHANNELS;",
  ].join("\n"),
  ctx,
);

// mobileGestureKind
assert.equal(ctx.mobileGestureKind(5, 5, 100, 400), "");
assert.equal(ctx.mobileGestureKind(13, -10, 100, 400), "");
assert.equal(ctx.mobileGestureKind(40, 10, 200, 400), "seek");
assert.equal(ctx.mobileGestureKind(-35, 12, 50, 400), "seek");
assert.equal(ctx.mobileGestureKind(5, -40, 100, 400), "brightness");
assert.equal(ctx.mobileGestureKind(5, 40, 168, 400), "brightness"); // exactly 0.42 * 400
assert.equal(ctx.mobileGestureKind(5, -40, 232, 400), "volume"); // exactly 0.58 * 400
assert.equal(ctx.mobileGestureKind(5, 40, 380, 400), "volume");
assert.equal(ctx.mobileGestureKind(5, -40, 200, 400), ""); // center dead zone
assert.equal(ctx.mobileGestureKind(20, 20, 50, 400), ""); // diagonal ambiguous
assert.equal(ctx.mobileGestureKind(5, -40, 10, 0), ""); // invalid width

// clampBrightness
assert.equal(ctx.clampBrightness(1.5), 1);
assert.equal(ctx.clampBrightness(0.1), 0.3);
assert.equal(ctx.clampBrightness(0.754), 0.75);
assert.equal(ctx.clampBrightness(0.3), 0.3);
assert.equal(ctx.clampBrightness(NaN), 1);
assert.equal(ctx.clampBrightness("bad"), 1);

// clampVolume
assert.equal(ctx.clampVolume(1.5), 1);
assert.equal(ctx.clampVolume(-0.2), 0);
assert.equal(ctx.clampVolume(0.626), 0.63);
assert.equal(ctx.clampVolume(0), 0);
assert.equal(ctx.clampVolume(Infinity), 1);

// mediaSessionPosState
assert.equal(ctx.mediaSessionPosState(10, 0, 1), null);
assert.equal(ctx.mediaSessionPosState(10, -5, 1), null);
assert.equal(ctx.mediaSessionPosState(10, NaN, 1), null);
assert.deepEqual(
  { ...ctx.mediaSessionPosState(30, 120, 1.5) },
  { duration: 120, playbackRate: 1.5, position: 30 },
);
assert.deepEqual(
  { ...ctx.mediaSessionPosState(-10, 120, 0.1) },
  { duration: 120, playbackRate: 0.5, position: 0 },
);
assert.deepEqual(
  { ...ctx.mediaSessionPosState(999, 120, 10) },
  { duration: 120, playbackRate: 4, position: 120 },
);
assert.deepEqual(
  { ...ctx.mediaSessionPosState("bad", 120, "bad") },
  { duration: 120, playbackRate: 1, position: 0 },
);

// HOME_SHELF_DEFS & HIDEABLE_CHANNELS
const shelfIds = Array.from(ctx.__HOME_SHELF_DEFS, (x) => x[0]);
const chIds = Array.from(ctx.__HIDEABLE_CHANNELS, (x) => x[0]);
assert.equal(shelfIds.length, 9);
assert.deepEqual(shelfIds, [
  "continue", "library", "live", "favs", "series", "feeds", "creators", "wished", "weblib",
]);
assert.deepEqual(chIds, ["live", "movies", "series", "anime", "videos"]);
assert.ok(!chIds.includes("home"));
assert.ok(!chIds.includes("lib"));

// normalizeHomeLayout
const def = ctx.normalizeHomeLayout(null);
assert.deepEqual(Array.from(def.order), shelfIds);
assert.deepEqual(Array.from(def.hiddenShelves), []);
assert.deepEqual(Array.from(def.hiddenChannels), []);

const custom = ctx.normalizeHomeLayout({
  order: ["feeds", "bogus", "live", "feeds", "continue"],
  hiddenShelves: ["wished", "bogus", "wished"],
  hiddenChannels: ["home", "lib", "anime", "anime", "bogus", "live"],
});
assert.deepEqual(Array.from(custom.order), [
  "feeds", "live", "continue", "library", "favs", "series", "creators", "wished", "weblib",
]);
assert.deepEqual(Array.from(custom.hiddenShelves), ["wished"]);
assert.deepEqual(Array.from(custom.hiddenChannels), ["anime", "live"]);

// moveHomeShelf
assert.deepEqual(Array.from(ctx.moveHomeShelf(["a", "b", "c"], "b", -1)), ["b", "a", "c"]);
assert.deepEqual(Array.from(ctx.moveHomeShelf(["a", "b", "c"], "b", 1)), ["a", "c", "b"]);
assert.deepEqual(Array.from(ctx.moveHomeShelf(["a", "b", "c"], "a", -1)), ["a", "b", "c"]);
assert.deepEqual(Array.from(ctx.moveHomeShelf(["a", "b", "c"], "c", 1)), ["a", "b", "c"]);
assert.deepEqual(Array.from(ctx.moveHomeShelf(["a", "b", "c"], "missing", 1)), ["a", "b", "c"]);

// HTML / CSS wiring sanity checks
assert.ok(htmlSrc.includes('id="pcDim"'), "console.html should define #pcDim");
assert.ok(htmlSrc.includes('id="homeLayoutSheet"'), "console.html should define #homeLayoutSheet");
assert.ok(htmlSrc.includes('id="powerSaveSw"'), "console.html should define #powerSaveSw");
assert.ok(cssSrc.includes("--fill-1: var(--fill);"), "console.css should define --fill-1");
assert.ok(cssSrc.includes("--r-card: 16px;"), "console.css should define --r-card");
assert.ok(cssSrc.includes(':root[data-power-save="1"]'), "console.css should define power-save rules");
assert.ok(!/\.allsec-vcard:hover \.t\s*\{\s*color:\s*var\(--brand-t/.test(cssSrc), ".allsec-vcard:hover .t should not use white fallback");
assert.ok(cssSrc.includes(".pcdim") && cssSrc.includes("pointer-events: none"), ".pcdim must be non-interactive");
assert.ok(!/#watchVideo[^{]*\{[^}]*filter:\s*brightness/.test(cssSrc), "must never apply CSS brightness filter to #watchVideo");

console.log("console_combo5_test: ok");
