// Tests for RooTV Combo 9 pure helpers and HTML/CSS/JS/manifest wiring.
// Run: node tests/console_combo9_test.mjs
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import vm from "node:vm";

const jsSrc = fs.readFileSync(new URL("../server/relay/assets/console.js", import.meta.url), "utf8");
const htmlSrc = fs.readFileSync(new URL("../server/relay/assets/console.html", import.meta.url), "utf8");
const cssSrc = fs.readFileSync(new URL("../server/relay/assets/console.css", import.meta.url), "utf8");
const manifestSrc = fs.readFileSync(new URL("../server/relay/assets/manifest.webmanifest", import.meta.url), "utf8");

const begin = jsSrc.indexOf("// ---- 组合9纯函数");
const end = jsSrc.indexOf("// ---- 组合9纯函数到此 ----");
assert.ok(begin > 0 && end > begin, "pure block for Combo 9 is marked in console.js");

const ctx = {};
vm.runInNewContext(jsSrc.slice(begin, end), ctx);

const {
  vaultSha256Hex,
  vaultFilterItems,
  partyComputeDrift,
  parseActionRoute,
  formatPomodoroClock,
} = ctx;

// ---- vaultSha256Hex (FIPS 180-4 test vectors + UTF-8) ----
assert.equal(
  vaultSha256Hex(""),
  "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
);
assert.equal(
  vaultSha256Hex("abc"),
  "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
);
assert.equal(
  vaultSha256Hex("lib:私密影片"),
  crypto.createHash("sha256").update("lib:私密影片", "utf8").digest("hex"),
);

// ---- vaultFilterItems ----
const items = [{ id: "1", key: "lib:a" }, { id: "2", key: "lib:b" }, { id: "3", key: "lib:c" }];
const hidden = new Set([vaultSha256Hex("lib:b")]);
const filtered = Array.from(vaultFilterItems(items, hidden, (x) => x.key));
assert.equal(filtered.length, 2);
assert.deepEqual(filtered.map((x) => x.id), ["1", "3"]);
assert.equal(Array.from(vaultFilterItems(items, new Set(), (x) => x.key)).length, 3);

// ---- partyComputeDrift ----
const okDrift = partyComputeDrift(100, 1000, 1000.2, false, 1, 100.1);
assert.equal(okDrift.action, "ok");
const nudgeAhead = partyComputeDrift(100, 1000, 1001, false, 1, 100.2);
assert.equal(nudgeAhead.action, "nudge");
assert.ok(nudgeAhead.rateAdj > 1);
const nudgeBehind = partyComputeDrift(100, 1000, 1000, false, 1, 100.8);
assert.equal(nudgeBehind.action, "nudge");
assert.ok(nudgeBehind.rateAdj < 1);
const seekJump = partyComputeDrift(120, 1000, 1002, false, 1, 100);
assert.equal(seekJump.action, "seek");
assert.equal(seekJump.target, 122);
const pausedCheck = partyComputeDrift(50, 1000, 1050, true, 1.5, 50.1);
assert.equal(pausedCheck.target, 50);
assert.equal(pausedCheck.action, "ok");

// ---- parseActionRoute ----
assert.deepEqual({ ...parseActionRoute("#/action/continue") }, { type: "action", name: "continue" });
assert.deepEqual({ ...parseActionRoute("#/action/tv-mode") }, { type: "action", name: "tv-mode" });
assert.deepEqual({ ...parseActionRoute("#/action/mute-tv") }, { type: "action", name: "mute-tv" });
assert.deepEqual({ ...parseActionRoute("#/action/pause-pc") }, { type: "action", name: "pause-pc" });
assert.deepEqual({ ...parseActionRoute("#/action/vault-lock") }, { type: "action", name: "vault-lock" });
assert.deepEqual({ ...parseActionRoute("#/party/ab23cd") }, { type: "party", code: "AB23CD" });
assert.equal(parseActionRoute("#/action/unknown"), null);
assert.equal(parseActionRoute("#/party/12"), null);
assert.equal(parseActionRoute("#/home"), null);

// ---- formatPomodoroClock ----
assert.equal(formatPomodoroClock(0), "00:00");
assert.equal(formatPomodoroClock(-12), "00:00");
assert.equal(formatPomodoroClock(65), "01:05");
assert.equal(formatPomodoroClock(1500), "25:00");

// ---- Manifest / HTML / CSS / JS wiring ----
const manifest = JSON.parse(manifestSrc);
assert.equal(manifest.scope, "/tv/");
assert.equal(manifest.start_url, undefined);
assert.ok(Array.isArray(manifest.shortcuts) && manifest.shortcuts.length >= 4);

for (const id of ["vaultBox", "vaultSheet", "partySheet", "pcPartyBtn", "pcPartyDanmu", "companionCard", "shortcutsCard", "landFullSw", "photoFrameOverlay"]) {
  assert.ok(htmlSrc.includes(`id="${id}"`), `console.html missing #${id}`);
}
for (const cls of [".vault-", ".party-", ".danmu-", ".comp-", ".sc-"]) {
  assert.ok(cssSrc.includes(cls), `console.css missing ${cls}`);
}
for (const marker of [
  "api/vault/status",
  "api/vault/hidden-hashes",
  "api/vault/unlock",
  "api/vault/lock",
  "api/vault/biometric-enroll",
  "api/watchparty/create",
  "api/watchparty/join",
  "api/watchparty/sync",
  "api/watchparty/chat",
  "api/watchparty/poll",
  "api/companion/state",
  "api/companion/mode",
  "api/companion/pomodoro",
  "api/companion/photoframe",
  "rootv-boss-hide",
  "rootv-vault-bio",
  "hapticTap",
]) {
  assert.ok(jsSrc.includes(marker), `console.js missing ${marker}`);
}

console.log("console_combo9_test: ok");
