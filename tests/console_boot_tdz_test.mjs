import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { webcrypto } from "node:crypto";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "server/relay/assets/console.html"), "utf8");
const src = fs.readFileSync(path.join(root, "server/relay/assets/console.js"), "utf8");

const realIds = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]));
const realClasses = new Set();
for (const m of html.matchAll(/\bclass="([^"]+)"/g)) {
  for (const cls of m[1].split(/\s+/)) {
    if (cls) realClasses.add(cls);
  }
}

function runBoot(seedStorage = {}) {
  const byId = new Map();
  const bySelector = new Map();
  const knownIds = new Set(realIds);
  const knownClasses = new Set(realClasses);
  const storage = new Map(Object.entries(seedStorage));

  function registerMarkup(markup) {
    const text = String(markup || "");
    for (const m of text.matchAll(/\bid="([^"]+)"/g)) knownIds.add(m[1]);
    for (const m of text.matchAll(/\bclass="([^"]+)"/g)) {
      for (const cls of m[1].split(/\s+/)) {
        if (cls) knownClasses.add(cls);
      }
    }
  }

  function selectorMatches(sel) {
    const parts = String(sel || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return false;
    for (const part of parts) {
      for (const m of part.matchAll(/#([A-Za-z0-9_-]+)/g)) {
        if (!knownIds.has(m[1])) return false;
      }
      for (const m of part.matchAll(/\.([A-Za-z0-9_-]+)/g)) {
        if (!knownClasses.has(m[1])) return false;
      }
    }
    return true;
  }

  function makeEl(tag = "div", id = "") {
    const classes = new Set();
    const attrs = new Map();
    const listeners = new Map();
    let _innerHTML = "";
    const el = {
      tagName: String(tag).toUpperCase(),
      id,
      hidden: false,
      disabled: false,
      value: "",
      checked: false,
      textContent: "",
      innerText: "",
      get innerHTML() {
        return _innerHTML;
      },
      set innerHTML(val) {
        _innerHTML = String(val ?? "");
        registerMarkup(_innerHTML);
      },
      src: "",
      href: "",
      volume: 1,
      muted: false,
      paused: true,
      currentTime: 0,
      duration: NaN,
      playbackRate: 1,
      dataset: {},
      style: new Proxy(
        { setProperty() {}, removeProperty() {} },
        { get: (t, k) => (k in t ? t[k] : ""), set: () => true },
      ),
      children: [],
      childNodes: [],
      parentElement: null,
      parentNode: null,
      classList: {
        add: (...cs) => cs.forEach((c) => classes.add(c)),
        remove: (...cs) => cs.forEach((c) => classes.delete(c)),
        toggle: (c, f) => {
          if (f === undefined) {
            if (classes.has(c)) {
              classes.delete(c);
              return false;
            }
            classes.add(c);
            return true;
          }
          if (f) classes.add(c);
          else classes.delete(c);
          return !!f;
        },
        contains: (c) => classes.has(c),
      },
      getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
      setAttribute: (k, v) => attrs.set(k, String(v)),
      removeAttribute: (k) => attrs.delete(k),
      hasAttribute: (k) => attrs.has(k),
      addEventListener: (t, fn) => {
        if (!listeners.has(t)) listeners.set(t, []);
        listeners.get(t).push(fn);
      },
      removeEventListener: () => {},
      dispatchEvent: () => true,
      appendChild: (c) => {
        el.children.push(c);
        return c;
      },
      removeChild: (c) => c,
      append: (...cs) => {
        el.children.push(...cs);
      },
      prepend: (...cs) => {
        el.children.unshift(...cs);
      },
      replaceChildren: (...cs) => {
        el.children = [...cs];
      },
      insertBefore: (c) => c,
      remove: () => {},
      focus: () => {},
      blur: () => {},
      select: () => {},
      click: () => {},
      scrollIntoView: () => {},
      querySelector: (sel) => {
        if (!selectorMatches(sel)) return null;
        if (!bySelector.has(sel)) bySelector.set(sel, makeEl("div"));
        return bySelector.get(sel);
      },
      querySelectorAll: () => [],
      closest: () => null,
      contains: () => false,
      getBoundingClientRect: () => ({ top: 0, left: 0, right: 100, bottom: 100, width: 100, height: 100 }),
      getContext: () => ({
        clearRect() {},
        fillRect() {},
        beginPath() {},
        moveTo() {},
        lineTo() {},
        stroke() {},
        fill() {},
        arc() {},
        fillText() {},
        measureText: () => ({ width: 10 }),
      }),
      play: () => Promise.resolve(),
      pause: () => {},
      load: () => {},
      canPlayType: () => "",
      addTextTrack: () => ({ mode: "hidden", cues: [], addCue() {}, removeCue() {} }),
    };
    return el;
  }

  const doc = {
    documentElement: makeEl("html"),
    head: makeEl("head"),
    body: makeEl("body"),
    title: "",
    cookie: "",
    readyState: "complete",
    visibilityState: "visible",
    hidden: false,
    activeElement: null,
    fullscreenElement: null,
    pictureInPictureElement: null,
    pictureInPictureEnabled: false,
    getElementById: (id) => {
      if (!knownIds.has(id)) return null;
      if (!byId.has(id)) byId.set(id, makeEl("div", id));
      return byId.get(id);
    },
    querySelector: (sel) => {
      if (!selectorMatches(sel)) return null;
      if (!bySelector.has(sel)) bySelector.set(sel, makeEl("div"));
      return bySelector.get(sel);
    },
    querySelectorAll: () => [],
    createElement: (tag) => makeEl(tag),
    createElementNS: (_ns, tag) => makeEl(tag),
    createTextNode: (t) => ({ nodeType: 3, textContent: t }),
    createDocumentFragment: () => makeEl("fragment"),
    addEventListener: () => {},
    removeEventListener: () => {},
    execCommand: () => false,
  };

  function mockJsonFor(rawUrl) {
    const u = String(rawUrl || "");
    if (u.includes("api/login/status")) {
      return { signed_in: true, edition: "full", selfhost: true, me: { name: "test", role: "admin" } };
    }
    if (u.includes("api/state")) {
      return {
        ok: true,
        selfhost: true,
        me: { name: "test", role: "admin" },
        now: { online: false },
        devices: [],
        channels: [],
        creators: [],
        series: [],
        pets: [],
        history: [],
        epg: false,
        watch: true,
        tv: {},
      };
    }
    if (u.includes("api/targets")) return { ok: true, targets: [] };
    if (u.includes("api/lan-auth/pending")) return { ok: true, pending: [] };
    if (u.includes("api/vault/status")) return { ok: true, configured: false, locked: false, unlocked: false };
    if (u.includes("api/vault/hidden-hashes")) return { ok: true, hashes: [] };
    if (u.includes("api/vault/all-hashes")) return { ok: true, hashes: [] };
    if (u.includes("api/kids/status")) return { ok: true, enabled: false, allowed_tags: [] };
    if (u.includes("api/library/tags")) return { ok: true, tags: [], map: {} };
    if (u.includes("api/library/web-items")) return { ok: true, items: [] };
    if (u.includes("api/home")) {
      return {
        ok: true,
        guest: false,
        hero: [],
        continue: [],
        live_now: [],
        creator_updates: [],
        series_updates: [],
        library_recent: [],
        library_wished: [],
        library: {},
      };
    }
    return { ok: true };
  }

  const win = {
    document: doc,
    crypto: webcrypto,
    location: {
      href: "http://localhost:8080/tv/console",
      origin: "http://localhost:8080",
      protocol: "http:",
      host: "localhost:8080",
      hostname: "localhost",
      port: "8080",
      pathname: "/tv/console",
      search: "",
      hash: "",
      reload: () => {},
      replace: () => {},
      assign: () => {},
    },
    history: { replaceState: () => {}, pushState: () => {}, back: () => {}, state: null },
    navigator: {
      userAgent: "Mozilla/5.0 Macintosh",
      language: "zh-CN",
      languages: ["zh-CN"],
      clipboard: { writeText: () => Promise.resolve() },
      mediaSession: { setActionHandler: () => {} },
      serviceWorker: { register: () => Promise.resolve() },
      sendBeacon: () => true,
    },
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k),
      clear: () => storage.clear(),
      key: (i) => [...storage.keys()][i] ?? null,
      get length() {
        return storage.size;
      },
    },
    sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {}, clear: () => {} },
    matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {} }),
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => true,
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    fetch: (rawUrl) => {
      if (String(rawUrl || "").includes("api/pc/poll")) {
        // Long-poll endpoint: keep pending like a real HTTP wait=15 request.
        return new Promise(() => {});
      }
      const payload = mockJsonFor(rawUrl);
      return Promise.resolve({
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: () => Promise.resolve(payload),
        text: () => Promise.resolve(JSON.stringify(payload)),
      });
    },
    URL,
    URLSearchParams,
    AbortController,
    Headers: globalThis.Headers || class {},
    Response: globalThis.Response || class {},
    Event: class {
      constructor(t) {
        this.type = t;
      }
    },
    CustomEvent: class {
      constructor(t, o) {
        this.type = t;
        this.detail = o?.detail;
      }
    },
    MutationObserver: class {
      observe() {}
      disconnect() {}
    },
    IntersectionObserver: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
    ResizeObserver: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
    MediaMetadata: class {
      constructor(o) {
        Object.assign(this, o);
      }
    },
    Image: class {},
    Audio: class {
      play() {
        return Promise.resolve();
      }
      pause() {}
    },
    HTMLElement: class {},
    HTMLInputElement: class {},
    HTMLTextAreaElement: class {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    performance: { now: () => 0 },
    innerWidth: 1440,
    innerHeight: 900,
    devicePixelRatio: 2,
    console,
    getComputedStyle: () => new Proxy({}, { get: () => "" }),
    confirm: () => true,
    alert: () => {},
    prompt: () => null,
    open: () => null,
    btoa: (s) => Buffer.from(s, "binary").toString("base64"),
    atob: (s) => Buffer.from(s, "base64").toString("binary"),
    TextEncoder,
    TextDecoder,
  };
  win.window = win;
  win.self = win;
  win.globalThis = win;

  const ctx = vm.createContext(win);
  vm.runInContext(src, ctx, { filename: "console.js" });
  return { doc, pcwin: doc.getElementById("pcwin"), app: doc.getElementById("app"), login: doc.getElementById("login") };
}

async function flushTicks() {
  for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r));
}

assert.ok(realIds.has("pcwin"), "console.html must contain #pcwin");

// 1. Default boot (no localStorage seed): zero uncaught exceptions + default subtitle classes + #app visible.
const def = runBoot();
await flushTicks();
assert.equal(def.app.hidden, false, "expected #app to become visible after boot()");
assert.equal(def.login.hidden, true, "expected #login to stay hidden when signed_in=true");
for (const cls of ["subs-md", "subc-white", "subbg-soft", "subpos-low", "substk-normal"]) {
  assert.ok(def.pcwin.classList.contains(cls), `expected default class ${cls} on #pcwin`);
}

// 2. Custom subtitle preferences in localStorage: zero uncaught exceptions + custom classes applied + #app visible.
const custom = runBoot({
  "rootv.subsSize": "lg",
  "rootv.subColor": "yellow",
  "rootv.subBg": "solid",
  "rootv.subPos": "high",
  "rootv.subStroke": "bold",
});
await flushTicks();
assert.equal(custom.app.hidden, false, "expected #app to become visible with custom subtitle prefs");
for (const cls of ["subs-lg", "subc-yellow", "subbg-solid", "subpos-high", "substk-bold"]) {
  assert.ok(custom.pcwin.classList.contains(cls), `expected custom class ${cls} on #pcwin`);
}

console.log("console_boot_tdz_test: PASS (default + custom subtitle boot, zero TDZ/DOM errors, #app visible)");
