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

const ctx = {};
vm.runInNewContext(
  [
    extractFn("calFilterItems"),
    extractFn("pickNewNotifications"),
    extractFn("psSortLabel"),
    extractFn("dlnaCanCast"),
    extractFn("tvSpatialNext"),
  ].join("\n"),
  ctx,
);

// ---- calFilterItems ----
const sampleDays = [
  {
    date: "2026-12-31",
    label: "今天",
    is_today: true,
    items: [
      { id: "1", kind: "library", title: "Movie A" },
      { id: "2", kind: "series", title: "Show B" },
    ],
  },
  {
    date: "2026-12-30",
    label: "昨天",
    is_today: false,
    items: [
      { id: "3", kind: "creator", title: "UP C" },
    ],
  },
  {
    date: "2026-12-29",
    label: "12-29 周二",
    is_today: false,
    items: [],
  },
];

const allFiltered = Array.from(ctx.calFilterItems(sampleDays, ""));
assert.equal(allFiltered.length, 2); // drops empty day
assert.equal(Array.from(ctx.calFilterItems(sampleDays, "all")).length, 2);

const onlyLib = Array.from(ctx.calFilterItems(sampleDays, "library"));
assert.equal(onlyLib.length, 1);
assert.equal(onlyLib[0].date, "2026-12-31");
assert.deepEqual(Array.from(onlyLib[0].items, (x) => x.id), ["1"]);

const onlyCreator = Array.from(ctx.calFilterItems(sampleDays, "creator"));
assert.equal(onlyCreator.length, 1);
assert.equal(onlyCreator[0].date, "2026-12-30");
assert.deepEqual(Array.from(onlyCreator[0].items, (x) => x.id), ["3"]);

const onlyWish = Array.from(ctx.calFilterItems(sampleDays, "wish"));
assert.equal(onlyWish.length, 0);
assert.deepEqual(Array.from(ctx.calFilterItems(null, "library")), []);

// ---- pickNewNotifications ----
const latest = [
  { id: "a", title: "A" },
  { id: "b", title: "B" },
  { id: "c", title: "C" },
  { id: "d", title: "D" },
  { id: "", title: "Empty ID" },
];
assert.deepEqual(
  Array.from(ctx.pickNewNotifications(latest, []), (x) => x.id),
  ["a", "b", "c"],
);
assert.deepEqual(
  Array.from(ctx.pickNewNotifications(latest, ["a", "c"], 2), (x) => x.id),
  ["b", "d"],
);
assert.deepEqual(
  Array.from(ctx.pickNewNotifications(latest, new Set(["a", "b", "d"])), (x) => x.id),
  ["c"],
);
assert.deepEqual(
  Array.from(ctx.pickNewNotifications(latest, ["a", "b", "c", "d"])),
  [],
);
assert.deepEqual(Array.from(ctx.pickNewNotifications(null, [])), []);

// ---- psSortLabel ----
assert.equal(ctx.psSortLabel("smart"), "智能推荐");
assert.equal(ctx.psSortLabel("time"), "最新发布");
assert.equal(ctx.psSortLabel("quality"), "画质优先");
assert.equal(ctx.psSortLabel(""), "智能推荐");
assert.equal(ctx.psSortLabel("unknown"), "智能推荐");

// ---- dlnaCanCast ----
assert.equal(ctx.dlnaCanCast(null), false);
assert.equal(ctx.dlnaCanCast(undefined), false);
assert.equal(ctx.dlnaCanCast({ kind: "cnplat", site: "bilibili" }), false);
assert.equal(ctx.dlnaCanCast({ kind: "cast", site: "qq" }), false);
assert.equal(ctx.dlnaCanCast({ kind: "cast", site: "YOUKU" }), false);
assert.equal(ctx.dlnaCanCast({ kind: "cast", site: "iqiyi" }), false);
assert.equal(ctx.dlnaCanCast({ kind: "cast", site: "MgTv" }), false);
assert.equal(ctx.dlnaCanCast({ kind: "library", id: "lib-1" }), true);
assert.equal(ctx.dlnaCanCast({ kind: "cast", url: "https://example.com/a.mp4" }), true);
assert.equal(ctx.dlnaCanCast({ kind: "video", site: "bilibili" }), true);

// ---- tvSpatialNext ----
const origin = { left: 100, top: 100, right: 200, bottom: 160 }; // center (150, 130)
const rects = [
  { left: 260, top: 20, right: 360, bottom: 80 },   // idx 0: right & far up (dx=160, dy=-80 -> score 336)
  { left: 280, top: 100, right: 380, bottom: 160 }, // idx 1: aligned right (dx=180, dy=0 -> score 180)
  { left: 0, top: 100, right: 80, bottom: 160 },    // idx 2: left (dx=-110, dy=0)
  { left: 100, top: 220, right: 200, bottom: 280 }, // idx 3: down (dx=0, dy=120)
  { left: 100, top: 10, right: 200, bottom: 70 },   // idx 4: up (dx=0, dy=-90)
  { left: 100, top: 100, right: 200, bottom: 160 }, // idx 5: same rect (skipped)
];
assert.equal(ctx.tvSpatialNext(origin, rects, "right"), 1);
assert.equal(ctx.tvSpatialNext(origin, rects, "left"), 2);
assert.equal(ctx.tvSpatialNext(origin, rects, "down"), 3);
assert.equal(ctx.tvSpatialNext(origin, rects, "up"), 4);
assert.equal(ctx.tvSpatialNext(origin, [origin], "right"), -1);
assert.equal(ctx.tvSpatialNext(origin, [], "up"), -1);
assert.equal(ctx.tvSpatialNext(origin, rects, "invalid"), -1);

// ---- HTML / CSS / JS wiring checks ----
assert.ok(htmlSrc.includes('id="calBox"'), "console.html should define #calBox");
assert.ok(htmlSrc.includes('id="pcAirPlay"'), "console.html should define #pcAirPlay");
assert.ok(htmlSrc.includes('id="tvExitPill"'), "console.html should define #tvExitPill");
assert.ok(htmlSrc.includes('id="notifyUpdatesSw"'), "console.html should define #notifyUpdatesSw");
assert.ok(htmlSrc.includes('id="tvModeSw"'), "console.html should define #tvModeSw");
assert.ok(cssSrc.includes(':root[data-tv-mode="1"]'), "console.css should define TV mode styles");
assert.ok(cssSrc.includes(".cal-day"), "console.css should define calendar styles");
assert.ok(cssSrc.includes(".ps-live-alive") && cssSrc.includes(".ps-live-dead"), "console.css should define PanSou liveness styles");
assert.ok(cssSrc.includes(".dlna-dev"), "console.css should define DLNA device styles");
assert.ok(jsSrc.includes("rootv-navigate"), "console.js should listen for rootv-navigate");
assert.ok(jsSrc.includes("webkitplaybacktargetavailabilitychanged"), "console.js should wire AirPlay availability");
assert.ok(jsSrc.includes('["calendar", "日历", "cal"]'), "console.js should add calendar tab to LIB_TABS");

console.log("console_combo6_test: ok");
