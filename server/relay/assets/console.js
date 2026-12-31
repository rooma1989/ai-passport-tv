/* 小鼠电视 RooTV 电脑版（媒体中心界面，阶段 M0–M3）。
   设计：docs/superpowers/specs/2026-10-24-media-center-ui-design.md；原型：docs/design/media-center/index.html。
   - 外框：顶部标签栏（窗口窄于 700px 时换成底部五个标签）、页面路由（#/home、#/live …）、正在播放栏、
     电视遥控器式的方向键焦点（spatial）、深色默认 + 浅色（记在 localStorage）。
   - 「播放到」：每个播放按钮播到记住的地方（某台小电视或这台电脑），旁边的 ▾ 换地方；POST /api/play。
   - 遥控面板：右边的抽屉（手机上是「遥控」标签）：屏幕、换台、暂停、跳转、音量、亮度、只听、定时关、宠物。
   - 首页：GET /api/home 拼好的几排。
   原来电脑版的各项功能（订阅管理、B 站搜索、投屏、设备、Wi-Fi、访客码、绑定、登录列表、B 站账号、YouTube、
   让手机登录、恢复登录提示）都搬进来了，逻辑基本照旧；原来的总后台是管理员的「管理」（#/admin，console-admin.js），
   邀请家人也在那里。旧版电脑版和总后台的页面已经去掉（对照表见设计文档的「Classic parity」一节）。 */
"use strict";

// 产品名：界面上的字标写 RooTV；中文界面需要产品名的地方写「小鼠电视」。只在这两个常量里。
const BRAND = "RooTV";
const BRAND_ZH = "小鼠电视";

// ======================================================================= 小工具

// 画中画小窗（文档画中画，pcTogglePip）开着时 <video> 搬到了小窗的文档里：$("watchVideo") 照样拿到它。
let pipVideo = null;
const $ = (id) => document.getElementById(id) || (id === "watchVideo" ? pipVideo : null);
const qs = (sel, root) => (root || document).querySelector(sel);
const qsa = (sel, root) => [...(root || document).querySelectorAll(sel)];
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hsh = (s) => { let h = 2166136261; for (const c of String(s)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619) >>> 0; } return h; };
const RM = matchMedia("(prefers-reduced-motion: reduce)");
const SANS = "-apple-system,PingFang SC,Helvetica Neue,Microsoft YaHei,sans-serif";

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, cls, onclick) {
  const b = el("button", cls || "linkbtn", text);
  b.onclick = onclick;
  return b;
}
function lsGet(key, fallback) {
  try { const v = localStorage.getItem(key); return v === null ? fallback : v; } catch (error) { return fallback; }
}
function lsSet(key, value) {
  try { localStorage.setItem(key, value); } catch (error) { /* 无痕窗口、禁用了存储：只是不记住 */ }
}
let toastTimer = 0;
function toast(text, bad, ms) {
  const t = $("toast");
  t.textContent = text;
  t.className = "on" + (bad ? " bad" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = ""; }, ms || 2800);
}
function untoast() { clearTimeout(toastTimer); $("toast").className = ""; }
function pad(n) { return String(n).padStart(2, "0"); }
function clock(seconds) {
  seconds = Math.max(0, Math.floor(seconds));
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = seconds % 60;
  return (h ? h + ":" + pad(m) : m) + ":" + pad(s);
}
function when(at) {
  if (!at) return "—";
  const d = new Date(at * 1000), now = new Date();
  const time = pad(d.getHours()) + ":" + pad(d.getMinutes());
  if (d.toDateString() === now.toDateString()) return "今天 " + time;
  if (d.toDateString() === new Date(now.getTime() - 86400000).toDateString()) return "昨天 " + time;
  return (d.getMonth() + 1) + "月" + d.getDate() + "日 " + time;
}
function ago(at) {
  if (!at) return "";
  const s = Date.now() / 1000 - at;
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + " 分钟前";
  if (s < 86400) return Math.round(s / 3600) + " 小时前";
  if (s < 86400 * 30) return Math.round(s / 86400) + " 天前";
  return when(at);
}
function hm(at) { const date = new Date(at * 1000); return pad(date.getHours()) + ":" + pad(date.getMinutes()); }
function siteTag(site) { return site === "youtube" ? "YouTube" : "B 站"; }
function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

class SignedOut extends Error {}
async function call(method, path, body) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 404) throw new SignedOut("登录已失效");
  return response.json();
}
async function busy(btn, work) {
  btn.disabled = true;
  try { await work(); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast(error.message || "网络不通", true); }
  finally { btn.disabled = false; }
}

// ======================================================================= 图标（为本项目画的简单线条图标）

const IC = {
  home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/>',
  live: '<rect x="3" y="7" width="18" height="13" rx="3"/><path d="M8 3l4 4 4-4"/>',
  series: '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  up: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1-4 4-6 8-6s7 2 8 6"/>',
  lib: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  guide: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M8 9v11M12 14h6M12 17h4"/>',
  remote: '<rect x="7" y="2" width="10" height="20" rx="4"/><circle cx="12" cy="8" r="2"/><path d="M10 14h4M10 17h4"/>',
  set: '<path d="M19.18 9.51 L21.77 9.86 L21.77 14.14 L19.18 14.49 L18.84 15.32 L20.42 17.39 L17.39 20.42 L15.32 18.84 L14.49 19.18 L14.14 21.77 L9.86 21.77 L9.51 19.18 L8.68 18.84 L6.61 20.42 L3.58 17.39 L5.16 15.32 L4.82 14.49 L2.23 14.14 L2.23 9.86 L4.82 9.51 L5.16 8.68 L3.58 6.61 L6.61 3.58 L8.68 5.16 L9.51 4.82 L9.86 2.23 L14.14 2.23 L14.49 4.82 L15.32 5.16 L17.39 3.58 L20.42 6.61 L18.84 8.68Z"/><circle cx="12" cy="12" r="3.2"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
  play: '<path d="M7.5 5.2v13.6a1.4 1.4 0 0 0 2.1 1.2l11-6.8a1.4 1.4 0 0 0 0-2.4l-11-6.8A1.4 1.4 0 0 0 7.5 5.2z" fill="currentColor" stroke="none"/>',
  pause: '<rect x="5.8" y="4.2" width="4.8" height="15.6" rx="2.2" fill="currentColor" stroke="none"/><rect x="13.4" y="4.2" width="4.8" height="15.6" rx="2.2" fill="currentColor" stroke="none"/>',
  next: '<path d="M4.5 5.8v12.4a1.3 1.3 0 0 0 2 1.1l9.2-6.2a1.3 1.3 0 0 0 0-2.2L6.5 4.7a1.3 1.3 0 0 0-2 1.1z" fill="currentColor" stroke="none"/><rect x="17" y="4.6" width="3" height="14.8" rx="1.5" fill="currentColor" stroke="none"/>',
  prev: '<path d="M19.5 5.8v12.4a1.3 1.3 0 0 1-2 1.1l-9.2-6.2a1.3 1.3 0 0 1 0-2.2l9.2-6.2a1.3 1.3 0 0 1 2 1.1z" fill="currentColor" stroke="none"/><rect x="4" y="4.6" width="3" height="14.8" rx="1.5" fill="currentColor" stroke="none"/>',
  tv: '<rect x="2" y="5" width="20" height="13" rx="3"/><path d="M8 21h8"/>',
  pc: '<rect x="4" y="4" width="16" height="11" rx="2"/><path d="M2 19h20"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11" stroke-width="2.2"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  upc: '<path d="M6 15l6-6 6 6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  vol: '<path d="M4.2 9.4a1.2 1.2 0 0 1 1.2-1.2h2.7l4.2-3.4a.9.9 0 0 1 1.5.7v13a.9.9 0 0 1-1.5.7L8.1 15.8H5.4a1.2 1.2 0 0 1-1.2-1.2z" fill="currentColor" stroke="none"/><path d="M16.5 9.1a3.8 3.8 0 0 1 0 5.8" stroke-width="2.1"/><path d="M19.2 6.8a7.1 7.1 0 0 1 0 10.4" stroke-width="2"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/>',
  moon: '<path d="M20 15A8 8 0 1 1 9 4a7 7 0 0 0 11 11z"/>',
  ear: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  fwd: '<path d="M9 5l7 7-7 7"/>',
  warn: '<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17v.5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  r30: '<path d="M4 12a8 8 0 1 0 3-6.2"/><path d="M4 4v5h5"/>',
  f30: '<path d="M20 12a8 8 0 1 1-3-6.2"/><path d="M20 4v5h-5"/>',
  link: '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1"/><path d="M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
  hist: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  expand: '<path d="M14 4.5h5.5V10M10 19.5H4.5V14M19.5 4.5l-6 6M4.5 19.5l6-6" stroke-width="2.1"/>',
  shrink: '<path d="M19.5 10H14V4.5M4.5 14H10v5.5M14 10l6-6M10 14l-6 6" stroke-width="2.1"/>',
  full: '<path d="M4.5 9V6.2A1.7 1.7 0 0 1 6.2 4.5H9M19.5 9V6.2a1.7 1.7 0 0 0-1.7-1.7H15M4.5 15v2.8a1.7 1.7 0 0 0 1.7 1.7H9M19.5 15v2.8a1.7 1.7 0 0 1-1.7 1.7H15" stroke-width="2.1"/>',
  unfull: '<path d="M9 4.5v2.8A1.7 1.7 0 0 1 7.3 9H4.5M15 4.5v2.8A1.7 1.7 0 0 0 16.7 9h2.8M9 19.5v-2.8A1.7 1.7 0 0 0 7.3 15H4.5M15 19.5v-2.8a1.7 1.7 0 0 1 1.7-1.7h2.8" stroke-width="2.1"/>',
  pic: '<rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 8"/>',
  mute: '<path d="M4.2 9.4a1.2 1.2 0 0 1 1.2-1.2h2.7l4.2-3.4a.9.9 0 0 1 1.5.7v13a.9.9 0 0 1-1.5.7L8.1 15.8H5.4a1.2 1.2 0 0 1-1.2-1.2z" fill="currentColor" stroke="none"/><path d="M16.8 9.6l4.8 4.8M21.6 9.6l-4.8 4.8" stroke-width="2.2"/>',
  r10: '<path d="M4.8 14.3a7.8 7.8 0 1 0 2.5-8.4" stroke-width="2"/><path d="M7.8 2.8 7.2 6l3.3.7" stroke-width="2"/><text x="12.5" y="15.3" font-size="7.4" font-weight="800" text-anchor="middle" fill="currentColor" stroke="none">10</text>',
  f10: '<path d="M19.2 14.3a7.8 7.8 0 1 1-2.5-8.4" stroke-width="2"/><path d="M16.2 2.8l.6 3.2-3.3.7" stroke-width="2"/><text x="11.5" y="15.3" font-size="7.4" font-weight="800" text-anchor="middle" fill="currentColor" stroke="none">10</text>',
  pip: '<rect x="3" y="4.8" width="18" height="14.4" rx="3.2" stroke-width="2"/><rect x="11.4" y="10.6" width="7.2" height="6.2" rx="1.8" fill="currentColor" stroke="none"/>',
  pin: '<path d="M12 17v5M8 4h8l-1 6 3 3v2H6v-2l3-3z"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  chart: '<path d="M4 20V4M4 20h16"/><path d="M7 15l4-5 3 3 5-6"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.3-5.5 6.5-5.5s5.7 1.9 6.5 5.5"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.8c1.9.8 3.1 2.6 3.5 5.2"/>',
  log: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  sys: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
  keys: '<rect x="2.5" y="6" width="19" height="12" rx="2.5"/><path d="M6 10h.01M9.5 10h.01M13 10h.01M16.5 10h.01M8 14h8"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/>',
  camera: '<path d="M4 8.5A2.5 2.5 0 0 1 6.5 6H8l1.2-2h5.6L16 6h1.5A2.5 2.5 0 0 1 20 8.5v8a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 16.5z"/><circle cx="12" cy="12.5" r="3.4"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8.5" cy="9.5" r="1.7"/><path d="M21 16l-5-5-6 6-2-2-5 5"/>',
  star: '<path d="M12 3.5l2.6 5.3 5.9.86-4.25 4.14 1 5.86L12 16.9l-5.25 2.76 1-5.86L3.5 9.66l5.9-.86z"/>',
  cal: '<rect x="3" y="4.5" width="18" height="16.5" rx="2.5"/><path d="M8 2.5v4M16 2.5v4M3 9.5h18"/>',
  airplay: '<path d="M5 17H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-1"/><path d="M12 14l5 6H7l5-6z" fill="currentColor" stroke="none"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 8-3 8h18s-3-1-3-8"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
  bookmark: '<path d="M6 4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v17l-6-4-6 4z"/>',
};
const ic = (n, s = 20) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[n] || ""}</svg>`;
function hydrateIcons(root) {
  for (const node of qsa("[data-ic]", root)) node.innerHTML = ic(node.dataset.ic, Number(node.dataset.ics || 20));
}

// ======================================================================= 标志（图标 B「鼠耳小电视」和字标）
// 和原型 docs/design/media-center/index.html 的 BRAND-ICONS 是同一份画法（只留选定的 B）；
// 应用图标的 PNG / ICNS / ICO 由改名那一步从 docs/design/media-center/brand/icon-b*.svg 导出。

const MC = { body: "#dcd6e6", shade: "#c3bcd2", ear: "#ffb3c4", nose: "#ff6f86" };
const SQUIRCLE = (() => { const n = 5, pts = []; for (let i = 0; i < 72; i++) { const t = i / 72 * 2 * Math.PI, c = Math.cos(t), s = Math.sin(t);
  pts.push([512 + 512 * Math.sign(c) * Math.abs(c) ** (2 / n), 512 + 512 * Math.sign(s) * Math.abs(s) ** (2 / n)]); }
  return "M" + pts.map((p) => p.map((v) => v.toFixed(1)).join(" ")).join("L") + "Z"; })();
const rr = (x, y, w, h, r) => `M${x + r} ${y}H${x + w - r}A${r} ${r} 0 0 1 ${x + w} ${y + r}V${y + h - r}A${r} ${r} 0 0 1 ${x + w - r} ${y + h}H${x + r}A${r} ${r} 0 0 1 ${x} ${y + h - r}V${y + r}A${r} ${r} 0 0 1 ${x + r} ${y}Z`;
const ear = (cx, cy, r, ri) => `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${MC.body}"/><circle cx="${cx}" cy="${cy}" r="${ri}" fill="${MC.ear}"/>`;
let BUID = 0;
function iconSVG(size, small, label) {
  const u = "bi" + (BUID++);
  const g = small
    ? `${ear(282, 300, 176, 100)}${ear(742, 300, 176, 100)}<path d="${rr(112, 300, 800, 610, 200)}" fill="${MC.body}"/><path d="${rr(204, 404, 616, 416, 132)}" fill="#20264a"/>
      <circle cx="420" cy="592" r="50" fill="#fff3e6"/><circle cx="604" cy="592" r="50" fill="#fff3e6"/><ellipse cx="512" cy="686" rx="42" ry="32" fill="${MC.nose}"/>`
    : `${ear(300, 300, 150, 92)}${ear(724, 300, 150, 92)}<path d="M214 604l-118 -22M214 654l-112 20M810 604l118 -22M810 654l112 20" stroke="${MC.body}" stroke-width="16" stroke-linecap="round"/>
      <path d="${rr(306, 820, 112, 76, 38)}" fill="${MC.shade}"/><path d="${rr(606, 820, 112, 76, 38)}" fill="${MC.shade}"/>
      <path d="${rr(152, 334, 720, 548, 180)}" fill="#000" opacity=".22"/><path d="${rr(152, 300, 720, 548, 180)}" fill="${MC.body}"/>
      <defs><radialGradient id="${u}g" cx=".5" cy=".38" r=".7"><stop offset="0" stop-color="#3f4c92"/><stop offset="1" stop-color="#1f2446"/></radialGradient></defs>
      <path d="${rr(236, 392, 552, 372, 120)}" fill="url(#${u}g)"/>
      <circle cx="380" cy="640" r="28" fill="${MC.nose}" opacity=".45"/><circle cx="644" cy="640" r="28" fill="${MC.nose}" opacity=".45"/>
      <circle cx="436" cy="560" r="38" fill="#fff3e6"/><circle cx="588" cy="560" r="38" fill="#fff3e6"/><ellipse cx="512" cy="628" rx="30" ry="22" fill="${MC.nose}"/>
      <path d="M464 668q24 28 48 0q24 28 48 0" stroke="#fff3e6" stroke-width="16" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="${size}" height="${size}"${label ? ` role="img" aria-label="${esc(label)}"` : ' aria-hidden="true"'}><defs><linearGradient id="${u}b" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4a5aa0"/><stop offset="1" stop-color="#1b2145"/></linearGradient>
<linearGradient id="${u}h" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".22"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
<path d="${SQUIRCLE}" fill="url(#${u}b)"/><path d="${SQUIRCLE}" fill="url(#${u}h)"/>${g}</svg>`;
}
function brandIconHTML(size, label) {
  const meta = qs('meta[name="tv-icon-v"]');
  const v = meta ? meta.content : "";
  const src = "icon-180.png" + (v ? "?v=" + encodeURIComponent(v) : "");
  const alt = label ? ` alt="${esc(label)}"` : ' alt="" aria-hidden="true"';
  return `<img class="wml-ic" src="${src}" width="${size}" height="${size}"${alt}>`;
}
// 进度条上的滑块：新毛绒珊瑚橘风格的小鼠电视（鼠耳朵、机身、屏幕、眼睛、鼻子），不要后面的圆角方底。视框裁到它自己那么大。
function knobSVG() {
  return '<img src="player/knob.png" alt="" aria-hidden="true" draggable="false">';
}
// 字标「RooTV」：圆头粗线条画的几何字母，不依赖字体。
function wordmarkSVG(h, label) {
  return `<svg class="wmk" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 322 104" height="${h}" width="${(h * 322 / 104).toFixed(1)}"${label === false ? ' aria-hidden="true"' : ' role="img" aria-label="RooTV"'}><g fill="none" stroke-width="17" stroke-linecap="round" stroke-linejoin="round">
<path d="M12 20V86M12 20H36a20 20 0 0 1 0 40H12M33 60 54 86" stroke="currentColor"/><circle cx="96" cy="63" r="22.5" stroke="currentColor"/><circle cx="158" cy="63" r="22.5" stroke="currentColor"/>
<path d="M202 20H256M229 20V86M270 20 290 86 310 20" stroke="#ff6b3d"/></g></svg>`;
}

// ======================================================================= 占位图：封面、台标、头像
// 每个图位都有一张由标题决定的占位图（取不到封面、还在加载时），网格不会塌。

function lcg(seed) { let s = seed || 1; return () => (s = (Math.imul(s, 1103515245) + 12345) >>> 0) / 4294967296; }
const ART_PALETTES = [
  ["#2e1814", "#100b0c", "#ff6b3d", "#ffb088"], // Coral Ember
  ["#16203a", "#0b0e18", "#5e8bff", "#9ec0ff"], // Midnight Indigo
  ["#102a2e", "#091114", "#38c9b9", "#8cece0"], // Deep Cinema Teal
  ["#271736", "#0e0a15", "#b86bff", "#dfadff"], // Velvet Plum
  ["#2e2114", "#110d0a", "#f5a142", "#ffd28f"], // Amber Noir
  ["#301620", "#110a0e", "#f05c7a", "#ffa3b8"], // Crimson Velvet
  ["#192536", "#0b0f16", "#64a8e8", "#a9d4ff"], // Slate Sapphire
  ["#162b21", "#0a110e", "#4cc786", "#9ae6be"], // Moss Dusk
];
function artTitleLines(title, wide) {
  const chars = [...String(title || "").trim().replace(/\s+/g, " ")];
  if (!chars.length) return { lines: [], fs: wide ? 17 : 18 };
  const maxUnits = wide ? 14.5 : 8.5;
  const cw = (ch) => (ch.length === 1 && ch.charCodeAt(0) < 128 ? 0.56 : 1);
  const lines = [];
  let cur = [], w = 0, idx = 0;
  while (idx < chars.length && lines.length < 2) {
    const ch = chars[idx], u = cw(ch);
    if (cur.length && w + u > maxUnits) {
      if (lines.length === 1) break;
      lines.push(cur.join("").trimEnd());
      cur = ch === " " ? [] : [ch];
      w = ch === " " ? 0 : u;
    } else {
      cur.push(ch);
      w += u;
    }
    idx++;
  }
  if (idx < chars.length) {
    while (cur.length && w + 0.8 > maxUnits) { w -= cw(cur.pop()); }
    lines.push((cur.join("").trimEnd() || chars[0]) + "…");
  } else if (cur.length) {
    lines.push(cur.join("").trimEnd());
  }
  const firstW = [...(lines[0] || "")].reduce((s, ch) => s + cw(ch), 0);
  const fs = wide
    ? (lines.length > 1 ? 15.5 : firstW <= 9.5 ? 19 : 17)
    : (lines.length > 1 ? 16 : firstW <= 5.5 ? 21 : firstW <= 7.2 ? 18.5 : 16.5);
  return { lines, fs };
}
function art(t, ratio, opt) {
  opt = opt || {};
  const wide = ratio !== "p";
  const W = wide ? 320 : 200, H = wide ? 180 : 300;
  const v = hsh(t), u = v >>> 0;
  const k = opt.motif != null ? ((opt.motif % 5) + 5) % 5 : (u >>> 3) % 5;
  const id = "ga" + (wide ? "w" : "p") + u.toString(36) + k + (opt.hue != null ? "_" + opt.hue : "");
  const [bg1, bg2, glow, accent] = opt.hue != null
    ? (() => {
        const h = ((opt.hue % 360) + 360) % 360;
        return [`hsl(${h} 38% 16%)`, `hsl(${(h + 24) % 360} 44% 7%)`, `hsl(${h} 85% 62%)`, `hsl(${(h + 18) % 360} 90% 80%)`];
      })()
    : ART_PALETTES[u % ART_PALETTES.length];
  const cx = wide ? W * 0.68 : W * 0.5, cy = wide ? H * 0.44 : H * 0.36;
  const rx = wide ? 56 : 50, ry = wide ? 60 : 36;
  let m = "";
  if (k === 0) {
    // Cinema Aperture：细同心镜头环 + 斜向柔光束
    m = `<g fill="none" stroke="${accent}">`
      + `<circle cx="${cx}" cy="${cy}" r="${wide ? 62 : 64}" stroke-opacity=".11" stroke-width="1"/>`
      + `<circle cx="${cx}" cy="${cy}" r="${wide ? 42 : 44}" stroke-opacity=".19" stroke-width="1.2"/>`
      + `<circle cx="${cx}" cy="${cy}" r="${wide ? 23 : 24}" stroke-opacity=".28" stroke-width="1.2"/>`
      + `</g>`
      + `<polygon points="${cx - 12},${cy - 8} ${W},${wide ? 0 : cy - 95} ${W},${wide ? 68 : cy - 10}" fill="${glow}" opacity=".09"/>`
      + `<circle cx="${cx}" cy="${cy}" r="5" fill="${accent}" opacity=".55"/>`;
  } else if (k === 1) {
    // RooTV Brand Emblem：柔和毛绒熊电视剪影
    const s = wide ? 0.62 : 0.72;
    const tx = cx - 44 * s, ty = cy - 42 * s;
    m = `<g transform="translate(${tx.toFixed(1)} ${ty.toFixed(1)}) scale(${s})" opacity=".26">`
      + `<circle cx="18" cy="18" r="16" fill="${glow}"/><circle cx="18" cy="18" r="9" fill="${accent}" opacity=".75"/>`
      + `<circle cx="70" cy="18" r="16" fill="${glow}"/><circle cx="70" cy="18" r="9" fill="${accent}" opacity=".75"/>`
      + `<rect x="4" y="18" width="80" height="62" rx="22" fill="${glow}"/>`
      + `<rect x="14" y="30" width="60" height="39" rx="13" fill="${bg2}" opacity=".88"/>`
      + `<circle cx="32" cy="48" r="5.5" fill="${accent}"/><circle cx="56" cy="48" r="5.5" fill="${accent}"/>`
      + `<ellipse cx="44" cy="56" rx="4.5" ry="3" fill="${accent}" opacity=".85"/></g>`;
  } else if (k === 2) {
    // Broadcast Waves：同心信号波弧 + 发光信标
    m = `<g fill="none" stroke="${accent}" stroke-linecap="round">`
      + `<circle cx="${cx}" cy="${cy}" r="18" stroke-opacity=".34" stroke-width="1.5"/>`
      + `<circle cx="${cx}" cy="${cy}" r="36" stroke-opacity=".22" stroke-width="1.3" stroke-dasharray="14 8"/>`
      + `<circle cx="${cx}" cy="${cy}" r="56" stroke-opacity=".14" stroke-width="1.1"/>`
      + `<circle cx="${cx}" cy="${cy}" r="78" stroke-opacity=".08" stroke-width="1"/>`
      + `</g><circle cx="${cx}" cy="${cy}" r="6" fill="${glow}" opacity=".75"/><circle cx="${cx}" cy="${cy}" r="2.6" fill="#fff" opacity=".85"/>`;
  } else if (k === 3) {
    // Frosted Glass Prism：叠层斜切磨砂玻璃片 + 细高光边
    const pw = wide ? 96 : 92, ph = wide ? 76 : 112;
    m = `<g transform="translate(${(cx - pw * 0.45).toFixed(1)} ${(cy - ph * 0.45).toFixed(1)}) rotate(-14)">`
      + `<rect x="-12" y="10" width="${pw}" height="${ph}" rx="18" fill="${glow}" fill-opacity=".12" stroke="${accent}" stroke-opacity=".20" stroke-width="1"/>`
      + `<rect x="14" y="-8" width="${pw}" height="${ph}" rx="18" fill="#fff" fill-opacity=".06" stroke="#fff" stroke-opacity=".20" stroke-width="1"/></g>`;
  } else {
    // Cinema Filmstrip：右侧齿孔胶片条 + 放映机斜向光锥
    let ticks = "";
    const step = wide ? 22 : 24, fx = W - (wide ? 28 : 26);
    for (let y = 10; y < H - 12; y += step) {
      ticks += `<rect x="${fx}" y="${y}" width="11" height="10" rx="2.5" fill="${accent}" opacity=".16"/>`;
    }
    m = `<polygon points="${wide ? 0 : -10},${wide ? -6 : 18} ${W},${wide ? 42 : 118} ${W},${wide ? 124 : 204} ${wide ? 0 : -10},${wide ? 66 : 94}" fill="${glow}" opacity=".10"/>`
      + `<rect x="${fx - 6}" y="0" width="23" height="${H}" fill="#fff" fill-opacity=".035"/>`
      + `<line x1="${fx - 6}" y1="0" x2="${fx - 6}" y2="${H}" stroke="#fff" stroke-opacity=".08" stroke-width="1"/>${ticks}`;
  }
  let txt = "";
  let scrim = "";
  if (opt.title) {
    const { lines, fs } = artTitleLines(opt.title, wide);
    const lh = fs * 1.32;
    const baseY = H - (wide ? 18 : 22) - (lines.length - 1) * lh;
    const barY = baseY - fs - 10;
    scrim = `<rect width="${W}" height="${H}" fill="url(#${id}s)"/>`;
    txt = `<rect x="16" y="${barY.toFixed(1)}" width="24" height="2.6" rx="1.3" fill="${glow}" opacity=".9"/>`
      + lines.map((line, i) => `<text x="16" y="${(baseY + i * lh).toFixed(1)}" font-family="${SANS}" font-weight="700" font-size="${fs}" fill="#fff" fill-opacity=".95">${esc(line)}</text>`).join("");
  }
  if (opt.kick) {
    txt += `<text x="14" y="24" font-family="${SANS}" font-weight="700" font-size="10.5" fill="#fff" opacity=".62" letter-spacing="1.4">${esc(opt.kick)}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid slice" aria-hidden="true">`
    + `<defs>`
    + `<linearGradient id="${id}b" x1="0" y1="0" x2=".65" y2="1"><stop offset="0" stop-color="${bg1}"/><stop offset="1" stop-color="${bg2}"/></linearGradient>`
    + `<radialGradient id="${id}r" cx="${(cx / W * 100).toFixed(1)}%" cy="${(cy / H * 100).toFixed(1)}%" r="${Math.max(rx, ry)}%"><stop offset="0" stop-color="${glow}" stop-opacity=".40"/><stop offset="55%" stop-color="${glow}" stop-opacity=".11"/><stop offset="100%" stop-color="${glow}" stop-opacity="0"/></radialGradient>`
    + `<linearGradient id="${id}s" x1="0" y1=".42" x2="0" y2="1"><stop offset="0" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".82"/></linearGradient>`
    + `</defs>`
    + `<rect width="${W}" height="${H}" fill="url(#${id}b)"/>`
    + `<rect width="${W}" height="${H}" fill="url(#${id}r)"/>`
    + m + scrim
    + `<rect x=".5" y=".5" width="${W - 1}" height="${H - 1}" fill="none" stroke="#fff" stroke-opacity=".09"/>`
    + txt + `</svg>`;
}
// 台名 → 台标徽标上的两行字：「CCTV-1 综合」→ CCTV / 1，「湖南卫视」→ 湖南 / 卫视。
function shortName(name) {
  const text = String(name || "").replace(/\s+/g, "");
  const m = text.match(/^(CCTV|CGTN|CETV)-?(\d+\+?|4K|8K|少儿|新闻|音乐)?/i);
  if (m) return [m[1].toUpperCase(), m[2] || ""];
  const w = text.replace(/(HD|高清|超清|标清|4K)$/i, "");
  if (/卫视$/.test(w) && w.length > 2) return [w.slice(0, -2).slice(0, 4), "卫视"];
  return [[...w].slice(0, 4).join(""), ""];
}
function badgeSVG(name) {
  const [a, b] = shortName(name), hue = hsh(name) % 360;
  const t = b ? `<text x="32" y="16" text-anchor="middle" font-family="${SANS}" font-size="10" font-weight="600" fill="#fff" opacity=".85">${esc(a)}</text><text x="32" y="33" text-anchor="middle" font-family="${SANS}" font-size="${[...b].length > 2 ? 12 : 16}" font-weight="800" fill="#fff">${esc(b)}</text>`
    : `<text x="32" y="26" text-anchor="middle" font-family="${SANS}" font-size="${[...a].length > 3 ? 11 : 14}" font-weight="800" fill="#fff">${esc(a)}</text>`;
  return `<svg viewBox="0 0 64 40" width="64" height="40" aria-hidden="true"><rect width="64" height="40" rx="9" fill="hsl(${hue} 52% 36%)"/><rect x=".5" y=".5" width="63" height="39" rx="8.5" fill="none" stroke="#fff" stroke-opacity=".18"/>${t}</svg>`;
}
function avatarSVG(name, s) {
  const hue = hsh(name) % 360, ch = [...String(name || "?")][0];
  return `<svg viewBox="0 0 72 72" width="${s}" height="${s}" aria-hidden="true"><circle cx="36" cy="36" r="36" fill="hsl(${hue} 44% 40%)"/><circle cx="36" cy="80" r="34" fill="hsl(${(hue + 30) % 360} 48% 24%)"/><text x="36" y="45" text-anchor="middle" font-family="${SANS}" font-size="27" font-weight="700" fill="#fff">${esc(ch)}</text></svg>`;
}
const imgTag = (url, cls) => url ? `<img src="${esc(url)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer"${cls ? ` class="${cls}"` : ""}>` : "";
// 整块重画（扫描时每 3 秒一次）时把已经显示出来的图原样搬回去：换成新的 <img> 时 Safari 会先空一下再重新解码，
// 海报几秒闪一次。同一个 src 的新图换成旧的那个元素（按出现的先后一一对上）。
function setKeepImgs(box, html) {
  if (box._keepHtml === html && (html === "" ? box.childElementCount === 0 : box.childElementCount > 0)) return;
  const old = new Map();
  for (const img of box.querySelectorAll("img")) {
    if (!img.complete || !img.naturalWidth) continue;
    const key = img.getAttribute("src") + "|" + img.className;
    if (!old.has(key)) old.set(key, []);
    old.get(key).push(img);
  }
  box._keepHtml = html;
  box.innerHTML = html;
  if (!old.size) return;
  for (const img of box.querySelectorAll("img")) {
    const list = old.get(img.getAttribute("src") + "|" + img.className);
    if (list && list.length) img.replaceWith(list.shift());
  }
}
// 本站的封面代理（api/…thumb…）偶尔没取到（限速、图床一时连不上）：过 2、6、15 秒再试，不让卡片一直空着。
const IMG_RETRY_MS = [2000, 6000, 15000];
document.addEventListener("error", (event) => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !/(^|\/)api\/[a-z]+\/thumb\?/.test(img.getAttribute("src") || "")) return;
  const n = Number(img.dataset.retry || 0);
  if (n >= IMG_RETRY_MS.length) return;
  img.dataset.retry = String(n + 1);
  setTimeout(() => {
    if (!img.isConnected) return;
    const src = img.getAttribute("src").replace(/&_r=\d+$/, "");
    img.setAttribute("src", src + "&_r=" + (n + 1));
  }, IMG_RETRY_MS[n]);
}, true);
// 取不到的图（404、502、图床连不上）：去掉，露出下面的占位图。
document.addEventListener("error", (event) => {
  const t = event.target;
  if (t && t.id === "pcPoster") { t.hidden = true; t.removeAttribute("src"); return; }   // 播放器的封面留着下次用
  // 豆瓣的海报经中转一张一张取，同时要的太多时中转回 503：先藏起来露出占位图，过几秒再要（至多 6 次）。
  if (t && t.tagName === "IMG" && /api\/library\/douban\/poster\//.test(t.src || "") && (Number(t.dataset.tries) || 0) < 6) {
    const tries = (Number(t.dataset.tries) || 0) + 1, base = t.src.replace(/\?.*$/, "");
    t.dataset.tries = String(tries);
    t.style.visibility = "hidden";
    t.addEventListener("load", () => { t.style.visibility = ""; }, { once: true });
    setTimeout(() => { if (t.isConnected) t.src = base + "?r=" + tries; }, 3000 + Math.random() * 4000);
    return;
  }
  if (t && t.tagName === "IMG" && !t.closest("#petgrid")) t.remove();
}, true);

// ======================================================================= 主题

function applyTheme(theme) {
  theme = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  const meta = qs('meta[name="theme-color"]');
  if (meta) meta.content = theme === "light" ? "#f2f2f6" : "#0b0b0d";
  try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "theme", theme }); } catch {}
  for (const b of qsa("[data-theme-pick]")) b.setAttribute("aria-pressed", String(b.dataset.themePick === theme));
}
applyTheme(lsGet("rootv.theme", "dark"));
for (const b of qsa("[data-theme-pick]")) b.onclick = () => { lsSet("rootv.theme", b.dataset.themePick); applyTheme(b.dataset.themePick); };

// ---- MacBook 节能模式 (#25)：关闭毛玻璃模糊、环境光与 3D 动效，降低耗电与发热 ----
function isPowerSave() { return lsGet("rootv.powerSave", "0") === "1"; }
function applyPowerSave(on, syncAmb = true) {
  const flag = !!on;
  document.documentElement.dataset.powerSave = flag ? "1" : "";
  const sw = $("powerSaveSw");
  if (sw) sw.setAttribute("aria-checked", String(flag));
  lsSet("rootv.powerSave", flag ? "1" : "0");
  if (flag && typeof tiltEl !== "undefined" && tiltEl) {
    if (typeof resetTilt === "function") resetTilt(tiltEl);
    tiltEl = null;
  }
  if (syncAmb && typeof pcAmbientSync === "function") pcAmbientSync();
}
applyPowerSave(isPowerSave(), false);
if ($("powerSaveSw")) $("powerSaveSw").onclick = () => applyPowerSave(!isPowerSave());

// ---- 客厅 10 英尺 TV 模式 (#19) ----
function tvSpatialNext(origin, rects, dir) {
  if (!origin || !Array.isArray(rects) || !rects.length) return -1;
  const ox = (origin.left + origin.right) / 2;
  const oy = (origin.top + origin.bottom) / 2;
  let bestIdx = -1;
  let bestScore = Infinity;
  for (let i = 0; i < rects.length; i++) {
    const r = rects[i];
    if (!r) continue;
    const cx = (r.left + r.right) / 2;
    const cy = (r.top + r.bottom) / 2;
    const dx = cx - ox;
    const dy = cy - oy;
    let primaryDist = 0;
    let crossDist = 0;
    if (dir === "right") {
      if (dx <= 1) continue;
      primaryDist = dx;
      crossDist = Math.abs(dy);
    } else if (dir === "left") {
      if (dx >= -1) continue;
      primaryDist = -dx;
      crossDist = Math.abs(dy);
    } else if (dir === "down") {
      if (dy <= 1) continue;
      primaryDist = dy;
      crossDist = Math.abs(dx);
    } else if (dir === "up") {
      if (dy >= -1) continue;
      primaryDist = -dy;
      crossDist = Math.abs(dx);
    } else {
      return -1;
    }
    const score = primaryDist + crossDist * 2.2;
    if (score < bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }
  return bestIdx;
}
function isTvMode() { return lsGet("rootv.tvMode", "0") === "1"; }
function applyTvMode(on) {
  const flag = !!on;
  document.documentElement.dataset.tvMode = flag ? "1" : "";
  lsSet("rootv.tvMode", flag ? "1" : "0");
  const sw = $("tvModeSw");
  if (sw) sw.setAttribute("aria-checked", String(flag));
  const pill = $("tvExitPill");
  if (pill) pill.hidden = !flag;
  const menuBtn = qs("#topMoreMenu [data-tv-toggle]");
  if (menuBtn) menuBtn.innerHTML = `<span>${ic("tv", 15)}${flag ? "退出客厅 TV 模式" : "客厅 TV 模式"}</span><small>⇧T</small>`;
  if (flag) document.documentElement.classList.add("kb");
}
applyTvMode(isTvMode());
if ($("tvModeSw")) $("tvModeSw").onclick = () => {
  const next = !isTvMode();
  applyTvMode(next);
  toast(next ? "已开启客厅 TV 模式（Esc 退出）" : "已退出客厅 TV 模式");
};
if ($("tvExitPill")) $("tvExitPill").onclick = () => {
  applyTvMode(false);
  toast("已退出客厅 TV 模式");
};

// ---- 新剧更新桌面通知 (#11) ----
function isNotifyUpdates() { return lsGet("rootv.notifyUpdates", "0") === "1"; }
function setNotifyUpdates(on, askPermission = true) {
  const flag = !!on;
  lsSet("rootv.notifyUpdates", flag ? "1" : "0");
  const sw = $("notifyUpdatesSw");
  if (sw) sw.setAttribute("aria-checked", String(flag));
  for (const btn of qsa("[data-cal-notify]")) btn.setAttribute("aria-pressed", String(flag));
  if (flag && askPermission && !hasMacWindowBridge() && typeof Notification !== "undefined" && Notification.permission === "default") {
    try { Notification.requestPermission(); } catch (_) {}
  }
  if (flag) scheduleNotifyPoll();
  else { clearInterval(calNotifyTimer); calNotifyTimer = 0; }
}
function loadNotifiedIds() {
  try {
    const raw = lsGet("rootv.notifiedIds", "[]");
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr.slice(-200) : [];
  } catch (_) {
    return [];
  }
}
function saveNotifiedIds(ids) {
  const capped = Array.isArray(ids) ? [...new Set(ids.filter(Boolean).map(String))].slice(-200) : [];
  lsSet("rootv.notifiedIds", JSON.stringify(capped));
}
function hasMacWindowBridge() {
  return !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow);
}
function dispatchDesktopNotifications(latest) {
  if (!isNotifyUpdates() || !Array.isArray(latest) || !latest.length) return 0;
  const known = loadNotifiedIds();
  const fresh = pickNewNotifications(latest, known, 3);
  if (!fresh.length) return 0;
  let sent = 0;
  const nextIds = known.slice();
  for (const it of fresh) {
    const id = String(it.id || "");
    if (!id) continue;
    const title = String(it.title || "新剧更新");
    const body = String(it.subtitle || "点击查看详情");
    const routeStr = String(it.route || "lib/calendar");
    let delivered = false;
    if (hasMacWindowBridge()) {
      try {
        window.webkit.messageHandlers.rootvWindow.postMessage({ action: "notify", id, title, body, route: routeStr });
        delivered = true;
      } catch (_) {}
    } else if (typeof Notification !== "undefined" && Notification.permission === "granted") {
      try {
        const n = new Notification(title, { body, tag: id });
        n.onclick = () => {
          try { window.focus(); } catch (_) {}
          location.hash = "#/" + routeStr.replace(/^#?\/?/, "");
          n.close();
        };
        delivered = true;
      } catch (_) {}
    }
    if (delivered) {
      nextIds.push(id);
      sent++;
    }
  }
  if (sent > 0) saveNotifiedIds(nextIds);
  return sent;
}
let calNotifyTimer = 0;
function scheduleNotifyPoll() {
  clearInterval(calNotifyTimer);
  calNotifyTimer = 0;
  if (!isNotifyUpdates() || !me || isGuest()) return;
  calNotifyTimer = setInterval(() => {
    if (document.visibilityState === "visible" && isNotifyUpdates() && me && !isGuest()) {
      loadCalendar(false, true);
    }
  }, 10 * 60 * 1000);
}
setNotifyUpdates(isNotifyUpdates(), false);
if ($("notifyUpdatesSw")) $("notifyUpdatesSw").onclick = () => {
  const next = !isNotifyUpdates();
  setNotifyUpdates(next, true);
  toast(next ? "已开启新剧更新桌面通知" : "已关闭新剧更新桌面通知");
  if (next && route === "lib" && libTab === "calendar") renderCalendar();
};
window.addEventListener("rootv-navigate", (e) => {
  const raw = e && e.detail && e.detail.route ? String(e.detail.route) : "";
  if (!raw) return;
  const clean = raw.replace(/^#?\/?/, "");
  if (clean) location.hash = "#/" + clean;
});

// ---- 自定义首页布局与频道可见性 (#24) ----
const HOME_SHELF_DEFS = [
  ["continue", "继续观看"],
  ["library", "私人片库 · 影视精选"],
  ["live", "直播 · 正在播"],
  ["favs", "我的收藏"],
  ["series", "剧集追更"],
  ["feeds", "B 站与 YouTube 推荐"],
  ["creators", "UP 主更新"],
  ["wished", "想看的片子到了"],
  ["weblib", "私人网址片源"],
];
const HIDEABLE_CHANNELS = [
  ["live", "直播"],
  ["movies", "电影"],
  ["series", "剧集"],
  ["anime", "动画"],
  ["videos", "视频"],
];
function normalizeHomeLayout(raw) {
  const validShelves = HOME_SHELF_DEFS.map(([id]) => id);
  const validSet = new Set(validShelves);
  const hideableSet = new Set(HIDEABLE_CHANNELS.map(([id]) => id));
  const src = raw && typeof raw === "object" ? raw : {};
  const order = [];
  for (const id of Array.isArray(src.order) ? src.order : []) {
    if (validSet.has(id) && !order.includes(id)) order.push(id);
  }
  for (const id of validShelves) if (!order.includes(id)) order.push(id);
  const hiddenShelves = [...new Set((Array.isArray(src.hiddenShelves) ? src.hiddenShelves : []).filter((id) => validSet.has(id)))];
  const hiddenChannels = [...new Set((Array.isArray(src.hiddenChannels) ? src.hiddenChannels : []).filter((id) => hideableSet.has(id)))];
  return { order, hiddenShelves, hiddenChannels };
}
function moveHomeShelf(order, id, delta) {
  const arr = Array.isArray(order) ? order.slice() : [];
  const idx = arr.indexOf(id);
  const next = idx + delta;
  if (idx < 0 || next < 0 || next >= arr.length) return arr;
  const tmp = arr[idx];
  arr[idx] = arr[next];
  arr[next] = tmp;
  return arr;
}
function loadHomeLayout() {
  try {
    const raw = lsGet("rootv.homeLayout", "");
    return normalizeHomeLayout(raw ? JSON.parse(raw) : null);
  } catch (_) {
    return normalizeHomeLayout(null);
  }
}
let homeLayout = loadHomeLayout();
function saveHomeLayout(next) {
  homeLayout = normalizeHomeLayout(next);
  lsSet("rootv.homeLayout", JSON.stringify(homeLayout));
  if (me) renderTop();
  if (route === "home" && homeData) renderHome();
}
function renderHomeLayoutSheet() {
  const body = $("homeLayoutBody");
  if (!body) return;
  const shelfNames = new Map(HOME_SHELF_DEFS);
  const hiddenSh = new Set(homeLayout.hiddenShelves);
  const hiddenCh = new Set(homeLayout.hiddenChannels);
  const shelfRows = homeLayout.order.map((id, i) => {
    const on = !hiddenSh.has(id);
    const label = shelfNames.get(id) || id;
    return `<div class="hl-row${on ? "" : " off"}"><span class="hl-name">${esc(label)}</span><div class="hl-acts">`
      + `<button type="button" class="hl-mv" data-hl-mv="${esc(id)}" data-hl-d="-1" aria-label="上移 ${esc(label)}"${i === 0 ? " disabled" : ""}>↑</button>`
      + `<button type="button" class="hl-mv" data-hl-mv="${esc(id)}" data-hl-d="1" aria-label="下移 ${esc(label)}"${i === homeLayout.order.length - 1 ? " disabled" : ""}>↓</button>`
      + `<button type="button" class="sw" role="switch" aria-checked="${on}" data-hl-shelf="${esc(id)}" aria-label="显示 ${esc(label)}"></button>`
      + `</div></div>`;
  }).join("");
  const chRows = HIDEABLE_CHANNELS.map(([id, label]) => {
    const on = !hiddenCh.has(id);
    return `<div class="hl-row${on ? "" : " off"}"><span class="hl-name">${esc(label)}</span>`
      + `<button type="button" class="sw" role="switch" aria-checked="${on}" data-hl-ch="${esc(id)}" aria-label="显示 ${esc(label)} 频道"></button></div>`;
  }).join("");
  body.innerHTML = `<div class="hl-sec"><h3>首页区块顺序与显示</h3><div class="hl-list">${shelfRows}</div></div>`
    + `<div class="hl-sec"><h3>顶栏频道显示</h3><div class="hl-list">${chRows}</div></div>`
    + `<div class="hl-foot"><button type="button" class="ghost sm" id="homeLayoutReset">恢复默认排版</button></div>`;
}
function openHomeLayoutSheet() {
  renderHomeLayoutSheet();
  openSheet($("homeLayoutSheet"));
}
document.addEventListener("click", (event) => {
  const t = event.target instanceof Element ? event.target : null;
  if (!t) return;
  if (t.closest("[data-home-layout]")) { openHomeLayoutSheet(); return; }
  const mv = t.closest("[data-hl-mv]");
  if (mv) {
    const nextOrder = moveHomeShelf(homeLayout.order, mv.dataset.hlMv, Number(mv.dataset.hlD));
    saveHomeLayout(Object.assign({}, homeLayout, { order: nextOrder }));
    renderHomeLayoutSheet();
    return;
  }
  const sh = t.closest("[data-hl-shelf]");
  if (sh) {
    const id = sh.dataset.hlShelf;
    const set = new Set(homeLayout.hiddenShelves);
    if (set.has(id)) set.delete(id); else set.add(id);
    saveHomeLayout(Object.assign({}, homeLayout, { hiddenShelves: [...set] }));
    renderHomeLayoutSheet();
    return;
  }
  const ch = t.closest("[data-hl-ch]");
  if (ch) {
    const id = ch.dataset.hlCh;
    const set = new Set(homeLayout.hiddenChannels);
    if (set.has(id)) set.delete(id); else set.add(id);
    saveHomeLayout(Object.assign({}, homeLayout, { hiddenChannels: [...set] }));
    renderHomeLayoutSheet();
    return;
  }
  if (t.closest("#homeLayoutReset")) {
    saveHomeLayout(null);
    renderHomeLayoutSheet();
    toast("已恢复默认首页排版");
  }
});

// ---- 首页壁纸（server/relay/wallpaper.py）：大图后面垫一张 dharmx/walls 仓库里的壁纸，图是中转下载好的，
// 浏览器只连中转。打开页面后第一次到首页挑一张（GET api/home/wallpaper），之后首页重画、数据刷新都用这一张；
// 「换一张」再问一次（not=现在这张）。开关在「设置 → 通用 → 外观」，和深色、浅色一样记在这个浏览器里；关了就不问。
// 没有壁纸（中转不在家里、池子还空着、图片加载失败、没网）：照原来的样子，什么也不说。
let wall = null;            // 已经加载好的那张：{id, url, credit, theme, name}
let wallAsked = false, wallTries = 0;
const wallOn = () => !!(data && data.wallpaper) && lsGet("rootv.wall", "1") === "1";
async function loadWall(avoid) {
  if (!wallOn()) return false;
  wallAsked = true;
  let answer;
  try { answer = await call("GET", "api/home/wallpaper" + (avoid ? "?not=" + encodeURIComponent(avoid) : "")); }
  catch (error) { return false; }
  const w = answer && answer.ok ? answer.wallpaper : null;
  if (!w || (avoid && w.id === avoid)) {
    // 中转刚开始往池子里补：过一会儿再问，最多三次。
    if (!w && !avoid && answer && answer.filling && ++wallTries <= 3) setTimeout(() => { if (!wall && route === "home") loadWall(); }, 20000);
    return false;
  }
  return new Promise((resolve) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => { wall = Object.assign({}, w, { fresh: true }); if (route === "home") renderHome(); resolve(true); };
    img.onerror = () => resolve(false);
    img.src = w.url;
  });
}
async function nextWall(btn) {
  if (!wall) return;
  btn.disabled = true;
  if (!await loadWall(wall.id)) { btn.disabled = false; toast("暂时没有别的壁纸，过一会儿再换"); }
}
function applyWallSetting() {
  $("wallRow").hidden = !(data && data.wallpaper);
  $("wallSw").setAttribute("aria-checked", String(lsGet("rootv.wall", "1") === "1"));
}
$("wallSw").onclick = () => {
  const on = lsGet("rootv.wall", "1") !== "1";
  lsSet("rootv.wall", on ? "1" : "0");
  applyWallSetting();
  if (on && !wall) loadWall();
  if (route === "home") renderHome();
};

// ======================================================================= 状态

// 和固件 xiaozhi_tv_ui_assets.h 的 PETS[] 同序（同 remote.html）。
const PETS = [["diandian", "电电"], ["doudou", "豆豆"], ["mimi", "咪咪"], ["bobo", "波波"], ["kaka", "卡卡"], ["dengdeng", "灯灯"],
              ["anan", "按按"], ["tietie", "铁铁"], ["piaopiao", "飘飘"], ["jiujiu", "啾啾"], ["cici", "刺刺"]];
const SLEEP_STEPS = [0, 15, 30, 60, 90];
const PC = "pc";
const REMOTE_PC = "remote_pc";
const REMOTE_PREFIX = "peer:";
const CLIENT_ID = (() => {
  if (document.documentElement.classList.contains("rootv-macos-app")) return "pc";
  let id = lsGet("rootv.clientId", "");
  if (!id) {
    id = "c_" + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
    lsSet("rootv.clientId", id);
  }
  return id;
})();
let me = null;            // {name, role, kind}
let data = null;          // /api/state（电脑选的那台）
let route = "home";
let chosen = "";          // 遥控面板和屏幕看的那台；空 = 跟着服务器的「自动」
let remoteTarget = "";    // 遥控面板选中的目标："remote_pc" 或设备 id；空 = 自动
let targetSessions = null, targetSessionsAt = 0;
let group = "";
let pending = null;       // 换台、跳转后到设备真的过去之前
let adjusting = false;
let fetchedAt = 0;
let dragging = false;
let dialBusy = "";
let listenPending = null;
let homeData = null, homeAt = 0, coverTries = 0;
let targetsData = null, targetsAt = 0;
let targetPref = "";      // 「播放到」记住的地方：设备 id、"pc"；空 = 服务器的自动
let remember = true;
let heroIndex = 0;
let miniWho = "tv";       // 正在播放栏跟着谁：最近一次在哪儿开始播的（"tv" / "pc"）
let sleepSet = {};        // 每台设备最近一次在这里设的定时（分钟），给「定时关」按钮标选中

const isGuest = () => !!me && me.role === "guest";
const isAdmin = () => !!me && me.role === "admin";
const isM = () => $("app").classList.contains("m");

// ======================================================================= 登录（和原来一样）

let ticketRun = 0;
async function boot() {
  let status;
  try { status = await call("GET", "api/login/status"); }
  catch (error) { setTimeout(boot, 3000); return; }
  if (!status.signed_in) { showLogin(); return; }
  me = status.me;
  EDITION = status.edition || "full";
  showApp();
  recoveryNotice(status.notice);
}

// 别的手机通过设备上的「恢复登录」登进了这个账号：提示一次（按 id 记在这个浏览器里），登录列表里可以退出它。
function recoveryNotice(notice) {
  if (!notice) return;
  if (lsGet("tvRecoveryNotice", "") === notice.id) return;
  lsSet("tvRecoveryNotice", notice.id);
  toast(notice.text + "（" + notice.browser + "，" + when(notice.at) + "）。不是你的话，在「设置」里退出它", true, 9000);
}

function showLogin() {
  if (watching) stopWatch();
  stopLanAuth();
  closeSheets();
  me = null;
  data = null;
  homeData = null;
  channelsSig = seriesSig = subsSig = historySig = "";
  targetsData = null;
  bili = null;          // 换了人登录电脑版：B 站账号重新读（bililogin.py）
  biliCancel();
  $("app").hidden = true;
  $("login").hidden = false;
  $("loginBrand").innerHTML = brandIconHTML(44, false) + wordmarkSVG(26) + `<span style="font:600 15px var(--sans);color:rgba(235,235,245,.6)">${esc(BRAND_ZH)} · 电脑版</span>`;
  document.title = "登录 · " + BRAND_ZH;
  newTicket(0);
}

function signedOut() {
  if (!$("login").hidden) return;
  toast("登录已失效，请重新扫码", true);
  showLogin();
}

// 二维码 2 分钟过期；页面开着时自动换新的，最多换 5 次（约 10 分钟），之后点一下再换。
async function newTicket(round) {
  const run = ++ticketRun;
  const over = $("qrOver");
  over.hidden = false;
  over.replaceChildren(el("span", "", "正在生成二维码…"));
  let answer;
  try {
    const response = await fetch("api/login/ticket", { method: "POST", credentials: "same-origin" });
    answer = await response.json();
  } catch (error) { answer = { ok: false, error: "网络不通，过一会儿再试" }; }
  if (run !== ticketRun) return;
  if (!answer.ok) { expired(answer.error); return; }
  const old = $("qr").querySelector("svg");
  if (old) old.remove();
  $("qr").insertAdjacentHTML("afterbegin", answer.svg);   // 服务器画的二维码，只有数字和固定颜色
  over.hidden = true;
  $("code").textContent = answer.code;
  const deadline = Date.now() + answer.ttl * 1000;
  const state = $("loginState");
  const countdown = setInterval(() => {
    if (run !== ticketRun) { clearInterval(countdown); return; }
    const left = Math.round((deadline - Date.now()) / 1000);
    if (state.dataset.fixed) return;
    state.className = "meta2";
    state.textContent = left > 0 ? "等待手机确认 · " + clock(left) + " 后过期" : "过期了";
  }, 1000);
  state.dataset.fixed = "";
  state.className = "meta2";
  state.textContent = "等待手机确认 · " + clock(answer.ttl) + " 后过期";
  while (run === ticketRun) {
    let result;
    const began = Date.now();
    try {
      const response = await fetch("api/login/poll", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ poll: answer.poll }) });
      result = await response.json();
    } catch (error) { result = { state: "pending" }; await sleep(3000); }
    if (run !== ticketRun) return;
    if (result.state === "ok") {
      clearInterval(countdown);
      state.className = "meta2 ok";
      state.dataset.fixed = "1";
      state.textContent = "手机已确认，正在登录…";
      ticketRun++;
      boot();
      return;
    }
    if (result.state === "denied") { clearInterval(countdown); expired("手机上点了取消"); return; }
    if (result.state === "expired") {
      clearInterval(countdown);
      if (round < 5 && !document.hidden) { newTicket(round + 1); return; }
      expired("二维码过期了");
      return;
    }
    if (Date.now() - began < 1500) await sleep(2000);   // 服务器忙时会立刻回答「还在等」
  }
}

function expired(text) {
  const over = $("qrOver");
  over.hidden = false;
  over.replaceChildren(el("span", "", text), button("刷新二维码", "go", () => newTicket(0)));
  $("code").textContent = "··· ···";
  $("loginState").textContent = "";
}

async function logout() {
  try { await call("POST", "api/logout"); } catch (error) { /* 反正要回到登录页 */ }
  showLogin();
}
$("logout2").onclick = logout;

// ======================================================================= 外框：路由、顶栏、底栏

const TITLES = { home: "首页", live: "直播", movies: "电影", series: "剧集", anime: "动画", videos: "视频", bili: "B 站", yt: "YouTube", qq: "腾讯视频", youku: "优酷", iqiyi: "爱奇艺", mgtv: "芒果 TV", up: "UP 主", web: "网址片源", lib: "私人片库", search: "搜索",
                 devices: "设备与遥控", settings: "设置", remote: "遥控", me: "我的", admin: "管理" };
const GUEST_ROUTES = ["home", "live", "search", "settings", "remote", "me"];
// 顶栏按内容频道划分：首页 / 直播 / 电影 / 剧集 / 动画 / 视频 / 片库；B 站 / YouTube / UP 主归在「视频」里，网站片源归在「片库」里。
const TOPT = [["home", "首页"], ["live", "直播"], ["movies", "电影"], ["series", "剧集"], ["anime", "动画"], ["videos", "视频"], ["lib", "片库"]];
const TABS = [["home", "首页", "home"], ["live", "直播", "live"], ["lib", "片库", "lib"], ["remote", "遥控", "remote"], ["me", "我的", "set"]];
// ---- 精简版导航的纯函数（tests/console_lite_test.mjs 单独取出来测）
// 精简版（/api/login/status 的 edition，server/edition.py）不显示的页和分区；管理里的「频道表」换成「频道」（频道包）。
const LITE_HIDE = Object.freeze({
  top: ["series", "lib", "yt", "web", "movies", "anime"], tabs: ["lib"], settings: ["youtube", "web", "history"], admin: ["users", "audit"],
  routes: ["series", "lib", "yt", "web", "movies", "anime"],
  // 关掉的功能，页面上也不提：pc 在电脑上看（服务端也不列「这台电脑」、/api/state 没有 watch），cast 直播页的
  // 「我的投屏」组，youtube 设置 → YouTube 的接口和搜索的「B 站 / YouTube」切换，invites 设置里的「家人和邀请」，
  // phoneLink「让手机登录」（/api/phone-link），pets 遥控里的宠物（/api/pet），guests 访客码和说访客的话，
  // localsearch 搜索框上面的自家结果（/api/search/local）。
  off: ["pc", "cast", "youtube", "invites", "phoneLink", "pets", "guests", "localsearch"],
});
// 精简版换掉的说法（没有 YouTube、没有多用户和节目单）；没列的照完整版。
const LITE_TEXT = Object.freeze({
  adminSub: "设备、频道",
  creatorKinds: "B 站 UP 主",
  creatorLink: "B 站 UP 主主页，或他们的任意视频链接",
  fwWhere: "（「设置 → B 站账号」）",
  fwEmpty: "在 B 站关注的 UP 主会自动列在这里，不用一个个添加。",
  noTvHint: "绑定以后，点任何节目都能播到它上面；订阅现在就可以先加。",
  upCard: "B 站的 UP 主，每个都变成一个台，新视频自动排上。",
  accountSub: "手机和电脑",
  sessionsSub: "手机和电脑",
  logoutHint: "退出其他登录后，别的手机和电脑要重新扫码。",
});
function liteOff(feature, edition) {
  return edition === "lite" && LITE_HIDE.off.includes(feature);
}
function liteText(key, full, edition) {
  return edition === "lite" && Object.prototype.hasOwnProperty.call(LITE_TEXT, key) ? LITE_TEXT[key] : full;
}
// 直播页的分组：精简版去掉投屏台（只有它的「我的投屏」组跟着没了）；没去掉什么的组原样给。
function liteGroups(groups, edition) {
  if (!liteOff("cast", edition)) return groups;
  const out = [];
  for (const g of groups) {
    const channels = g.channels.filter((c) => c.id !== "cast");
    if (channels.length) out.push(channels.length === g.channels.length ? g : Object.assign({}, g, { channels }));
  }
  return out;
}
function liteNav(list, edition, kind) {
  if (edition !== "lite") return list;
  const hide = LITE_HIDE[kind] || [];
  const out = list.filter(([id]) => !hide.includes(id));
  return kind === "admin" ? out.map((item) => (item[0] === "channels" ? ["pack", "频道", item[2]] : item)) : out;
}
function liteRoute(name, edition) {
  return edition === "lite" && LITE_HIDE.routes.includes(name) ? "home" : name;
}
// ---- 精简版导航的纯函数到此
let EDITION = "full";
// 页面上写死的几处（data-lite-off / data-lite-text / data-lite-ph）：精简版藏起来、换成不提 YouTube 和多用户的说法。
function applyLite() {
  for (const n of qsa("[data-lite-off]")) if (liteOff(n.dataset.liteOff, EDITION)) n.hidden = true;
  for (const n of qsa("[data-lite-text]")) n.textContent = liteText(n.dataset.liteText, n.textContent, EDITION);
  for (const n of qsa("[data-lite-ph]")) n.placeholder = liteText(n.dataset.litePh, n.placeholder, EDITION);
}

function showApp() {
  ticketRun++;
  $("login").hidden = true;
  $("app").hidden = false;
  for (const b of qsa(".noguest")) b.hidden = isGuest();
  $("adminList").hidden = !isAdmin();            // 「管理」（console-admin.js）：服务端也只给管理员
  applyLite();
  if (liteOff("youtube", EDITION) && (searchSrc === "yt" || searchSrc === "all")) {   // 精简版只搜 B 站（切换按钮也藏了）
    searchSrc = "bili";
    renderSearchSource();
    bsSay(BS_HELLO);
  }
  chosen = lsGet("console.device", "");
  remoteTarget = lsGet("console.remoteTarget", "");
  targetPref = lsGet("rootv.target:" + me.name, "");
  if (new URLSearchParams(location.search).get("home") === "1" && !isPcReceiver() && targetPref === PC) {
    targetPref = "";
    lsSet("rootv.target:" + me.name, "");
  }
  remember = lsGet("rootv.remember", "1") !== "0";
  $("rememberSw").setAttribute("aria-checked", String(remember));
  $("aboutIcon").innerHTML = brandIconHTML(30, false);
  applyLayout(true);
  {
    const qs = new URLSearchParams(location.search);
    const standalone = (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || window.navigator.standalone === true;
    $("homeHint").hidden = !(qs.get("home") === "1" && isM() && !standalone && lsGet("rootv.homeHintDone", "") !== "1");
  }
  if (!location.hash || location.hash === "#") {
    const saved = lsGet("rootv.route", "home");
    history.replaceState(null, "", "#/" + (TITLES[saved] ? saved : "home"));
  }
  showRoute();
  refresh();
  loadHome(true);
  loadTargets();
  schedule(5000);
  startLanAuth();
  scheduleNotifyPoll();
}

let shownPath = "";
let videoPlat = lsGet("rootv.videoPlat", "bili");
let libBackRoute = "";
const ROUTE_ORDER = ["home", "live", "movies", "series", "anime", "videos", "bili", "yt", "qq", "youku", "iqiyi", "mgtv", "up", "lib", "web", "search", "devices", "admin", "settings"];
const VIDEO_ROUTES = new Set(["bili", "yt", "qq", "youku", "iqiyi", "mgtv", "up"]);
const CN_SITES = ["qq", "youku", "iqiyi", "mgtv"];
const isCNSite = (s) => CN_SITES.includes(s);
let lastTabInd = null;
function routeParts() {
  const h = decodeURIComponent(location.hash.slice(1)) || "/home";
  return h.split("?")[0].split("/").filter(Boolean);
}
function parseRoute() { return routeParts()[0] || "home"; }
function renderVideoPlatBar(active) {
  const bar = $("videoPlatBar");
  if (!bar) return;
  const show = VIDEO_ROUTES.has(active) && !isGuest();
  bar.hidden = !show;
  if (!show) return;
  const tabs = [["bili", "B 站推荐"], ["yt", "YouTube 推荐"], ["qq", "腾讯视频"], ["youku", "优酷"], ["iqiyi", "爱奇艺"], ["mgtv", "芒果 TV"], ["up", "UP 主与关注"]]
    .filter(([id]) => {
      if (isCNSite(id) && !feedsOn()) return false;
      return fpTab(id) && liteRoute(id, EDITION) === id;
    });
  const sig = tabs.map(([id]) => id).join(",");
  if (bar._tabsSig === sig && bar.childElementCount === tabs.length) {
    for (let i = 0; i < tabs.length; i++) {
      const a = bar.children[i];
      if (tabs[i][0] === active) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
    return;
  }
  bar._tabsSig = sig;
  bar.innerHTML = tabs.map(([id, t]) => `<a href="#/${id}"${id === active ? ' aria-current="page"' : ""}>${t}</a>`).join("");
}

function showRoute() {
  if (!me) return;
  let name = parseRoute();
  if (!TITLES[name]) name = "home";
  name = liteRoute(name, EDITION);
  if (name === "web") {
    history.replaceState(null, "", "#/lib/web");
    lastHash = location.hash;
    name = "lib";
  }
  if (name === "videos") {
    const pick = [videoPlat, "bili", "up", "yt"].find((id) => id && fpTab(id) && liteRoute(id, EDITION) === id) || "up";
    history.replaceState(null, "", "#/" + pick);
    lastHash = location.hash;
    name = pick;
  }
  if (isGuest() && !GUEST_ROUTES.includes(name)) name = "home";
  if (name === "admin" && !isAdmin()) name = "home";
  // 进不去的地址（访客、不是管理员打开 #/admin）：地址栏也改成真正显示的那一页。
  if (name !== parseRoute() && !(parseRoute() === "lib" && name === "lib")) { history.replaceState(null, "", "#/" + name); lastHash = location.hash; }
  const was = route, wasPath = shownPath;
  shownPath = routeParts().join("/");
  route = name;
  if (VIDEO_ROUTES.has(name)) { videoPlat = name; lsSet("rootv.videoPlat", name); }
  if (name !== "lib" && was === "lib") libBackRoute = "";
  lsSet("rootv.route", name === "remote" || name === "me" ? "home" : name);
  for (const p of qsa(".page")) {
    const on = p.dataset.route === name;
    p.classList.toggle("on", on);
    if (!on) p.classList.remove("enter-r", "enter-l", "enter-u");
  }
  if (was && was !== name && !VIDEO_ROUTES.has(name)) {
    const prevIdx = ROUTE_ORDER.indexOf(was), nextIdx = ROUTE_ORDER.indexOf(name);
    const enterCls = (prevIdx >= 0 && nextIdx >= 0 && prevIdx < 10 && nextIdx < 10)
      ? (nextIdx > prevIdx ? "enter-r" : "enter-l") : "enter-u";
    const activePg = qs(`.page[data-route="${name}"]`);
    if (activePg) {
      activePg.classList.remove("enter-r", "enter-l", "enter-u");
      void activePg.offsetWidth;
      activePg.classList.add(enterCls);
    }
  }
  $("app").classList.toggle("onremote", name === "remote");
  placeRemote();
  renderTop();
  renderTabs();
  renderVideoPlatBar(name);
  $("view").classList.toggle("bleed", name === "home" && !!(homeData && homeData.hero && homeData.hero.length));
  document.title = TITLES[name] + " · " + BRAND_ZH;
  // 列表 → 资料页（同一页、地址不同）：记下列表滚到哪儿，资料页从顶上看；回到列表时回到原处（showDetailRoute）。
  const from = detailRoute(wasPath), to = detailRoute(shownPath);
  if (was === name && wasPath !== shownPath) {
    if (!from && to) listScroll[name] = $("main").scrollTop;
    if (to) $("main").scrollTop = 0;
  }
  if (was !== name) $("main").scrollTop = 0;
  if (name === "series" || name === "up") showDetailRoute(name, was === name && from && !to ? from : null);
  else dt.kind = "";
  updateTop();
  if (name === "home") { renderHome(); loadHome(); loadUpdate(); }
  if (name !== "home" && !$("updBar").hidden) $("updBar").hidden = true;
  if (name === "live" && was !== name) loadEpg();
  if (name === "devices") loadDevices();
  if (name === "settings") { if (!isGuest()) loadFeeds(true);
    if (!isGuest()) loadSessions(); if (was !== name) ytBrowsers = null; loadYouTube(); loadBili(); renderAbout(); loadUpdate(true); settingsNav(); }
  if (typeof adminRoute === "function") adminRoute(name === "admin" ? routeParts()[1] || "" : null);
  else if (name === "admin") openAdmin();
  if (name !== "settings") biliCancel();
  if (name === "me") renderMe();
  if (name === "lib") libNav();
  if (name === "movies") { renderMovies(); loadLib(false); loadWebLib(false); }
  if (name === "anime") { renderAnime(); loadLib(false); loadSeriesWall(); loadWebLib(false); }
  if (name === "bili" || name === "yt") fpOpen(name);
  if (isCNSite(name)) openCNPlat(name);
  if (name === "settings" && isAdmin() && webOn()) webSettingsLoad();
  if (name === "up") { renderUpLatest(); renderFollows(); loadFollows(); }
  if (name === "home") { loadFeeds(); loadWebLib(false); }
  if (name === "up" || name === "series") loadHome();
  if (name === "series") { renderSeriesGrid(); loadSeriesWall(); loadLib(false); loadWebLib(false); }
  if (data) render();
}
// 「管理」的脚本（console-admin.js，约 100 KB）只有管理员打开「管理」时才取：别人的首屏不用下载它。地址带内容散列，
// 写在 console.js 那个 <script> 的 data-admin 上（console.py 填）。普通脚本（不是 module）：和以前一样共用这里的全局名字。
const ADMIN_JS = (document.currentScript && document.currentScript.dataset.admin) || "console-admin.js";
let adminLoading = null;
function loadAdmin() {
  if (!adminLoading) {
    adminLoading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = ADMIN_JS;
      script.onload = resolve;
      script.onerror = () => { script.remove(); adminLoading = null; reject(new Error("管理页的脚本没取到")); };
      document.body.appendChild(script);
    });
  }
  return adminLoading;
}
function openAdmin() {
  const box = $("admBody");
  if (box && !box.childElementCount) box.innerHTML = `<p class="aload">正在读取…</p>`;
  loadAdmin().then(() => { if (route === "admin") adminRoute(routeParts()[1] || ""); },
    (error) => { if (route === "admin" && box) box.innerHTML = `<p class="aload">${esc(error.message)}，刷新一下再试</p>`; });
}
// 「管理 → 频道表」有没保存的修改时，离开前先问（console-admin.js 的 adminCanLeave；不离开就把地址改回去）。
let lastHash = location.hash;
addEventListener("hashchange", () => {
  if (typeof adminCanLeave === "function" && !adminCanLeave(location.hash)) { history.replaceState(null, "", lastHash); return; }
  lastHash = location.hash;
  closeTopMore();
  closeSheets(true);
  closeGuidePop(false);
  pcShrinkForNav();
  showRoute();
});

function tabOf(name) {
  if (VIDEO_ROUTES.has(name) || name === "videos") return "videos";
  if (name === "web") return "lib";
  return name;
}
function ensureTopMoreMenu() {
  let m = $("topMoreMenu");
  if (!m) {
    m = el("div", "tmore-menu");
    m.id = "topMoreMenu";
    m.setAttribute("role", "menu");
    m.hidden = true;
    $("app").appendChild(m);
  }
  return m;
}
function closeTopMore() {
  const btn = $("topMoreBtn"), m = $("topMoreMenu");
  if (btn) btn.setAttribute("aria-expanded", "false");
  if (m) m.hidden = true;
}
function toggleTopMore() {
  const btn = $("topMoreBtn"), m = ensureTopMoreMenu();
  if (!btn || btn.hidden || !m.childElementCount) return;
  if (!m.hidden) { closeTopMore(); return; }
  const r = btn.getBoundingClientRect();
  m.style.top = Math.round(r.bottom + 8) + "px";
  m.style.right = Math.max(12, Math.round(innerWidth - Math.min(innerWidth - 12, r.right))) + "px";
  m.style.left = "auto";
  m.hidden = false;
  btn.setAttribute("aria-expanded", "true");
}
function syncTabInd(animate) {
  const nav = qs("#top .ttabs"), ind = qs("#top .ttabs .tind");
  if (!nav || !ind) return;
  const cur = qs("#top .ttabs a[aria-current=page]:not([hidden]), #top .ttabs button[aria-current=page]:not([hidden])");
  if (!cur || cur.offsetWidth <= 0) {
    nav.classList.remove("has-ind");
    ind.style.opacity = "0";
    lastTabInd = null;
    return;
  }
  nav.classList.add("has-ind");
  const next = { left: cur.offsetLeft, width: cur.offsetWidth };
  if (animate && lastTabInd && (lastTabInd.left !== next.left || lastTabInd.width !== next.width)) {
    ind.style.transition = "none";
    ind.style.transform = `translateX(${lastTabInd.left}px)`;
    ind.style.width = `${lastTabInd.width}px`;
    ind.style.opacity = "1";
    void ind.offsetWidth;
    ind.style.transition = "";
  }
  ind.style.transform = `translateX(${next.left}px)`;
  ind.style.width = `${next.width}px`;
  ind.style.opacity = "1";
  lastTabInd = next;
}
function layoutTopTabs(animate) {
  closeTopMore();
  const top = $("top"), nav = qs("#top .ttabs"), moreBtn = $("topMoreBtn");
  const menu = ensureTopMoreMenu();
  if (!top || !nav || !moreBtn || isM()) { if (menu) menu.hidden = true; return; }
  const links = qsa("a", nav);
  for (const a of links) a.hidden = false;
  moreBtn.hidden = false;
  moreBtn.removeAttribute("aria-current");
  moreBtn.querySelector("span").textContent = "更多";
  menu.hidden = true;
  const tvBtn = el("button", "tmore-item");
  tvBtn.type = "button";
  tvBtn.setAttribute("role", "menuitem");
  tvBtn.dataset.tvToggle = "1";
  tvBtn.innerHTML = `<span>${ic("tv", 15)}${isTvMode() ? "退出客厅 TV 模式" : "客厅 TV 模式"}</span><small>⇧T</small>`;
  menu.replaceChildren(tvBtn);
  syncTabInd(animate);
}
function renderTop() {
  const prevCur = qs("#top .ttabs a[aria-current=page]:not([hidden]), #top .ttabs button[aria-current=page]:not([hidden])");
  if (prevCur && prevCur.offsetWidth > 0) lastTabInd = { left: prevCur.offsetLeft, width: prevCur.offsetWidth };
  const cur = tabOf(route);
  const cr = (id) => (cur === id ? 'aria-current="page"' : "");
  const tabs = liteNav(TOPT, EDITION, "top").filter(([id]) => (!isGuest() || GUEST_ROUTES.includes(id)) && fpTab(id) && (id === "home" || id === "lib" || !homeLayout.hiddenChannels.includes(id)));
  const initial = me ? [...me.name][0] || "?" : "?";
  const role = me ? (me.role === "admin" ? "管理员" : me.role === "guest" ? "访客 · 只能遥控一台" : "家人") : "";
  $("top").innerHTML = `<div class="tl"><a class="wml" href="#/home" aria-label="${BRAND} ${BRAND_ZH} 首页">${brandIconHTML(36, false)}${wordmarkSVG(24, false)}</a></div>
    <nav class="ttabs" aria-label="主导航"><i class="tind" aria-hidden="true"></i>${tabs.map(([id, t, i]) => `<a href="#/${id}" ${cr(id)}>${i ? ic(i, 17) : ""}${t}</a>`).join("")}<button type="button" class="tmore" id="topMoreBtn" aria-haspopup="menu" aria-expanded="false" hidden><span>更多</span>${ic("down", 14)}</button></nav>
    <div class="tr">${!isGuest() && !liteOff("phoneLink", EDITION) ? `<button type="button" class="topqr" id="topPhoneQr" title="手机扫码当遥控器" aria-label="手机遥控">${ic("remote", 17)}<span>手机遥控</span></button>` : ""}${chipHTML()}<div class="tbtns"><button type="button" class="iconbtn" id="topRefresh" aria-label="刷新当前页面" title="刷新当前页面">${ic("refresh", 19)}</button><a class="iconbtn" id="topSearch" href="#/search" aria-label="搜索" title="搜索（按 / 键）" ${cr("search")}>${ic("search", 20)}</a>${isGuest() ? "" : `<a class="iconbtn" href="#/devices" aria-label="设备与遥控" title="设备与遥控" ${cr("devices")}>${ic("tv", 20)}</a>`}${isAdmin() ? `<a class="iconbtn" href="#/admin" aria-label="管理" title="管理：用户、设备、频道表" ${cr("admin")}>${ic("sliders", 20)}</a>` : ""}<a class="iconbtn${ytAlert() ? " alert" : ""}" href="#/settings" aria-label="${ytAlert() ? "设置（YouTube 要求重新登录）" : "设置"}" title="${ytAlert() ? "设置：YouTube 要求重新登录" : "设置"}" ${cr("settings")}>${ic("set", 20)}</a></div><a class="me" href="#/settings" title="${esc((me ? me.name : "") + " · " + role)}" aria-label="当前用户：${esc(me ? me.name : "")}，${role}">${esc(initial)}</a></div>
    <span class="ntitle" aria-hidden="true">${esc(TITLES[route])}</span>`;
  $("top").classList.toggle("home", route === "home");
  layoutTopTabs(true);
  const topQr = $("topPhoneQr");
  if (topQr) topQr.onclick = phoneLink;
  const topRefresh = $("topRefresh");
  if (topRefresh) topRefresh.onclick = () => triggerTopRefresh(topRefresh);
  const moreBtn = $("topMoreBtn");
  if (moreBtn) moreBtn.onclick = toggleTopMore;
  // 点放大镜和按 / 一样：进搜索页、光标放进搜索框，可以直接打字。
  $("topSearch").onclick = () => {
    const focus = () => setTimeout(() => $("bsQuery").focus(), 60);
    if (route === "search") focus(); else addEventListener("hashchange", focus, { once: true });
  };
}
document.addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  if (target.closest('#top a[href^="#/"], #topMoreMenu a[href^="#/"], #tabs a[href^="#/"], #topSearch, #topBrand, [data-route-go]')) {
    pcShrinkForNav();
  }
}, true);
function renderTabs() {
  const cur = ["movies", "series", "anime", "videos", "up", "bili", "yt", "web", "devices", "settings", "admin"].includes(route) ? "me" : route;
  $("tabs").innerHTML = liteNav(TABS, EDITION, "tabs")
    .filter(([id]) => !isGuest() || GUEST_ROUTES.includes(id))
    .map(([id, t, i]) => `<a href="#/${id}" ${id === cur ? 'aria-current="page"' : ""}>${ic(i, 24)}${t}</a>`).join("");
}
// 滚动时：顶栏从透明变成毛玻璃；手机上大标题滚走后，导航栏中间出现小标题。
let scrollingUntil = 0, topScrollRaf = 0, nearScrollRaf = 0;
function updateTop() {
  topScrollRaf = 0;
  const st = $("main").scrollTop, solid = st > 8;
  const hero = route === "home" && $("view").classList.contains("bleed");
  $("top").classList.toggle("solid", solid);
  $("top").classList.toggle("dk", hero && !solid);
  $("top").classList.toggle("tt", st > 44);
}
$("main").addEventListener("scroll", () => {
  scrollingUntil = performance.now() + 140;
  if (!topScrollRaf) topScrollRaf = requestAnimationFrame(updateTop);
}, { passive: true });

function applyLayout(force) {
  const m = innerWidth < 700, was = isM();
  $("app").classList.toggle("m", m);
  $("app").classList.toggle("d", !m);
  if (force || was !== m) { if (me) { renderTop(); renderTabs(); placeRemote(); } }
}
addEventListener("resize", () => { applyLayout(false); layoutTopTabs(false); });

function renderMe() {
  const rows = [["movies", "电影", "series"], ["series", "剧集", "series"], ["anime", "动画", "star"],
                ["bili", "B 站推荐", "up"], ["yt", "YouTube 推荐", "play"], ["qq", "腾讯视频", "play"], ["youku", "优酷", "play"], ["iqiyi", "爱奇艺", "play"], ["mgtv", "芒果 TV", "play"], ["up", "UP 主与关注", "up"],
                ["lib", "私人片库", "lib"], ["lib/favs", "我的收藏", "star"], ["live", "直播和分组", "live"],
                ["devices", "设备", "tv"], ["settings", "设置", "set"], ["admin", "管理", "sliders"]]
    .filter(([id]) => {
      const base = id.split("/")[0];
      return (!isGuest() || GUEST_ROUTES.includes(base)) && (base !== "admin" || isAdmin()) && fpTab(base)
        && liteRoute(base, EDITION) === base;
    });   // 精简版：剧集、片库不显示
  $("meList").innerHTML = rows.map(([id, t, i]) => `<a class="li" href="#/${id === "settings" && ytAlert() ? "settings/youtube" : id}"><span class="ico">${ic(i, 18)}</span><span class="tx">${t}</span>${id === "settings" && ytAlert() ? '<i class="adot" title="YouTube 要求重新登录"></i>' : ""}<em>›</em></a>`).join("")
    + (isGuest() ? "" : `<a class="li" href="/tv/?classic=1"><span class="ico">${ic("remote", 18)}</span><span class="tx">精简遥控版<small>只保留遥控器和直播台的轻量界面</small></span><em>›</em></a>`)
    + `<div class="li"><span class="me">${esc(me ? [...me.name][0] : "?")}</span><span class="tx">${esc(me ? me.name : "")}<small>${me && me.role === "admin" ? "管理员" : isGuest() ? "访客" : "家人"}</small></span></div>`;
}
// ---- 电脑客户端的更新（管理员；核心查和下，托盘装，server/relay/updates.py）----
// 首页顶上一条「新版本已就绪」，设置 → 通用 → 关于里有现在的版本、检查更新、更新并重启。
// ---- 「更新」的纯函数（tests/console_update_test.mjs 单独取出来测）
function updLine(u) {
  if (!u || !u.on) return "";
  if (u.state === "ready") return "新版本 " + u.version + " 已就绪";
  if (u.state === "downloading") return "正在下载新版本 " + u.version + (u.total ? "（" + Math.round(100 * (u.done || 0) / u.total) + "%）" : "");
  if (u.state === "checking") return "正在检查更新…";
  if (u.state === "failed") return "检查更新没成功" + (u.error ? "：" + u.error : "");
  return "已经是最新版本" + (u.current ? "（" + u.current + "）" : "");
}
// ---- 「更新」的纯函数到此
let upd = null, updNotes = false, updAt = 0, updHidden = false;
async function loadUpdate(force) {
  if (!isAdmin() || isGuest() || (!force && Date.now() - updAt < 60000)) return;
  updAt = Date.now();
  try { upd = await call("GET", "api/update"); } catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  renderUpdate();
}
function renderUpdate() {
  const u = upd && upd.on ? upd : null;
  const bar = $("updBar"), row = $("updRow");
  bar.hidden = !(u && u.state === "ready") || updHidden || route !== "home";
  if (!bar.hidden) {
    bar.innerHTML = `<span class="ico">${ic("info", 20)}</span><div><b>${esc(updLine(u))}</b><p>${esc(u.result || "点「更新并重启」，小鼠电视会自动换成新版本并重新打开，大约半分钟")}</p>${updNotes && u.notes ? `<pre class="updnotes">${esc(u.notes)}</pre>` : ""}</div>
      <button class="btn sm" data-upd="notes">${updNotes ? "收起" : "看看改了什么"}</button><button class="btn pri sm" data-upd="install">更新并重启</button><button class="x" data-upd="hide" aria-label="先不更新，关掉这条提示">×</button>`;
  }
  row.hidden = !u;
  if (u) {
    $("updText").innerHTML = `${esc(updLine(u))}<small>${esc(u.result || (u.checked ? "上次检查：" + when(u.checked) : "每天自动检查一次"))}</small>`;
    $("updActs").innerHTML = u.state === "ready" ? `<button class="btn pri sm" data-upd="install">更新并重启</button>`
      : `<button class="btn sm" data-upd="check"${u.state === "checking" || u.state === "downloading" ? " disabled" : ""}>检查更新</button>`;
  }
}
async function updInstall(force) {
  let answer;
  try { answer = await call("POST", "api/update/install", force ? { force: true } : {}); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (!answer.ok && answer.busy) {
    if (confirm(answer.error + "。现在更新吗？")) updInstall(true);
    return;
  }
  if (!answer.ok) { toast(answer.error || "更新没开始", true); return; }
  toast("正在更新到 " + answer.version + "：小鼠电视会重启，大约半分钟后自动连回来", false, 60000);
}
for (const box of ["updBar", "updRow"]) $(box).addEventListener("click", (event) => {
  const t = event.target.closest("[data-upd]");
  if (!t) return;
  if (t.dataset.upd === "notes") { updNotes = !updNotes; renderUpdate(); }
  else if (t.dataset.upd === "hide") { updHidden = true; renderUpdate(); }
  else if (t.dataset.upd === "install") busy(t, () => updInstall(false));
  else if (t.dataset.upd === "check") busy(t, async () => {
    await call("POST", "api/update/check", {});
    toast("正在检查更新…");
    upd = Object.assign({}, upd, { state: "checking" }); renderUpdate();
    setTimeout(() => loadUpdate(true), 5000);
  });
});

function renderAbout() {
  $("aboutText").innerHTML = `${esc(BRAND_ZH)} 电脑版<small>${esc(BRAND)} · ${data && data.watch ? "这台电脑就是家里的电视服务器" : "在浏览器里管理和遥控你的小电视"}</small>`;
}

// 设置分成几个标签（#/settings/<标签>），一次只显示一个。B 站、YouTube 那两个标签跟着各自的块走：
// biliBlock、ytBlock、ytLocal 的 hidden 由 loadBili、renderYouTube 等管，这里只看结果（下面的 MutationObserver）。
// 地址里的标签还没出现（比如刚打开、B 站状态还没读到）时先显示「通用」，不改地址，读到了就换过去。
const SET_TABS = [["general", "通用", "set"], ["account", "账号与登录", "up"], ["bili", "B 站", "tv"],
                  ["youtube", "YouTube", "play"], ["web", "其他网站", "play"], ["history", "放过的", "hist"]];
let setTab = "", setNavHTML = "";
function setTabOn(id) {
  if (id === "bili") return !$("biliBlock").hidden;
  if (id === "youtube") return !$("ytBlock").hidden || !$("ytLocal").hidden;
  if (id === "history") return !isGuest();
  if (id === "web") return isAdmin() && webOn();
  return true;
}
function settingsNav() {
  if (!me) return;
  const want = route === "settings" ? routeParts()[1] || "" : "";
  const tabs = liteNav(SET_TABS, EDITION, "settings").filter(([id]) => setTabOn(id));
  const cur = tabs.some(([id]) => id === want) ? want : "general";
  const html = tabs.map(([id, t, i]) => `<a href="#/settings/${id}" data-k="set-${id}"${id === cur ? ' aria-current="page"' : ""}>${ic(i, 16)}${t}${id === "youtube" && ytAlert() ? '<i class="adot" aria-label="要处理"></i>' : ""}</a>`).join("");
  if (html !== setNavHTML) {
    const k = focusKey();      // 用键盘在标签上按回车：重画后焦点还在那个标签上
    $("setNav").innerHTML = setNavHTML = html;
    restoreFocus(k);
  }
  for (const pane of qsa("#app .spane")) pane.hidden = pane.dataset.pane !== cur;
  if (cur !== setTab && route === "settings") $("main").scrollTop = 0;
  setTab = cur;
}
new MutationObserver(() => settingsNav()).observe($("biliBlock"), { attributes: true, attributeFilter: ["hidden"] });
for (const id of ["ytBlock", "ytLocal"]) new MutationObserver(() => settingsNav()).observe($(id), { attributes: true, attributeFilter: ["hidden"] });

// ======================================================================= 数据

async function refresh() {
  if ($("app").hidden) return;
  const id = chosen, webWas = webOn();
  try {
    data = await call("GET", "api/state" + (id ? "?device=" + encodeURIComponent(id) : ""));
  } catch (error) {
    if (!(error instanceof SignedOut)) return;
    if (id) { chosen = ""; return refresh(); }   // 选的设备没了（解绑、换了主人）
    signedOut();
    return;
  }
  fetchedAt = Date.now();
  settlePending();
  claimField();
  render();
  loadEpg();
  // 顶栏的「网站」、设置里的「其他网站」跟着服务器说的有没有（本机 YouTube 模式）出现、消失。
  if (webOn() !== webWas) { renderTop(); settingsNav(); }
}

let timer = 0, ticks = 0;
function schedule(delay) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (!document.hidden) {
      await refresh();
      ticks++;
      if (ticks % 3 === 0) loadTargets();
      if (route === "home" && (ticks % 6 === 0 || homeDue())) loadHome(true);
      if (route === "home" && ticks % 12 === 0) loadFeeds();
      if (ticks % 24 === 0 || (upd && (upd.state === "checking" || upd.state === "downloading") && ticks % 2 === 0)) loadUpdate(true);
    }
    const pcRemoteFast = route === "remote" && remotePcSelected() && remotePcInfo()?.online && remotePcInfo()?.state?.playing;
    schedule(pending || listenPending ? 1000 : pcRemoteFast ? 2000 : 5000);
  }, delay);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("app").hidden) { refresh(); loadTargets(); pcRemotePush(true); } });

// 首页「直播 · 正在播」里有节目到点了（正在播的结束了）：马上再问，不等半分钟。
function homeDue() {
  const now = Date.now() / 1000;
  return !!homeData && Date.now() - homeAt > 15000 && (homeData.live_now || []).some((x) => x.live && x.live.end && x.live.end <= now);
}
async function loadHome(force) {
  if (!me) return;
  if (!force && homeData && Date.now() - homeAt < 20000) return;
  homeAt = Date.now();
  let answer;
  try { answer = await call("GET", "api/home"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer || !answer.ok) return;
  homeData = answer;
  // 中转正在后台补 B 站的封面（重启以后内存里没有了）：过几秒再要一次，最多连着三次。
  coverTries = answer.covers_pending ? coverTries + 1 : 0;
  if (answer.covers_pending && coverTries <= 3) setTimeout(() => loadHome(true), 5000);
  if (route === "home") { renderHome(); $("view").classList.toggle("bleed", !!homeData.hero.length); updateTop(); }
  if (route === "up") renderUpLatest();
  if (route === "series" && data) renderSeriesGrid();
}

async function loadTargets() {
  if (!me) return;
  try { targetsData = await call("GET", "api/targets"); targetsAt = Date.now(); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  renderChips();
  if (!$("sheet").hidden) renderTargetRows();
}

// ---------- 节目单 ----------
// 服务器打开了节目单（/api/state 的 epg，server/relay/epg.py）才问 /api/epg。卡片、遥控屏幕、播放器标题用
// now / next：只问看得见的那一组台和正在播的台，一分钟一次，某个台的节目到点换了就马上再问（不等一分钟）。
// 直播 → 节目表另问一段时间（from / to，每台的节目列表），见下面的 loadGuide。

// ---- 节目表的几个纯函数（tests/console_guide_test.mjs 截出这一段单独测）----
// SPANS：节目表往后看几个小时（可选）；BEFORE_S：往前看多久（服务器只留前 1 小时）；PPM：每分钟几像素。
const GUIDE = { BEFORE_S: 3600, SPANS: [3, 6, 12], SPAN: 6, STEP_S: 1800, PPM: 5, CHW: 210, ROWS: 120, CHUNK: 60, MAX: 64 };
// 节目表的时间段：现在前 1 小时（往前取整到半点）到现在后 spanH 小时（往后取整到半点），夹在服务器留的那段
// （/api/epg 回答的 window：{before, after} 秒）里。每过半点才变一次，所以不会每分钟重新问。
function guideWindow(now, spanH, win) {
  const before = Math.min(GUIDE.BEFORE_S, win && win.before >= 0 ? win.before : GUIDE.BEFORE_S);
  const after = win && win.after > 0 ? win.after : 24 * 3600;
  const from = Math.floor((now - before) / GUIDE.STEP_S) * GUIDE.STEP_S;
  const to = Math.max(from + GUIDE.STEP_S, Math.min(Math.ceil((now + spanH * 3600) / GUIDE.STEP_S) * GUIDE.STEP_S, Math.floor(now + after)));
  return { from, to };
}
// 时间尺上的刻度：每半点一个。
function guideTicks(from, to, step) {
  const out = [];
  for (let t = Math.ceil(from / step) * step; t < to; t += step) out.push(t);
  return out;
}
// 一个台的节目 → 网格里的块（像素）：left、width，state 是 past / now / future，正在播的有进度 pct（0–1）。
// 只要和 [from, to) 有重叠的；两个节目时间重叠（节目单写错）时后一个从前一个结束处开始。
function guideBlocks(list, from, to, now, ppm) {
  const out = [];
  let edge = from;
  const sorted = (list || []).filter((p) => p && p.end > p.start).slice().sort((a, b) => a.start - b.start);
  for (const p of sorted) {
    const s = Math.max(p.start, from, edge), e = Math.min(p.end, to);
    if (e <= s) continue;
    edge = e;
    const state = p.end <= now ? "past" : p.start > now ? "future" : "now";
    out.push({ p, left: (s - from) / 60 * ppm, width: (e - s) / 60 * ppm, state,
               pct: state === "now" ? (now - p.start) / (p.end - p.start) : 0 });
  }
  return out;
}
// 一串节目（节目表的一段，或者只是 [now, next]，可以有 null 和重复）里现在播的和下一个。
function nowNext(list, now) {
  const items = (list || []).filter((p) => p && p.end > p.start);
  const cur = items.find((p) => p.start <= now && now < p.end) || null;
  const after = cur ? cur.end : now;
  let next = null;
  for (const p of items) if (p.start >= after && (!next || p.start < next.start)) next = p;
  return { now: cur, next };
}
// 缓存的 now / next 里有没有已经过了点的（正在播的结束了，或者下一个开始了）：有就该马上再问。
function epgStale(map, ids, now) {
  return ids.some((id) => {
    const e = map[id];
    if (!e) return false;
    return (e.now && e.now.end <= now) || (!e.now && e.next && e.next.start <= now);
  });
}
// 正在播的进度（0–1）。
function progressOf(p, now) { return p && p.end > p.start ? Math.min(1, Math.max(0, (now - p.start) / (p.end - p.start))) : 0; }
// 卡片第二行：「正在播：运动一起赢 · 20:00–21:00」。fmt 把 Unix 秒写成「时:分」。
function epgText(p, fmt) { return p ? "正在播：" + p.title + " · " + fmt(p.start) + "–" + fmt(p.end) : ""; }
// 横向滚动时，被左边切掉一截的节目块把标题挪到看得见的地方：返回块的左内边距（像素）。
function pinPad(left, width, scrollX) { return Math.max(12, Math.min(scrollX - left + 12, width - 60)); }
// ---- 节目表的纯函数到此 ----

let epg = {}, epgAt = 0, epgAsked = new Set(), epgBusy = false, epgWin = null;
// 要问的台：直播页这一组里的直播台，加上小电视和电脑上正在播的台（UP 主、剧集、投屏台没有节目单）。
function epgIds() {
  const ids = new Set();
  if (route === "live") {
    const g = shownGroup();
    if (g) for (const c of g.channels) if (!isRelay(c.id)) ids.add(c.id);
  }
  for (const id of [data.now && data.now.channel, watching && watching.channel]) if (id && !isRelay(id)) ids.add(id);
  return [...ids].slice(0, 200);
}
async function loadEpg(force) {
  if (!data || !data.epg) { epg = {}; epgAsked = new Set(); guideData = null; return; }
  const ids = epgIds();
  if (!ids.length || epgBusy) return;
  const since = Date.now() - epgAt;
  const due = force || since >= 60000 || ids.some((id) => !epgAsked.has(id)) || (since >= 15000 && epgStale(epg, ids, Date.now() / 1000));
  if (!due) return;
  epgBusy = true;
  let answer = null;
  try { answer = await call("GET", "api/epg?channels=" + ids.map(encodeURIComponent).join(",")); } catch (error) { /* 下次再问 */ }
  epgBusy = false;
  if (!answer || !answer.ok) return;
  epgAt = Date.now();
  if (answer.window) epgWin = answer.window;
  for (const id of ids) {
    epgAsked.add(id);
    const e = (answer.channels || {})[id];
    if (e) epg[id] = { now: e.now, next: e.next }; else delete epg[id];
  }
  epgChanged();
}
function epgChanged() {
  if (!data) return;
  renderChannels();
  renderGuide();
  renderWatchTitle();
  renderScreen();
  renderMini();
}
function epgNow(id) {
  const e = data && data.epg ? epg[id] : null;
  const g = guideData && guideData.channels[id];
  if (!e && !g) return { now: null, next: null };
  return nowNext((g || []).concat(e ? [e.now, e.next] : []), Date.now() / 1000);
}
// 「正在播：新闻联播 · 19:00–19:30」；没有节目单的台为空。
function epgLine(id) { return epgText(epgNow(id).now, hm); }

function render() {
  if (!data) return;
  renderNotice();
  renderChips();
  renderRemoteDevs();
  renderScreen();
  renderPlayer();
  renderDials();
  renderPets();
  renderWatch();
  renderMini();
  renderVideoPlatBar(route);
  if (isCNSite(route) && cn[route].waitingData) {
    cn[route].waitingData = false;
    openCNPlat(route);
  }
  if (route === "live") renderLive();
  if (route === "series" && !detailRoute()) { renderSeriesGrid(); loadSeriesWall(); }
  if (detailRoute()) refreshMarks();
  renderSubs();
  renderHistory();
  if (route === "search") renderSearchSource();
  if (route === "lib" && libTab === "history" && (!hist.state || (hist.state === "off" && feedsOn()))) loadHist(false, true);
  followEpisodes();
  renderBiliGate();
  if (route === "settings") renderAbout();
  if (feedsOn() && !feedsInfo && !feedsAt) loadFeeds();
  if (feedsOn() && !favs.loaded && !favs.busy) loadFavs();
  if (route === "up" && feedsOn() && !fw && $("followsBox").hidden) { renderFollows(); loadFollows(); }
  if (feedsInfo) applyFeedSettings();
  applyWallSetting();
  if (route === "home" && homeData && !wallAsked && wallOn()) loadWall();
  ytPrefetchView();
  if (data.watch && !isGuest()) startPcRemote();
  if (!$("sheet").hidden) renderTargetRows();
}

// YouTube 要求登录（cookies 失效、没导入）：管理员才能去「设置 → YouTube」处理，给他的设置按钮和标签带个小黄点。
function ytAlert() { return isAdmin() && !!data && !!data.youtube && data.youtube.state === "login"; }
function ytLoginText() {
  const local = data && data.youtube && data.youtube.kind === "local";
  if (!local) return "YouTube 要求登录：海外节点的 cookies 过期了，请管理员用小号重新导出（见使用说明）。B 站不受影响";
  return isAdmin() ? "YouTube 要求重新登录：cookies 失效了（或还没导入）。去「设置 → YouTube」重新导入小号的 cookies，B 站不受影响"
    : "YouTube 要求重新登录：请管理员在「设置 → YouTube」重新导入 cookies。B 站不受影响";
}
let ytAlertShown = false;
function renderNotice() {
  const state = data.youtube ? data.youtube.state : "";
  const local = data.youtube && data.youtube.kind === "local";
  const text = state === "login" ? ytLoginText()
    : state === "unreachable" ? (local ? "YouTube 暂时不可用（本机的 YouTube 组件没有响应）" : "YouTube 暂时不可用（连不上海外节点）") : "";
  $("castYt").hidden = !data.youtube_off;
  // 首页有自己的横幅；「设置 → YouTube」里有更详细的那一条（ytAlert）。
  $("notice").hidden = !text || route === "home" || (route === "settings" && setTab === "youtube" && !$("ytAlert").hidden);
  $("noticeText").textContent = text;
  $("noticeGo").hidden = !(state === "login" && local && isAdmin()) || route === "settings";
  if (ytAlert() !== ytAlertShown) {
    ytAlertShown = ytAlert();
    const b = qs('#top a[href="#/settings"].iconbtn');
    if (b) { b.classList.toggle("alert", ytAlertShown); b.title = ytAlertShown ? "设置：YouTube 要求重新登录" : "设置"; b.setAttribute("aria-label", ytAlertShown ? "设置（YouTube 要求重新登录）" : "设置"); }
    setNavHTML = "";
    settingsNav();
    if (route === "me") renderMe();
    if (route === "settings" && yt) loadYouTube();
  }
  $("ytBlock").hidden = !data.youtube || !$("ytLocal").hidden;
  if (data.youtube) $("ytState").textContent = { ok: "正常", login: "cookies 过期了，需要重新导出", error: "出错了",
    unreachable: "连不上", unknown: "还不知道" }[state] || state;
}

// 遥控类的请求都点名设备：电脑选的那台，不影响手机。
function deviceId() {
  if (!data) return "";
  const d = (data.devices || []).find((x) => x.id === chosen) || (data.devices || []).find((x) => x.target);
  return d ? d.id : "";
}
function deviceName() {
  const d = data && (data.devices || []).find((x) => x.id === deviceId());
  return d ? d.name : "小电视";
}
function withDevice(body) {
  const id = deviceId();
  return id ? Object.assign({ device: id }, body || {}) : (body || {});
}
function pick(id) {
  chosen = id;
  lsSet("console.device", id);
  pending = null;
  group = "";      // 跟着这台正在播的台所在的组
  refresh();
}
function hasTv() { return !!(data && (data.devices || []).length); }
function tvOnline() { return !!(data && data.now.online && data.now.channel); }
function groupOf(id) {
  const g = data && data.groups.find((x) => x.channels.some((c) => c.id === id));
  return g ? g.name : "";
}

// ======================================================================= 播放到

function canPc() {
  if (liteOff("pc", EDITION)) return false;   // 精简版没有在电脑上看：播放到小电视，没有小电视时去绑定
  return !!(data && data.watch) || !!(targetsData && targetsData.targets.some((t) => t.id === PC));
}
function shortText(s, max = 22) {
  const arr = [...String(s || "")];
  return arr.length > max ? arr.slice(0, max - 1).join("") + "…" : arr.join("");
}
function isPcReceiver() {
  return document.documentElement.classList.contains("rootv-macos-app")
    || (!isM() && !/iPhone|iPad|iPod|Android|Mobile/i.test(navigator.userAgent));
}
function clientKind() { return isPcReceiver() ? "pc" : "phone"; }
function localDeviceName() { return isM() ? "这台手机" : "这台电脑"; }
function remotePcInfo() { return (!isPcReceiver() && data && data.pc) ? data.pc : null; }
function peerClients() {
  return ((data && data.pc && Array.isArray(data.pc.clients)) ? data.pc.clients : [])
    .filter((c) => c.id !== CLIENT_ID && c.online);
}
function peerIdFromTarget(to) {
  if (to === REMOTE_PC) {
    const pc = peerClients().find((c) => c.kind === "pc");
    return pc ? pc.id : "pc";
  }
  return to && to.startsWith(REMOTE_PREFIX) ? to.slice(REMOTE_PREFIX.length) : "";
}
function remotePcSelected() {
  const pc = remotePcInfo();
  if (!pc) return false;
  if (remoteTarget === REMOTE_PC) return true;
  if (remoteTarget && tvRows().some((d) => d.id === remoteTarget)) return false;
  return !hasTv() || (!tvOnline() && !!pc.online);
}
function tvRows() {
  if (targetsData) return targetsData.targets.filter((t) => t.kind === "tv");
  return ((data && data.devices) || []).map((d) => ({ id: d.id, kind: "tv", name: d.name, online: d.online, auto: d.target }));
}
// 现在点「播放」会播到哪：记住的那个（还在的话），否则服务器的「自动」那台，没有小电视时是这台电脑/手机。
function currentTarget() {
  const tvs = tvRows();
  const rPc = remotePcInfo();
  if (targetPref === PC && canPc()) return PC;
  if (targetPref === REMOTE_PC && rPc) return REMOTE_PC;
  if (targetPref && targetPref.startsWith(REMOTE_PREFIX) && peerClients().some((c) => REMOTE_PREFIX + c.id === targetPref)) return targetPref;
  if (targetPref && targetPref !== PC && targetPref !== REMOTE_PC && !targetPref.startsWith(REMOTE_PREFIX) && tvs.some((d) => d.id === targetPref)) return targetPref;
  if (!isPcReceiver()) {
    const autoOn = tvs.find((d) => d.auto && d.online) || tvs.find((d) => d.online);
    if (autoOn) return autoOn.id;
    if (rPc && rPc.online) return REMOTE_PC;
    if (canPc()) return PC;
    return tvs[0] ? tvs[0].id : "";
  }
  const auto = tvs.find((d) => d.auto) || tvs[0];
  if (auto) return auto.id;
  return canPc() ? PC : "";
}
function targetRow(id) {
  if (id === PC) return { id: PC, kind: "pc", name: localDeviceName(), online: true };
  if (id === REMOTE_PC) {
    const pc = remotePcInfo();
    return pc ? { id: REMOTE_PC, kind: "remote_pc", name: pc.name || "这台电脑", online: !!pc.online, state: pc.state || {} } : null;
  }
  if (id && id.startsWith(REMOTE_PREFIX)) {
    const cid = id.slice(REMOTE_PREFIX.length);
    const c = peerClients().find((x) => x.id === cid);
    return c ? { id, kind: "peer_" + c.kind, peerKind: c.kind, name: c.name, online: !!c.online, state: c.state || {} } : null;
  }
  return tvRows().find((d) => d.id === id) || null;
}
function targetName(id) { const r = targetRow(id); return r ? r.name : "小电视"; }
function targetOnline(id) { const r = targetRow(id); return !!(r && r.online); }
function setTarget(id, quiet) {
  targetPref = id;
  if (me) lsSet("rootv.target:" + me.name, id);
  if (id === REMOTE_PC) {
    remoteTarget = REMOTE_PC;
    lsSet("console.remoteTarget", REMOTE_PC);
  } else if (id && id !== PC && !id.startsWith(REMOTE_PREFIX) && id !== chosen) {
    remoteTarget = id;
    lsSet("console.remoteTarget", id);
    pick(id);
  }
  renderChips();
  renderLib();      // 片库详情的播放按钮写着播到哪（renderLib 只在片库页才画）
  if (!quiet) toast("以后播放到「" + targetName(id) + "」");
}
function chipHTML() {
  const id = currentTarget();
  if (!id) return isGuest() ? "" : `<a class="tchip" data-k="chip" href="#/devices"><span class="dot off"></span><small>播放到</small><span class="nm">还没有小电视</span></a>`;
  const r = targetRow(id) || { name: "小电视", online: false };
  const short = isM() ? (id === PC ? "本机" : id === REMOTE_PC ? (r.name || "电脑") : r.name) : r.name;
  return `<button class="tchip" data-k="chip" data-sheet="target" aria-haspopup="dialog" aria-label="播放到：${esc(r.name)}，点一下换">
    <span class="dot ${r.online ? "" : "off"}"></span><small>播放到</small><span class="nm">${esc(short)}</span>${ic("down", 15)}</button>`;
}
function renderChips() {
  const html = chipHTML();
  let changed = false;
  for (const c of qsa("#top .tchip, #mini .tchip")) {
    if (c.dataset.sig === html) continue;
    changed = true;
    const had = document.activeElement === c;
    c.outerHTML = html;
    const fresh = qsa("#top .tchip, #mini .tchip").find((x) => !x.dataset.sig);
    if (fresh) { fresh.dataset.sig = html; if (had) fresh.focus({ preventScroll: true }); }
  }
  if (changed) layoutTopTabs(false);
}

// 点了「播放」：卡片（封面上）或按钮上马上转圈，直到 play 有了结果——播到小电视时要等中转取好片源才回答，
// 以前这几秒什么都不动，像是没点上；在电脑上看的窗口是马上开的，这里转到中转回答为止。
function pressed(node, promise) {
  if (!node || !promise || typeof promise.then !== "function" || node.classList.contains("opening")) return promise;
  node.classList.add("opening");
  node.setAttribute("aria-busy", "true");
  const art = node.classList.contains("card") || node.classList.contains("hrow") ? node.querySelector(".art") : null;
  const spin = art ? art.appendChild(el("span", "opspin")) : null;
  const done = () => { node.classList.remove("opening"); node.removeAttribute("aria-busy"); if (spin) spin.remove(); };
  promise.then(done, done);
  return promise;
}

// 播放一个节目（/api/home 的 play，或者页面自己拼的 {kind, channel, …}）：播到 to，不给就是记住的地方。
async function play(item, to, label, poster) {
  if (!item || !me) return null;
  if (item.kind === "cnplat" && item.url) {
    return playCNItem({ site: item.site || "qq", id: item.id || item.url, url: item.url, title: item.title || label || "", art: poster || "" }, 0, "official");
  }
  if (item.kind === "library" && item.playable === false) { toast("这个文件放不了（里面没有画面也没有声音）", true); return null; }
  if (!to) {
    to = currentTarget();
    if (!to) { openTarget(item, "", label, poster); return null; }
    if (!remember) { openTarget(item, "", label, poster); return null; }
    if (!targetOnline(to)) { openTarget(item, targetName(to) + "没在线，换一个地方", label, poster); return null; }
  }
  if (remember && to !== targetPref) setTarget(to, true);
  if (to === PC) return playOnPc(item, label, poster);
  const peerCid = peerIdFromTarget(to);
  if (peerCid) {
    const tname = targetName(to), slabel = shortText(label, 22);
    toast("正在发给「" + tname + "」" + (slabel ? "：「" + slabel + "」" : "") + "…", false, 10000);
    let answer;
    try { answer = await call("POST", "api/pc/command", { client: peerCid, action: "play", item, label: label || "", poster: poster || "" }); }
    catch (error) { untoast(); if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return null; }
    untoast();
    if (!answer || !answer.ok) {
      if (!answer || answer.reason === "offline") {
        openTarget(item, (answer && answer.error) || tname + "没在线，换一个地方", label, poster);
        return answer;
      }
      toast(answer.error || "指令没发出去", true);
      return answer;
    }
    if (to === REMOTE_PC) {
      remoteTarget = REMOTE_PC;
      lsSet("console.remoteTarget", REMOTE_PC);
    }
    const what = shortText(label || item.title || "", 22);
    toast("正在让「" + tname + "」播放" + (what ? "「" + what + "」" : ""));
    setTimeout(() => { refresh(); loadTargets(); }, 700);
    return answer;
  }
  // 中转要先取好片源才回答（YouTube 要几秒到十几秒）：先说一声在做，回答到了换成结果。
  toast("正在发给「" + targetName(to) + "」" + (label ? "：「" + shortText(label, 22) + "」" : "") + "…", false, 20000);
  let answer;
  try { answer = await call("POST", "api/play", { target: to, item }); }
  catch (error) { untoast(); if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return null; }
  untoast();
  if (!answer.ok) {
    if (answer.reason === "offline") { openTarget(item, answer.error, label); return answer; }
    toast(answer.error, true);
    return answer;
  }
  miniWho = "tv";
  if (to !== chosen) { chosen = to; lsSet("console.device", to); }
  const what = shortText(label || answer.title || answer.name || "", 22);
  toast(answer.note || ("正在让「" + (answer.target_name || targetName(to)) + "」播放" + (what ? "「" + what + "」" : "")));
  if (answer.at) {
    startPending(answer.channel || "", answer.name || what || answer.channel, answer.at, true,
                 answer.cut ? "seek" : "switch", null, answer.episode ? "换到第 " + answer.episode + " 集…" : null);
  } else refresh();
  setTimeout(() => { loadHome(true); loadTargets(); }, 2500);
  return answer;
}
async function playOnPc(item, label, poster) {
  if (watching) watching.busy = true;
  // 不等中转回答：窗口马上打开，封面上写着在做什么（直播台是上一台的画面停住、「正在切换…」），可以直接关掉。
  const n = pcOpening(item, label, poster);
  const body = vodAsk({ target: PC, item, viewer });
  if (item.channel === "cast" && deviceId()) body.device = deviceId();
  let answer;
  try { answer = await call("POST", "api/play", body); }
  catch (error) {
    if (!openingIs(n)) return null;
    opening = null;
    if (watching) watching.busy = false;
    openFailed();
    if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
    return null;
  }
  if (!openingIs(n)) {
    // 等回答时关掉了窗口（取消）：中转那边刚开的这一路马上停掉。换成了别的节目时不管（新的那次会顶掉它）。
    if (answer.ok && opening === null && !watching) call("POST", "api/watch/stop", { viewer }).catch(() => {});
    return answer;
  }
  opening = null;
  if (!answer.ok) {
    if (watching) watching.busy = false;
    openFailed();
    toast(answer.error, true);
    return answer;
  }
  miniWho = "pc";
  openDirect(answer, { group: groupOf(answer.channel), item, poster: poster || "" });
  return answer;
}

async function loadTargetSessions() {
  if (isGuest() || Date.now() - targetSessionsAt < 15000) return;
  targetSessionsAt = Date.now();
  try {
    const ans = await call("GET", "api/sessions");
    if (ans && ans.ok && Array.isArray(ans.sessions)) {
      targetSessions = ans.sessions;
      if (!$("sheet").hidden) renderTargetRows();
    }
  } catch (error) { /* ignore */ }
}

// 「播放到」面板：每台小电视（在线、在播什么）+ 这台电脑/手机；item 给了就是「选一个地方马上播」。
let pendingItem = null, pendingLabel = "", pendingPoster = "";
function openTarget(item, message, label, poster) {
  pendingItem = item || null;
  pendingLabel = label || "";
  pendingPoster = poster || "";
  $("tgTitle").textContent = "播放到";
  $("tgSub").textContent = item ? "选一个地方，马上开始播" : "以后点「播放」默认播到这里";
  $("tgBody").dataset.msg = message || "";
  renderTargetRows();
  openSheet($("sheet"));
  if (!targetsData || Date.now() - targetsAt > 3000) loadTargets();
  loadTargetSessions();
}
function targetSub(t) {
  if (t.kind === "pc") {
    if (isM()) return watching ? "正在手机里播放 " + (watching.title || watching.name || "") : "直接在手机里看，不用开小电视";
    return watching ? "窗口里正在放 " + (watching.title || watching.name || "") : "在电脑上看，不需要小电视";
  }
  if (t.kind === "remote_pc") {
    const st = t.state || {};
    if (!t.online) return "电脑客户端没打开 · 在电脑打开小鼠电视后可用";
    if (st.playing) return (st.paused ? "已暂停 " : "正在播 ") + (st.title || st.name || "");
    return "在线 · 投屏到电脑播放并全屏遥控";
  }
  if (t.kind === "peer_phone" || t.kind === "peer_pc") {
    const st = t.state || {};
    if (st.playing) return (st.paused ? "已暂停 " : "正在播 ") + (st.title || st.name || "");
    return t.peerKind === "phone" ? "在线 · 点一下投屏到这台手机" : "在线 · 投屏到这台设备";
  }
  if (!t.online) return "离线" + (t.last_seen ? " · 最后在线 " + ago(t.last_seen) : "") + "，看看电源和 Wi-Fi";
  const n = t.now;
  const what = n && n.channel ? (n.name || n.channel) + (n.title && n.title !== n.name ? " · " + n.title : "") : "";
  return (t.model_name ? t.model_name + " · " : "") + (t.listen ? "只听 · " : "") + (what ? (n.paused ? "已暂停 " : "正在播 ") + what : "在线");
}
function renderTargetRows() {
  const body = $("tgBody");
  const cur = currentTarget();
  const rows = targetsData
    ? targetsData.targets.map((t) => (t.id === PC ? Object.assign({}, t, { name: localDeviceName() }) : t))
    : tvRows().concat(canPc() ? [{ id: PC, kind: "pc", name: localDeviceName(), online: true }] : []);
  const rPc = remotePcInfo();
  const pcIdx = rows.findIndex((t) => t.id === PC);
  let insertAt = pcIdx >= 0 ? pcIdx + 1 : rows.length;
  if (rPc && !rows.some((t) => t.id === REMOTE_PC)) {
    const pcRow = { id: REMOTE_PC, kind: "remote_pc", name: rPc.name || "这台电脑", online: !!rPc.online, state: rPc.state || {} };
    rows.splice(insertAt++, 0, pcRow);
  }
  const peers = peerClients();
  for (const c of peers) {
    if (c.kind === "pc" && rPc) continue;
    rows.splice(insertAt++, 0, { id: REMOTE_PREFIX + c.id, kind: "peer_" + c.kind, peerKind: c.kind, name: c.name, online: true, state: c.state || {} });
  }
  const msg = body.dataset.msg;
  let pend = "";
  if (pendingItem) {
    const t = pendingLabel || pendingItem.title || "";
    pend = `<div class="pending"><span class="mart">${art(t || "节目", "w")}</span><span><b>${esc(t || "这个节目")}</b><span>${esc(pendingItem.subtitle || "")}</span></span></div>`;
  }
  const iconOf = (t) => (t.kind === "peer_phone" ? "remote" : (t.kind === "pc" || t.kind === "remote_pc" || t.kind === "peer_pc") ? "pc" : "tv");
  const list = rows.map((t) => {
    const on = t.online, picked = t.id === cur;
    return `<button class="tg ${on ? "" : "off"}" role="radio" aria-checked="${picked}" data-tg="${esc(t.id)}" ${on ? "" : 'aria-disabled="true"'}>
      <span class="ic">${ic(iconOf(t), 24)}</span><span><b><span class="dot ${on ? "" : "off"}"></span>${esc(t.name)}${t.id === targetPref ? ' <span class="last">上次用的</span>' : ""}</b><span class="sub">${esc(targetSub(t))}</span></span>
      <span class="chk">${picked ? ic("check") : ""}</span></button>`;
  }).join("");
  const none = !rows.length ? `<div class="offbox">${ic("tv", 48)}<b>还没有小电视</b><p>${isGuest() ? "" : "到「设备」页输入小电视屏幕上的绑定码，所有「播放」就能播到它。"}</p>${isGuest() || EDITION !== "lite" ? "" : '<a class="btn pri sm" href="#/devices">绑定小电视</a>'}</div>` : "";
  const bind = !isGuest() && !rows.some((t) => t.kind === "tv") && rows.length ? `<p class="hint">还没有小电视。<a href="#/devices" class="linkbtn">绑定一台 ›</a></p>` : "";
  const onlinePhones = peers.filter((c) => c.kind === "phone");
  const savedPhones = (targetSessions || []).filter((s) => s.kind === "phone");
  let phonesSec = "";
  if (!isGuest() && !pendingItem && isPcReceiver()) {
    const idleRows = savedPhones.slice(onlinePhones.length, 4).map((s) => `<div class="tg-phone-idle"><span class="ic">${ic("remote", 16)}</span><span class="tx"><b>${esc(s.browser || "手机")}</b><small>已登录 · 上次活跃 ${esc(s.last_seen ? ago(s.last_seen) : "刚刚")}（页面切到后台或锁屏中）</small></span></div>`).join("");
    const summaryText = onlinePhones.length
      ? `${onlinePhones.length} 台手机在线，可直接在上方点选投屏`
      : savedPhones.length ? `已登录 ${savedPhones.length} 台手机（打开手机端页面即可出现在上方直接投屏）` : "还没连过手机，扫码后即可互投和遥控";
    phonesSec = `<div class="tg-sec"><span>已连接的手机</span>${!liteOff("phoneLink", EDITION) ? `<button type="button" class="linkbtn" data-tg-addphone>扫码加手机</button>` : ""}</div>`
      + (idleRows ? `<div class="tg-phones">${idleRows}</div>` : `<p class="hint" style="margin-top:0">${esc(summaryText)}</p>`);
  }
  const dlnaRowsHTML = dlna.devices.map((d) => {
    const active = dlna.activeDeviceId === d.id;
    return `<button type="button" class="dlna-dev${active ? " on" : ""}" data-dlna-cast="${esc(d.id)}">
      <span class="ic">${ic("tv", 20)}</span>
      <span class="tx"><b>${esc(d.name || d.model || "局域网电视")}</b><small>${esc([d.manufacturer, d.model].filter(Boolean).join(" · ") || "DLNA 投屏设备")}</small></span>
      <span class="dlna-act">${active ? "已投屏" : "投屏"}</span>
    </button>`;
  }).join("");
  const dlnaCtlHTML = dlna.activeDeviceId
    ? `<div class="dlna-ctl"><span class="dlna-ctl-title">${esc(dlna.activeDeviceName || "电视")} · ${esc(dlna.activeTitle || "正在投屏")}</span><div class="dlna-ctl-btns">
        <button type="button" class="btn sm" data-dlna-ctl="play">播放</button>
        <button type="button" class="btn sm" data-dlna-ctl="pause">暂停</button>
        <button type="button" class="btn sm" data-dlna-ctl="stop">停止</button>
      </div></div>`
    : "";
  const dlnaSec = `<div class="dlna-sec">
    <div class="tg-sec"><span>客厅电视（DLNA / AirPlay）</span><span class="dlna-head-acts">${airplayAvailable ? `<button type="button" class="linkbtn" data-dlna-airplay="1">${ic("airplay", 14)} AirPlay</button>` : ""}<button type="button" class="linkbtn" data-dlna-scan="1"${dlna.scanning ? " disabled" : ""}>${dlna.scanning ? "扫描中…" : "扫描局域网电视"}</button></span></div>
    ${dlnaRowsHTML ? `<div class="dlna-list">${dlnaRowsHTML}</div>` : `<p class="hint" style="margin:4px 0 0">${dlna.scanning ? "正在搜索局域网内的 DLNA / 智能电视…" : (dlna.scanned ? "未发现支持 DLNA 的电视，请确认与电脑在同一 Wi-Fi 并已开启投屏接收。" : "点击「扫描局域网电视」发现同一 Wi-Fi 下的客厅电视。")}</p>`}
    ${dlnaCtlHTML}
  </div>`;
  body.innerHTML = (msg ? `<p class="pmsg">${esc(msg)}</p>` : "") + pend + `<div role="radiogroup" aria-label="播放到">${list}</div>` + none + bind
    + `<div class="opt"><span>记住这次的选择<small>下次点「播放」直接播到这里，不再问</small></span><button class="sw" role="switch" aria-checked="${remember}" data-remember aria-label="记住这次的选择"></button></div>`
    + (pendingItem ? "" : `<p class="hint">换了以后，所有「播放」按钮都播到新选的地方；正在播的不会被打断。</p>`)
    + dlnaSec
    + phonesSec;
}
function setRemember(on) {
  remember = on;
  lsSet("rootv.remember", on ? "1" : "0");
  for (const s of qsa("[data-remember], #rememberSw")) s.setAttribute("aria-checked", String(on));
}
$("rememberSw").onclick = () => setRemember(!remember);
$("homeHintOk").onclick = () => {
  $("homeHint").hidden = true;
  lsSet("rootv.homeHintDone", "1");
  if (location.search.includes("home=1")) {
    const u = new URL(location.href);
    u.searchParams.delete("home");
    history.replaceState(null, "", u.pathname + u.search + u.hash);
  }
};

// ======================================================================= 抽屉、弹窗

let lastFocus = null;
const SHEETS = ["sheet", "rsheet", "drawer", "allsheet", "psSheet", "cnSheet", "plSheet", "homeLayoutSheet", "subSearchSheet"];
function anyOverlay() { return SHEETS.some((id) => !$(id).hidden) || !$("modal").hidden; }
function openSheet(node) {
  if (!anyOverlay()) lastFocus = document.activeElement;
  for (const id of SHEETS) if ($(id) !== node) $(id).hidden = true;
  $("modal").hidden = true;
  node.hidden = false;
  $("scrim").hidden = false;
  const f = node.querySelector('[aria-checked="true"].tg, .shb button:not(:disabled), .shb input, [data-close]');
  if (f) f.focus({ preventScroll: true });
}
function closeSheets(quiet) {
  for (const id of SHEETS) $(id).hidden = true;
  $("modal").hidden = true;
  $("modal").className = "";
  $("scrim").hidden = true;
  pendingItem = null;
  eps = null;
  if (typeof closeWifi === "function" && wifiDev) closeWifi();
  if (follow) follow = null;
  if (ysub) { ysub = null; clearTimeout(ysubPoll); }
  al = null;
  if (!quiet && lastFocus && document.contains(lastFocus)) lastFocus.focus({ preventScroll: true });
  lastFocus = null;
}
$("scrim").onclick = () => closeSheets();
function modal(title, ...nodes) {
  const box = $("modal");
  if (!anyOverlay()) lastFocus = document.activeElement;
  for (const id of SHEETS) $(id).hidden = true;
  box.replaceChildren(el("h3", "", title), ...nodes);
  $("scrim").hidden = box.hidden = false;
  const f = box.querySelector("input, button");
  if (f) f.focus({ preventScroll: true });
}
const closeOverlays = () => closeSheets();

// ======================================================================= 遥控

function openRemote(id) {
  if (id && id !== PC && id !== deviceId()) pick(id);
  if (isM() || route === "remote") { if (route !== "remote") location.hash = "#/remote"; return; }
  openSheet($("rsheet"));
}
// 手机的「遥控」标签：遥控面板挪到页面里；别的时候它在右边的抽屉里。
function placeRemote() {
  const panel = $("rpanel"), slot = route === "remote" ? $("remoteSlot") : $("rhost");
  if (panel.parentNode !== slot) slot.appendChild(panel);
  if (route === "remote") $("rsheet").hidden = true;
}
function renderRemoteDevs() {
  const box = $("rdevs");
  const tvs = (data.devices || []).map((d) => ({ id: d.id, name: d.name, online: !!d.online }));
  const rPc = remotePcInfo();
  const list = (rPc ? [{ id: REMOTE_PC, name: rPc.name || "电脑", online: !!rPc.online }] : []).concat(tvs);
  box.hidden = list.length < 2;
  const pcSel = remotePcSelected();
  const current = pcSel ? REMOTE_PC : deviceId();
  const html = list.map((d) => `<button data-rdev="${esc(d.id)}" data-k="rd-${esc(d.id)}" aria-pressed="${d.id === current}"><span class="dot ${d.online ? "" : "off"}"></span>${esc(d.name)}</button>`).join("");
  if (box.dataset.sig !== html) {
    const k = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.k : "";
    box.innerHTML = html;
    box.dataset.sig = html;
    const again = k && box.querySelector(`[data-k="${CSS.escape(k)}"]`);
    if (again) again.focus({ preventScroll: true });
  }
  const none = !list.length;
  $("rnone").hidden = !none;
  $("rbody").hidden = none;
  if (none) {
    $("rnone").innerHTML = `${ic("tv", 48)}<b>还没有小电视</b><p>遥控是给小电视用的。${data.watch ? "在" + localDeviceName() + "上看，选「播放到 → " + localDeviceName() + "」就行。" : ""}</p>${isGuest() ? "" : '<a class="btn pri sm" href="#/devices">绑定小电视</a>'}`;
  }
}

function startPending(channel, name, at, slow, kind, target, label) {
  pending = { kind: kind || "switch", channel, name, at, target, label, deadline: Date.now() + (slow ? 45000 : 20000) };
  render();
  schedule(800);
}

function settlePending() {
  if (!pending) return;
  const now = data.now, v = now.video;
  const done = pending.kind === "seek"
    ? now.channel !== pending.channel || (v && !v.paused && v.started >= pending.at - 1)
    : now.online && (!pending.channel || now.channel === pending.channel) && now.since >= pending.at - 1;
  if (done) pending = null;
  else if (Date.now() > pending.deadline) {
    toast(pending.kind === "seek" ? "跳转好像没成功，再试一次" : "切换好像没成功，再点一次试试", true);
    pending = null;
  }
}

function nowTitle(now) {
  if (!now.episode) return now.title || "";
  return "第 " + now.episode + " / " + now.total + " 集" + (now.title ? " · " + now.title : "");
}

function renderScreen() {
  const screen = $("screen");
  if (remotePcSelected()) {
    const pc = remotePcInfo(), st = pc.state || {};
    let cls = "rscreen", ch = st.n ? "CH " + pad(st.n) : "PC", grp = st.group || (pc.online ? "电脑播放" : "电脑"), nm = "", ti = "";
    if (!pc.online) {
      cls += " off"; ch = "— —";
      nm = (pc.name || "这台电脑") + "没在线";
      ti = "请先在电脑上打开小鼠电视客户端";
    } else if (!st.playing) {
      cls += " off"; ch = "PC"; grp = "已连接";
      nm = pc.name || "这台电脑";
      ti = "去「首页」「直播」或「片库」点内容，选择播放到电脑";
    } else {
      if (st.cn && st.name) grp = st.name;
      nm = st.title || st.name || "正在播放";
      const tags = [];
      if (st.paused) tags.push("已暂停");
      if (st.fullscreen) tags.push("全屏");
      else if (st.big) tags.push("放大");
      if (st.cn && st.pip) tags.push("画中画");
      if (st.cn && st.pinned) tags.push("已置顶");
      if (st.rate && Math.abs(st.rate - 1) > 0.05) tags.push(rateLabel(st.rate));
      const detail = st.subtitle || (st.episode ? "第 " + st.episode + (st.total ? " / " + st.total : "") + " 集" : "");
      ti = [tags.join(" · "), detail].filter(Boolean).join(" · ");
    }
    screen.className = cls;
    $("ch").textContent = ch;
    $("grp").textContent = grp;
    $("nm").textContent = nm;
    $("ti").textContent = ti;
    return;
  }
  const now = data.now;
  let cls = "rscreen", ch = "CH " + pad(now.n || 0), grp = now.group, nm = now.name || now.channel, ti = nowTitle(now);
  if (pending && pending.kind === "seek") { cls += " switching"; ti = pending.label || "跳转中…"; }
  else if (pending) { cls += " switching"; ch = "CH ··"; grp = ""; nm = "正在切到「" + pending.name + "」"; ti = "切换中…"; }
  else if (now.online && now.video && now.video.paused) ti = "已暂停 · " + nowTitle(now);
  else if (!(now.online && now.channel)) {
    cls += " off"; ch = "— —"; grp = "";
    const none = !hasTv();
    nm = none ? "还没有绑定小电视" : deviceName() + "没在线";
    ti = data.watch ? "现在点任何节目，就在" + localDeviceName() + "上看；打开小电视后这里会显示它正在播的台"
      : none ? "到「设备」页输入小电视屏幕上的绑定码" : "看看电源和 Wi-Fi；打开小电视后这里会显示正在播的台";
  } else if (!ti) {
    const line = epgLine(now.channel);
    if (line) ti = line;
  }
  if (now.online && data.now.listen && data.now.device && data.now.device.audio_only === 1) grp = (grp ? grp + " · " : "") + "只听";
  screen.className = cls;
  $("ch").textContent = ch;
  $("grp").textContent = grp;
  $("nm").textContent = nm;
  $("ti").textContent = ti;
}

function renderPlayer() {
  const pcModeOn = remotePcSelected();
  $("rpanel").classList.toggle("pcmode", pcModeOn);
  $("rPcBox").hidden = !pcModeOn;
  const qBox = $("rPcQueue");
  if (!pcModeOn && qBox) { qBox.hidden = true; qBox.dataset.sig = ""; }
  if (pcModeOn) {
    const pc = remotePcInfo(), online = !!pc.online, st = pc.state || {};
    const playing = online && !!st.playing, seekable = playing && !!st.seekable;
    if (qBox) {
      const q = Array.isArray(st.queue) ? st.queue : [];
      const showQ = online && q.length > 0;
      qBox.hidden = !showQ;
      if (showQ) {
        const qSig = JSON.stringify(q.map((x) => [x.index, x.title, x.subtitle, !!x.active]));
        if (qBox.dataset.sig !== qSig) {
          qBox.dataset.sig = qSig;
          qBox.innerHTML = `<summary>电脑播放队列（${q.length}）</summary><div class="rpc-qlist">${q.map((item) => `<button type="button" class="rpc-qrow${item.active ? " active" : ""}" data-pcq-idx="${esc(String(item.index))}" data-pcq-title="${esc(item.title || "")}"><span class="rpc-qtx"><b>${esc(item.title || "未命名")}</b>${item.subtitle ? `<small>${esc(item.subtitle)}</small>` : ""}</span>${item.active ? `<span class="rpc-qnow">当前</span>` : ""}</button>`).join("")}</div>`;
        }
      } else {
        qBox.dataset.sig = "";
      }
    }
    $("openEps").hidden = true;
    $("watchOpen").hidden = true;
    $("player").hidden = !seekable;
    $("chUp").disabled = $("chDown").disabled = !online;
    $("pause").disabled = !playing;
    $("back").disabled = $("fwd").disabled = !seekable;
    $("next").disabled = !playing;
    $("prev").hidden = !(playing && st.episode > 1);
    $("prev").disabled = !(playing && st.episode > 1);
    $("nextT").textContent = st.episode ? "下一集" : "下一个";
    const paused = !!(playing && st.paused);
    qs("#pause [data-ic]").innerHTML = ic(paused ? "play" : "pause");
    $("pauseT").textContent = paused ? "继续" : "暂停";
    $("rPcFull").disabled = !playing;
    $("rPcFull").setAttribute("aria-pressed", String(!!(playing && st.fullscreen)));
    $("rPcFullT").textContent = playing && st.fullscreen ? "退出全屏" : "全屏";
    const isCN = playing && !!st.cn;
    $("rPcBig").hidden = isCN;
    $("rPcBig").disabled = !playing || isCN;
    $("rPcBig").setAttribute("aria-pressed", String(!!(playing && st.big)));
    $("rPcBigT").textContent = playing && st.big ? "还原窗口" : "放大窗口";
    $("rPcPip").hidden = !isCN;
    $("rPcPip").disabled = !isCN;
    $("rPcPip").setAttribute("aria-pressed", String(!!(isCN && st.pip)));
    $("rPcPipT").textContent = isCN && st.pip ? "退出画中画" : "画中画";
    $("rPcPin").hidden = !isCN;
    $("rPcPin").disabled = !isCN;
    $("rPcPin").setAttribute("aria-pressed", String(!!(isCN && st.pinned)));
    $("rPcPinT").textContent = isCN && st.pinned ? "取消置顶" : "置顶";
    $("rPcMute").disabled = !online;
    $("rPcMute").setAttribute("aria-pressed", String(!!(online && st.muted)));
    $("rPcMuteT").textContent = online && st.muted ? "取消静音" : "静音";
    $("rPcStop").disabled = !playing;
    const rseg = $("rPcRateSeg");
    if (!rseg.childElementCount) {
      rseg.replaceChildren(...RATES.map((r) => {
        const b = el("button", "", rateLabel(r));
        b.type = "button";
        b.dataset.pcrate = String(r);
        return b;
      }));
    }
    const curRate = st.rate || 1;
    for (const b of rseg.children) {
      b.disabled = !playing;
      b.setAttribute("aria-pressed", String(playing && Math.abs(Number(b.dataset.pcrate) - curRate) < 0.05));
    }
    if (!seekable) return;
    const position = paused ? (st.position || 0) : (st.position || 0) + (Date.now() - fetchedAt) / 1000;
    const duration = st.duration || 0;
    const bar = $("seek");
    bar.disabled = !duration;
    if (!dragging) {
      bar.max = String(Math.max(1, Math.floor(duration)));
      bar.value = String(Math.min(Math.floor(position), Math.floor(duration)));
      $("pos").textContent = clock(position);
    }
    $("dur").textContent = duration ? clock(duration) : "--:--";
    return;
  }
  const online = tvOnline();
  const v = online ? data.now.video : null;
  const series = online && data.now.total > 0;
  $("openEps").hidden = !series;
  if (series) $("epnow").textContent = data.now.episode ? "第 " + data.now.episode + " / " + data.now.total + " 集" : "共 " + data.now.total + " 集";
  $("player").hidden = !v;
  for (const id of ["chUp", "chDown", "pause"]) $(id).disabled = !online || !!pending;
  for (const id of ["back", "fwd", "next"]) $(id).disabled = !v;
  $("prev").hidden = !series;
  $("prev").disabled = !v || data.now.episode === 1;
  $("nextT").textContent = series ? "下一集" : "下一个";
  const paused = !!(v && v.paused);
  qs("#pause [data-ic]").innerHTML = ic(paused ? "play" : "pause");
  $("pauseT").textContent = paused ? "继续" : "暂停";
  if (!v) return;
  const seeking = pending && pending.kind === "seek" && pending.target != null;
  const position = seeking ? pending.target : v.paused || !v.moving ? v.position : v.position + (Date.now() - fetchedAt) / 1000;
  const duration = v.duration || 0;
  const bar = $("seek");
  bar.disabled = !duration;
  if (!dragging) {
    bar.max = String(Math.max(1, Math.floor(duration)));
    bar.value = String(Math.min(Math.floor(position), Math.floor(duration)));
    $("pos").textContent = clock(position);
  }
  $("dur").textContent = duration ? clock(duration) : "--:--";
}
setInterval(() => { if (data && !document.hidden) { renderPlayer(); renderMiniProgress(); } }, 1000);

async function sendPcCmd(action, payload, okMsg) {
  try {
    const answer = await call("POST", "api/pc/command", Object.assign({ action }, payload || {}));
    if (!answer || !answer.ok) { toast((answer && answer.error) || "指令没发出去", true); return answer; }
    if (okMsg) toast(okMsg);
    setTimeout(refresh, 350);
    return answer;
  } catch (error) {
    if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
    return null;
  }
}

async function control(path, body) {
  if (remotePcSelected()) {
    const map = { "api/pause": "pause", "api/resume": "resume", "api/next": "next", "api/previous": "previous", "api/seek": "seek" };
    const action = map[path];
    if (action) {
      const okMsg = action === "pause" ? "已暂停电脑播放" : action === "resume" ? "电脑继续播放"
        : action === "seek" && body && typeof body.position === "number" ? "已跳到 " + clock(body.position) : "";
      await sendPcCmd(action, body || {}, okMsg);
      return;
    }
  }
  try {
    const answer = await call("POST", path, withDevice(body));
    if (!answer.ok) { toast(answer.error, true); return; }
    if (path === "api/pause") { toast("已暂停"); refresh(); return; }
    if (path === "api/resume") { toast("继续播放"); refresh(); return; }
    if (path === "api/next") { toast(data.now.total ? "下一集" : "下一个"); startPending(data.now.channel, data.now.name, answer.at, true, "seek"); return; }
    if (path === "api/previous") {
      if (answer.note) { toast(answer.note); return; }
      toast("上一集：第 " + answer.episode + " 集");
      startPending(data.now.channel, data.now.name, answer.at, true, "seek", null, "换到第 " + answer.episode + " 集…");
      return;
    }
    toast("已跳到 " + clock(answer.position) + "，马上接上");
    startPending(data.now.channel, data.now.name, answer.at, true, "seek", answer.position);
  } catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); }
}
function togglePause() {
  if (remotePcSelected()) {
    const st = (remotePcInfo() && remotePcInfo().state) || {};
    control(st.paused ? "api/resume" : "api/pause");
    return;
  }
  const v = data && data.now.video;
  control(v && v.paused ? "api/resume" : "api/pause");
}
// 上一台 / 下一台：按频道表的顺序（各组连起来）挨着换，和小电视上的 ▲▼ 一样。
async function stepTv(delta) {
  if (remotePcSelected()) { await sendPcCmd(delta < 0 ? "ch_up" : "ch_down"); return; }
  if (!data || !tvOnline() || pending) return;
  const list = data.groups.flatMap((g) => g.channels);
  if (!list.length) return;
  const at = list.findIndex((c) => c.id === data.now.channel);
  const next = list[((at < 0 ? 0 : at) + delta + list.length) % list.length];
  try {
    const answer = await call("POST", "api/switch", withDevice({ channel: next.id }));
    if (answer.ok) { toast("换到 " + next.name); startPending(next.id, next.name, answer.at, /^(up|sr|fv)\d\d$|^cast$/.test(next.id)); }
    else toast(answer.error, true);
  } catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); }
}
$("back").onclick = () => control("api/seek", { delta: -30 });
$("fwd").onclick = () => control("api/seek", { delta: 30 });
$("next").onclick = () => control("api/next");
$("prev").onclick = () => control("api/previous");
$("pause").onclick = togglePause;
$("chUp").onclick = () => stepTv(-1);
$("chDown").onclick = () => stepTv(1);
$("seek").addEventListener("input", () => { dragging = true; $("pos").textContent = clock(Number($("seek").value)); });
$("seek").addEventListener("change", () => { dragging = false; control("api/seek", { position: Number($("seek").value) }); });
$("rPcFull").onclick = () => {
  const st = (remotePcInfo() && remotePcInfo().state) || {};
  const want = !st.fullscreen;
  sendPcCmd("fullscreen", { on: want }, want ? "已切换电脑全屏" : "已退出电脑全屏");
};
$("rPcBig").onclick = () => {
  const st = (remotePcInfo() && remotePcInfo().state) || {};
  const want = !st.big;
  sendPcCmd("big", { on: want }, want ? "已放大电脑窗口" : "已还原电脑窗口");
};
$("rPcPip").onclick = () => {
  const st = (remotePcInfo() && remotePcInfo().state) || {};
  const want = !st.pip;
  sendPcCmd("pip", { on: want }, want ? "已开启电脑画中画" : "已退出电脑画中画");
};
$("rPcPin").onclick = () => {
  const st = (remotePcInfo() && remotePcInfo().state) || {};
  const want = !st.pinned;
  sendPcCmd("pin", { on: want }, want ? "已置顶电脑播放窗" : "已取消置顶");
};
$("rPcMute").onclick = () => {
  const st = (remotePcInfo() && remotePcInfo().state) || {};
  const want = !st.muted;
  sendPcCmd("mute", { muted: want }, want ? "已静音" : "已取消静音");
};
$("rPcStop").onclick = () => sendPcCmd("stop", {}, "已关闭电脑播放窗口");
$("rPcRateSeg").onclick = (event) => {
  const b = event.target.closest("button");
  if (!b || b.disabled) return;
  const r = Number(b.dataset.pcrate);
  if (r) sendPcCmd("rate", { rate: r }, "已切换播放速度 " + rateLabel(r));
};
if ($("rPcQueue")) {
  $("rPcQueue").addEventListener("click", (event) => {
    const row = event.target.closest("[data-pcq-idx]");
    if (!row) return;
    const index = Number(row.dataset.pcqIdx);
    const title = row.dataset.pcqTitle || "";
    sendPcCmd("queue_play", { index }, title ? "已切换到：" + title : "已切换播放");
  });
}

function renderDials() {
  if (remotePcSelected()) {
    const online = !!(remotePcInfo() && remotePcInfo().online), st = (remotePcInfo() && remotePcInfo().state) || {};
    $("dials").className = "dials" + (online ? "" : " off");
    $("vol").disabled = !online;
    if (!online) { $("volv").textContent = "--"; }
    else if (dialBusy !== "vol") {
      const v = typeof st.volume === "number" ? st.volume : 100;
      $("vol").value = String(v);
      $("volv").textContent = st.muted ? "静音" : v + "%";
    }
    return;
  }
  const d = data.now.online ? data.now.device : null;
  $("dials").className = "dials" + (d ? "" : " off");
  $("vol").disabled = !d;
  if (!d) { $("volv").textContent = $("briv").textContent = "--"; }
  else if (dialBusy !== "vol") { $("vol").value = String(d.volume); $("volv").textContent = d.volume + "%"; }
  // 亮度：设备有几档就几个按钮（越大越亮）。
  const steps = d ? d.steps : 5;
  const seg = $("briSeg");
  if (seg.childElementCount !== steps) {
    seg.replaceChildren(...Array.from({ length: steps }, (_, i) => {
      const b = el("button", "", String(i + 1));
      b.dataset.bri = String(i);
      b.setAttribute("aria-label", "亮度 " + (i + 1) + " 档");
      return b;
    }));
  }
  for (const b of seg.children) { b.disabled = !d; b.setAttribute("aria-pressed", String(!!d && Number(b.dataset.bri) === d.brightness)); }
  if (d) $("briv").textContent = (d.brightness + 1) + "/" + d.steps;
  // 只听
  const known = d && typeof d.audio_only === "number";
  let on = known && d.audio_only === 1;
  if (listenPending) {
    if (known && (d.audio_only === 1) === listenPending.want) listenPending = null;
    else if (Date.now() > listenPending.deadline) { listenPending = null; toast("小电视好像没切过去，再点一次试试", true); }
    else on = listenPending.want;
  }
  const sw = $("listen");
  sw.disabled = !known || !!listenPending;
  sw.setAttribute("aria-checked", String(!!on));
  $("listenNote").textContent = listenPending ? "切换中…" : !known ? (d ? "固件太旧，用不了" : deviceName() + "没在线")
    : on ? "只放声音，省流量也省电" : "只放声音，屏幕只显示宠物";
  // 定时关（/api/state 的 sleep：语音和这里设的是同一个）
  const timer = data.sleep || null;
  const left = timer && timer.kind === "time" ? Math.ceil(timer.left / 60) : 0;
  const mine = sleepSet[deviceId()] || 0;
  const sseg = $("sleepSeg");
  if (!sseg.childElementCount) {
    sseg.replaceChildren(...SLEEP_STEPS.map((m) => { const b = el("button", "", m ? String(m) : "关"); b.dataset.sleep = String(m); b.setAttribute("aria-label", m ? m + " 分钟后关" : "不定时"); return b; }));
  }
  for (const b of sseg.children) {
    const m = Number(b.dataset.sleep);
    b.disabled = !d && m !== 0;
    b.setAttribute("aria-pressed", String(timer ? (m === mine || (!mine && m && left <= m && left > (SLEEP_STEPS[SLEEP_STEPS.indexOf(m) - 1] || 0))) : m === 0));
  }
  $("sleepv").textContent = timer ? (timer.kind === "end" ? "看完停" : "剩 " + left + " 分") : "";
}
function dial(id, key, label) {
  const input = $(id);
  input.addEventListener("input", () => { dialBusy = id; $(id + "v").textContent = label(Number(input.value)); });
  input.addEventListener("change", async () => {
    if (id === "vol" && remotePcSelected()) {
      try { await sendPcCmd("volume", { volume: Number(input.value) }); }
      finally { setTimeout(() => { dialBusy = ""; refresh(); }, 600); }
      return;
    }
    const body = {};
    body[key] = Number(input.value);
    try {
      const answer = await call("POST", "api/device", withDevice(body));
      if (!answer.ok) toast(answer.error, true);
    } catch (error) { if (error instanceof SignedOut) signedOut(); }
    finally { setTimeout(() => { dialBusy = ""; refresh(); }, 1500); }
  });
}
dial("vol", "volume", (v) => v + "%");
$("briSeg").onclick = async (event) => {
  const b = event.target.closest("button");
  if (!b) return;
  for (const x of $("briSeg").children) x.setAttribute("aria-pressed", String(x === b));
  try {
    const answer = await call("POST", "api/device", withDevice({ brightness: Number(b.dataset.bri) }));
    if (!answer.ok) toast(answer.error, true);
  } catch (error) { if (error instanceof SignedOut) signedOut(); }
  setTimeout(refresh, 1500);
};
$("sleepSeg").onclick = (event) => {
  const b = event.target.closest("button");
  if (!b) return;
  busy(b, async () => {
    const minutes = Number(b.dataset.sleep);
    const answer = await call("POST", "api/sleep", withDevice({ minutes }));
    if (!answer.ok) { toast(answer.error, true); return; }
    sleepSet[deviceId()] = minutes;
    toast(minutes ? deviceName() + " " + minutes + " 分钟后关（先调暗再暂停）" : "定时关已取消");
    refresh();
  });
};
$("listen").onclick = () => busy($("listen"), async () => {
  const d = data && data.now.device;
  if (!d || typeof d.audio_only !== "number") return;
  const want = d.audio_only !== 1;
  const answer = await call("POST", "api/audio", withDevice({ on: want }));
  if (!answer.ok) { toast(answer.error, true); return; }
  listenPending = { want, deadline: Date.now() + 15000 };
  render();
  schedule(1000);
});

function renderPets() {
  const d = data.now.online ? data.now.device : null;
  const cur = d && typeof d.pet === "number" ? d.pet : null;
  $("petNote").textContent = cur === null ? (d ? "固件太旧，换不了" : deviceName() + "没在线") : "现在是" + PETS[cur][1] + " · 只听时屏幕上陪着你的那只";
  const grid = $("petgrid");
  if (grid.childElementCount !== PETS.length) {
    PETS.forEach((pet, i) => {
      const b = el("button");
      const img = el("img");
      img.src = "pets/" + pet[0] + "_mood0.png"; img.alt = "";
      b.append(img, el("span", "", pet[1]));
      b.setAttribute("aria-label", "换成" + pet[1]);
      b.onclick = () => busy(b, async () => {
        const answer = await call("POST", "api/pet", withDevice({ pet: i }));
        if (!answer.ok) { toast(answer.error, true); return; }
        toast("已换上" + pet[1]);
        setTimeout(refresh, 2500);
      });
      grid.appendChild(b);
    });
  }
  [...grid.children].forEach((b, i) => { b.className = i === cur ? "cur" : ""; b.disabled = cur === null; b.setAttribute("aria-pressed", String(i === cur)); });
}

// ======================================================================= 正在播放栏

function renderMini() {
  const fk = focusKey();
  renderMini2();
  restoreFocus(fk);
}
function renderMini2() {
  const m = $("mini");
  const pc = watching && (miniWho === "pc" || !tvOnline());
  if (pc) {
    const paused = pcPaused();
    const cover = sideCurrentArt();
    m.className = "";
    const html = `<div class="mprog"><i id="miniBar" style="width:0%"></i></div>
      <button class="mart" data-mini-open aria-label="打开播放器">${art(watching.name || watching.title || "电脑", "w")}${imgTag(cover)}${watching.kind === "live" ? '<span class="badge live">直播</span>' : ""}</button>
      <div class="mtx"><b>${esc(watchHeadline())}</b><span><span class="dot"></span>${esc(localDeviceName())} · ${esc(watching.mode === "follow" ? "跟着" + deviceName() : watching.name || "窗口里播放")}</span></div>
      <div class="mctl">${watching.mode === "direct" ? miniStepHTML("pcprev", "prev", miniStep(-1)) : ""}<button class="iconbtn big" data-mk="pcpp" aria-label="${paused ? "继续" : "暂停"}">${ic(paused ? "play" : "pause", 18)}</button>${watching.mode === "direct" ? miniStepHTML("pcnext", "next", miniStep(1)) : ""}
      <button class="iconbtn" data-mk="pcclose" aria-label="关闭电脑上的播放器">${ic("x", 18)}</button></div>`;
    setKeepImgs(m, html);
    renderMiniProgress();
    return;
  }
  if (cn.player && cn.player.active) {
    const cp = cn.player;
    const label = cnPlatLabel(cp.site);
    const stateText = cp.pip ? "画中画播放中" : cp.pinned ? "已置顶播放中" : "剧场窗口播放中";
    m.className = "";
    const html = `<div class="mprog"><i id="miniBar" style="width:100%"></i></div>
      <button class="mart" data-mk="cnfocus" aria-label="切回${esc(label)}播放窗口">${art(cp.title || label, "w")}${imgTag(cp.art)}</button>
      <div class="mtx" data-mk="cnfocus" role="button" tabindex="0"><b>${esc(cp.title || label)}</b><span><span class="dot"></span>${esc(label)} · ${stateText} · 点击前置</span></div>
      <div class="mctl"><button class="btn sm pri" data-mk="cnfocus">切回窗口</button><button class="iconbtn" data-mk="cnpip" aria-label="画中画">${ic("pip", 17)}</button><button class="iconbtn" data-mk="cnclose" aria-label="关闭播放窗口">${ic("x", 18)}</button></div>`;
    setKeepImgs(m, html);
    return;
  }
  const now = data && data.now;
  if (!now || !(now.online && now.channel)) {
    m.className = "idle";
    setKeepImgs(m, `<div class="mtx"><b>没有在播</b><span>${hasTv() ? esc(deviceName()) + (now && !now.online ? "没在线 · " : " · ") : ""}点任何节目开始；「播放到」选播在哪</span></div>${chipHTML()}`);
    return;
  }
  const v = now.video;
  const live = !/^(up|sr|fv)\d\d$|^cast$/.test(now.channel);
  const title = now.title || now.name || now.channel;
  const sub = deviceName() + (now.device && now.device.audio_only === 1 ? " · 只听" : "") + " · " + (now.title ? now.name : (epgLine(now.channel) || now.group || ""));
  const paused = !!(v && v.paused);
  const tvCover = live ? liveCover(now.channel) : (((sw.list || []).find((s) => s.id === now.channel) || {}).art || "");
  m.className = "";
  const html = `<div class="mprog"><i id="miniBar" style="width:0%"></i></div>
    <button class="mart" data-mini-open aria-label="打开遥控">${art(now.name || now.channel, "w")}${imgTag(tvCover)}${live ? '<span class="badge live">直播</span>' : ""}</button>
    <div class="mtx"><b>${esc(title)}</b><span><span class="dot"></span>${esc(sub)}</span></div>
    <div class="mctl"><button class="iconbtn hidem" data-mk="chup" aria-label="上一台">${ic("prev", 18)}</button><button class="iconbtn big" data-mk="pp" aria-label="${paused ? "继续" : "暂停"}" ${pending ? "disabled" : ""}>${ic(paused ? "play" : "pause", 18)}</button><button class="iconbtn hidem" data-mk="chdn" aria-label="下一台">${ic("next", 18)}</button>
    <button class="iconbtn" data-mk="remote" aria-label="遥控 ${esc(deviceName())}">${ic("remote")}</button></div>`;
  setKeepImgs(m, html);
  renderMiniProgress();
}
// ---- 正在播放栏的上一集 / 下一集（tests/console_libver_test.mjs 截出这一段单独测）----
// 电脑上直接看时，栏里两边的按钮和播放器走同一套：片库剧集只在这个版本这一季里走（libStep），没有时按钮灰掉、
// 写明为什么；别的选集（B 站分 P 等）是上一集 / 下一集；UP 主台是上一个 / 下一个；直播是上一台 / 下一台。
// lib：放的是片库剧集；series：有选集（不是 UP 主那种一排视频）；found：nextPart() / prevPart() 找到的那一集。
function miniStepLabel(dir, lib, series, found) {
  const word = dir > 0 ? "下一" : "上一";
  if (lib) {
    if (!found) return { label: dir > 0 ? "当前版本已播放完毕" : "已是当前版本的第一集", disabled: true };
    return { label: word + "集：" + (found.title || "") + (found.note ? "（" + found.note + "）" : ""), disabled: false };
  }
  if (found) return { label: word + (series ? "集" : "个") + (found.title ? "：" + found.title : ""), disabled: false };
  return { label: word + (series ? "集" : "台"), disabled: false };
}
// ---- 正在播放栏的纯函数到此 ----
function miniStep(dir) {
  const parts = watching && watching.parts;
  const found = dir > 0 ? nextPart() : prevPart();
  return miniStepLabel(dir, !!parts && parts.kind === "library", !!parts && parts.kind !== "up",
                       found && { title: found.title || partWord(found.n), note: found.note });
}
function miniStepHTML(mk, icon, s) {
  return `<button class="iconbtn hidem" data-mk="${mk}" aria-label="${esc(s.label)}" title="${esc(s.label)}"${s.disabled ? " disabled" : ""}>${ic(icon, 18)}</button>`;
}
function renderMiniProgress() {
  const bar = $("miniBar");
  if (!bar) return;
  let pct = 0;
  if (watching && (miniWho === "pc" || !tvOnline())) {
    pct = watching.duration ? pcPos() / watching.duration : 0;
  } else if (data && data.now.video && data.now.video.duration) {
    const v = data.now.video;
    const position = v.paused || !v.moving ? v.position : v.position + (Date.now() - fetchedAt) / 1000;
    pct = position / v.duration;
  } else if (data && data.now.online) {
    const p = epgNow(data.now.channel).now;
    if (p) pct = (Date.now() / 1000 - p.start) / (p.end - p.start);
  }
  bar.style.width = (Math.max(0, Math.min(1, pct)) * 100).toFixed(1) + "%";
}
$("mini").addEventListener("click", (event) => {
  const b = event.target.closest("[data-mk], [data-mini-open]");
  if (!b) return;
  const k = b.dataset.mk;
  if (b.dataset.miniOpen !== undefined) { if (watching && (miniWho === "pc" || !tvOnline())) $("watchVideo").focus(); else openRemote(); return; }
  if (k === "pp") togglePause();
  else if (k === "chup") stepTv(-1);
  else if (k === "chdn") stepTv(1);
  else if (k === "remote") openRemote();
  else if (k === "pcpp") pcTogglePlay();
  else if (k === "pcprev") pcPrev();      // 和播放器、Shift+N 同一条路：片库剧集在这一版本这一季里换集
  else if (k === "pcnext") pcNextStep();  // 和播放器左下角的下一集同一条路
  else if (k === "pcclose") stopWatch();
  else if (k === "cnfocus") { try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "focusCNPlayer" }); } catch (_) {} }
  else if (k === "cnpip") { try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "toggleCNPip" }); } catch (_) {} }
  else if (k === "cnclose") { try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "closeCNPlayer" }); } catch (_) {} }
});

// ======================================================================= 在电脑上看（浮动窗口里的播放器）
// 自建 / 电脑客户端才有（/api/state 的 watch）。两种放法，按回答里的 mode：
// - "vod"（点播）：B 站的视频，中转按 Range 转发原文件（server/relay/vod.py），<video> 直接放（VodPlayer）：
//   秒开、拖到哪里浏览器自己去取、能倍速和画中画。放不了原文件的（分段、FLV、HEVC、选了 1080P）走下面的。
// - "dash"：YouTube（本机模式，server/relay/ytvod.py）：画面、声音两条轨按清单用 Range 取、MediaSource 拼（DashPlayer），
//   和点播一样秒开、拖哪到哪；浏览器放不了时退到 360p 的合体文件（"vod"），再不行 HLS。
// - "hls"：中转把片源转成 HLS（fMP4 段），这里用浏览器自带的 MediaSource 一段段接上放（server/relay/watch.py，
//   WatchPlayer）。直播一律这样。
// 两种看法：
// - 跟随（mode "follow"）：看选中的小电视正在播的台，小电视换台这里也跟着换。
// - 直接看（mode "direct"）：「播放到 → 这台电脑」，不动小电视（web.py 的 watch_direct）。
//   UP 主和剧集从电脑上次看到的地方起（没有就从小电视下次会播的地方起），电脑上的进度另记，不标看过。
// 控制条是自己画的：浏览器自带的进度条只是内存里那几段（缓冲窗口），不是视频的时间线。视频里的位置 =
// 这一路从第几秒起（回答里的 start）+ 媒体时间 − 第一段的媒体时间（列表里的 #EXT-X-RTV-ORIGIN）；
// 总长是回答里的 duration（B 站、YouTube 的视频信息）。跳到缓冲里没有的地方 = 中转从那里重起一路（start），
// 换一个新的 MediaSource。

let watching = null;      // {mode, device, sid, key, player, busy, channel, group, name, title, kind, index, total, series, again,
                          //  start, duration, seekable, seeking, parts, part, video, own}
// 这个页面的编号：同一个页面换台只占一路（每个用户最多两路）；每次打开页面换一个。
const viewer = Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(16).padStart(2, "0")).join("");
const PC_REPORT_MS = 10000;   // 电脑上看的进度多久报一次（web.py 的 watch_progress）
const UPNEXT_S = 5;           // 放完以后几秒自动放下一集

function watchKey(now) { return [now.channel, now.title, now.episode].join("|"); }

// 画面上的提示。bad：出错了（红字）；retry：给一个按钮（true 是「重试」→ retryWatch，也可以给一个函数），label 是按钮上的字。
// 出错的话记下当时的媒体时间（badAt）：之后画面又往前走了（lostTick），那句话就过时了，收起来。
let badAt = null;
function watchSay(text, bad, retry, label) {
  if (bad || text) switched();
  const box = $("watchMsg");
  box.className = "watchmsg" + (bad ? " bad" : "");
  box.replaceChildren();
  badAt = bad && text ? $("watchVideo").currentTime : null;
  if (!text) return;
  const card = el("div", "pcmsg-card" + (bad ? " bad" : ""));
  const imgSrc = bad ? "player/error.png" : /开始播放|点一下|下一集|准备好/.test(text) ? "player/ready.png" : "";
  if (imgSrc) {
    const img = document.createElement("img");
    img.className = "pcmsg-mascot";
    img.src = imgSrc;
    img.alt = "";
    img.setAttribute("aria-hidden", "true");
    card.appendChild(img);
  }
  card.appendChild(el("div", "pcmsg-text", text));
  if (retry) card.appendChild(button(label || "重试", "ghost", typeof retry === "function" ? retry : retryWatch));
  box.appendChild(card);
}
function retryWatch() {
  if (!watching) return;
  // 这一路没了（sourceGone）：和「重连」一样，从现在的位置、同一集重连。
  if (lost.gone) { lostManual(); return; }
  // 视频：从现在的位置重起（还没放起来时 pcPos 就是这次要的起点，不从 0、不换一集）；别的（直播）重新要一次。
  if (watching.seekable && watching.player) { seekRestart(pcPos(), "retry"); return; }
  if (watching.mode === "direct") startDirect(watching.again, { group: watching.group, again: true, hls: watching.hls });
  else startWatch(false, true, undefined, watching.hls);
}

// ---- 片源断了：缓存接着放，后台重连（RECONNECT、reconnectWait、reconnectStep、lostState） ----
// 播放器发现这一路没了（WatchPlayer 的 gone、DashPlayer 的 gone / broken、VodPlayer 的 broken、视频提前放完）就叫
// sourceGone。lost：gone（正在放的这一路没了）、attempts（重连了几次，换过去以后放稳 CALM_S 秒才清零）、trying（在连
// 或在等下一次）、failed（次数用完了）、deferred（用户暂停着：等按播放再连，不在暂停时自己放起来）、manual（用户点了
// 「重连」：连上就换过去）、why（最近一次没连上的原因）、gen（每次重来加一，过时的回答不要）、kind / text（画面上现在
// 说的是什么）、msg（画面中间那句话的节点：被别的话盖掉了就重画）、okAt（换过去以后从哪一秒起算放稳）。
const lost = { gone: false, attempts: 0, trying: false, failed: false, deferred: false, manual: false, why: "", gen: 0, timer: 0,
               kind: "", text: "", msg: null, okAt: null };
function lostReset() {
  clearTimeout(lost.timer);
  lost.gen++;
  Object.assign(lost, { gone: false, attempts: 0, trying: false, failed: false, deferred: false, manual: false, why: "", timer: 0,
                        kind: "", text: "", okAt: null });
  lostUnsay();
  $("pcLost").hidden = true;
}
function lostSay(text, bad, retry, label) { watchSay(text, bad, retry, label); lost.msg = $("watchMsg").firstChild; }
function lostUnsay() { if (lost.msg && lost.msg.isConnected) watchSay(""); lost.msg = null; }
// 缓存从现在的位置往前还有几秒；播放器出错放不动了（点播的 <video> 出错）算 0。
function lostAhead() {
  const v = $("watchVideo"), b = v.buffered;
  if (v.error) return 0;
  for (let i = 0; i < b.length; i++) if (v.currentTime >= b.start(i) - 0.05 && v.currentTime <= b.end(i)) return b.end(i) - v.currentTime;
  return 0;
}
// 用户自己暂停的：HLS 看播放器的 wantPlay（为缓冲停着不算），点播、DASH 看 <video>（放完了、出错停下的不算）。
function lostUserPaused() {
  const p = watching && watching.player, v = $("watchVideo");
  if (!p) return false;
  return p.vod ? v.paused && !v.ended && !v.error : !p.wantPlay;
}
// 没连上的原因值得说的才说（中转、B 站说的话；「这一路已经停了」和浏览器的英文报错不说）。
function lostWhy() {
  const why = lost.why || "";
  return /[\u4e00-\u9fff]/.test(why) && why !== "这一路已经停了" && why !== "片源断了" ? why : "";
}
function sourceGone(player, why) {
  if (!watching || watching.player !== player) return;
  const first = !lost.gone;
  lost.gone = true;
  if (why) lost.why = why;
  if (first && !lost.trying) {
    if (lostUserPaused() && !lost.manual) lost.deferred = true; else lostTry();
  }
  lostRender();
}
// 直播（和不能拖的）没有「现在的位置」：重开一次（LIVE_TRIES），从直播的现在起。
function lostLive() { return !watching || watching.kind === "live" || !watching.seekable; }
function lostTry() {
  if (!watching || lost.trying) return;
  const wait = reconnectWait(lost.attempts, lostLive(), lostAhead());
  if (wait < 0) { lost.failed = true; lost.manual = false; lostRender(); return; }
  lost.trying = true; lost.failed = false;
  const gen = lost.gen;
  lost.timer = setTimeout(() => { if (gen === lost.gen) lostAttempt(gen); }, wait);
}
// 重连一次：同一集（watching.again / 跟着小电视时小电视还在放的那个）、同一种放法（watching.hls，片库的 remux 在 again
// 里，清晰度是存着的那个）、从现在的位置（pcPos）。新的一路好了才换过去，换的时候和跳转一样（openDirect 换播放器）。
async function lostAttempt(gen) {
  const w = watching;
  if (!w) return;
  lost.attempts++;
  if (w.mode === "follow") {
    // 跟着小电视：先问一次小电视在放什么；换了（下一集、换台）就交给 renderWatch 去接，不按旧的位置重连。
    await refresh();
    if (gen !== lost.gen) return;
    if (watching !== w || watchKey(data.now) !== w.key || w.device !== deviceId()) { lostReset(); if (data) renderWatch(); return; }
  }
  const at = w.seekable ? { start: Math.round(pcPos() * 10) / 10, why: "reconnect" } : {};
  const request = w.mode === "direct" ? vodAsk(Object.assign({ viewer }, w.again, at), w.hls) : vodAsk(withDevice(Object.assign({ viewer }, at)), w.hls);
  if (w.mode === "direct" && request.channel === "cast" && deviceId()) request.device = deviceId();
  let answer = null, why = "";
  try { answer = await call("POST", "api/watch", request); }
  catch (error) {
    if (gen !== lost.gen) return;
    if (error instanceof SignedOut) { lostReset(); signedOut(); return; }
    why = "网络不通";
  }
  if (gen !== lost.gen || watching !== w) return;
  if (answer && !answer.ok) why = answer.error || "";
  if (answer && answer.ok && await lostReady(answer, gen)) {
    if (gen !== lost.gen || watching !== w) return;
    // 等的时候用户暂停了：先不换（换过去新的播放器会自己放起来），等按播放再连；这一次不算。
    if (lostUserPaused() && !lost.manual) { lost.trying = false; lost.deferred = true; lost.attempts--; lostRender(); return; }
    lostSwitch(w, answer);
    return;
  }
  if (gen !== lost.gen || watching !== w) return;
  if (why) lost.why = why;
  lost.trying = false;
  lostTry();
  lostRender();
}
// 等新的一路好了（HLS 的列表里有 READY_S 秒了：换过去马上有画面）；点播、DASH 是按 Range 转发的，马上就好。
// 缓存快放完了、等太久了也换过去（新的播放器自己等，说「正在打开…」）；新的一路也没了是 false。
async function lostReady(answer, gen) {
  if (answer.mode === "vod" || answer.mode === "dash") return true;
  const t0 = Date.now();
  for (;;) {
    let status = 0, secs = 0, done = false;
    try {
      const r = await fetch(answer.url + "index.m3u8", { credentials: "same-origin", cache: "no-store" });
      status = r.status;
      if (r.ok) {
        const text = await r.text();
        for (const m of text.matchAll(/#EXTINF:([\d.]+)/g)) secs += Number(m[1]);
        done = text.includes("#EXT-X-ENDLIST");
      }
    } catch (error) { status = 0; }
    if (gen !== lost.gen) return false;
    const step = reconnectStep(status, secs, done, lostAhead(), Date.now() - t0);
    if (step !== "wait") return step === "switch";
    await sleep(500);
  }
}
function lostSwitch(w, answer) {
  const attempts = lost.attempts;
  lostReset();
  lost.attempts = attempts;            // 换过去以后放稳了（CALM_S）才清零：一连上就又断的，次数照算
  if (w.mode === "direct") openDirect(answer, { group: w.group, seek: true, again: true, hls: w.hls, reconnect: true });
  else followOpen(answer, w.device, w.key, w.hls, true);
}
// 用户点了「重连」（小条上的、「播放已中断」下面的、「重试」）：次数从头算，马上连，连上就换过去（暂停着也换）。
function lostManual() {
  if (!watching) return;
  clearTimeout(lost.timer);
  lost.gen++;
  Object.assign(lost, { gone: true, attempts: 0, trying: false, failed: false, deferred: false, manual: true });
  lostTry();
  lostRender();
}
// 用户开始看别的、跳转等自己要了一路以后没要成：正在放的那一路早就没了的话，接着走重连。
function lostAgain(why) {
  const p = watching && watching.player;
  if (p && (p.gone || (p.failed && p.started)) && !lost.gone) sourceGone(p, why);
}
// 按 lostState 画：小条（缓存接着放 / 暂停着）在左上角，不挡画面、点画面照常暂停；「正在重新连接…」「播放已中断」在中间。
function lostRender() {
  if (!watching) return;
  const s = lostState({ gone: lost.gone, failed: lost.failed, ahead: lostAhead(), userPaused: lostUserPaused(), deferred: lost.deferred });
  const middle = s.kind === "reconnecting" || s.kind === "interrupted";
  if (s.kind === lost.kind && s.text === lost.text && (!middle || (lost.msg && lost.msg.isConnected))) return;
  lost.kind = s.kind; lost.text = s.text;
  const banner = s.kind === "cached" || s.kind === "paused";
  $("pcLost").hidden = !banner;
  if (banner) { $("pcLostText").textContent = s.text; $("pcResume").hidden = true; }
  if (s.kind === "reconnecting") lostSay(s.text, false);
  else if (s.kind === "interrupted") { const why = lostWhy(); lostSay(s.text + (why ? "（" + why + "）" : ""), true, lostManual, "重连"); }
  else lostUnsay();
}
$("pcLostGo").onclick = (event) => { event.stopPropagation(); lostManual(); };
// <video> 的事件：断了时跟着缓存、暂停改说的话；按了播放就接着连；换过去以后放稳了把次数清零；
// 别的出错的话（不归这里管的）画面又往前走了 LOST_STALE_S 秒就收起来（不留着「出错了」却在放；留几秒看得清）。
const LOST_STALE_S = 3;
function lostTick(event) {
  if (!watching) return;
  const v = $("watchVideo");
  if (lost.gone) {
    if (event.type === "play" && !lost.trying) {
      lost.deferred = false;
      if (lost.failed) { lost.attempts = 0; lost.failed = false; }
      lostTry();
    }
    // 晚一拍再画：WatchPlayer 自己的 pause / play 监听（记 wantPlay）在这个之后才跑。
    setTimeout(lostRender, 0);
    return;
  }
  if (event.type !== "timeupdate" || v.paused) return;
  if (lost.attempts) {
    const at = pcPos();
    if (lost.okAt == null || at < lost.okAt) lost.okAt = at;
    else if (at - lost.okAt >= RECONNECT.CALM_S) { lost.attempts = 0; lost.okAt = null; }
  }
  if (badAt != null && v.readyState >= 3 && Math.abs(v.currentTime - badAt) > LOST_STALE_S && $("watchMsg").classList.contains("bad")) watchSay("");
}
for (const name of ["timeupdate", "play", "pause", "waiting", "playing", "ended", "error"]) $("watchVideo").addEventListener(name, lostTick);

// ---- 直播起播的几个纯函数（tests/console_live_test.mjs 截出这一段单独测）----
// 直播源常常几秒才来一大段：第一段一到就开始放，先放慢一点（LIVE.SLOW）把缓冲攒到 LIVE.OK 秒，攒够了再恢复原速；
// 起播阶段（缓冲不到 LIVE.OK 秒、开始放的头 LIVE.STARTUP_MS）每半秒取一次列表，把片源一开始的那一阵段尽快接上。
const LIVE = { BACK: 6, LOW: 6, OK: 10, SLOW: 0.94, FAST_POLL_MS: 500, POLL_MS: 1000, STARTUP_MS: 30000 };
// 第一次取列表时从第几段起：倒数第 LIVE.BACK 段（约 12 秒的余量；接上预热的、别人已经在看的那一路时马上就有）；
// 刚起的一路只有一两段时从第一段起。
function liveStartSeq(first, count) { return Math.max(first, first + count - LIVE.BACK); }
// 播放速度：缓冲少于 LIVE.LOW 秒放慢，到 LIVE.OK 秒恢复原速，中间保持（不来回抖）。
function liveRate(ahead, rate) { return ahead < LIVE.LOW ? LIVE.SLOW : ahead >= LIVE.OK ? 1 : rate; }
// 多久再取一次列表：起播阶段半秒，之后一秒。
function livePoll(ahead, sinceStartMs) { return ahead < LIVE.OK && sinceStartMs < LIVE.STARTUP_MS ? LIVE.FAST_POLL_MS : LIVE.POLL_MS; }
// 一组台里 id 的上一台、下一台（首尾相接）；只有直播台（不是 UP 主、剧集、投屏）。没有时 null。
function liveNeighbours(ids, id) {
  const live = ids.filter((x) => !/^(up|sr|fv)\d\d$/.test(x) && x !== "cast");
  const at = live.indexOf(id);
  if (at < 0 || live.length < 2) return { prev: null, next: null };
  return { prev: live[(at - 1 + live.length) % live.length], next: live[(at + 1) % live.length] };
}
// ---- 直播起播的纯函数到此 ----

// 视频（不是直播）的缓冲：往前至多 AHEAD_S 秒、往回 BEHIND_S 秒，码率高（片库的 4K 文件只换封装，一秒两三 MB）时
// 按字节封顶，免得超出 Chrome 给一个 SourceBuffer 的一百多 MB（超了 appendBuffer 抛 QuotaExceededError）。
// 看门狗（WatchPlayer.unstick）：画面卡住不动多久算卡住、缓冲里至少还有几秒才归它管、往前推几秒、一级一级试哪几招。
const STUCK = { TICK_MS: 500, AFTER_MS: 1500, AHEAD_S: 1, NUDGE_S: 0.1, JUMP_S: 1, RELAYOUT_MS: 200,
                LADDER: ["nudge", "relayout", "jump"] };
// 缓冲满了时等着腾地方，至多试这么多次（一秒一次）。
const QUOTA_TRIES = 30;
// GOP_S：身后至少留这么多秒。浏览器删画面时会连着删到下一个关键帧为止（后面的帧要靠前面的才解得出），蓝光压制的
// 关键帧至多隔十来秒（《肖申克的救赎》量过 10.4 秒）：留得比这少，删的时候会把正在放的那一截也带走，播放器只好往前跳
// 几秒（播放诊断：「跳过了 4.31 秒的空档」）。
const VOD_BUFFER = { AHEAD_S: 60, BEHIND_S: 30, MIN_AHEAD_S: 8, BYTES_AHEAD: 64 * 1024 * 1024, BYTES_BEHIND: 24 * 1024 * 1024, GOP_S: 12, CUT_MARGIN_S: 0.5 };
// 往回留几秒：至多 BEHIND_S，码率高（字节 / 秒）时按 BYTES_BEHIND 少留，但从不少于 GOP_S。
function vodBehind(rate) { return rate ? Math.max(VOD_BUFFER.GOP_S, Math.min(VOD_BUFFER.BEHIND_S, VOD_BUFFER.BYTES_BEHIND / rate)) : VOD_BUFFER.BEHIND_S; }
// 往回清到哪（不含）：现在位置往回 keep 秒，但不过「现在这一段的前一段」的开头（cuts：接上的各段在缓冲里的开头，
// 中转切段只在关键帧上切，所以都是关键帧）。浏览器会连着删到下一个关键帧；蓝光常是 open GOP，关键帧后面紧跟的几帧
// 显示在关键帧之前、要用到前一组，删到「前一组」里就把这几帧也删了，Chrome 随后把正在放的这一组剩下的全扔掉：
// 画面停住、声音照走，直到下一个关键帧或者看门狗推一下（《肖申克的救赎》1:34:25、1:34:44，40 Mbit/s 那一段，
// 都在关键帧后两秒左右）。cuts 里还没有现在这一段的前一段时不清（-Infinity）。
function vodTrimEnd(t, keep, cuts) {
  let cur = -1;
  for (let i = cuts.length - 1; i >= 0; i--) if (cuts[i] <= t + 0.05) { cur = i; break; }
  if (cur < 1) return -Infinity;
  return Math.min(t - keep, cuts[cur - 1] - VOD_BUFFER.CUT_MARGIN_S);
}

// ---- 视频缓冲的几个纯函数（tests/console_buffer_test.mjs 截出这一段单独测）----
// 视频（HLS，不是直播）起播、断粮时先攒一截再放，不放几秒停几秒（网盘一会儿 4 一会儿 80 Mbit/s，4K 只换封装的
// 一秒十几二十 Mbit）：
// - 起播（只给中转跑在播放器前面读的：片库；B 站这类按实时 -re 出段的一秒至多出一秒，先攒只会白等 START_S 秒）：
//   要的那一秒在缓冲里、取得明显比放得快（FAST 倍：每秒墙钟取到的视频秒数，至少量过 MEASURE_S 秒的视频）、
//   往前已经有 FAST_AHEAD_S 秒就马上放；否则攒到 START_S 秒再放。
// - 放着放着缓冲不到 LOW_S 秒（还没取完）：先停下，攒到 RESUME_S 秒自己接着放。
// 两个目标都不超过离结尾还有多少、也不超过 aheadLimit 让取到的那么远（码率高时按字节封顶，少 1 秒的余量），
// 全都取完了（ended）就不等。
const VOD_GATE = { START_S: 12, RESUME_S: 10, LOW_S: 0.5, FAST: 1.3, FAST_AHEAD_S: 2, MEASURE_S: 2, WINDOW: 8, END_NEAR_S: 0.5, EARLY_END_S: 30 };
// 要攒到几秒：want 秒，不超过离结尾的 left 秒和取得到的 cap 秒（少 1 秒余量）。
function vodTarget(want, left, cap) { return Math.max(0, Math.min(want, left, cap - 1)); }
// 取得多快：feed 是接上的段 [{t: 接上的时刻（毫秒）, secs: 这段几秒}]，第一项只当起点（它自己的等待里有中转起播、
// 读文件的时间）。取最近 WINDOW 段，每秒墙钟取到几秒视频；量过的不到 MEASURE_S 秒视频时 0（还不知道）。
function vodSpeed(feed) {
  const w = feed.slice(-(VOD_GATE.WINDOW + 1));
  if (w.length < 2) return 0;
  let secs = 0;
  for (let i = 1; i < w.length; i++) secs += w[i].secs;
  const span = (w[w.length - 1].t - w[0].t) / 1000;
  return secs >= VOD_GATE.MEASURE_S && span > 0 ? secs / span : secs >= VOD_GATE.MEASURE_S ? Infinity : 0;
}
// 要不要等缓冲：0 是放（或不归缓冲管），大于 0 是要攒到的秒数。s：started（放起来过）、holding（正在为缓冲停着）、
// wantPlay（用户要放：用户自己暂停了就不管）、ended（全都取完了）、ahead（往前缓冲了几秒）、speed（vodSpeed）、
// left（离结尾还有几秒，不知道时 Infinity）、cap（aheadLimit）。
function vodHold(s) {
  if (!s.wantPlay || s.ended) return 0;
  if (!s.started) {
    const target = vodTarget(VOD_GATE.START_S, s.left, s.cap);
    return s.ahead >= target || (s.speed >= VOD_GATE.FAST && s.ahead >= Math.min(VOD_GATE.FAST_AHEAD_S, target)) ? 0 : target;
  }
  const target = vodTarget(VOD_GATE.RESUME_S, s.left, s.cap);
  if (s.holding) return s.ahead >= target ? 0 : target;
  return s.ahead < VOD_GATE.LOW_S && s.left > VOD_GATE.LOW_S && target > s.ahead ? target : 0;
}
// 中转说这一路完了（#EXT-X-ENDLIST），接到的数据末尾离片尾却还有 EARLY_END_S 秒以上：是半路断了，不是放完了。
// left：现在的位置离片尾几秒（不知道时 Infinity）；fed：现在的位置往后还接到了几秒。
function endedEarly(left, fed) { return isFinite(left) && left - Math.max(0, fed) > VOD_GATE.EARLY_END_S; }
// 画面上的「正在缓冲 6/12 秒」。
function vodBufferText(ahead, target) { return "正在缓冲 " + Math.min(Math.floor(Math.max(0, ahead)), Math.ceil(target)) + "/" + Math.ceil(target) + " 秒"; }
// 网盘比片子慢、要等一会儿时说清楚：「网盘现在约 8 Mbit/s，这部片子要 22 Mbit/s，大约还要 25 秒」。speed 是
// vodSpeed（每秒墙钟取到几秒视频），rate 是码率（字节 / 秒）；还没量出来、取得够快、快攒够了时空串。
function vodWaitText(ahead, target, speed, rate) {
  if (!(speed > 0) || !isFinite(speed) || speed >= VOD_GATE.FAST || !(rate > 0)) return "";
  const left = Math.ceil((target - Math.max(0, ahead)) / speed);
  if (left < 3) return "";
  const need = rate * 8 / 1e6, have = speed * need;
  return "网盘现在约 " + (have < 10 ? have.toFixed(1) : Math.round(have)) + " Mbit/s，这部片子要 " + Math.round(need) + " Mbit/s，大约还要 " + left + " 秒";
}
// 真的放完了：播放器说完了（HLS 是数据都接完了，点播、DASH 是 <video> 的 ended），而且 <video> 也放到了结尾
// （ended，或位置离结尾不到 END_NEAR_S 秒）。HLS 数据接完时往往还有一分钟没放，那时暂停再按空格是接着放，不是从头。
function mediaDone(playerEnded, videoEnded, currentTime, duration) {
  return !!playerEnded && (!!videoEnded || (isFinite(duration) && duration > 0 && duration - currentTime < VOD_GATE.END_NEAR_S));
}
// ---- 视频缓冲的纯函数到此 ----

// ---- 片源断了自动重连的几个纯函数（tests/console_reconnect_test.mjs 截出这一段单独测）----
// 放着放着中转那边没了这一路（列表、初始化段 404：空闲 IDLE_S 秒被收了、中转重启了；410 不带 X-RTV-Reopen：
// ffmpeg 停了；点播、DASH 放到一半出错）：缓存里的接着放，后台从现在的位置（同一集、同一种放法）重要一路
// （lostAttempt）。视频至多 TRIES 次、直播 LIVE_TRIES 次，第 n 次之前等 WAIT_MS[n]；视频次数用完了缓存却还多
// （中转重启要十几秒，缓存有一分钟）：缓存放着的时候每 WAIT_MS 最后那么久再试一次，缓存放完了才算没连上。新的一路好了（HLS 的
// 列表里已经有 READY_S 秒，或者整个都出完了）才换过去，换过去马上有画面；缓存快放完（不到 SWITCH_S 秒）或等了
// READY_MS 还没好也换过去（新的播放器自己等）。
// 换过去以后放了 CALM_S 秒，次数清零。
const RECONNECT = { TRIES: 3, LIVE_TRIES: 1, WAIT_MS: [0, 3000, 10000], LOW_S: 0.5, SWITCH_S: 2, READY_S: 6, READY_MS: 20000, CALM_S: 15 };
// 第 attempt 次（从 0 数）重连之前等几毫秒；次数用完了是 -1。ahead：缓存往前还有几秒（视频次数用完了以后，
// 缓存还有 SWITCH_S 秒以上就隔 WAIT_MS 最后那么久再试，不算次数）。
function reconnectWait(attempt, live, ahead) {
  const last = RECONNECT.WAIT_MS[RECONNECT.WAIT_MS.length - 1];
  if (attempt < (live ? RECONNECT.LIVE_TRIES : RECONNECT.TRIES)) return RECONNECT.WAIT_MS[Math.min(attempt, RECONNECT.WAIT_MS.length - 1)];
  return !live && ahead > RECONNECT.SWITCH_S ? last : -1;
}
// 等新的一路时下一步：status 是取 index.m3u8 的回答（0 是没连上中转），secs 是列表里已经有几秒，done 是整个都出完了；
// "switch" 换过去，"fail" 这一次不行（新的一路也没了），"wait" 再等一会儿（缓存还够、没等太久）。
function reconnectStep(status, secs, done, ahead, waitedMs) {
  if (status === 404 || status === 410) return "fail";
  if (status >= 200 && status < 300 && (secs >= RECONNECT.READY_S || done)) return "switch";
  return ahead < RECONNECT.SWITCH_S || waitedMs >= RECONNECT.READY_MS ? "switch" : "wait";
}
// 片源断了以后画面上说什么。s：gone（这一路没了）、failed（重连的次数用完了还没连上）、ahead（缓存往前还有几秒；
// 播放器出错放不动了算 0）、userPaused（用户自己暂停的；为缓冲停着不算）、deferred（用户暂停着，等按播放再重连）。
// 回答 {kind, text}：kind 是 ""（不归这里管：没断，或者是「正在缓冲」那些）、"cached"（小条，缓存接着放、后台在重连）、
// "paused"（小条：用户暂停着，说缓存还有多少，给一个「重连」）、"reconnecting"（缓存放完了还在连：画面中间，不吓人）、
// "interrupted"（缓存放完了、几次都没连上：画面中间「播放已中断」和「重连」）。
function lostState(s) {
  if (!s.gone) return { kind: "", text: "" };
  const left = s.ahead > RECONNECT.LOW_S;
  if (s.userPaused || s.deferred) {
    return { kind: "paused", text: left ? "片源断开了，已缓存的 " + Math.floor(s.ahead) + " 秒还能接着放" : "片源断开了，继续播放时会重新连接" };
  }
  if (left) return { kind: "cached", text: "当前线路暂时不可用，正在播放已缓存内容" };
  if (!s.failed) return { kind: "reconnecting", text: "正在重新连接…" };
  return { kind: "interrupted", text: "播放已中断" };
}
// ---- 片源断了自动重连的纯函数到此 ----
// 一路 HLS（fMP4 段）用 MediaSource 放：取 master 里的 CODECS，接上初始化段，再按列表一段段接。
// opts：say（画面上的提示）、ended（放完了）、live（直播：落后太多时追到最新附近）、gap（视频落到中转的窗口外了）、
// notice（换线路时中转说的话）、reopen（直播放了一阵断了、中转说还有别的线路：页面重开一次，返回 true 表示接手了）。
// ---- 手机原生 HLS 与拖动进度纯函数（tests/console_mobile_seek_test.mjs 截出这一段单独测）----
function nativeHlsOrigin(bufStart, curTime, m3u8Origin) {
  const base = Number.isFinite(bufStart) ? bufStart : (Number.isFinite(curTime) ? curTime : 0);
  if (Number.isFinite(m3u8Origin) && m3u8Origin >= 0) {
    if (!(base < 0.5 && m3u8Origin >= 1.5) && m3u8Origin >= base - 0.5 && m3u8Origin <= base + 30) {
      return m3u8Origin;
    }
  }
  return base;
}
function seekCommitTarget(preview, eventTarget, eventType) {
  if (eventType === "lostpointercapture" || !Number.isFinite(eventTarget)) {
    return Number.isFinite(preview) ? preview : null;
  }
  if (Number.isFinite(preview) && eventType === "pointerup") return preview;
  return eventTarget;
}
// ---- 手机原生 HLS 与拖动进度纯函数到此 ----

class WatchPlayer {
  constructor(video, base, opts) {
    this.video = video; this.base = base; this.say = opts.say; this.live = !!opts.live; this.gap = opts.gap || (() => {});
    this.notice = opts.notice || this.say; this.reopen = opts.reopen || (() => false);
    // 这一路没了（gone）：交给页面重连（sourceGone），缓存里的接着放；没给时照旧在画面上说。
    this.lost = opts.gone || null; this.gone = false;
    this.line = opts.line || (() => {});
    this.slow = opts.slow || (() => {});
    this.opening = opts.opening || "正在连片源…（要几秒钟）";
    // 视频：离结尾还有几秒（不知道时 Infinity），接上一段以后（进度条上的缓冲跟着动）。
    this.left = opts.left || (() => Infinity);
    // 起播前先攒（VOD_GATE）：中转跑在播放器前面读的视频（片库）；按实时出段的不攒，断粮了照样停下攒。
    this.prebuffer = !this.live && !!opts.prebuffer;
    this.fed = opts.fed || (() => {});
    this.alive = true; this.next = -1; this.ms = null; this.sb = null; this.started = false; this.origin = null; this.ended = false;
    this.native = false; this.nativeOriginSet = false; this.m3u8Origin = NaN;
    // 视频：接上了多少字节、多少秒（算码率，缓冲按字节封顶，见 VOD_BUFFER）。
    this.gotBytes = 0; this.gotSecs = 0;
    // 视频：接上的各段在缓冲里的开头（都是关键帧；往回清时不过「现在这一段的前一段」的开头，见 vodTrimEnd）。
    this.cuts = [];
    // 视频的缓冲（VOD_GATE）：hold 是为缓冲停着、要攒到的秒数（0 是没在等；和用户的暂停分开）；wantPlay 是用户要放
    // （用户暂停了就是 false，缓冲够了也不自己放）；feed 是最近接上的段（vodSpeed），取到 aheadLimit 停下时清空。
    this.hold = 0; this.wantPlay = true; this.feed = []; this.holdText = "";
    this.t0 = performance.now(); this.playedAt = 0;
    this.onWaiting = () => this.kick();
    // 用户的暂停 / 播放（控制条、画中画、键盘上的媒体键都算）；为缓冲停下时（hold）的暂停不算。
    this.onPause = () => { if (this.alive && !this.hold) this.wantPlay = false; };
    this.onPlay = () => {
      if (!this.alive) return;
      this.wantPlay = true;
      // 缓冲还没攒够、用户自己点了播放（画中画、媒体键）：照用户的，从这里放。
      if (this.hold) { this.hold = 0; this.started = true; this.unsay(); }
    };
    this.onTime = () => { if (this.native) this.nativeReady(); this.gate(); };
    this.onLoadedData = () => this.nativeReady();
    video.addEventListener("pause", this.onPause);
    video.addEventListener("play", this.onPlay);
    video.addEventListener("timeupdate", this.onTime);
    video.addEventListener("loadeddata", this.onLoadedData);
    // 出画面了（换台时收起上一台停住的画面，见 switching）。
    this.onPlaying = () => {
      if (!this.alive) return;
      if (this.native) this.nativeReady();
      if (this.playedAt) return;
      this.playedAt = performance.now();
      if (opts.playing) opts.playing(Math.round(this.playedAt - this.t0));
    };
    video.addEventListener("playing", this.onPlaying);
    // 放完了：视频播完，或者直播源断了。跟随小电视时，小电视换到下一个就会自动接上。
    this.onEnded = () => { if (this.alive) opts.ended(); };
    video.addEventListener("waiting", this.onWaiting);
    video.addEventListener("ended", this.onEnded);
    // 看门狗（视频）：画面卡住不动、缓冲里却还有数据时往前推一下（unstick）。
    this.stuck = null;
    this.watchdog = this.live ? 0 : setInterval(() => this.unstick(), STUCK.TICK_MS);
  }
  // 蓝光片子只换封装时时间戳偶尔是乱的（ffmpeg 说 non monotonically increasing dts），浏览器的解码器在那一帧停住：在放、
  // 缓冲里往后还有 STUCK.AHEAD_S 秒以上、位置却 STUCK.AFTER_MS 没动，自己永远不会走（《肖申克的救赎》1:00:15 量过）。
  // 一级一级试（STUCK.LADDER）：往前推 NUDGE_S 秒 → 重排一下画面（跟手动缩小一样：放大时暂停久了再放，推了也不走，
  // 一缩小就接着放了，1:01:26 那次）→ 往前跳 JUMP_S 秒（之后每次都跳；不用暂停再放，那会当成用户暂停、同步给别的页面）。卡在「跳转中」出不来、
  // readyState 说有数据却不走的也算。缓冲不够的卡不归这里管：那是 gate 攒缓冲的事。
  // 每次出手记一条诊断（nudge：第几次、怎么推的、readyState、在不在跳转、放没放大），走起来了再记一条（unstuck：
  // 卡了多久、试到第几次、中间放大缩小过没有），下回看日志就知道哪一招管用。
  unstick() {
    const v = this.video;
    if (!this.alive || !this.started || this.hold || !this.sb || v.paused) { this.unstuck(); return; }
    const t = v.currentTime, b = v.buffered;
    let end = -1;
    for (let i = 0; i < b.length; i++) if (t >= b.start(i) - 0.05 && t < b.end(i)) end = b.end(i);
    const now = performance.now();
    if (end - t < STUCK.AHEAD_S) { this.unstuck(); return; }
    const s = this.stuck;
    if (!s) { this.stuck = { t, since: now, from: now, n: 0, big: pcBig() }; return; }
    if (Math.abs(s.t - t) > 0.01) {
      // 走了：推出去的那一下（往前推、跳）不算走，再看 AFTER_MS。
      if (s.n && s.pushed != null && Math.abs(t - s.pushed) < 0.05) { s.t = t; s.since = now; return; }
      if (s.n) { this.unstuck(); this.stuck = { t, since: now, from: now, n: 0, big: pcBig() }; return; }
      s.t = t; s.since = now; s.from = now; s.big = pcBig();
      return;
    }
    if (now - s.since < STUCK.AFTER_MS) return;
    s.n++;
    s.since = now;
    s.pushed = null;
    const how = STUCK.LADDER[Math.min(s.n, STUCK.LADDER.length) - 1];
    diagNote("nudge", { n: s.n, how, step: how === "nudge" ? STUCK.NUDGE_S : how === "jump" ? STUCK.JUMP_S : 0,
                        rs: v.readyState, seeking: v.seeking ? 1 : 0, big: pcBig() ? 1 : 0 });
    if (how === "nudge" || how === "jump") {
      s.pushed = Math.min(end - 0.05, t + (how === "jump" ? STUCK.JUMP_S : STUCK.NUDGE_S));
      v.currentTime = s.pushed;
    } else if (how === "relayout") {
      // 跟缩小一样让画面换个大小重新排（少 1 像素、STUCK.RELAYOUT_MS 后还原，看不出来）。
      v.style.width = "calc(100% - 1px)";
      v.style.transform = "translate3d(0,0,0.01px)";
      setTimeout(() => { v.style.width = ""; v.style.transform = ""; }, STUCK.RELAYOUT_MS);
    }
  }
  // 卡住的那一阵过去了（走起来了，或者停了、换片了）：出过手的话记一条 unstuck。
  unstuck() {
    const s = this.stuck;
    this.stuck = null;
    const v = this.video;
    if (!s || !s.n || !this.alive) return;
    const moved = Math.abs(v.currentTime - s.t) > 0.01 && !v.paused;
    diagNote("unstuck", { n: s.n, secs: Math.round((performance.now() - s.from) / 100) / 10, moved: moved ? 1 : 0,
                          resized: s.big !== pcBig() ? 1 : 0 });
  }
  nativeReady() {
    if (!this.native || !this.alive) return;
    const v = this.video, b = v.buffered;
    if (!this.nativeOriginSet && (b.length || v.readyState >= 2 || v.currentTime > 0)) {
      const bufStart = b.length ? b.start(0) : NaN;
      this.origin = nativeHlsOrigin(bufStart, v.currentTime, this.m3u8Origin);
      this.nativeOriginSet = true;
      if (!this.live && b.length && this.origin > b.start(0) + 0.2
          && this.origin >= b.start(0) && this.origin < b.end(0) - 0.1
          && Math.abs(v.currentTime - this.origin) > 0.2) {
        try { v.currentTime = this.origin; } catch (_) {}
      }
    }
    if (!this.started && (v.readyState >= 2 || v.currentTime > 0)) {
      this.started = true;
      this.say("");
      this.fed();
    }
  }
  async start() {
    const v = this.video;
    if (!window.MediaSource) {
      // 没有 MediaSource（老 iPhone Safari）：先等中转准备好 master.m3u8 再喂给 <video>，避免直接 503 失败；再让浏览器自己放 HLS。
      if (!v.canPlayType("application/vnd.apple.mpegurl")) { this.say("这个浏览器放不了，换 Chrome、Edge 或 Safari 试试", true); return; }
      this.native = true;
      this.origin = null;
      if (!this.live) pcStage(this.opening || "正在连接…");
      try {
        await this.fetch("master.m3u8", "text");
        try {
          const pl = await this.fetch("index.m3u8", "text");
          const m = pl.match(/#EXT-X-RTV-ORIGIN:(-?[\d.]+)/);
          if (m) this.m3u8Origin = Number(m[1]);
        } catch (_) {}
      } catch (error) {
        if (!this.alive) return;
        if (error.reopen && this.reopen(error.message)) return;
        this.say(error.message || "放不了", true, true);
        return;
      }
      if (!this.alive) return;
      v.src = this.base + "master.m3u8";
      v.play().catch(() => { switched(); this.say("点一下画面开始播放"); });
      return;
    }
    // 直播：画面上是「正在切换…」（switching），不再另说。
    if (!this.live) pcStage(this.opening);
    try {
      const master = await this.fetch("master.m3u8", "text");
      if (!this.alive) return;
      const codecs = (master.match(/CODECS="([^"]+)"/) || [])[1] || "avc1.640028,mp4a.40.2";
      const mime = 'video/mp4; codecs="' + codecs + '"';
      if (!MediaSource.isTypeSupported(mime)) { this.say("这个浏览器放不了这种格式（" + codecs + "）", true); return; }
      this.ms = new MediaSource();
      v.src = URL.createObjectURL(this.ms);
      await new Promise((ok) => this.ms.addEventListener("sourceopen", ok, { once: true }));
      if (!this.alive) return;
      this.sb = this.ms.addSourceBuffer(mime);
      await this.append(await this.fetch("init.mp4", "arrayBuffer"));
      await this.loop();
    } catch (error) {
      if (!this.alive) return;
      if (error.reopen && this.reopen(error.message)) return;
      // 这一路没了、连不上中转（TypeError：中转在重启），或者视频放到一半取不下去了：缓存接着放，页面在后台重连
      // （不说「这一路已经停了」）。
      if (this.lost && (error.gone || error instanceof TypeError || (this.started && !this.live))) { this.lose(error.gone ? error.why || "" : error.message || ""); return; }
      this.say(error.message || "放不了", true, true);
    }
  }
  // 不再取了：为缓冲停着的不再等（等不来了），用户要放就把缓存放完（起播前攒着的那几秒也放）；说什么、什么时候
  // 重连归页面（sourceGone）。
  lose(why) {
    this.gone = true;
    if (this.hold) {
      this.hold = 0;
      this.unsay();
      if (this.started && this.wantPlay) this.video.play().catch(() => {});
    }
    if (!this.started) this.kick();
    this.lost(why);
  }
  // 取一个文件：503（还在连片源）过一会儿再来；410 是这一路停了，正文是原因（B 站连不上之类）；404 是地址失效了。
  // 直播台有备用线路时（server/routes.py）：503 带 X-RTV-Notice 是在换线路（正文「CCTV2 线路 1 失效…正在换线路 2…」），
  // 显示出来接着等，不算进 8 次（线路有几条就可能等几轮，至多约两分钟）；410 带 X-RTV-Reopen 是放了一阵断了、
  // 还有别的线路，交给 reopen。
  async fetch(name, kind) {
    for (let round = 0; ; round++) {
      if (!this.alive) throw new Error("");
      const response = await fetch(this.base + name, { credentials: "same-origin", cache: "no-store" });
      if (response.ok) {
        // 几条线路的直播台：列表的 X-RTV-Route 是现在放第几条（从 1 数），自动换了线路以后头上的「线路 n/N」跟着变。
        const line = Number(response.headers.get("X-RTV-Route"));
        if (line > 0) this.line(line - 1);
        // 直播片源跟不上时列表带 X-RTV-Slow（最近的速度，0.6 是六成）；跟上了就没有。
        if (name === "index.m3u8") this.slow(Number(response.headers.get("X-RTV-Slow")) || 0);
        return response[kind]();
      }
      const notice = response.status === 503 && response.headers.get("X-RTV-Notice");
      // 片库起播的进度（X-RTV-Progress）：中转那边已经等过两秒，马上再来取，第一段一出来就开始放。
      if (notice && round < 120) { const text = await response.text(); if (this.alive) this.notice(text); await sleep(response.headers.get("X-RTV-Progress") ? 50 : 1000); continue; }
      if (response.status === 503 && round < 20) { await sleep(round < 12 ? 250 : 500); continue; }
      if (response.status === 410) {
        const why = await response.text();
        throw Object.assign(new Error(why || "片源断了"), { reopen: !!response.headers.get("X-RTV-Reopen"), gone: true, why });
      }
      if (response.status === 404 && name.endsWith(".m4s")) return null;      // 落在窗口外了，跳过
      if (response.status === 404) throw Object.assign(new Error("这一路已经停了"), { gone: true });
      throw new Error("片源还没准备好");
    }
  }
  append(buffer) {
    return new Promise((ok, bad) => {
      const sb = this.sb;
      const done = () => { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); ok(); };
      const fail = () => { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); bad(new Error("浏览器解不了这一段")); };
      sb.addEventListener("updateend", done);
      sb.addEventListener("error", fail);
      try { sb.appendBuffer(buffer); } catch (error) { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); bad(error); }
    });
  }
  remove(from, to) {
    return new Promise((ok) => {
      const sb = this.sb;
      const done = () => { sb.removeEventListener("updateend", done); ok(); };
      sb.addEventListener("updateend", done);
      try { sb.remove(from, to); } catch (error) { sb.removeEventListener("updateend", done); ok(); }
    });
  }
  ahead() {
    const v = this.video, b = v.buffered;
    return b.length ? b.end(b.length - 1) - v.currentTime : 0;
  }
  // 视频的码率（字节 / 秒）：接上的段算出来的；还没有时 0。
  rate() { return this.gotSecs > 1 ? this.gotBytes / this.gotSecs : 0; }
  // 视频往前缓冲多少秒：至多 AHEAD_S，码率高（片库的 4K 一秒两三 MB）时按 BYTES_AHEAD 少缓冲一点，至少 MIN_AHEAD_S。
  aheadLimit() { const r = this.rate(); return r ? Math.max(VOD_BUFFER.MIN_AHEAD_S, Math.min(VOD_BUFFER.AHEAD_S, VOD_BUFFER.BYTES_AHEAD / r)) : VOD_BUFFER.AHEAD_S; }
  async loop() {
    while (this.alive) {
      const text = await this.fetch("index.m3u8", "text");
      const first = Number((text.match(/#EXT-X-MEDIA-SEQUENCE:(\d+)/) || [])[1] || 0);
      const count = (text.match(/^\d+\.m4s$/gm) || []).length;
      const ended = text.includes("#EXT-X-ENDLIST");
      const origin = text.match(/#EXT-X-RTV-ORIGIN:(-?[\d.]+)/);
      if (origin && this.origin === null) this.origin = Number(origin[1]);
      // 第一次：直播从倒数第六段起（约 12 秒的余量，直播源常常几秒才来一大段；刚起的一路从第一段起，
      // 见 liveStartSeq）；视频的这一路还从头留着时从第一段起（从 start 那一秒起，不跳过开头），
      // 接上别人已经在看的那一路时和直播一样。
      if (this.next < 0) this.next = !this.live && first === 0 ? 0 : liveStartSeq(first, count);
      if (this.next < first) {
        // 视频：要的那一段已经不在中转的窗口里了（暂停太久）。从现在的位置重起一路，免得跳过一截。
        if (!this.live) { this.gap(); return; }
        this.next = first;
      }
      // 视频缓冲里已经够了（一分钟，码率高时按字节少一点）：先不取了（列表照取，中转知道还有人看；片库那一路
      // 中转也就停在那里不往下读文件）。
      const durs = {};
      for (const m of text.matchAll(/#EXTINF:([\d.]+),\s*\n(\d+)\.m4s/g)) durs[m[2]] = Number(m[1]);
      for (; this.next < first + count && this.alive; this.next++) {
        // 取到头了：这之后再取时重新量取得多快（停着的这段时间不算）。
        if (!this.live && this.ahead() > this.aheadLimit()) { this.feed = []; break; }
        if (!this.live && !this.feed.length) this.feed.push({ t: performance.now(), secs: 0 });
        const chunk = await this.fetch(this.next + ".m4s", "arrayBuffer");
        if (!chunk || !this.alive) continue;
        await this.trim();
        try { await this.append(chunk); }
        catch (error) {
          // 缓冲满了（Chrome 一个 SourceBuffer 至多一百多 MB）：清掉现在位置 GOP_S 秒以前的，等一下再接；腾出来的还
          // 不够就等画面往前放一点再清、再接（至多 QUOTA_TRIES 次，一秒一次）。
          if (!this.alive || this.live || !error || error.name !== "QuotaExceededError") throw error;
          for (let tries = 1; ; tries++) {
            await this.squeeze();
            await sleep(1000);
            if (!this.alive) break;
            try { await this.append(chunk); break; }
            catch (again) { if (!again || again.name !== "QuotaExceededError" || tries >= QUOTA_TRIES) throw again; }
          }
        }
        this.gotBytes += chunk.byteLength; this.gotSecs += durs[this.next] || 0;
        if (!this.live) this.noteCut(durs[this.next] || 0);
        if (!this.live) { this.feed.push({ t: performance.now(), secs: durs[this.next] || 0 }); if (this.feed.length > 32) this.feed.splice(0, this.feed.length - 32); }
        this.kick();
        if (!this.live) this.fed();
      }
      if (ended && this.next >= first + count) {
        // 直播放了一阵断了、中转还有别的线路（#EXT-X-RTV-REOPEN）：马上重开，不等缓冲放完。
        if (this.live && text.includes("#EXT-X-RTV-REOPEN") && this.reopen("线路断了，正在换线路…")) return;
        // 列表说完了、接到的数据却离片尾还远（中转关掉、重启时先杀了 ffmpeg，这一路被当成放完了）：不是放完，是这一路
        // 没了，交给页面从现在的位置重连（sourceGone）。不然还没放起来的会一直「正在缓冲 1/12 秒」等不来的数据。
        if (!this.live && this.lost && endedEarly(this.left(), this.started ? this.ahead() : this.gotSecs)) {
          this.lose("");
          return;
        }
        this.ended = true;
        if (this.ms.readyState === "open") this.ms.endOfStream();
        this.gate();                       // 正为缓冲停着：全都取完了，接着放
        if (!this.started) this.kick();    // 还没放起来、在攒：攒不到了，有多少放多少
        return;
      }
      this.pace();
      this.gate();
      await sleep(this.live ? livePoll(this.ahead(), performance.now() - this.t0) : ((!this.started || this.ahead() < 6) ? 250 : 1000));
    }
  }
  // 直播：缓冲少时放慢一点，攒够了恢复原速（liveRate）。视频不动速度。
  pace() {
    if (!this.live || !this.started) return;
    const v = this.video, rate = liveRate(this.ahead(), v.playbackRate);
    if (v.playbackRate !== rate) v.playbackRate = rate;
  }
  // 起播、跳过空档；直播落后太多时追到最新附近（视频不追：那是暂停过）。
  kick() {
    if (!this.alive || !this.sb) return;
    const v = this.video, b = v.buffered;
    if (!b.length) return;
    const end = b.end(b.length - 1);
    let inside = -1;
    for (let i = 0; i < b.length; i++) if (v.currentTime >= b.start(i) - 0.05 && v.currentTime <= b.end(i)) inside = i;
    // 停在一截的末尾（不到 0.1 秒）、后面还有一截：那也是空档（缝多半是声音转码和画面分段没对齐的那一点点）。
    if (inside >= 0 && inside + 1 < b.length && b.end(inside) - v.currentTime < 0.1) inside = -1;
    // 视频起播：要的那一秒（媒体时间就是 origin；片库的文件时间轴照原样，第一段从它之前的关键帧起）在缓冲里时
    // 从它起，不从关键帧起。
    const at = !this.started && !this.live && this.origin != null
      ? [...Array(b.length).keys()].find((i) => this.origin >= b.start(i) && this.origin < b.end(i) - 0.1) : undefined;
    if (at !== undefined && Math.abs(v.currentTime - this.origin) > 0.2) v.currentTime = this.origin;
    else if (inside < 0) {
      // 停在一个空档里：跳到后面那一截。后面没有了时只有起播才回到第一截；放起来以后是放到了缓存的末尾
      // （画面和声音两条轨不一样长，位置会比缓冲多出一点），往回跳就是把放过的一大截再放一遍（片源没了时尤其如此）。
      const ahead = [...Array(b.length).keys()].map((i) => b.start(i)).find((t) => t > v.currentTime);
      if (ahead !== undefined) {
        if (this.started) diagNote("gap", { gap: ahead + 0.05 - v.currentTime, ranges: diagRanges(b, this) });
        v.currentTime = ahead + 0.05;
      }
      else if (!this.started) v.currentTime = b.start(0) + 0.05;
    } else if (this.live && end - v.currentTime > 30) v.currentTime = end - 12;
    if (!this.started) {
      // 视频：取得不够快时先攒一截（vodHold）；用户在这时暂停了就停在要的那一秒，不自己放。
      const wait = this.prebuffer && !this.gone && !this.rushed ? vodHold(this.gateState()) : 0;
      if (wait) { this.waitFor(wait); return; }
      this.started = true;
      this.hold = 0;
      this.unsay();
      this.say("");
      if (this.wantPlay) v.play().catch(() => this.say("点一下画面开始播放"));
    }
    this.pace();
    this.gate();
  }
  // vodHold 要的那些数。
  gateState() {
    return { started: this.started, holding: this.hold > 0, wantPlay: this.wantPlay, ended: this.ended, ahead: this.ahead(),
             speed: vodSpeed(this.feed), left: this.left(), cap: this.aheadLimit() };
  }
  // 为缓冲等着：画面上说攒了几秒（起播时写在遮罩上）。
  waitFor(target) {
    this.hold = target;
    const wait = vodWaitText(this.ahead(), target, vodSpeed(this.feed), this.rate());
    const text = vodBufferText(this.ahead(), target) + (wait ? " · " + wait : "");
    if (text !== this.holdText) {
      this.holdText = text;
      $("pcSwitch").classList.toggle("wrap", !!wait);
      pcStage(text);
    }
    // 起播还在攒：「先放」（可能会卡），不等攒够。
    $("pcRush").hidden = this.started;
  }
  unsay() { $("pcRush").hidden = true; if (this.holdText) { this.holdText = ""; this.say(""); } }
  // 起播时按了「先放」：不再等攒够，有画面就放（放起来以后断粮了照旧停下攒）。
  rush() {
    if (!this.alive || this.started) return;
    this.rushed = true;
    $("pcRush").hidden = true;
    this.kick();
  }
  // 视频放着放着断粮（缓冲不到 VOD_GATE.LOW_S 秒、还没取完）：停下攒到 RESUME_S 秒，再从同一个位置自己接着放。
  // 不跳、不重起、不算放完；用户这时暂停了（userPause）就不自己放。
  gate() {
    if (this.live || !this.alive || !this.started || !this.sb || this.gone) return;
    const v = this.video;
    if (!this.hold && (v.paused || v.seeking)) return;
    const wait = vodHold(this.gateState());
    if (wait) {
      const was = this.hold;
      this.waitFor(wait);
      if (!was && !v.paused) v.pause();
      return;
    }
    if (!this.hold) return;
    this.hold = 0;
    this.unsay();
    v.play().catch(() => this.say("点一下画面开始播放"));
  }
  // 为缓冲停着时用户按了暂停（空格、点画面、按钮）：不再等，停在这里；再按播放才放。
  userPause() {
    if (!this.hold) return;
    this.hold = 0; this.wantPlay = false;
    this.unsay();
    if (!this.started) switched();   // 收起起播的遮罩，露出停在那一秒的画面
    this.kick();          // 还没放起来：停在要的那一秒（started），进度、跳转照常
  }
  async trim() {
    const v = this.video, b = this.sb.buffered;
    if (!b.length) return;
    if (this.live) { if (v.currentTime - b.start(0) > 90) await this.remove(b.start(0), v.currentTime - 30); return; }
    // 视频：往回留 BEHIND_S 秒，码率高时按 BYTES_BEHIND 少留一点，但至少 GOP_S（vodBehind），也不过前一段的开头
    // （vodTrimEnd）。
    const end = vodTrimEnd(v.currentTime, vodBehind(this.rate()), this.cuts);
    if (end - b.start(0) > 10) await this.remove(b.start(0), end);
  }
  // 缓冲满了：清掉现在位置 GOP_S 秒以前的，也不过前一段的开头（vodTrimEnd；不能更近：浏览器会连着删到下一个关键帧，
  // 把正在放的也带走）。
  async squeeze() {
    const v = this.video, b = this.sb.buffered;
    const end = vodTrimEnd(v.currentTime, VOD_BUFFER.GOP_S, this.cuts);
    if (b.length && end > b.start(0)) await this.remove(b.start(0), end);
  }
  // 接上了一段（dur 秒）：记下它在缓冲里的开头（关键帧，vodTrimEnd 用）。
  noteCut(dur) {
    const b = this.sb.buffered;
    if (!b.length || !(dur > 0)) return;
    this.cuts.push(b.end(b.length - 1) - dur);
    if (this.cuts.length > 64) this.cuts.splice(0, this.cuts.length - 64);
  }
  stop() {
    this.alive = false;
    clearInterval(this.watchdog);
    const v = this.video;
    v.removeEventListener("waiting", this.onWaiting);
    v.removeEventListener("ended", this.onEnded);
    v.removeEventListener("playing", this.onPlaying);
    v.removeEventListener("pause", this.onPause);
    v.removeEventListener("play", this.onPlay);
    v.removeEventListener("timeupdate", this.onTime);
    v.removeEventListener("loadeddata", this.onLoadedData);
    v.defaultPlaybackRate = v.playbackRate = 1;
    v.pause();
    v.removeAttribute("src");
    v.load();
  }
}

// 点播：<video> 直接放中转转发的原文件（server/relay/vod.py）。位置就是 currentTime，跳转、倍速、缓冲都是浏览器的。
// opts：say、ended、start（从第几秒起）、fallback（还没放起来就出错：多半是浏览器放不了，改要 HLS）、
// broken（放到一半出错：地址过期、这一路被收了，按现在的位置重要一路）。
const VOD_OK = (() => { try { return !!document.createElement("video").canPlayType('video/mp4; codecs="avc1.64001F, mp4a.40.2"'); } catch (error) { return false; } })();
// 片库（library.py 的 plan）：这个浏览器能不能放 HEVC——MediaSource 接分片 MP4（只换封装）、<video> 直接放文件；
// Main（8 位）和 Main 10 分开问。Mac 上的 Chrome、Safari 多半都能（硬件解码），中转就不用转码。
const LIB_CAPS = (() => {
  const v = document.createElement("video"), mp4 = (c) => 'video/mp4; codecs="' + c + '"';
  const mse = (c) => { try { return !!window.MediaSource && MediaSource.isTypeSupported(mp4(c)); } catch (error) { return false; } };
  const can = (c) => { try { return v.canPlayType(mp4(c)) !== ""; } catch (error) { return false; } };
  return { hevc: mse("hvc1.1.6.L150.B0"), hevc10: mse("hvc1.2.4.L153.B0"), direct_hevc: can("hvc1.1.6.L150.B0"), direct_hevc10: can("hvc1.2.4.L153.B0") };
})();
const RATES = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];
// ---- 单剧偏好记忆的纯函数（tests/console_prefs_test.mjs 截出这一段单独测）----
const SHOW_PREFS_MAX = 80;
function watchPrefKey(w) {
  if (!w) return "";
  if (w.parts && w.parts.kind === "library") {
    const nm = String(w.parts.show || w.parts.name || w.name || "").trim();
    return nm ? "libshow:" + nm : "";
  }
  if (w.again && w.again.library) return "lib:" + w.again.library;
  if (w.channel && /^(up|sr|fv)\d\d$/.test(w.channel)) return "ch:" + w.channel;
  if (w.video && w.video.site && w.video.id) return "vid:" + w.video.site + ":" + w.video.id;
  return "";
}
function prefGet(map, key, field) {
  return map && key && map[key] ? map[key][field] : undefined;
}
function prefPut(map, key, patch, now, cap = SHOW_PREFS_MAX) {
  const out = Object.assign({}, map);
  if (!key) return out;
  out[key] = Object.assign({}, out[key], patch, { at: now });
  const keys = Object.keys(out);
  if (keys.length > cap) {
    keys.sort((a, b) => (out[a].at || 0) - (out[b].at || 0));
    for (let i = 0; i < keys.length - cap; i++) delete out[keys[i]];
  }
  return out;
}
function shouldPrereadNext(pos, dur, alreadyId, nextId) {
  if (!nextId || nextId === alreadyId || !(dur >= 60)) return false;
  return (dur - pos <= 150) || (pos / dur >= 0.8);
}
function shouldSkipIntro(pos, dur, introSec, alreadySkipped) {
  const intro = Number(introSec) || 0;
  if (intro <= 0 || alreadySkipped) return 0;
  if (!(pos >= 0 && pos < intro - 1)) return 0;
  if (dur > 0 && !(intro < dur - 15)) return 0;
  return intro;
}
function shouldTriggerOutro(pos, dur, outroSec, hasNext, alreadyTriggered) {
  const outro = Number(outroSec) || 0;
  if (outro <= 0 || !hasNext || alreadyTriggered) return false;
  if (!(dur > outro + 30)) return false;
  const rem = dur - pos;
  return rem <= outro && rem > 1;
}
// ---- 单剧偏好记忆的纯函数到此 ----
function loadShowPrefs() {
  try {
    const raw = JSON.parse(lsGet("rootv.showPrefs", "") || "{}");
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch (_) { return {}; }
}
let showPrefs = loadShowPrefs();
function saveShowPref(w, patch) {
  const key = watchPrefKey(w);
  if (!key) return;
  showPrefs = prefPut(showPrefs, key, patch, Date.now());
  lsSet("rootv.showPrefs", JSON.stringify(showPrefs));
}
function showIntroSec(w) {
  const n = Number(prefGet(showPrefs, watchPrefKey(w || watching), "intro"));
  return Number.isFinite(n) ? Math.max(0, Math.min(600, Math.round(n))) : 0;
}
function showOutroSec(w) {
  const n = Number(prefGet(showPrefs, watchPrefKey(w || watching), "outro"));
  return Number.isFinite(n) ? Math.max(0, Math.min(600, Math.round(n))) : 0;
}
function showSubsOffset(w) {
  const n = Number(prefGet(showPrefs, watchPrefKey(w || watching), "subsOffset"));
  return Number.isFinite(n) ? Math.max(-30, Math.min(30, Math.round(n * 10) / 10)) : 0;
}
function setIntroSkip(sec) {
  if (!watching) return;
  const v = Math.max(0, Math.min(600, Math.round(Number(sec) || 0)));
  if (!watchPrefKey(watching)) { toast("当前节目不支持记住跳过设置", true); return; }
  saveShowPref(watching, { intro: v });
  watching._introSkipped = v > 0 && pcPos() >= v - 1;
  pcOsd("fwd", v > 0 ? "跳过片头：" + clock(v) : "跳过片头：关");
  renderPc();
}
function setOutroSkip(sec) {
  if (!watching) return;
  const v = Math.max(0, Math.min(600, Math.round(Number(sec) || 0)));
  if (!watchPrefKey(watching)) { toast("当前节目不支持记住跳过设置", true); return; }
  saveShowPref(watching, { outro: v });
  const dur = watching.duration || 0;
  watching._outroTriggered = v > 0 && dur > 0 && dur - pcPos() <= v + 1;
  pcOsd("fwd", v > 0 ? "片尾切集：剩 " + v + "s" : "片尾切集：关");
  renderPc();
}
function checkAutoSkip() {
  if (!watching || watching.kind !== "video" || !watching.seekable || watching.seeking != null || watching.preview != null) return;
  const v = $("watchVideo"), p = watching.player;
  if (v.paused || v.ended) return;
  if (p && p.vod && (!p.ready || p.needSeek)) return;
  if (p && !p.vod && !p.started) return;
  const pos = pcPos(), dur = watching.duration || 0;
  const intro = shouldSkipIntro(pos, dur, showIntroSec(watching), watching._introSkipped);
  if (intro > 0) {
    watching._introSkipped = true;
    pcSeek(intro, true);
    pcOsd("fwd", "已跳过片头 " + clock(intro));
    return;
  }
  const next = nextPart();
  if (next && $("pcUpNext").hidden && shouldTriggerOutro(pos, dur, showOutroSec(watching), true, watching._outroTriggered)) {
    watching._outroTriggered = true;
    showUpNext(next);
  }
}
function savedRate(w) {
  const per = Number(prefGet(showPrefs, watchPrefKey(w || watching), "rate"));
  if (RATES.includes(per)) return per;
  const r = Number(lsGet("rootv.rate", "1"));
  return RATES.includes(r) ? r : 1;
}
class VodPlayer {
  constructor(video, url, opts) {
    this.vod = true; this.video = video; this.url = url; this.say = opts.say; this.at = Math.max(0, opts.start || 0);
    this.alive = true; this.started = false; this.ready = false; this.ended = false; this.origin = 0; this.failed = false;
    this.needSeek = this.at > 0;
    this.stats = { start: null, seeks: [] };
    const on = (name, fn) => { video.addEventListener(name, fn); this.offs.push(() => video.removeEventListener(name, fn)); };
    this.offs = [];
    const tryResumeSeek = () => {
      if (!this.alive || !this.needSeek) return;
      if (Math.abs(video.currentTime - this.at) <= 1.5) { this.needSeek = false; return; }
      if (video.readyState >= 1) {
        try { video.currentTime = this.at; } catch (_) {}
        if (Math.abs(video.currentTime - this.at) <= 1.5) this.needSeek = false;
      }
    };
    on("loadedmetadata", () => {
      if (!this.alive) return;
      // 有的浏览器（尤其 iPhone Safari）不认 #t=，或 metadata 阶段还不能跳：在后续事件继续重试。
      tryResumeSeek();
      video.defaultPlaybackRate = video.playbackRate = savedRate();
      this.ready = true;
      if (opts.meta) opts.meta();
    });
    on("loadeddata", tryResumeSeek);
    on("durationchange", () => { if (this.alive && opts.meta) opts.meta(); });
    on("playing", () => {
      if (!this.alive) return;
      tryResumeSeek();
      if (!this.started) { this.started = true; this.stats.start = Math.round(performance.now() - this.t0); this.say(""); }
      if (this.seekT) { this.stats.seeks.push(Math.round(performance.now() - this.seekT)); this.seekT = 0; }
    });
    on("seeking", () => { if (this.alive) { this.ended = false; this.seekT = performance.now(); } });
    on("seeked", () => {
      if (!this.alive) return;
      if (this.needSeek && Math.abs(video.currentTime - this.at) <= 1.5) this.needSeek = false;
      if (video.paused && this.seekT) { this.stats.seeks.push(Math.round(performance.now() - this.seekT)); this.seekT = 0; }
    });
    on("waiting", () => { if (this.alive && this.started) this.slow = setTimeout(() => { if (this.alive && !this.failed && video.readyState < 3) this.say("缓冲中…"); }, 1500); });
    on("canplay", () => { tryResumeSeek(); clearTimeout(this.slow); if (this.alive && this.started && !this.failed) this.say(""); });
    on("ended", () => { if (this.alive) { this.ended = true; opts.ended(); } });
    on("error", () => {
      if (!this.alive || this.failed) return;
      this.failed = true;
      const code = video.error ? video.error.code : 0;
      if (!this.started) opts.fallback(code); else opts.broken(code);
    });
  }
  start() {
    const v = this.video;
    this.t0 = performance.now();
    pcStage("正在打开…");
    v.src = this.url + (this.at > 0 ? "#t=" + this.at.toFixed(1) : "");
    v.play().catch((error) => {
      if (this.alive && error && error.name === "NotAllowedError") { switched(); this.say("点一下画面开始播放"); }
    });
  }
  seek(target) { if (this.alive) { this.needSeek = false; this.video.currentTime = Math.max(0, target); } }
  stop() {
    this.alive = false;
    clearTimeout(this.slow);
    for (const off of this.offs) off();
    const v = this.video;
    v.pause();
    // 倍速只给点播：换成 HLS（ffmpeg 按实时速度出段）时不能还是 2 倍。
    v.defaultPlaybackRate = v.playbackRate = 1;
    v.removeAttribute("src");
    v.load();
  }
}
// ---- DASH 的几个纯函数（tests/console_dash_test.mjs 截出这一段单独测）----
// YouTube 的点播（server/relay/ytvod.py）：画面、声音各一条轨，清单里每条轨有 t（n + 1 个时间边界，秒）和
// o（n + 1 个字节边界）：第 i 段从 t[i] 放到 t[i + 1]，字节是 o[i] 到 o[i + 1] − 1。
// 缓冲：当前位置往后 AHEAD 秒，往前留 BEHIND 秒；跳回来以后远处（AHEAD_MAX 秒以外）的清掉；NEAR：算「接得上」的缝。
// 一个请求取几段：相邻的段合成一个 Range，至多 MERGE_S 秒、MERGE_BYTES 字节（经代理时每个请求要等 0.2–0.3 秒才有
// 第一个字节，小请求还跑不满带宽：量过 8 个 512 KB 一个一个取 3.5 秒，一个 4 MB 0.9 秒）。
// 边收边接：起播前每攒够 FIRST_CHUNK 字节、之后每 CHUNK 字节就交给 SourceBuffer，收到第一个关键帧就出画面。
const DASH = { AHEAD: 60, BEHIND: 30, AHEAD_MAX: 150, NEAR: 0.3, MERGE_S: 20, MERGE_BYTES: 4 * 1024 * 1024,
               FIRST_CHUNK: 48 * 1024, CHUNK: 256 * 1024 };
// 包含 t 秒的是第几段（t 在第一段之前算第 0 段，在最后之后算最后一段）。
function dashIndex(times, t) {
  let lo = 0, hi = times.length - 2;
  if (hi < 0) return -1;
  if (t <= times[0]) return 0;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (times[mid] <= t) lo = mid; else hi = mid - 1; }
  return lo;
}
// 第 i 段（给了 j 就是第 i 到 j − 1 段）的 Range 头。
function dashRange(offsets, i, j) { return "bytes=" + offsets[i] + "-" + (offsets[j === undefined ? i + 1 : j] - 1); }
// 从第 next 段起一个请求取到第几段为止（不含）：至少一段；后面的段在 now + AHEAD 秒以内、合起来不超过 MERGE_S 秒
// 和 MERGE_BYTES 字节的都带上。
function dashSpan(times, offsets, next, now) {
  const last = times.length - 1;
  let end = next + 1;
  while (end < last && times[end] < now + DASH.AHEAD && times[end + 1] - times[next] <= DASH.MERGE_S
         && offsets[end + 1] - offsets[next] <= DASH.MERGE_BYTES) end++;
  return end;
}
// 几块收到的字节拼成一块。
function dashJoin(parts, size) {
  if (parts.length === 1) return parts[0];
  const out = new Uint8Array(size);
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.byteLength; }
  return out;
}
// 缓冲（[[起, 止], …]）里包含 t 的那一截（往前容 NEAR 秒的缝），没有时 null。
function dashCovering(ranges, t) {
  for (const r of ranges) if (t >= r[0] - DASH.NEAR && t <= r[1]) return r;
  return null;
}
// 跳到 t 以后从第几段接着取：t 已经在缓冲里时从那一截末尾接着取——末尾正好是一段的结尾就是下一段，停在一段中间
// （边收边接时掐断了）就是那一段（重取一遍，重叠的部分浏览器替换掉），否则从包含 t 的那一段。
function dashResume(times, ranges, t) {
  const r = dashCovering(ranges, t);
  if (!r) return dashIndex(times, t);
  const i = dashIndex(times, Math.max(t, r[1] - 0.2));
  return Math.min(times.length - 1, Math.abs(r[1] - times[i + 1]) <= DASH.NEAR ? i + 1 : i);
}
// 第 next 段要不要现在取：还没取完，而且它在 now + AHEAD 秒以内。
function dashWant(times, next, now) { return next >= 0 && next < times.length - 1 && times[next] < now + DASH.AHEAD; }
// 要清掉的缓冲：now − BEHIND 以前的，now + AHEAD_MAX 以后的。
function dashEvict(ranges, now) {
  const out = [];
  for (const [a, b] of ranges) {
    if (a < now - DASH.BEHIND) out.push([a, Math.min(b, now - DASH.BEHIND)]);
    if (b > now + DASH.AHEAD_MAX) out.push([Math.max(a, now + DASH.AHEAD_MAX), b]);
  }
  return out.filter((r) => r[1] - r[0] > 0.5);
}
// 清单里带着的初始化段（ib，base64）→ 字节；没带、坏了时 null（照旧按 init 的范围去取）。
function dashBytes(b64) {
  if (!b64) return null;
  try {
    const s = atob(b64), out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  } catch (error) { return null; }
}
// ---- DASH 的纯函数到此 ----

// YouTube 的点播（mode "dash"）：两个 SourceBuffer（画面、声音），按清单把要的那几段用 Range 取来接上（取的是中转的
// vod/<编号>/<令牌>/v 和 …/a，中转经 YouTube 的代理转发）。位置就是 currentTime（和 VodPlayer 一样，vod 为真）：
// 跳转时只重算从第几段取、掐掉在取的，缓冲里有就直接放；倍速、画中画、进度、自动下一集都和 VodPlayer 一样。
// opts：say、ended、start、meta、fallback（还没放起来就出错：多半是浏览器放不了，改要合体文件或 HLS）、broken。
const DASH_OK = (() => {
  try { return !!window.MediaSource && MediaSource.isTypeSupported('video/mp4; codecs="avc1.640028"') && MediaSource.isTypeSupported('audio/mp4; codecs="mp4a.40.2"'); }
  catch (error) { return false; }
})();
function rangesOf(buffered) {
  const out = [];
  try { for (let i = 0; i < buffered.length; i++) out.push([buffered.start(i), buffered.end(i)]); } catch (error) { /* 已经拆掉了 */ }
  return out;
}
class DashPlayer {
  constructor(video, base, opts) {
    this.vod = true; this.dash = true; this.video = video; this.base = base; this.opts = opts; this.say = opts.say;
    this.at = Math.max(0, opts.start || 0);
    this.alive = true; this.started = false; this.ready = false; this.ended = false; this.origin = 0; this.failed = false;
    this.tracks = []; this.offs = [];
    this.stats = { start: null, manifest: null, seeks: [] };
    const on = (name, fn) => { video.addEventListener(name, fn); this.offs.push(() => video.removeEventListener(name, fn)); };
    on("playing", () => {
      if (!this.alive) return;
      if (!this.started) { this.started = true; this.stats.start = Math.round(performance.now() - this.t0); this.say(""); }
      if (this.seekT) { this.stats.seeks.push(Math.round(performance.now() - this.seekT)); this.seekT = 0; }
    });
    on("seeking", () => {
      if (!this.alive || !this.ready) return;
      this.ended = false; this.seekT = performance.now();
      this.reseek();
    });
    on("seeked", () => { if (this.alive && video.paused && this.seekT) { this.stats.seeks.push(Math.round(performance.now() - this.seekT)); this.seekT = 0; } });
    on("waiting", () => {
      if (!this.alive) return;
      this.kick(); this.pump();
      if (this.started) this.slow = setTimeout(() => { if (this.alive && !this.failed && video.readyState < 3) this.say("缓冲中…"); }, 1500);
    });
    on("canplay", () => { clearTimeout(this.slow); if (this.alive && this.started && !this.failed) this.say(""); });
    on("timeupdate", () => this.pump());
    on("ended", () => { if (this.alive) { this.ended = true; opts.ended(); } });
    on("error", () => { if (this.alive && this.ms) this.fail("浏览器解不了这个视频"); });
  }
  async start() {
    const v = this.video;
    this.t0 = performance.now();
    pcStage("正在连接…");
    let m;
    try {
      const r = await fetch(this.base + "manifest", { credentials: "same-origin", cache: "no-store" });
      if (!r.ok) throw Object.assign(new Error((await r.text()) || "取不到视频的索引"), { gone: r.status === 404 });
      m = await r.json();
    } catch (error) { if (this.alive) this.fail(error.message || "取不到视频的索引", error.gone || error instanceof TypeError); return; }
    if (!this.alive) return;
    this.stats.manifest = Math.round(performance.now() - this.t0);
    const kinds = ["v", "a"];
    if (!window.MediaSource || !kinds.every((k) => m.tracks[k] && MediaSource.isTypeSupported(m.tracks[k].mime))) { this.fail("这个浏览器放不了这种格式"); return; }
    this.ms = new MediaSource();
    this.objectUrl = URL.createObjectURL(this.ms);
    v.src = this.objectUrl;
    await new Promise((ok) => this.ms.addEventListener("sourceopen", ok, { once: true }));
    if (!this.alive) return;
    try {
      this.ms.duration = m.duration;
      this.tracks = kinds.map((k) => ({ k, t: m.tracks[k].t, o: m.tracks[k].o, init: m.tracks[k].init, sb: this.ms.addSourceBuffer(m.tracks[k].mime),
                                        ib: m.tracks[k].ib, next: 0, busy: false, gen: 0, ctl: null, q: Promise.resolve(),
                                        partial: false, errors: 0 }));
      pcStage("缓冲中…");
      // 初始化段：清单里带着就直接用（中转取索引时已经读到了），省掉经代理再取一次。
      await Promise.all(this.tracks.map(async (t) => this.append(t, dashBytes(t.ib) || await this.get(t, "bytes=" + t.init[0] + "-" + t.init[1]))));
    } catch (error) { if (this.alive) this.fail(error.message || "放不了", error.gone); return; }
    if (!this.alive) return;
    for (const t of this.tracks) t.next = dashIndex(t.t, this.at);
    if (this.at > 0) v.currentTime = this.at;
    v.defaultPlaybackRate = v.playbackRate = savedRate();
    this.ready = true;
    if (this.opts.meta) this.opts.meta();
    this.pump();
    v.play().catch((error) => { if (this.alive && error && error.name === "NotAllowedError") this.say("点一下画面开始播放"); });
  }
  // 取一段字节（中转按 Range 转发）：网络断了、中转说片源连不上（502）时再试两次；404 是这一路已经停了。
  // 回答是 fetch 的 Response（读正文的是调用的人）；whole 为真时直接给字节。
  async get(t, range, whole = true) {
    for (let round = 0; ; round++) {
      if (!this.alive) throw new Error("");
      t.ctl = new AbortController();
      let r;
      try { r = await fetch(this.base + t.k, { credentials: "same-origin", cache: "no-store", headers: { Range: range }, signal: t.ctl.signal }); }
      catch (error) {
        if (error.name === "AbortError") throw error;
        // 连着几次连不上中转（中转在重启）：和这一路没了一样，按现在的位置重连，不换成 360p。
        if (round >= 2) throw Object.assign(error, { gone: true });
        await sleep(600); continue;
      }
      if (r.ok) return whole ? r.arrayBuffer() : r;
      if (r.status === 404 || r.status === 410) throw Object.assign(new Error("这一路已经停了"), { gone: true });
      const text = await r.text();
      if (round >= 2) throw new Error(text || "片源连不上");
      await sleep(600);
    }
  }
  // 把回答的正文边收边接给 SourceBuffer（攒够 FIRST_CHUNK / CHUNK 字节交一次）；跳走了（gen 变了）就不再接。
  // 接了一半的段由 resetParser 收拾。
  async pour(t, r, gen) {
    if (!r.body || typeof r.body.getReader !== "function") {
      const data = await r.arrayBuffer();
      if (this.alive && gen === t.gen) await this.append(t, data);
      return;
    }
    const reader = r.body.getReader();
    let parts = [], size = 0;
    const flush = async () => {
      if (!size) return;
      const data = dashJoin(parts, size);
      parts = []; size = 0;
      t.partial = true;
      await this.append(t, data);
      this.kick();
    };
    for (;;) {
      const { done, value } = await reader.read();
      if (!this.alive || gen !== t.gen) { reader.cancel().catch(() => {}); return; }
      if (done) break;
      parts.push(value); size += value.byteLength;
      if (size >= (this.started ? DASH.CHUNK : DASH.FIRST_CHUNK)) await flush();
      if (!this.alive || gen !== t.gen) { reader.cancel().catch(() => {}); return; }
    }
    await flush();
    t.partial = false;
  }
  // 接了半段就不接了（跳走了、断了）：让 SourceBuffer 丢掉那半段的解析状态，下一段从头解析。排在这条轨的队里。
  resetParser(t) {
    t.q = t.q.then(() => {
      if (!t.partial) return;
      t.partial = false;
      try { if (this.ms && this.ms.readyState === "open" && !t.sb.updating) t.sb.abort(); } catch (error) { /* 已经拆掉了 */ }
    });
  }
  // SourceBuffer 一次只能做一件事：每条轨的追加、清除排成一队。
  op(t, fn) {
    const run = t.q.then(() => new Promise((ok, bad) => {
      if (!this.alive) { ok(); return; }
      const sb = t.sb;
      const done = () => { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); ok(); };
      const fail = () => { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); bad(Object.assign(new Error("浏览器解不了这一段"), { decode: true })); };
      sb.addEventListener("updateend", done);
      sb.addEventListener("error", fail);
      try { fn(sb); } catch (error) { sb.removeEventListener("updateend", done); sb.removeEventListener("error", fail); bad(error); }
    }));
    t.q = run.catch(() => {});
    return run;
  }
  async append(t, buffer) {
    try { await this.op(t, (sb) => sb.appendBuffer(buffer)); }
    catch (error) {
      if (!error || error.name !== "QuotaExceededError") throw error;
      // 浏览器给的缓冲用完了：清掉当前位置 10 秒以前的，再试一次。
      const now = this.video.currentTime;
      if (now > 12) await this.op(t, (sb) => sb.remove(0, now - 10));
      await this.op(t, (sb) => sb.appendBuffer(buffer));
    }
  }
  async evict(t) {
    for (const [a, b] of dashEvict(rangesOf(t.sb.buffered), this.video.currentTime)) await this.op(t, (sb) => sb.remove(a, b));
  }
  pump() {
    if (!this.alive || !this.ready || this.failed) return;
    const now = this.video.currentTime;
    for (const t of this.tracks) if (!t.busy && dashWant(t.t, t.next, now)) this.fill(t);
    this.maybeEnd();
  }
  // 取从第 next 段起的几段（dashSpan），边收边接。半路断了（不是跳走）：已经接上的留着，从缓冲的末尾接着取，
  // 连着断 3 次才算坏了。
  async fill(t) {
    t.busy = true;
    const gen = t.gen, i = t.next, j = dashSpan(t.t, t.o, i, this.video.currentTime);
    try {
      const r = await this.get(t, dashRange(t.o, i, j), false);
      if (!this.alive || gen !== t.gen) return;
      await this.evict(t);
      try { await this.pour(t, r, gen); } catch (error) { if (error && typeof error === "object") error.midway = true; throw error; }
      if (!this.alive || gen !== t.gen) return;
      t.next = j; t.errors = 0;
      this.kick();
    } catch (error) {
      if (!this.alive || gen !== t.gen || (error && error.name === "AbortError")) return;
      if (error && error.midway && !error.decode && error.name !== "QuotaExceededError" && (t.errors = (t.errors || 0) + 1) < 3) {
        this.resetParser(t);
        t.next = dashResume(t.t, rangesOf(t.sb.buffered), this.video.currentTime);
        if (gen === t.gen) t.busy = false;
        setTimeout(() => this.pump(), 600);
        return;
      }
      this.fail(error.message || "片源断了", error.gone);
      return;
    } finally { if (gen === t.gen) t.busy = false; }
    this.pump();
  }
  // 跳转：每条轨重算从第几段接着取（缓冲里有就从那一截的末尾），正在取的不是那一段就掐掉。
  reseek() {
    const now = this.video.currentTime;
    for (const t of this.tracks) {
      const next = dashResume(t.t, rangesOf(t.sb.buffered), now);
      if (t.busy && next === t.next) continue;
      t.gen++;
      if (t.ctl) t.ctl.abort();
      if (t.busy) this.resetParser(t);
      t.busy = false; t.next = next;
    }
    this.pump();
  }
  // 两条轨都取完了：告诉浏览器到头了（放到结尾才会有 ended）；之后再往回跳，追加时浏览器自己重新打开。
  maybeEnd() {
    if (!this.ms || this.ms.readyState !== "open" || !this.tracks.every((t) => t.next >= t.t.length - 1 && !t.busy)) return;
    Promise.all(this.tracks.map((t) => t.q)).then(() => {
      if (!this.alive || this.ms.readyState !== "open" || this.tracks.some((t) => t.sb.updating || t.next < t.t.length - 1)) return;
      try { this.ms.endOfStream(); } catch (error) { /* 正好又在追加 */ }
    });
  }
  // 画面和声音的段的边界不完全对齐：停在一条小缝前面时跳过去。
  kick() {
    const v = this.video;
    if (!this.alive || v.seeking) return;
    const ranges = rangesOf(v.buffered), now = v.currentTime;
    if (!ranges.length || ranges.some((r) => now >= r[0] - 0.05 && now < r[1])) return;
    const ahead = ranges.map((r) => r[0]).find((a) => a > now && a - now < 1);
    if (ahead !== undefined) v.currentTime = ahead + 0.01;
  }
  fail(text, gone) {
    if (!this.alive || this.failed) return;
    this.failed = true;
    // 这一路没了（中转重启、空闲被收了）：不是浏览器放不了，照原样从现在的位置重连（sourceGone），不换成 360p。
    if (gone && this.opts.gone) { this.gone = true; this.opts.gone(text); }
    else if (!this.started) this.opts.fallback(text, gone); else this.opts.broken(text, gone);
  }
  seek(target) { if (this.alive) { this.needSeek = false; this.video.currentTime = Math.max(0, target); } }
  stop() {
    this.alive = false;
    clearTimeout(this.slow);
    for (const t of this.tracks) if (t.ctl) t.ctl.abort();
    for (const off of this.offs) off();
    const v = this.video;
    v.pause();
    v.defaultPlaybackRate = v.playbackRate = 1;
    v.removeAttribute("src");
    v.load();
    if (this.objectUrl) URL.revokeObjectURL(this.objectUrl);
  }
}
function playerFor(answer) {
  diagStart(answer.library || "");
  const live = answer.kind === "live";
  if (live) switching(answer.name || answer.title || answer.channel);
  if (watching) watching.player.stop();
  { const v = $("watchVideo"); v.defaultPlaybackRate = v.playbackRate = 1; }   // 直播、跟着小电视的 1×；点播的自己再设
  $("pcwin").hidden = false;
  if (answer.mode === "dash") {
    const player = new DashPlayer($("watchVideo"), answer.url, {
      say: watchSay, ended: watchEnded, start: answer.start || 0,
      meta: () => {
        const d = $("watchVideo").duration;
        if (watching && watching.player === player && isFinite(d) && d > 0) { watching.duration = d; renderPc(); }
      },
      fallback: (why) => { if (watching && watching.player === player) dashFallback(why); },
      broken: (why) => sourceGone(player, why),
      gone: (why) => sourceGone(player, why),
    });
    return player;
  }
  if (answer.mode === "vod") {
    const player = new VodPlayer($("watchVideo"), answer.url, {
      say: watchSay, ended: watchEnded, start: answer.start || 0,
      meta: () => {
        // 文件自己的时长最准（B 站信息里的时长有时差几秒、投屏历史里重播的可能没有）。
        const d = $("watchVideo").duration;
        if (watching && watching.player === player && isFinite(d) && d > 0) { watching.duration = d; renderPc(); }
      },
      fallback: () => { if (watching && watching.player === player) vodFallback(); },
      broken: () => sourceGone(player, ""),
    });
    // 片库直接放原文件的：出画面了也报一下等了多久（没有取段速度、码率）。
    if (answer.library) $("watchVideo").addEventListener("playing", () => {
      if (watching && watching.player === player) libStarted(answer.library, null, 0);
    }, { once: true });
    return player;
  }
  $("watchSlow").hidden = true;
  const player = new WatchPlayer($("watchVideo"), answer.url, {
    say: watchSay, ended: watchEnded, live, opening: answer.library ? "正在打开…" : "", prebuffer: !!answer.library,
    gone: (why) => sourceGone(player, why),
    // 离结尾还有几秒（起播、断粮时攒的不超过它）；接上一段就重画进度条上的缓冲（为缓冲停着时没有 timeupdate）。
    left: () => (watching && watching.player === player && watching.duration ? Math.max(0, watching.duration - pcPos()) : Infinity),
    fed: () => { if (watching && watching.player === player) renderPc(); },
    slow: (speed) => { if (!watching || watching.player === player) slowNote(speed); },
    notice: (text) => { if (watching && watching.player !== player) return; routeNotice(answer.name || answer.title || answer.channel, text); },
    reopen: (text) => (!watching || watching.player === player) && routeReopen(answer, text),
    line: (i) => { if (watching && watching.player === player && watching.route !== i) { watching.route = i; renderLine(); } },
    playing: (ms) => {
      if (!watching || watching.player !== player) return;
      switched();
      if (live) warmSoon();
      if (answer.library) libStarted(answer.library, player, ms);
      if (window.console && console.debug) console.debug("在电脑上看：出画面用了 " + ms + " ms");
    },
    // 暂停太久、中转那边已经往前转过了：暂停着就等按「播放」时再从这里重起（那之前不占 ffmpeg），在放就马上重起。
    gap: () => {
      if (!watching || watching.player !== player) return;
      if ($("watchVideo").paused && !player.hold) watching.stale = true; else seekRestart(pcPos(), "gap");
    },
  });
  return player;
}

// ---- 换台：上一台的画面停住，盖上台名和「正在切换…」，新的台出画面时收起 ----

function setSwitchMascot(text) {
  const m = $("pcSwitchMascot");
  if (!m) return;
  const want = !text || /切换|连接|线路|直播/.test(text) ? "player/tuning.png" : "player/loading.png";
  if (m.getAttribute("src") !== want) m.setAttribute("src", want);
}
function switching(name, text) {
  const v = $("watchVideo"), canvas = $("pcFreeze");
  const msg = text || (watching ? "正在切换…" : "正在连接…");
  $("pcSwitchName").textContent = name || "";
  $("pcSwitchText").textContent = msg;
  setSwitchMascot(msg);
  $("pcSwitch").classList.toggle("wrap", !!text);
  $("pcSwitch").hidden = false;
  watchSay("");
  // 画面停在上一台最后一帧（还在放、有画面时；MediaSource 的画面同源，能画到 canvas 上）。
  if (canvas.hidden && watching && v.readyState >= 2 && v.videoWidth) {
    try {
      canvas.width = v.videoWidth; canvas.height = v.videoHeight;
      canvas.getContext("2d").drawImage(v, 0, 0);
      canvas.hidden = false;
    } catch (error) { canvas.hidden = true; }
  }
}
function switched() {
  $("pcSwitch").hidden = true;
  $("pcRush").hidden = true;
  $("pcFreeze").hidden = true;
  setPoster("");
}

// ---- 点了马上开窗口（每一种节目都这样，playOnPc）：封面，上面写着在做什么，关掉窗口就是取消 ----
// YouTube：正在解析 YouTube…（中转问节点取地址，预取过的马上就有）→ 正在连接…（取索引）→ 缓冲中…（第一段），出画面时收起。
let opening = null;        // {n}：正在等中转回答的那一次；关窗口时清掉
let openSeq = 0;
function openingIs(n) { return !!opening && opening.n === n; }
function setPoster(url) {
  const img = $("pcPoster");
  if (!img) return;
  if (url) { if (img.getAttribute("src") !== url) img.src = url; img.hidden = false; }
  else if (!img.hidden) { img.hidden = true; img.removeAttribute("src"); }
}
function ytIdOfItem(item) {
  if (!item) return "";
  if (item.kind === "ytlive" && /^[A-Za-z0-9_-]{11}$/.test(item.id || "")) return item.id;
  if (item.site === "youtube" && /^[A-Za-z0-9_-]{11}$/.test(item.id || "")) return item.id;
  if (item.video && item.video.site === "youtube") return item.video.id || "";
  const m = String(item.url || "").match(/(?:youtu\.be\/|[?&]v=|\/shorts\/|\/live\/)([A-Za-z0-9_-]{11})/);
  return m ? m[1] : "";
}
function ytPoster(id) { return id ? "api/bili/thumb?" + new URLSearchParams({ s: "v", u: "https://i.ytimg.com/vi/" + id + "/mqdefault.jpg" }) : ""; }
let openedAt = 0;          // 点下去的时刻（performance.now）：片库起播的日志按它算等了多久
function pcOpening(item, label, poster) {
  const n = ++openSeq;
  openedAt = performance.now();
  opening = { n };
  const yt = ytIdOfItem(item) || ytIdOfCard({ art: { url: poster } }), live = item.kind === "live" || item.kind === "bililive" || item.kind === "ytlive";
  const name = label || item.title || item.channel || "";
  if (pcWantBig() && !macPipOn) pcSetBig(true, false);
  $("pcwin").hidden = false;
  if (!watching) { $("watchWhat").textContent = name || "在电脑上看"; $("watchWhat").title = name; $("watchSub").textContent = "这台电脑"; }
  switching(name, live ? "" : yt || item.site === "youtube" ? "正在解析 YouTube…" : "正在打开…");
  $("pcSwitch").classList.remove("wrap");
  const img = poster || ytPoster(yt);
  // 直播台：有后台自检取的真画面封面就先显示它（linecheck.py），出画面了照常收起。
  const cover = live ? liveCover(item.channel) : "";
  if (img && !live) { $("pcFreeze").hidden = true; setPoster(img); }
  else if (cover) { $("pcFreeze").hidden = true; setPoster(cover); }
  openingClock(n);
  return n;
}
// 等中转回答久了（YouTube 没预取过时要跑一次 yt-dlp，几秒到十几秒）：遮罩上的字后面数秒，看得出没卡住。
// 回答到了（opening 清掉或换了一次）就停。
const OPENING_COUNT_AFTER_S = 3;
function openingClock(n) {
  const base = $("pcSwitchText").textContent, t0 = Date.now();
  const timer = setInterval(() => {
    if (!openingIs(n)) { clearInterval(timer); return; }
    const s = Math.floor((Date.now() - t0) / 1000);
    if (s >= OPENING_COUNT_AFTER_S && !$("pcSwitch").hidden) $("pcSwitchText").textContent = base + " " + s + " 秒";
  }, 1000);
}
// 起播的每一步：遮罩还在时写在遮罩上，否则写在画面上的提示里。
function pcStage(text) {
  if (!$("pcSwitch").hidden) { $("pcSwitchText").textContent = text; setSwitchMascot(text); return; }
  watchSay(text);
}
// 没开成（中转说不行、网络不通）：之前在放的照旧放，什么都没在放就收起窗口。
function openFailed() {
  switched();
  if (!watching) $("pcwin").hidden = true;
}
// 不管哪种播放器，出画面了就收起遮罩和封面。
$("watchVideo").addEventListener("playing", () => { if (watching) { switched(); checkAutoSkip(); } });
$("watchVideo").addEventListener("canplay", () => {
  if (!watching) return;
  const v = $("watchVideo");
  if (v.paused && !$("pcSwitch").hidden) {
    switched();
    if (!watching.player || !watching.player.hold) watchSay("点一下画面开始播放");
  }
});

// ---- 直播台的备用线路（server/routes.py）：中转在一路里按顺序换线路，这里只把它说的话显示出来 ----
// 换台的遮罩还在时写在遮罩上（台名下面），否则写在画面上的提示里。
function routeNotice(name, text) {
  if (!$("pcSwitch").hidden) {
    // 遮罩上已经有台名：话里开头的台名不再重复。
    const shown = $("pcSwitchName").textContent;
    const msg = shown && text.startsWith(shown + " ") ? text.slice(shown.length + 1) : text;
    $("pcSwitchText").textContent = msg;
    setSwitchMascot(msg);
    $("pcSwitch").classList.add("wrap");
    return;
  }
  watchSay(text);
}
// 放了一阵断了、中转说还有别的线路：自动重开（中转把断了的线路排到最后，从下一条起）。同一个台两分钟内至多
// 重开「线路条数」次，再断就照常显示原因和「重试」。
const reopened = {};
const REOPEN_WINDOW_MS = 120000;
function routeReopen(answer, text) {
  if (!watching || watching.kind !== "live") return false;
  const id = answer.channel || "", now = Date.now(), seen = reopened[id];
  const count = seen && now - seen.at < REOPEN_WINDOW_MS ? seen.n + 1 : 1;
  if (count > Math.max(1, answer.routes || 1)) return false;
  reopened[id] = { n: count, at: now };
  switching(answer.name || answer.title || id, text || "线路断了，正在换线路…");
  setTimeout(() => { if (watching && watching.channel === answer.channel) retryWatch(); }, 300);
  return true;
}

// ---- 预热：电脑上看直播时，让中转先把上一台、下一台（和鼠标停着的台）转起来，换过去马上有画面 ----
// 中转没开预热（云端没有在电脑上看；自建看 config.toml 的 [pc] warm_channels 和内存）时 /api/state 没有 watch_warm。
const WARM_AFTER_MS = 2000;     // 一个台放了几秒以后预热它的上一台、下一台
const WARM_AGAIN_MS = 20000;    // 同一个台多久内不再问（中转那边转 30 秒）
let warmTimer = 0, warmOff = false;
const warmedAt = {};
function canWarm() {
  return !warmOff && !!(data && data.watch_warm) && !!watching && watching.mode === "direct" && watching.kind === "live";
}
function warm(ids) {
  if (!canWarm()) return;
  const now = Date.now();
  const want = ids.filter((id) => id && id !== watching.channel && !(now - (warmedAt[id] || 0) < WARM_AGAIN_MS)).slice(0, 2);
  if (!want.length) return;
  for (const id of want) warmedAt[id] = now;
  call("POST", "api/watch/warm", { viewer, channels: want }).then((answer) => { if (answer && answer.off) warmOff = true; }).catch(() => {});
}
// 正在看的台在它那一组里的上一台、下一台。
function neighbourIds() {
  if (!watching || !data) return { prev: null, next: null };
  const g = liveGroups().find((x) => x.name === watching.group && x.channels.some((c) => c.id === watching.channel))
    || data.groups.find((x) => x.channels.some((c) => c.id === watching.channel));
  return g ? liveNeighbours(g.channels.map((c) => c.id), watching.channel) : { prev: null, next: null };
}
function warmSoon() {
  clearTimeout(warmTimer);
  warmTimer = setTimeout(() => { const n = neighbourIds(); warm([n.next, n.prev]); }, WARM_AFTER_MS);
}
// 鼠标停在上一台 / 下一台的按钮上、停在直播台的卡片上（这台电脑是播放的地方时）：先转起来。
let hoverTimer = 0;
function warmOnHover(node, id) {
  const go = () => { clearTimeout(hoverTimer); hoverTimer = setTimeout(() => warm([typeof id === "function" ? id() : id]), 300); };
  node.addEventListener("mouseenter", go);
  node.addEventListener("focus", go);
  node.addEventListener("mouseleave", () => clearTimeout(hoverTimer));
}
warmOnHover($("watchPrevCh"), () => neighbourIds().prev);
warmOnHover($("watchNextCh"), () => neighbourIds().next);

// ---- 预先解析：直播页上这一组台，让中转先把跳转和主列表走一遍（不起 ffmpeg，watch.WatchService.prepare），
// 点下去起播少等几秒。只在这台电脑是播放的地方时问；同一个台 PREPARE_AGAIN_MS 内不再问（中转记的地址 10 分钟内有效）。
// 先后：鼠标停着的台（停 300 毫秒）、窗口里看得见的台、这一组其余的台；中转一轮只解析前 12 个（watch.PREPARE_ROUND），
// 回答里 ids 是这一轮做了的，later 是排不上的——过 PREPARE_NEXT_MS 再要下一轮；源站慢（slow）时隔久一点。
const PREPARE_AGAIN_MS = 240000, PREPARE_RETRY_MS = 8000, PREPARE_NEXT_MS = 8000, PREPARE_SLOW_MS = 60000, PREPARE_HOVER_MS = 300;
const preparedAt = {}, prepareAskedAt = {};
let prepareTimer = 0, prepareHover = 0;
// 直播格子里现在看得见的台（按页面上的先后）。
function visibleChannelIds() {
  const h = window.innerHeight, w = window.innerWidth, ids = [];
  for (const node of $("channels").querySelectorAll('[data-k^="ch-"]')) {
    const r = node.getBoundingClientRect();
    if (r.bottom <= 0 || r.top >= h || r.right <= 0 || r.left >= w || !r.width) continue;
    ids.push(node.dataset.k.slice(3));
  }
  return ids;
}
function prepareGroupSoon(hover, wait) {
  clearTimeout(prepareTimer);
  prepareTimer = setTimeout(() => {
    if (route !== "live" || document.hidden || !data || !data.watch || isGuest() || currentTarget() !== PC) return;
    const g = shownGroup();
    const now = Date.now();
    const todo = (id) => !isRelay(id) && id !== "cast" && !(now - (preparedAt[id] || 0) < PREPARE_AGAIN_MS);
    const ids = (g ? g.channels : []).map((c) => c.id).filter(todo);
    // 刚发出去、还没回答做了的（PREPARE_RETRY_MS 内）先不再要；鼠标停着的那个不管这个，排第一个。
    const first = hover && ids.includes(hover) ? [hover] : [];
    const group = ids.filter((id) => !(now - (prepareAskedAt[id] || 0) < PREPARE_RETRY_MS));
    const visible = visibleChannelIds().filter((id) => group.includes(id));
    const want = [...new Set([...first, ...visible, ...group])].slice(0, 40);
    if (!want.length) return;
    for (const id of want) prepareAskedAt[id] = now;
    call("POST", "api/watch/prepare", { channels: want, visible: visible.slice(0, 40), hover: first[0] || null }).then((answer) => {
      if (!answer || !answer.ok) return;
      for (const id of answer.ids || []) preparedAt[id] = Date.now();
      if (answer.later > 0) prepareGroupSoon(null, answer.slow ? PREPARE_SLOW_MS : PREPARE_NEXT_MS);
    }).catch(() => {});
  }, wait || 400);
}
// 鼠标停在一个直播台上：它排第一个。滚动停下以后：按新看得见的那些再排一次。
$("channels").addEventListener("mouseover", (event) => {
  const card = event.target.closest && event.target.closest('[data-k^="ch-"]');
  if (!card || isRelay(card.dataset.k.slice(3))) return;
  clearTimeout(prepareHover);
  prepareHover = setTimeout(() => prepareGroupSoon(card.dataset.k.slice(3), 1), PREPARE_HOVER_MS);
});
$("channels").addEventListener("mouseout", () => clearTimeout(prepareHover));
addEventListener("scroll", () => { if (route === "live") prepareGroupSoon(); }, { capture: true, passive: true });

// ---- 视频里的位置、跳转 ----

function pcPos() {
  if (!watching) return 0;
  if (watching.seeking != null) return watching.seeking;
  const p = watching.player, v = $("watchVideo");
  if (p && p.vod) return (p.ready && !p.needSeek) ? v.currentTime : watching.start || 0;      // 点播：就是 currentTime
  if (!p || p.origin == null || !p.started) return watching.start || 0;
  const pos = Math.max(0, (watching.start || 0) + v.currentTime - p.origin);
  return watching.duration ? Math.min(watching.duration, pos) : pos;
}
let seekTimer = 0;
// 跳到 target 秒：缓冲里有就直接跳，没有就让中转从那里重起一路（拖动时停手一会儿才发）。
function pcSeek(target, now) {
  playDiag.moved = performance.now();
  if (!watching || !watching.seekable) return;
  const dur = watching.duration;
  target = Math.max(0, dur ? Math.min(target, dur - 3) : target);
  const p = watching.player, v = $("watchVideo");
  if (p && p.vod && !p.failed) {
    // 点播：浏览器自己去取那一段（中转转发 Range），不用重起什么。
    clearTimeout(seekTimer);
    watching.seeking = null;
    hideUpNext();
    if (p.ready) p.seek(target); else p.at = target;
    renderPc();
    return;
  }
  if (p && p.origin != null && p.started && watching.seeking == null) {
    const t = target - watching.start + p.origin, b = v.buffered;
    for (let i = 0; i < b.length; i++) {
      if (t >= b.start(i) && t <= b.end(i) - 1) { v.currentTime = t; renderPc(); return; }
    }
  }
  watching.seeking = target;
  renderPc();
  clearTimeout(seekTimer);
  seekTimer = setTimeout(() => seekRestart(target), now ? 0 : 450);
}
// why：为什么重起（中转记进日志，「偶尔卡一下、跳一下」查得出是谁起的）：seek 拖动、快进快退、点了某一秒；gap 中转的
// 窗口里已经没有要的那一段了；stale 暂停太久中转往前转过了；retry 点了重试；start 从头放。
async function seekRestart(target, why) {
  if (!watching) return;
  if (watching.player.vod && !watching.player.failed) { pcSeek(target); return; }
  clearTimeout(seekTimer);
  watching.seeking = target;
  hideUpNext();
  renderPc();
  watchSay("跳转中…");
  // 点播的播放器坏了（地址过期、这一路被收了）才会走到这里：同一路也要换一个新的播放器（again）。
  const again = !!watching.player.vod;
  const ok = watching.mode === "direct"
    ? await startDirect(Object.assign({}, watching.again, { start: Math.round(target * 10) / 10, why: why || "seek" }), { group: watching.group, seek: true, again, hls: watching.hls })
    : await startWatch(false, true, Math.round(target * 10) / 10, watching.hls);
  if (!ok && watching) { watching.seeking = null; watchSay(""); renderPc(); }
}
// 进度条上显示的位置：拖着、连按方向键时是要去的地方（watching.preview，还没真跳），否则是 pcPos。
function pcShown() { return watching && watching.preview != null ? watching.preview : pcPos(); }
// 快进快退（← →、按钮）：连按时只记目标、只动进度条和时间，每 SEEK_EVERY_MS 至多真跳一次（只跳最后那个目标）：
// 点播每跳一次浏览器就掐掉在取的、另开一个 Range 请求，按住方向键一秒三十次会把中转和上游堵住。
const SEEK_EVERY_MS = 250;
let skipTimer = 0, skipAt = 0;
function pcSkip(delta) {
  if (!watching || !watching.seekable) return;
  const dur = watching.duration;
  let target = Math.max(0, pcShown() + delta);
  if (dur) target = Math.min(target, Math.max(0, dur - 3));
  watching.preview = target;
  seekPreview(target, true);
  clearTimeout(skipTimer);
  skipTimer = setTimeout(pcSkipNow, Math.max(0, SEEK_EVERY_MS - (performance.now() - skipAt)));
}
function pcSkipNow() {
  clearTimeout(skipTimer);
  if (!watching || watching.preview == null) return;
  const target = watching.preview;
  watching.preview = null;
  skipAt = performance.now();
  pcSeek(target);
}
// 拖动、连按时只改进度条、时间和气泡（下一帧画一次），不走整个 renderPc。tip：气泡跟着滑块（键盘时）。
function seekPreviewBucket(sec, duration) {
  const dur = Number.isFinite(duration) && duration > 0 ? duration : 0;
  let t = Number.isFinite(sec) && sec > 0 ? sec : 0;
  if (dur > 0) t = Math.min(t, Math.max(0, dur - 1));
  const step = dur > 7200 ? 15 : dur > 1800 ? 10 : 5;
  return Math.round(t / step) * step;
}
function seekTipLeft(x, width, tipWidth) {
  const w = Number.isFinite(width) && width > 0 ? width : 0;
  const half = Math.max(24, (Number.isFinite(tipWidth) && tipWidth > 0 ? tipWidth : 48) / 2);
  if (w <= half * 2) return w / 2;
  return Math.min(w - half, Math.max(half, x));
}
function formatBytes(bytes) {
  const b = Number(bytes) || 0;
  if (b <= 0) return "—";
  if (b >= 1024 * 1024 * 1024) return (b / (1024 * 1024 * 1024)).toFixed(b >= 10 * 1024 * 1024 * 1024 ? 1 : 2) + " GB";
  if (b >= 1024 * 1024) return (b / (1024 * 1024)).toFixed(1) + " MB";
  if (b >= 1024) return Math.round(b / 1024) + " KB";
  return Math.round(b) + " B";
}
function formatBitrate(bps) {
  const b = Number(bps) || 0;
  if (b <= 0) return "";
  if (b >= 1000 * 1000) return (b / (1000 * 1000)).toFixed(b >= 10 * 1000 * 1000 ? 1 : 2) + " Mbps";
  return Math.round(b / 1000) + " kbps";
}
function mediaTechBadges(d) {
  if (!d || !d.ok) return [];
  const v = d.video || {}, badges = [];
  if (v.resolution) badges.push({ text: v.resolution, cls: "res" });
  if (v.codec) badges.push({ text: String(v.codec).toUpperCase(), cls: "" });
  if (v.hdr) badges.push({ text: v.hdr, cls: "hdr" });
  if (v.bit_depth && v.bit_depth > 8) badges.push({ text: v.bit_depth + "-bit", cls: "" });
  if (v.fps && v.fps > 0) badges.push({ text: v.fps + " fps", cls: "" });
  const br = formatBitrate(d.bitrate);
  if (br) badges.push({ text: (d.bitrate_estimated ? "≈" : "") + br, cls: "" });
  if (d.size > 0) badges.push({ text: formatBytes(d.size), cls: "" });
  const a0 = (d.audios || [])[0];
  if (a0 && a0.label) badges.push({ text: a0.label, cls: "" });
  return badges;
}
function pcLibraryId() {
  const id = watching && watching.again && watching.again.library && watching.again.id;
  return typeof id === "string" && /^[0-9a-f]{16}$/.test(id) ? id : "";
}
let pcPreviewTimer = 0, pcPreviewWant = "";
const pcPreviewCache = new Map();
function pcPreviewHideImg() {
  const img = $("pcTipImg"), bubble = $("pcTip");
  if (img) { img.hidden = true; img.removeAttribute("src"); }
  if (bubble) bubble.classList.remove("has-img");
}
function pcPreviewUpdate(at, xPos) {
  const bubble = $("pcTip"), img = $("pcTipImg"), bar = $("pcSeek"), timeEl = $("pcTipTime");
  if (!bubble || !bar) return;
  const dur = watching ? watching.duration || 0 : 0;
  const activeCh = activeChapterAt(pcChapters, at);
  const tipLabel = clock(at) + (activeCh && activeCh.title ? " · " + activeCh.title : "");
  if (timeEl) timeEl.textContent = tipLabel;
  else bubble.textContent = tipLabel;
  const iid = pcLibraryId();
  if (!iid || !dur) {
    pcPreviewWant = "";
    clearTimeout(pcPreviewTimer);
    pcPreviewHideImg();
    bubble.style.left = seekTipLeft(xPos, bar.clientWidth, bubble.offsetWidth) + "px";
    return;
  }
  const bucket = seekPreviewBucket(at, dur);
  const url = `api/library/preview/${iid}?t=${bucket}`;
  let bucketMap = pcPreviewCache.get(iid);
  if (!bucketMap) { bucketMap = new Map(); pcPreviewCache.set(iid, bucketMap); }
  const cached = bucketMap.get(bucket);
  const place = () => { bubble.style.left = seekTipLeft(xPos, bar.clientWidth, bubble.offsetWidth) + "px"; };
  if (cached === "ok" && img) {
    clearTimeout(pcPreviewTimer);
    pcPreviewWant = url;
    if (img.getAttribute("src") !== url) img.src = url;
    img.hidden = false;
    bubble.classList.add("has-img");
    place();
    return;
  }
  if (cached === "fail") {
    clearTimeout(pcPreviewTimer);
    pcPreviewWant = "";
    pcPreviewHideImg();
    place();
    return;
  }
  place();
  if (pcPreviewWant === url) return;
  pcPreviewWant = url;
  clearTimeout(pcPreviewTimer);
  pcPreviewTimer = setTimeout(() => {
    if (!watching || pcLibraryId() !== iid || pcPreviewWant !== url) return;
    const probe = new Image();
    probe.onload = () => {
      bucketMap.set(bucket, "ok");
      if (pcPreviewWant === url && img && !bubble.hidden) {
        img.src = url;
        img.hidden = false;
        bubble.classList.add("has-img");
        bubble.style.left = seekTipLeft(xPos, bar.clientWidth, bubble.offsetWidth) + "px";
      }
    };
    probe.onerror = () => {
      bucketMap.set(bucket, "fail");
      if (pcPreviewWant === url) { pcPreviewHideImg(); place(); }
    };
    probe.src = url;
  }, 120);
}
let previewFrame = 0, tipTimer = 0;
function seekPreview(pos, tip) {
  if (previewFrame) return;
  previewFrame = requestAnimationFrame(() => {
    previewFrame = 0;
    if (!watching) return;
    const at = watching.preview != null ? watching.preview : pos, dur = watching.duration || 0;
    const frac = dur ? Math.min(1, Math.max(0, at / dur)) : 0;
    $("pcCur").style.width = (frac * 100).toFixed(2) + "%";
    $("pcKnob").style.left = (frac * 100).toFixed(2) + "%";
    $("pcTime").textContent = clock(at) + (dur ? " / " + clock(dur) : "");
    if (!tip) return;
    const bubble = $("pcTip"), bar = $("pcSeek");
    bubble.hidden = false;
    pcPreviewUpdate(at, frac * bar.clientWidth);
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => { if (!$("pcSeek").classList.contains("drag")) { bubble.hidden = true; pcPreviewHideImg(); } }, 900);
  });
}

// ---- 进度（电脑上看的，和小电视的分开记） ----

function pcBody(extra) {
  const body = { viewer, sid: watching.sid, position: Math.round(pcPos() * 10) / 10 };
  // 片库的视频中转不知道多长：报文件自己的时长（继续观看的进度条、看完了没有）。
  if (watching.again && watching.again.library && watching.duration) body.duration = Math.round(watching.duration * 10) / 10;
  return Object.assign(body, extra || {});
}
function pcTracked() { return watching && watching.mode === "direct" && watching.kind === "video" && watching.seeking == null && watching.player.started; }
function pcReport(extra) {
  if (!pcTracked()) return Promise.resolve();
  pcReported = Date.now();
  return call("POST", "api/watch/progress", pcBody(extra)).catch(() => {});
}
let pcReported = 0;
setInterval(() => {
  if (!pcTracked()) return;
  // 点播暂停着时浏览器不取数据：每分钟报一次，中转知道这一路还有人看（vod.py 的 IDLE_S）。
  if (!$("watchVideo").paused || (watching.player.vod && Date.now() - pcReported > 60000)) pcReport();
}, PC_REPORT_MS);
// 关页面、刷新：最后看到的地方也记下（keepalive，页面没了请求照样发出去）。
addEventListener("pagehide", () => {
  if (!pcTracked()) return;
  try {
    fetch("api/watch/stop", { method: "POST", credentials: "same-origin", keepalive: true,
                               headers: { "Content-Type": "application/json" }, body: JSON.stringify(pcBody()) });
  } catch (error) { /* 关页面时发不出去也只是少记几秒 */ }
});

// ---- 选集、下一集 ----

function partReq(n) {
  if (!watching) return null;
  if (watching.again && watching.again.library && watching.parts) {
    const item = watching.parts.items[n - 1];
    return item ? { library: item.id } : null;
  }
  if (/^(up|sr|fv)\d\d$/.test(watching.channel)) return { channel: watching.channel, episode: n };
  if (watching.video) return { video: watching.video, part: n };
  return null;
}
function partWord(n) {
  const parts = watching && watching.parts, kind = parts ? parts.kind : "";
  if (kind === "library") {
    // 片库的剧集：真实的季、集号（服务器给的 label，library.play_parts），从不拿列表里的位置 n 当集号。
    const item = parts.items.find((x) => x.n === n);
    return item ? item.label : "";
  }
  return kind === "pages" ? "P" + n : kind === "up" ? "第 " + n + " 个" : "第 " + n + " 集";
}
// ---- 片库剧集的上一集 / 下一集（tests/console_libver_test.mjs 截出这一段单独测）----
// items 是这个版本这一季的各集（library.play_parts：按真实集号排好，认不出集号的 ep 是 null、排在最后），cur 是正在放
// 的那一项。下一集（step 1）/ 上一集（-1）只在认出集号、能放的里面走，同一集的别的版本、别的版本、别的季都不进来；
// 中间缺了集时 note 说一声（「第 4 集缺失，下一集为第 5 集」）。没有时 null。
function libStep(items, cur, step) {
  if (!cur || cur.ep == null) return null;
  const eps = items.filter((x) => x.ep != null).sort((a, b) => a.ep - b.ep);
  let i = eps.findIndex((x) => x.n === cur.n);
  if (i < 0) return null;
  for (i += step; i >= 0 && i < eps.length; i += step) if (eps[i].playable !== false) return { item: eps[i], note: libGap(cur.ep, eps[i].ep) };
  return null;
}
function libGap(here, there) {
  if (here == null || there == null) return "";
  const lo = Math.min(here, there), hi = Math.max(here, there);
  if (hi - lo <= 1) return "";
  return (hi - lo === 2 ? "第 " + (lo + 1) + " 集" : "第 " + (lo + 1) + "–" + (hi - 1) + " 集") + "缺失，" + (there > here ? "下一集" : "上一集") + "为第 " + there + " 集";
}
// 左上角写的：「第 3 集 / 已收录 22 集」（这个版本这一季实际有的不同集数，不是最大集号、不是文件数）。
function libWhere(parts) {
  const cur = parts.items.find((x) => x.n === parts.current);
  return (cur ? cur.label : "") + " / 已收录 " + parts.count + " 集";
}
// ---- 片库剧集的纯函数到此 ----
function nextPart() {
  if (!watching || watching.mode !== "direct" || !watching.parts) return null;
  const items = watching.parts.items, cur = watching.parts.current;
  if (watching.parts.kind === "library") {
    const found = libStep(items, items.find((x) => x.n === cur), 1);
    return found ? { n: found.item.n, title: found.item.label, body: partReq(found.item.n), note: found.note } : null;
  }
  if (!cur || cur >= items.length) return null;
  const item = items[cur];
  return { n: item.n, title: item.title, body: partReq(item.n) };
}
async function playPart(n, note) {
  if (!watching || watching.busy) return;
  const body = partReq(n);
  if (!body) return;
  hideUpNext();
  closeParts();
  switching(watching.name || watching.channel, note || "正在换到" + partWord(n) + "…");
  if (note) toast(note);
  pcReport().catch(() => {});
  startDirect(body, { group: watching.group });
}
// 播放器的选集里点了别的版本的一集：换到那个文件（那个版本成了现在放的版本，上一集 / 下一集跟着它走）。
async function playLibFile(id, label) {
  if (!watching || watching.busy) return;
  hideUpNext();
  closeParts();
  switching(watching.name || watching.channel, "正在换到" + (label || "这一集") + "…");
  pcReport().catch(() => {});
  startDirect({ library: id }, { group: watching.group });
}
let pcPartsSig = "";
function openParts() {
  if (!watching || !watching.parts) return;
  closeMenu();
  const box = $("pcParts"), list = $("pcPartsList"), parts = watching.parts;
  $("pcPartsName").textContent = parts.name || watching.name || "选集";
  if (parts.kind === "library") {
    const next = nextPart();
    const nextId = next && next.body && next.body.library ? next.body.library : "";
    if (nextId && watching.prereadNext !== nextId) {
      watching.prereadNext = nextId;
      libPreread({ id: nextId });
    }
    libPartsFill(parts);
    return libPartsShow(box, list);
  }
  $("pcPartsVers").hidden = true;
  const seen = parts.items.filter((x) => x.watched).length;
  $("pcPartsSub").textContent = "共 " + parts.items.length + (parts.kind === "pages" ? " P" : parts.kind === "up" ? " 个视频" : " 集")
    + (seen ? " · 电脑上看完 " + seen : "") + " · 正在放" + partWord(parts.current);
  const sig = JSON.stringify([watching.sid, parts.kind, parts.current, parts.items.length, seen]);
  if (sig !== pcPartsSig || !list.childElementCount) {
    pcPartsSig = sig;
    const frag = document.createDocumentFragment();
    for (const item of parts.items) {
      const row = el("button", "pcpart" + (item.n === parts.current ? " cur" : "") + (item.watched ? " seen" : ""));
      row.dataset.part = item.n;
      row.setAttribute("aria-current", item.n === parts.current ? "true" : "false");
      // 片库的剧集：每集自己的封面（截的一帧）当缩略图，左上角是第几集；别的（B 站、YouTube）照旧只有号。
      const num = parts.kind === "pages" ? "P" + item.n : item.n;
      const lead = item.art ? `<span class="th"><img src="${esc(item.art)}" alt="" loading="lazy" decoding="async"><i>${num}</i></span>` : `<span class="n">${num}</span>`;
      if (item.art) row.classList.add("withth");
      row.innerHTML = lead + `<span class="t">${esc(item.title || partWord(item.n))}</span>`
        + `<span class="d">${item.watched ? ic("check", 14) : ""}${item.duration ? clock(item.duration) : ""}</span>`;
      row.setAttribute("aria-label", partWord(item.n) + " " + (item.title || "") + (item.watched ? "，看完了" : "") + (item.n === parts.current ? "，正在放" : ""));
      row.onclick = () => { if (item.n === parts.current) closeParts(); else playPart(item.n); };
      frag.appendChild(row);
    }
    list.replaceChildren(frag);
  }
  libPartsShow(box, list);
}
function libPartsShow(box, list) {
  box.hidden = false;
  $("pcResume").hidden = true;
  if (!$("pcwin").classList.contains("big") && !pcIsFull()) pcLayoutSoon();
  requestAnimationFrame(() => {
    const cur = list.querySelector(".cur") || list.firstChild;
    if (!cur) return;
    list.scrollTop = Math.max(0, cur.offsetTop - (list.clientHeight - cur.offsetHeight) / 2);
    cur.focus({ preventScroll: true });
  });
  pcActive();
}
// 片库剧集的选集：上面是版本（只换列表，不打断正在放的；点了某一集才换到那个版本的文件），下面是那个版本这一季
// 的各集，写真实集号；正在放的高亮；认不出集号的写名字和「集号未知」，能点着放，但不进上一集 / 下一集。
function libPartsFill(parts) {
  const list = $("pcPartsList"), vers = $("pcPartsVers");
  const views = [{ key: parts.version, label: parts.label, count: parts.count, items: parts.items, mine: true }]
    .concat((parts.others || []).map((o) => Object.assign({ mine: false }, o)));
  const view = views.find((v) => v.key === parts.view) || views[0];
  vers.hidden = views.length < 2;
  const vFrag = document.createDocumentFragment();
  for (const v of views) {
    const b = el("button", "", (v.label || "版本") + " · " + v.count + " 集");
    b.type = "button";
    b.setAttribute("aria-pressed", String(v === view));
    if (v.mine) b.title = "正在放的版本";
    b.onclick = () => { parts.view = v.key; libPartsFill(parts); requestAnimationFrame(() => { const c = list.querySelector(".cur") || list.firstChild; if (c) c.focus({ preventScroll: true }); }); };
    vFrag.appendChild(b);
  }
  vers.replaceChildren(vFrag);
  const seen = view.items.filter((x) => x.watched).length;
  const here = parts.items.find((x) => x.n === parts.current);
  $("pcPartsSub").textContent = (views.length > 1 ? (view.label || "版本") + " · " : "") + "已收录 " + view.count + " 集"
    + (seen ? " · 电脑上看完 " + seen : "") + (view.mine ? " · 正在放" + (here ? here.label : "") : " · 点一集换到这个版本");
  const sig = JSON.stringify([watching && watching.sid, "library", view.key || parts.version || "", parts.current, view.items.length, seen]);
  if (sig === pcPartsSig && list.childElementCount) return;
  pcPartsSig = sig;
  const frag = document.createDocumentFragment();
  for (const item of view.items) {
    const cur = view.mine && item.n === parts.current;
    const row = el("button", "pcpart" + (cur ? " cur" : "") + (item.watched ? " seen" : "") + (item.playable === false ? " dead" : ""));
    row.setAttribute("aria-current", cur ? "true" : "false");
    const num = item.ep != null ? item.ep : "?";
    const lead = item.art ? `<span class="th"><img src="${esc(item.art)}" alt="" loading="lazy" decoding="async"><i>${num}</i></span>` : `<span class="n">${num}</span>`;
    if (item.art) row.classList.add("withth");
    const extra = [item.ep == null ? "集号未知" : "", item.choices > 1 ? item.choices + " 个候选，待确认" : "", item.playable === false ? "放不了" : ""].filter(Boolean).join(" · ");
    const name = item.ep == null ? (item.title || "集号未知") : item.label + (item.title && item.title !== item.label ? " · " + item.title : "");
    row.innerHTML = lead + `<span class="t">${esc(name)}${extra ? `<small>${esc(extra)}</small>` : ""}</span>`
      + `<span class="d">${item.watched ? ic("check", 14) : ""}</span>`;
    row.setAttribute("aria-label", name + (extra ? "，" + extra : "") + (item.watched ? "，看完了" : "") + (cur ? "，正在放" : ""));
    row.disabled = item.playable === false;
    row.onclick = () => { if (cur) closeParts(); else if (view.mine) playPart(item.n); else playLibFile(item.id, (view.label ? view.label + " " : "") + item.label); };
    frag.appendChild(row);
  }
  list.replaceChildren(frag);
}
function closeParts() {
  if ($("pcParts").hidden) return;
  const had = $("pcParts").contains(document.activeElement);
  $("pcParts").hidden = true;
  if (!$("pcwin").classList.contains("big") && !pcIsFull()) pcLayoutSoon();
  if (had) $("pcPartsBtn").focus({ preventScroll: true });
}

// 放完以后的画面：左右两个封面（左「上一个」、右「下一个」；没有上一个时左边放第二个推荐），中间「重播」，倒数
// UPNEXT_S 秒自动放右边那个，可以马上放或取消。选项是 {label, title, art, go}（endChoices 给）。
// ---- 「放完以后」的纯函数（tests/console_end_test.mjs 单独取出来测）
// 一排卡片里正在放的是第 i 个：下一个是 i+1；上一个是 i-1，没有时用 i+2（左边也放一个推荐）。
function endNeighbours(list, i) {
  if (!Array.isArray(list) || i < 0 || i >= list.length) return { prev: null, next: null, prevIsBack: false };
  const next = list[i + 1] || null;
  const back = i > 0 ? list[i - 1] : null;
  return { next, prev: back || (next ? list[i + 2] || null : null), prevIsBack: !!back };
}
// ---- 「放完以后」的纯函数到此
let upNext = null;
function endCard(id, choice, label) {
  const card = $(id);
  card.hidden = !choice;
  if (!choice) return;
  card.querySelector(".art").style.backgroundImage = choice.art ? `url("${choice.art.replace(/"/g, "%22")}")` : "";
  card.querySelector("small").textContent = label || choice.label || "";
  card.querySelector("b").textContent = choice.title || "";
  card.setAttribute("aria-label", (label || choice.label || "") + "：" + (choice.title || ""));
  card.onclick = () => { hideUpNext(); choice.go(); };
}
function showEnd(prev, next, opts) {
  const outro = !!(opts && opts.outro);
  hideUpNext();
  const box = $("pcUpNext");
  box.classList.toggle("upnext-card", outro);
  box.setAttribute("aria-label", outro ? "即将播放下一集" : "放完了");
  endCard("pcEndPrev", outro ? null : prev, prev && prev.label);
  endCard("pcEndNext", next, next ? (outro ? "即将播放 · " : "接下来 · ") + (next.label || "下一个") : "");
  $("pcEndCount").hidden = !next;
  $("pcEndActs").hidden = !next;
  $("pcUpNextKick").textContent = outro ? "秒后播放下一集" : "秒后播放下一个";
  box.hidden = false;
  let left = UPNEXT_S;
  const ring = $("pcUpNextRing");
  const draw = () => { $("pcUpNextN").textContent = left; ring.style.strokeDashoffset = String(106.8 * (1 - left / UPNEXT_S)); };
  ring.style.transition = "none"; draw(); void ring.getBoundingClientRect(); ring.style.transition = "";
  upNext = { next, outro, timer: next ? setInterval(() => {
    left -= 1;
    if (left <= 0) { hideUpNext(); next.go(); return; }
    draw();
  }, 1000) : 0 };
  pcActive();
  if (!outro) (next ? $("pcEndNext") : $("pcEndReplay")).focus({ preventScroll: true });
}
// 片尾自动切集：右下角玻璃浮动倒计时卡（不遮挡全屏画面，可立即播放或取消）。
function showUpNext(next) { showEnd(null, partChoice(next, "下一集"), { outro: true }); }
function hideUpNext() {
  if (upNext && upNext.timer) clearInterval(upNext.timer);
  upNext = null;
  const box = $("pcUpNext");
  box.hidden = true;
  box.classList.remove("upnext-card");
}
function partChoice(part, label) {
  if (!part) return null;
  const item = watching && watching.parts ? watching.parts.items.find((x) => x.n === part.n) : null;
  // B 站多 P 的各 P 没有自己的封面：用这个视频的（从卡片点开时那张卡片的封面）。片库缺集时标签上写缺了哪几集。
  return { label: part.note ? label + " · " + part.note : label, title: part.title || partWord(part.n), art: (item && item.art) || currentArt(), go: () => playPart(part.n, part.note) };
}
function currentArt() {
  const x = watching && watching.item && playCtx.current && playCtx.current.play === watching.item ? playCtx.current : null;
  return (x && x.art && x.art.url) || "";
}
// 从一排卡片点开的：这一排里的上一个、下一个（不是从卡片点开的、或者换过别的节目时没有）。
function rowNeighbours() {
  const w = watching;
  const i = w && w.item ? playCtx.list.indexOf(playCtx.current) : -1;
  return i >= 0 && playCtx.current && playCtx.current.play === w.item ? endNeighbours(playCtx.list, i) : null;
}
// 卡片（ITEMS 里的一项）→ 选项：在这台电脑上放，接着记住是从哪一排来的（再放完时接着往下）。
function itemChoice(x, label) {
  return x ? { label, title: x.title, art: x.art && x.art.url, go: () => { playCtx.current = x; playOnPc(x.play, x.title, x.art && x.art.url); } } : null;
}
// 点开的那个节目在哪一排（data-play 卡片的兄弟们），放完时按它找上一个、下一个。
const playCtx = { list: [], current: null };
function rememberRow(card) {
  const box = card && card.parentElement;
  const ids = box ? [...box.querySelectorAll(":scope > [data-play]")].map((c) => c.dataset.play) : [];
  playCtx.list = ids.map((id) => ITEMS[id]).filter(Boolean);
  playCtx.current = ITEMS[card.dataset.play] || null;
}
// 放完以后左右放什么：选集的上一集 / 下一集；从一排卡片点开的，那一排的上一个 / 下一个；UP 主台的下一个；
// B 站视频再不行就用 B 站的相关推荐（/api/bili/related）。
async function endChoices() {
  const w = watching;
  if (!w) return {};
  const row = rowNeighbours();
  if (w.parts && w.parts.kind === "library") {
    // 片库的剧集：只在这个版本这一季里接着放；最后一集放完了就停（不跳到别的版本、别的季、这一排的下一个）。
    const np = nextPart(), pp = prevPart();
    return { next: np ? partChoice(np, "下一集") : null, prev: pp ? partChoice(pp, "上一集") : null };
  }
  if (w.parts && w.parts.items.length > 1) {
    const np = nextPart(), pp = prevPart();
    // 第一集没有上一集：左边放这一排的下一个视频（也可以看）；最后一集放完了就接着这一排往下。
    const prev = pp ? partChoice(pp, "上一集") : row && row.next ? itemChoice(row.next, "也可以看") : null;
    if (np) return { next: partChoice(np, "下一集"), prev };
    if (row && row.next) return { next: itemChoice(row.next, "下一个"), prev: pp ? partChoice(pp, "上一集") : null };
    return { next: null, prev };
  }
  if (row && row.next) return { next: itemChoice(row.next, "下一个"), prev: itemChoice(row.prev, row.prevIsBack ? "上一个" : "也可以看") };
  if (pcStepUp()) {
    return { next: { label: "下一个", title: (w.name || "这个 UP 主") + " 的下一个视频", art: "",
                     go: () => startDirect({ channel: w.channel, step: 1 }, { group: w.group }) } };
  }
  const bv = w.video && w.video.site === "bilibili" && /^BV[0-9A-Za-z]{10}$/.test(w.video.id) ? w.video.id : "";
  if (bv) {
    try {
      const answer = await call("GET", "api/bili/related?bvid=" + bv);
      const items = answer && answer.ok ? answer.items.filter((x) => !(x.play && x.play.url && x.play.url.endsWith(bv))) : [];
      items.forEach((x) => { ITEMS[x.id] = x; });
      if (items.length) {
        playCtx.list = items; playCtx.current = null;
        return { next: itemChoice(items[0], "推荐"), prev: itemChoice(items[1], "也可以看") };
      }
    } catch (_) { /* 取不到推荐：只有重播 */ }
  }
  return {};
}
$("pcUpNextGo").onclick = () => { if (upNext && upNext.next) { const n = upNext.next; hideUpNext(); n.go(); } };
$("pcUpNextStop").onclick = () => {
  if (upNext && upNext.outro) { hideUpNext(); return; }
  if (upNext && upNext.timer) clearInterval(upNext.timer);
  if (upNext) upNext.timer = 0;
  $("pcEndCount").hidden = true; $("pcEndActs").hidden = true;
  watchSay("放完了", false);
};
$("pcEndReplay").onclick = () => { hideUpNext(); seekRestart(0, "start"); };

// 一个视频放完了：电脑上记「看完了」，有下一集就倒数着放下一集；片源半路断了时可以从断的地方重试。
function watchEnded() {
  if (!watching) return;
  if (watching.kind === "live") { watchSay("直播断了", false, true); return; }
  const pos = pcPos(), dur = watching.duration;
  // 离结尾还远就「放完了」：中转那边的一路半路停了，和这一路没了一样从这里重连（sourceGone）。
  if (dur && pos < dur - 30) { sourceGone(watching.player, ""); return; }
  if (watching.mode !== "direct") { watchSay("这一段放完了", false, true); return; }
  pcReport({ ended: true, position: dur || pos });
  if (watching.parts) {
    const cur = watching.parts.items[watching.parts.current - 1];
    if (cur) cur.watched = true;
  }
  const sid = watching.sid;
  renderPc();
  endChoices().then(({ prev, next }) => {
    if (!watching || watching.sid !== sid) return;     // 等推荐时已经换了别的
    if (!next && watching.parts && watching.parts.kind === "library") watchSay("当前版本已播放完毕", false);
    else if (!next && !prev && watching.parts) watchSay("全部放完了", false);
    showEnd(prev || null, next || null);
  });
}

// ---- 控制条 ----

function renderPc() {
  if (!watching) return;
  const v = $("watchVideo"), live = watching.kind === "live", dur = watching.duration || 0, pos = pcShown();
  const seekable = !!watching.seekable;
  $("pcLive").hidden = !live;
  $("pcTime").hidden = live;
  if (!live) $("pcTime").textContent = clock(pos) + (dur ? " / " + clock(dur) : "");
  const bar = $("pcSeek");
  bar.classList.toggle("off", !seekable || !dur);
  bar.hidden = live;
  const frac = dur ? Math.min(1, pos / dur) : 0;
  $("pcCur").style.width = (frac * 100).toFixed(2) + "%";
  $("pcKnob").style.left = (frac * 100).toFixed(2) + "%";
  let buf = 0;
  const p = watching.player;
  if (dur && p && p.vod && v.buffered.length && watching.seeking == null && watching.preview == null) {
    // 点播：现在的位置所在的那一段缓冲（跳过以后前面的缓冲不算）。
    for (let i = 0; i < v.buffered.length; i++) {
      if (v.buffered.start(i) <= pos + 0.5 && v.buffered.end(i) >= pos) buf = Math.min(1, v.buffered.end(i) / dur);
    }
  } else if (dur && p && p.origin != null && p.started && v.buffered.length && watching.seeking == null) {
    buf = Math.min(1, Math.max(0, (watching.start + v.buffered.end(v.buffered.length - 1) - p.origin) / dur));
  }
  $("pcBuf").style.width = (Math.max(buf, frac) * 100).toFixed(2) + "%";
  bar.setAttribute("aria-valuemax", String(Math.round(dur)));
  bar.setAttribute("aria-valuenow", String(Math.round(pos)));
  bar.setAttribute("aria-valuetext", clock(pos) + (dur ? " / " + clock(dur) : ""));
  const paused = pcPaused();
  const pp = $("pcPlay");
  if (pp.dataset.state !== String(paused)) {
    pp.dataset.state = String(paused);
    pp.innerHTML = ic(paused ? "play" : "pause", 20);
    pp.setAttribute("aria-label", paused ? "播放" : "暂停");
    pp.title = paused ? "播放（空格 / K）" : "暂停（空格 / K）";
  }
  $("pcBack").hidden = $("pcFwd").hidden = !seekable;
  maybePrereadNext(pos, dur);
  const next = nextPart();
  const stepUp = watching.mode === "direct" && watching.kind === "video" && /^up\d\d$/.test(watching.channel);
  $("pcNext").hidden = !(next || stepUp);
  $("pcNext").setAttribute("aria-label", next ? "下一" + (watching.parts.kind === "up" ? "个" : "集") + "：" + (next.title || partWord(next.n)) + (next.note ? "（" + next.note + "）" : "") : "下一个");
  $("pcNext").title = $("pcNext").getAttribute("aria-label") + "（N）";
  $("pcPartsBtn").hidden = !(watching.parts && (watching.parts.items.length > 1 || (watching.parts.others || []).length) && watching.mode === "direct");
  const vod = pcRateOk(p);             // 能调速度（浏览器直接放的点播，或者片库这种经中转放的视频）
  $("pcRate").hidden = !vod;
  if (vod) $("pcRate").textContent = rateLabel(v.playbackRate);  // 片库经中转放的也算（pcRateOk）
  $("pcQuality").hidden = !watching.quality;
  if (watching.quality) $("pcQuality").textContent = watching.quality.current.toUpperCase();
  $("pcSkip").hidden = !(watching.kind === "video" && seekable);
  $("pcSkip").classList.toggle("on", showIntroSec(watching) > 0 || showOutroSec(watching) > 0);
  if ($("pcAudio")) {
    const multiAudio = !!(Array.isArray(watching.audios) && watching.audios.length > 1);
    $("pcAudio").hidden = !multiAudio;
    $("pcAudio").classList.toggle("on", multiAudio && watching.audio > 0);
  }
  $("pcSubs").hidden = watching.kind !== "video";
  $("pcSubs").classList.toggle("on", subs.n >= 0 || (!!subs.extName && subs.n === -2) || pcSub2.cues.length > 0);
  if ($("pcFx")) {
    $("pcFx").hidden = watching.kind !== "video" && !audioFxEnabled();
    $("pcFx").classList.toggle("on", audioFxActive() || !isDefaultVideoFx(loadVideoFx()) || pcAb.a != null || pcAb.b != null);
  }
  if ($("pcMark")) {
    $("pcMark").hidden = !pcMediaKey();
  }
  renderPcMarks();
  renderPcAb();
  if ($("pcAspect")) {
    const curAr = loadAspectMode();
    const arObj = ASPECT_MODES.find(([id]) => id === curAr) || ASPECT_MODES[0];
    $("pcAspect").textContent = arObj[1];
    $("pcAspect").hidden = false;
  }
  $("pcPip").hidden = !pipOk(v);
  const inPip = macPipOn || cpip.on || !!pipWin;
  if ($("pcPip").dataset.state !== String(inPip)) {
    $("pcPip").dataset.state = String(inPip);
    $("pcPip").classList.toggle("on", inPip);
    $("pcPip").setAttribute("aria-label", inPip ? "退出画中画" : "画中画");
    $("pcPip").title = (inPip ? "退出画中画" : "画中画") + "（P）";
  }
  $("pcPartsBtn").textContent = watching.parts && watching.parts.kind === "up" ? "视频" : "选集";
  const muted = v.muted || v.volume === 0;
  const mb = $("pcMute");
  if (mb.dataset.state !== String(muted)) {
    mb.dataset.state = String(muted);
    mb.innerHTML = ic(muted ? "mute" : "vol", 20);
    mb.setAttribute("aria-label", muted ? "取消静音" : "静音");
    mb.title = (muted ? "取消静音" : "静音") + "（M）";
  }
  $("pcVol").value = String(v.muted ? 0 : v.volume);
  const full = pcIsFull();
  const fb = $("pcFull");
  if (fb.dataset.state !== String(full)) {
    fb.dataset.state = String(full);
    fb.innerHTML = ic(full ? "unfull" : "full", 20);
    fb.setAttribute("aria-label", full ? "退出全屏" : "全屏");
    fb.title = full ? "退出全屏（F / Esc）" : "全屏（F）";
  }
  const st = $("pcSideTitle"), ss = $("pcSideSub");
  if (st) st.textContent = watchHeadline() || watching.title || watching.name || "";
  if (ss) {
    const head = st ? st.textContent : "";
    ss.textContent = [
      watching.name && watching.name !== head ? watching.name : "",
      live ? "直播" : (dur ? clock(dur) : ""),
      watching.mode === "follow" ? "跟随" + deviceName() : "这台电脑",
    ].filter(Boolean).join(" · ");
  }
  pcRemotePush(false);
  pushNowPlaying(false);
  syncMediaSession(false);
}
// 暂停着没有：为缓冲停着（WatchPlayer 的 hold）不算暂停——控制条上还是「暂停」键，按一下是用户暂停。
function pcPaused() { return $("watchVideo").paused && !(watching && watching.player && watching.player.hold); }
function pcNudgeVideoLayer() {
  if (!pcIsFull()) return;
  const v = $("watchVideo");
  if (!v) return;
  v.style.transform = "translate3d(0,0,0.01px)";
  requestAnimationFrame(() => {
    if (v.isConnected) v.style.transform = "translateZ(0)";
  });
}
function pcTogglePlay() {
  const v = $("watchVideo");
  if (!watching) return;
  const p = watching.player;
  if (p.hold) { p.userPause(); renderPc(); renderMini(); return; }
  if (v.paused) {
    if (watching.stale) { watching.stale = false; seekRestart(pcPos(), "stale"); return; }
    // 真放完了才从头放（mediaDone）：HLS 数据接完时往往还有一分钟没放，那时暂停再按是接着放。
    if (watching.kind === "video" && mediaDone(p.ended, v.ended, v.currentTime, v.duration)) {
      hideUpNext();
      if (p.vod && !p.failed) { p.seek(0); v.play().catch(() => {}); return; }
      seekRestart(watching.seekable ? 0 : pcPos(), "start");
      return;
    }
    v.play().catch(() => {});
  } else v.pause();
}
let pcMacFull = false, pcPreFullBig = null, pcPreFullWin = false;
function hasMacWinBridge() {
  return !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow);
}
function pcIsFull() {
  const box = $("pcBox");
  return pcMacFull || document.fullscreenElement === box || document.webkitFullscreenElement === box;
}
function pcEnterMacFull() {
  if (pcMacFull) return;
  pcPreFullBig = pcBig();
  pcPreFullWin = document.documentElement.classList.contains("rootv-macos-fullscreen");
  pcMacFull = true;
  document.documentElement.classList.add("rootv-player-fullscreen");
  if (!pcBig()) pcSetBig(true, false);
  if (!pcPreFullWin && hasMacWinBridge()) {
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "fullscreen", on: true }); } catch (_) {}
  }
  renderPc(); pcLayout(); pcActive(); pcRemotePush(true);
  $("pcBox").focus({ preventScroll: true });
}
function pcExitMacFull(fromNative) {
  if (!pcMacFull) return;
  const shouldExitWin = !fromNative && !pcPreFullWin && document.documentElement.classList.contains("rootv-macos-fullscreen");
  const restoreSmall = pcPreFullBig === false;
  pcMacFull = false;
  pcPreFullBig = null;
  pcPreFullWin = false;
  document.documentElement.classList.remove("rootv-player-fullscreen");
  if (shouldExitWin && hasMacWinBridge()) {
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "fullscreen", on: false }); } catch (_) {}
  }
  if (restoreSmall && watching && !$("pcwin").hidden) pcSetBig(false, false);
  renderPc(); pcLayout(); pcActive(); pcRemotePush(true);
}
function pcToggleFull() {
  const box = $("pcBox"), v = $("watchVideo");
  if (hasMacWinBridge()) {
    if (pcMacFull) pcExitMacFull(false);
    else pcEnterMacFull();
    return;
  }
  if (pcIsFull()) {
    if (document.exitFullscreen) document.exitFullscreen().catch(() => {});
    else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
    return;
  }
  // 进了全屏把焦点放到画面上（不留在「全屏」按钮上），空格、方向键都归播放器。
  if (box.requestFullscreen) {
    box.requestFullscreen().then(() => box.focus({ preventScroll: true })).catch(() => {
      if (v && typeof v.webkitEnterFullscreen === "function") v.webkitEnterFullscreen();
      else toast("这个浏览器不让全屏", true);
    });
  } else if (box.webkitRequestFullscreen) {
    box.webkitRequestFullscreen();
  } else if (v && typeof v.webkitEnterFullscreen === "function") {
    v.webkitEnterFullscreen();
  } else {
    toast("这个浏览器不让全屏", true);
  }
}
function pcToggleMute() {
  const v = $("watchVideo");
  v.muted = !v.muted;
  if (!v.muted && v.volume === 0) v.volume = 0.5;
  lsSet("rootv.muted", v.muted ? "1" : "0");
  renderPc();
}
// ---- 点播：倍速、清晰度、画中画，和出错时换一种放法 ----

function qualityPref() { return lsGet("rootv.quality", "720p") === "1080p" ? "1080p" : "720p"; }
const YT_QUALITIES = ["360p", "480p", "720p", "1080p"];
function ytQualityPref() { const q = lsGet("rootv.ytQuality", "720p"); return YT_QUALITIES.includes(q) ? q : "720p"; }
// 请求里说这个页面会放点播（新的电脑版才说；旧版只会放 HLS），和要的清晰度（web.py 的 _prefer）；能用 MediaSource
// 放 H.264 + AAC 时再说 dash（YouTube 按 DASH 放，ytq 是 YouTube 的清晰度）。hls：true 只要 HLS，"nodash" 不要 DASH。
function vodAsk(body, hls) {
  body.caps = LIB_CAPS;
  if (VOD_OK && hls !== true) {
    body.vod = true; body.quality = qualityPref(); body.ytq = ytQualityPref();
    if (DASH_OK && hls !== "nodash") body.dash = true;
  }
  return body;
}
function rateLabel(r) { return (Math.round(r * 100) / 100) + "×"; }
function setRate(r) {
  const v = $("watchVideo");
  try { v.preservesPitch = true; v.webkitPreservesPitch = true; } catch (_) {}
  v.defaultPlaybackRate = v.playbackRate = r;
  lsSet("rootv.rate", String(r));
  saveShowPref(watching, { rate: r });
  if ($("pcRate")) $("pcRate").textContent = rateLabel(r);
  pcOsd("play", "播放速度 " + rateLabel(r));
  syncMediaSession(true);
}
// 能调速度的：浏览器直接放的点播（VodPlayer、DashPlayer），和这个页面自己看的片库视频（中转不按实时速度读，跑在
// 播放器前面，2× 也供得上，只要网盘够快）。中转按实时速度转的（B 站经中转的、直播、跟着小电视的）永远 1×：快放
// 只会一直追到头、一直缓冲（2026-11-05 B 站投到电脑的视频十几秒重起一次）。
function pcRateOk(p) {
  return !!p && (!!p.vod || (!p.live && !!watching && watching.player === p && watching.mode === "direct"
    && !!(watching.bounded || (watching.again && watching.again.library))));
}
function stepRate(delta) {
  if (!watching || !pcRateOk(watching.player)) return;
  const at = RATES.indexOf(savedRate()), next = RATES[Math.min(RATES.length - 1, Math.max(0, at + delta))];
  setRate(next);
  toast("播放速度 " + rateLabel(next));
}
let macPipOn = false;
function hasMacPip() {
  return !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow);
}
function setMacPip(want) {
  if (!hasMacPip()) return false;
  try {
    window.webkit.messageHandlers.rootvWindow.postMessage({ action: "pip", on: !!want, aspect: pcAr || (16 / 9) });
    return true;
  } catch (_) {
    return false;
  }
}
window.addEventListener("rootv-pip", (event) => {
  macPipOn = !!(event && event.detail && event.detail.on);
  if (watching) renderPc();
});
function pipOk(v) {
  if (hasMacPip()) return true;
  if (canvasPipOk(v) || docPipOk()) return true;
  if (document.pictureInPictureEnabled && typeof v.requestPictureInPicture === "function" && !v.disablePictureInPicture) return true;
  return typeof v.webkitSupportsPresentationMode === "function" && v.webkitSupportsPresentationMode("picture-in-picture");
}

// ---- 画中画画布的纯函数（tests/console_pip_test.mjs 把这一段切出来单独跑） ----
// 画布最大 1280×720，宽高比和视频一样（偶数边，编码器喜欢）；不知道视频多大时就 1280×720。
const PIP_MAX = { W: 1280, H: 720 };
function pipSize(vw, vh) {
  if (!(vw > 0 && vh > 0)) return { w: PIP_MAX.W, h: PIP_MAX.H };
  const s = Math.min(1, PIP_MAX.W / vw, PIP_MAX.H / vh);
  return { w: Math.max(2, Math.round(vw * s / 2) * 2), h: Math.max(2, Math.round(vh * s / 2) * 2) };
}
// 视频画在画布里的哪块：宽高比不同（直播半路换了分辨率）时整个放进去，上下或左右留黑。
function pipFit(vw, vh, cw, ch) {
  if (!(vw > 0 && vh > 0)) return { x: 0, y: 0, w: cw, h: ch };
  const s = Math.min(cw / vw, ch / vh), w = Math.round(vw * s), h = Math.round(vh * s);
  return { x: Math.round((cw - w) / 2), y: Math.round((ch - h) / 2), w, h };
}
// 一条字幕的字：去掉 WebVTT 的标签（<i>、<c.x>、<00:01.000>），换回几个常见的转义。
function cueText(raw) {
  return String(raw || "").replace(/<[^>]*>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ")
    .replace(/&lrm;|&rlm;/g, "").replace(/&amp;/g, "&").trim();
}
// 折行：中日韩的字一个一个能断，西文按词断（一个词比一行还长时按字母断）；原来的换行照留。measure(s) 是 s 画出来多宽。
const CUE_WIDE = "\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f";   // 中日韩的字、全角标点
const CUE_TOKEN = new RegExp(`[${CUE_WIDE}]|[^\\s${CUE_WIDE}]+|\\s+`, "g");
function cueWrap(text, maxW, measure) {
  const out = [];
  for (const para of String(text).split("\n")) {
    let line = "";
    for (let t of para.match(CUE_TOKEN) || []) {
      if (/^\s+$/.test(t)) { if (line) line += " "; continue; }
      if (measure(line + t) <= maxW) { line += t; continue; }
      if (line.trim()) out.push(line.trimEnd());
      line = "";
      while (t.length > 1 && measure(t) > maxW) {
        let n = t.length - 1;
        while (n > 1 && measure(t.slice(0, n)) > maxW) n--;
        out.push(t.slice(0, n));
        t = t.slice(n);
      }
      line = t;
    }
    if (line.trim()) out.push(line.trimEnd());
  }
  return out;
}
// 字幕的样子和页面里的 video::cue 一样：白字、半透明黑底、每行一块，居中靠下。字高是画布高的 4.5%（至少 12 像素）。
// widths：每行字的宽。回答字号、行高和每行底块的位置（最后一行离底边 5%）。
function cueLayout(widths, W, H) {
  const font = Math.max(12, Math.round(H * 0.045)), lineH = Math.round(font * 1.3), padX = Math.round(font * 0.35);
  const bottom = Math.round(H * 0.05), top = H - bottom - lineH * widths.length;
  const boxes = widths.map((w, i) => {
    const bw = Math.ceil(w) + 2 * padX;
    return { x: Math.round((W - bw) / 2), y: top + i * lineH, w: bw, h: lineH };
  });
  return { font, lineH, padX, maxW: Math.round(W * 0.9) - 2 * padX, boxes };
}
// ---- 画中画画布的纯函数到此 ----

// ---- 画中画（Chrome）：把画面和字幕画到一块画布上，画布的流放进一个不出声的小 <video>，画中画的是它 ----
// Chrome 的画中画（requestPictureInPicture）没有标题栏，但只有画面、不显示字幕轨；文档画中画能带字幕，可小窗上总有
// 一条写着网站地址的栏。所以：视频的每一帧连同正在显示的字幕画到画布上（最大 1280×720），canvas.captureStream(30)
// 给一个静音的 <video>（.pcpiphelper），画中画的是它。声音还是页面里那个真的 <video> 放；页面里的画面照放，不用提示。
// 小窗上的 暂停 / 播放 管真的视频（helper 的 play / pause 事件，和 Media Session 的 play / pause）；真的视频暂停、
// 继续时小窗跟着（pipSync）。画的时机：有新的一帧时（requestVideoFrameCallback）；标签页在后台时它和
// requestAnimationFrame 都可能不来，另有一个每秒 30 次的定时器，画过的帧、字幕没变时什么都不做。小窗关了全停。
// 画不了的片源（跨站的、画布被弄脏，SecurityError）退回文档画中画（再没有就是浏览器自己的）；Safari 不走这里，
// 它自己的画中画会显示字幕轨。
const cpip = { on: false, opening: false, bad: false, v: null, canvas: null, ctx: null, helper: null, stream: null,
               frame: 0, timer: 0, lastFrame: 0, lastKey: "", dirty: false, cueKey: "", cueLines: [] };
function canvasPipOk(v) {
  return !cpip.bad && typeof HTMLCanvasElement.prototype.captureStream === "function" && document.pictureInPictureEnabled
    && typeof v.requestPictureInPicture === "function" && typeof v.webkitSetPresentationMode !== "function";
}
function pipCues(ctx, W, H) {
  const track = subsTrack;
  const cues = track && track.mode === "showing" && track.activeCues ? Array.from(track.activeCues) : [];
  const text = cues.map((c) => cueText(c.text)).filter(Boolean).join("\n");
  if (!text) { cpip.cueKey = ""; return; }
  const lay0 = cueLayout([0], W, H);
  ctx.font = `500 ${lay0.font}px ${SANS}`;
  const key = text + "|" + W + "x" + H;
  if (key !== cpip.cueKey) { cpip.cueKey = key; cpip.cueLines = cueWrap(text, lay0.maxW, (s) => ctx.measureText(s).width); }
  const lines = cpip.cueLines, lay = cueLayout(lines.map((s) => ctx.measureText(s).width), W, H);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  lines.forEach((s, i) => {
    const b = lay.boxes[i];
    ctx.fillStyle = "rgba(0,0,0,.55)";
    ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.fillStyle = "#fff";
    ctx.fillText(s, W / 2, b.y + b.h / 2 + 1);
  });
}
function pipDraw() {
  const { v, ctx, canvas } = cpip;
  if (!ctx) return;
  const W = canvas.width, H = canvas.height;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, W, H);
  if (v.readyState >= 2 && v.videoWidth) { const r = pipFit(v.videoWidth, v.videoHeight, W, H); ctx.drawImage(v, r.x, r.y, r.w, r.h); }
  pipCues(ctx, W, H);
  cpip.lastKey = pipFrameKey(v);
  cpip.dirty = false;
}
function pipLoop() {
  const v = cpip.v;
  if (typeof v.requestVideoFrameCallback === "function") {
    const step = () => { cpip.frame = 0; if (!cpip.on) return; cpip.lastFrame = performance.now(); pipDraw(); cpip.frame = v.requestVideoFrameCallback(step); };
    cpip.frame = v.requestVideoFrameCallback(step);
  }
  cpip.timer = setInterval(() => {
    if (!cpip.on || (performance.now() - cpip.lastFrame < 200 && !v.paused)) return;   // 新帧的回调在画着
    if (cpip.dirty || pipFrameKey(v) !== cpip.lastKey || cpip.cueKey !== pipCueKeyNow()) pipDraw();
  }, 1000 / 30);
}
// 定时器画的时候，这一帧画过没有：放着时看解码出来的帧数，暂停时看位置（拖动）。
function pipFrameKey(v) {
  const frames = typeof v.getVideoPlaybackQuality === "function" ? v.getVideoPlaybackQuality().totalVideoFrames : -1;
  return frames >= 0 ? frames + "|" + (v.paused ? v.currentTime : "") : String(v.currentTime);
}
function pipCueKeyNow() {
  const track = subsTrack;
  if (!track || track.mode !== "showing" || !track.activeCues || !track.activeCues.length) return "";
  return Array.from(track.activeCues).map((c) => cueText(c.text)).join("\n") + "|" + cpip.canvas.width + "x" + cpip.canvas.height;
}
// 小窗的暂停 / 播放跟着真的视频（为缓冲停着不算暂停，pcPaused）。
function pipSync() {
  const h = cpip.helper;
  if (!h) return;
  const paused = pcPaused();
  if (paused && !h.paused) h.pause();
  else if (!paused && h.paused) h.play().catch(() => {});
  if (cpip.on && "mediaSession" in navigator) navigator.mediaSession.playbackState = paused ? "paused" : "playing";
  cpip.dirty = true;
}
// ---- 触屏播放手势与 MediaSession 纯函数 (#17) ----
function mobileGestureKind(dx, dy, startX, width) {
  const adx = Math.abs(dx), ady = Math.abs(dy);
  if (adx < 14 && ady < 14) return "";
  if (adx > ady * 1.25) return "seek";
  if (ady > adx * 1.25 && width > 0) {
    if (startX <= width * 0.42) return "brightness";
    if (startX >= width * 0.58) return "volume";
  }
  return "";
}
function clampBrightness(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return 1;
  return Math.round(Math.min(1, Math.max(0.3, n)) * 100) / 100;
}
function clampVolume(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return 1;
  return Math.round(Math.min(1, Math.max(0, n)) * 100) / 100;
}
function mediaSessionPosState(pos, dur, rate) {
  const d = Number(dur);
  if (!Number.isFinite(d) || d <= 0) return null;
  const p = Number.isFinite(Number(pos)) ? Math.min(d, Math.max(0, Number(pos))) : 0;
  const r = Number.isFinite(Number(rate)) ? Math.min(4, Math.max(0.5, Number(rate))) : 1;
  return { duration: d, playbackRate: r, position: p };
}

let msMetaKey = "", msPosAt = 0, msBound = false;
function syncMediaSession(forcePos) {
  if (!("mediaSession" in navigator)) return;
  const ms = navigator.mediaSession;
  const set = (action, fn) => { try { ms.setActionHandler(action, fn); } catch (_) { /* 不认这个动作 */ } };
  if (!watching) {
    if (msBound) {
      for (const a of ["play", "pause", "seekbackward", "seekforward", "seekto", "previoustrack", "nexttrack"]) set(a, null);
      msBound = false;
    }
    msMetaKey = "";
    try { ms.playbackState = "none"; } catch (_) {}
    return;
  }
  const v = $("watchVideo");
  const title = watchHeadline() || watching.title || watching.name || "小鼠电视";
  const artist = watching.name && watching.name !== title ? watching.name : "小鼠电视";
  let artUrl = "";
  const rawArt = typeof sideCurrentArt === "function" ? sideCurrentArt() : (watching.poster || "");
  if (rawArt) {
    try { artUrl = new URL(rawArt, location.href).href; } catch (_) { artUrl = ""; }
  }
  const key = title + "|" + artist + "|" + artUrl;
  if (key !== msMetaKey && typeof MediaMetadata === "function") {
    msMetaKey = key;
    try {
      ms.metadata = new MediaMetadata({
        title,
        artist,
        artwork: artUrl ? [{ src: artUrl }] : [],
      });
    } catch (_) {}
  }
  try { ms.playbackState = pcPaused() ? "paused" : "playing"; } catch (_) {}
  if (!msBound) {
    set("play", () => { if (watching && pcPaused()) pcTogglePlay(); });
    set("pause", () => { if (watching && !pcPaused()) pcTogglePlay(); });
    set("seekbackward", () => { if (watching && watching.seekable) pcSkip(-10); });
    set("seekforward", () => { if (watching && watching.seekable) pcSkip(10); });
    set("seekto", (details) => {
      if (watching && watching.seekable && details && Number.isFinite(Number(details.seekTime))) {
        pcSeek(Number(details.seekTime), true);
      }
    });
    set("previoustrack", () => { if (watching && prevPart()) pcPrev(); });
    set("nexttrack", () => { if (watching) pcNextStep(); });
    msBound = true;
  }
  const now = Date.now();
  if (forcePos || pcPaused() || now - msPosAt >= 1000) {
    msPosAt = now;
    const st = mediaSessionPosState(pcPos(), watching.duration, v ? v.playbackRate : 1);
    if (st && typeof ms.setPositionState === "function") {
      try { ms.setPositionState(st); } catch (_) {}
    }
  }
}

function pipSession(on) {
  if (on || watching) syncMediaSession(true);
  else syncMediaSession(true);
}
async function openCanvasPip(v) {
  if (cpip.opening) return;
  cpip.opening = true;
  try {
    const size = pipSize(v.videoWidth, v.videoHeight), canvas = document.createElement("canvas");
    canvas.width = size.w; canvas.height = size.h;
    Object.assign(cpip, { v, canvas, ctx: canvas.getContext("2d", { alpha: false }), lastKey: "", cueKey: "" });
    pipDraw();
    if (v.readyState >= 2) cpip.ctx.getImageData(0, 0, 1, 1);       // 片源跨站（画布脏了）时这里就是 SecurityError
    const stream = canvas.captureStream(30), helper = document.createElement("video");
    helper.className = "pcpiphelper";
    helper.muted = true; helper.playsInline = true;
    helper.setAttribute("aria-hidden", "true");
    helper.srcObject = stream;
    document.body.append(helper);
    Object.assign(cpip, { stream, helper });
    pipDraw();                                                         // 流里要有一帧，小 <video> 才知道多大
    if (helper.readyState < 1) {
      await new Promise((resolve, reject) => {
        helper.addEventListener("loadedmetadata", resolve, { once: true });
        setTimeout(() => reject(new Error("画中画的画面没出来")), 3000);
      });
    }
    await helper.play().catch(() => {});
    helper.addEventListener("pause", () => { if (cpip.on && !pcPaused()) pcTogglePlay(); });
    helper.addEventListener("play", () => { if (cpip.on && pcPaused()) pcTogglePlay(); });
    helper.addEventListener("leavepictureinpicture", pipCleanup);
    await helper.requestPictureInPicture();
    cpip.on = true;
    pipSession(true);
    pipSync();
    pipLoop();
    renderPc();
  } catch (error) {
    pipCleanup();
    if (error && error.name === "SecurityError") {
      // 画不了这个片源：这次和以后都用文档画中画（或者浏览器自己的）。
      cpip.bad = true;
      if (docPipOk()) openDocPip(v);
      else v.requestPictureInPicture().catch(() => toast("这个浏览器现在不让画中画", true));
    } else toast("这个浏览器现在不让画中画", true);
  } finally { cpip.opening = false; }
}
function pipCleanup() {
  const was = cpip.on;
  cpip.on = false;
  if (cpip.frame && cpip.v && cpip.v.cancelVideoFrameCallback) cpip.v.cancelVideoFrameCallback(cpip.frame);
  clearInterval(cpip.timer);
  if (cpip.stream) for (const t of cpip.stream.getTracks()) t.stop();
  if (cpip.helper) { cpip.helper.srcObject = null; cpip.helper.remove(); }
  Object.assign(cpip, { frame: 0, timer: 0, stream: null, helper: null, canvas: null, ctx: null, v: null, cueKey: "", cueLines: [] });
  if (was) pipSession(false);
  if (watching) renderPc();
}
function closeCanvasPip() {
  if (cpip.helper && document.pictureInPictureElement === cpip.helper) document.exitPictureInPicture().catch(pipCleanup);
  else pipCleanup();
}

// 文档画中画（画布画不了的片源时用）：把 <video> 整个搬进小窗，字幕轨跟着它走，放着的接着放；小窗关掉（点它的 ×、
// 关播放器）时搬回原处。
let pipWin = null;
function docPipOk() { return "documentPictureInPicture" in window && window.isSecureContext; }
async function openDocPip(v) {
  const home = { parent: v.parentNode, next: v.nextSibling };
  let w;
  try {
    // 不要小窗上的「返回标签页」（Chrome 124+ 认；回去点小窗的 ×，或者原处的「点这里放回来」）。窗口上那条
    // 站点栏是浏览器的，网页去不掉。
    w = await documentPictureInPicture.requestWindow({ width: Math.max(320, Math.round(v.clientWidth / 2)), height: Math.max(180, Math.round(v.clientHeight / 2)),
                                                       disallowReturnToOpener: true });
  } catch (error) { toast("这个浏览器现在不让画中画", true); return; }
  const css = w.document.createElement("style");
  css.textContent = "html,body{margin:0;height:100%;background:#000;overflow:hidden}" +
    "video{display:block;width:100%;height:100%;object-fit:contain;background:#000;cursor:pointer}" +
    "video::cue{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;font-size:max(15px,7vh);background:rgba(0,0,0,.55)}";
  w.document.head.append(css);
  w.document.title = $("watchWhat").textContent || BRAND;
  pipWin = w; pipVideo = v;
  w.document.body.append(v);                 // 单击暂停 / 播放还是 <video> 自己的那个处理
  w.addEventListener("keydown", (event) => {
    if (event.key === " " || event.key === "k") { event.preventDefault(); pcTogglePlay(); }
  });
  w.addEventListener("pagehide", () => {
    if (home.next && home.next.parentNode === home.parent) home.parent.insertBefore(v, home.next); else home.parent.append(v);
    pipWin = null; pipVideo = null;
    $("pcPipNote").hidden = true;
    renderPc();
  });
  $("pcPipNote").hidden = false;
  renderPc();
}
function closeDocPip() { if (pipWin) pipWin.close(); }
// P 键、画中画按钮：开着时关掉。Chrome 用画布（openCanvasPip），画不了时文档画中画，Safari 等用浏览器自己的。
function pcTogglePip() {
  const v = $("watchVideo");
  if (!watching || !pipOk(v)) return;
  if (cpip.on || cpip.opening) { closeCanvasPip(); return; }
  if (pipWin) { closeDocPip(); return; }
  if (document.pictureInPictureElement) { document.exitPictureInPicture().catch(() => {}); return; }
  if (hasMacPip()) { setMacPip(!macPipOn); return; }
  if (canvasPipOk(v)) { openCanvasPip(v); return; }
  if (docPipOk()) { openDocPip(v); return; }
  if (typeof v.requestPictureInPicture === "function") {
    v.requestPictureInPicture().catch(() => {
      if (typeof v.webkitSetPresentationMode === "function" && typeof v.webkitSupportsPresentationMode === "function"
          && v.webkitSupportsPresentationMode("picture-in-picture")) {
        v.webkitSetPresentationMode("picture-in-picture");
      } else {
        toast("这个浏览器现在不让画中画", true);
      }
    });
  } else v.webkitSetPresentationMode(v.webkitPresentationMode === "picture-in-picture" ? "inline" : "picture-in-picture");
}
// 换清晰度：B 站 720P 是点播，1080P 走 HLS（要登录 B 站）；YouTube 是这个视频有的 360P…1080P（都是 DASH，换一个就是
// 另一路）。从现在的位置接着放，选的记在这个浏览器里（两个网站分开记）。
function pickQuality(q) {
  if (!watching || !watching.quality) return;
  lsSet(watching.quality.site === "youtube" ? "rootv.ytQuality" : "rootv.quality", q);
  if (watching.quality.current === q) return;
  const at = Math.round(pcPos() * 10) / 10;
  switching(watching.name || watching.channel, "正在切换到 " + q.toUpperCase() + "…");
  if (watching.mode === "direct") startDirect(Object.assign({}, watching.again, { start: at }), { group: watching.group, seek: true, again: true });
  else startWatch(false, true, at);
}
// ---- 直播台的线路（server/routes.py）：头上「线路 2/3」，点开选一条，马上从那条重起；起不来中转照常换别的 ----
// 只在直接看（不是跟着小电视）、有几条线路时有。每条后面是上次量到的用时（真放起来的，没有时是检测的）或「打不开」。
function canPickLine() { return !!watching && watching.mode === "direct" && watching.kind === "live" && watching.routes > 1; }
// 片源慢的小标：鼠标停上去说清楚是片源的事，有别的线路时提一句。
function slowNote(speed) {
  const b = $("watchSlow");
  b.hidden = !speed;
  if (speed) b.title = "片源只有约 " + speed.toFixed(1) + " 倍速，会卡，声音和画面也可能对不上" + (canPickLine() ? "；可以换条线路试试" : "");
}
function renderLine() {
  const b = $("watchLine");
  b.hidden = !canPickLine();
  if (b.hidden) { if ($("pcMenu").dataset.kind === "line") closeMenu(); return; }
  b.textContent = "线路 " + (watching.route + 1) + "/" + watching.routes;
  b.setAttribute("aria-label", "线路 " + (watching.route + 1) + "，共 " + watching.routes + " 条：换线路");
}
function lineNote(x) {
  if (!x) return "—";
  if (x.suspect) return "⚠ 画面可疑";
  if (x.bad) return "✗ 打不开";
  if (x.pace !== undefined) return "慢（约 " + x.pace.toFixed(1) + " 倍速）";
  return x.ms ? "✓ " + (x.ms / 1000).toFixed(1) + " 秒" : "—";
}
function pickLine(i) {
  if (!canPickLine() || watching.busy || i === watching.route) return;
  switching(watching.name || watching.channel, "正在换线路 " + (i + 1) + "…");
  startDirect(Object.assign({}, watching.again, { route: i }), { group: watching.group, again: true });
}
// 速度、清晰度、线路的小菜单。
const QUALITY_NOTES = { "720p": "秒开，拖到哪里都快", "1080p": "要转一下，拖动时稍等" };
function menuAnchor(kind) {
  return kind === "rate" ? $("pcRate") : kind === "line" ? $("watchLine") : kind === "subs" ? $("pcSubs") : kind === "audio" ? $("pcAudio") : kind === "skip" ? $("pcSkip") : kind === "fx" ? $("pcFx") : $("pcQuality");
}
function pickAudio(n) {
  if (!watching || !Array.isArray(watching.audios) || watching.audios.length < 2) return;
  if (n === watching.audio || watching.busy) return;
  const track = watching.audios.find((t) => t.n === n);
  if (!track) return;
  saveShowPref(watching, { audio: n });
  const at = Math.round(pcPos() * 10) / 10;
  switching(watching.name || watching.channel, "正在切换音轨：" + (track.label || ("音轨 " + (n + 1))) + "…");
  startDirect(Object.assign({}, watching.again, { audio: n, start: at, why: "audio" }),
              { group: watching.group, seek: true, again: true, hls: watching.hls });
}
function formatSubsOffset(sec) {
  const n = Math.round((Number(sec) || 0) * 10) / 10;
  return (n >= 0 ? "+" : "") + n.toFixed(1) + "s";
}
function buildSubsMenu(menu) {
  const embedded = (watching && watching.subs) || [];
  const offBtn = el("button");
  offBtn.setAttribute("role", "menuitemradio");
  offBtn.setAttribute("aria-checked", String(subs.n === -1));
  offBtn.innerHTML = ic("check", 16) + `<span><b>关闭</b></span>`;
  offBtn.onclick = () => { closeMenu(); subsPick(-1); };
  menu.appendChild(offBtn);
  for (const s of embedded) {
    const b = el("button");
    b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", String(s.n === subs.n));
    b.innerHTML = ic("check", 16) + `<span><b>${esc(s.label)}</b>${s.ok ? "" : `<small>放不了</small>`}</span>`;
    b.onclick = () => { closeMenu(); subsPick(s.n); };
    menu.appendChild(b);
  }
  if (subs.extName) {
    const b = el("button");
    b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", String(subs.n === -2));
    b.innerHTML = ic("check", 16) + `<span><b>本地 · ${esc(subs.extName)}</b><small>${subs.rawCues.length} 条字幕</small></span>`;
    b.onclick = () => {
      closeMenu();
      subs.n = -2;
      subsTextTrack();
      subsRenderTrack();
      renderPc();
    };
    menu.appendChild(b);
  }
  const sep1 = el("div"); sep1.className = "pcmenu-sep"; menu.appendChild(sep1);
  const imp = el("button");
  imp.className = "pcmenu-act";
  imp.setAttribute("role", "menuitem");
  imp.innerHTML = ic("plus", 15) + `<span>导入本地字幕（.srt / .ass / .vtt）</span>`;
  imp.onclick = () => {
    closeMenu();
    const inp = $("pcSubFile");
    if (inp) { inp.value = ""; inp.click(); }
  };
  menu.appendChild(imp);

  const sep2 = el("div"); sep2.className = "pcmenu-sep"; menu.appendChild(sep2);
  const offLbl = el("div"); offLbl.className = "pcmenu-label"; offLbl.textContent = "时间偏移"; menu.appendChild(offLbl);
  const offRow = el("div"); offRow.className = "pcmenu-row";
  const offVal = el("span"); offVal.className = "pcmenu-val"; offVal.textContent = formatSubsOffset(subs.offset);
  const mkOffBtn = (txt, fn) => {
    const b = el("button");
    b.type = "button";
    b.textContent = txt;
    b.onclick = () => { fn(); offVal.textContent = formatSubsOffset(subs.offset); };
    return b;
  };
  offRow.appendChild(mkOffBtn("-0.5s", () => setSubsOffset(subs.offset - 0.5)));
  offRow.appendChild(offVal);
  offRow.appendChild(mkOffBtn("+0.5s", () => setSubsOffset(subs.offset + 0.5)));
  offRow.appendChild(mkOffBtn("重置", () => setSubsOffset(0)));
  menu.appendChild(offRow);

  const sep3 = el("div"); sep3.className = "pcmenu-sep"; menu.appendChild(sep3);
  const szLbl = el("div"); szLbl.className = "pcmenu-label"; szLbl.textContent = "字号"; menu.appendChild(szLbl);
  const szRow = el("div"); szRow.className = "pcmenu-row";
  const curSz = loadSubsSize();
  for (const [id, lbl] of SUBS_SIZES) {
    const b = el("button");
    b.type = "button";
    b.textContent = lbl;
    b.setAttribute("aria-pressed", String(curSz === id));
    b.onclick = () => {
      applySubsSize(id);
      for (const other of szRow.querySelectorAll("button")) other.setAttribute("aria-pressed", String(other === b));
    };
    szRow.appendChild(b);
  }
  menu.appendChild(szRow);

  const sep4 = el("div"); sep4.className = "pcmenu-sep"; menu.appendChild(sep4);
  const sub2Lbl = el("div"); sub2Lbl.className = "pcmenu-label";
  sub2Lbl.textContent = pcSub2.name ? "双语副字幕（" + pcSub2.name + "）" : "双语副字幕";
  menu.appendChild(sub2Lbl);
  const sub2Off = el("button");
  sub2Off.setAttribute("role", "menuitemradio");
  sub2Off.setAttribute("aria-checked", String(!pcSub2.cues.length));
  sub2Off.innerHTML = ic("check", 16) + `<span><b>关闭副字幕</b></span>`;
  sub2Off.onclick = () => { closeMenu(); clearSub2(); renderPc(); };
  menu.appendChild(sub2Off);
  for (const s of embedded) {
    if (!s.ok) continue;
    const b2 = el("button");
    b2.setAttribute("role", "menuitemradio");
    b2.setAttribute("aria-checked", String(pcSub2.embN === s.n && pcSub2.cues.length > 0));
    b2.innerHTML = ic("check", 16) + `<span><b>副字幕 · ${esc(s.label)}</b></span>`;
    b2.onclick = () => { closeMenu(); loadEmbeddedSub2(s); };
    menu.appendChild(b2);
  }
  const imp2 = el("button");
  imp2.className = "pcmenu-act";
  imp2.setAttribute("role", "menuitem");
  imp2.innerHTML = ic("plus", 15) + `<span>导入第二份字幕（.srt / .ass / .vtt）</span>`;
  imp2.onclick = () => {
    closeMenu();
    const inp = $("pcSubFile2");
    if (inp) { inp.value = ""; inp.click(); }
  };
  menu.appendChild(imp2);
  const opRow = el("div"); opRow.className = "pcmenu-row";
  const opLbl = el("span"); opLbl.className = "pcmenu-val"; opLbl.textContent = "透明度"; opRow.appendChild(opLbl);
  for (const op of [0.7, 0.9, 1]) {
    const b = el("button");
    b.type = "button";
    b.textContent = Math.round(op * 100) + "%";
    b.setAttribute("aria-pressed", String(Math.abs((pcSub2.opacity || 0.9) - op) < 0.01));
    b.onclick = () => {
      pcSub2.opacity = op;
      lsSet("rootv.sub2Opacity", String(op));
      renderPcSub2();
      for (const other of opRow.querySelectorAll("button")) other.setAttribute("aria-pressed", String(other === b));
    };
    opRow.appendChild(b);
  }
  menu.appendChild(opRow);

  const sep5 = el("div"); sep5.className = "pcmenu-sep"; menu.appendChild(sep5);
  const onlineBtn = el("button");
  onlineBtn.className = "pcmenu-act";
  onlineBtn.setAttribute("role", "menuitem");
  onlineBtn.innerHTML = ic("search", 15) + `<span>在线搜索字幕</span>`;
  onlineBtn.onclick = () => {
    closeMenu();
    openSubSearchSheet((watching && (watching.title || watching.name)) || "");
  };
  menu.appendChild(onlineBtn);
}
function buildSkipMenu(menu) {
  const curIntro = showIntroSec(watching), curOutro = showOutroSec(watching);
  const dur = watching && watching.duration ? watching.duration : 0;
  const introLbl = el("div"); introLbl.className = "pcmenu-label";
  introLbl.textContent = curIntro > 0 ? "跳过片头（当前 " + clock(curIntro) + "）" : "跳过片头";
  menu.appendChild(introLbl);
  const introRow = el("div"); introRow.className = "pcmenu-row";
  for (const sec of [0, 30, 60, 90, 120]) {
    const b = el("button");
    b.type = "button";
    b.textContent = sec === 0 ? "关" : sec + "s";
    b.setAttribute("aria-pressed", String(curIntro === sec));
    b.onclick = () => { closeMenu(); setIntroSkip(sec); };
    introRow.appendChild(b);
  }
  const setCurIntro = el("button");
  setCurIntro.type = "button";
  setCurIntro.textContent = "设为当前时间";
  setCurIntro.onclick = () => { closeMenu(); setIntroSkip(Math.max(0, Math.min(600, Math.round(pcPos())))); };
  introRow.appendChild(setCurIntro);
  menu.appendChild(introRow);

  const sep = el("div"); sep.className = "pcmenu-sep"; menu.appendChild(sep);
  const outroLbl = el("div"); outroLbl.className = "pcmenu-label";
  outroLbl.textContent = curOutro > 0 ? "片尾自动切集（当前剩 " + curOutro + "s）" : "片尾自动切集";
  menu.appendChild(outroLbl);
  const outroRow = el("div"); outroRow.className = "pcmenu-row";
  for (const sec of [0, 30, 60, 90, 120]) {
    const b = el("button");
    b.type = "button";
    b.textContent = sec === 0 ? "关" : "剩 " + sec + "s";
    b.setAttribute("aria-pressed", String(curOutro === sec));
    b.onclick = () => { closeMenu(); setOutroSkip(sec); };
    outroRow.appendChild(b);
  }
  const setCurOutro = el("button");
  setCurOutro.type = "button";
  setCurOutro.textContent = "设为当前剩余";
  setCurOutro.disabled = !(dur > 0);
  setCurOutro.onclick = () => {
    closeMenu();
    if (dur > 0) setOutroSkip(Math.max(0, Math.min(600, Math.round(dur - pcPos()))));
  };
  outroRow.appendChild(setCurOutro);
  menu.appendChild(outroRow);
}
function openMenu(kind) {
  const menu = $("pcMenu"), anchor = menuAnchor(kind);
  if (!menu.hidden && menu.dataset.kind === kind) { closeMenu(); return; }
  if (!$("pcParts").hidden && !$("pcwin").classList.contains("big") && !pcIsFull()) closeParts();
  menu.dataset.kind = kind;
  menu.classList.toggle("wide", kind === "subs" || kind === "skip" || kind === "audio" || kind === "fx");
  menu.classList.toggle("pcfx-menu", kind === "fx");
  menu.setAttribute("aria-label", kind === "rate" ? "播放速度" : kind === "line" ? "线路" : kind === "subs" ? "字幕" : kind === "audio" ? "音轨" : kind === "skip" ? "跳过片头片尾" : kind === "fx" ? "视听调整" : "清晰度");
  menu.replaceChildren();
  if (kind === "subs") {
    buildSubsMenu(menu);
  } else if (kind === "skip") {
    buildSkipMenu(menu);
  } else if (kind === "fx") {
    buildFxMenu(menu);
  } else {
    const items = kind === "rate"
      ? RATES.map((r) => ({ value: r, label: rateLabel(r) + (r === 1 ? " 正常" : ""), on: r === savedRate() }))
      : kind === "audio"
      ? ((watching && watching.audios) || []).map((t) => ({ value: t.n, label: t.label || ("音轨 " + (t.n + 1)), note: t.def ? "默认" : "", on: t.n === watching.audio }))
      : kind === "line"
      ? Array.from({ length: watching.routes }, (_, i) => ({ value: i, label: "线路 " + (i + 1), note: lineNote(watching.lines[i]), on: i === watching.route }))
      : (watching.quality.choices || ["720p", "1080p"]).map((v) => ({
          value: v, label: v.toUpperCase(), note: watching.quality.site === "youtube" ? "" : (QUALITY_NOTES[v] || ""),
          on: watching.quality.current === v }));
    for (const item of items) {
      const b = el("button");
      b.setAttribute("role", "menuitemradio");
      b.setAttribute("aria-checked", String(item.on));
      b.innerHTML = ic("check", 16) + `<span><b>${esc(item.label)}</b>${item.note ? `<small>${esc(item.note)}</small>` : ""}</span>`;
      b.onclick = () => { closeMenu(); if (kind === "rate") setRate(item.value); else if (kind === "audio") pickAudio(item.value); else if (kind === "line") pickLine(item.value); else pickQuality(item.value); };
      menu.appendChild(b);
    }
    if (kind === "rate") {
      const sep = el("div"); sep.className = "pcmenu-sep"; menu.appendChild(sep);
      const lbl = el("div"); lbl.className = "pcmenu-label"; lbl.textContent = "长按快进倍速"; menu.appendChild(lbl);
      const row = el("div"); row.className = "pcmenu-row";
      const curHold = getHoldRate();
      for (const hr of HOLD_RATES) {
        const b = el("button");
        b.type = "button";
        b.textContent = rateLabel(hr);
        b.setAttribute("aria-pressed", String(hr === curHold));
        b.onclick = () => {
          lsSet("rootv.holdRate", String(hr));
          for (const other of row.querySelectorAll("button")) other.setAttribute("aria-pressed", String(other === b));
          toast("长按快进倍速：" + rateLabel(hr));
        };
        row.appendChild(b);
      }
      menu.appendChild(row);
    }
  }
  const targetHost = kind !== "line" && pcRailMode() ? $("pcSideDeck") : $("pcBox");
  if (menu.parentNode !== targetHost) targetHost.appendChild(menu);
  menu.hidden = false;
  const box = menu.parentElement.getBoundingClientRect(), r = anchor.getBoundingClientRect();
  menu.style.right = Math.max(6, box.right - r.right) + "px";
  // 线路的按钮在浮在画面上的标题栏里：菜单从它下面往下开；别的在控制条上，往上开。
  if (kind === "line") {
    menu.style.top = "46px";
    menu.style.bottom = "auto";
  } else if (pcRailMode()) {
    menu.style.top = "auto";
    menu.style.bottom = Math.max(40, Math.round(box.bottom - r.top + 8)) + "px";
  } else {
    menu.style.top = "";
    menu.style.bottom = "";
  }
  const focusTarget = menu.querySelector('[aria-checked="true"], [aria-pressed="true"], button');
  if (focusTarget) focusTarget.focus({ preventScroll: true });
  pcActive();
}
function closeMenu() {
  const menu = $("pcMenu");
  if (menu.hidden) return;
  const back = menuAnchor(menu.dataset.kind);
  menu.hidden = true;
  if (menu.contains(document.activeElement)) back.focus({ preventScroll: true });
}
document.addEventListener("pointerdown", (event) => {
  const menu = $("pcMenu");
  if (!menu.hidden && !menu.contains(event.target) && !(event.target && event.target.closest && event.target.closest("#pcRate, #pcQuality, #pcSubs, #pcAudio, #pcSkip, #pcFx, #watchLine"))) closeMenu();
}, true);
// YouTube 的 DASH 还没放起来就出错（浏览器放不了、取不到索引）：改要合体的 360p 文件（没有时中转给 HLS）。
function dashFallback(why) {
  if (window.console && console.debug) console.debug("DASH 放不了：" + (why || ""));
  pcStage("换一种方式放…");
  if (watching.mode === "direct") startDirect(Object.assign({}, watching.again, { start: Math.round((watching.start || 0) * 10) / 10 }), { group: watching.group, seek: true, again: true, hls: "nodash" });
  else startWatch(false, true, undefined, "nodash");
}
// 点播还没放起来就出错：多半是这个浏览器放不了这个文件（或者地址不通），改要 HLS（中转用 ffmpeg 转）。
function vodFallback() {
  // 片库的文件：让中转经 ffmpeg 封装（或转码）以后再放（library.py 的 plan，remux）。
  if (watching.again && watching.again.library) {
    if (watching.again.remux) { watchSay("这个文件电脑上放不了", true); return; }
    pcStage("换一种方式放…");
    startDirect(Object.assign({}, watching.again, { remux: true, start: Math.round((watching.start || 0) * 10) / 10 }), { group: watching.group, seek: true, again: true });
    return;
  }
  pcStage("换一种方式放…");
  if (watching.mode === "direct") startDirect(Object.assign({}, watching.again, { start: Math.round((watching.start || 0) * 10) / 10 }), { group: watching.group, seek: true, again: true, hls: true });
  else startWatch(false, true, undefined, true);
}

// ---- 片库的字幕（library.py 的 subs、/api/library/subs/<id>/<n>.vtt）：菜单里选一条，取来 WebVTT，放进 <video> 的
// 一条字幕轨（浏览器自己画，全屏也在）。经中转封装着放的（WatchPlayer）媒体时间和视频里的位置差 origin − start
// （watch.py 的 Source.exact：origin 是 offset + 文件的起始时间 + EXACT_TS_OFFSET），每条字幕都挪这么多；直接放的（VodPlayer）不用挪。
// 网盘上的内嵌字幕是边放边抽的（live）：隔 SUBS_POLL_MS 再取一次，只要新的。选了什么记在这个浏览器里（按语言），
// 没选过时：有默认的就用默认的，没有就用中文的那条，都没有就关着。
const SUBS_POLL_MS = 8000;
// 取字幕出错了（中转重启、前端一时回 502、断网）：隔这么久再试，接连出错翻倍，至多 SUBS_RETRY_MAX_MS。以前出一次错
// 就再也不取，放到抽好的那些用完，字幕就「没了」（关掉再开才又有）。
const SUBS_RETRY_MAX_MS = 60000;
const SUBS_SIZES = [["sm", "小"], ["md", "中"], ["lg", "大"], ["xl", "特大"]];
const subs = { n: -1, seen: new Set(), timer: 0, after: 0, gen: 0, last: -1, lastSid: "", fails: 0,
               rawCues: [], shift: 0, offset: 0, extName: "" };   // last：C 键关掉前开的那条；n === -2 表示本地导入字幕
let subsTrack = null;
function loadSubsSize() {
  const sz = lsGet("rootv.subsSize", "md");
  return SUBS_SIZES.some(([id]) => id === sz) ? sz : "md";
}
function applySubsSize(sz) {
  const valid = SUBS_SIZES.some(([id]) => id === sz) ? sz : "md";
  lsSet("rootv.subsSize", valid);
  const win = $("pcwin");
  if (!win) return;
  for (const [id] of SUBS_SIZES) win.classList.toggle("subs-" + id, id === valid);
}
applySubsSize(loadSubsSize());
function subsTextTrack() {
  // 只建一次（addTextTrack 建的轨删不掉）：换片、换字幕时清空它的字幕。
  if (!subsTrack) subsTrack = $("watchVideo").addTextTrack("subtitles", "字幕", "zh");
  return subsTrack;
}
function subsRenderTrack() {
  if (!subsTrack) return;
  for (const cue of Array.from(subsTrack.cues || [])) subsTrack.removeCue(cue);
  if (subs.n === -1 || !subs.rawCues.length) {
    subsTrack.mode = "hidden";
    return;
  }
  subsTrack.mode = "showing";
  const totalOffset = (subs.shift || 0) + (subs.offset || 0);
  for (const [a, b, body] of applyCueOffset(subs.rawCues, totalOffset)) {
    try { subsTrack.addCue(new VTTCue(a, b, body)); } catch (error) { /* 时间不对的那一条不要 */ }
  }
}
function setSubsOffset(sec) {
  const v = Math.max(-30, Math.min(30, Math.round((Number(sec) || 0) * 10) / 10));
  subs.offset = v;
  if (watching) saveShowPref(watching, { subsOffset: v });
  subsRenderTrack();
  renderPc();
}
function subsClear(keepExt) {
  clearTimeout(subs.timer);
  subs.gen++; subs.seen = new Set(); subs.after = 0; subs.fails = 0;
  if (!keepExt) {
    subs.n = -1;
    subs.rawCues = [];
    subs.shift = 0;
    subs.extName = "";
  }
  if (!subsTrack) return;
  subsTrack.mode = "hidden";
  for (const cue of Array.from(subsTrack.cues || [])) subsTrack.removeCue(cue);
}
function subsChinese(s) { return /^(chi|zho|zh|chs|cht|sc|tc|gb|big5)([-_].*)?$/i.test(s.lang || "") || /中|简|繁/.test(s.label || ""); }
function subsAuto(list, w) {
  const ok = list.filter((s) => s.ok);
  const showPref = prefGet(showPrefs, watchPrefKey(w || watching), "subs");
  const pref = showPref != null ? showPref : lsGet("rootv.subs", "");
  if (pref === "off" || !ok.length) return -1;
  const same = pref && ok.find((s) => (s.lang || s.label) === pref);
  if (same) return same.n;
  const pick = ok.find((s) => s.def) || ok.find(subsChinese);
  return pick ? pick.n : -1;
}
function subsStart(keepExt) {
  const hasExt = !!(keepExt && subs.extName && subs.rawCues.length);
  subs.offset = showSubsOffset(watching);
  if (hasExt) {
    const p = watching && watching.player;
    subs.shift = p && !p.vod && p.origin != null ? p.origin - (watching.start || 0) : 0;
    subsRenderTrack();
    renderPc();
    return;
  }
  subsClear();
  if (!watching || !watching.subs || !watching.subs.length) return;
  const n = subsAuto(watching.subs);
  if (n >= 0) subsLoad(n);
  renderPc();
}
function subsPick(n) {
  if (!watching) return;
  const s = (watching.subs || []).find((x) => x.n === n);
  if (n >= 0 && (!s || !s.ok)) { toast("这条字幕是图片的，放不了", true); return; }
  if (n < 0 && subs.extName) {
    subs.n = -1;
    if (subsTrack) subsTrack.mode = "hidden";
    renderPc();
    return;
  }
  lsSet("rootv.subs", n < 0 ? "off" : s.lang || s.label);
  saveShowPref(watching, { subs: n < 0 ? "off" : (s.lang || s.label) });
  if (n >= 0) { lsSet("rootv.subsLast", s.lang || s.label); subs.last = n; subs.lastSid = watching.sid; }
  else if (subs.n >= 0) { subs.last = subs.n; subs.lastSid = watching.sid; }
  subsClear();
  if (n >= 0) subsLoad(n);
  renderPc();
}
// C 键：字幕开 / 关。本地导入字幕优先开关；没有时开回这个视频里上次开的那条（没开过时：和上次选的语言一样的、默认的、中文的、第一条）。
function subsToggle() {
  if (!watching) return;
  if (subs.extName && subs.rawCues.length) {
    if (subs.n === -2) { subs.n = -1; subsRenderTrack(); pcOsd("x", "字幕：关"); }
    else { subs.n = -2; subsTextTrack(); subsRenderTrack(); pcOsd("check", "字幕：" + subs.extName); }
    renderPc();
    return;
  }
  const ok = (watching.subs || []).filter((s) => s.ok);
  if (!ok.length) return;
  if (subs.n >= 0) { subsPick(-1); pcOsd("x", "字幕：关"); return; }
  const pref = lsGet("rootv.subsLast", "");
  const pick = ok.find((s) => s.n === subs.last && subs.lastSid === watching.sid) || (pref && ok.find((s) => (s.lang || s.label) === pref))
    || ok.find((s) => s.def) || ok.find(subsChinese) || ok[0];
  subsPick(pick.n);
  pcOsd("check", "字幕：" + pick.label);
}
// ---- 字幕解析纯函数（tests/console_subs_test.mjs 截出这一段单独测）----
function subTimeSec(t) {
  const s = String(t || "").trim().replace(",", ".");
  const parts = s.split(":");
  if (parts.length < 2) return NaN;
  let total = 0;
  for (const p of parts) {
    const n = Number(p);
    if (!Number.isFinite(n) || n < 0) return NaN;
    total = total * 60 + n;
  }
  return total;
}
function stripSubTags(text) {
  return String(text || "")
    .replace(/<[^>]*>/g, "")
    .replace(/&nbsp;/gi, " ")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&amp;/gi, "&")
    .trim();
}
function parseVttCues(text) {
  const out = [];
  const src = String(text || "").replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  for (const block of src.split(/\n[ \t]*\n/)) {
    const lines = block.split("\n");
    const at = lines.findIndex((l) => l.includes("-->"));
    if (at < 0) continue;
    const m = lines[at].match(/([\d:.,]+)\s*-->\s*([\d:.,]+)/);
    if (!m) continue;
    const start = subTimeSec(m[1]), end = subTimeSec(m[2]);
    const body = stripSubTags(lines.slice(at + 1).join("\n"));
    if (body && Number.isFinite(start) && Number.isFinite(end) && end > start) {
      out.push([start, end, body]);
    }
  }
  return out;
}
function parseSrtCues(text) {
  return parseVttCues(text);
}
function parseAssCues(text) {
  const out = [];
  const lines = String(text || "").replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n").split("\n");
  let inEvents = false;
  let cols = null;
  let startIdx = -1, endIdx = -1, textIdx = -1;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith(";")) continue;
    if (/^\[.*\]$/.test(line)) {
      inEvents = /^\[events\]$/i.test(line);
      if (inEvents) { cols = null; startIdx = endIdx = textIdx = -1; }
      continue;
    }
    if (!inEvents) continue;
    if (/^format\s*:/i.test(line)) {
      cols = line.slice(line.indexOf(":") + 1).split(",").map((c) => c.trim().toLowerCase());
      startIdx = cols.indexOf("start");
      endIdx = cols.indexOf("end");
      textIdx = cols.indexOf("text");
      continue;
    }
    if (!/^dialogue\s*:/i.test(line)) continue;
    const payload = line.slice(line.indexOf(":") + 1).trimStart();
    if (!cols || cols.length < 3 || startIdx < 0 || endIdx < 0 || textIdx < 0) {
      cols = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"];
      startIdx = 1; endIdx = 2; textIdx = 9;
    }
    const maxSplit = cols.length - 1;
    const fields = [];
    let rest = payload;
    for (let i = 0; i < maxSplit; i++) {
      const comma = rest.indexOf(",");
      if (comma < 0) break;
      fields.push(rest.slice(0, comma).trim());
      rest = rest.slice(comma + 1);
    }
    fields.push(rest);
    if (fields.length <= Math.max(startIdx, endIdx, textIdx)) continue;
    const start = subTimeSec(fields[startIdx]);
    const end = subTimeSec(fields[endIdx]);
    const body = String(fields[textIdx] || "")
      .replace(/\{[^}]*\}/g, "")
      .replace(/\\N|\\n/g, "\n")
      .replace(/\\h/g, " ")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n[ \t]+/g, "\n")
      .trim();
    if (body && Number.isFinite(start) && Number.isFinite(end) && end > start) {
      out.push([start, end, body]);
    }
  }
  return out;
}
function parseSubtitleFile(filename, text) {
  const ext = String(filename || "").toLowerCase().replace(/^.*\./, "");
  if (ext === "ass" || ext === "ssa") return parseAssCues(text);
  if (ext === "srt") return parseSrtCues(text);
  if (ext === "vtt") return parseVttCues(text);
  const head = String(text || "").slice(0, 500);
  if (/\[Script Info\]|\[Events\]|^Dialogue:/im.test(head)) return parseAssCues(text);
  return parseSrtCues(text);
}
function applyCueOffset(cues, offsetSec) {
  const off = Number(offsetSec) || 0;
  const out = [];
  for (const cue of cues || []) {
    if (!cue || cue.length < 3) continue;
    const rawStart = Number(cue[0]), rawEnd = Number(cue[1]), body = String(cue[2] || "");
    if (!body || !Number.isFinite(rawStart) || !Number.isFinite(rawEnd)) continue;
    const start = Math.max(0, rawStart + off);
    const end = Math.max(0, rawEnd + off);
    if (end <= start) continue;
    out.push([start, end, body]);
  }
  return out;
}
// ---- 字幕解析纯函数到此 ----

// ---- 视听黑科技纯函数（tests/console_combo7_test.mjs 截出这一段单独测）----
function parseTimestampChapters(text, duration) {
  const raw = String(text || "");
  if (!raw) return [];
  const dur = Number(duration) > 0 && Number.isFinite(Number(duration)) ? Number(duration) : 0;
  const lineRe = /(?:^|[\s\[\(（])(\d{1,2}:\d{2}(?::\d{2})?)(?:[\s\]\)）:：\-–—·|]+)(.+)$/;
  const found = [];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const m = trimmed.match(lineRe);
    if (!m) continue;
    const parts = m[1].split(":").map((x) => Number(x));
    let start = 0;
    if (parts.length === 2) {
      if (!Number.isFinite(parts[0]) || !Number.isFinite(parts[1]) || parts[1] >= 60) continue;
      start = parts[0] * 60 + parts[1];
    } else if (parts.length === 3) {
      if (!Number.isFinite(parts[0]) || !Number.isFinite(parts[1]) || !Number.isFinite(parts[2]) || parts[1] >= 60 || parts[2] >= 60) continue;
      start = parts[0] * 3600 + parts[1] * 60 + parts[2];
    } else {
      continue;
    }
    if (!Number.isFinite(start) || start < 0) continue;
    if (dur > 0 && start >= dur) continue;
    const title = m[2].replace(/^[\s\-–—·:|：]+/, "").trim().slice(0, 80);
    if (!title) continue;
    found.push({ start, title });
  }
  found.sort((a, b) => a.start - b.start);
  const deduped = [];
  const seen = new Set();
  for (const it of found) {
    const secKey = Math.floor(it.start);
    if (seen.has(secKey)) continue;
    seen.add(secKey);
    deduped.push(it);
    if (deduped.length >= 100) break;
  }
  return deduped.map((it, i) => ({
    title: it.title,
    start: it.start,
    end: i + 1 < deduped.length ? deduped[i + 1].start : dur,
  }));
}
function activeChapterAt(chapters, pos) {
  if (!Array.isArray(chapters) || !chapters.length) return null;
  const t = Number(pos);
  if (!Number.isFinite(t) || t < 0) return null;
  for (let i = 0; i < chapters.length; i++) {
    const ch = chapters[i];
    if (!ch) continue;
    const start = Number(ch.start) || 0;
    const end = Number(ch.end) || 0;
    if (t >= start && (end > start ? t < end : i === chapters.length - 1)) return ch;
  }
  return null;
}
function cueAtTime(cues, pos) {
  if (!Array.isArray(cues) || !cues.length) return "";
  const t = Number(pos);
  if (!Number.isFinite(t)) return "";
  const lines = [];
  for (let i = 0; i < cues.length; i++) {
    const c = cues[i];
    if (!c || c.length < 3) continue;
    const start = Number(c[0]);
    const end = Number(c[1]);
    if (start > t) break;
    if (t >= start && t < end && c[2]) lines.push(String(c[2]));
  }
  return lines.join("\n");
}
function audioFxParams(preset) {
  const key = String(preset || "off").trim().toLowerCase();
  if (key === "night") {
    return { enabled: true, label: "深夜模式", lowGain: -1, midGain: 3, highGain: -2, threshold: -28, knee: 24, ratio: 8, attack: 0.008, release: 0.22, masterGain: 1.15 };
  }
  if (key === "voice") {
    return { enabled: true, label: "人声增强", lowGain: -2.5, midGain: 5, highGain: 1.5, threshold: -22, knee: 18, ratio: 3.5, attack: 0.01, release: 0.18, masterGain: 1.08 };
  }
  if (key === "bass") {
    return { enabled: true, label: "影院低音", lowGain: 6.5, midGain: -0.5, highGain: 2, threshold: -18, knee: 18, ratio: 3, attack: 0.015, release: 0.2, masterGain: 1.0 };
  }
  if (key === "loudness") {
    return { enabled: true, label: "响度均衡", lowGain: 1.5, midGain: 2, highGain: 1.5, threshold: -24, knee: 22, ratio: 5, attack: 0.005, release: 0.25, masterGain: 1.18 };
  }
  return { enabled: false };
}
function abLoopNext(pos, a, b) {
  if (a == null || b == null) return null;
  const t = Number(pos), na = Number(a), nb = Number(b);
  if (!Number.isFinite(t) || !Number.isFinite(na) || !Number.isFinite(nb)) return null;
  if (nb > na + 0.5 && t >= nb - 0.05) return na;
  return null;
}
function frameStepPos(pos, dur, dir, fps = 24) {
  const validFps = Number.isFinite(Number(fps)) && Number(fps) > 0 ? Number(fps) : 24;
  const cur = Number.isFinite(Number(pos)) ? Number(pos) : 0;
  const d = Number(dir) < 0 ? -1 : Number(dir) > 0 ? 1 : 0;
  let next = cur + d * (1 / validFps);
  if (next < 0) next = 0;
  const maxDur = Number(dur);
  if (Number.isFinite(maxDur) && maxDur > 0 && next > maxDur) next = maxDur;
  return Math.round(next * 1000) / 1000;
}
function buildVideoFilter(cfg) {
  const src = cfg && typeof cfg === "object" ? cfg : {};
  const num = (v, def, min, max) => {
    const n = v == null || v === "" ? def : Number(v);
    if (!Number.isFinite(n)) return def;
    return Math.min(max, Math.max(min, Math.round(n)));
  };
  const brightness = num(src.brightness, 100, 60, 140);
  const contrast = num(src.contrast, 100, 60, 140);
  const saturate = num(src.saturate, 100, 0, 180);
  const sepia = num(src.sepia, 0, 0, 40);
  if (brightness === 100 && contrast === 100 && saturate === 100 && sepia === 0) return "";
  return `brightness(${brightness}%) contrast(${contrast}%) saturate(${saturate}%) sepia(${sepia}%)`;
}
// ---- 视听黑科技纯函数到此 ----

// ---- Combo 7 运行时状态与交互：章节/书签、双语副字幕/在线搜字幕、音效 EQ、A-B 复读、逐帧、画面色彩、长按倍速 ----
const HOLD_RATES = [2, 2.5, 3];
const AUDIO_FX_PRESETS = [
  ["off", "关闭"],
  ["night", "深夜模式"],
  ["voice", "人声增强"],
  ["bass", "影院低音"],
  ["loudness", "响度均衡"],
];
const VIDEO_FX_DEFAULT = { brightness: 100, contrast: 100, saturate: 100, sepia: 0 };
const VIDEO_FX_PRESETS = [
  ["std", "标准", { brightness: 100, contrast: 100, saturate: 100, sepia: 0 }],
  ["eye", "护眼暖色", { brightness: 95, contrast: 96, saturate: 88, sepia: 22 }],
  ["cinema", "鲜艳影院", { brightness: 102, contrast: 112, saturate: 118, sepia: 0 }],
  ["bright", "明亮增强", { brightness: 118, contrast: 106, saturate: 105, sepia: 0 }],
];
let pcChapters = [];
let pcBookmarks = [];
let pcMarksSig = "";
let pcAb = { a: null, b: null };
let pcSub2 = { name: "", cues: [], offset: 0, opacity: Math.min(1, Math.max(0.5, Number(lsGet("rootv.sub2Opacity", "0.9")) || 0.9)), scale: 0.9, embN: -1 };
let pendingBookmarkSeek = null;
let pcAudioFxPreset = lsGet("rootv.audioFx", "off");
if (!AUDIO_FX_PRESETS.some(([id]) => id === pcAudioFxPreset)) pcAudioFxPreset = "off";
let pcAudioGraph = null;
let pcAudioGraphFailed = false;

function getHoldRate() {
  const r = Number(lsGet("rootv.holdRate", "2"));
  return HOLD_RATES.includes(r) ? r : 2;
}
function isDefaultVideoFx(cfg) {
  return buildVideoFilter(cfg) === "";
}
function loadVideoFx() {
  try {
    const raw = JSON.parse(lsGet("rootv.videoFx", "") || "{}");
    if (raw && typeof raw === "object") {
      return {
        brightness: Number.isFinite(Number(raw.brightness)) ? Number(raw.brightness) : 100,
        contrast: Number.isFinite(Number(raw.contrast)) ? Number(raw.contrast) : 100,
        saturate: Number.isFinite(Number(raw.saturate)) ? Number(raw.saturate) : 100,
        sepia: Number.isFinite(Number(raw.sepia)) ? Number(raw.sepia) : 0,
      };
    }
  } catch (_) {}
  return Object.assign({}, VIDEO_FX_DEFAULT);
}
function applyVideoFx(cfg, persist) {
  const clean = {
    brightness: Number.isFinite(Number(cfg && cfg.brightness)) ? Math.min(140, Math.max(60, Math.round(Number(cfg.brightness)))) : 100,
    contrast: Number.isFinite(Number(cfg && cfg.contrast)) ? Math.min(140, Math.max(60, Math.round(Number(cfg.contrast)))) : 100,
    saturate: Number.isFinite(Number(cfg && cfg.saturate)) ? Math.min(180, Math.max(0, Math.round(Number(cfg.saturate)))) : 100,
    sepia: Number.isFinite(Number(cfg && cfg.sepia)) ? Math.min(40, Math.max(0, Math.round(Number(cfg.sepia)))) : 0,
  };
  if (persist) lsSet("rootv.videoFx", JSON.stringify(clean));
  const v = $("watchVideo");
  if (v) v.style.filter = buildVideoFilter(clean);
  if ($("pcFx") && watching) {
    $("pcFx").classList.toggle("on", audioFxActive() || !isDefaultVideoFx(clean) || pcAb.a != null || pcAb.b != null);
  }
  return clean;
}
function audioFxEnabled() { return !!(window.AudioContext || window.webkitAudioContext); }
function audioFxActive() { return !!(pcAudioGraph && audioFxParams(pcAudioFxPreset).enabled); }
function ensureAudioFxGraph() {
  if (pcAudioGraph) return pcAudioGraph;
  if (pcAudioGraphFailed) return null;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const v = $("watchVideo");
  if (!Ctx || !v) return null;
  try {
    const ctx = new Ctx();
    const source = ctx.createMediaElementSource(v);
    const low = ctx.createBiquadFilter();
    low.type = "lowshelf";
    low.frequency.value = 120;
    const mid = ctx.createBiquadFilter();
    mid.type = "peaking";
    mid.frequency.value = 1800;
    mid.Q.value = 1.0;
    const high = ctx.createBiquadFilter();
    high.type = "highshelf";
    high.frequency.value = 8000;
    const comp = ctx.createDynamicsCompressor();
    const gain = ctx.createGain();
    source.connect(low);
    low.connect(mid);
    mid.connect(high);
    high.connect(comp);
    comp.connect(gain);
    gain.connect(ctx.destination);
    pcAudioGraph = { ctx, source, low, mid, high, comp, gain };
    return pcAudioGraph;
  } catch (err) {
    pcAudioGraphFailed = true;
    return null;
  }
}
function setAudioFx(preset, fromUser) {
  const valid = AUDIO_FX_PRESETS.some(([id]) => id === preset) ? preset : "off";
  const params = audioFxParams(valid);
  if (params.enabled && !pcAudioGraph) {
    const g = ensureAudioFxGraph();
    if (!g) {
      pcAudioFxPreset = "off";
      lsSet("rootv.audioFx", "off");
      if (fromUser) toast("当前视频源受跨域限制，无法启用音效增强", true);
      if (watching) renderPc();
      return false;
    }
  }
  pcAudioFxPreset = valid;
  lsSet("rootv.audioFx", valid);
  if (pcAudioGraph) {
    const { ctx, low, mid, high, comp, gain } = pcAudioGraph;
    try {
      if (ctx.state === "suspended" && params.enabled) ctx.resume().catch(() => {});
      const t = ctx.currentTime;
      if (!params.enabled) {
        low.gain.setTargetAtTime(0, t, 0.04);
        mid.gain.setTargetAtTime(0, t, 0.04);
        high.gain.setTargetAtTime(0, t, 0.04);
        comp.threshold.setTargetAtTime(0, t, 0.04);
        comp.knee.setTargetAtTime(0, t, 0.04);
        comp.ratio.setTargetAtTime(1, t, 0.04);
        gain.gain.setTargetAtTime(1, t, 0.04);
      } else {
        low.gain.setTargetAtTime(params.lowGain, t, 0.04);
        mid.gain.setTargetAtTime(params.midGain, t, 0.04);
        high.gain.setTargetAtTime(params.highGain, t, 0.04);
        comp.threshold.setTargetAtTime(params.threshold, t, 0.04);
        comp.knee.setTargetAtTime(params.knee, t, 0.04);
        comp.ratio.setTargetAtTime(params.ratio, t, 0.04);
        comp.attack.setTargetAtTime(params.attack, t, 0.04);
        comp.release.setTargetAtTime(params.release, t, 0.04);
        gain.gain.setTargetAtTime(params.masterGain, t, 0.04);
      }
    } catch (_) {
      if (fromUser) toast("当前视频源受跨域限制，无法启用音效增强", true);
    }
  }
  if (fromUser) pcOsd("ear", params.enabled ? "音效：" + params.label : "音效：关闭");
  if (watching) renderPc();
  return true;
}

function pcMediaInfo(w) {
  w = w || watching;
  if (!w || w.kind === "live") return null;
  const fav = favCanonical(w);
  if (fav && fav.key && fav.site) {
    return {
      key: fav.key,
      site: fav.site,
      title: fav.title || w.title || w.name || fav.key,
      art: fav.art || w.poster || "",
      play: fav.play || null,
    };
  }
  if (w.again && w.again.url) {
    const u = String(w.again.url).trim();
    if (u) {
      const key = ("web:" + u.replace(/^https?:\/\//i, "").replace(/[^\w:/=?.-]+/g, "_")).slice(0, 200);
      return {
        key,
        site: "web",
        title: String(w.title || w.name || "网页视频").slice(0, 120),
        art: String(w.poster || ""),
        play: { kind: "cast", url: u },
      };
    }
  }
  return null;
}
function pcMediaKey(w) {
  const info = pcMediaInfo(w);
  return info ? info.key : "";
}
function resetPcCombo7State() {
  pcChapters = [];
  pcBookmarks = [];
  pcMarksSig = "";
  pcAb = { a: null, b: null };
  clearSub2();
  renderPcMarks();
  renderPcAb();
}
function clearSub2() {
  pcSub2.name = "";
  pcSub2.cues = [];
  pcSub2.embN = -1;
  renderPcSub2();
}
function renderPcSub2() {
  const box = $("pcSub2");
  if (!box) return;
  if (!watching || !pcSub2.cues.length) {
    box.hidden = true;
    box.textContent = "";
    return;
  }
  const text = cueAtTime(pcSub2.cues, pcPos());
  if (!text) {
    box.hidden = true;
    box.textContent = "";
    return;
  }
  box.textContent = text;
  box.style.opacity = String(pcSub2.opacity != null ? pcSub2.opacity : 0.9);
  box.hidden = false;
}
function renderPcAb() {
  const elAb = $("pcAbRange");
  if (!elAb) return;
  const dur = watching && watching.duration > 0 ? watching.duration : 0;
  if (!dur || pcAb.a == null) { elAb.hidden = true; return; }
  const aFrac = Math.min(1, Math.max(0, pcAb.a / dur));
  const bFrac = pcAb.b != null && pcAb.b > pcAb.a ? Math.min(1, Math.max(aFrac, pcAb.b / dur)) : Math.min(1, aFrac + 0.008);
  elAb.style.left = (aFrac * 100).toFixed(2) + "%";
  elAb.style.width = Math.max(0.5, (bFrac - aFrac) * 100).toFixed(2) + "%";
  elAb.hidden = false;
}
function renderPcMarks() {
  const box = $("pcMarks");
  if (!box) return;
  const dur = watching && watching.duration > 0 ? watching.duration : 0;
  const sig = dur + "|" + pcChapters.map((c) => c.start + ":" + c.title).join(",") + "|" + pcBookmarks.map((b) => b.id + ":" + b.position).join(",");
  if (sig === pcMarksSig) return;
  pcMarksSig = sig;
  if (!dur || (!pcChapters.length && !pcBookmarks.length)) {
    box.replaceChildren();
    return;
  }
  const frag = document.createDocumentFragment();
  for (const ch of pcChapters) {
    const start = Number(ch.start) || 0;
    if (start <= 0 || start >= dur) continue;
    const dot = document.createElement("button");
    dot.type = "button";
    dot.className = "pcmark-ch";
    dot.style.left = ((start / dur) * 100).toFixed(2) + "%";
    dot.title = clock(start) + " · " + (ch.title || "章节");
    dot.setAttribute("aria-label", dot.title);
    dot.addEventListener("pointerdown", (e) => e.stopPropagation());
    dot.onclick = (e) => { e.stopPropagation(); pcSeek(start, true); };
    frag.appendChild(dot);
  }
  for (const bm of pcBookmarks) {
    const pos = Number(bm.position) || 0;
    if (pos < 0 || pos > dur) continue;
    const pin = document.createElement("button");
    pin.type = "button";
    pin.className = "pcmark-bm";
    pin.style.left = ((pos / dur) * 100).toFixed(2) + "%";
    pin.title = "书签 " + clock(pos) + (bm.note ? " · " + bm.note : "");
    pin.setAttribute("aria-label", pin.title);
    pin.addEventListener("pointerdown", (e) => e.stopPropagation());
    pin.onclick = (e) => { e.stopPropagation(); pcSeek(pos, true); pcOsd("bookmark", "书签 " + clock(pos)); };
    frag.appendChild(pin);
  }
  box.replaceChildren(frag);
}
async function loadPcChaptersAndBookmarks(w) {
  if (!w || w.kind === "live") return;
  const sid = w.sid;
  const libId = w.again && w.again.library && /^[0-9a-f]{16}$/.test(String(w.again.library)) ? String(w.again.library) : "";
  if (libId) {
    call("GET", "api/library/chapters/" + libId).then((ans) => {
      if (!watching || watching.sid !== sid) return;
      if (ans && ans.ok && Array.isArray(ans.chapters) && ans.chapters.length) {
        pcChapters = ans.chapters;
        renderPcMarks();
      }
    }).catch(() => {});
  } else {
    const desc = (w.item && (w.item.desc || w.item.description || w.item.intro)) || w.desc || w.description || "";
    if (desc) {
      pcChapters = parseTimestampChapters(desc, w.duration || 0);
      renderPcMarks();
    }
  }
  const key = pcMediaKey(w);
  if (key) {
    call("GET", "api/bookmarks?key=" + encodeURIComponent(key)).then((ans) => {
      if (!watching || watching.sid !== sid) return;
      if (ans && ans.ok && Array.isArray(ans.items)) {
        pcBookmarks = ans.items;
        renderPcMarks();
      }
    }).catch(() => {});
  }
}
function pcSetAbA() {
  if (!watching || !watching.seekable) return;
  pcAb.a = Math.round(pcPos() * 10) / 10;
  if (pcAb.b != null && pcAb.b <= pcAb.a + 0.5) pcAb.b = null;
  renderPcAb();
  renderPc();
  pcOsd("check", "已设起点 A：" + clock(pcAb.a));
}
function pcSetAbB() {
  if (!watching || !watching.seekable) return;
  const pos = Math.round(pcPos() * 10) / 10;
  if (pcAb.a == null) { toast("请先设起点 A（[）", true); return; }
  if (pos <= pcAb.a + 0.5) { toast("终点 B 必须晚于起点 A 至少 0.5 秒", true); return; }
  pcAb.b = pos;
  renderPcAb();
  renderPc();
  pcOsd("check", "复读区间：" + clock(pcAb.a) + " – " + clock(pcAb.b));
}
function pcClearAb() {
  pcAb = { a: null, b: null };
  renderPcAb();
  if (watching) renderPc();
  pcOsd("x", "已清除复读区间");
}
function formatFrameClock(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const ms = Math.floor((s - Math.floor(s)) * 1000);
  return clock(Math.floor(s)) + "." + String(ms).padStart(3, "0");
}
function pcFrameStep(dir) {
  if (!watching || !watching.seekable) return;
  const v = $("watchVideo");
  if (v && !v.paused) { try { v.pause(); } catch (_) {} }
  const next = frameStepPos(pcPos(), watching.duration || 0, dir, 24);
  pcSeek(next, true);
  pcOsd("play", "逐帧 · " + formatFrameClock(next));
}
function openAddBookmarkModal() {
  if (!watching) return;
  const info = pcMediaInfo(watching);
  if (!info) { toast("当前播放源暂不支持添加书签", true); return; }
  const pos = Math.round(pcPos() * 10) / 10;
  const dur = Math.round(watching.duration || 0);
  const activeCh = activeChapterAt(pcChapters, pos);
  const meta = el("p", "bm-modal-meta", "时间点：" + clock(pos) + (dur ? " / " + clock(dur) : ""));
  const inp = el("input", "field bm-modal-input");
  inp.type = "text";
  inp.maxLength = 200;
  inp.placeholder = "输入笔记（可选）";
  inp.value = activeCh && activeCh.title ? activeCh.title : "";
  const cancelBtn = el("button", "ghost", "取消");
  cancelBtn.type = "button";
  cancelBtn.onclick = () => closeSheets();
  const saveBtn = el("button", "btn pri", "保存书签");
  saveBtn.type = "button";
  const form = el("form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    saveBtn.disabled = true;
    try {
      const payload = {
        key: info.key,
        site: info.site,
        title: String(info.title || watching.title || watching.name || "视频").slice(0, 120),
        note: inp.value.trim().slice(0, 200),
        position: pos,
        duration: dur,
        art: info.art || "",
      };
      if (info.play && typeof info.play === "object") payload.play = info.play;
      const ans = await call("POST", "api/bookmarks/add", payload);
      if (!ans || !ans.ok) {
        toast((ans && ans.error) || "保存书签失败", true);
        saveBtn.disabled = false;
        return;
      }
      if (Array.isArray(ans.items)) pcBookmarks = ans.items;
      else if (ans.bookmark) pcBookmarks.push(ans.bookmark);
      renderPcMarks();
      closeSheets();
      toast("已添加书签 " + clock(pos));
    } catch (err) {
      saveBtn.disabled = false;
      if (err instanceof SignedOut) signedOut();
      else toast("保存书签失败", true);
    }
  };
  const acts = el("div", "bm-modal-acts");
  acts.append(cancelBtn, saveBtn);
  form.append(meta, inp, acts);
  modal("添加书签", form);
  setTimeout(() => { inp.focus(); inp.select(); }, 20);
}
async function importLocalSubtitle2(file) {
  if (!file || !watching) return;
  let buf;
  try { buf = await file.arrayBuffer(); } catch (_) { toast("副字幕文件读取失败", true); return; }
  let text = new TextDecoder("utf-8", { fatal: false }).decode(buf);
  if ((text.match(/\uFFFD/g) || []).length > 0) {
    try { text = new TextDecoder("gb18030").decode(buf); } catch (_) {}
  }
  const cues = parseSubtitleFile(file.name, text);
  if (!cues.length) { toast("没有解析到有效副字幕", true); return; }
  pcSub2.name = file.name;
  pcSub2.cues = cues;
  pcSub2.embN = -1;
  renderPcSub2();
  renderPc();
  pcOsd("check", "已加载副字幕：" + cues.length + " 条");
}
async function loadEmbeddedSub2(s) {
  if (!watching || !watching.subsUrl || !s) return;
  try {
    const resp = await fetch(watching.subsUrl + s.n + ".vtt", { credentials: "same-origin", cache: "no-store" });
    if (!resp.ok) { toast("这条副字幕取不到", true); return; }
    const text = await resp.text();
    const cues = parseSubtitleFile("embedded.vtt", text);
    if (!cues.length) { toast("这条副字幕暂时没有内容", true); return; }
    pcSub2.name = s.label || "内嵌副字幕";
    pcSub2.cues = cues;
    pcSub2.embN = s.n;
    renderPcSub2();
    renderPc();
    pcOsd("check", "副字幕：" + pcSub2.name);
  } catch (_) {
    toast("副字幕加载失败", true);
  }
}
function buildFxMenu(menu) {
  const audioLbl = el("div"); audioLbl.className = "pcmenu-label"; audioLbl.textContent = "音效增强"; menu.appendChild(audioLbl);
  const audioRow = el("div"); audioRow.className = "pcmenu-row";
  for (const [id, label] of AUDIO_FX_PRESETS) {
    const b = el("button");
    b.type = "button";
    b.textContent = label;
    b.setAttribute("aria-pressed", String(pcAudioFxPreset === id));
    b.onclick = () => {
      setAudioFx(id, true);
      for (const other of audioRow.querySelectorAll("button")) other.setAttribute("aria-pressed", String(other.dataset.preset === pcAudioFxPreset));
    };
    b.dataset.preset = id;
    audioRow.appendChild(b);
  }
  menu.appendChild(audioRow);

  const sep1 = el("div"); sep1.className = "pcmenu-sep"; menu.appendChild(sep1);
  const curFx = loadVideoFx();
  const colorHead = el("div"); colorHead.className = "pcfx-head";
  const colorLbl = el("div"); colorLbl.className = "pcmenu-label"; colorLbl.textContent = "画面色彩";
  const resetBtn = el("button"); resetBtn.type = "button"; resetBtn.className = "pcfx-reset"; resetBtn.textContent = "重置";
  colorHead.append(colorLbl, resetBtn);
  menu.appendChild(colorHead);

  const presetRow = el("div"); presetRow.className = "pcmenu-row";
  const sliderRefs = [];
  const syncSliders = (cfg) => {
    for (const ref of sliderRefs) {
      ref.input.value = String(cfg[ref.key]);
      ref.val.textContent = cfg[ref.key] + "%";
    }
    const fStr = buildVideoFilter(cfg);
    for (const btn of presetRow.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.filter === fStr));
    }
  };
  for (const [, label, presetCfg] of VIDEO_FX_PRESETS) {
    const b = el("button");
    b.type = "button";
    b.textContent = label;
    b.dataset.filter = buildVideoFilter(presetCfg);
    b.setAttribute("aria-pressed", String(buildVideoFilter(curFx) === b.dataset.filter));
    b.onclick = () => {
      const next = applyVideoFx(presetCfg, true);
      syncSliders(next);
    };
    presetRow.appendChild(b);
  }
  menu.appendChild(presetRow);

  const sliders = [
    ["brightness", "亮度", 60, 140],
    ["contrast", "对比度", 60, 140],
    ["saturate", "饱和度", 0, 180],
    ["sepia", "暖色", 0, 40],
  ];
  for (const [key, label, min, max] of sliders) {
    const row = el("label"); row.className = "pcfx-slider";
    const nameEl = el("span", "", label);
    const inp = el("input");
    inp.type = "range"; inp.min = String(min); inp.max = String(max); inp.step = "1"; inp.value = String(curFx[key]);
    const valEl = el("span", "", curFx[key] + "%");
    inp.oninput = () => {
      curFx[key] = Number(inp.value);
      const next = applyVideoFx(curFx, true);
      syncSliders(next);
    };
    sliderRefs.push({ key, input: inp, val: valEl });
    row.append(nameEl, inp, valEl);
    menu.appendChild(row);
  }
  resetBtn.onclick = () => {
    Object.assign(curFx, VIDEO_FX_DEFAULT);
    const next = applyVideoFx(VIDEO_FX_DEFAULT, true);
    syncSliders(next);
  };

  if (watching && watching.seekable) {
    const sep2 = el("div"); sep2.className = "pcmenu-sep"; menu.appendChild(sep2);
    const abLbl = el("div"); abLbl.className = "pcmenu-label";
    abLbl.textContent = "A-B 复读" + (pcAb.a != null ? "（" + clock(pcAb.a) + (pcAb.b != null ? " – " + clock(pcAb.b) : " – …") + "）" : "");
    menu.appendChild(abLbl);
    const abRow = el("div"); abRow.className = "pcmenu-row";
    const mkAb = (txt, fn, active) => {
      const b = el("button"); b.type = "button"; b.textContent = txt;
      if (active) b.setAttribute("aria-pressed", "true");
      b.onclick = () => { fn(); closeMenu(); };
      return b;
    };
    abRow.append(
      mkAb("设 A", pcSetAbA, pcAb.a != null),
      mkAb("设 B", pcSetAbB, pcAb.b != null),
      mkAb("清除", pcClearAb, false),
    );
    menu.appendChild(abRow);
  }

  if (pcChapters.length > 0) {
    const sep3 = el("div"); sep3.className = "pcmenu-sep"; menu.appendChild(sep3);
    const chLbl = el("div"); chLbl.className = "pcmenu-label"; chLbl.textContent = "章节（" + pcChapters.length + "）"; menu.appendChild(chLbl);
    const chList = el("div"); chList.className = "pcfx-chs";
    const activeCh = activeChapterAt(pcChapters, pcPos());
    for (const ch of pcChapters) {
      const b = el("button");
      b.type = "button";
      b.className = "pcfx-ch" + (activeCh === ch ? " on" : "");
      b.innerHTML = `<span>${esc(ch.title || "章节")}</span><small>${esc(clock(ch.start || 0))}</small>`;
      b.onclick = () => { closeMenu(); pcSeek(Number(ch.start) || 0, true); };
      chList.appendChild(b);
    }
    menu.appendChild(chList);
  }
}

const subSearchState = { query: "", busy: false, items: [], hint: "", notes: "", configured: false, cfg: null };
async function openSubSearchSheet(initialQuery) {
  const sheet = $("subSearchSheet");
  if (!sheet) return;
  subSearchState.query = String(initialQuery || "").trim();
  subSearchState.items = [];
  subSearchState.hint = "";
  subSearchState.notes = "";
  renderSubSearchSheet();
  openSheet(sheet);
  try {
    const cfg = await call("GET", "api/subtitles/config");
    if (cfg && cfg.ok) {
      subSearchState.cfg = cfg;
      subSearchState.configured = !!(cfg.opensubtitles_set || cfg.assrt_set);
      renderSubSearchSheet();
    }
  } catch (_) {}
  if (subSearchState.query && subSearchState.configured) runSubSearch(subSearchState.query);
}
async function runSubSearch(q) {
  const query = String(q || "").trim();
  if (!query) { toast("请输入要搜索的字幕关键词", true); return; }
  subSearchState.query = query;
  subSearchState.busy = true;
  subSearchState.hint = "";
  subSearchState.notes = "";
  renderSubSearchSheet();
  try {
    const ans = await call("GET", "api/subtitles/search?q=" + encodeURIComponent(query) + "&lang=zh,en");
    subSearchState.busy = false;
    if (!ans || !ans.ok) {
      subSearchState.items = [];
      subSearchState.hint = (ans && ans.error) || "搜索字幕失败";
    } else {
      subSearchState.configured = !!ans.configured;
      subSearchState.items = Array.isArray(ans.items) ? ans.items : [];
      subSearchState.hint = ans.hint || "";
      subSearchState.notes = ans.notes || "";
    }
  } catch (err) {
    subSearchState.busy = false;
    if (err instanceof SignedOut) signedOut();
    else subSearchState.hint = "网络不通，请稍后重试";
  }
  renderSubSearchSheet();
}
async function fetchAndMountSub(item, slot) {
  if (!item || !item.provider || !item.file_id) return;
  toast("正在下载字幕…");
  try {
    const ans = await call("POST", "api/subtitles/fetch", { provider: item.provider, file_id: item.file_id });
    if (!ans || !ans.ok || !ans.vtt) {
      toast((ans && ans.error) || "字幕下载失败", true);
      return;
    }
    const cues = parseSubtitleFile("online.vtt", ans.vtt);
    if (!cues.length) { toast("下载到的字幕内容为空", true); return; }
    const name = String(ans.name || item.title || "在线字幕").slice(0, 60);
    if (slot === "sub2") {
      pcSub2.name = name;
      pcSub2.cues = cues;
      pcSub2.embN = -1;
      renderPcSub2();
      renderPc();
      pcOsd("check", "已设为副字幕：" + name);
    } else {
      subsClear();
      subs.n = -2;
      subs.extName = name;
      subs.rawCues = cues;
      subs.shift = 0;
      subs.offset = showSubsOffset(watching);
      subsTextTrack();
      subsRenderTrack();
      renderPc();
      pcOsd("check", "已设为主字幕：" + name);
    }
    closeSheets();
  } catch (err) {
    if (err instanceof SignedOut) signedOut();
    else toast("字幕下载失败", true);
  }
}
function renderSubSearchSheet() {
  const body = $("subSearchBody");
  if (!body) return;
  const cfg = subSearchState.cfg;
  const adminForm = cfg && cfg.admin
    ? `<details class="subsearch-cfg"${!subSearchState.configured ? " open" : ""}>
        <summary>管理员配置在线字幕密钥（OpenSubtitles ${cfg.opensubtitles_set ? "已配置" : "未配置"} / 射手网 ${cfg.assrt_set ? "已配置" : "未配置"}）</summary>
        <form class="subsearch-cfg-body" id="subSearchCfgForm" autocomplete="off">
          <label>OpenSubtitles API Key<input type="password" class="field" name="opensubtitles_key" placeholder="${cfg.opensubtitles_set ? "留空保持不变" : "填入密钥"}"></label>
          <label>射手网 Assrt Token<input type="password" class="field" name="assrt_key" placeholder="${cfg.assrt_set ? "留空保持不变" : "填入 Token"}"></label>
          <div class="subsearch-cfg-acts"><button type="submit" class="btn sm pri">保存密钥</button></div>
        </form>
      </details>`
    : "";
  let statusText = "";
  if (subSearchState.busy) statusText = "正在搜索字幕…";
  else if (subSearchState.hint) statusText = subSearchState.hint;
  else if (subSearchState.items.length) statusText = "找到 " + subSearchState.items.length + " 条字幕" + (subSearchState.notes ? " · " + subSearchState.notes : "");
  else if (subSearchState.query) statusText = "未找到匹配字幕";
  else statusText = "输入片名搜索 OpenSubtitles / 射手网字幕";

  const listHTML = subSearchState.items.map((it, idx) => {
    const meta = [it.provider === "assrt" ? "射手网" : "OpenSubtitles", it.lang, it.format, it.downloads ? it.downloads + " 次下载" : ""].filter(Boolean).join(" · ");
    return `<div class="subsearch-row">
      <div class="subsearch-tx"><b>${esc(it.title || "字幕 " + (idx + 1))}</b><small>${esc(meta)}</small></div>
      <div class="subsearch-acts">
        <button type="button" class="btn sm pri" data-sub-pick="${idx}" data-sub-slot="sub1">设为主字幕</button>
        <button type="button" class="btn sm" data-sub-pick="${idx}" data-sub-slot="sub2">设为副字幕</button>
      </div>
    </div>`;
  }).join("");

  body.innerHTML = `<form class="subsearch-form" id="subSearchForm" autocomplete="off">
      <input type="search" class="field" id="subSearchInput" value="${esc(subSearchState.query)}" placeholder="输入影片或剧集名称" maxlength="120">
      <button type="submit" class="btn pri" ${subSearchState.busy ? "disabled" : ""}>搜索</button>
    </form>
    <p class="subsearch-status">${esc(statusText)}</p>
    <div class="subsearch-list">${listHTML}</div>
    ${adminForm}`;
  const form = $("subSearchForm");
  if (form) {
    form.onsubmit = (e) => {
      e.preventDefault();
      runSubSearch(($("subSearchInput") && $("subSearchInput").value) || "");
    };
  }
  for (const btn of qsa("[data-sub-pick]", body)) {
    btn.onclick = () => {
      const idx = Number(btn.dataset.subPick);
      const it = subSearchState.items[idx];
      if (it) fetchAndMountSub(it, btn.dataset.subSlot || "sub1");
    };
  }
  const cfgForm = $("subSearchCfgForm");
  if (cfgForm) {
    cfgForm.onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(cfgForm);
      const payload = {};
      const osKey = String(fd.get("opensubtitles_key") || "").trim();
      const asKey = String(fd.get("assrt_key") || "").trim();
      if (osKey) payload.opensubtitles_key = osKey;
      if (asKey) payload.assrt_key = asKey;
      if (!Object.keys(payload).length) { toast("请填写要保存的密钥", true); return; }
      try {
        const ans = await call("POST", "api/admin/subtitles/config", payload);
        if (!ans || !ans.ok) { toast((ans && ans.error) || "保存失败", true); return; }
        subSearchState.cfg = Object.assign({}, subSearchState.cfg || {}, { opensubtitles_set: !!ans.opensubtitles_set, assrt_set: !!ans.assrt_set, admin: true });
        subSearchState.configured = !!(ans.opensubtitles_set || ans.assrt_set);
        toast("已保存字幕搜索密钥");
        renderSubSearchSheet();
      } catch (err) {
        if (err instanceof SignedOut) signedOut();
        else toast("保存失败", true);
      }
    };
  }
}
function vttSeconds(t) { return subTimeSec(t); }
function vttCues(text) { return parseVttCues(text); }
async function importLocalSubtitle(file) {
  if (!file || !watching) return;
  let buf;
  try { buf = await file.arrayBuffer(); } catch (_) { toast("字幕文件读取失败", true); return; }
  let text = new TextDecoder("utf-8", { fatal: false }).decode(buf);
  if ((text.match(/\uFFFD/g) || []).length > 0) {
    try { text = new TextDecoder("gb18030").decode(buf); } catch (_) { /* 浏览器不支持 gb18030 时保留 UTF-8 结果 */ }
  }
  const cues = parseSubtitleFile(file.name, text);
  if (!cues.length) { toast("没有解析到有效字幕", true); return; }
  subsClear();
  subs.n = -2;
  subs.extName = file.name;
  subs.rawCues = cues;
  subs.shift = 0;
  subs.offset = showSubsOffset(watching);
  subsTextTrack();
  subsRenderTrack();
  renderPc();
  pcOsd("check", "已导入字幕：" + cues.length + " 条");
}
async function subsLoad(n) {
  if (!watching) return;
  const gen = subs.gen, w = watching, s = (w.subs || []).find((x) => x.n === n);
  subs.n = n;
  const track = subsTextTrack();
  track.mode = "showing";
  const p = w.player;
  // 封装着放的：要等列表给了 origin 才知道怎么挪。
  if (!p.vod && p.origin == null) { subs.timer = setTimeout(() => { if (subs.gen === gen) subsLoad(n); }, 500); return; }
  const shift = p.vod ? 0 : p.origin - (w.start || 0);
  subs.shift = shift;
  // 还是这一条字幕：同一个片子的字幕地址没变（watching 换了个对象也算，比如又点了一下同一个），没换片、没关字幕。
  const still = () => subs.gen === gen && !!watching && watching.subsUrl === w.subsUrl;
  let partial = false;
  try {
    const response = await fetch(w.subsUrl + n + ".vtt" + (subs.after ? "?after=" + subs.after.toFixed(3) : ""), { credentials: "same-origin", cache: "no-store" });
    if (!still()) return;
    if (!response.ok) {
      // 一条都还没取到就说放不了（这条字幕本来就放不了）；取到过的是一时出错：过一会儿再试，别就此不取了。
      if (!subs.after && !subs.seen.size && response.status === 404) { toast("这条字幕取不到", true); return; }
      subsRetry(n, gen, still, "HTTP " + response.status);
      return;
    }
    subs.fails = 0;
    partial = response.headers.get("X-RTV-Partial") === "1";
    const totalOffset = shift + (subs.offset || 0);
    for (const [a, b, body] of vttCues(await response.text())) {
      const key = a + "|" + b + "|" + body;
      if (subs.seen.has(key)) continue;
      subs.seen.add(key);
      subs.after = Math.max(subs.after, b);
      subs.rawCues.push([a, b, body]);
      for (const [sa, sb, sbody] of applyCueOffset([[a, b, body]], totalOffset)) {
        try { track.addCue(new VTTCue(sa, sb, sbody)); } catch (error) { /* 时间不对的那一条不要 */ }
      }
    }
  } catch (error) {
    if (!still()) return;
    subsRetry(n, gen, still, "连不上");
    return;
  }
  // 网盘上的内嵌字幕还在边放边抽：过一会儿再取新的。
  if (partial || (s && s.live)) subs.timer = setTimeout(() => { if (still()) subsLoad(n); }, SUBS_POLL_MS);
}
function subsRetry(n, gen, still, why) {
  subs.fails++;
  diagNote("subs", { why, fails: subs.fails });
  clearTimeout(subs.timer);
  subs.timer = setTimeout(() => { if (still()) subsLoad(n); }, Math.min(SUBS_RETRY_MAX_MS, SUBS_POLL_MS * 2 ** (subs.fails - 1)));
}

// 不动鼠标 3 秒后收起控制条和上面的标题（暂停、选集、菜单或快捷键表开着、用键盘把焦点移到了控制条或标题栏的按钮
// 上时不收）。用鼠标点过的按钮、进度条焦点也留在那儿，那不算：以前点一下进度条、播放键，控制条就一直不收了
// （全屏时最显眼）。键盘移过去的焦点浏览器标成 :focus-visible。
let idleTimer = 0;
function pcKeyFocusIn(el) {
  const a = document.activeElement;
  if (!el || !a || !el.contains(a)) return false;
  try { return a.matches(":focus-visible"); } catch { return true; }
}
function pcActive() {
  const box = $("pcBox");
  box.classList.remove("idle");
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => {
    const v = $("watchVideo");
    if (!watching || v.paused || !$("pcParts").hidden || !$("pcMenu").hidden || !$("pcUpNext").hidden || !$("pcKeys").hidden
        || pcKeyFocusIn($("pcCtl")) || pcKeyFocusIn(qs("#pcwin .pchead"))) return;
    box.classList.add("idle");
  }, 3000);
}

// 进度条：点、拖、键盘（← → 10 秒，Home / End）。拖的时候只动滑块、时间和上面的时间气泡（seekPreview，一帧画一次），
// 松手才真跳一次，松手就发（点播是浏览器另开一个 Range 请求，HLS 是中转从那里重起一路）。
(function seekBar() {
  const bar = $("pcSeek"), tip = $("pcTip");
  $("pcKnob").innerHTML = knobSVG();          // 滑块是小电视（console.css 的 .knob）
  let drag = false;
  const at = (event) => {
    const r = bar.getBoundingClientRect();
    return Math.min(1, Math.max(0, (event.clientX - r.left) / r.width)) * (watching ? watching.duration || 0 : 0);
  };
  const showTip = (event) => {
    if (!watching || !watching.duration || !watching.seekable) { tip.hidden = true; pcPreviewHideImg(); return; }
    const r = bar.getBoundingClientRect();
    const xPos = Math.min(r.width, Math.max(0, event.clientX - r.left));
    tip.hidden = false;
    pcPreviewUpdate(at(event), xPos);
  };
  bar.addEventListener("pointerdown", (event) => {
    if (!watching || !watching.seekable || !watching.duration || event.button > 0) return;
    event.preventDefault();
    drag = true;
    bar.classList.add("drag");
    try { bar.setPointerCapture(event.pointerId); } catch (_) {}
    clearTimeout(skipTimer); clearTimeout(seekTimer);
    watching.preview = at(event);
    seekPreview(watching.preview); showTip(event);
  });
  bar.addEventListener("pointermove", (event) => {
    showTip(event);
    if (!drag || !watching) return;
    watching.preview = at(event);
    seekPreview(watching.preview);
  });
  const end = (event, cancel) => {
    if (!drag) return;
    drag = false;
    bar.classList.remove("drag");
    tip.hidden = true;
    clearTimeout(pcPreviewTimer); pcPreviewWant = ""; pcPreviewHideImg();
    if (!watching) return;
    const prev = watching.preview;
    const raw = cancel ? null : at(event);
    const target = cancel ? null : seekCommitTarget(prev, raw, event && event.type);
    watching.preview = null;
    if (target == null) { if (watching.seeking != null) seekRestart(watching.seeking); else renderPc(); return; }
    skipAt = performance.now();
    pcSeek(target, true);     // 松手了，要去的地方定了：马上跳（450 毫秒的等是给连着来的跳转用的）
    if (document.activeElement === bar) bar.blur();
  };
  bar.addEventListener("pointerup", (event) => end(event, false));
  bar.addEventListener("pointercancel", (event) => end(event, true));
  bar.addEventListener("lostpointercapture", (event) => { if (drag) end(event, false); });
  bar.addEventListener("pointerleave", () => { if (!drag) { tip.hidden = true; clearTimeout(pcPreviewTimer); pcPreviewWant = ""; pcPreviewHideImg(); } });
  bar.addEventListener("keydown", (event) => {
    if (!watching || !watching.seekable) return;
    if (event.key === "Home") { event.preventDefault(); event.stopPropagation(); pcSeek(0); }
    else if (event.key === "End" && watching.duration) { event.preventDefault(); event.stopPropagation(); pcSeek(watching.duration - 3); }
  });
})();
// 画面多宽（拖动改大小、放大、竖着的视频）：窄了收起控制条上次要的按钮（.compact、.tiny），不在 renderPc 里每次量
// （那会逼浏览器重排）。按画面量，不按小窗：选集开在旁边时小窗宽，控制条还是画面那么宽。
new ResizeObserver(() => {
  const w = $("pcwin"), width = $("pcBox").offsetWidth, full = pcIsFull();
  w.classList.toggle("compact", !w.hidden && width > 0 && width < 560 && !full);
  w.classList.toggle("tiny", !w.hidden && width > 0 && width < 340 && !full);
}).observe($("pcBox"));

$("pcPlay").onclick = pcTogglePlay;
$("pcBack").onclick = () => pcSkip(-10);
$("pcFwd").onclick = () => pcSkip(10);
// 下一集：播放器左下角、正在播放栏、N 键共用。选集里有下一集就放；片库剧集放到头了说一声；UP 主台是下一个；
// 别的（直播）是这一组的下一台。
function pcNextStep() {
  const next = nextPart();
  if (next) playPart(next.n, next.note);
  else if (watching && watching.parts && watching.parts.kind === "library") toast("当前版本已播放完毕");
  else if (pcStepUp()) { if (!watching.busy) startDirect({ channel: watching.channel, step: 1 }, { group: watching.group }); }
  else stepChannel(1);
}
$("pcNext").onclick = pcNextStep;
$("pcMute").onclick = pcToggleMute;
$("pcRush").onclick = () => { if (watching && watching.player && watching.player.rush) watching.player.rush(); };
$("pcVol").oninput = () => {
  const v = $("watchVideo");
  v.volume = Number($("pcVol").value);
  v.muted = v.volume === 0;
  lsSet("rootv.volume", String(v.volume));
  lsSet("rootv.muted", v.muted ? "1" : "0");
  renderPc();
};
$("pcPartsBtn").onclick = () => { if ($("pcParts").hidden) openParts(); else closeParts(); };
$("pcPartsX").onclick = closeParts;
$("pcFull").onclick = pcToggleFull;
$("pcPip").onclick = pcTogglePip;
$("pcPipNote").onclick = (event) => { event.stopPropagation(); closeDocPip(); };
$("pcRate").onclick = () => openMenu("rate");
$("pcQuality").onclick = () => openMenu("quality");
$("pcSkip").onclick = () => { if (watching && watching.kind === "video" && watching.seekable) openMenu("skip"); };
if ($("pcAudio")) $("pcAudio").onclick = () => { if (watching && Array.isArray(watching.audios) && watching.audios.length > 1) openMenu("audio"); };
$("pcSubs").onclick = () => { if (watching && watching.kind === "video") openMenu("subs"); };
if ($("pcFx")) $("pcFx").onclick = () => { if (watching) openMenu("fx"); };
if ($("pcMark")) $("pcMark").onclick = openAddBookmarkModal;
if ($("pcAspect")) $("pcAspect").onclick = cycleAspectMode;
if ($("pcShot")) $("pcShot").onclick = pcTakeScreenshot;
$("pcSubFile").addEventListener("change", (event) => {
  const file = event.target && event.target.files && event.target.files[0];
  if (file) importLocalSubtitle(file);
  event.target.value = "";
});
if ($("pcSubFile2")) $("pcSubFile2").addEventListener("change", (event) => {
  const file = event.target && event.target.files && event.target.files[0];
  if (file) importLocalSubtitle2(file);
  event.target.value = "";
});
$("watchLine").onclick = () => { if (canPickLine()) openMenu("line"); };
$("pcMenu").addEventListener("keydown", (event) => {
  const items = [...$("pcMenu").querySelectorAll("button")], at = items.indexOf(document.activeElement);
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault(); event.stopPropagation();
    items[(at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
  }
});
$("pcFromStart").onclick = () => { $("pcResume").hidden = true; seekRestart(0, "start"); };
$("pcResumeX").onclick = () => { $("pcResume").hidden = true; };
// 触屏：标题和控制条收着时，点一下画面只是把它们叫出来（不暂停），关闭、全屏这些按钮才点得到。
// 长按右侧 40% 画面（>350ms）临时 2× 快进，松手恢复原速且不触发暂停。
const ASPECT_MODES = [["fit", "原始"], ["fill", "铺满"], ["169", "16:9"], ["219", "21:9"]];
function loadAspectMode() {
  const v = lsGet("rootv.aspect", "fit");
  return ASPECT_MODES.some(([id]) => id === v) ? v : "fit";
}
function applyAspectMode(mode) {
  const id = ASPECT_MODES.some(([k]) => k === mode) ? mode : "fit";
  const box = $("pcBox");
  if (box) {
    box.classList.remove("aspect-fill", "aspect-169", "aspect-219");
    if (id !== "fit") box.classList.add("aspect-" + id);
  }
  const btn = $("pcAspect");
  if (btn) btn.textContent = (ASPECT_MODES.find(([k]) => k === id) || ASPECT_MODES[0])[1];
  return id;
}
function cycleAspectMode() {
  const cur = loadAspectMode();
  const idx = ASPECT_MODES.findIndex(([k]) => k === cur);
  const next = ASPECT_MODES[(idx + 1) % ASPECT_MODES.length];
  lsSet("rootv.aspect", next[0]);
  applyAspectMode(next[0]);
  pcOsd("expand", "画面比例：" + next[1]);
}
applyAspectMode(loadAspectMode());

function pcTakeScreenshot() {
  const v = $("watchVideo");
  if (!watching || !v || !v.videoWidth || !v.videoHeight) {
    toast("当前还没有可截取的画面", true);
    return;
  }
  try {
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    const ctx = c.getContext("2d");
    if (!ctx) { toast("无法创建画布", true); return; }
    ctx.drawImage(v, 0, 0, c.width, c.height);
    const safeTitle = String(watching.title || watching.name || watching.channel || "video").replace(/[\\/:*?"<>|]+/g, "_").trim().slice(0, 40) || "video";
    const posStr = watching.kind === "live" ? "live" : clock(pcPos()).replace(/:/g, "-");
    const filename = `RooTV-${safeTitle}-${posStr}.png`;
    c.toBlob((blob) => {
      if (!blob) { toast("截图失败（画面受限）", true); return; }
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      pcOsd("camera", "已保存截图");
    }, "image/png");
  } catch (err) {
    toast(err && err.name === "SecurityError" ? "当前画面受跨域限制，无法截图" : "截图失败", true);
  }
}

const holdSpeed = { active: false, timer: 0, prevRate: 1, source: "", ptrId: null, suppressClick: false, clickClearTimer: 0 };
function holdSpeedCanRun() {
  const v = $("watchVideo");
  return !!(watching && v && !v.paused && !v.ended && watching.seekable && pcRateOk(watching.player));
}
function startHoldSpeed(source, ptrId) {
  holdSpeed.timer = 0;
  if (holdSpeed.active || !holdSpeedCanRun()) { holdSpeed.source = ""; return; }
  const v = $("watchVideo");
  holdSpeed.active = true;
  holdSpeed.source = source;
  holdSpeed.ptrId = ptrId == null ? null : ptrId;
  holdSpeed.prevRate = v.playbackRate || 1;
  if (source === "ptr") holdSpeed.suppressClick = true;
  const hr = getHoldRate();
  try { v.preservesPitch = true; v.webkitPreservesPitch = true; } catch (_) {}
  v.playbackRate = hr;
  pcOsdSticky("fwd", rateLabel(hr) + " 快进中");
}
function stopHoldSpeed(source) {
  if (source && holdSpeed.source && holdSpeed.source !== source) return;
  clearTimeout(holdSpeed.timer);
  holdSpeed.timer = 0;
  const wasActive = holdSpeed.active;
  const wasPtr = holdSpeed.source === "ptr";
  holdSpeed.active = false;
  holdSpeed.source = "";
  holdSpeed.ptrId = null;
  if (!wasActive) return;
  const v = $("watchVideo");
  if (v) v.playbackRate = holdSpeed.prevRate || 1;
  pcOsdHide();
  if (wasPtr) {
    clearTimeout(holdSpeed.clickClearTimer);
    holdSpeed.clickClearTimer = setTimeout(() => { holdSpeed.suppressClick = false; }, 320);
  }
}
window.addEventListener("blur", () => stopHoldSpeed(""));

// 硬件安全暗屏叠层亮度调节（禁止对 <video> 应用 CSS filter: brightness）
let pcBright = 1;
function applyPcBright(val) {
  pcBright = clampBrightness(val);
  const dim = $("pcDim");
  if (dim) dim.style.opacity = (1 - pcBright).toFixed(2);
}
const mobGest = { active: false, ptrId: null, startX: 0, startY: 0, rectLeft: 0, width: 0, height: 0, kind: "", startPos: 0, startVol: 1, startBright: 1, seekTarget: null };
function endMobGest() {
  if (!mobGest.active) return;
  const kind = mobGest.kind;
  const target = mobGest.seekTarget;
  mobGest.active = false;
  mobGest.ptrId = null;
  mobGest.kind = "";
  mobGest.seekTarget = null;
  if (!kind) return;
  holdSpeed.suppressClick = true;
  clearTimeout(holdSpeed.clickClearTimer);
  holdSpeed.clickClearTimer = setTimeout(() => { holdSpeed.suppressClick = false; }, 320);
  pcOsdHide();
  if (kind === "seek" && target != null && watching) {
    watching.preview = null;
    pcSeek(target, true);
  }
}

let pcTapShow = false;
$("pcBox").addEventListener("pointerdown", (event) => { pcTapShow = event.pointerType !== "mouse" && $("pcBox").classList.contains("idle"); }, true);
$("watchVideo").addEventListener("pointerdown", (event) => {
  if (event.pointerType === "mouse" && event.button !== 0) return;
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const v = $("watchVideo"), rect = v.getBoundingClientRect();
  if (event.pointerType === "touch" && watching && rect.width > 0 && rect.height > 0) {
    Object.assign(mobGest, {
      active: true, ptrId: event.pointerId,
      startX: event.clientX, startY: event.clientY, rectLeft: rect.left,
      width: rect.width, height: rect.height, kind: "",
      startPos: pcPos(), startVol: v.muted ? 0 : v.volume,
      startBright: pcBright, seekTarget: null,
    });
  }
  if (!holdSpeedCanRun()) return;
  if (!rect.width || event.clientX - rect.left < rect.width * 0.6) return;
  clearTimeout(holdSpeed.timer);
  holdSpeed.source = "ptr";
  holdSpeed.ptrId = event.pointerId;
  holdSpeed.timer = setTimeout(() => startHoldSpeed("ptr", event.pointerId), 350);
});
$("watchVideo").addEventListener("pointermove", (event) => {
  if (!mobGest.active || event.pointerId !== mobGest.ptrId || !watching) return;
  const dx = event.clientX - mobGest.startX;
  const dy = event.clientY - mobGest.startY;
  if (Math.hypot(dx, dy) > 10 && holdSpeed.timer) {
    clearTimeout(holdSpeed.timer);
    holdSpeed.timer = 0;
    if (holdSpeed.source === "ptr" && !holdSpeed.active) { holdSpeed.source = ""; holdSpeed.ptrId = null; }
  }
  if (!mobGest.kind) {
    const k = mobileGestureKind(dx, dy, mobGest.startX - mobGest.rectLeft, mobGest.width);
    if (!k) return;
    if (k === "seek" && !watching.seekable) return;
    mobGest.kind = k;
  }
  event.preventDefault();
  const v = $("watchVideo");
  if (mobGest.kind === "seek") {
    const dur = watching.duration || 0;
    const range = Math.min(180, Math.max(60, dur * 0.15));
    const delta = (dx / Math.max(1, mobGest.width)) * range;
    let target = Math.max(0, mobGest.startPos + delta);
    if (dur) target = Math.min(target, Math.max(0, dur - 3));
    mobGest.seekTarget = target;
    watching.preview = target;
    seekPreview(target, true);
    const diff = Math.round(target - mobGest.startPos);
    pcOsdSticky(diff >= 0 ? "fwd" : "back", (diff >= 0 ? "快进 +" : "后退 -") + Math.abs(diff) + "s · " + clock(target));
  } else if (mobGest.kind === "brightness") {
    const nextB = clampBrightness(mobGest.startBright + (-dy / Math.max(1, mobGest.height * 0.7)) * 0.7);
    applyPcBright(nextB);
    pcOsdSticky("sun", "亮度 " + Math.round(nextB * 100) + "%");
  } else if (mobGest.kind === "volume") {
    const nextV = clampVolume(mobGest.startVol + (-dy / Math.max(1, mobGest.height * 0.7)));
    v.volume = nextV;
    v.muted = nextV === 0;
    lsSet("rootv.volume", String(nextV));
    lsSet("rootv.muted", v.muted ? "1" : "0");
    pcOsdSticky(nextV === 0 ? "mute" : "vol", "音量 " + Math.round(nextV * 100) + "%");
  }
}, { passive: false });
$("watchVideo").addEventListener("touchmove", (event) => {
  if (mobGest.active && mobGest.kind) event.preventDefault();
}, { passive: false });
for (const ev of ["pointerup", "pointercancel", "pointerleave"]) {
  $("watchVideo").addEventListener(ev, (event) => {
    if (ev !== "pointerleave" && mobGest.active && event.pointerId === mobGest.ptrId) endMobGest();
    if (holdSpeed.source !== "ptr") return;
    if (holdSpeed.ptrId != null && event.pointerId != null && event.pointerId !== holdSpeed.ptrId) return;
    stopHoldSpeed("ptr");
  });
}
window.addEventListener("pointerup", (event) => {
  if (mobGest.active && event.pointerId === mobGest.ptrId) endMobGest();
  if (holdSpeed.source === "ptr") stopHoldSpeed("ptr");
});
window.addEventListener("pointercancel", (event) => {
  if (mobGest.active && event.pointerId === mobGest.ptrId) endMobGest();
  if (holdSpeed.source === "ptr") stopHoldSpeed("ptr");
});
$("watchVideo").addEventListener("click", () => {
  if (holdSpeed.suppressClick) { holdSpeed.suppressClick = false; clearTimeout(holdSpeed.clickClearTimer); return; }
  if (pcTapShow) { pcTapShow = false; pcActive(); return; }
  if (!$("pcParts").hidden && $("pcParts").parentNode === $("pcBox")) { closeParts(); pcActive(); return; }
  pcTogglePlay(); $("pcBox").focus({ preventScroll: true });
});
$("watchVideo").addEventListener("dblclick", () => { if (!pipWin) pcToggleFull(); });
$("pcBox").addEventListener("pointermove", pcActive);
$("pcBox").addEventListener("focusin", pcActive);
document.addEventListener("fullscreenchange", () => { renderPc(); pcActive(); pcRemotePush(true); });
document.addEventListener("webkitfullscreenchange", () => { renderPc(); pcActive(); pcRemotePush(true); });
window.addEventListener("rootv-fullscreen", (event) => {
  if (event && event.detail && event.detail.on === false && pcMacFull) pcExitMacFull(true);
  else { renderPc(); pcLayoutSoon(); pcRemotePush(true); }
});
{
  const v = $("watchVideo"), volume = Number(lsGet("rootv.volume", "1"));
  v.volume = isFinite(volume) ? Math.min(1, Math.max(0, volume)) : 1;
  v.muted = lsGet("rootv.muted", "0") === "1";
}
for (const ev of ["play", "pause", "volumechange", "progress", "seeked", "ratechange", "durationchange"]) $("watchVideo").addEventListener(ev, () => { renderPc(); if (ev === "seeked") renderPcSub2(); if (ev === "play" || ev === "pause") { pcNudgeVideoLayer(); renderMini(); pcActive(); pipSync(); pushNowPlaying(true); syncMediaSession(true); } else if (ev === "seeked" || ev === "ratechange" || ev === "durationchange") { pushNowPlaying(true); syncMediaSession(true); } });
$("watchVideo").addEventListener("play", () => { if (watching && watching.stale) { watching.stale = false; seekRestart(pcPos(), "stale"); } });
$("watchVideo").addEventListener("timeupdate", () => {
  renderPc();
  renderMiniProgress();
  checkAutoSkip();
  renderPcSub2();
  if (watching && watching.seekable) {
    const abNext = abLoopNext(pcPos(), pcAb.a, pcAb.b);
    if (abNext != null) pcSeek(abNext, true);
  }
});
// AirPlay 隔空播放可用性检测 (#18)
let airplayAvailable = false;
if ($("watchVideo")) {
  $("watchVideo").addEventListener("webkitplaybacktargetavailabilitychanged", (event) => {
    airplayAvailable = !!(event && event.availability === "available");
    const btn = $("pcAirPlay");
    if (btn) btn.hidden = !airplayAvailable;
  });
}
if ($("pcAirPlay")) {
  $("pcAirPlay").onclick = () => {
    const v = $("watchVideo");
    try {
      if (v && typeof v.webkitShowPlaybackTargetPicker === "function") v.webkitShowPlaybackTargetPicker();
      else toast("当前浏览器不支持 AirPlay 选择器", true);
    } catch (_) {
      toast("打开 AirPlay 失败", true);
    }
  };
}

// ---- DLNA 客厅电视投屏 (#18) ----
function dlnaCanCast(item) {
  if (!item || typeof item !== "object") return false;
  if (item.kind === "cnplat") return false;
  const site = String(item.site || "").toLowerCase();
  if (["qq", "youku", "iqiyi", "mgtv"].includes(site)) return false;
  return true;
}
const dlna = {
  devices: [],
  scanning: false,
  scanned: false,
  activeDeviceId: "",
  activeDeviceName: "",
  activeTitle: "",
  activeState: "",
};
function currentWatchCastItem() {
  if (!watching) return null;
  if (watching.item && typeof watching.item === "object") return watching.item;
  if (watching.url) return { kind: "cast", url: watching.url, title: watching.title || watching.name || "" };
  if (watching.libId) return { kind: "library", id: watching.libId, title: watching.title || watching.name || "" };
  return null;
}
async function scanDlnaDevices() {
  if (dlna.scanning) return;
  dlna.scanning = true;
  if (!$("sheet").hidden) renderTargetRows();
  try {
    const ans = await call("GET", "api/dlna/devices?scan=1");
    dlna.scanning = false;
    dlna.scanned = true;
    if (ans && ans.ok && Array.isArray(ans.devices)) {
      dlna.devices = ans.devices;
      toast(ans.devices.length ? `发现 ${ans.devices.length} 台局域网电视` : "暂未发现 DLNA 电视");
    } else {
      toast((ans && ans.error) || "扫描电视失败", true);
    }
  } catch (error) {
    dlna.scanning = false;
    dlna.scanned = true;
    if (error instanceof SignedOut) signedOut();
    else toast("扫描局域网电视失败", true);
  }
  if (!$("sheet").hidden) renderTargetRows();
}
async function castToDlna(deviceId) {
  const targetItem = pendingItem || currentWatchCastItem();
  const title = pendingLabel || (targetItem && targetItem.title) || (watching && (watching.title || watching.name)) || "";
  if (!targetItem) { toast("请先选择一个要投屏的视频", true); return; }
  if (!dlnaCanCast(targetItem)) {
    toast("腾讯/优酷/爱奇艺/芒果 TV 暂不支持 DLNA 直投，请使用 AirPlay 屏幕镜像或电脑播放", true, 4200);
    return;
  }
  const payload = { device_id: deviceId, title };
  if (targetItem.kind === "library" && targetItem.id) payload.item = targetItem;
  else if (targetItem.url) payload.url = targetItem.url;
  else payload.item = targetItem;
  try {
    const ans = await call("POST", "api/dlna/cast", payload);
    if (!ans || !ans.ok) {
      toast((ans && ans.error) || "投屏失败", true, 4200);
      return;
    }
    dlna.activeDeviceId = deviceId;
    dlna.activeDeviceName = ans.device_name || (dlna.devices.find((d) => d.id === deviceId)?.name || "电视");
    dlna.activeTitle = ans.title || title;
    dlna.activeState = "playing";
    toast(`已投屏到 ${dlna.activeDeviceName}`);
    if (!$("sheet").hidden) renderTargetRows();
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
    else toast("投屏请求失败，请检查网络连接", true);
  }
}
async function controlDlna(action) {
  if (!dlna.activeDeviceId) return;
  try {
    const ans = await call("POST", "api/dlna/control", { device_id: dlna.activeDeviceId, action });
    if (!ans || !ans.ok) {
      toast((ans && ans.error) || "电视控制失败", true);
      return;
    }
    if (action === "stop") {
      dlna.activeDeviceId = "";
      dlna.activeDeviceName = "";
      dlna.activeTitle = "";
      dlna.activeState = "";
      toast("已停止电视投屏");
    } else {
      dlna.activeState = action === "pause" ? "paused" : "playing";
    }
    if (!$("sheet").hidden) renderTargetRows();
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
    else toast("电视控制失败", true);
  }
}

// ---- 播放器快捷键的纯函数（tests/console_keys_test.mjs 把这一段切出来单独跑） ----
// 电脑上在放视频时（watching、小窗开着），这些键不管焦点在哪都归播放器：正在打字（输入框、下拉框、可编辑的）时不管；
// 选集列表、速度 / 字幕菜单里方向键、空格、回车照旧是那个列表的。方向键跟着焦点走：焦点在播放器上（画面、控制条、
// 标题栏的按钮）、放大了、全屏时归播放器，别的时候照常移动页面上的焦点（遥控器式的焦点引擎）。
// 回车永远是按那个按钮。
// c：{ key, shift, mod（Ctrl / Alt / ⌘ 按着）, target, watching, full, big, seekable, vod }
//   target："input" 在打字，"menu" 选集 / 菜单里，"slider" 音量滑块（方向键它自己用），"button" 播放器上的按钮，
//   "player" 画面或进度条，"page" 页面上别的地方。
// 回答动作的名字，不归播放器时 null。动作能不能做（有没有字幕、下一集、画中画）由调用的地方再看。
const PC_KEY_ONCE = new Set(["play", "mute", "full", "pip", "subs", "parts", "big", "next", "prev", "help", "shot", "rateUp", "rateDown",
  "bookmark", "abA", "abB", "abClear", "frameBack", "frameFwd",
  "pct0", "pct1", "pct2", "pct3", "pct4", "pct5", "pct6", "pct7", "pct8", "pct9"]);
// 帮助里的那张表（「快捷键」）：键、做什么。
const PC_KEY_HELP = [
  ["空格 / K", "暂停 / 继续"], ["← / →", "后退 / 前进 5 秒"], ["J / L", "后退 / 前进 10 秒"], ["↑ / ↓", "音量"],
  ["M", "静音"], ["F", "全屏"], ["Esc", "退出全屏 / 缩小"], ["P", "画中画"], ["C", "字幕"],
  ["E", "选集"], ["T", "大窗 / 侧栏"], ["S", "截图"], ["B", "添加书签"],
  ["[ / ] / \\", "复读起点 / 终点 / 清除"], [", / .", "逐帧后退 / 前进"],
  ["N / Shift+N", "下一集 / 上一集"], ["< / >", "速度"], ["0–9", "跳到 0%–90%"], ["?", "这张表"],
];
function pcKeyAction(c) {
  if (!c.watching || c.mod || c.target === "input") return null;
  const key = c.key, k = key.length === 1 ? key.toLowerCase() : key;
  const menu = c.target === "menu";
  if (key === "Escape") return "esc";
  if (key === "Enter") return null;
  if (key === " ") return menu ? null : "play";
  if (key.startsWith("Arrow")) {
    if (menu || c.target === "slider") return null;
    if (!(c.target === "player" || c.target === "button" || c.full || c.big)) return null;
    if (key === "ArrowUp") return "volUp";
    if (key === "ArrowDown") return "volDown";
    if (!c.seekable) return null;
    return key === "ArrowLeft" ? "back5" : key === "ArrowRight" ? "fwd5" : null;
  }
  if (k === "k") return "play";
  if (k === "j" || k === "l") return c.seekable ? (k === "j" ? "back10" : "fwd10") : null;
  if (k === "m") return "mute";
  if (k === "f") return "full";
  if (k === "p") return "pip";
  if (k === "c") return "subs";
  if (k === "e") return "parts";
  if (k === "t" && !c.shift) return "big";
  if (k === "s") return "shot";
  if (k === "b") return "bookmark";
  if (key === "[") return c.seekable ? "abA" : null;
  if (key === "]") return c.seekable ? "abB" : null;
  if (key === "\\") return "abClear";
  if (key === ",") return c.seekable ? "frameBack" : null;
  if (key === ".") return c.seekable ? "frameFwd" : null;
  if (k === "n") return c.shift ? "prev" : "next";
  if (key === "<" || key === ">") return c.vod ? (key === ">" ? "rateUp" : "rateDown") : null;
  if (/^[0-9]$/.test(key)) return c.seekable ? "pct" + key : null;
  if (key === "?") return "help";
  return null;
}
// 按住不放（自动重复）时：快进快退、音量接着来，开关一类的只算第一下（不来回切）。
function pcKeyRepeats(action) { return !PC_KEY_ONCE.has(action); }
// ↑ ↓ 的音量：一档 10%，停在 0..1 的整十上。
function pcVolStep(volume, delta) { return Math.min(1, Math.max(0, Math.round((volume + delta) * 10) / 10)); }
// ---- 播放器快捷键的纯函数到此 ----

// 焦点 / 按键的目标是哪一类（给 pcKeyAction 的 target）。
function pcKeyTarget(event) {
  const t = event.target, tag = (t && t.tagName || "").toLowerCase();
  if (t && t.isContentEditable) return "input";
  if (tag === "textarea" || tag === "select") return "input";
  if (tag === "input" && !["range", "checkbox", "radio", "button", "submit", "reset", "color", "file"].includes(t.type)) return "input";
  const a = document.activeElement, box = $("pcBox");
  if (!a || a === document.body) return "page";
  if ($("pcMenu").contains(a) || $("pcParts").contains(a) || $("pcKeys").contains(a)) return "menu";
  if (a === $("pcVol")) return "slider";
  if (!box.contains(a)) return "page";
  return a.tagName === "BUTTON" ? "button" : "player";
}
// 这个动作现在做得了吗（做不了的键不吃掉，照常往下传）。
function pcCan(act) {
  const v = $("watchVideo");
  if (act === "pip") return pipOk(v);
  if (act === "subs") return (!!subs.extName && subs.rawCues.length > 0) || !!(watching.subs && watching.subs.some((s) => s.ok));
  if (act === "parts") return !$("pcPartsBtn").hidden;
  if (act === "big") return !isM() && !pcIsFull() && !macPipOn;
  if (act === "bookmark") return !!(watching && pcMediaKey());
  if (act === "abA" || act === "abB" || act === "frameBack" || act === "frameFwd") return !!(watching && watching.seekable);
  if (act === "abClear") return !!(watching && (pcAb.a != null || pcAb.b != null));
  // 剧集、分 P 的：只在集里换（第一集再往前不跳到上一台）；没有选集的直播台、视频是上一台 / 下一台。
  if (act === "next") return !$("pcNext").hidden || (!watching.parts && !$("watchNextCh").hidden);
  if (act === "prev") return !!prevPart() || pcStepUp() || (!watching.parts && !$("watchPrevCh").hidden);
  if (act.startsWith("pct")) return !!watching.duration;
  return true;
}
function pcKeyRun(act) {
  const v = $("watchVideo");
  if (act === "play") pcTogglePlay();
  else if (act === "back5" || act === "fwd5") pcSkip(act === "back5" ? -5 : 5);
  else if (act === "back10" || act === "fwd10") pcSkip(act === "back10" ? -10 : 10);
  else if (act === "volUp" || act === "volDown") pcVolume(act === "volUp" ? 0.1 : -0.1);
  else if (act === "mute") { pcToggleMute(); pcOsd(v.muted ? "mute" : "vol", v.muted ? "静音" : "音量 " + Math.round(v.volume * 100) + "%", v.muted ? 0 : v.volume); }
  else if (act === "full") pcToggleFull();
  else if (act === "pip") pcTogglePip();
  else if (act === "subs") subsToggle();
  else if (act === "parts") { if ($("pcParts").hidden) openParts(); else closeParts(); }
  else if (act === "big") pcSetBig(!$("pcwin").classList.contains("big"));
  else if (act === "shot") pcTakeScreenshot();
  else if (act === "bookmark") openAddBookmarkModal();
  else if (act === "abA") pcSetAbA();
  else if (act === "abB") pcSetAbB();
  else if (act === "abClear") pcClearAb();
  else if (act === "frameBack") pcFrameStep(-1);
  else if (act === "frameFwd") pcFrameStep(1);
  else if (act === "next") { if (!$("pcNext").hidden) $("pcNext").click(); else stepChannel(1); }
  else if (act === "prev") pcPrev();
  else if (act === "rateUp" || act === "rateDown") stepRate(act === "rateUp" ? 1 : -1);
  else if (act === "help") pcKeysToggle();
  else if (act.startsWith("pct")) { const target = watching.duration * Number(act.slice(3)) / 10; watching.preview = null; seekPreview(target, true); skipAt = performance.now(); pcSeek(target, true); }
}
// 上一集（Shift+N）：选集里的上一集；UP 主的视频是上一个；直播台是上一台。
function prevPart() {
  if (!watching || watching.mode !== "direct" || !watching.parts) return null;
  const cur = watching.parts.current;
  if (watching.parts.kind === "library") {
    const items = watching.parts.items, found = libStep(items, items.find((x) => x.n === cur), -1);
    return found ? Object.assign({}, found.item, { title: found.item.label, note: found.note }) : null;
  }
  return cur > 1 && watching.parts.items[cur - 2] ? watching.parts.items[cur - 2] : null;
}
function pcStepUp() { return !!watching && watching.mode === "direct" && watching.kind === "video" && /^up\d\d$/.test(watching.channel); }
function pcPrev() {
  const prev = prevPart();
  if (prev) playPart(prev.n, prev.note);
  else if (watching && watching.parts && watching.parts.kind === "library") toast("已是当前版本的第一集");
  else if (pcStepUp()) { if (!watching.busy) startDirect({ channel: watching.channel, step: -1 }, { group: watching.group }); }
  else stepChannel(-1);
}
// ↑ ↓ 调音量：和音量滑块一样记在这个浏览器里；画面上说一下现在多大。
function pcVolume(delta) {
  const v = $("watchVideo");
  const from = v.muted ? 0 : v.volume, to = pcVolStep(from, delta);
  v.volume = to;
  v.muted = to === 0;
  lsSet("rootv.volume", String(v.volume));
  lsSet("rootv.muted", v.muted ? "1" : "0");
  renderPc();
  pcOsd(to === 0 ? "mute" : "vol", to === 0 ? "静音" : "音量 " + Math.round(to * 100) + "%", to);
}
// 画面上方一个小提示（音量、字幕开关），一会儿就收；level 给了时下面画一条音量条。
let osdTimer = 0;
function pcOsd(icon, text, level) {
  const box = $("pcOsd");
  box.innerHTML = ic(icon, 18) + `<span>${esc(text)}</span>` + (level != null ? `<i><b style="width:${Math.round(level * 100)}%"></b></i>` : "");
  box.hidden = false;
  box.classList.remove("out");
  clearTimeout(osdTimer);
  osdTimer = setTimeout(() => { box.classList.add("out"); osdTimer = setTimeout(() => { box.hidden = true; }, 220); }, 900);
}
function pcOsdSticky(icon, text) {
  const box = $("pcOsd");
  clearTimeout(osdTimer);
  box.innerHTML = ic(icon, 18) + `<span>${esc(text)}</span>`;
  box.hidden = false;
  box.classList.remove("out");
}
function pcOsdHide() {
  const box = $("pcOsd");
  clearTimeout(osdTimer);
  box.classList.add("out");
  osdTimer = setTimeout(() => { box.hidden = true; }, 160);
}
// 「快捷键」那张表：画面上盖一层，Esc、?、点空白处关。
function pcKeysToggle(open) {
  const box = $("pcKeys");
  open = open === undefined ? box.hidden : open;
  if (!open) {
    if (box.hidden) return;
    const had = box.contains(document.activeElement);
    box.hidden = true;
    if (had) $("pcBox").focus({ preventScroll: true });
    pcActive();
    return;
  }
  closeMenu();
  $("pcKeysList").innerHTML = PC_KEY_HELP.map(([k, what]) => `<dt>${k.split(" / ").map((x) => `<kbd>${esc(x)}</kbd>`).join(" / ")}</dt><dd>${esc(what)}</dd>`).join("");
  box.hidden = false;
  $("pcKeysX").focus({ preventScroll: true });
  pcActive();
}
$("pcKeysX").onclick = () => pcKeysToggle(false);
$("pcKeysBtn").onclick = () => pcKeysToggle();
if ($("pcFavBtn")) $("pcFavBtn").onclick = () => {
  if (!watching) return;
  const c = favCanonical(watching);
  if (c) toggleFavorite(watching);
};
$("pcKeys").addEventListener("click", (event) => { if (event.target === $("pcKeys")) pcKeysToggle(false); });

// 播放器的键（表在上面的 pcKeyAction）。先于整页的方向键焦点引擎（捕获阶段），用掉的键不再往下传。
// Esc：先关菜单 / 选集 / 快捷键表 / 取消下一集；都没有时不管——全屏时浏览器自己退出，放大时整页的处理缩小。
addEventListener("keydown", (event) => {
  if (!watching || $("pcwin").hidden || $("app").hidden || anyOverlay() || !$("gpop").hidden) return;
  const a = document.activeElement, box = $("pcBox"), full = pcIsFull();
  const big = $("pcwin").classList.contains("big") && !(a && a.closest && a.closest("#top, #mini, #tabs"));
  const act = pcKeyAction({ key: event.key, shift: event.shiftKey, mod: event.altKey || event.metaKey || event.ctrlKey,
                            target: pcKeyTarget(event), watching: true, full, big, seekable: !!watching.seekable, vod: pcRateOk(watching.player) });
  if (!act) return;
  const eat = () => { event.preventDefault(); event.stopPropagation(); pcActive(); };
  if (act === "esc") {
    if (!$("pcKeys").hidden) { eat(); pcKeysToggle(false); return; }
    if (!$("pcMenu").hidden) { eat(); closeMenu(); return; }
    if (!$("pcParts").hidden) { eat(); closeParts(); return; }
    // Esc：先停倒数，再按一次收起放完以后的画面。
    if (upNext) { eat(); if (upNext.timer) $("pcUpNextStop").click(); else hideUpNext(); return; }
    if (pcMacFull) { eat(); pcExitMacFull(false); return; }
    return;
  }
  if (!pcCan(act)) return;
  eat();
  if (act === "fwd5" && holdSpeedCanRun()) {
    if (!event.repeat) {
      clearTimeout(holdSpeed.timer);
      holdSpeed.source = "key";
      holdSpeed.timer = setTimeout(() => startHoldSpeed("key"), 350);
    }
    return;
  }
  if (event.key === " ") spaceEaten = true;
  if (event.repeat && !pcKeyRepeats(act)) return;   // 按住不放：开关一类的只算第一下
  pcKeyRun(act);
}, true);
// 按钮、勾选框是松开空格时才「按」的：按下时归了播放器的那个空格，松开时也不许再按到焦点上的按钮。
let spaceEaten = false;
addEventListener("keyup", (event) => {
  if (event.key !== " " || !spaceEaten) return;
  spaceEaten = false;
  event.preventDefault(); event.stopPropagation();
}, true);
addEventListener("keyup", (event) => {
  if (event.key !== "ArrowRight" || holdSpeed.source !== "key") return;
  event.preventDefault(); event.stopPropagation();
  const wasActive = holdSpeed.active;
  const hadTimer = !!holdSpeed.timer;
  stopHoldSpeed("key");
  if (!wasActive && hadTimer && watching && watching.seekable) pcKeyRun("fwd5");
}, true);

// 跟随小电视：看它正在播的台。start 给了是在电脑上跳转（只动电脑：这个页面另起一路）。
async function startWatch(auto, again, start, hls) {
  const device = deviceId(), key = watchKey(data.now);
  lostReset();
  if (watching) watching.busy = true;
  let answer;
  const body = vodAsk(withDevice({ viewer }), hls);
  if (start !== undefined) body.start = start;
  try { answer = await call("POST", "api/watch", body); }
  catch (error) {
    if (watching) watching.busy = false;
    if (error instanceof SignedOut) signedOut(); else { toast("网络不通", true); lostAgain("网络不通"); }
    return false;
  }
  if (!answer.ok) {
    if (watching && auto) { watching.key = key; watching.busy = false; watchSay(answer.error, true, true); }
    else { if (watching) watching.busy = false; toast(answer.error, true); lostAgain(answer.error); }
    return false;
  }
  if (watching && watching.mode === "follow" && watching.sid === answer.sid && watching.device === device && !again) {
    watching.key = key; watching.busy = false; return true;       // 还是同一个片源，接着放
  }
  followOpen(answer, device, key, hls);
  return true;
}
// 跟着小电视看的一路接上播放器（startWatch，或者断了以后重连：reconnect 为真时不清重连的次数）。
function followOpen(answer, device, key, hls, reconnect) {
  if (!reconnect) lostReset();
  if (!reconnect && pcWantBig() && !macPipOn) pcSetBig(true, false);
  const player = playerFor(answer);
  miniWho = "pc";
  watching = { mode: "follow", device, sid: answer.sid, key, player, busy: false, channel: answer.channel, kind: answer.kind,
               name: data.now.name || answer.channel, title: answer.title || data.now.name,
               start: answer.start || 0, duration: answer.duration || 0, seekable: !!answer.seekable,
               bounded: !!answer.bounded, seeking: null,
               _introSkipped: !!(reconnect && watching && watching._introSkipped),
               _outroTriggered: !!(reconnect && watching && watching._outroTriggered),
               parts: null, own: !!answer.own, quality: answer.quality || null, hls };
  if (!reconnect) {
    subsClear();
    resetPcCombo7State();
    applyVideoFx(loadVideoFx(), false);
  }
  $("watchFollow").checked = true;
  watching.label = deviceName() + " · " + (data.now.name || answer.channel) + (answer.title && answer.title !== data.now.name ? " · " + answer.title : "");
  $("pcResume").hidden = true;
  hideUpNext(); closeParts();
  renderWatchTitle();
  renderWatch();
  renderMini();
  renderPc();
  syncPcFavBtn();
  renderSideQueue(true);
  player.start();
}

// 直接看：body 是 {channel[, episode | step]}、{url}（投到电脑）或 {video: {site, id}}（投屏历史），
// 再可以带 part（第几集）、start（从第几秒起：跳转、从头播放）。
async function startDirect(body, ctx) {
  ctx = ctx || {};
  lostReset();
  if (watching) watching.busy = true;
  let answer;
  const request = vodAsk(Object.assign({ viewer }, body), ctx.hls);
  if (body && body.library && body.audio === undefined) {
    const savedAudio = prefGet(showPrefs, "lib:" + body.library, "audio");
    if (typeof savedAudio === "number" && Number.isInteger(savedAudio) && savedAudio >= 0) request.audio = savedAudio;
  }
  if (body.channel === "cast" && deviceId()) request.device = deviceId();
  try { answer = await call("POST", "api/watch", request); }
  catch (error) {
    if (watching) watching.busy = false;
    switched();
    if (error instanceof SignedOut) signedOut(); else { toast("网络不通", true); lostAgain("网络不通"); }
    return false;
  }
  if (!answer.ok) {
    if (watching) watching.busy = false;
    switched();
    toast(answer.error, true);
    lostAgain(answer.error);
    return false;
  }
  openDirect(answer, ctx);
  return true;
}
// 跳转、重连、换清晰度回来的还是同一个视频（同一个台的同一个、或投屏的同一个视频）：留着从哪张卡片点开的。
function sameVideo(w, answer) {
  if (w.video && answer.video) return w.video.site === answer.video.site && w.video.id === answer.video.id;
  return !!w.channel && w.channel === answer.channel && (w.index || 0) === (answer.index || 0);
}
// 「在电脑上看」开始了（POST /api/watch 或 /api/play 的回答）：接上播放器。
function openDirect(answer, ctx) {
  ctx = ctx || {};
  if (!ctx.reconnect) lostReset();
  const same = watching && watching.mode === "direct" && watching.sid === answer.sid && !ctx.again;
  if (same) switched();      // 还是正在放的那一路（又点了同一个台）
  if (!same && !ctx.seek && !ctx.reconnect && pcWantBig() && !macPipOn) pcSetBig(true, false);
  const player = same ? watching.player : playerFor(answer);
  // 重试、跳转用的请求：不再「下一个」，而是回到这一个（UP 主、剧集按第几个；投屏的按视频和第几集）。
  // 片库经中转封装着放的（mode "hls"）：跳转时也这样放（remux），不再先试直接放。
  const again = answer.library
    ? Object.assign({ library: answer.library }, answer.mode === "hls" ? { remux: true } : {},
                    typeof answer.audio === "number" && Array.isArray(answer.audios) && answer.audios.length > 1 ? { audio: answer.audio } : {})
    : answer.index ? { channel: answer.channel, episode: answer.index }
    : answer.video && (answer.channel === "cast" || answer.part) ? Object.assign({ video: answer.video }, answer.part ? { part: answer.part } : {})
    : { channel: answer.channel };
  const keepFlags = !!(same || ctx.seek || ctx.reconnect);
  const prevIntroSkipped = keepFlags && watching ? !!watching._introSkipped : false;
  const prevOutroTriggered = keepFlags && watching ? !!watching._outroTriggered : false;
  watching = { mode: "direct", device: deviceId(), sid: answer.sid, key: "", player, busy: false, channel: answer.channel,
               group: ctx.group || groupOf(answer.channel), name: answer.name, title: answer.title, kind: answer.kind,
               index: answer.index || 0, total: answer.total || 0, series: !!answer.series, again,
               start: answer.start || 0, duration: answer.duration || 0, seekable: !!answer.seekable,
               bounded: !!answer.bounded, seeking: null,
               _introSkipped: prevIntroSkipped, _outroTriggered: prevOutroTriggered,
               parts: answer.parts || null, part: answer.part || answer.index || 0, video: answer.video || null,
               quality: answer.quality || null,
               routes: answer.routes || 1, route: answer.route || 0, lines: answer.lines || [],
               audios: Array.isArray(answer.audios) ? answer.audios : [],
               audio: typeof answer.audio === "number" ? answer.audio : 0,
               subs: answer.subs || null, subsUrl: answer.subs_url || "", hls: ctx.hls,
               // 从卡片点开的（playOnPc）：那个节目，放完时据此找同一排的下一个（endChoices）；同一路接着放时留着。
               item: ctx.item || (watching && sameVideo(watching, answer) ? watching.item : null),
               poster: ctx.poster || (watching && sameVideo(watching, answer) ? (watching.poster || "") : "") };
  miniWho = "pc";
  $("watchFollow").checked = false;
  // 片库这些经中转放的也照上次选的速度（浏览器直接放的 VodPlayer / DashPlayer 自己设过了）。
  if (!same && pcRateOk(player)) { const v = $("watchVideo"); try { v.preservesPitch = true; v.webkitPreservesPitch = true; } catch (_) {} v.defaultPlaybackRate = v.playbackRate = savedRate(); }
  if (!same && !ctx.seek && !ctx.reconnect) {
    resetPcCombo7State();
    applyVideoFx(loadVideoFx(), false);
    loadPcChaptersAndBookmarks(watching);
  }
  if (pendingBookmarkSeek && watching && watching.seekable) {
    const pbs = pendingBookmarkSeek;
    if (!pbs.key || pbs.key === pcMediaKey(watching)) {
      pendingBookmarkSeek = null;
      const targetPos = Math.max(0, Number(pbs.position) || 0);
      setTimeout(() => { if (watching && watching.seekable) pcSeek(targetPos, true); }, 600);
    }
  }
  const parts = answer.parts;
  const what = parts && parts.kind === "library"
    ? libWhere(parts) + ((parts.others || []).length && parts.label ? " · " + parts.label : "")
    : parts && parts.items.length > 1 && parts.kind !== "up"
    ? partWord(parts.current) + " / " + parts.items.length + (answer.title && answer.title !== partWord(parts.current) ? " · " + answer.title : "")
    : answer.title && answer.title !== answer.name ? answer.title : "";
  const name = answer.item_title || answer.name || answer.channel;
  watching.label = "这台电脑 · " + name + (what ? " · " + what : "");
  if (answer.item_title) watching.name = answer.item_title;
  hideUpNext();
  if (!ctx.seek) closeParts();
  else if (!$("pcParts").hidden) openParts();
  // 接着上次看的地方：说一声，给一个「从头播放」。
  $("pcResume").hidden = !(answer.resume > 0 && !ctx.seek);
  if (answer.resume > 0) $("pcResumeText").textContent = "接着上次看到的 " + clock(answer.resume);
  if (!$("pcResume").hidden) setTimeout(() => { if (watching && watching.sid === answer.sid) $("pcResume").hidden = true; }, 9000);
  renderWatchTitle();
  render();
  renderPc();
  syncPcFavBtn();
  renderSideQueue(true);
  pcActive();
  if (!same) player.start();
  if (!same) subsStart(!!(ctx.seek || ctx.reconnect));
  setTimeout(() => loadHome(true), 4000);
}

function stopWatch() {
  diagStart("");
  if (opening) {
    // 还在等中转回答时关掉：取消。回答到了也不放（playOnPc 收到后会让中转停掉那一路）。
    opening = null;
    if (!watching) call("POST", "api/watch/stop", { viewer }).catch(() => {});
  }
  if (watching) {
    const body = pcTracked() ? pcBody() : { viewer };
    subsClear();
    watching.player.stop();
    // 直接看的那一路只给这个页面用：马上停，让出名额（跟随的那一路全家共用，没人看 20 秒后自己停）。
    if (watching.mode === "direct" || watching.own) call("POST", "api/watch/stop", body).catch(() => {});
  }
  stopHoldSpeed("");
  clearTimeout(seekTimer);
  clearTimeout(skipTimer);
  clearTimeout(warmTimer);
  lostReset();
  switched();
  hideUpNext();
  closeParts();
  closeMenu();
  if (pcMacFull) {
    pcExitMacFull(false);
  } else if (pcIsFull()) {
    if (document.exitFullscreen) document.exitFullscreen().catch(() => {});
    else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
  }
  if (macPipOn) setMacPip(false);
  closeDocPip();
  closeCanvasPip();
  watching = null;
  resetPcCombo7State();
  applyPcBright(1);
  if ($("watchVideo")) $("watchVideo").style.filter = "";
  pushNowPlaying(true);
  syncMediaSession(true);
  pcPartsSig = "";
  miniWho = "tv";
  syncPcFavBtn();
  histAfterPlay();
  watchSay("");
  $("pcResume").hidden = true;
  $("pcwin").hidden = true;
  $("pcwin").classList.remove("big");
  $("watchBig").innerHTML = ic("expand", 16);
  $("watchBig").setAttribute("aria-label", "放大");
  $("watchBig").title = "放大";
  sideQueueSig = "";
  pcAmbientSync("");
  if (data) render();
  pcRemotePush(true);
  setTimeout(() => loadHome(true), 1500);
}

// ---- 手机遥控这台电脑（server/relay/pcremote.py）----
let pcRemoteStarted = false;
let pcRemoteSeq = 0;
let pcRemoteLastPush = 0;
let pcRemoteLastSig = "";
function pcClientName() {
  if (document.documentElement.classList.contains("rootv-macos-app")) return "Mac · 小鼠电视";
  const ua = navigator.userAgent || "";
  const wx = /MicroMessenger/i.test(ua);
  if (/iPhone/i.test(ua)) return wx ? "iPhone · 微信" : "iPhone";
  if (/iPad/i.test(ua)) return "iPad";
  if (/Android/i.test(ua)) return wx ? "安卓手机 · 微信" : "安卓手机";
  if (isM()) return wx ? "手机 · 微信" : "手机";
  return "电脑浏览器";
}
function pcChannelNo(cid) {
  if (!cid || !data || !data.groups) return 0;
  for (const g of data.groups) {
    const found = (g.channels || []).find((c) => c.id === cid);
    if (found && found.n) return found.n;
  }
  return 0;
}
function pcIsNativeFull() {
  return document.documentElement.classList.contains("rootv-macos-fullscreen") || pcIsFull();
}
function pcStateSnapshot() {
  const v = $("watchVideo");
  const w = watching;
  const vol = v ? Math.round((v.muted ? 0 : v.volume) * 100) : 100;
  const full = pcIsNativeFull();
  const big = $("pcwin").classList.contains("big");
  const rate = v ? (Math.round((v.playbackRate || 1) * 100) / 100) : 1;
  if (!w) {
    if (cn && cn.player && cn.player.active) {
      const cp = cn.player;
      const lbl = cnPlatLabel(cp.site);
      const dur = Number(cp.duration || 0);
      return {
        playing: true,
        paused: !!cp.paused,
        mode: "video",
        channel: "cn:" + cp.site,
        n: 0,
        name: lbl,
        group: "",
        title: cp.title || lbl,
        subtitle: lbl + " · 剧场窗口",
        position: Math.round(Number(cp.position || 0) * 10) / 10,
        duration: Math.round(dur * 10) / 10,
        seekable: dur > 0,
        volume: Math.round(Number(cp.volume ?? 100)),
        muted: !!cp.muted,
        fullscreen: !!cp.fullscreen,
        big: false,
        cn: true,
        site: cp.site,
        pip: !!cp.pip,
        pinned: !!cp.pinned,
        rate: Number(cp.rate || 1),
        episode: 0,
        total: 0,
        queue: [],
      };
    }
    return { playing: false, paused: false, mode: "idle", channel: "", n: 0, name: "", group: "",
             title: "", subtitle: "", position: 0, duration: 0, seekable: false, volume: vol, muted: !!(v && v.muted),
             fullscreen: full, big: false, cn: false, pip: false, pinned: false, rate, episode: 0, total: 0, queue: [] };
  }
  let queue = [];
  if (w.parts && Array.isArray(w.parts.items) && w.parts.items.length > 1) {
    const items = w.parts.items;
    const curN = Number(w.parts.current) || 0;
    const curIdx = Math.max(0, items.findIndex((it) => Number(it.n) === curN));
    const win = 15;
    let start = Math.max(0, curIdx - 3);
    if (start + win > items.length) start = Math.max(0, items.length - win);
    queue = items.slice(start, start + win).map((it) => ({
      title: String(it.title || it.label || partWord(it.n) || "").slice(0, 120),
      subtitle: String(it.note || (it.n ? "第 " + it.n + (w.parts.kind === "pages" ? " P" : " 集") : "")).slice(0, 80),
      index: Math.max(0, Number(it.n) || 0),
      active: Number(it.n) === curN,
    }));
  } else if (playCtx && Array.isArray(playCtx.list) && playCtx.list.length > 1) {
    queue = playCtx.list.slice(0, 15).map((x, idx) => ({
      title: String((x && x.title) || "").slice(0, 120),
      subtitle: String((x && x.subtitle) || "").slice(0, 80),
      index: idx,
      active: !!(x && playCtx.current === x),
    }));
  }
  return {
    playing: true,
    paused: pcPaused(),
    mode: w.kind === "live" ? "live" : "video",
    channel: w.channel || "",
    n: pcChannelNo(w.channel),
    name: w.name || w.title || "",
    group: w.group || "",
    title: watchHeadline() || w.title || w.name || "",
    subtitle: w.label || "",
    position: Math.round(pcPos() * 10) / 10,
    duration: Math.round((w.duration || 0) * 10) / 10,
    seekable: !!w.seekable,
    volume: vol,
    muted: !!(v && v.muted),
    fullscreen: full,
    big,
    cn: false,
    pip: false,
    pinned: false,
    rate,
    episode: (w.parts && Number(w.parts.current)) || Number(w.part || w.index || 0) || 0,
    total: (w.parts && Number(w.parts.count)) || Number(w.total || 0) || 0,
    queue,
  };
}
let nowPlayingLastPush = 0, nowPlayingLastSig = "";
function pushNowPlaying(force) {
  if (!hasMacWinBridge()) return;
  const v = $("watchVideo");
  const playing = !!watching;
  const paused = playing ? pcPaused() : true;
  const title = playing ? (watchHeadline() || watching.title || watching.name || "") : "";
  const artist = playing ? (watching.name && watching.name !== title ? watching.name : "小鼠电视") : "";
  const position = playing ? Math.round(pcPos() * 10) / 10 : 0;
  const duration = playing ? Math.round((watching.duration || 0) * 10) / 10 : 0;
  const rate = playing && v ? (v.playbackRate || 1) : 1;
  const sig = JSON.stringify([playing, paused, title, artist, duration, rate]);
  const now = Date.now();
  if (!force && sig === nowPlayingLastSig && now - nowPlayingLastPush < 1500) return;
  nowPlayingLastSig = sig;
  nowPlayingLastPush = now;
  try {
    window.webkit.messageHandlers.rootvWindow.postMessage({
      action: "nowPlaying", playing, paused, title, artist, position, duration, rate,
    });
  } catch (_) {}
}
window.addEventListener("rootv-media-key", (event) => {
  const d = (event && event.detail) || {};
  const action = d.action, payload = d.payload || {};
  if (!watching) {
    if (cn && cn.player && cn.player.active && hasMacWinBridge()) {
      try {
        window.webkit.messageHandlers.rootvWindow.postMessage({ action: "controlCNPlayer", cmd: action, payload });
      } catch (_) {}
    }
    return;
  }
  if (action === "toggle") pcTogglePlay();
  else if (action === "resume") { if (pcPaused()) pcTogglePlay(); }
  else if (action === "pause") { if (!pcPaused()) pcTogglePlay(); }
  else if (action === "next") { if (!$("pcNext").hidden) $("pcNext").click(); else if (!$("watchNextCh").hidden) stepChannel(1); }
  else if (action === "prev") pcPrev();
  else if (action === "seek" && typeof payload.position === "number" && isFinite(payload.position)) pcSeek(payload.position, true);
});
window.addEventListener("rootv-system-wake", () => {
  if (!$("app").hidden) {
    refresh();
    loadTargets();
    pcRemotePush(true);
  }
  if (watching && !pcPaused()) {
    const v = $("watchVideo");
    const stalled = !!(v && (v.error || v.readyState < 2 || v.networkState === 3 || watching.stale));
    if (stalled) {
      if (watching.seekable && watching.player) seekRestart(pcPos(), "reconnect");
      else if (watching.mode === "direct") startDirect(watching.again, { group: watching.group, again: true, hls: watching.hls, reconnect: true });
    } else if (v && v.paused) {
      v.play().catch(() => {});
    }
  }
});
function pcRemotePush(force) {
  if (!pcRemoteStarted || !data || !data.watch || isGuest()) return;
  const state = pcStateSnapshot();
  const qArr = Array.isArray(state.queue) ? state.queue : [];
  const qAct = qArr.find((x) => x && x.active);
  const sig = JSON.stringify([state.playing, state.paused, state.mode, state.channel, state.title, state.volume, state.muted, state.fullscreen, state.big, state.cn, state.pip, state.pinned, state.rate, state.episode, state.total, qArr.length, qAct ? qAct.index : -1]);
  const now = Date.now();
  if (!force && sig === pcRemoteLastSig && now - pcRemoteLastPush < 4000) return;
  pcRemoteLastSig = sig;
  pcRemoteLastPush = now;
  call("POST", "api/pc/state", { client: CLIENT_ID, kind: clientKind(), name: pcClientName(), state }).catch(() => {});
}
async function handlePcRemoteCmd(cmd) {
  if (!cmd || !cmd.action) return;
  const a = cmd.action, p = cmd.payload || {};
  if (a === "open_cn") {
    if (!isCNSite(p.site)) return;
    const safeUrl = cnSafeUrl(p.site, p.url);
    if (!safeUrl) return;
    const title = p.title || cnPlatLabel(p.site);
    const art = typeof p.art === "string" ? p.art : "";
    if (feedsOn()) {
      call("POST", "api/cnplat/watch", {
        site: p.site, id: safeUrl, url: safeUrl,
        title, episode: "", poster: art,
      }).then((res) => { if (res && res.ok && Array.isArray(res.recent)) { cn.recent = res.recent; if (route === p.site) renderCNPage(p.site); } }).catch(() => {});
    }
    cn.player = {
      active: true, site: p.site, title, url: safeUrl,
      pip: false, pinned: false, art,
      paused: false, position: 0, duration: 0, volume: 100, muted: false, rate: 1, fullscreen: false,
      _lastSavedAt: 0,
    };
    renderMini();
    try {
      window.webkit?.messageHandlers?.rootvWindow?.postMessage({
        action: "openCNPlayer", site: p.site, url: safeUrl, title,
      });
    } catch {}
    pcRemotePush(true);
    return;
  }
  if (!watching && cn && cn.player && cn.player.active && hasMacWindowBridge()
      && ["pause", "resume", "toggle", "seek", "volume", "mute", "rate", "fullscreen", "big", "pip", "pin", "stop"].includes(a)) {
    const forwardCmd = a === "big" ? "fullscreen" : a;
    try {
      window.webkit.messageHandlers.rootvWindow.postMessage({ action: "controlCNPlayer", cmd: forwardCmd, payload: p });
    } catch {}
    pcRemotePush(true);
    return;
  }
  if (a === "play" && p.item) {
    try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "show" }); } catch {}
    await playOnPc(p.item, p.label || "", p.poster || "");
    if (document.documentElement.classList.contains("rootv-macos-fullscreen") && watching) pcSetBig(true);
  } else if (a === "pause") {
    if (watching && !pcPaused()) pcTogglePlay();
  } else if (a === "resume") {
    if (watching && pcPaused()) pcTogglePlay();
  } else if (a === "toggle") {
    if (watching) pcTogglePlay();
  } else if (a === "seek") {
    if (typeof p.delta === "number") pcSkip(p.delta);
    else if (typeof p.position === "number") pcSeek(p.position);
  } else if (a === "next") {
    pcNextStep();
  } else if (a === "previous") {
    pcPrev();
  } else if (a === "ch_up" || a === "ch_down") {
    const delta = a === "ch_up" ? -1 : 1;
    if (watching && watching.mode === "direct") {
      stepChannel(delta);
    } else if (data && data.groups && data.groups.length) {
      const flat = data.groups.flatMap((g) => g.channels || []);
      const first = flat.find((c) => !isRelay(c.id)) || flat[0];
      if (first) await playOnPc({ kind: "channel", channel: first.id }, first.name || "");
    }
  } else if (a === "volume") {
    const v = $("watchVideo");
    const pct = Math.max(0, Math.min(100, Number(p.volume ?? 100)));
    const level = pct / 100;
    v.volume = level;
    v.muted = level === 0;
    lsSet("rootv.volume", String(v.volume));
    lsSet("rootv.muted", v.muted ? "1" : "0");
    renderPc();
    pcOsd(level === 0 ? "mute" : "vol", level === 0 ? "静音" : "音量 " + Math.round(pct) + "%", level);
  } else if (a === "fullscreen") {
    const isNative = document.documentElement.classList.contains("rootv-macos-app");
    const want = typeof p.on === "boolean" ? p.on : !pcIsNativeFull();
    if (isNative && hasMacWinBridge() && watching) {
      if (want) pcEnterMacFull();
      else pcExitMacFull(false);
      pcOsd("full", want ? "全屏" : "退出全屏");
    } else if (isNative) {
      if (watching) pcSetBig(want);
      try { window.webkit?.messageHandlers?.rootvWindow?.postMessage({ action: "fullscreen", on: want }); } catch {}
      pcOsd("full", want ? "全屏" : "退出全屏");
    } else {
      if (watching) pcSetBig(want);
      pcOsd("full", want ? "放大全屏" : "还原窗口");
    }
  } else if (a === "big") {
    const want = typeof p.on === "boolean" ? p.on : !$("pcwin").classList.contains("big");
    if (watching) pcSetBig(want);
    pcOsd("full", want ? "放大窗口" : "还原窗口");
  } else if (a === "mute") {
    const v = $("watchVideo");
    const want = typeof p.muted === "boolean" ? p.muted : !v.muted;
    v.muted = want;
    if (!v.muted && v.volume === 0) v.volume = 0.5;
    lsSet("rootv.muted", v.muted ? "1" : "0");
    lsSet("rootv.volume", String(v.volume));
    renderPc();
    pcOsd(v.muted ? "mute" : "vol", v.muted ? "静音" : "音量 " + Math.round(v.volume * 100) + "%", v.muted ? 0 : v.volume);
  } else if (a === "rate") {
    const raw = Number(p.rate);
    const r = RATES.reduce((best, cur) => (Math.abs(cur - raw) < Math.abs(best - raw) ? cur : best), 1);
    setRate(r);
    pcOsd("play", "倍速 " + rateLabel(r));
  } else if (a === "queue_add" && p.item) {
    if (!watching) {
      await playOnPc(p.item, p.title || "", p.art || "");
    } else {
      const entry = {
        id: "rq:" + Date.now(),
        title: p.title || "点播视频",
        subtitle: p.subtitle || "手机点播",
        art: p.art ? { url: p.art } : undefined,
        play: p.item,
      };
      if (p.next && playCtx.current) {
        const curIdx = playCtx.list.indexOf(playCtx.current);
        if (curIdx >= 0) playCtx.list.splice(curIdx + 1, 0, entry);
        else playCtx.list.push(entry);
      } else {
        playCtx.list.push(entry);
      }
      toast("手机已加入队列：" + entry.title);
      pcRemotePush(true);
    }
  } else if (a === "queue_play") {
    const idx = Number(p.index);
    if (watching && watching.parts && Array.isArray(watching.parts.items) && watching.parts.items.length > 1) {
      await playPart(idx);
    } else if (playCtx && Array.isArray(playCtx.list)) {
      const it = playCtx.list[idx];
      if (it && it.play) {
        playCtx.current = it;
        await playOnPc(it.play, it.title, it.art && it.art.url);
      }
    }
  } else if (a === "stop") {
    stopWatch();
  }
  pcRemotePush(true);
}
async function pcRemotePollLoop() {
  while (pcRemoteStarted && me && data && data.watch && !isGuest()) {
    try {
      const ans = await call("GET", `api/pc/poll?after=${pcRemoteSeq}&wait=15&client=${encodeURIComponent(CLIENT_ID)}&kind=${clientKind()}&name=${encodeURIComponent(pcClientName())}`);
      if (ans && ans.ok) {
        if (typeof ans.seq === "number" && ans.seq > pcRemoteSeq && !(ans.commands && ans.commands.length)) {
          pcRemoteSeq = ans.seq;
        }
        for (const cmd of (ans.commands || [])) {
          if (typeof cmd.id === "number" && cmd.id > pcRemoteSeq) pcRemoteSeq = cmd.id;
          await handlePcRemoteCmd(cmd);
        }
      }
    } catch (err) {
      if (err instanceof SignedOut) { pcRemoteStarted = false; return; }
      await new Promise((r) => setTimeout(r, 2500));
    }
  }
}
function startPcRemote() {
  if (pcRemoteStarted || !data || !data.watch || isGuest()) return;
  pcRemoteStarted = true;
  pcRemotePush(true);
  setInterval(() => { if (pcRemoteStarted) pcRemotePush(false); }, 5000);
  pcRemotePollLoop();
}

// 上一台 / 下一台：在点台时的那一组里挨着换。
function stepChannel(delta) {
  if (!watching || watching.mode !== "direct" || watching.busy || !data) return;
  const g = liveGroups().find((x) => x.name === watching.group && x.channels.some((c) => c.id === watching.channel))
    || data.groups.find((x) => x.channels.some((c) => c.id === watching.channel));
  if (!g) return;
  const list = g.channels, at = list.findIndex((c) => c.id === watching.channel);
  const next = list[(at + delta + list.length) % list.length];
  if (watching.kind === "live" && !isRelay(next.id)) switching(next.name);
  startDirect({ channel: next.id }, { group: g.name });
}

// 播放器标题：直播台有节目单时是「CCTV5 · 运动一起赢」，下面一行是时间和接下来的节目。
function watchEpg() {
  const live = watching && watching.channel && !isRelay(watching.channel) && watching.kind !== "video";
  return live ? epgNow(watching.channel) : { now: null, next: null };
}
function watchHeadline() {
  if (!watching) return "";
  const p = watchEpg().now;
  return p ? (watching.name || watching.channel) + " · " + p.title : watching.title || watching.name || "在电脑上看";
}
function renderWatchTitle() {
  if (!watching) return;
  const e = watchEpg();
  $("watchWhat").textContent = watchHeadline();
  $("watchSub").textContent = e.now
    ? [watching.mode === "direct" ? "这台电脑" : (watching.label || ""), hm(e.now.start) + "–" + hm(e.now.end),
       e.next ? "接下来 " + hm(e.next.start) + " " + e.next.title : ""].filter(Boolean).join(" · ")
    : (watching.label || "");
  $("watchWhat").title = $("watchWhat").textContent;
}

function renderWatch() {
  const can = !!data.watch;
  const online = tvOnline();
  // 小电视在线时才有「在电脑上看它正在播的」。
  $("watchOpen").hidden = !can || !online;
  if (!can) { if (watching) stopWatch(); return; }
  const following = watching && watching.mode === "follow";
  $("watchOpen").disabled = !!following;
  $("watchOpen").textContent = following ? "正在" + (isM() ? "手机" : "电脑") + "上看" : watching ? "改成跟着小电视看" : "在" + (isM() ? "手机" : "电脑") + "上看这个";
  if (!watching) return;
  const direct = watching.mode === "direct";
  $("watchPrevCh").hidden = $("watchNextCh").hidden = !direct || watching.channel === "cast";
  renderLine();
  const video = direct && watching.kind === "video" && /^(up|sr|fv)\d\d$/.test(watching.channel);
  $("watchFollowBox").hidden = !online;
  const d = data.now.device;
  // 只在跟着小电视看时说一句（两边不同步）；直接在电脑上看不用解释。
  $("watchNote").textContent = direct ? ""
    : "和小电视各放各的，电脑上会晚几秒" + (watching.seekable ? "；拖进度只动电脑" : "") + (d && d.audio_only === 1 ? "；小电视现在「只听」" : "");
  $("watchNote").hidden = direct;
  // 跟随：小电视换了台（或下一个视频）、电脑版换了设备，就重新要一次地址；还是同一个片源时不打断。
  if (!direct && $("watchFollow").checked && online && !watching.busy &&
      (watchKey(data.now) !== watching.key || watching.device !== deviceId())) startWatch(true);
  renderPc();
}
$("watchOpen").onclick = () => { closeSheets(true); startWatch(false); };
$("watchClose").onclick = stopWatch;
$("watchPrevCh").onclick = () => stepChannel(-1);
$("watchNextCh").onclick = () => stepChannel(1);
$("watchFollow").onchange = () => { if ($("watchFollow").checked && watching && watching.mode === "direct") startWatch(false); };
// 电脑上看的小窗：宽屏（.pcdock，见 console.css）时页面右边让出小窗的位置，不挡内容；窄一点的窗口里小窗
// 可以按住标题栏拖开（拖过就不再让位置，放大、关掉以后回到右下角）。
// 小窗拖得太宽（超过页面的六成）时不再让位置（页面会挤得没法看），浮在上面。
function pcDock() {
  const w = $("pcwin"), app = $("app"), width = parseFloat(app.style.getPropertyValue("--pcw")) || 396;
  const on = !w.hidden && !w.classList.contains("big") && !macPipOn
    && (w.classList.contains("rail") || (!w.dataset.moved && width + 36 <= innerWidth * 0.62));
  const changed = app.classList.contains("pcdock") !== on || app.dataset.pcwLast !== String(width);
  app.classList.toggle("pcdock", on);
  app.dataset.pcwLast = String(width);
  if (changed) refreshShelfEdgesSoon();
  pcAmbientSync();
}
new MutationObserver(() => {
  const w = $("pcwin");
  if ((w.hidden || w.classList.contains("big")) && w.dataset.moved) { delete w.dataset.moved; w.style.left = w.style.top = w.style.right = w.style.bottom = ""; }
  pcDock();
  pcLayoutSoon();
}).observe($("pcwin"), { attributes: true, attributeFilter: ["hidden", "class"] });

// ---- 小窗的大小：跟着视频的宽高比（竖着的视频是瘦高的窗口，横着的和以前一样），拖边、拖角改大小（画面的宽高比
// 不变），横的、竖的各记各的宽（这个浏览器里）。选集开着时在画面旁边，小窗变宽；旁边放不下就放在画面下面。
// 放大（.big）、全屏、手机上不管这些：CSS 照旧铺满。
const PCW = { LAND: 520, PORT: 360, MIN: 240, PARTS: 300, PARTS_BELOW: 240, MARGIN: 18, BOTTOM: 104, STEP: 40,
              RAIL: 396, RAIL_MIN: 330, RAIL_MAX: 540 };
let pcAr = 16 / 9;
const pcWidths = {};
let sideQueueSig = "";
function pcBig() { return $("pcwin").classList.contains("big"); }
function pcRailMode() {
  const w = $("pcwin");
  return !isM() && !w.hidden && !w.classList.contains("big") && !macPipOn
    && !pcIsFull() && innerWidth >= 960;
}
function pcRailWidth() {
  const max = Math.min(PCW.RAIL_MAX, Math.round(innerWidth * 0.44));
  if (pcWidths.rail === undefined) {
    const n = Number(lsGet("rootv.pcw.rail", ""));
    pcWidths.rail = n >= PCW.RAIL_MIN ? n : 0;
  }
  const fallback = Math.round(Math.min(420, Math.max(350, innerWidth * 0.33)));
  return Math.max(PCW.RAIL_MIN, Math.min(max, pcWidths.rail || fallback));
}
function pcSetRailWidth(width, save) {
  const max = Math.min(PCW.RAIL_MAX, Math.round(innerWidth * 0.44));
  const rw = Math.max(PCW.RAIL_MIN, Math.min(max, Math.round(width)));
  pcWidths.rail = rw;
  pcLayout();
  if (save) lsSet("rootv.pcw.rail", String(rw));
}
function pcPortrait() { return pcAr < 0.9; }
function pcSizeKey() { return pcPortrait() ? "portrait" : "landscape"; }
function pcWantWidth() {
  const key = pcSizeKey();
  if (pcWidths[key] === undefined) { const n = Number(lsGet("rootv.pcw." + key, "")); pcWidths[key] = n >= PCW.MIN ? n : 0; }
  return pcWidths[key] || (pcPortrait() ? PCW.PORT : PCW.LAND);
}
// 视频的宽高比知道了（换了视频、直播换了分辨率）：小窗跟着变。
function pcAspect() {
  const v = $("watchVideo");
  if (!v.videoWidth || !v.videoHeight) return;
  const ar = Math.min(3, Math.max(0.4, v.videoWidth / v.videoHeight));
  if (Math.abs(ar - pcAr) < 0.01) return;
  pcAr = ar;
  $("pcwin").classList.toggle("portrait", pcPortrait());
  pcLayout();
}
$("watchVideo").addEventListener("loadedmetadata", pcAspect);
$("watchVideo").addEventListener("resize", pcAspect);
// 选集、控制条、菜单放在哪：右侧毛玻璃侧栏（.rail）时控制条停到 #pcSideCtl、菜单停到 #pcSideDeck、选集收进下方队列；
// 放大、全屏、手机、画中画时回到画面 #pcBox 里。
function placeParts() {
  const w = $("pcwin"), parts = $("pcParts"), box = $("pcBox"), ctl = $("pcCtl"), menu = $("pcMenu");
  const rail = pcRailMode();
  w.classList.toggle("rail", rail);
  const ctlHost = rail ? $("pcSideCtl") : box;
  if (ctl && ctlHost && ctl.parentNode !== ctlHost) {
    ctlHost.appendChild(ctl);
  }
  if (menu) {
    const menuHost = rail && menu.dataset.kind !== "line" ? $("pcSideDeck") : box;
    if (menuHost && menu.parentNode !== menuHost) menuHost.appendChild(menu);
  }
  if (rail && !parts.hidden) parts.hidden = true;
  const inside = w.classList.contains("big") || pcIsFull();
  const host = inside ? box : $("pcMain");
  if (parts.parentNode === host) return;
  const had = parts.contains(document.activeElement);
  if (inside) box.insertBefore(parts, menu && menu.parentNode === box ? menu : null); else host.appendChild(parts);
  if (had) (parts.querySelector(".cur") || parts.querySelector("button") || parts).focus({ preventScroll: true });
}
let sidePlayMap = {};
function sideQueueThumb(url, title, kind) {
  if (url) return `<img src="${esc(url)}" alt="" loading="lazy">`;
  return art(title || "视频", "w", kind === "live" ? { motif: 2 } : undefined);
}
function sideCurrentArt() {
  if (!watching) return "";
  const direct = currentArt();
  if (direct) return direct;
  if (watching.poster) return watching.poster;
  if (watching.kind === "live" && watching.channel) {
    const lc = liveCover(watching.channel);
    if (lc) return lc;
  }
  const curEp = watching.parts && Array.isArray(watching.parts.items)
    && watching.parts.items.find((x) => x.n === watching.parts.current);
  if (curEp && curEp.art) return curEp.art;
  const libId = watching.again && watching.again.library;
  if (lib.data) {
    if (libId && Array.isArray(lib.data.movies)) {
      const m = lib.data.movies.find((x) => x.id === libId);
      if (m && m.art) return m.art;
    }
    if (Array.isArray(lib.data.shows)) {
      const sh = lib.data.shows.find((s) =>
        (libId && Array.isArray(s.episodes) && s.episodes.some((e) => e.id === libId))
        || (watching.name && s.title === watching.name)
        || (watching.parts && watching.parts.name && s.title === watching.parts.name));
      if (sh && sh.art) return sh.art;
    }
  }
  if (Array.isArray(sw.list)) {
    const sr = sw.list.find((s) =>
      (watching.channel && s.id === watching.channel)
      || (watching.name && s.name === watching.name));
    if (sr && sr.art) return sr.art;
  }
  const curTitle = watchHeadline() || watching.title || watching.name || "";
  const vid = watching.video && watching.video.id;
  if (webLib && Array.isArray(webLib.items)) {
    const found = webLib.items.find((x) => (vid && x.url === vid) || (curTitle && x.title === curTitle));
    if (found && found.thumb) return found.thumb;
  }
  if (homeData) {
    const pools = [];
    if (Array.isArray(homeData.continue)) pools.push(homeData.continue);
    if (Array.isArray(homeData.shelves)) for (const sh of homeData.shelves) if (Array.isArray(sh.items)) pools.push(sh.items);
    for (const pool of pools) {
      for (const it of pool) {
        const hitId = vid && it.play && (it.play.id === vid || it.play.url === vid);
        const hitLib = watching.again && watching.again.library && it.play && it.play.id === watching.again.library;
        const hitTitle = curTitle && it.title === curTitle;
        if ((hitId || hitLib || hitTitle) && it.art && it.art.url) return it.art.url;
      }
    }
  }
  return "";
}
let pcAmbTimer = 0;
function pcAmbientTick() {
  if (isPowerSave() || performance.now() < scrollingUntil) return;
  const amb = $("pcAmb"), w = $("pcwin"), c = $("pcAmbCanvas"), v = $("watchVideo");
  if (!amb || !w || !c || !v || document.hidden || w.hidden || !w.classList.contains("rail")) return;
  if (v.readyState < 2 || !v.videoWidth) return;
  const ctx = c.getContext("2d");
  if (!ctx) return;
  try {
    ctx.drawImage(v, 0, 0, c.width, c.height);
    amb.classList.add("live");
  } catch (_) {
    amb.classList.remove("live");
  }
}
function pcAmbientSync(forceArt) {
  const amb = $("pcAmb"), img = $("pcAmbImg"), w = $("pcwin");
  if (!amb || !img || !w) return;
  const active = !isPowerSave() && !w.hidden && w.classList.contains("rail") && !!watching;
  if (!active) {
    if (pcAmbTimer) { clearInterval(pcAmbTimer); pcAmbTimer = 0; }
    amb.classList.remove("live");
    if (forceArt === "" || w.hidden) {
      img.hidden = true;
      if (img.dataset.src) { delete img.dataset.src; img.removeAttribute("src"); }
    }
    return;
  }
  const art = forceArt !== undefined ? String(forceArt || "") : sideCurrentArt();
  if (art) {
    if (img.dataset.src !== art) { img.dataset.src = art; img.src = art; }
    img.hidden = false;
  } else {
    img.hidden = true;
    if (img.dataset.src) { delete img.dataset.src; img.removeAttribute("src"); }
  }
  pcAmbientTick();
  if (!RM.matches) {
    if (!pcAmbTimer) pcAmbTimer = setInterval(pcAmbientTick, 450);
  } else if (pcAmbTimer) {
    clearInterval(pcAmbTimer);
    pcAmbTimer = 0;
  }
}
if ($("watchVideo")) {
  $("watchVideo").addEventListener("loadeddata", () => { if (watching && $("pcwin").classList.contains("rail")) pcAmbientTick(); });
  $("watchVideo").addEventListener("playing", () => { if (watching && $("pcwin").classList.contains("rail")) pcAmbientTick(); });
}
function renderSideQueue(force) {
  const w = $("pcwin"), list = $("pcSideQList"), head = $("pcSideQTitle"), sub = $("pcSideQSub");
  if (!w || !list || !watching || !w.classList.contains("rail")) return;
  pcAmbientSync();
  const parts = watching.parts;
  const isLib = !!(parts && parts.kind === "library" && parts.items && parts.items.length > 1);
  const hasParts = !!(parts && parts.items && parts.items.length > 1);
  const isLive = watching.kind === "live";
  let mode = "queue";
  let sig = "";
  let rows = "";
  sidePlayMap = {};

  if (hasParts) {
    mode = isLib ? "lib" : "parts";
    const cur = Number(parts.current || watching.part || watching.index || 1);
    const total = parts.items.length;
    sig = `p:${watching.sid}:${cur}:${total}:${parts.name || ""}`;
    if (!force && sig === sideQueueSig) return;
    head.textContent = parts.kind === "up" ? "更多视频" : "选集";
    sub.textContent = `共 ${total} · 第 ${cur}`;
    const start = Math.max(0, Math.min(cur - 4, total - 30));
    const slice = parts.items.slice(start, start + 30);
    rows = slice.map((ep) => {
      const active = Number(ep.n) === cur;
      const title = ep.title || partWord(ep.n);
      const meta = [active ? "正在播放" : (ep.watched ? "已看" : ""), ep.duration ? clock(ep.duration) : (ep.note || "")].filter(Boolean).join(" · ");
      const attr = isLib ? `data-side-lib="${esc(ep.id || "")}"` : `data-side-part="${esc(String(ep.n))}"`;
      const thumb = sideQueueThumb(ep.art || ep.thumb || (watching.item && watching.item.art && watching.item.art.url) || "", title, "video");
      return `<button type="button" class="pcqrow${active ? " cur" : ""}" ${attr}>
        <span class="pcqart">${thumb}<span class="badge b num">${esc(String(ep.n))}</span></span>
        <span class="pcqtx"><b>${esc(title)}</b><small>${esc(meta || partWord(ep.n))}</small></span>
      </button>`;
    }).join("");
  } else if (isLive && data && data.groups) {
    mode = "live";
    let grp = null;
    for (const g of data.groups) {
      if ((g.channels || []).some((c) => c.id === watching.channel)) { grp = g; break; }
    }
    const chs = grp ? (grp.channels || []) : [];
    sig = `l:${watching.channel}:${grp ? grp.name : ""}:${chs.length}`;
    if (!force && sig === sideQueueSig) return;
    head.textContent = grp && grp.name ? grp.name : "频道列表";
    sub.textContent = chs.length ? `${chs.length} 个台` : "";
    const curIdx = Math.max(0, chs.findIndex((c) => c.id === watching.channel));
    const start = Math.max(0, Math.min(curIdx - 3, chs.length - 24));
    rows = chs.slice(start, start + 24).map((c) => {
      const active = c.id === watching.channel;
      const e = typeof epgNow === "function" ? epgNow(c.id) : null;
      const meta = active ? ("正在播放" + (e && e.now ? " · " + e.now.title : "")) : (e && e.now ? e.now.title : (c.n ? `第 ${c.n} 台` : "直播"));
      const logo = c.logo ? `<img src="${esc(c.logo)}" alt="" loading="lazy">` : art(c.name || c.id, "w", { motif: 2 });
      return `<button type="button" class="pcqrow${active ? " cur" : ""}" data-side-ch="${esc(c.id)}">
        <span class="pcqart">${logo}${active ? '<span class="badge live">播放中</span>' : ""}</span>
        <span class="pcqtx"><b>${esc(c.name || c.id)}</b><small>${esc(meta)}</small></span>
      </button>`;
    }).join("");
  } else {
    const candidates = [];
    const seen = new Set();
    const curTitle = watchHeadline() || watching.title || watching.name || "正在播放";
    const curArt = sideCurrentArt();
    const curMeta = ["正在播放", watching.duration ? clock(watching.duration) : ""].filter(Boolean).join(" · ");
    const curKey = watching.video ? `${watching.video.site}:${watching.video.id}` : (watching.channel || curTitle);
    seen.add(curKey);
    seen.add(curTitle);
    const addCandidate = (it, metaText) => {
      if (!it || !it.play) return;
      const title = it.title || "";
      const k = (it.play && (it.play.url || it.play.library || it.play.channel || it.id)) || title;
      if (!title || seen.has(k) || seen.has(title)) return;
      seen.add(k);
      seen.add(title);
      candidates.push({ item: it, title, art: (it.art && it.art.url) || "", meta: metaText || it.subtitle || (it.duration ? clock(it.duration) : "视频") });
    };
    if (playCtx && Array.isArray(playCtx.list)) {
      for (const it of playCtx.list) addCandidate(it, it.subtitle || (it.duration ? clock(it.duration) : ""));
    }
    if (typeof webLibPlayItem === "function" && webLib && Array.isArray(webLib.items)) {
      for (const wItem of webLib.items) {
        const it = webLibPlayItem(wItem);
        addCandidate(it, [CH_WEB_LABELS[wItem.channel] || "网址", wItem.duration ? clock(wItem.duration) : webSiteName(wItem.site || webSiteKey(wItem.url))].filter(Boolean).join(" · "));
      }
    }
    if (homeData && Array.isArray(homeData.shelves)) {
      for (const sh of homeData.shelves) {
        if (!Array.isArray(sh.items)) continue;
        for (const it of sh.items) {
          addCandidate(it, it.subtitle || (it.duration ? clock(it.duration) : (sh.title || "")));
          if (candidates.length >= 12) break;
        }
        if (candidates.length >= 12) break;
      }
    }
    const picked = candidates.slice(0, 10);
    sig = `q:${watching.sid}:${curTitle}:${picked.map((x) => x.title).join("|")}`;
    if (!force && sig === sideQueueSig) return;
    head.textContent = "接下来播放";
    sub.textContent = picked.length ? `${picked.length} 项` : "";
    rows = `<div class="pcqrow cur" aria-current="true">
      <span class="pcqart">${sideQueueThumb(curArt, curTitle, watching.kind)}</span>
      <span class="pcqtx"><b>${esc(curTitle)}</b><small>${esc(curMeta)}</small></span>
    </div>` + picked.map((c, idx) => {
      const key = "sq" + idx;
      sidePlayMap[key] = c.item;
      return `<button type="button" class="pcqrow" data-side-play="${key}">
        <span class="pcqart">${sideQueueThumb(c.art, c.title, c.item.kind)}</span>
        <span class="pcqtx"><b>${esc(c.title)}</b><small>${esc(c.meta)}</small></span>
      </button>`;
    }).join("");
  }
  sideQueueSig = sig;
  list.innerHTML = rows;
  const activeEl = list.querySelector(".pcqrow.cur");
  if (activeEl && typeof activeEl.scrollIntoView === "function" && (mode === "parts" || mode === "lib" || mode === "live")) {
    try { activeEl.scrollIntoView({ block: "nearest" }); } catch (_) {}
  }
}
if ($("pcSideQList")) {
  $("pcSideQList").addEventListener("click", (event) => {
    const btn = event.target.closest("button");
    if (!btn) return;
    if (btn.dataset.sideLib) { playLibFile(btn.dataset.sideLib, ""); return; }
    if (btn.dataset.sidePart) { playPart(Number(btn.dataset.sidePart)); return; }
    if (btn.dataset.sideCh) { startDirect({ channel: btn.dataset.sideCh }); return; }
    if (btn.dataset.sidePlay) {
      const it = sidePlayMap[btn.dataset.sidePlay];
      if (it && it.play) pressed(btn, playOnPc(it.play, it.title, it.art && it.art.url));
    }
  });
}
let pcLayoutFrame = 0;
function pcLayoutSoon() { if (!pcLayoutFrame) pcLayoutFrame = requestAnimationFrame(() => { pcLayoutFrame = 0; pcLayout(); }); }
// 算画面的宽高（--pc-vw、--pc-vh；小窗的宽由它和旁边的选集撑开），页面让出的宽（#app 的 --pcw）。拖开过的小窗不出屏幕。
function pcLayout() {
  const w = $("pcwin"), app = $("app"), main = $("pcMain");
  w.style.setProperty("--pc-ar", String(pcAr));
  placeParts();
  if (w.classList.contains("rail")) {
    w.style.removeProperty("--pc-vw"); w.style.removeProperty("--pc-vh");
    if (w.dataset.moved) { delete w.dataset.moved; w.style.left = w.style.top = w.style.bottom = ""; }
    const rw = pcRailWidth();
    w.style.width = rw + "px";
    main.classList.remove("below");
    app.style.setProperty("--pcw", rw + "px");
    pcDock();
    renderSideQueue();
    pcAmbientSync();
    return { vw: rw, maxW: Math.min(PCW.RAIL_MAX, Math.round(innerWidth * 0.44)) };
  }
  if (w.hidden || isM() || w.classList.contains("big")) {
    w.style.removeProperty("--pc-vw"); w.style.removeProperty("--pc-vh");
    w.style.width = "";
    main.classList.toggle("below", isM() && !w.classList.contains("big"));
    app.style.removeProperty("--pcw");
    return;
  }
  const area = w.offsetParent ? w.offsetParent.getBoundingClientRect() : { left: 0, top: 0, width: innerWidth, height: innerHeight };
  const top = ($("top") ? $("top").offsetHeight : 76) + 6;
  const chrome = w.querySelector(".pcfoot").offsetHeight;     // 标题栏浮在画面上（无边框），不占高
  const roomW = area.width - 2 * PCW.MARGIN, roomH = area.height - PCW.BOTTOM - top - chrome;
  const open = !$("pcParts").hidden;
  const below = open && roomW - PCW.PARTS < PCW.MIN;
  const maxW = Math.max(160, Math.min(roomW - (open && !below ? PCW.PARTS : 0), (roomH - (below ? PCW.PARTS_BELOW : 0)) * pcAr));
  const vw = Math.round(Math.min(maxW, Math.max(PCW.MIN, pcWantWidth())));
  const vh = Math.round(vw / pcAr);
  main.classList.toggle("below", below);
  w.style.setProperty("--pc-vw", vw + "px");
  w.style.setProperty("--pc-vh", vh + "px");
  const total = vw + (open && !below ? PCW.PARTS : 0);
  w.style.width = "auto";       // 由画面撑开：画面的宽有过渡，小窗跟着一起变
  app.style.setProperty("--pcw", total + "px");
  pcDock();
  const grip = $("pcGrip");
  grip.setAttribute("aria-valuenow", String(Math.round(100 * (vw - PCW.MIN) / Math.max(1, maxW - PCW.MIN))));
  grip.setAttribute("aria-valuetext", "宽 " + vw + " 像素");
  if (w.dataset.moved) {
    const height = chrome + vh + (below ? PCW.PARTS_BELOW : 0);
    const left = Math.max(0, Math.min(parseFloat(w.style.left) || 0, area.width - total - 4));
    const y = Math.max(0, Math.min(parseFloat(w.style.top) || 0, area.height - height - 4));
    Object.assign(w.style, { left: left + "px", top: y + "px" });
  }
  return { vw, maxW };
}
// 把画面的宽改成 width（按能放下的夹住）；save：记进这个浏览器（松手时）。
function pcSetWidth(width, save) {
  const key = pcSizeKey();
  pcWidths[key] = Math.max(PCW.MIN, Math.round(width));
  const done = pcLayout();
  if (done) pcWidths[key] = done.vw;
  if (save && done) lsSet("rootv.pcw." + key, String(done.vw));
}
addEventListener("resize", pcLayoutSoon);
new ResizeObserver(pcLayoutSoon).observe(qs("#pcwin .pcfoot"));
new ResizeObserver(() => $("pcwin").style.setProperty("--pcctl-h", $("pcCtl").offsetHeight + "px")).observe($("pcCtl"), { box: "border-box" });
// 画面现在要的宽（有过渡时 offsetWidth 还是旧的）。
function pcBoxWidth() { return parseFloat($("pcwin").style.getPropertyValue("--pc-vw")) || $("pcBox").offsetWidth; }
document.addEventListener("fullscreenchange", pcLayoutSoon);
document.addEventListener("webkitfullscreenchange", pcLayoutSoon);
// 拖把手改大小：拖开过的小窗对角不动；停在右边的小窗右下角不动（只有左边和左上角的把手，CSS 收起了别的）。
// 角上的把手按横竖里拉得多的算。
for (const g of qsa("#pcwin .pcgrip")) {
  g.addEventListener("pointerdown", (event) => {
    const w = $("pcwin");
    if (event.button !== 0 || w.classList.contains("big") || isM()) return;
    event.preventDefault(); event.stopPropagation();
    const edge = g.dataset.edge, west = edge.includes("w"), north = edge.startsWith("n");
    const r = w.getBoundingClientRect(), area = w.offsetParent.getBoundingClientRect();
    const isRail = w.classList.contains("rail");
    const vw0 = isRail ? r.width : pcBoxWidth(), x0 = event.clientX, y0 = event.clientY;
    w.classList.add("sizing");
    try { g.setPointerCapture(event.pointerId); } catch (error) { /* 没捕获也能拖 */ }
    const move = (e) => {
      const dx = (e.clientX - x0) * (west ? -1 : 1), dy = (e.clientY - y0) * (north ? -1 : 1);
      if (isRail) { pcSetRailWidth(vw0 + dx, false); return; }
      pcSetWidth(vw0 + (edge.length === 2 ? Math.max(dx, dy * pcAr) : dx), false);
      if (!w.dataset.moved) return;
      const now = w.getBoundingClientRect();
      if (west) w.style.left = Math.max(0, r.right - now.width - area.left) + "px";
      if (north) w.style.top = Math.max(0, r.bottom - now.height - area.top) + "px";
    };
    const up = () => {
      g.removeEventListener("pointermove", move);
      g.removeEventListener("pointerup", up);
      g.removeEventListener("pointercancel", up);
      w.classList.remove("sizing");
      if (isRail) pcSetRailWidth(w.getBoundingClientRect().width, true);
      else pcSetWidth(pcBoxWidth(), true);
    };
    g.addEventListener("pointermove", move);
    g.addEventListener("pointerup", up);
    g.addEventListener("pointercancel", up);
  });
}
// 键盘：左上角的把手上 → ↑ 调大，← ↓ 调小，Home 最小，End 最大。
$("pcGrip").addEventListener("keydown", (event) => {
  const k = event.key, cur = pcBoxWidth();
  const to = k === "ArrowRight" || k === "ArrowUp" ? cur + PCW.STEP : k === "ArrowLeft" || k === "ArrowDown" ? cur - PCW.STEP
    : k === "Home" ? PCW.MIN : k === "End" ? 99999 : null;
  if (to === null) return;
  event.preventDefault(); event.stopPropagation();
  pcSetWidth(to, true);
});
qs("#pcwin .pchead").addEventListener("pointerdown", (event) => {
  const w = $("pcwin");
  if (event.button !== 0 || w.classList.contains("big") || w.classList.contains("rail") || isM() || event.target.closest("button, a, input")) return;
  const box = w.getBoundingClientRect(), area = w.offsetParent.getBoundingClientRect();
  const dx = event.clientX - box.left, dy = event.clientY - box.top;
  let moved = false;
  const move = (e) => {
    if (!moved && Math.abs(e.clientX - event.clientX) + Math.abs(e.clientY - event.clientY) < 6) return;
    moved = true;
    const x = Math.min(Math.max(0, e.clientX - area.left - dx), area.width - box.width);
    const y = Math.min(Math.max(0, e.clientY - area.top - dy), area.height - box.height);
    Object.assign(w.style, { left: x + "px", top: y + "px", right: "auto", bottom: "auto" });
    if (!w.dataset.moved) { w.dataset.moved = "1"; pcDock(); }
  };
  const up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); };
  addEventListener("pointermove", move);
  addEventListener("pointerup", up);
});
function pcWantBig() {
  return !isM() && lsGet("rootv.pcBig", "1") !== "0";
}
function pcShrinkForNav() {
  if (!$("pcwin").hidden && $("pcwin").classList.contains("big") && !macPipOn) {
    pcSetBig(false, false);
  }
}
function pcSetBig(want, save) {
  const w = $("pcwin");
  const big = typeof want === "boolean" ? want : !w.classList.contains("big");
  w.classList.toggle("big", big);
  $("watchBig").innerHTML = ic(big ? "shrink" : "expand", 16);
  $("watchBig").setAttribute("aria-label", big ? "缩小" : "放大");
  $("watchBig").title = big ? "缩小（Esc）" : "放大";
  if (save !== false && !isM()) lsSet("rootv.pcBig", big ? "1" : "0");
  if (watching) renderPc();
  pcRemotePush(true);
}
$("watchBig").onclick = () => pcSetBig();

// ======================================================================= 直播：分组 + 频道卡片 / 节目表

// 直播页上面的分段：频道（卡片）| 节目表（网格；手机上是每台的现在和接下来）。每个浏览器记住选的哪个。
let liveView = lsGet("rootv.liveView", "grid") === "guide" ? "guide" : "grid";
let guideSpan = GUIDE.SPANS.includes(Number(lsGet("rootv.guideSpan", ""))) ? Number(lsGet("rootv.guideSpan", "")) : GUIDE.SPAN;
function setLiveView(view) {
  liveView = view === "guide" ? "guide" : "grid";
  lsSet("rootv.liveView", liveView);
  guideScroll = null;       // 打开节目表时从「现在」开始看
  closeGuidePop(true);
  renderLive();
}
for (const b of qsa("#liveSeg [data-lv]")) b.onclick = () => setLiveView(b.dataset.lv);
for (const b of qsa("#guideSpan [data-span]")) b.onclick = () => {
  guideSpan = Number(b.dataset.span);
  lsSet("rootv.guideSpan", String(guideSpan));
  renderGuide(true);
};
$("guideNow").onclick = () => guideToNow(true);

let livePlat = lsGet("rootv.livePlat", "tv");
const livePlatData = { bili: { items: null, error: "", at: 0, q: "", busy: false }, yt: { items: null, error: "", at: 0, q: "", busy: false } };
let livePlatSig = "";
function livePlatforms() {
  const list = [["tv", "电视直播"]];
  if (!isGuest()) {
    list.push(["bili", "B 站直播"]);
    if (data && data.youtube && !liteOff("youtube", EDITION)) list.push(["yt", "YouTube 直播"]);
  }
  return list;
}
function renderLivePlatChips() {
  const box = $("livePlatChips");
  if (!box) return;
  const list = livePlatforms();
  if (!list.some(([id]) => id === livePlat)) livePlat = "tv";
  box.hidden = list.length < 2;
  syncChipButtons(box, list.map(([id, t]) => ({ id, label: t })), livePlat, (x) => {
    const b = el("button", "", x.label);
    b.type = "button";
    b.dataset.lplat = x.id;
    b.setAttribute("aria-pressed", String(x.id === livePlat));
    b.onclick = () => { livePlat = x.id; lsSet("rootv.livePlat", livePlat); renderLive(); };
    return b;
  });
}
async function loadPlatLive(plat, force) {
  const st = livePlatData[plat];
  if (!st || st.busy) return;
  const q = ($("livePlatQ") ? $("livePlatQ").value.trim() : "");
  if (!force && st.items !== null && st.q === q && Date.now() - st.at < 120000) { renderPlatLive(plat); return; }
  st.busy = true;
  st.q = q;
  if ($("livePlatFresh")) $("livePlatFresh").disabled = true;
  if (st.items === null) renderPlatLive(plat);
  try {
    const ep = plat === "bili" ? "api/live/bilibili" : "api/live/youtube";
    const ans = await call("GET", ep + (q ? "?q=" + encodeURIComponent(q) : ""));
    if (ans && ans.ok) {
      st.items = ans.items || []; st.error = ""; st.at = Date.now();
      if (force) toast("已刷新直播");
    } else if (st.items === null || force) {
      if (st.items === null) { st.items = []; st.error = (ans && ans.error) || "取不到直播列表"; }
      else toast((ans && ans.error) || "刷新直播失败", true);
    }
  } catch (error) {
    if (error instanceof SignedOut) { st.busy = false; if ($("livePlatFresh")) $("livePlatFresh").disabled = false; signedOut(); return; }
    if (st.items === null) { st.items = []; st.error = "网络不通"; }
    else if (force) toast("刷新直播失败", true);
  }
  st.busy = false;
  if ($("livePlatFresh")) $("livePlatFresh").disabled = false;
  if (route === "live" && livePlat === plat) renderPlatLive(plat);
}
function renderPlatLive(plat) {
  const grid = $("livePlatGrid"), cnt = $("livePlatCount"), st = livePlatData[plat];
  if (!grid || !st) return;
  const items = st.items || [];
  const sig = JSON.stringify([plat, !!(st.busy && !st.items), st.error || "", items]);
  if (sig === livePlatSig && grid.childElementCount) return;
  livePlatSig = sig;
  if (st.busy && !st.items) { grid.innerHTML = skelCards(8); if (cnt) cnt.textContent = "读取中…"; return; }
  if (st.error) { grid.innerHTML = `<p class="hint bad" style="grid-column:1/-1">${esc(st.error)}</p>`; if (cnt) cnt.textContent = ""; return; }
  if (cnt) cnt.textContent = items.length ? `共 ${items.length} 个正在直播` : "";
  if (!items.length) { grid.innerHTML = `<div class="empty" style="grid-column:1/-1"><b>没有找到正在直播的频道</b><p>换个关键词或点「刷新」再试。</p></div>`; return; }
  const html = items.map((x) => {
    const isBili = plat === "bili";
    const playObj = isBili
      ? { kind: "bililive", room: x.room, title: x.title, uname: x.uname }
      : { kind: "ytlive", id: x.id, title: x.title, uname: x.uname };
    const pid = reg({ id: `${plat}:${isBili ? x.room : x.id}`, kind: "live", title: x.title, subtitle: x.uname, art: { url: x.cover || "", ratio: "wide" }, play: playObj });
    const countNum = isBili ? x.online : x.viewers;
    const countText = countNum >= 10000 ? (countNum / 10000).toFixed(1) + " 万" : countNum ? String(countNum) : "";
    const badges = '<span class="badge live">直播</span>'
      + (x.followed ? '<span class="badge new" style="left:52px">关注</span>' : "")
      + (countText ? `<span class="badge r num">${esc(countText)}</span>` : "");
    const face = x.face ? `<img src="${esc(x.face)}" alt="" loading="lazy">` : avatarSVG(x.uname || "?", 20);
    const meta = [x.uname || (isBili ? "B 站主播" : "YouTube"), x.area || ""].filter(Boolean).join(" · ");
    return `<button type="button" class="card" data-play="${esc(pid)}" aria-label="播放直播 ${esc(x.title)}">
      <span class="art">${art(x.title || x.uname || "直播", "w", { motif: 2 })}${imgTag(x.cover)}${badges}</span>
      <span class="t">${esc(x.title)}</span>
      <span class="who">${face}<span class="s">${esc(meta)}</span></span>
    </button>`;
  }).join("");
  setKeepImgs(grid, html);
}
if ($("livePlatFresh")) $("livePlatFresh").onclick = () => { if (livePlat !== "tv") loadPlatLive(livePlat, true); };
if ($("livePlatQ")) {
  let lpqTimer = 0;
  $("livePlatQ").addEventListener("input", () => {
    clearTimeout(lpqTimer);
    lpqTimer = setTimeout(() => { if (livePlat !== "tv") loadPlatLive(livePlat, true); }, 350);
  });
}
function renderLive() {
  if (route !== "live" || !data) return;
  renderLivePlatChips();
  const isTv = livePlat === "tv";
  if ($("liveSeg")) $("liveSeg").hidden = !isTv;
  if ($("liveTvWrap")) $("liveTvWrap").hidden = !isTv;
  if ($("livePlatBox")) $("livePlatBox").hidden = isTv;
  if (!isTv) {
    if ($("liveHint")) $("liveHint").textContent = livePlat === "bili" ? "B 站开播关注与热门直播间" : "YouTube 正在直播";
    loadPlatLive(livePlat, false);
    return;
  }
  renderGroups();
  for (const b of qsa("#liveSeg [data-lv]")) b.setAttribute("aria-pressed", String(b.dataset.lv === liveView));
  $("liveGrid").hidden = liveView !== "grid";
  $("liveGuide").hidden = liveView !== "guide";
  if (liveView === "grid") renderChannels(); else renderGuide();
  renderLiveHint();
}
function renderLiveHint() {
  const to = currentTarget();
  const tap = !to ? "还没有小电视。" + (data.watch ? "" : "绑定以后点台就能换台。")
    : to === PC ? "点一下，在这台电脑上看（不动小电视）。" : "点一下，「" + targetName(to) + "」就换到这个台。";
  $("tapHint").textContent = tap;
  $("liveHint").textContent = data.epg ? "节目信息来自节目单（EPG）" : "";
  $("guideHint").textContent = (liveView === "guide" && !isM() ? "方向键在节目之间移动，回车播放或看详情。" : "")
    + "点台名或正在播的节目就播放：" + (to === PC ? "在这台电脑上看。" : to ? "「" + targetName(to) + "」换到这个台。" : "先绑定小电视。")
    + (data.now.online && data.now.channel ? "左边有色条的是「" + deviceName() + "」正在播的台。" : "");
}
// 小电视没在播时，默认选第一个有直播台的组（不是只有一张投屏卡片的「我的投屏」）。
function defaultGroup() {
  const groups = liteGroups(data.groups, EDITION);
  const names = groups.map((g) => g.name);
  if (data.now.group && names.includes(data.now.group) && data.now.online) return data.now.group;
  const live = groups.find((g) => g.channels.some((c) => !isRelay(c.id)));
  return (live || groups[0] || {}).name || "";
}
let groupsSig = "";
// 直播页最前面的「常看」：这个人看得最多的台（中转按看了多久算，livetally.py；/api/state 的 frequent）。
// 只是页面上的一组，不在频道表里：不能在这里调整分组。
const FREQUENT = "常看";
let liveFilter = "";
function frequentGroup() {
  const channels = ((data && data.frequent) || []).map(channelById).filter(Boolean);
  return channels.length ? { name: FREQUENT, channels } : null;
}
// 精简版没有投屏：不显示「我的投屏」组（liteGroups；小电视的频道表里还有投屏位，B 站推荐、关注的视频放在它上面）。
function liveGroups() {
  const f = frequentGroup();
  const groups = liteGroups(data.groups, EDITION);
  return f ? [f].concat(groups) : groups;
}
const nameKey = (s) => String(s).replace(/[\s\-_]+/g, "").toLowerCase();
// 直播页现在显示的那一组：「找台」里有字时是所有分组里台名对得上的台，不然是选中的分组（含「常看」）。
function shownGroup() {
  if (liveFilter) {
    const key = nameKey(liveFilter), seen = new Set(), channels = [];
    for (const g of liteGroups(data.groups, EDITION)) for (const c of g.channels) {
      if (!seen.has(c.id) && nameKey(c.name).includes(key)) { seen.add(c.id); channels.push(c); }
    }
    // 名字一样的在前，再是开头对上的（打「cctv1」时 CCTV1 在 CCTV10 前面），其余照频道表的顺序。
    const rank = (c) => (nameKey(c.name) === key ? 0 : nameKey(c.name).startsWith(key) ? 1 : 2);
    channels.sort((a, b) => rank(a) - rank(b));
    return { name: "", channels, found: true };
  }
  return liveGroups().find((g) => g.name === group) || null;
}
function syncChipButtons(box, items, activeId, makeBtn) {
  const keys = items.map((x) => `${x.id}:${x.label}:${x.count === undefined ? "" : x.count}`).join("|");
  if (box.dataset.keys === keys && box.children.length === items.length) {
    items.forEach((x, idx) => {
      const btn = box.children[idx];
      if (btn) btn.setAttribute("aria-pressed", String(x.id === activeId));
    });
    return;
  }
  box.dataset.keys = keys;
  box.replaceChildren(...items.map(makeBtn));
}
function renderGroups() {
  const groups = liveGroups();
  const names = groups.map((g) => g.name);
  if (!names.includes(group)) group = defaultGroup();
  const box = $("groups");
  const sig = JSON.stringify([group, liveFilter, groups.map((g) => [g.name, g.channels.length])]);
  if (sig === groupsSig && box.childElementCount) return;
  groupsSig = sig;
  const fk = focusKey();
  syncChipButtons(box, groups.map((g) => ({ id: g.name, label: g.name, count: g.channels.length })), liveFilter ? "" : group, (g) => {
    const b = el("button", "", g.label);
    b.setAttribute("aria-pressed", String(g.id === group && !liveFilter));
    b.appendChild(el("em", "", String(g.count)));
    b.dataset.k = "grp-" + g.id;
    b.onclick = () => { group = g.id; liveFilter = $("liveFind").value = ""; closeGuidePop(true); renderLive(); loadEpg(); };
    return b;
  });
  restoreFocus(fk);
}
const isRelay = (id) => /^(up|sr|fv)\d\d$/.test(id) || id === "cast";
// 点一个台：播到「播放到」选的地方（小电视在播的这个台、又是对着它，就打开遥控）。
function playChannel(c) {
  if (!c) return;
  const air = !pending && c.id === data.now.channel && data.now.online;
  if (air && currentTarget() === deviceId()) { openRemote(); return; }
  play({ kind: isRelay(c.id) ? "channel" : "live", channel: c.id, title: c.name }, null, c.name);
}
function channelById(id) {
  for (const g of data.groups) { const c = g.channels.find((x) => x.id === id); if (c) return c; }
  return null;
}
const logoImg = (id) => `<img src="api/art/logo/${encodeURIComponent(id)}" alt="" loading="lazy" decoding="async">`;
// 直播台的真画面封面和「暂时打不开」（中转在后台自动检测线路时取、时测的，linecheck.py；/api/state 的 live_status）。
function liveCover(id) {
  const v = data && data.live_status && data.live_status.covers[id];
  return v ? "api/art/live/" + encodeURIComponent(id) + "?v=" + v : "";
}
const liveDead = (id) => !!(data && data.live_status && data.live_status.dead.includes(id));
// 没有节目单时（UP 主、剧集、投屏台）在节目表里写的一句话。
function relayLine(c, sites) {
  if (c.id === "cast") return "投屏：手机或电脑投过来的视频";
  if (/^up/.test(c.id)) return (sites[c.id] ? siteTag(sites[c.id]) + " · " : "") + "UP 主的视频，一个接一个播";
  if (isFav(c.id)) return (sites[c.id] ? siteTag(sites[c.id]) + " · " : "") + "收藏夹，按收藏的先后接着上次播";
  return (sites[c.id] ? siteTag(sites[c.id]) + " · " : "") + "剧集，按顺序接着上次播";
}
function relaySites() {
  const sites = {};
  for (const c of data.creators) sites[c.id] = c.site;
  for (const s of data.series || []) sites[s.id] = s.site;
  return sites;
}
let channelsSig = "";
function renderChannels() {
  if (route !== "live" || liveView !== "grid" || !data) return;
  prepareGroupSoon();
  const grid = $("channels");
  const current = shownGroup();
  const shown = current ? current.channels.map((c) => epgNow(c.id)) : [];
  const sig = JSON.stringify([group, liveFilter, current, data.now.channel, data.now.online, pending, watching && watching.channel, adjusting,
                              Math.floor(Date.now() / 60000), shown, deviceId(), data.live_status]);
  if (sig === channelsSig && grid.childElementCount) return;
  channelsSig = sig;
  const fk = focusKey();
  grid.replaceChildren();
  if (!current) return;
  if (current.found && !current.channels.length) {
    grid.appendChild(el("p", "hint", "没有名字里带「" + liveFilter + "」的台"));
    return;
  }
  const sites = relaySites();
  const movable = movableGroup(group) && !current.found;
  const nowS = Date.now() / 1000;
  current.channels.forEach((c, i) => {
    const air = !pending && c.id === data.now.channel && data.now.online;
    const going = pending && pending.kind === "switch" && c.id === pending.channel;
    const pc = watching && watching.mode === "direct" && watching.channel === c.id;
    const relay = isRelay(c.id);
    // 全部线路都不通（后台自检的结果）：变暗、标「暂时打不开」，照样能点（点了会再试）。
    const dead = !relay && !air && !pc && liveDead(c.id);
    const card = el("button", "card" + (air ? " air" : "") + (going ? " going" : "") + (pc ? " pcair" : "") + (dead ? " dead" : ""));
    card.dataset.k = "ch-" + c.id;
    const e = shown[i];
    const badge = air ? deviceName() + "在播" : pc ? "电脑上在放" : relay ? (c.id === "cast" ? "投屏" : sites[c.id] ? siteTag(sites[c.id]) : "") : dead ? "暂时打不开" : "直播";
    // 有真画面封面时它铺满卡片，台标缩到左下角；没有时照旧是生成的图加居中的大台标。
    const cover = relay ? "" : liveCover(c.id);
    const logo = relay ? "" : cover
      ? `<span class="logo-on">${badgeSVG(c.name)}${logoImg(c.id).replace("<img ", '<img style="position:absolute;inset:4px;margin:auto" ')}</span>`
      : `<span class="logo-big">${badgeSVG(c.name)}${logoImg(c.id)}</span>`;
    const pct = progressOf(e.now, nowS);
    const line = going ? "切换中…" : e.now ? epgText(e.now, hm) : relay ? relayLine(c, sites) : "";
    card.innerHTML = `<span class="art">${art(c.name, "w", { title: relay ? c.name : "" })}${imgTag(cover)}${logo}${badge ? `<span class="badge ${(relay || dead) && !air && !pc ? "" : "live"}">${esc(badge)}</span>` : ""}`
      + `<span class="badge r">${pad(c.n)}</span>${e.now ? `<span class="pbar"><i style="width:${(pct * 100).toFixed(1)}%"></i></span>` : ""}</span>`
      + `<span class="t">${esc(c.name)}</span>`
      + (e.now && !going ? `<span class="s onair"><span class="et">正在播：${esc(e.now.title)}</span><span class="tm">&nbsp;· ${hm(e.now.start)}–${hm(e.now.end)}</span></span>`
        : `<span class="s">${esc(line) || "&nbsp;"}</span>`)
      + `<span class="s2">${e.next ? "接下来 " + hm(e.next.start) + " " + esc(e.next.title) : "&nbsp;"}</span>`;
    card.setAttribute("aria-label", "播放 " + c.name + (dead ? "（暂时打不开）" : "") + (e.now ? "，正在播 " + e.now.title + "，" + hm(e.now.start) + " 到 " + hm(e.now.end) : ""));
    if (adjusting && movable) {
      const select = el("select", "field");
      select.style.marginTop = "8px";
      for (const name of data.group_names) {
        const option = el("option", "", name);
        option.value = name;
        option.selected = name === group;
        select.appendChild(option);
      }
      select.onclick = (event) => event.stopPropagation();
      select.onchange = async () => {
        try {
          const answer = await call("POST", "api/groups", { channel: c.id, group: select.value });
          if (!answer.ok) toast(answer.error, true); else toast("已移到「" + select.value + "」");
        } catch (error) { if (error instanceof SignedOut) signedOut(); }
        refresh();
      };
      const wrap = el("div");
      wrap.append(card, select);
      card.onclick = null;
      grid.appendChild(wrap);
      return;
    }
    // 这台电脑上正在看直播、点台也是在电脑上放：鼠标停在直播台上就先转起来（预热）。
    if (!relay) warmOnHover(card, () => (currentTarget() === PC ? c.id : null));
    card.onclick = () => { if (!going) playChannel(c); };
    grid.appendChild(card);
  });
  restoreFocus(fk);
}
// 找台：边打边筛，所有分组一起找；Esc 清空回到选中的分组。
$("liveFind").oninput = () => { liveFilter = $("liveFind").value.trim(); renderLive(); loadEpg(); };
$("liveFind").onkeydown = (event) => {
  if (event.key === "Escape" && $("liveFind").value) {
    event.preventDefault();
    event.stopPropagation();
    $("liveFind").value = liveFilter = "";
    renderLive();
  }
};
$("adjust").onclick = () => {
  adjusting = !adjusting;
  $("adjust").textContent = adjusting ? "完成" : "调整分组";
  $("adjust").classList.toggle("on", adjusting);
  if (data) renderChannels();
};

// ---------- 节目表：行是这一组的台，横着是时间（现在前 1 小时到后几个小时），竖线是现在 ----------
let guideData = null;     // {key, at, from, to, channels: {台 id: [节目…]}}
let guideBusy = "";
// 节目表要的台：这一组的台（直播台问节目单；UP 主、剧集、投屏台也列出来，写一句它播什么）。
function guideChannels() {
  const g = shownGroup();
  return g ? g.channels.slice(0, GUIDE.ROWS) : [];
}
async function loadGuide(force) {
  if (route !== "live" || liveView !== "guide" || !data || !data.epg) return;
  const ids = guideChannels().map((c) => c.id).filter((id) => !isRelay(id));
  const w = guideWindow(Date.now() / 1000, guideSpan, epgWin);
  const key = [group, w.from, w.to, ids.join(",")].join("|");
  if (!ids.length || guideBusy === key) return;
  if (!force && guideData && guideData.key === key && Date.now() - guideData.at < 300000) return;
  guideBusy = key;
  const chunks = [];
  for (let i = 0; i < ids.length; i += GUIDE.CHUNK) chunks.push(ids.slice(i, i + GUIDE.CHUNK));
  let answers;
  try {
    answers = await Promise.all(chunks.map((c) => call("GET", "api/epg?channels=" + c.map(encodeURIComponent).join(",")
      + "&from=" + w.from + "&to=" + w.to + "&max=" + GUIDE.MAX)));
  } catch (error) { guideBusy = ""; if (error instanceof SignedOut) signedOut(); return; }
  guideBusy = "";
  if (answers.some((a) => !a || !a.ok)) return;
  const channels = {};
  for (const a of answers) {
    if (a.window) epgWin = a.window;
    for (const [id, e] of Object.entries(a.channels || {})) {
      channels[id] = e.programmes || [];
      epg[id] = { now: e.now, next: e.next };
    }
  }
  for (const id of ids) { epgAsked.add(id); if (!channels[id]) delete epg[id]; }
  guideData = { key, at: Date.now(), from: w.from, to: w.to, channels };
  renderGuide(true);
}
function dayLabel(at) {
  const d = new Date(at * 1000), t = new Date();
  const same = (x, y) => x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate();
  const tomorrow = new Date(t.getFullYear(), t.getMonth(), t.getDate() + 1);
  const word = same(d, t) ? "今天" : same(d, tomorrow) ? "明天" : "";
  return (word ? word + " · " : "") + (d.getMonth() + 1) + "月" + d.getDate() + "日 周" + "日一二三四五六"[d.getDay()];
}
let guideSig = "", guideScroll = null;
function renderGuide(force) {
  if (route !== "live" || liveView !== "guide" || !data) return;
  const box = $("guide");
  $("guideTools").hidden = !data.epg;
  if (!data.epg) {
    guideSig = "";
    box.innerHTML = `<div class="empty"><div class="eic">${ic("guide", 40)}</div><b>还没有节目单</b><p>${me && me.role === "admin"
      ? "在「管理 → 频道表 → 节目单」里选一个来源就有了。"
      : "请管理员在「管理 → 频道表 → 节目单」里打开。"}</p>${me && me.role === "admin" ? `<a class="btn sm" href="#/admin/channels">去打开</a>` : ""}</div>`;
    return;
  }
  const nowS = Date.now() / 1000;
  const m = isM();
  const chans = guideChannels();
  const w = guideWindow(nowS, guideSpan, epgWin);
  const have = guideData && guideData.from === w.from && guideData.to === w.to && guideData.key.startsWith(group + "|") ? guideData : null;
  for (const b of qsa("#guideSpan [data-span]")) b.setAttribute("aria-pressed", String(Number(b.dataset.span) === guideSpan));
  const sig = JSON.stringify([group, m, w, have && have.at, Math.floor(nowS / 60), data.now.channel, data.now.online,
                              watching && watching.channel, pending && pending.channel, chans.map((c) => [c.id, c.name, epgNow(c.id)])]);
  // 详情弹着时不重画（它指着的那个节目块会没了）；关掉以后下一次刷新再画。
  if (box.childElementCount && (!$("gpop").hidden || (!force && sig === guideSig))) { loadGuide(); return; }
  guideSig = sig;
  const fk = focusKey();
  const sc = qs(".gscroll", box);
  const keep = sc ? { x: sc.scrollLeft, y: sc.scrollTop } : null;
  const sites = relaySites();
  const listOf = (c) => (have && have.channels[c.id]) || (() => { const e = epg[c.id]; return e ? [e.now, e.next].filter(Boolean) : []; })();
  const onTv = data.now.online ? data.now.channel : "";
  if (!chans.length) box.innerHTML = `<div class="empty"><p>这一组没有台。</p></div>`;
  else if (m) box.innerHTML = guideListHTML(chans, listOf, nowS, sites, onTv);
  else box.innerHTML = guideGridHTML(chans, listOf, w, nowS, sites, onTv, !have);
  const sc2 = qs(".gscroll", box);
  if (sc2) {
    // 同一组重画：停在原来看的时间（半点一过时间段往后挪了，滚动位置跟着挪）；换了组、第一次画：回到现在。
    if (keep && guideScroll && guideScroll.group === group) {
      sc2.scrollLeft = keep.x - (w.from - guideScroll.from) / 60 * GUIDE.PPM;
      sc2.scrollTop = keep.y;
    } else guideToNow(false);
    guideScroll = { group, from: w.from };
    pinGuide();
    sc2.addEventListener("scroll", () => requestAnimationFrame(pinGuide), { passive: true });
  }
  restoreFocus(fk);
  loadGuide();
}
function guideGridHTML(chans, listOf, w, nowS, sites, onTv, loading) {
  const ppm = GUIDE.PPM, W = (w.to - w.from) / 60 * ppm;
  const ticks = guideTicks(w.from, w.to, GUIDE.STEP_S).map((t) => {
    const label = hm(t) === "00:00" ? dayLabel(t).replace(/^.* · /, "").replace(/ 周.$/, "") : hm(t);
    return `<span style="left:${((t - w.from) / 60 * ppm).toFixed(1)}px">${esc(label)}</span>`;
  }).join("");
  const rows = chans.map((c) => {
    const relay = isRelay(c.id), list = relay ? [] : listOf(c);
    const blocks = guideBlocks(list, w.from, w.to, nowS, ppm);
    const cur = nowNext(list, nowS).now;
    const head = `<button class="gch${c.id === onTv ? " cur" : ""}" data-gplay="${esc(c.id)}" data-k="gch-${esc(c.id)}" aria-label="播放 ${esc(c.name)}${cur ? "，正在播 " + esc(cur.title) : ""}">`
      + `<span class="no">${pad(c.n)}</span><span class="lg">${relay ? avatarSVG(c.name, 34) : badgeSVG(c.name) + logoImg(c.id)}</span>`
      + `<span class="nm">${esc(c.name)}${cur ? `<small>${esc(cur.title)}</small>` : ""}</span></button>`;
    let cells;
    if (blocks.length) {
      cells = blocks.map((b) => `<button class="gp ${b.state}" style="left:${(b.left + 2).toFixed(1)}px;width:${Math.max(4, b.width - 4).toFixed(1)}px" data-gp="${esc(c.id)}:${b.p.start}" data-k="gp-${esc(c.id)}-${b.p.start}" data-left="${b.left.toFixed(1)}" data-w="${b.width.toFixed(1)}"`
        + ` aria-label="${esc(c.name)} ${hm(b.p.start)} 到 ${hm(b.p.end)} ${esc(b.p.title)}${b.state === "now" ? "，正在播，回车播放" : b.state === "past" ? "，已经播完" : ""}">`
        + `<b>${esc(b.p.title)}</b><small>${hm(b.p.start)}–${hm(b.p.end)}</small>${b.state === "now" ? `<span class="gpb" style="width:${(b.pct * 100).toFixed(1)}%"></span>` : ""}</button>`).join("");
    } else {
      const text = relay ? relayLine(c, sites) : loading && epgAsked.has(c.id) === false ? "正在读节目单…" : "没有节目信息 · 点这里看这个台";
      cells = `<button class="gp none" style="left:2px;width:${(W - 4).toFixed(1)}px" data-gplay="${esc(c.id)}" data-k="gp-${esc(c.id)}-none" data-left="0" data-w="${W.toFixed(1)}" aria-label="播放 ${esc(c.name)}"><b>${esc(text)}</b></button>`;
    }
    return `<div class="grow"><div class="gcell">${head}</div><div class="gprogs" style="width:${W.toFixed(1)}px">${cells}</div></div>`;
  }).join("");
  const nowX = GUIDE.CHW + (nowS - w.from) / 60 * ppm;
  return `<div class="gscroll" style="--chw:${GUIDE.CHW}px"><div class="ginner" style="width:${(GUIDE.CHW + W).toFixed(0)}px">`
    + `<div class="gruler"><div class="gcorner">${esc(dayLabel(nowS))}</div><div class="gticks" style="width:${W.toFixed(0)}px">${ticks}`
    + `<b class="gnowtag" style="left:${(nowX - GUIDE.CHW).toFixed(1)}px" aria-hidden="true">${hm(nowS)}</b></div></div>`
    + rows + `<div class="gnow" style="left:${nowX.toFixed(1)}px" aria-hidden="true"></div></div></div>`;
}
// 手机：每个台一行，现在播的（进度）和接下来的；点一行就播这个台。
function guideListHTML(chans, listOf, nowS, sites, onTv) {
  return `<div class="glist">` + chans.map((c) => {
    const relay = isRelay(c.id), nn = relay ? { now: null, next: null } : nowNext(listOf(c), nowS);
    const p = nn.now, n = nn.next;
    const body = p ? `<span class="gn">${esc(p.title)}</span><span class="gtm"><span>${hm(p.start)}–${hm(p.end)}</span><span class="trk"><i style="width:${(progressOf(p, nowS) * 100).toFixed(1)}%"></i></span></span>`
      : `<span class="gn dim">${esc(relay ? relayLine(c, sites) : "没有节目信息")}</span>`;
    return `<button class="gli${c.id === onTv ? " cur" : ""}" data-gplay="${esc(c.id)}" data-k="gli-${esc(c.id)}" aria-label="播放 ${esc(c.name)}${p ? "，正在播 " + esc(p.title) : ""}">`
      + `<span class="lg">${relay ? avatarSVG(c.name, 40) : badgeSVG(c.name) + logoImg(c.id)}</span>`
      + `<span class="gtx"><span class="gname"><span class="no">${pad(c.n)}</span>${esc(c.name)}${c.id === onTv ? `<em>${esc(deviceName())}在播</em>` : ""}</span>${body}`
      + (n ? `<span class="gx">接下来 ${hm(n.start)} ${esc(n.title)}</span>` : "") + `</span></button>`;
  }).join("") + `</div>`;
}
// 横向滚动：被左边切掉一截的节目把标题挪到看得见的地方。
function pinGuide() {
  const sc = qs("#guide .gscroll");
  if (!sc) return;
  const x = sc.scrollLeft;
  for (const b of qsa(".gp", sc)) b.style.paddingLeft = pinPad(Number(b.dataset.left), Number(b.dataset.w), x) + "px";
}
// 「回到现在」：把现在那条线挪到左边台名旁边一点的地方。
function guideToNow(smooth) {
  const sc = qs("#guide .gscroll");
  if (!sc) return;
  const w = guideWindow(Date.now() / 1000, guideSpan, epgWin);
  const x = Math.max(0, (Date.now() / 1000 - w.from) / 60 * GUIDE.PPM - 150);
  sc.scrollTo({ left: x, behavior: smooth && !RM.matches ? "smooth" : "auto" });
}
// 点节目表：台名、正在播的节目 → 播；过去和以后的节目 → 弹出详情。
$("guide").addEventListener("click", (event) => {
  const t = event.target.closest("[data-gplay], [data-gp]");
  if (!t || !data) return;
  if (t.dataset.gplay) { playChannel(channelById(t.dataset.gplay)); return; }
  const [id, start] = t.dataset.gp.split(":");
  const c = channelById(id), list = (guideData && guideData.channels[id]) || [];
  const e = epg[id] || {};
  const p = list.concat([e.now, e.next]).find((x) => x && String(x.start) === start);
  if (!c || !p) return;
  const nowS = Date.now() / 1000;
  if (p.start <= nowS && nowS < p.end) { playChannel(c); return; }
  openGuidePop(t, c, p);
});
let popFrom = null;
function openGuidePop(anchor, c, p) {
  const pop = $("gpop"), nowS = Date.now() / 1000, cur = epgNow(c.id).now;
  const past = p.end <= nowS, mins = Math.round((p.end - p.start) / 60), wait = Math.max(1, Math.round((p.start - nowS) / 60));
  const waitText = wait >= 60 ? Math.floor(wait / 60) + " 小时" + (wait % 60 ? " " + (wait % 60) + " 分钟" : "") : wait + " 分钟";
  pop.innerHTML = `<div class="gpc">${pad(c.n)} · ${esc(c.name)}</div><h4 id="gpopT">${esc(p.title)}</h4>`
    + `<div class="gpt">${dayLabel(p.start).replace(/ 周.$/, "")} ${hm(p.start)}–${hm(p.end)} · ${mins} 分钟</div>`
    + `<p>${past ? "已经播完，暂时不能回看。" : hm(p.start) + " 开始，还有 " + waitText + "。到时候再来点它，或者现在先看这个台正在播的。"}</p>`
    + `<div class="actions"><button class="btn pri sm" data-popplay>${ic("play", 16)}看这个台现在播的${cur ? `<small>${esc(cur.title)}</small>` : ""}</button><button class="btn sm" data-popclose>关闭</button></div>`;
  popFrom = anchor;
  pop.hidden = false;
  const r = anchor.getBoundingClientRect(), pw = Math.min(340, innerWidth - 24);
  pop.style.width = pw + "px";
  const ph = pop.offsetHeight, below = r.bottom + 8 + ph < innerHeight - 90;
  pop.style.left = Math.max(12, Math.min(innerWidth - pw - 12, r.left + Math.min(r.width, 300) / 2 - pw / 2)) + "px";
  pop.style.top = Math.max(12, below ? r.bottom + 8 : r.top - 8 - ph) + "px";
  pop.querySelector("[data-popplay]").onclick = () => { closeGuidePop(true); playChannel(c); };
  pop.querySelector("[data-popclose]").onclick = () => closeGuidePop(true);
  pop.querySelector("[data-popplay]").focus({ preventScroll: true });
}
// back：把焦点还给打开它的那个节目块（Esc、关闭按钮）；点了别处、滚动了就不还。
function closeGuidePop(back) {
  const pop = $("gpop");
  if (pop.hidden) return;
  pop.hidden = true;
  if (back && popFrom && document.contains(popFrom)) popFrom.focus({ preventScroll: true });
  popFrom = null;
}
document.addEventListener("pointerdown", (event) => {
  if (!$("gpop").hidden && !event.target.closest("#gpop, [data-gp]")) closeGuidePop(false);
});
// 用户滚动了（滚轮、触摸）：详情不跟着走，关掉。
document.addEventListener("wheel", (event) => { if (!$("gpop").hidden && !event.target.closest("#gpop")) closeGuidePop(false); }, { passive: true });

// ======================================================================= 选集（抽屉）

let eps = null, epPending = 0, epLoading = false;

async function openEpisodes(id) {
  eps = null; epPending = 0;
  const sr = ((data && data.series) || []).find((x) => x.id === id);
  $("epId").textContent = id.toUpperCase();
  $("epName").textContent = sr ? sr.name : "";
  $("epSum").textContent = "正在取集数…";
  $("epList").replaceChildren();
  $("epActs").replaceChildren();
  openSheet($("drawer"));
  await loadEpisodes(id, true);
}
$("epClose").onclick = () => closeSheets();

async function loadEpisodes(id, scroll) {
  epLoading = true;
  let answer;
  const id2 = deviceId();
  try { answer = await call("GET", "api/series/" + id + "/episodes" + (id2 ? "?device=" + encodeURIComponent(id2) : "")); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  finally { epLoading = false; }
  if ($("drawer").hidden) return;
  if (!answer.ok) { toast(answer.error, true); closeSheets(); return; }
  eps = answer;
  renderEpisodes(scroll);
}

function renderEpisodes(scroll) {
  const list = $("epList");
  const mark = eps.playing || eps.next;
  const frag = document.createDocumentFragment();
  for (const ep of eps.episodes) {
    const row = el("button", "ep" + (ep.state === "watched" && ep.n !== mark ? " seen" : "") + (ep.n === mark ? " cur" : "") + (ep.n === epPending ? " pending" : ""));
    row.dataset.n = String(ep.n);
    const label = ep.n === epPending ? "切换中…" : ep.n === eps.playing ? "播放中"
      : ep.state === "current" ? (ep.position ? "看到 " + clock(ep.position) : "接着播")
      : ep.state === "watched" ? "看过" : ep.duration ? clock(ep.duration) : "";
    row.append(el("span", "n", pad(ep.n)), el("span", "t", ep.title || "第 " + ep.n + " 集"), el("span", "s", label));
    frag.appendChild(row);
  }
  list.replaceChildren(frag);
  $("epName").textContent = eps.name;
  const to = currentTarget();
  $("epSum").textContent = "共 " + eps.total + " 集 · " + (eps.playing ? "正在播第 " + eps.playing + " 集" : "下次从第 " + eps.next + " 集播")
    + (to === PC ? " · 点一集，在" + localDeviceName() + "上看这一集（不动小电视的进度）" : to ? " · 点一集，「" + targetName(to) + "」就从这一集播" : "");
  const acts = $("epActs");
  if (!acts.childElementCount) {
    const n = eps.playing || eps.next || 1;
    acts.innerHTML = splitHTML("sr:" + eps.id, "播放第 " + n + " 集");
    ITEMS["sr:" + eps.id] = { title: eps.name + " 第 " + n + " 集", subtitle: eps.name, play: { kind: "episode", channel: eps.id, episode: n } };
  }
  if (scroll) { const cur = list.querySelector(".ep.cur"); if (cur) cur.scrollIntoView({ block: "center" }); }
}
$("epList").onclick = async (event) => {
  const row = event.target.closest(".ep");
  if (!row || !eps || epPending) return;
  const n = Number(row.dataset.n);
  const id = eps.id, name = eps.name;
  const item = { kind: "episode", channel: id, episode: n, title: name + " 第 " + n + " 集" };
  const to = currentTarget();
  if (to && to !== PC && to !== REMOTE_PC && n === eps.playing && to === deviceId()) { toast("正在播这一集"); return; }
  if (to === PC || !to || !remember || !targetOnline(to)) { closeSheets(true); play(item, null, name + " 第 " + n + " 集"); return; }
  epPending = n;
  renderEpisodes(false);
  try { await play(item, to, name + " 第 " + n + " 集"); }
  finally { epPending = 0; if (eps) await loadEpisodes(id, false); }
};
function followEpisodes() {
  if (!eps || epLoading || epPending || $("drawer").hidden) return;
  const sr = (data.series || []).find((x) => x.id === eps.id);
  const playing = data.now.online && data.now.channel === eps.id ? data.now.episode : 0;
  if ((sr && sr.episode !== eps.next) || playing !== eps.playing) loadEpisodes(eps.id, false);
}
$("openEps").onclick = () => { if (data && data.now.total) openEpisodes(data.now.channel); };

// ======================================================================= 订阅：剧集和 UP 主

// ---- 收藏夹台的纯函数（tests/console_fav_test.mjs 截出这一段单独测；remote.html 有同样的一段）----
// 收藏夹台（fv01…，P1c）在 /api/state 里和剧集一起（series，kind 一样），但不算剧集：不数进「N 部」、不上剧集页，
// 单独列在 UP 主页。投屏、UP 主、B站收藏三组按台 id 固定，「常看」只是页面上的一组：都不能调整分组。
const FIXED_GROUPS = Object.freeze(["我的投屏", "UP 主", "B站收藏"]);
const isFav = (id) => /^fv\d\d$/.test(id);
function favChannels(series) { return (series || []).filter((s) => isFav(s.id)); }
function seriesOnly(series) { return (series || []).filter((s) => !isFav(s.id)); }
function movableGroup(name) { return !FIXED_GROUPS.includes(name) && name !== "常看"; }
// ---- 收藏夹台的纯函数到此

function removeButton(kind, item) {
  return button("删除", "linkbtn red", async (event) => {
    event.stopPropagation();
    if (!confirm("删除「" + item.name + "」这个台？" + (kind === "series" ? "看到哪一集也会忘掉。" : ""))) return;
    try {
      const answer = await call("DELETE", "api/" + kind + "/" + item.id);
      if (!answer.ok) toast(answer.error, true);
    } catch (error) { if (error instanceof SignedOut) signedOut(); }
    refresh();
    loadHome(true);
    if (kind === "series") loadSeriesWall(true);
  });
}
// UP 主：中转只轮播最新的 20 个投稿，「未看」只数这些；count 是 UP 主一共有多少个（不知道时为 0）。
function upMeta(c) {
  const count = Math.max(c.count || 0, c.total);
  return siteTag(c.site) + " · 共 " + count + " 个视频 · " + (count > c.total ? "最近 " + c.total + " 个里" : "") + "未看 " + c.left;
}
function onAir(id) { return data.now && data.now.online && data.now.channel === id; }
function playButton(item) {
  const b = button("播放", "linkbtn play", (event) => { event.stopPropagation(); play({ kind: "channel", channel: item.id, title: item.name }, null, item.name); });
  b.title = "播放到「" + targetName(currentTarget()) + "」";
  return b;
}
function pickButton(item) {
  const b = button("播放到…", "linkbtn", (event) => { event.stopPropagation(); openTarget({ kind: "channel", channel: item.id, title: item.name }, "", item.name); });
  return b;
}
function listRow(cls, title, sub, acts) {
  const row = el("div", "li" + (cls ? " " + cls : ""));
  const tx = el("span", "tx");
  tx.appendChild(el("b", "", title));
  if (sub) tx.appendChild(el("small", "", sub));
  const box = el("span", "acts");
  box.append(...acts);
  row.append(tx, box);
  return row;
}
function emptyRow(text) {
  const row = el("div", "li");
  row.appendChild(el("span", "empty-t", text));
  return row;
}
let subsSig = "";
function renderSubs() {
  if (!me || isGuest()) return;
  const sig = JSON.stringify([data.creators, data.series, data.room, data.now.channel, data.now.online, currentTarget(), deviceName()]);
  if (sig === subsSig) return;
  subsSig = sig;
  $("subsHint").textContent = "「播放」播到「播放到」选的地方（" + targetName(currentTarget()) + "）。";
  const ups = $("creatorRows");
  ups.replaceChildren();
  $("upCount").textContent = data.creators.length + " / 12 个 UP 主";
  $("upCount2").textContent = data.creators.length + " / 12";
  if (!data.creators.length) ups.appendChild(emptyRow("还没有添加 UP 主：在下面粘贴主页链接，或者去搜索里找"));
  for (const c of data.creators) {
    // 点这一行（不是按钮）：这个 UP 主的资料页（#/up/<台 id>）。
    const row = listRow("tap" + (onAir(c.id) ? " air" : ""), c.name, upMeta(c) + (onAir(c.id) ? " · " + deviceName() + "正在播" : ""),
                        [playButton(c), pickButton(c), removeButton("creators", c)]);
    row.onclick = () => { location.hash = "#/up/" + c.id; };
    ups.appendChild(row);
  }
  renderFavRows();
  const room = data.room || {};
  $("seriesCount").textContent = seriesOnly(data.series).length + " 部" + (room.fits === false ? " · 频道列表已满" : "");
  markSubscribed();
}
// UP 主页上的收藏夹台：一个收藏夹一行，能播放、选集、删除（DELETE api/creators/<fv 台 id>，和删 UP 主台一样）。
// 没有收藏夹台、也没登录 B 站（加不了）时整块藏起来。
function renderFavRows() {
  const favs = favChannels(data.series), box = $("favRows");
  $("favBox").hidden = !favs.length && !biliOn();
  $("favCount").textContent = favs.length + " / 8";
  box.replaceChildren();
  if (!favs.length) box.appendChild(emptyRow("还没有收藏夹台：点下面的「从 B 站收藏夹加台」"));
  for (const c of favs) {
    const meta = c.id.toUpperCase() + " · " + siteTag(c.site) + "收藏夹 · 第 " + (c.episode || 1) + " / " + c.total + " 个"
      + (onAir(c.id) ? " · " + deviceName() + "正在播" : "");
    const eps = button("选集", "linkbtn", (event) => { event.stopPropagation(); openEpisodes(c.id); });
    box.appendChild(listRow(onAir(c.id) ? "air" : "", c.name, meta, [playButton(c), eps, removeButton("creators", c)]));
  }
}
// ======================================================================= 资料页：剧集、UP 主（server/relay/detail.py）
// 剧集海报墙（GET api/detail/series）、一部剧（#/series/<台 id>，GET api/detail/series/<台 id>）、一个 UP 主
// （#/up/<台 id 或关注的键>，GET api/detail/up/…）。看到哪儿是统一的进度（detail.Marks：小电视、这台电脑、片库的
// 一起读，不改它们存的样子），首页的「剧集追更」「UP 主更新」也用它，几处的标记一样；资料页开着时每 MARKS_MS 用
// GET api/progress 只取进度，在电脑上、小电视上看着，标记就跟上了。头部和片库的资料页是同一个样子（infoHTML）。

const MARKS_MS = 10000;
const WALL_MS = 15000;
const EPS_WINDOW = 120;      // 集数多的剧先列出当前这集前后这么多集，「显示全部」再列全
const DETAIL_ID = /^[0-9A-Za-z:_-]{1,40}$/;
const SERIES_KINDS = [["all", "全部"], ["going", "在看"], ["fresh", "没开始"], ["done", "看完了"]];
const sw = { list: null, at: 0, busy: false, filter: lsGet("rootv.seriesFilter", "all") };
const dt = { kind: "", id: "", data: null, busy: false, run: 0, error: "", marksAt: 0, more: false, all: false, polls: 0 };
const listScroll = {};

// ---- 资料页的几个纯函数（tests/console_detail_test.mjs 截出这一段单独测）----
// 地址 → {kind: "series" | "up", id}；不是资料页时 null。path 不给就是现在的地址（"series/sr01" 这样）。
function detailRoute(path) {
  const parts = (path == null ? routeParts().join("/") : path).split("/").filter(Boolean);
  return (parts[0] === "series" || parts[0] === "up") && parts.length === 2 && DETAIL_ID.test(parts[1]) ? { kind: parts[0], id: parts[1] } : null;
}
// 一部剧的进度（detail.Marks.channel）→ 海报下面那行字。
function seriesLine(p) {
  return p.finished ? "看完了 · 共 " + p.total + " 集" : p.started ? "看到第 " + p.episode + " 集 · 共 " + p.total + " 集" : "共 " + p.total + " 集";
}
function seriesKind(p) { return p.finished ? "done" : p.started ? "going" : "fresh"; }
// 海报上的进度条：看完的集数加上正在看的那一集看了几成。
function seriesPct(p) {
  if (!p.total) return 0;
  const part = !p.finished && p.duration && p.position ? Math.min(1, p.position / p.duration) : 0;
  return Math.min(1, (p.watched + part) / p.total);
}
// 主按钮的字：没开始「播放第 1 集」，看到一半「继续看第 N 集」，看完了「重看第 1 集」。
function resumeLabel(p) { return p.finished ? "重看第 1 集" : p.started ? "继续看第 " + p.episode + " 集" : "播放第 1 集"; }
// 一集 / 一个视频的进度 → 那一行的小字。
function markText(m, duration) {
  if (m && m.finished) return "看过" + (m.device ? " · " + m.device : "");
  if (m && m.position) return "看到 " + clock(m.position) + (m.duration ? " / " + clock(m.duration) : "") + (m.device ? " · " + m.device : "");
  return duration ? clock(duration) : "";
}
// 集数多的剧只列当前这集前后的一段：[from, to)（从 0 数）。
function episodeWindow(total, current, size) {
  if (total <= size) return [0, total];
  const from = Math.max(0, Math.min(current - 1 - Math.floor(size / 6), total - size));
  return [from, from + size];
}
// GET api/progress 的回答合进资料页的数据：变了的才换，回答「有没有变」（变了才重画）。
function applyMarks(d, items) {
  let changed = false;
  const take = (x) => {
    if (!(x.key in items)) return;
    const m = items[x.key];
    if (JSON.stringify(m) !== JSON.stringify(x.mark)) { x.mark = m; changed = true; }
  };
  for (const e of d.episodes || []) take(e);
  for (const v of d.videos || []) take(v);
  const ch = d.id ? items["ch:" + d.id] : null;
  if (ch && JSON.stringify(ch) !== JSON.stringify(d.progress)) { d.progress = ch; changed = true; }
  return changed;
}
// ---- 资料页的纯函数到此 ----

async function loadSeriesWall(force) {
  if (sw.busy || isGuest() || (!force && sw.list && Date.now() - sw.at < WALL_MS)) return;
  sw.busy = true;
  let answer;
  try { answer = await call("GET", "api/detail/series"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  finally { sw.busy = false; }
  if (!answer.ok) return;
  sw.list = answer.items;
  sw.at = Date.now();
  if (route === "series" && !detailRoute()) renderSeriesGrid();
}
function seriesPoster(s) {
  const p = s.progress;
  const badge = s.on_tv.length ? '<span class="badge live">正在播</span>' : p.finished ? '<span class="badge">看完了</span>'
    : p.new ? '<span class="badge new">更新</span>' : p.started ? `<span class="badge new">第 ${p.episode} 集</span>` : "";
  const srcCls = s.site === "youtube" ? "yt" : "bili";
  const srcLbl = s.site === "youtube" ? "YouTube" : "B 站";
  return `<a class="card p" href="#/series/${esc(s.id)}" data-k="sr-${esc(s.id)}" aria-label="${esc(s.name)}，${esc(seriesLine(p))}">
    <span class="art">${art(s.name, "p", { title: s.name })}${imgTag(s.art)}${badge}<span class="srcbadge ${srcCls}">${srcLbl}</span>${p.started && !p.finished ? pbar(seriesPct(p)) : ""}</span>
    <span class="t">${esc(s.name)}</span><span class="s">${esc(seriesLine(p))}</span></a>`;
}
function libChannelShowCard(s, fromRoute) {
  const m = s.meta && s.meta.state === "matched" ? s.meta : null;
  const sub = [s.year, m && m.rating ? "★ " + m.rating : "", (s.seasons > 1 ? s.seasons + " 季 · " : "") + libHave(s.count)].filter(Boolean).join(" · ");
  const wait = s.pending ? '<span class="badge">待识别</span>' : "";
  return `<button class="card p${s.playable ? "" : " dead"}" data-chlibshow="${esc(s.id)}" data-chback="${esc(fromRoute || "series")}" data-k="cls-${esc(s.id)}" aria-label="${esc(s.title)}，${libHave(s.count)}"><span class="art">${art(s.title, "p", { title: s.title })}${imgTag(s.art)}${wait}<span class="srcbadge lib">片库</span></span>
    <span class="t">${esc(s.title)}</span><span class="s">${esc(sub)}</span></button>`;
}
function libChannelMovieCard(c, fromRoute) {
  const no = c.playable ? "" : '<span class="badge">放不了</span>';
  const m = c.meta && c.meta.state === "matched" ? c.meta : null;
  const sub = [c.year, m && m.rating ? "★ " + m.rating : "", c.source || ""].filter(Boolean).join(" · ") || (c.ext || "").toUpperCase();
  return `<button class="card p${c.playable ? "" : " dead"}" data-chlibitem="${esc(c.id)}" data-chback="${esc(fromRoute || "movies")}" data-k="clm-${esc(c.id)}" aria-label="${esc(c.title)}"><span class="art">${art(c.title, "p", { title: c.title })}${imgTag(c.art)}${no}<span class="srcbadge lib">片库</span></span>
    <span class="t">${esc(c.title)}</span><span class="s">${esc(sub)}</span></button>`;
}
const CH_WEB_LABELS = { movie: "电影", series: "剧集", anime: "动画", video: "视频" };
function webLibPlayItem(x) {
  return { id: "wl:" + x.id, title: x.title || x.url, subtitle: webSiteName(x.site || webSiteKey(x.url)),
           art: { url: x.thumb || "", ratio: "poster" }, play: { kind: "cast", url: x.url } };
}
function webLibCard(x) {
  const item = webLibPlayItem(x);
  const pid = reg(item);
  const siteLbl = webSiteName(x.site || webSiteKey(x.url)) || "网址";
  return `<button class="card p" data-play="${esc(pid)}" data-k="wl-${esc(x.id)}" aria-label="播放 ${esc(item.title)}"><span class="art">${art(item.title, "p", { title: item.title })}${imgTag(x.thumb)}<span class="srcbadge web">网址</span></span>
    <span class="t">${esc(item.title)}</span><span class="s">${esc(siteLbl)}</span></button>`;
}
let seriesSrcFilter = lsGet("rootv.seriesSrc", "all");
let seriesSig = "";
function renderSeriesGrid() {
  const grid = $("seriesGrid");
  if (!grid) return;
  const tracked = sw.list || [];
  const libShows = (lib.data && lib.data.shows ? lib.data.shows : []).filter((s) => !s.pending);
  const webShows = (webLib.items || []).filter((x) => x.channel === "series");
  const loadingAll = !sw.list && !lib.data;
  if (loadingAll) {
    if (!grid.childElementCount) grid.innerHTML = '<p class="hint" style="grid-column:1/-1">正在读取…</p>';
    return;
  }
  const sources = [
    ["all", "全部片源", tracked.length + libShows.length + webShows.length],
    ["library", "网盘片库", libShows.length],
    ["bilibili", "B 站", tracked.filter((s) => s.site !== "youtube").length],
    ["youtube", "YouTube", tracked.filter((s) => s.site === "youtube").length],
    ["web", "网址片源", webShows.length],
  ].filter(([id, , n]) => id === "all" || n > 0);
  if (!sources.some(([id]) => id === seriesSrcFilter)) seriesSrcFilter = "all";

  const showTracked = seriesSrcFilter === "all" || seriesSrcFilter === "bilibili" || seriesSrcFilter === "youtube";
  const trackedSlice = showTracked ? tracked.filter((s) => seriesSrcFilter === "all" || (seriesSrcFilter === "youtube" ? s.site === "youtube" : s.site !== "youtube")) : [];
  const kinds = SERIES_KINDS.filter(([k]) => k === "all" || trackedSlice.some((s) => seriesKind(s.progress) === k));
  if (!kinds.some(([k]) => k === sw.filter)) sw.filter = "all";
  const filteredTracked = trackedSlice.filter((s) => sw.filter === "all" || seriesKind(s.progress) === sw.filter);
  const shownLib = (seriesSrcFilter === "all" || seriesSrcFilter === "library") ? libShows : [];
  const shownWeb = (seriesSrcFilter === "all" || seriesSrcFilter === "web") ? webShows : [];

  const sig = JSON.stringify([tracked.length, libShows.length, webShows.length, seriesSrcFilter, sw.filter,
                            trackedSlice.map((s) => [s.id, s.progress]), libShows.map((s) => [s.id, s.count, s.art]), webShows.map((w) => w.id)]);
  if (sig === seriesSig && grid.childElementCount) return;
  seriesSig = sig;
  const fk = focusKey();
  const totalAll = tracked.length + libShows.length + webShows.length;
  $("seriesCount").textContent = totalAll ? `共 ${totalAll} 部（片库 ${libShows.length} · 追剧 ${tracked.length}${webShows.length ? " · 网址 " + webShows.length : ""}）` : "";
  if ($("seriesSourceChips")) {
    $("seriesSourceChips").hidden = sources.length < 2;
    syncChipButtons($("seriesSourceChips"), sources.map(([id, t, n]) => ({ id, label: t, count: n })), seriesSrcFilter, (x) => {
      const b = el("button", "", x.label);
      b.type = "button";
      b.dataset.srsrc = x.id;
      b.setAttribute("aria-pressed", String(x.id === seriesSrcFilter));
      b.appendChild(el("em", "", String(x.count)));
      return b;
    });
  }
  $("seriesChips").hidden = !trackedSlice.length || seriesSrcFilter === "library" || seriesSrcFilter === "web";
  syncChipButtons(
    $("seriesChips"),
    kinds.map(([k, t]) => ({ id: k, label: t, count: k === "all" ? trackedSlice.length : trackedSlice.filter((s) => seriesKind(s.progress) === k).length })),
    sw.filter,
    (x) => {
      const b = el("button", "", x.label);
      b.type = "button";
      b.dataset.srk = x.id;
      b.dataset.k = "srk-" + x.id;
      b.setAttribute("aria-pressed", String(x.id === sw.filter));
      b.appendChild(el("em", "", String(x.count)));
      return b;
    },
  );

  const tsOf = (x) => Number(x && (x.updated || x.added || x.at || (x.progress && x.progress.at) || 0)) || 0;
  const byNewest = (a, b) => tsOf(b) - tsOf(a);
  const shownLibSorted = shownLib.slice().sort(byNewest);
  const filteredTrackedSorted = filteredTracked.slice().sort(byNewest);
  const shownWebSorted = shownWeb.slice().sort(byNewest);
  const cards = [
    ...shownLibSorted.map((s) => libChannelShowCard(s, "series")),
    ...filteredTrackedSorted.map(seriesPoster),
    ...shownWebSorted.map(webLibCard),
  ];
  grid.innerHTML = !cards.length
    ? `<div class="empty" style="grid-column:1/-1"><div class="eic">${ic("series", 40)}</div><b>还没有剧集</b><p>网盘/本地片库里的剧集、B 站番剧、YouTube 播放列表与私人网址剧集都会汇聚在这里。</p><a class="btn pri sm" href="#/lib/local">去片库同步目录</a></div>`
    : cards.join("");
  restoreFocus(fk);
}
if ($("seriesSourceChips")) $("seriesSourceChips").addEventListener("click", (event) => {
  const t = event.target.closest("[data-srsrc]");
  if (!t) return;
  seriesSrcFilter = t.dataset.srsrc;
  lsSet("rootv.seriesSrc", seriesSrcFilter);
  renderSeriesGrid();
});
$("seriesChips").addEventListener("click", (event) => {
  const t = event.target.closest("[data-srk]");
  if (!t) return;
  sw.filter = t.dataset.srk;
  lsSet("rootv.seriesFilter", sw.filter);
  renderSeriesGrid();
});

// ---- 电影 & 动画频道 ----
const chState = { mSrc: "all", mQ: "", mSort: "added", aSrc: "all", aQ: "" };
function isLibAnime(x) {
  if (!x) return false;
  if (x.category === "anime") return true;
  const m = libMetaOf(x);
  if (m && (m.genres || []).some((g) => /动画|Anime/i.test(g))) return true;
  return /动画|番剧|动漫|anime|ova/i.test((x.folder || "") + " " + (x.title || "") + " " + (x.guess || ""));
}
let movieComposing = false, animeComposing = false, libComposing = false, libScanPollTimer = 0;
function movieResultsHTML() {
  const libMovies = (lib.data && lib.data.movies) || [];
  const webMovies = (webLib.items || []).filter((x) => x.channel === "movie");
  const hit = (t) => libQueryHit(t, chState.mQ);
  const shownLib = (chState.mSrc === "all" || chState.mSrc === "library")
    ? libSort(libMovies.filter((c) => hit(c.title) || hit(c.guess) || hit(c.file)), chState.mSort) : [];
  const shownWeb = (chState.mSrc === "all" || chState.mSrc === "web")
    ? webMovies.filter((w) => hit(w.title) || hit(w.site)) : [];
  const q = chState.mQ.trim();
  const countEl = $("movieCount");
  if (countEl) countEl.textContent = `显示 ${shownLib.length + shownWeb.length} 部`;
  if (!lib.data && !webLib.at) return '<p class="hint">正在读取片库…</p>';
  if (!shownLib.length && !shownWeb.length) {
    return `<div class="empty"><div class="eic">${ic("series", 40)}</div><b>${q ? "没有找到匹配的电影" : "还没有电影"}</b><p>在「私人片库」勾选网盘电影目录，或粘贴电影网址 / 直链加入片库。</p><a class="btn pri sm" href="#/lib/local">去片库管理</a></div>`;
  }
  return `<div class="pgrid">${shownLib.map((c) => libChannelMovieCard(c, "movies")).join("")}${shownWeb.map(webLibCard).join("")}</div>`;
}
function renderMoviesResults() {
  const r = $("movieResults");
  if (r) setKeepImgs(r, movieResultsHTML());
}
function renderMovies() {
  const box = $("moviesBox");
  if (!box || route !== "movies") return;
  const libMovies = (lib.data && lib.data.movies) || [];
  const webMovies = (webLib.items || []).filter((x) => x.channel === "movie");
  const sources = [
    ["all", "全部片源", libMovies.length + webMovies.length],
    ["library", "网盘片库", libMovies.length],
    ["web", "网址片源", webMovies.length],
  ].filter(([id, , n]) => id === "all" || n > 0);
  if (!sources.some(([id]) => id === chState.mSrc)) chState.mSrc = "all";
  if (document.activeElement && document.activeElement.id === "movieQ" && $("movieResults")) {
    renderMoviesResults();
    return;
  }
  const fk = focusKey();
  const hit = (t) => libQueryHit(t, chState.mQ);
  const shownCount = ((chState.mSrc === "all" || chState.mSrc === "library")
    ? libMovies.filter((c) => hit(c.title) || hit(c.guess) || hit(c.file)).length : 0)
    + ((chState.mSrc === "all" || chState.mSrc === "web")
    ? webMovies.filter((w) => hit(w.title) || hit(w.site)).length : 0);
  let o = `<header class="ph"><h1 class="lt">电影</h1><p class="hint">网盘/本地电影与私人网址电影（共 ${libMovies.length + webMovies.length} 部）</p><span class="sp"></span>
    <a class="ghost sm" href="#/lib/douban">豆瓣榜单</a><a class="ghost sm" href="#/lib/web">加网址片源</a><a class="ghost sm" href="#/lib/local">管理片源</a></header>`;
  if (sources.length > 1) o += `<nav class="chips" style="margin:0 0 14px" aria-label="电影片源">${sources.map(([id, t, n]) => `<button type="button" data-msrc="${id}" aria-pressed="${id === chState.mSrc}">${t} <em>${n}</em></button>`).join("")}</nav>`;
  o += `<div class="chbar"><input type="search" id="movieQ" placeholder="搜电影片名" value="${esc(chState.mQ)}" aria-label="搜电影片名">
    <select class="field lsel" id="movieSort" aria-label="排序">${LIB_SORTS.map(([v, t]) => `<option value="${esc(v)}"${v === chState.mSort ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>
    <small id="movieCount">显示 ${shownCount} 部</small></div>`;
  o += `<div id="movieResults">${movieResultsHTML()}</div>`;
  setKeepImgs(box, o);
  restoreFocus(fk);
}
function animeResultsHTML() {
  const libShows = (lib.data && lib.data.shows || []).filter((s) => !s.pending && isLibAnime(s));
  const libMovies = (lib.data && lib.data.movies || []).filter(isLibAnime);
  const isSeriesAnime = (s) => {
    if (!s) return false;
    if (s.category === "anime") return true;
    if (s.category === "drama" || s.category === "movie") return false;
    return /番|动漫|动画|动画片|葫芦|ova/i.test(s.name || "");
  };
  const biliAnime = (sw.list || []).filter(isSeriesAnime);
  const webAnime = (webLib.items || []).filter((x) => x.channel === "anime");
  const hit = (t) => libQueryHit(t, chState.aQ);
  const sLibShows = (chState.aSrc === "all" || chState.aSrc === "library") ? libShows.filter((s) => hit(s.title) || hit(s.guess)) : [];
  const sLibMovies = (chState.aSrc === "all" || chState.aSrc === "library") ? libMovies.filter((c) => hit(c.title) || hit(c.guess) || hit(c.file)) : [];
  const sBili = (chState.aSrc === "all" || chState.aSrc === "bilibili") ? biliAnime.filter((s) => hit(s.name)) : [];
  const sWeb = (chState.aSrc === "all" || chState.aSrc === "web") ? webAnime.filter((w) => hit(w.title) || hit(w.site)) : [];
  const countEl = $("animeCount");
  if (countEl) countEl.textContent = `显示 ${sLibShows.length + sLibMovies.length + sBili.length + sWeb.length} 部`;
  const q = chState.aQ.trim();
  if (!lib.data && !sw.list) return '<p class="hint">正在读取…</p>';
  if (!sLibShows.length && !sLibMovies.length && !sBili.length && !sWeb.length) {
    return `<div class="empty"><div class="eic">${ic("star", 40)}</div><b>${q ? "没有找到匹配的动画" : "还没有动画内容"}</b><p>片库里的动画剧集/动画电影、B 站追番以及私人网址动画都会出现在这里。</p><a class="btn pri sm" href="#/search">去搜索 B 站番剧</a></div>`;
  }
  const tsOf = (x) => Number(x && (x.updated || x.added || x.at || (x.progress && x.progress.at) || 0)) || 0;
  const byNewest = (a, b) => tsOf(b) - tsOf(a);
  return `<div class="pgrid">${sLibShows.slice().sort(byNewest).map((s) => libChannelShowCard(s, "anime")).join("")}${sLibMovies.slice().sort(byNewest).map((c) => libChannelMovieCard(c, "anime")).join("")}${sBili.slice().sort(byNewest).map(seriesPoster).join("")}${sWeb.slice().sort(byNewest).map(webLibCard).join("")}</div>`;
}
function renderAnimeResults() {
  const r = $("animeResults");
  if (r) setKeepImgs(r, animeResultsHTML());
}
function renderAnime() {
  const box = $("animeBox");
  if (!box || route !== "anime") return;
  const libShows = (lib.data && lib.data.shows || []).filter((s) => !s.pending && isLibAnime(s));
  const libMovies = (lib.data && lib.data.movies || []).filter(isLibAnime);
  const isSeriesAnime = (s) => {
    if (!s) return false;
    if (s.category === "anime") return true;
    if (s.category === "drama" || s.category === "movie") return false;
    return /番|动漫|动画|动画片|葫芦|ova/i.test(s.name || "");
  };
  const biliAnime = (sw.list || []).filter(isSeriesAnime);
  const webAnime = (webLib.items || []).filter((x) => x.channel === "anime");
  const libTotal = libShows.length + libMovies.length;
  const sources = [
    ["all", "全部片源", libTotal + biliAnime.length + webAnime.length],
    ["library", "网盘片库", libTotal],
    ["bilibili", "B 站番剧", biliAnime.length],
    ["web", "网址片源", webAnime.length],
  ].filter(([id, , n]) => id === "all" || n > 0);
  if (!sources.some(([id]) => id === chState.aSrc)) chState.aSrc = "all";
  if (document.activeElement && document.activeElement.id === "animeQ" && $("animeResults")) {
    renderAnimeResults();
    return;
  }
  const fk = focusKey();
  const hit = (t) => libQueryHit(t, chState.aQ);
  const shownCount = ((chState.aSrc === "all" || chState.aSrc === "library")
    ? libShows.filter((s) => hit(s.title) || hit(s.guess)).length + libMovies.filter((c) => hit(c.title) || hit(c.guess) || hit(c.file)).length : 0)
    + ((chState.aSrc === "all" || chState.aSrc === "bilibili") ? biliAnime.filter((s) => hit(s.name)).length : 0)
    + ((chState.aSrc === "all" || chState.aSrc === "web") ? webAnime.filter((w) => hit(w.title) || hit(w.site)).length : 0);
  let o = `<header class="ph"><h1 class="lt">动画</h1><p class="hint">片库动漫 / 剧场版与 B 站番剧（共 ${libTotal + biliAnime.length + webAnime.length} 部）</p><span class="sp"></span>
    <a class="ghost sm" href="#/lib/web">加网址片源</a><a class="ghost sm" href="#/lib/local">管理片源</a></header>`;
  if (sources.length > 1) o += `<nav class="chips" style="margin:0 0 14px" aria-label="动画片源">${sources.map(([id, t, n]) => `<button type="button" data-asrc="${id}" aria-pressed="${id === chState.aSrc}">${t} <em>${n}</em></button>`).join("")}</nav>`;
  o += `<div class="chbar"><input type="search" id="animeQ" placeholder="搜动画 / 番剧名" value="${esc(chState.aQ)}" aria-label="搜动画名"><small id="animeCount">显示 ${shownCount} 部</small></div>`;
  o += `<div id="animeResults">${animeResultsHTML()}</div>`;
  setKeepImgs(box, o);
  restoreFocus(fk);
}
$("moviesBox").addEventListener("click", (e) => {
  const b = e.target.closest("[data-msrc]");
  if (b) { chState.mSrc = b.dataset.msrc; renderMovies(); }
});
$("moviesBox").addEventListener("compositionstart", (e) => { if (e.target.id === "movieQ") movieComposing = true; });
$("moviesBox").addEventListener("compositionend", (e) => {
  if (e.target.id === "movieQ") { movieComposing = false; chState.mQ = e.target.value; renderMoviesResults(); }
});
$("moviesBox").addEventListener("input", (e) => {
  if (e.target.id !== "movieQ") return;
  chState.mQ = e.target.value;
  if (e.isComposing || movieComposing) return;
  if ($("movieResults")) renderMoviesResults(); else renderMovies();
});
$("moviesBox").addEventListener("change", (e) => { if (e.target.id === "movieSort") { chState.mSort = e.target.value; renderMovies(); } });
$("animeBox").addEventListener("click", (e) => {
  const b = e.target.closest("[data-asrc]");
  if (b) { chState.aSrc = b.dataset.asrc; renderAnime(); }
});
$("animeBox").addEventListener("compositionstart", (e) => { if (e.target.id === "animeQ") animeComposing = true; });
$("animeBox").addEventListener("compositionend", (e) => {
  if (e.target.id === "animeQ") { animeComposing = false; chState.aQ = e.target.value; renderAnimeResults(); }
});
$("animeBox").addEventListener("input", (e) => {
  if (e.target.id !== "animeQ") return;
  chState.aQ = e.target.value;
  if (e.isComposing || animeComposing) return;
  if ($("animeResults")) renderAnimeResults(); else renderAnime();
});

// ---- 资料页：打开、取数据、画 ----

function showDetailRoute(name, back) {
  const r = detailRoute();
  const on = !!(r && r.kind === name);
  $(name === "series" ? "seriesMain" : "upMain").hidden = on;
  $(name === "series" ? "seriesDetail" : "upDetail").hidden = !on;
  if (!on) {
    dt.kind = "";
    if (back) {
      // 从资料页回来：回到点进去以前滚到的地方，焦点回到那张海报（或那个 UP 主）上。
      if (name === "series") renderSeriesGrid();
      $("main").scrollTop = listScroll[name] || 0;
      const card = qs(`#${name === "series" ? "seriesGrid" : "upMain"} [data-k="${name === "series" ? "sr-" : "fw-"}${CSS.escape(back.id)}"]`);
      if (card) card.focus({ preventScroll: true });
    }
    return;
  }
  if (dt.kind !== r.kind || dt.id !== r.id) {
    Object.assign(dt, { kind: r.kind, id: r.id, data: null, error: "", more: false, all: false, polls: 0, marksAt: 0 });
    renderDetail();
  }
  loadDetail(true);
}
async function loadDetail(force) {
  const r = detailRoute();
  if (!r || (dt.busy && !force)) return;
  const run = ++dt.run;
  dt.busy = true;
  let answer;
  try { answer = await call("GET", "api/detail/" + r.kind + "/" + r.id); }
  catch (error) {
    if (run === dt.run) dt.busy = false;
    if (error instanceof SignedOut) signedOut();
    else if (run === dt.run) { dt.error = "网络不通"; renderDetail(); }
    return;
  }
  if (run !== dt.run) return;
  dt.busy = false;
  if (dt.kind !== r.kind || dt.id !== r.id) return;
  if (answer.ok) { dt.data = answer; dt.error = ""; dt.marksAt = Date.now(); }
  else { dt.data = null; dt.error = answer.error || "没取到"; }
  renderDetail();
  // 只关注、没放到小电视的 UP 主：投稿在后台取（follows.videos），取到以前每 2 秒再问一次，最多一分钟。
  if (answer.ok && answer.loading && dt.polls++ < 30) setTimeout(() => { if (dt.run === run && detailRoute()) loadDetail(true); }, 2000);
}
// 开着资料页时（render() 每次都叫）：隔 MARKS_MS 只取一次进度（GET api/progress），变了才重画。
function refreshMarks() {
  const d = dt.data;
  if (!d || dt.busy || Date.now() - dt.marksAt < MARKS_MS) return;
  dt.marksAt = Date.now();
  const keys = [];
  if (d.id) keys.push("ch:" + d.id);
  if (dt.kind === "series") { const [a, b] = shownEpisodes(d); keys.push(...d.episodes.slice(a, b).map((e) => e.key)); }
  else keys.push(...(d.videos || []).map((x) => x.key));
  if (!keys.length) return;
  call("GET", "api/progress?keys=" + encodeURIComponent(keys.slice(0, 300).join(","))).then((answer) => {
    if (answer.ok && dt.data === d && applyMarks(d, answer.items)) renderDetail();
  }).catch(() => {});
}
function shownEpisodes(d) { return dt.all ? [0, d.episodes.length] : episodeWindow(d.episodes.length, d.progress.episode || 1, EPS_WINDOW); }
function backHTML(kind) {
  return `<div class="lshow"><a class="ghost sm" href="#/${kind}" data-k="dback">${ic("back", 16)}${kind === "series" ? "剧集与番剧" : "UP 主"}</a></div>`;
}
function renderDetail() {
  if (!dt.kind) return;
  const box = $(dt.kind === "series" ? "seriesDetail" : "upDetail");
  if (!dt.data) {
    box.innerHTML = backHTML(dt.kind) + (dt.error
      ? `<div class="empty sm"><div class="eic">${ic(dt.kind === "series" ? "series" : "up", 36)}</div><b>${esc(dt.error)}</b><p>可能已经删掉了。</p><a class="btn sm" href="#/${dt.kind}">回到列表</a></div>`
      : '<p class="hint">正在读取…</p>');
    return;
  }
  const fk = focusKey();
  box.innerHTML = backHTML(dt.kind) + (dt.kind === "series" ? seriesDetailHTML(dt.data) : upDetailHTML(dt.data));
  // 简介没被折起来（三行放得下）就不要「展开」。
  const plotP = qs(".lplot", box), plotB = qs("[data-dmore]", box);
  if (plotP && plotB && !dt.more && plotP.scrollHeight <= plotP.clientHeight + 1) plotB.hidden = true;
  document.title = dt.data.name + " · " + BRAND_ZH;
  restoreFocus(fk);
}
function targetHint() {
  const to = currentTarget();
  return to === PC ? "在这台电脑上看：不动小电视的进度" : to ? "播放到「" + targetName(to) + "」：小电视从这一集接着播" : "";
}
function seriesDetailHTML(d) {
  const p = d.progress, n = p.episode || 1, ep = d.episodes[n - 1];
  const item = (k, m) => reg({ id: "sd" + k + ":" + d.id, title: d.name + " 第 " + m + " 集", subtitle: d.name,
                               art: { url: (d.episodes[m - 1] && d.episodes[m - 1].art) || d.art, ratio: "wide" },
                               play: { kind: "episode", channel: d.id, episode: m } });
  const resume = p.started && !p.finished && p.position ? "从 " + clock(p.position) : "";
  let acts = splitHTML(item("", n), resumeLabel(p), resume);
  if (p.started && !p.finished && n > 1) acts += `<button class="btn" data-play="${esc(item("1", 1))}" data-k="sd-first">从第 1 集看</button>`;
  acts += `<button class="ghost red" data-ddrop="series" data-k="sd-drop">删除这部剧</button>`;
  const facts = [esc(siteTag(d.site)), "共 " + d.total + " 集", p.watched ? "看过 " + p.watched + " 集" : "",
                 d.on_tv.length ? `<b class="lrate">「${esc(d.on_tv.join("」「"))}」正在播</b>` : ""].filter(Boolean);
  const where = p.device ? "最后在「" + p.device + "」" : "";
  const progress = p.finished ? { pct: 1, text: "看完了" + (where ? " · " + where + "看的" : "") }
    : p.started ? { pct: seriesPct(p), text: where + "看到第 " + n + " 集" + (p.position ? " " + clock(p.position) : "") + " · 看过 " + p.watched + " / " + p.total + " 集" } : null;
  const head = infoHTML({ title: d.name, art: d.art, facts, plot: d.desc, more: dt.more, moreKey: "dmore", progress,
                          state: targetHint(), acts });
  const [a, b] = shownEpisodes(d);
  const rows = d.episodes.slice(a, b).map((e) => episodeRowHTML(d, e, e.n === n && p.started && !p.finished)).join("");
  const more = b - a < d.episodes.length ? `<div class="bsmore"><button class="ghost" data-dall="1" data-k="sd-all">显示全部 ${d.episodes.length} 集</button></div>` : "";
  return head + `<div class="h2 leps"><h2>选集</h2><small>共 ${d.total} 集${p.watched ? " · 看过 " + p.watched + " 集" : ""}${ep && p.started && !p.finished ? " · 接着看第 " + n + " 集" : ""}</small></div>
    <div class="hlist dlist">${a > 0 ? `<p class="hint">前面还有 ${a} 集</p>` : ""}${rows}</div>${more}`;
}
function episodeRowHTML(d, e, cur) {
  const m = e.mark;
  const id = reg({ id: "se:" + d.id + ":" + e.n, title: d.name + " 第 " + e.n + " 集", subtitle: d.name,
                   art: { url: e.art || d.art, ratio: "wide" }, play: { kind: "episode", channel: d.id, episode: e.n } });
  const text = markText(m, e.duration);
  const pct = m && !m.finished && m.duration ? m.position / m.duration : 0;
  return `<button class="hrow${m && m.finished ? " seen" : ""}${cur ? " cur" : ""}" data-play="${esc(id)}" data-k="se-${e.n}" aria-label="第 ${e.n} 集 ${esc(e.title)}${text ? "，" + esc(text) : ""}"${cur ? ' aria-current="true"' : ""}>
    <span class="art">${art(d.name, "w")}${imgTag(e.art)}${m && m.finished ? '<span class="badge r b">看过</span>' : ""}${pbar(pct)}</span>
    <span class="htx"><b><span class="hn">${e.n}</span>${esc(e.title || "第 " + e.n + " 集")}</b><small>${cur ? '<span class="dnow">接着看</span>' : ""}${esc(text)}</small></span></button>`;
}
function upVideoCard(x) {
  const id = reg(x), m = x.mark;
  const pct = m && !m.finished && m.duration ? m.position / m.duration : 0;
  return `<button class="card${m && m.finished ? " seen" : ""}" data-play="${esc(id)}" data-k="uv-${esc(x.key)}" aria-label="播放 ${esc(x.title)}${m ? "，" + esc(markText(m)) : ""}"><span class="art">${itemArt(x, "w")}${x.duration ? `<span class="badge r b num">${clock(x.duration)}</span>` : ""}${m && m.finished ? '<span class="badge">看过</span>' : m && m.position ? '<span class="badge new">看到一半</span>' : ""}${pbar(pct)}</span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc([x.pubdate ? ago(x.pubdate) : "", m && !m.finished && m.position ? markText(m) : ""].filter(Boolean).join(" · "))}</span></button>`;
}
function upDetailHTML(d) {
  const p = d.progress || {}, videos = d.videos || [];
  const facts = [esc(siteTag(d.site)), d.count ? "共 " + d.count + " 个视频" : "",
                 d.id ? "小电视上的 UP 主台" : "", d.followed ? "关注中" : d.key && d.can_follow_tv ? "已取关" : "",
                 d.on_tv.length ? `<b class="lrate">「${esc(d.on_tv.join("」「"))}」正在播</b>` : ""].filter(Boolean);
  let acts = "";
  if (d.id) {
    acts += splitHTML(reg({ id: "ud:" + d.id, title: d.name, subtitle: "UP 主", art: { url: d.face, ratio: "wide" },
                            play: { kind: "channel", channel: d.id, title: d.name } }), "播放没看过的");
    acts += `<button class="ghost red" data-dsub="0" data-k="ud-sub">取消订阅</button>`;
  } else if (d.can_follow_tv) {
    acts += `<button class="btn pri" data-dsub="1" data-k="ud-sub" title="订阅：放到小电视的 UP 主台（最多 12 个）">${ic("plus", 17)}订阅 · 放到小电视</button>`;
  }
  const watched = videos.filter((x) => x.mark && x.mark.finished).length;
  const progress = videos.length ? { pct: watched / videos.length, text: "最近 " + videos.length + " 个里看过 " + watched + " 个" } : null;
  const state = d.id ? "订阅了就是小电视上的一个台：从最新的没看过的视频播起（只轮播最新的 20 个）" : d.can_follow_tv ? "只是关注，还没放到小电视上；点视频照样能看" : "";
  const head = infoHTML({ title: d.name, art: d.face, round: true, facts, plot: d.sign, more: dt.more, moreKey: "dmore", progress, state, acts });
  const grid = videos.length ? `<div class="wgrid">${videos.map(upVideoCard).join("")}</div>`
    : `<p class="hint">${d.loading ? "正在取最新的投稿…" : esc(d.error_note || "还没有投稿")}</p>`;
  return head + `<div class="h2 leps"><h2>最近的投稿</h2><small>${videos.length ? "新的在前 · 点一下播放到「" + esc(targetName(currentTarget())) + "」" : ""}</small></div>${grid}`;
}
async function detailAct(t) {
  const d = dt.data;
  if (!d) return;
  if (t.dataset.dmore) { dt.more = !dt.more; renderDetail(); return; }
  if (t.dataset.dall) { dt.all = true; renderDetail(); return; }
  if (t.dataset.ddrop) {
    if (!confirm("删除「" + d.name + "」这个台？看到哪一集也会忘掉。")) return;
    const answer = await call("DELETE", "api/series/" + d.id);
    if (!answer.ok) { toast(answer.error || "没删成", true); return; }
    toast("删掉了「" + d.name + "」");
    refresh(); loadHome(true); loadSeriesWall(true);
    location.hash = "#/series";
    return;
  }
  if (t.dataset.dsub === "1") {
    const answer = await call("POST", "api/follows/tv", { key: d.key, on: true });
    if (!answer.ok) { toast(answer.error || "没订阅上", true); return; }
    toast("「" + d.name + "」放到小电视上了");
    refresh(); loadHome(true); loadDetail(true); if (fw) loadFollows();
    return;
  }
  if (t.dataset.dsub === "0") {
    if (!confirm("取消订阅「" + d.name + "」？小电视上的这个台会拿下来，看到哪里会忘掉；以后可以再订阅。")) return;
    const answer = await call("DELETE", "api/creators/" + d.id);
    if (!answer.ok) { toast(answer.error || "没取消成", true); return; }
    toast("取消订阅了「" + d.name + "」");
    refresh(); loadHome(true); if (fw) loadFollows();
    // 还在「我的关注」里：留在这一页（按关注的键），只是不在小电视上了；不然回到列表。
    if (d.key && d.followed) { history.replaceState(null, "", "#/up/" + d.key); lastHash = location.hash; showRoute(); } else location.hash = "#/up";
  }
}
for (const id of ["seriesDetail", "upDetail"]) {
  $(id).addEventListener("click", (event) => {
    const t = event.target.closest("button");
    if (t && (t.dataset.dmore || t.dataset.dall || t.dataset.ddrop || t.dataset.dsub)) busy(t, () => detailAct(t));
  });
}
function renderUpLatest() {
  const box = $("upLatest");
  const list = (homeData && homeData.creator_updates) || [];
  setKeepImgs(box, list.length ? shelf("最新视频", "还没看的，新的在前", list.map((x) => cardVideo(x)).join("")) : "");
}

$("addCreator").onclick = () => busy($("addCreator"), async () => {
  toast("正在添加…");
  const answer = await call("POST", "api/creators", { url: $("creatorLink").value });
  if (answer.ok) { $("creatorLink").value = ""; toast("已添加「" + answer.creator.name + "」"); refresh(); loadHome(true); }
  else toast(answer.error, true);
});
$("addSeries").onclick = () => busy($("addSeries"), async () => {
  toast("正在取集数…");
  const answer = await call("POST", "api/series", { url: $("seriesLink").value, name: $("seriesName").value });
  if (answer.ok) {
    $("seriesLink").value = ""; $("seriesName").value = "";
    toast("已添加「" + answer.series.name + "」，共 " + answer.series.total + " 集"); refresh(); loadHome(true);
  } else toast(answer.error, true);
});

// ======================================================================= 搜索：B 站搜索（/api/bili/search，封面经 /api/bili/thumb）、
// YouTube 搜索（/api/yt/search，server/relay/ytsearch.py）+ 粘贴链接即播

// pgc：「视频」第一页顺带的正版影视、番剧（bilibili.py 的 pgc_top），放在视频前面。
const bs = { kind: "video", q: "", page: 0, pages: 0, items: [], pgc: [], run: 0, timer: 0, retried: false };
const BS_HELLO = "输入关键词，或粘贴视频链接直接播放";
const BS_WHAT = { video: "的视频", user: "的 UP 主（有投稿的）", bangumi: "的番剧", ft: "的影视剧" };
// 在哪儿搜（all / bili / yt / qq / youku / iqiyi / mgtv / pan），每个浏览器记住；各平台结果另放，切回来还在。
const SEARCH_SRCS = ["all", "bili", "yt", "qq", "youku", "iqiyi", "mgtv", "pan"];
const ALL_HELLO = "输入关键词，一次搜遍片库、优酷、腾讯、B 站、YouTube 和网盘，或粘贴链接直接播放";
const ALL_SEARCH_ORDER = ["lib", "youku", "qq", "iqiyi", "mgtv", "bili", "yt", "pan"];
const ALL_SEARCH_TITLES = {
  lib: "私人片库", youku: "优酷", qq: "腾讯视频", iqiyi: "爱奇艺", mgtv: "芒果 TV",
  bili: "B 站", yt: "YouTube", pan: "网盘 · 盘搜",
};
const _savedSearchSrc = lsGet("console.search.src", "all");
let searchSrc = SEARCH_SRCS.includes(_savedSearchSrc) ? _savedSearchSrc : "all";
const allS = { q: "", run: 0, groups: {} };
const SEARCH_HIST_KEY = "rootv.searchHist";
const SEARCH_HIST_MAX = 12;
let searchHistFocused = false;
function loadSearchHist() {
  try {
    const raw = JSON.parse(lsGet(SEARCH_HIST_KEY, "[]"));
    return Array.isArray(raw) ? raw.filter((s) => typeof s === "string" && s.trim()).slice(0, SEARCH_HIST_MAX) : [];
  } catch (_) { return []; }
}
function pushSearchHist(q) {
  const clean = String(q || "").trim().replace(/\s+/g, " ");
  if (!clean || LINKY.test(clean) || clean.length > 60) return;
  const list = [clean, ...loadSearchHist().filter((x) => x !== clean)].slice(0, SEARCH_HIST_MAX);
  lsSet(SEARCH_HIST_KEY, JSON.stringify(list));
  renderSearchHist();
}
function clearSearchHist() {
  lsSet(SEARCH_HIST_KEY, "[]");
  renderSearchHist();
}
function renderSearchHist() {
  const box = $("searchHist");
  if (!box) return;
  const q = $("bsQuery") ? $("bsQuery").value.trim() : "";
  const list = loadSearchHist();
  const show = list.length > 0 && (!q || searchHistFocused);
  box.hidden = !show;
  if (!show) { box.replaceChildren(); return; }
  box.innerHTML = `<span class="shist-lbl">最近</span>`
    + list.map((term) => `<button type="button" class="shist-chip" data-shist="${esc(term)}">${esc(term)}</button>`).join("")
    + `<button type="button" class="shist-chip clear" data-shist-clear="1">清空</button>`;
}
// ---- 聚合比源纯函数（tests/console_search_test.mjs 截出这一段单独测） ----
const COMPARE_PLAT_ORDER = ["lib", "youku", "qq", "iqiyi", "mgtv", "pan"];
const COMPARE_PLAT_LABELS = {
  lib: "片库已有",
  youku: "优酷",
  qq: "腾讯视频",
  iqiyi: "爱奇艺",
  mgtv: "芒果 TV",
  pan: "盘搜",
};
function normCompareTitle(title) {
  const orig = String(title || "").trim().toLowerCase();
  if (!orig) return "";
  let s = orig.replace(/[（(\[【][^）)\]】]*(?:(?:19|20)\d{2}|[248]k|1080[pi]?|720[pi]?|hdr|sdr|bd|hd|uhd|web-?dl|bluray|remux|hevc|x26[45]|全\d*集|完结|更新至|国语|粤语|中字|双语|字幕|未删减|导演剪辑|加长版|修复版|蓝光|高码|杜比|臻彩|season|s\d+)[^）)\]】]*[）)\]】]/gi, "");
  s = s.replace(/(?:\s*(?:第\s*[一二三四五六七八九十百\d]+\s*[季部期]|s\d{1,2}(?:e\d{1,3})?|season\s*\d+|(?:19|20)\d{2}|[248]k|1080[pi]?|720[pi]?|hdr|sdr|蓝光|高码|杜比|全集|完结|未删减版?|国语|中字))+$/gi, "");
  s = s.replace(/第\s*[一二三四五六七八九十百\d]+\s*季/gi, "");
  s = s.replace(/(?<![a-z])s0?\d{1,2}(?![a-z0-9])/gi, "");
  s = s.replace(/[\s\p{P}\p{S}]+/gu, "");
  return s || orig.replace(/[\s\p{P}\p{S}]+/gu, "");
}
function groupCrossPlatformMatches(groups) {
  if (!groups || typeof groups !== "object") return [];
  const buckets = new Map();
  for (const key of COMPARE_PLAT_ORDER) {
    const g = groups[key];
    if (!g || g.state !== "done" || !Array.isArray(g.items) || !g.items.length) continue;
    for (const item of g.items) {
      if (!item || typeof item !== "object" || !item.title) continue;
      const norm = normCompareTitle(item.title);
      if (!norm) continue;
      let bucket = buckets.get(norm);
      if (!bucket) {
        bucket = { key: norm, title: String(item.title).trim(), art: "", sources: [], seen: new Set() };
        buckets.set(norm, bucket);
      }
      if (bucket.seen.has(key)) continue;
      bucket.seen.add(key);
      if (!bucket.art && typeof item.art === "string" && item.art) bucket.art = item.art;
      if (key === "lib" && item.title) bucket.title = String(item.title).trim();
      bucket.sources.push({ key, label: COMPARE_PLAT_LABELS[key] || key, item });
    }
  }
  return [...buckets.values()]
    .filter((b) => b.sources.length >= 2)
    .sort((a, b) => {
      const diff = b.sources.length - a.sources.length;
      if (diff !== 0) return diff;
      const aLib = a.seen.has("lib") ? 1 : 0;
      const bLib = b.seen.has("lib") ? 1 : 0;
      if (bLib !== aLib) return bLib - aLib;
      return a.title.localeCompare(b.title);
    })
    .slice(0, 6)
    .map(({ key, title, art, sources }) => ({ key, title, art, sources }));
}
// ---- 聚合比源纯函数到此 ----
const YT_KINDS = ["video", "channel", "playlist"];
const yts = { kind: YT_KINDS.includes(lsGet("console.yt.kind", "")) ? lsGet("console.yt.kind", "") : "video",
              q: "", items: [], tries: 0, ticker: 0, error: null };
const _newCNState = () => ({
  tab: "tv", q: "", searched: false, waitingData: false, items: [], page: 0, more: false, busy: false, error: "",
  pageQ: "", pageItems: [], pageBusy: false,
  hist: { items: [], state: "", remote: false, message: "", busy: false, at: 0 },
  favs: { items: [], state: "", remote: false, message: "", busy: false, at: 0 },
});
const cn = {
  loaded: false,
  player: { active: false, site: "", title: "", url: "", pip: false, pinned: false, art: "", paused: false, position: 0, duration: 0, volume: 100, muted: false, rate: 1, fullscreen: false },
  sessions: {
    qq: { logged_in: false, updated_at: 0, cookie_count: 0 },
    youku: { logged_in: false, updated_at: 0, cookie_count: 0 },
    iqiyi: { logged_in: false, updated_at: 0, cookie_count: 0 },
    mgtv: { logged_in: false, updated_at: 0, cookie_count: 0 },
  },
  recent: [],
  likes: [],
  qq: _newCNState(),
  youku: _newCNState(),
  iqiyi: _newCNState(),
  mgtv: _newCNState(),
};
const ps = {
  cfg: { base_url: "https://www.pansou1.com", mode: "auto", default_url: "https://www.pansou1.com", can_edit: false, drive_ready: false },
  cfgLoaded: false, cfgOpen: false,
  categories: [], cat: 0, hot: [],
  squareItems: [], squarePage: 0, squareMore: false, squareSupported: true, squareMsg: "",
  q: "", platform: "", sort: "smart", hideDead: false, checkMap: {}, checking: false, filteredDead: 0,
  searchItems: [], searched: false,
  pageQ: "", pagePlat: "", pageItems: [], pageBusy: false,
  busy: false, error: "", timer: 0,
};
const YT_WAIT_MS = 30000;   // 服务器最多等节点 25 秒，这里多留几秒
const LINKY = /(https?:\/\/|bilibili\.com|b23\.tv|youtube\.com|youtu\.be|^BV[0-9A-Za-z]{10}$)/i;
function bsSay(text, kind) {
  $("bsState").textContent = text;
  $("bsState").className = "bsstate" + (kind ? " " + kind : "");
}
function bigNumber(n) {
  if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, "") + " 亿";
  if (n >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, "") + " 万";
  return String(n);
}
function day(at) {
  if (!at) return "";
  const d = new Date(at * 1000);
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
}
// 粘贴了链接：第一条结果是「播放这个链接」（投屏，或者投到电脑），也可以直接订阅、加为剧集。
function renderLinkHit() {
  const text = $("bsQuery").value.trim();
  const box = $("linkHit");
  if (!LINKY.test(text)) { box.hidden = true; box.replaceChildren(); return false; }
  const url = /^BV[0-9A-Za-z]{10}$/.test(text) ? "https://www.bilibili.com/video/" + text : text;
  box.hidden = false;
  const item = { kind: "cast", url, title: "粘贴的链接", subtitle: url };
  ITEMS["link"] = { title: "这个链接", subtitle: url, play: item };
  box.innerHTML = `<div class="linkhit"><span class="ico">${ic("link", 22)}</span><span class="tx"><b>播放这个链接</b><small>${esc(url)}</small></span>${splitHTML("link", "播放")}</div>`;
  if (!isGuest()) {
    const more = el("div", "inline");
    more.style.marginTop = "-8px";
    more.append(addButton("订阅这个 UP 主", "link", url, async () => {
      toast("正在添加…");
      const answer = await call("POST", "api/creators", { url });
      if (!answer.ok) { toast(answer.error, true); return; }
      toast("已订阅「" + answer.creator.name + "」"); refresh(); loadHome(true);
    }), addButton("加为剧集", "link", url, async () => {
      toast("正在取集数…");
      const answer = await call("POST", "api/series", { url, name: "" });
      if (!answer.ok) { toast(answer.error, true); return; }
      toast("已添加「" + answer.series.name + "」，共 " + answer.series.total + " 集"); refresh(); loadHome(true);
    }));
    box.appendChild(more);
  }
  bsSay("粘贴的是链接：点「播放」放这个视频；也可以订阅它的 UP 主，或者把多集视频加为剧集。");
  return true;
}
async function bsSearch(fresh) {
  if (renderLinkHit()) return;
  if (isGuest()) { bsSay("访客能搜直播台和节目，或粘贴视频链接播放。"); return; }
  if (fresh !== false) {
    const qHist = $("bsQuery").value.trim().replace(/\s+/g, " ");
    if (qHist && !LINKY.test(qHist)) pushSearchHist(qHist);
  }
  if (searchSrc === "all") return allSearch(fresh);
  if (searchSrc === "yt") return ytSearch(false);
  if (isCNSite(searchSrc)) return cnSearchPage(searchSrc);
  if (searchSrc === "pan") return panSearchPage(fresh);
  const q = $("bsQuery").value.trim().replace(/\s+/g, " ");
  if (!q) { bsSay(BS_HELLO); return; }
  if (q.length > 40) { bsSay("关键词太长了（最多 40 个字）", "bad"); return; }
  clearTimeout(bs.timer);
  const run = ++bs.run, kind = bs.kind, page = fresh ? 1 : bs.page + 1;
  if (fresh) bs.retried = false;
  bsSay(fresh ? "正在搜「" + q + "」…" : "正在取第 " + page + " 页…", "busy");
  $("bsMore").disabled = true;
  let answer;
  try {
    answer = await call("GET", "api/bili/search?" + new URLSearchParams({ q, kind, page }));
  } catch (error) {
    if (error instanceof SignedOut) { signedOut(); return; }
    if (run === bs.run) { bsSay("连不上小电视服务器", "bad"); $("bsMore").disabled = false; }
    return;
  }
  if (run !== bs.run) return;           // 已经有更新的搜索了
  $("bsMore").disabled = false;
  if (!answer.ok) {
    if (answer.retry && !bs.retried) {  // 搜得太快：等一下再试一次
      bs.retried = true;
      bs.timer = setTimeout(() => bsSearch(fresh), answer.retry * 1000 + 200);
      return;
    }
    bsSay(answer.error, "bad");
    return;
  }
  bs.q = q; bs.page = answer.page; bs.pages = answer.pages;
  bs.items = fresh ? answer.items : bs.items.concat(answer.items.filter((x) => !bs.items.some((y) => y.id === x.id)));
  if (fresh) bs.pgc = answer.pgc || [];
  if (!bs.items.length && !bs.pgc.length) bsSay("没有搜到「" + q + "」" + BS_WHAT[kind]);
  else bsSay(answer.total ? bigNumber(answer.total) + " 个结果" : "");
  renderSearch();
}
$("bsQuery").addEventListener("input", () => {
  clearTimeout(bs.timer);
  renderSearchHist();
  if (renderLinkHit()) return;
  const q = $("bsQuery").value.trim();
  // 停手 0.9 秒再搜，不逐字去问 B 站；YouTube 每次都要跑一次 yt-dlp，停手 1.5 秒。
  if (searchSrc === "all") { if (q.length >= 2 && q !== allS.q && !isGuest()) bs.timer = setTimeout(() => bsSearch(true), 700); }
  else if (searchSrc === "yt") { if (q.length >= 2 && q !== yts.q && !isGuest() && ytReady()) bs.timer = setTimeout(() => bsSearch(true), 1500); }
  else if (isCNSite(searchSrc)) { if (q.length >= 2 && q !== cn[searchSrc].pageQ && !isGuest()) bs.timer = setTimeout(() => bsSearch(true), 800); }
  else if (searchSrc === "pan") { if (q.length >= 2 && q !== ps.pageQ && !isGuest()) bs.timer = setTimeout(() => bsSearch(true), 800); }
  else if (q.length >= 2 && q !== bs.q && !isGuest()) bs.timer = setTimeout(() => bsSearch(true), 900);
});
$("bsQuery").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); aggEnter(); return; }
  // 下箭头：从输入框到第一条结果（再往下用方向键在结果里走）。
  if (event.key === "ArrowDown") {
    const first = qs("#aggHits button") || qs("#bsHits button, #bsHits a");
    if (first) { event.preventDefault(); first.focus(); }
  }
});
$("bsQuery").addEventListener("focus", () => { searchHistFocused = true; renderSearchHist(); });
$("bsQuery").addEventListener("blur", () => { searchHistFocused = false; setTimeout(renderSearchHist, 120); });
if ($("searchHist")) {
  $("searchHist").addEventListener("mousedown", (event) => {
    if (event.target.closest("button")) event.preventDefault();
  });
  $("searchHist").addEventListener("click", (event) => {
    const clr = event.target.closest("[data-shist-clear]");
    if (clr) { clearSearchHist(); return; }
    const chip = event.target.closest("[data-shist]");
    if (!chip) return;
    $("bsQuery").value = chip.dataset.shist || "";
    searchHistFocused = false;
    renderSearchHist();
    bsSearch(true);
  });
}
$("bsMore").onclick = () => bsSearch(false);
function bsKind(kind) {
  if (bs.kind === kind) return;
  bs.kind = kind;
  for (const x of qsa("#bsKinds button")) x.setAttribute("aria-pressed", String(x.dataset.kind === kind));
  bs.items = []; bs.pgc = []; bs.page = 0; bs.q = "";
  renderSearch();
  if ($("bsQuery").value.trim()) bsSearch(true);
  else bsSay(BS_HELLO);
}
for (const b of qsa("#bsKinds button")) b.onclick = () => bsKind(b.dataset.kind);

// ---------- 聚合搜索：自己家里的直播台、节目单、片库、订阅的剧集和 UP 主（/api/search/local，localsearch.py）----------
// 在 B 站 / YouTube 的结果上面，边打字边出（停手 AGG_WAIT_MS 就问，全在中转的内存里比，不上网）；段的顺序中转排好了
// （最像的那段在前）。回车 = 第一条（播放直播台、打开片子）；没有自己的结果时回车照旧去 B 站 / YouTube 搜。
// 访客只有直播台和节目单（中转按身份给）。
const agg = { q: "", run: 0, timer: 0, sections: [] };
const AGG_WAIT_MS = 120;
function aggQuery() { return $("bsQuery").value.trim().replace(/\s+/g, " "); }
function aggSoon() { clearTimeout(agg.timer); agg.timer = setTimeout(aggSearch, AGG_WAIT_MS); }
async function aggSearch() {
  clearTimeout(agg.timer);
  const q = aggQuery();
  // 精简版没有自家结果（/api/search/local 是 410）：只搜 B 站。
  if (!q || q.length > 40 || LINKY.test(q) || liteOff("localsearch", EDITION)) {
    agg.run++;
    if (agg.q || agg.sections.length) { agg.q = ""; agg.sections = []; renderAgg(); }
    return;
  }
  if (q === agg.q) return;
  const run = ++agg.run;
  let answer;
  try { answer = await call("GET", "api/search/local?" + new URLSearchParams({ q })); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (run !== agg.run) return;           // 又打了字：等新的那次
  agg.q = q;
  agg.sections = answer.ok ? answer.sections : [];
  renderAgg();
}
// 节目的时间：今天的只写「19:30–20:00」，别的天前面加「明天」或日期。
function aggWhen(p) {
  const day = dayLabel(p.start).split(" · ");
  return (day.length > 1 ? (day[0] === "今天" ? "" : day[0] + " ") : day[0].replace(/ .*$/, "") + " ") + hm(p.start) + "–" + hm(p.end);
}
const AGG_LIB_KIND = { show: "剧集", movie: "电影", video: "视频", episode: "剧集" };
function aggRow(x, first) {
  const logo = (url) => `<span class="logo-on ${url ? "img" : ""}">${badgeSVG(x.channel ? x.channel.name : x.title)}${url ? `<img src="${esc(url)}" alt="" loading="lazy">` : ""}</span>`;
  let attr = "", look = "", sub = "", label = x.title, badge = "";
  if (x.kind === "live") {
    attr = `data-play="${esc(reg({ id: "q-" + x.id, title: x.title, play: x.play, art: { url: x.art } }))}"`;
    look = `<span class="art">${art(x.title, "w", { motif: 2 })}${imgTag(x.art)}${logo(x.logo)}</span>`;
    sub = epgText(x.now, hm) || [groupOf(x.channel.id), "直播"].filter(Boolean).join(" · ");
    label = "播放 " + x.title;
  } else if (x.kind === "programme") {
    attr = `data-play="${esc(reg({ id: "q-" + x.id, title: x.channel.name, play: x.play, art: { url: "" } }))}"`;
    look = `<span class="art">${art(x.channel.name, "w", { motif: 2 })}${logo(x.logo)}</span>`;
    sub = x.channel.name + " · " + aggWhen(x);
    if (x.on_air) badge = '<span class="aggon">正在播</span>';
    label = "换到 " + x.channel.name + "，" + (x.on_air ? "正在播 " : aggWhen(x) + " 播 ") + x.title;
  } else if (x.kind === "series") {
    attr = `data-series="${esc(x.series.id)}"`;
    look = `<span class="art p">${art(x.title, "p", { kick: siteTag(x.site) })}${imgTag(x.art)}</span>`;
    sub = siteTag(x.site) + " · " + (x.episode > 1 ? "下次第 " + x.episode + " 集 · " : "") + "共 " + x.total + " 集";
    label = x.title + "，选集";
  } else if (x.kind === "up") {
    attr = `data-play="${esc(reg({ id: "q-" + x.id, title: x.title, play: x.play, art: { url: "" } }))}"`;
    look = `<span class="art f">${avatarSVG(x.title, 56)}${imgTag(x.art)}</span>`;
    sub = siteTag(x.site) + " · UP 主 · 最近 " + x.total + " 个视频";
    label = "播放 UP 主 " + x.title;
  } else {
    // 片库：剧打开选集页，电影和其他视频打开资料页（renderLib 的 lib.show / lib.item）。
    attr = x.open.show ? `data-aggshow="${esc(x.open.show)}"` : `data-aggitem="${esc(x.open.item)}"`;
    look = `<span class="art p">${art(x.title, "p", { kick: "片库" })}${imgTag(x.art)}</span>`;
    sub = [AGG_LIB_KIND[x.kind] || "片库", x.year, x.count ? x.count + " 集" : "", x.source, x.folder ? libFolderName(x.folder) : ""].filter(Boolean).join(" · ");
    label = x.title + "，打开";
    const rowBtn = `<button class="hrow" ${attr} data-k="q-${esc(x.id)}"${first ? " data-aggfirst" : ""} aria-label="${esc(label)}">${look}<span class="htx"><b>${esc(x.title)}</b><small>${esc(sub)}</small></span>${badge}${first ? '<kbd class="aggkey" aria-hidden="true">回车</kbd>' : ""}</button>`;
    if (x.source_id) {
      return `<div class="hitem aggitem">${rowBtn}<button type="button" class="ghost sm aggdir" data-aggfolder="${esc(x.source_id)}" data-folder="${esc(x.folder || "")}">打开目录</button></div>`;
    }
    return rowBtn;
  }
  return `<button class="hrow" ${attr} data-k="q-${esc(x.id)}"${first ? " data-aggfirst" : ""} aria-label="${esc(label)}">${look}<span class="htx"><b>${esc(x.title)}</b><small>${esc(sub)}</small></span>${badge}${first ? '<kbd class="aggkey" aria-hidden="true">回车</kbd>' : ""}</button>`;
}
function renderAgg() {
  const box = $("aggHits");
  const sections = agg.q && agg.q === aggQuery() ? agg.sections.filter((s) => s.items.length) : [];
  box.hidden = !sections.length;
  if (!sections.length) { box.replaceChildren(); return; }
  const k = focusKey();
  let o = "", first = true;
  for (const s of sections) {
    o += `<section aria-label="${esc(s.title)}"><div class="bshead"><b>${esc(s.title)}</b><small>${s.items.length}</small></div><div class="agglist">`;
    for (const x of s.items) { o += aggRow(x, first); first = false; }
    o += "</div></section>";
  }
  if (!isGuest()) {
    const moreLbl = searchSrc === "all" ? "全平台搜索结果"
      : searchSrc === "yt" ? "YouTube 上的结果"
      : searchSrc === "pan" ? "网盘上的结果"
      : (searchSrc === "qq" || searchSrc === "youku" || searchSrc === "iqiyi" || searchSrc === "mgtv") ? `${cnPlatLabel(searchSrc)}上的结果`
      : "B 站上的结果";
    o += `<div class="bshead aggmore"><b>${esc(moreLbl)}</b></div>`;
  }
  box.innerHTML = o;
  restoreFocus(k);
}
$("aggHits").addEventListener("click", (event) => {
  const t = event.target.closest("button");
  if (!t) return;
  if (t.dataset.aggfolder) {
    lib.show = ""; lib.item = ""; lib.match = null; lib.more = false; lib.season = 0; lib.view = "folders";
    loadLibBrowse(t.dataset.aggfolder, t.dataset.folder || "", lib.browse.sort);
    location.hash = "#/lib/local";
    return;
  }
  if (!(t.dataset.aggshow || t.dataset.aggitem)) return;
  lib.show = t.dataset.aggshow || ""; lib.item = t.dataset.aggitem || ""; lib.match = null; lib.more = false; lib.season = 0;
  location.hash = "#/lib/local";
});
// 回车：先等这个词的结果（打字快、刚停手就按回车时还在路上），有自己的结果就打开第一条，否则照旧搜 B 站 / YouTube。
async function aggEnter() {
  const q = aggQuery();
  if (q && !LINKY.test(q) && agg.q !== q) await aggSearch();
  const first = q === aggQuery() && agg.q === q ? qs("#aggHits [data-aggfirst]") : null;
  if (first) { first.click(); return; }
  bsSearch(true);
}
$("bsQuery").addEventListener("input", aggSoon);

// ---------- YouTube 搜索 ----------

const YT_HELLO = "输入关键词按回车（每次要几秒），或粘贴 YouTube 链接直接播放";
// YouTube 能不能搜：off（没开）、cloudoff（服务器没配）、login（cookies 过期）、ok。
function ytAvail() {
  if (!data) return "ok";
  if (data.youtube_off) return "off";
  if (!data.youtube) return "cloudoff";
  return data.youtube.state === "login" ? "login" : "ok";
}
function ytReady() { const a = ytAvail(); return a === "ok" || a === "login"; }
const YT_GATES = {
  off: ["YouTube 还没开启", "YouTube 还没开启：去「设置 → YouTube」开启本机模式并填代理。开好以后就能在这里搜 YouTube 视频、频道和播放列表。", true],
  cloudoff: ["这台服务器没有 YouTube", "这台服务器还没有配置 YouTube，现在只能搜 B 站。", false],
  login: ["需要导入 cookies", "YouTube 要求登录才肯回答：去「设置 → YouTube」导入 cookies.txt（用小号导出）。", true],
  tools: ["YouTube 组件还没装好", "去「设置 → YouTube」安装 yt-dlp 等组件，装好就能搜。", true],
};
// 顶上的说明：没开、没配、要 cookies、组件没装好时代替结果列表；有按钮去设置（管理员才看得到那一页）。
function renderYtGate() {
  const box = $("ytGate");
  const why = searchSrc !== "yt" || isGuest() ? "" : (yts.error && YT_GATES[yts.error] ? yts.error : ytAvail() === "ok" ? "" : ytAvail());
  const sig = why + (me ? me.role : "");
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  box.hidden = !why;
  if (!why) { box.replaceChildren(); return; }
  if ((why === "off" || why === "cloudoff") && $("bsState").textContent === YT_HELLO) bsSay("");   // 搜不了：不说「按回车搜」
  const [title, text, settings] = YT_GATES[why];
  const admin = me && me.role === "admin";
  box.innerHTML = `<div class="empty ytgate"><div class="eic">${ic("search", 40)}</div><b>${esc(title)}</b><p>${esc(text)}${settings && !admin ? "（这一页要管理员打开）" : ""}</p>`
    + (settings && admin ? `<a class="btn pri sm" href="#/settings/youtube">去「设置 → YouTube」</a>` : "") + `</div>`;
}
// 来源切换、种类按钮、输入框的提示跟着「在哪儿搜」走（render() 每次刷新都会调，不变就不动）。
function renderSearchSource() {
  const isAll = searchSrc === "all", yt = searchSrc === "yt", pan = searchSrc === "pan",
        isCN = searchSrc === "qq" || searchSrc === "youku" || searchSrc === "iqiyi" || searchSrc === "mgtv";
  for (const x of qsa("#srcSwitch button")) x.setAttribute("aria-pressed", String(x.dataset.src === searchSrc));
  for (const x of qsa("#ytKinds button")) x.setAttribute("aria-pressed", String(x.dataset.kind === yts.kind));
  for (const x of qsa("#panKinds button")) x.setAttribute("aria-pressed", String(x.dataset.pplat === ps.pagePlat));
  $("bsKinds").hidden = isAll || yt || pan || isCN;
  $("ytKinds").hidden = !yt;
  if ($("panKinds")) $("panKinds").hidden = !pan;
  $("bsQuery").placeholder = isAll ? "搜全平台（片库、优酷、腾讯、B 站、YouTube、网盘）或粘贴链接"
    : isCN ? `搜${cnPlatLabel(searchSrc)}剧集、电影、动漫、综艺`
    : pan ? "搜网盘影视资源（夸克 / 百度 / UC / 阿里等）"
    : yt ? "搜 YouTube 视频、频道、播放列表，或粘贴视频链接"
    : "搜 B 站视频、影视剧、番剧、UP 主，或粘贴视频链接";
  if (isAll || yt || pan || isCN) $("castYt").hidden = true;    // 没开 YouTube 的说明由 ytGate 写
  renderYtGate();
}
function ytHello() {
  if ($("linkHit").hidden === false) return;
  const a = ytAvail();
  bsSay(a === "ok" || a === "login" ? YT_HELLO : "");
}
function setSource(src) {
  if (src === searchSrc) return;
  searchSrc = src;
  lsSet("console.search.src", src);
  clearTimeout(bs.timer);
  bs.run++;                              // 切走了：还在路上的那个搜索回来也不画
  allS.run++;
  yts.error = null;
  if (route === "search" && data) $("castYt").hidden = src !== "bili" || !data.youtube_off;
  renderSearchSource();
  renderSearch();
  renderAgg();                           // 「B 站 / YouTube 上的结果」那行跟着换
  const q = $("bsQuery").value.trim();
  if (renderLinkHit()) return;
  if (src === "all") {
    if (q && q !== allS.q) bsSearch(true);
    else if (q && allS.q === q) updateAllSearchStatus();
    else bsSay(ALL_HELLO);
  } else if (src === "yt") {
    if (q && q !== yts.q && ytReady()) bsSearch(true);
    else if (yts.items.length) bsSay("YouTube 上「" + yts.q + "」的 " + yts.items.length + " 个结果");
    else ytHello();
  } else if (isCNSite(src)) {
    if (q && q !== cn[src].pageQ) bsSearch(true);
    else if (cn[src].pageItems.length) bsSay(`${cnPlatLabel(src)}找到「${cn[src].pageQ}」的 ${cn[src].pageItems.length} 个结果`);
    else bsSay(`输入片名搜索${cnPlatLabel(src)}正片资源（支持应用内 VIP 完整播放）`);
  } else if (src === "pan") {
    if (q && q !== ps.pageQ) bsSearch(true);
    else if (ps.pageItems.length) bsSay("网盘找到「" + ps.pageQ + "」的 " + ps.pageItems.length + " 条资源");
    else bsSay("输入片名搜索夸克 / 百度 / UC / 阿里等网盘资源");
  } else if (q && q !== bs.q) bsSearch(true);
  else bsSay(bs.items.length ? "" : BS_HELLO);
}
for (const b of qsa("#srcSwitch button")) b.onclick = () => setSource(b.dataset.src);
for (const b of qsa("#ytKinds button")) {
  b.onclick = () => {
    if (yts.kind === b.dataset.kind) return;
    yts.kind = b.dataset.kind;
    lsSet("console.yt.kind", yts.kind);
    yts.items = []; yts.q = ""; yts.error = null;
    renderSearchSource();
    renderSearch();
    if ($("bsQuery").value.trim()) bsSearch(true);
    else ytHello();
  };
}
renderSearchSource();
if (searchSrc === "yt") bsSay(YT_HELLO);
else if (searchSrc === "all") bsSay(ALL_HELLO);
function ytStopTicker() { clearInterval(yts.ticker); yts.ticker = 0; }
async function ytSearch(retry) {
  if (!retry) yts.tries = 0;
  const q = $("bsQuery").value.trim().replace(/\s+/g, " ");
  const kind = yts.kind;
  if (!q) { ytHello(); return; }
  if (q.length > 60) { bsSay("关键词太长了（最多 60 个字）", "bad"); return; }
  const avail = ytAvail();
  if (avail === "off" || avail === "cloudoff") { renderYtGate(); bsSay(""); return; }
  clearTimeout(bs.timer);
  ytStopTicker();
  const run = ++bs.run;
  const what = { video: "视频", channel: "频道", playlist: "播放列表" }[kind];
  const started = Date.now();
  const progress = () => {
    const s = Math.round((Date.now() - started) / 1000);
    bsSay("正在 YouTube 上搜「" + q + "」的" + what + "…" + (s >= 2 ? " " + s + " 秒" : "")
          + (s >= 8 ? "（yt-dlp 经代理要一会儿，最多等 25 秒）" : ""), "busy");
  };
  progress();
  yts.ticker = setInterval(() => { if (run === bs.run) progress(); else ytStopTicker(); }, 1000);
  $("bsMore").hidden = true;
  let answer;
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), YT_WAIT_MS);
  try {
    const response = await fetch("api/yt/search?" + new URLSearchParams({ q, kind }),
                                 { credentials: "same-origin", signal: abort.signal });
    if (response.status === 404) throw new SignedOut("登录已失效");
    answer = await response.json();
  } catch (error) {
    if (run !== bs.run) return;
    ytStopTicker();
    if (error instanceof SignedOut) { signedOut(); return; }
    bsSay(error && error.name === "AbortError" ? "YouTube 搜索超时了：代理慢或连不上，过一会儿再试" : "连不上小电视服务器", "bad");
    return;
  } finally { clearTimeout(timer); }
  if (run !== bs.run) return;           // 已经有更新的搜索了，或切回了 B 站
  ytStopTicker();
  if (!answer.ok) {
    if (answer.retry && yts.tries < 3) {   // 节点正忙、别的搜索在跑、搜得太快：等一下再试，最多三次
      yts.tries++;
      bsSay(answer.error + "（" + Math.ceil(answer.retry) + " 秒后自动再试）", "busy");
      bs.timer = setTimeout(() => { if (run === bs.run && !renderLinkHit()) ytSearch(true); }, answer.retry * 1000 + 300);
      return;
    }
    yts.tries = 0;
    yts.error = YT_GATES[answer.reason] ? answer.reason : null;
    yts.items = []; yts.q = "";
    renderSearch();
    renderYtGate();
    bsSay(yts.error ? "" : answer.error, "bad");
    return;
  }
  yts.tries = 0;
  if (yts.error) { yts.error = null; renderYtGate(); }
  yts.q = q; yts.items = answer.items;
  if (!yts.items.length) bsSay("YouTube 上没有搜到「" + q + "」的" + what + (kind === "video" ? "（直播、预告和 Shorts 不列出）" : ""));
  else bsSay("YouTube 上「" + q + "」的 " + yts.items.length + " 个" + what + "：" + (kind === "video" ? "点「播放」放到小电视或这台电脑"
             : kind === "channel" ? "「订阅频道」后它就是一个台，新视频自动排上" : "「加为剧集」后按列表顺序播，记住看到哪一集"));
  renderSearch();
}
// 大约多久以前（YouTube 搜索结果只说「3 年前」，节点换算成的时刻只是大约）。
function ytAgo(at) {
  if (!at) return "";
  const days = (Date.now() / 1000 - at) / 86400;
  if (days < 1) return "今天";
  if (days < 30) return Math.round(days) + " 天前";
  if (days < 365) return Math.round(days / 30) + " 个月前";
  return Math.round(days / 365) + " 年前";
}
function subscribeChannel(item) {
  const link = item.kind === "channel" ? item.link : item.channel_link;
  const name = item.kind === "channel" ? item.name : item.channel;
  return addButton("订阅频道", "ytchannel", link, async () => {
    toast("正在订阅" + (name ? "「" + name + "」" : "") + "…（YouTube 要取投稿列表，十几秒）", false, 8000);
    const answer = await call("POST", "api/creators", { url: link });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已订阅「" + answer.creator.name + "」，在频道里是一个新台");
    await refresh();
    loadHome(true);
  });
}
function addPlaylist(item) {
  return addButton("加为剧集", "ytseries", item.id, async () => {
    toast("正在取播放列表…（YouTube 要十几秒）", false, 8000);
    const answer = await call("POST", "api/series", { url: item.link, name: "" });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已添加「" + answer.series.name + "」，共 " + answer.series.total + " 集");
    await refresh();
    loadHome(true);
  });
}
function renderYtHits(box) {
  for (const item of yts.items) {
    const row = el("div", "hit");
    const body = el("div", "body");
    const acts = el("div", "acts");
    if (item.kind === "video") {
      const cover = thumb(item, "v");
      cover.appendChild(el("span", "dur", clock(item.duration)));
      const meta = el("div", "m");
      meta.append(el("b", "", item.channel || "—"));
      const more = [item.views ? "播放 " + bigNumber(item.views) : "", ytAgo(item.date)].filter(Boolean);
      if (more.length) meta.append(" · " + more.join(" · "));
      body.append(el("div", "t", item.title), meta);
      const go = el("button", "go", "播放");
      go.onclick = () => pressed(go, play({ kind: "cast", url: item.link, title: item.title }, null, item.title));
      const yid = ytIdOfItem({ url: item.link });
      if (yid) row.dataset.ytid = yid;      // 鼠标停住、焦点到「播放」时先取好地址（ytPrefetch）
      acts.appendChild(go);
      if (item.channel_link) acts.appendChild(subscribeChannel(item));
      row.append(cover, body, acts);
    } else if (item.kind === "channel") {
      const meta = [item.fans ? "订阅 " + bigNumber(item.fans) : "", item.videos ? "视频 " + bigNumber(item.videos) + " 个" : ""].filter(Boolean);
      body.append(el("div", "t", item.name), el("div", "m", meta.join(" · ") || "YouTube 频道"));
      acts.appendChild(subscribeChannel(item));
      row.append(thumb(item, "f", "face"), body, acts);
    } else {
      const cover = thumb(item, "v");
      if (item.count) cover.appendChild(el("span", "dur", item.count + " 个视频"));
      body.append(el("div", "t", item.title), el("div", "m", item.channel ? "" : "播放列表"));
      if (item.channel) body.lastChild.append(el("b", "", item.channel), " · 播放列表");
      acts.appendChild(addPlaylist(item));
      row.append(cover, body, acts);
    }
    box.appendChild(row);
  }
}

function thumb(item, size, cls) {
  const box = el("div", "cover" + (cls ? " " + cls : ""));
  box.innerHTML = cls === "face" ? avatarSVG(item.name || item.title || "?", 72) : art(item.title || item.name || "?", cls === "poster" ? "p" : "w");
  const svg = box.firstChild;
  if (svg) { svg.style.position = "absolute"; svg.style.inset = "0"; svg.style.width = "100%"; svg.style.height = "100%"; }
  if (item.cover) {
    const img = el("img");
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = "api/bili/thumb?" + new URLSearchParams({ s: size, u: item.cover });
    box.appendChild(img);
  }
  return box;
}
function subscribed(kind, source) {
  if (!data) return false;
  const site = kind === "ytchannel" || kind === "ytseries" ? "youtube" : "bilibili";
  return kind === "user" || kind === "ytchannel" ? (data.creators || []).some((c) => c.site === site && c.source === source)
    : kind === "series" || kind === "ytseries" ? (data.series || []).some((s) => s.site === site && s.source === source) : false;
}
function addButton(text, kind, source, work) {
  const b = el("button", "ghost", text);
  b.dataset.kind = kind; b.dataset.source = source; b.dataset.text = text;
  b.onclick = async () => {
    b.disabled = true;
    try { await work(); }
    catch (error) { if (error instanceof SignedOut) signedOut(); else toast(error.message || "网络不通", true); }
    finally { b.disabled = false; markSubscribed(); }
  };
  return b;
}
// 搜索结果里 UP 主的头像、名字：点了看他的投稿（openSpace）。头像那个不进 Tab 顺序（名字已经是一个按钮）。
function spaceLink(node, who, quiet) {
  const b = el("button", "spacelink");
  b.type = "button";
  b.append(node);
  b.setAttribute("aria-label", "看「" + (who.name || "") + "」的投稿");
  if (quiet) b.tabIndex = -1;
  b.onclick = () => openSpace(who);
  return b;
}
function subscribeUp(mid, name) {
  return addButton("订阅 UP 主", "user", mid, async () => {
    toast("正在订阅" + (name ? "「" + name + "」" : "") + "…");
    const answer = await call("POST", "api/creators", { url: "https://space.bilibili.com/" + mid });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已订阅「" + answer.creator.name + "」，在频道里是一个新台");
    await refresh();
    loadHome(true);
  });
}
function addAsSeries(item) {
  // 剧集的来源：番剧是 ss<季 id>，多集视频是 BV 号（和订阅列表里的 source 一样，好标「已添加」）。
  return addButton("加为剧集", "series", item.id, async () => {
    toast("正在取集数…");
    const answer = await call("POST", "api/series", { url: item.link, name: "" });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已添加「" + answer.series.name + "」，共 " + answer.series.total + " 集");
    await refresh();
    loadHome(true);
  });
}
// 已经订阅过的：按钮变灰，写「已订阅」「已添加」（每次刷新订阅列表后都对一遍）。
function markSubscribed() {
  for (const b of qsa("#bsHits button[data-kind], #alActs button[data-kind]")) {
    const done = subscribed(b.dataset.kind, b.dataset.source);
    b.classList.toggle("done", done);
    b.textContent = done ? (b.dataset.kind === "user" || b.dataset.kind === "ytchannel" ? "已订阅" : "已添加") : b.dataset.text;
    if (done) b.disabled = true;
    else if (b.classList.contains("was")) b.disabled = false;
    b.classList.toggle("was", done);
  }
}
// ---------- 全平台并行搜索（all）：各来源独立完成、增量渲染，绝不互相阻塞 ----------
function allSearchCNSites() {
  const sites = ["youku", "qq"];
  for (const s of ["iqiyi", "mgtv"]) {
    if (qs(`#srcSwitch button[data-src="${s}"]`)) sites.push(s);
  }
  return sites;
}
function filterLibForAllSearch(q) {
  if (!lib.data) return [];
  const kw = String(q || "").trim().toLowerCase();
  if (!kw) return [];
  const out = [];
  const hitText = (item) => [item.title, item.original_title, item.guess, item.year, item.folder]
    .filter(Boolean).join(" ").toLowerCase().includes(kw);
  for (const s of lib.data.shows || []) {
    if (s.pending || !hitText(s)) continue;
    out.push({ kind: "show", id: s.id, title: s.title, art: s.art || "",
               sub: ["剧集", s.year, s.count ? s.count + " 集" : ""].filter(Boolean).join(" · "),
               playable: s.playable !== false });
  }
  for (const m of lib.data.movies || []) {
    if (!hitText(m)) continue;
    out.push({ kind: "movie", id: m.id, title: m.title, art: m.art || "",
               sub: ["电影", m.year].filter(Boolean).join(" · "),
               playable: m.playable !== false });
  }
  for (const v of lib.data.videos || []) {
    if (!hitText(v)) continue;
    out.push({ kind: "video", id: v.id, title: v.title, art: v.art || "",
               sub: ["视频", v.folder ? libFolderName(v.folder) : ""].filter(Boolean).join(" · "),
               playable: v.playable !== false });
  }
  return out.slice(0, 8);
}
function updateAllSearchStatus() {
  if (searchSrc !== "all") return;
  if (!allS.q) { bsSay(ALL_HELLO); return; }
  const groups = Object.values(allS.groups);
  const loading = groups.filter((g) => g.state === "loading").length;
  const total = groups.reduce((acc, g) => acc + (g.state === "done" ? g.items.length : 0), 0);
  if (loading > 0) bsSay(`正在全平台搜「${allS.q}」…已找到 ${total} 条（还有 ${loading} 个平台加载中）`, "busy");
  else if (total > 0) bsSay(`全平台共展示 ${total} 条「${allS.q}」精选结果`);
  else bsSay(`没有搜到「${allS.q}」相关内容，可换个关键词试试`);
}
function allSearch() {
  const q = $("bsQuery").value.trim().replace(/\s+/g, " ");
  if (!q) { allS.run++; allS.q = ""; allS.groups = {}; bsSay(ALL_HELLO); renderSearch(); return; }
  if (q.length > 60) { bsSay("关键词太长了（最多 60 个字）", "bad"); return; }
  pushSearchHist(q);
  clearTimeout(bs.timer);
  const run = ++allS.run;
  allS.q = q;
  allS.groups = {};
  const setGroup = (key, patch) => {
    if (run !== allS.run || searchSrc !== "all") return;
    allS.groups[key] = Object.assign({ key, title: ALL_SEARCH_TITLES[key] || key, state: "loading", items: [], total: 0, error: "", moreSrc: "", moreHref: "" }, allS.groups[key], patch);
    renderAllSearchHits($("bsHits"));
    updateAllSearchStatus();
  };
  const cnSites = feedsOn() ? allSearchCNSites() : [];
  const wantBili = q.length <= 40;
  const wantYt = !isGuest() && ytReady() && (!data || !!data.youtube);
  const wantPan = feedsOn();

  // 1. 私人片库（本地/网盘）
  if (!isGuest()) {
    if (lib.data) {
      const hits = filterLibForAllSearch(q);
      setGroup("lib", { state: "done", items: hits, total: hits.length, moreHref: "#/lib/local" });
    } else {
      setGroup("lib", { state: "loading", items: [], total: 0, moreHref: "#/lib/local" });
      Promise.resolve(loadLib(false)).then(() => {
        const hits = filterLibForAllSearch(q);
        setGroup("lib", { state: "done", items: hits, total: hits.length, moreHref: "#/lib/local" });
      }).catch(() => {
        setGroup("lib", { state: "error", error: "片库读取失败" });
      });
    }
  }
  // 2. 国内平台（优酷 / 腾讯视频，Track B 接入 iqiyi / mgtv 后自动并行加入）
  for (const site of cnSites) {
    setGroup(site, { title: cnPlatLabel(site), state: "loading", moreSrc: site });
    call("GET", "api/cnplat/search?" + new URLSearchParams({ site, q, page: "1" }).toString())
      .then((answer) => {
        if (!answer || !answer.ok) {
          setGroup(site, { state: "error", error: (answer && answer.error) || "搜索失败" });
          return;
        }
        const rows = Array.isArray(answer.items) ? answer.items : [];
        for (const it of rows) cnItemCache.set(it.id, it);
        setGroup(site, { state: "done", items: rows.slice(0, 8), total: rows.length, moreSrc: site });
      })
      .catch((error) => {
        if (error instanceof SignedOut) { signedOut(); return; }
        setGroup(site, { state: "error", error: "网络不通" });
      });
  }
  // 3. B 站
  if (wantBili) {
    setGroup("bili", { state: "loading", moreSrc: "bili" });
    call("GET", "api/bili/search?" + new URLSearchParams({ q, kind: "video", page: "1" }).toString())
      .then((answer) => {
        if (!answer || !answer.ok) {
          setGroup("bili", { state: "error", error: (answer && answer.error) || "B 站搜索失败" });
          return;
        }
        const pgc = Array.isArray(answer.pgc) ? answer.pgc.slice(0, 4) : [];
        const vids = Array.isArray(answer.items) ? answer.items : [];
        const combined = pgc.concat(vids).slice(0, 8);
        setGroup("bili", { state: "done", items: combined, total: answer.total || combined.length, moreSrc: "bili" });
      })
      .catch((error) => {
        if (error instanceof SignedOut) { signedOut(); return; }
        setGroup("bili", { state: "error", error: "连不上服务器" });
      });
  }
  // 4. YouTube（仅在开启且可用时并发）
  if (wantYt) {
    setGroup("yt", { state: "loading", moreSrc: "yt" });
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), YT_WAIT_MS);
    fetch("api/yt/search?" + new URLSearchParams({ q, kind: "video" }), { credentials: "same-origin", signal: abort.signal })
      .then(async (response) => {
        if (response.status === 404) throw new SignedOut("登录已失效");
        return response.json();
      })
      .then((answer) => {
        if (!answer || !answer.ok) {
          setGroup("yt", { state: "error", error: (answer && answer.error) || "YouTube 搜索失败" });
          return;
        }
        const rows = Array.isArray(answer.items) ? answer.items : [];
        setGroup("yt", { state: "done", items: rows.slice(0, 8), total: rows.length, moreSrc: "yt" });
      })
      .catch((error) => {
        if (error instanceof SignedOut) { signedOut(); return; }
        setGroup("yt", { state: "error", error: error && error.name === "AbortError" ? "搜索超时" : "连不上服务器" });
      })
      .finally(() => clearTimeout(timer));
  }
  // 5. 盘搜（网盘资源）
  if (wantPan) {
    setGroup("pan", { state: "loading", moreSrc: "pan" });
    call("GET", "api/pansou/search?" + new URLSearchParams({ q }).toString())
      .then((answer) => {
        if (!answer || !answer.ok) {
          setGroup("pan", { state: "error", error: (answer && answer.error) || "盘搜失败" });
          return;
        }
        const rows = Array.isArray(answer.items) ? answer.items : [];
        for (const it of rows) psCacheItems.set(it.id, it);
        setGroup("pan", { state: "done", items: rows.slice(0, 6), total: rows.length, moreSrc: "pan" });
      })
      .catch((error) => {
        if (error instanceof SignedOut) { signedOut(); return; }
        setGroup("pan", { state: "error", error: "网络不通" });
      });
  }
  renderAllSearchHits($("bsHits"));
  updateAllSearchStatus();
}
function renderAllSearchHits(box) {
  const keys = ALL_SEARCH_ORDER.filter((k) => allS.groups[k]);
  if (!keys.length) {
    box.replaceChildren();
    return;
  }
  const compareMatches = groupCrossPlatformMatches(allS.groups);
  const compareHTML = compareMatches.length ? `<section class="xplat-box" aria-label="同名聚合比源">
    <div class="xplat-head"><b>同名聚合比源</b><small>发现 ${compareMatches.length} 部跨平台同名内容，点标签一键直达</small></div>
    <div class="xplat-strip">${compareMatches.map((m) => {
      const media = m.art ? `<img src="${esc(m.art)}" alt="" loading="lazy" decoding="async">` : art(m.title, "p", { title: m.title, kick: "比源" });
      const pills = m.sources.map((s) => {
        let attr = "";
        if (s.key === "lib") attr = s.item.kind === "show" ? `data-alllibshow="${esc(s.item.id)}"` : `data-alllibitem="${esc(s.item.id)}"`;
        else if (s.key === "pan") attr = `data-ps-open="${esc(s.item.id)}" data-ps-link="0"`;
        else attr = `data-cn-open="${esc(s.item.id)}"`;
        return `<button type="button" class="xplat-pill ${esc(s.key)}" ${attr}>${esc(s.label)}</button>`;
      }).join("");
      return `<article class="xplat-card"><span class="xplat-art">${media}</span><div class="xplat-body"><div class="xplat-title" title="${esc(m.title)}">${esc(m.title)}</div><div class="xplat-pills">${pills}</div></div></article>`;
    }).join("")}</div>
  </section>` : "";
  const sections = keys.map((key) => {
    const g = allS.groups[key];
    const meta = g.state === "loading" ? "搜索中…"
      : g.state === "error" ? "暂不可用"
      : g.total > g.items.length ? `${g.items.length} / ${bigNumber(g.total)}`
      : `${g.items.length} 条`;
    const moreBtn = g.moreHref
      ? `<a class="more" href="${esc(g.moreHref)}">查看全部 ›</a>`
      : g.moreSrc
      ? `<button type="button" class="more" data-allsrc="${esc(g.moreSrc)}">查看全部 ›</button>`
      : "";
    let body = "";
    if (g.state === "loading") {
      body = `<p class="allsec-msg">正在检索 ${esc(g.title)}…</p>`;
    } else if (g.state === "error") {
      body = `<p class="allsec-msg bad">${esc(g.error || "加载失败")}</p>`;
    } else if (!g.items.length) {
      body = `<p class="allsec-msg">暂无匹配结果</p>`;
    } else if (key === "lib") {
      body = `<div class="cn-grid allsec-grid">${g.items.map((it) => {
        const attr = it.kind === "show" ? `data-alllibshow="${esc(it.id)}"` : `data-alllibitem="${esc(it.id)}"`;
        const media = it.art ? `<img src="${esc(it.art)}" alt="" loading="lazy" decoding="async">` : `<span class="ph-art">${esc(it.title)}</span>`;
        return `<button type="button" class="cn-card${it.playable === false ? " dead" : ""}" ${attr}><span class="art">${media}<span class="srcbadge lib">片库</span></span><span class="t">${esc(it.title)}</span><span class="s">${esc(it.sub || "片库")}</span></button>`;
      }).join("")}</div>`;
    } else if (key === "youku" || key === "qq" || key === "iqiyi" || key === "mgtv") {
      body = `<div class="cn-grid allsec-grid">${g.items.map(cnCardHTML).join("")}</div>`;
    } else if (key === "pan") {
      body = `<div class="ps-list">${g.items.map(psItemRowHTML).join("")}</div>`;
    } else if (key === "bili" || key === "yt") {
      body = `<div class="allsec-vgrid">${g.items.map((it) => {
        const isPgc = key === "bili" && it.kind === "pgc";
        const coverUrl = it.cover ? `api/bili/thumb?` + new URLSearchParams({ s: isPgc ? "p" : "v", u: it.cover }).toString() : "";
        const playObj = isPgc
          ? { kind: "cast", url: it.link, title: it.title }
          : { kind: "cast", url: it.link, title: it.title };
        const regId = reg({ id: `all:${key}:${it.id || it.link}`, title: it.title, play: playObj, art: { url: coverUrl } });
        const media = coverUrl ? `<img src="${esc(coverUrl)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : art(it.title || "?", "w");
        const dur = it.duration ? `<span class="badge r b num">${esc(clock(it.duration))}</span>` : "";
        const sub = key === "bili"
          ? [isPgc ? (it.badge || "影视") : (it.author || "B 站"), it.play ? "播放 " + bigNumber(it.play) : (it.year || "")].filter(Boolean).join(" · ")
          : [it.channel || "YouTube", it.views ? "播放 " + bigNumber(it.views) : ""].filter(Boolean).join(" · ");
        return `<button type="button" class="allsec-vcard" data-play="${esc(regId)}"><span class="art">${media}${dur}</span><span class="t">${esc(it.title)}</span><span class="s">${esc(sub)}</span></button>`;
      }).join("")}</div>`;
    }
    return `<section class="allsec" aria-label="${esc(g.title)}"><div class="allsec-head"><b>${esc(g.title)}</b><span class="allsec-meta">${esc(meta)}</span>${moreBtn}</div>${body}</section>`;
  }).join("");
  box.innerHTML = `${compareHTML}<div class="allsecs">${sections}</div>`;
}
$("bsHits").addEventListener("click", (event) => {
  const srcBtn = event.target.closest("[data-allsrc]");
  if (srcBtn) { setSource(srcBtn.dataset.allsrc); return; }
  const showBtn = event.target.closest("[data-alllibshow]");
  if (showBtn) {
    lib.show = showBtn.dataset.alllibshow; lib.item = ""; lib.match = null; lib.more = false; lib.season = 0;
    location.hash = "#/lib/local";
    return;
  }
  const itemBtn = event.target.closest("[data-alllibitem]");
  if (itemBtn) {
    lib.show = ""; lib.item = itemBtn.dataset.alllibitem; lib.match = null; lib.more = false; lib.season = 0;
    location.hash = "#/lib/local";
  }
});

function renderSearch() {
  renderSearchHist();
  const box = $("bsHits");
  box.replaceChildren();
  if (searchSrc === "all") {
    renderAllSearchHits(box);
    $("bsMore").hidden = true;
    return;
  }
  if (searchSrc === "yt") {
    renderYtHits(box);
    $("bsMore").hidden = true;          // YouTube 一次给 20 个，不翻页
    markSubscribed();
    ytPrefetchView();
    return;
  }
  if (isCNSite(searchSrc)) {
    renderCNSearchHits(searchSrc, box);
    $("bsMore").hidden = true;
    return;
  }
  if (searchSrc === "pan") {
    renderPanSearchHits(box);
    $("bsMore").hidden = true;
    return;
  }
  if (bs.kind === "video" && bs.pgc.length) {
    const head = el("div", "bshead");
    head.append(el("b", "", "正版影视 · 番剧"));
    head.append(button("更多影视剧 ›", "linkbtn", () => bsKind("ft")), button("更多番剧 ›", "linkbtn", () => bsKind("bangumi")));
    box.appendChild(head);
    for (const item of bs.pgc) box.appendChild(pgcHit(item));
    if (bs.items.length) { const v = el("div", "bshead"); v.append(el("b", "", "视频")); box.appendChild(v); }
  }
  for (const item of bs.items) {
    const row = el("div", "hit");
    const body = el("div", "body");
    const acts = el("div", "acts");
    if (item.kind === "video") {
      const cover = thumb(item, "v");
      if (item.duration) cover.appendChild(el("span", "dur", clock(item.duration)));
      const meta = el("div", "m");
      meta.append(item.mid ? spaceLink(el("b", "", item.author || "—"), { mid: item.mid, name: item.author }) : el("b", "", item.author || "—"));
      meta.append(" · 播放 " + bigNumber(item.play) + (item.pubdate ? " · " + day(item.pubdate) : ""));
      body.append(el("div", "t", item.title), meta, el("div", "d", item.desc || ""));
      if (/\/video\//.test(item.link || "")) {
        const go = el("button", "go", "播放");
        go.onclick = () => pressed(go, play({ kind: "cast", url: item.link, title: item.title }, null, item.title));
        acts.appendChild(go);
        const bv = String(item.link).match(/\/video\/(BV[0-9A-Za-z]{10})/);
        if (bv) row.dataset.bvid = bv[1];   // 鼠标停住、焦点到时先取好地址（biliPrefetchSoon）
      }
      if (item.mid) acts.appendChild(subscribeUp(item.mid, item.author));
      if (item.series) acts.appendChild(addAsSeries(item));
      row.append(cover, body, acts);
    } else if (item.kind === "user") {
      const who = { mid: item.id, name: item.name, face: item.cover, fans: item.fans, videos: item.videos };
      body.append(spaceLink(el("div", "t", item.name), who), el("div", "m", "粉丝 " + bigNumber(item.fans) + " · 视频 " + bigNumber(item.videos) + " 个"),
                  el("div", "d", item.desc || ""));
      acts.appendChild(subscribeUp(item.id, item.name));
      row.classList.add("user");
      row.append(spaceLink(thumb(item, "f", "face"), who, true), body, acts);
    } else {
      box.appendChild(pgcHit(item));
      continue;
    }
    box.appendChild(row);
  }
  $("bsMore").hidden = !bs.items.length || bs.page >= bs.pages;
  markSubscribed();
}
// 正版的影视、番剧（一整季，ss<季 id>），排得和 B 站的「影视」搜索页一样：海报、类型、出演、简介、评分、选集。
// 「立即观看」按番剧链接放（web.py 的 _pc_resolve：一季的各集，有选集）；点一集按 /bangumi/play/ep<集 id> 放；
// 看过的（中转按你的 B 站观看记录标的 item.watched）是「继续看第 N 集」，那一集标出来。小电视上要「加为剧集」。
// 要不要大会员、地区限制在放的时候由中转说。
const PGC_EPS_SHOWN = 12;
function pgcHit(item) {
  const row = el("div", "hit pgc");
  const body = el("div", "body");
  const poster = item.cover ? "api/bili/thumb?" + new URLSearchParams({ s: "p", u: item.cover }) : "";
  const playEp = (ep, n, node) => pressed(node, playOnPc({ kind: "cast", url: "https://www.bilibili.com/bangumi/play/ep" + ep,
                                                           title: item.title + " 第" + n + "集" }, item.title, poster));
  const t = el("div", "t");
  if (item.badge) t.appendChild(el("span", "kind", item.badge));
  t.append(item.title);
  if (item.org_title) t.title = item.org_title;
  const meta = el("div", "m", [item.styles, item.date || (item.year ? item.year + " 年" : ""), item.areas,
                               item.show || (item.eps ? "共 " + item.eps + " 集" : "")].filter(Boolean).join(" · "));
  for (const tag of item.tags || []) meta.append(" ", el("span", "tag" + (/会员|付费/.test(tag) ? " vip" : ""), tag));
  body.append(t, meta);
  if (item.cast) body.appendChild(el("div", "c", "出演：" + item.cast));
  if (item.desc) body.appendChild(el("div", "d", item.desc));
  if (item.score) {
    const sc = el("div", "score");
    if (item.votes) sc.append(bigNumber(item.votes) + " 人评分 ");
    sc.appendChild(el("b", "", item.score.toFixed(1) + " 分"));
    body.appendChild(sc);
  }
  const acts = el("div", "pacts");
  const w = item.watched;
  if (canPc()) {
    const go = el("button", "go", w && w.ep ? "继续看第 " + w.n + " 集" : "立即观看");
    go.onclick = () => w && w.ep ? playEp(w.ep, w.n, go)
      : pressed(go, playOnPc({ kind: "cast", url: item.link, title: item.title }, item.title, poster));
    acts.appendChild(go);
  }
  acts.appendChild(addAsSeries(item));
  body.appendChild(acts);
  const eps = canPc() ? item.episodes || [] : [];
  if (eps.length > 1) {
    const box = el("div", "peps");
    const draw = (all) => {
      box.replaceChildren();
      for (const e of all ? eps : eps.slice(0, PGC_EPS_SHOWN)) {
        const b = el("button", "pep" + (w && w.ep === e.ep ? " seen" : ""), e.n);
        b.title = item.title + " 第" + e.n + "集" + (e.vip ? "（会员）" : "");
        if (e.vip) b.appendChild(el("i", "", "会员"));
        b.onclick = () => playEp(e.ep, e.n, b);
        box.appendChild(b);
      }
      if (!all && eps.length > PGC_EPS_SHOWN) box.appendChild(button("全部 " + eps.length + " 集", "pep more", () => draw(true)));
    };
    draw(false);
    body.appendChild(box);
  }
  row.append(thumb(item, "p", "poster"), body);
  return row;
}

// ======================================================================= 放过的（投屏历史）

let historySig = "";
function renderHistory() {
  if (!me || isGuest()) return;
  const sig = JSON.stringify(data.history);
  if (sig === historySig) return;
  historySig = sig;
  const rows = $("historyRows");
  rows.replaceChildren();
  if (!data.history.length) rows.appendChild(emptyRow("还没有投过视频：在「搜索」里粘贴视频链接"));
  for (const h of data.history) {
    const item = { kind: "history", site: h.site, id: h.id, title: h.title || h.id };
    rows.appendChild(listRow("", h.title || h.id, siteTag(h.site) + " · " + when(h.at), [
      button("播放", "linkbtn play", (event) => pressed(event.currentTarget, play(item, null, h.title || h.id))),
      button("播放到…", "linkbtn", () => openTarget(item, "", h.title || h.id)),
      button("删除", "linkbtn red", async () => {
        try {
          const answer = await call("DELETE", "api/history/" + h.site + "/" + encodeURIComponent(h.id));
          if (!answer.ok) toast(answer.error, true);
        } catch (error) { if (error instanceof SignedOut) signedOut(); }
        refresh();
      })]));
  }
}

// ======================================================================= 设备

let devicesCache = [];
async function loadDevices() {
  if (isGuest()) return;
  let answer;
  try { answer = await call("GET", "api/console/devices"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  devicesCache = answer.devices;
  renderDevices();
}
function renderDevices() {
  const box = $("devCards");
  const list = devicesCache;
  $("devCount").textContent = list.length ? list.length + " 台小电视" : "";
  box.replaceChildren();
  const where = (d) => {
    const g = data && data.groups.flatMap((x) => x.channels.map((c) => [x.name, c])).find(([, c]) => c.id === d.channel);
    return g ? [pad(g[1].n), g[0]] : ["▶", ""];
  };
  for (const d of list) {
    const card = el("div", "dev" + (d.online ? "" : " off"));
    const [n, g] = d.online ? where(d) : ["--", ""];
    card.innerHTML = `<header>${ic("tv")}<b>${esc(d.name)}</b><small><span class="dot ${d.online ? "" : "off"}"></span>${d.online ? "在线" : "离线" + (d.last_seen ? " · " + ago(d.last_seen) + "在线" : "")}</small></header>
      <div class="model">${esc(d.model_name + (d.fw ? " · " + d.fw : "") + (d.legacy ? " · 旧固件" : ""))} · ${d.mine ? "我的" : "家人共用"}${d.mine && d.guests && !liteOff("guests", EDITION) ? " · 访客 " + d.guests + " 个" : ""}</div>
      <div class="tvbox"><div class="tvscr ${d.online ? "" : "dark"}"><span class="g">${esc(g)}</span><div class="n">${esc(n)}</div><div class="x">${esc(d.online ? d.channel_name || d.channel || "—" : "离线")}</div><div class="y">${esc(d.online ? d.title || "" : "")}</div></div></div>`;
    const row = el("div", "row");
    const remote = button("遥控", "btn pri sm", () => openRemote(d.id));
    remote.disabled = !d.online;
    const def = button(currentTarget() === d.id ? "已是默认播放位置" : "设为默认播放位置", "btn sm", () => { setTarget(d.id); renderDevices(); });
    def.disabled = !d.online || currentTarget() === d.id;
    row.append(remote, def);
    if (d.online && data && data.watch) row.append(button("在电脑上看", "btn sm ghost-t", () => { pick(d.id); setTimeout(() => startWatch(false), 600); }));
    card.appendChild(row);
    if (d.mine) {
      const more = el("div", "more");
      more.append(button("改名", "linkbtn", () => renameDevice(d)), button("Wi-Fi", "linkbtn", () => openWifi(d)),
                  ...(liteOff("guests", EDITION) ? [] : [button("访客码", "linkbtn", () => guestCode(d))]),
                  ...(d.legacy ? [] : [button("重新配对", "linkbtn", () => repairDevice(d)), button("解绑", "linkbtn red", () => unbindDevice(d))]));
      card.appendChild(more);
    }
    box.appendChild(card);
  }
  if (data && data.watch) {
    const pc = el("div", "dev");
    pc.innerHTML = `<header>${ic("pc")}<b>这台电脑</b><small><span class="dot"></span>就是这里</small></header><div class="model">在电脑上看 · 不需要小电视</div>
      <div class="tvbox">${watching ? "窗口里正在放 " + esc(watching.title || watching.name || "") : "点任何节目的「播放到 → 这台电脑」"}</div>`;
    const row = el("div", "row");
    const def = button(currentTarget() === PC ? "已是默认播放位置" : "设为默认播放位置", "btn sm", () => { setTarget(PC); renderDevices(); });
    def.disabled = currentTarget() === PC;
    row.appendChild(def);
    pc.appendChild(row);
    box.appendChild(pc);
  }
  const bind = el("div", "dev add");
  bind.innerHTML = `${ic("plus", 36)}<b>绑定新的小电视</b><p>新的小电视连上网以后，屏幕上会显示绑定码；也可以用手机扫它状态页上的二维码绑定。</p>`;
  const form = el("div", "inline");
  const input = el("input");
  input.type = "text"; input.id = "claim"; input.placeholder = "小电视屏幕上的 20 位绑定码"; input.autocomplete = "off"; input.spellcheck = false;
  const go = el("button", "go", "绑定");
  go.id = "bind";
  go.onclick = bindDevice;
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") bindDevice(); });
  form.append(input, go);
  bind.appendChild(form);
  box.appendChild(bind);
  claimField();
}

async function renameDevice(d) {
  const value = prompt("新名字（最多 20 个字）", d.name);
  if (!value) return;
  try {
    const answer = await call("POST", "api/devices/" + d.id, { name: value });
    if (!answer.ok) toast(answer.error, true); else toast("已改名为「" + answer.name + "」");
  } catch (error) { if (error instanceof SignedOut) signedOut(); }
  loadDevices(); refresh(); loadTargets();
}
async function unbindDevice(d) {
  if (!confirm("解绑「" + d.name + "」？解绑后它会显示新的绑定码，谁绑定就归谁；你的订阅不受影响。")) return;
  try {
    const answer = await call("POST", "api/devices/" + d.id + "/unbind", {});
    if (!answer.ok) toast(answer.error, true); else toast("已解绑");
  } catch (error) { if (error instanceof SignedOut) signedOut(); }
  loadDevices(); refresh(); loadTargets();
}
async function repairDevice(d) {
  if (!confirm("小电视刷过机（清空了存储）、连不上了才需要：10 分钟内让它重新连上网络，它的新密钥会被记住。继续？")) return;
  try {
    const answer = await call("POST", "api/devices/" + d.id + "/repair", {});
    toast(answer.ok ? answer.note : answer.error, !answer.ok);
  } catch (error) { if (error instanceof SignedOut) signedOut(); }
}
async function qrSvg(text) {
  const answer = await call("POST", "api/qr", { text });
  return answer.ok ? answer.svg : "";
}
async function guestCode(d) {
  if (!d.guest_link) { toast("这台还没有访客码", true); return; }
  const box = el("div", "qrbox");
  try { box.innerHTML = await qrSvg(d.guest_link); } catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  const rotate = button("换一个码", "ghost", async () => {
    if (!confirm("换码后，扫旧码进来的访客都要重新扫；你和家人不受影响。确定？")) return;
    try {
      const answer = await call("POST", "api/code", { device: d.id });
      if (!answer.ok) { toast(answer.error, true); return; }
      toast("已换新码，小电视换台后显示新的二维码");
      closeOverlays();
      loadDevices();
    } catch (error) { if (error instanceof SignedOut) signedOut(); }
  });
  const row = el("div", "row");
  row.append(rotate, button("关闭", "go", closeOverlays));
  modal("「" + d.name + "」的访客码", box,
        el("p", "", "客人用手机相机或微信扫这个码，就能遥控这一台（换台、音量、投屏），看不到你的订阅，也碰不到别的设备。小电视状态页上的二维码是同一个。"),
        el("div", "link", d.guest_link), row);
}

// ---------- 设备的 Wi-Fi（主人；接口和手机同一套：GET/POST api/wifi，见 server/relay/wifi.py） ----------
// 密码加密后经电视服务发给设备，只有那台设备解得开；这里也拿不到已保存的密码。
let wifiDev = null;     // { id, name, data, wait }
let wifiTimer = 0;

async function openWifi(d) {
  wifiDev = { id: d.id, name: d.name, data: null, wait: null };
  const ssid = el("input"); ssid.type = "text"; ssid.id = "wifiSsid"; ssid.placeholder = "Wi-Fi 名字"; ssid.maxLength = 32;
  ssid.autocomplete = "off"; ssid.spellcheck = false;
  const pass = el("input"); pass.type = "password"; pass.id = "wifiPass"; pass.placeholder = "密码（没有就留空）";
  pass.autocomplete = "new-password"; pass.maxLength = 64;
  const add = button("保存到小电视", "go", () => {
    if (!ssid.value.trim()) { toast("先填 Wi-Fi 名字", true); return; }
    if (pass.value && pass.value.length < 8) { toast("Wi-Fi 密码至少 8 位；没有密码就留空", true); return; }
    const body = { op: "add", ssid: ssid.value, password: pass.value };
    pass.value = "";
    wifiChange(body, "保存「" + ssid.value + "」");
  });
  add.id = "wifiAdd";
  const form = el("div", "wifiform");
  form.append(ssid, pass, add);
  const rows = el("div", "list");
  rows.id = "wifiRows";
  rows.style.margin = "8px 0 0";
  const state = el("div", "wifistate");
  state.id = "wifiState";
  const row = el("div", "row");
  row.append(button("关闭", "ghost", () => { closeWifi(); closeOverlays(); }));
  modal("「" + d.name + "」的 Wi-Fi",
        el("p", "", "小电视按这个顺序找能连上的 Wi-Fi，信号太弱的排到最后。新加的排在最前面；最多存 10 个。"),
        rows, state, form,
        el("p", "", "「立即切换」会让小电视断开几秒；连不上时它会自己回到原来的 Wi-Fi。"), row);
  $("modal").classList.add("wide");
  await loadWifi();
}

function closeWifi() {
  wifiDev = null;
  clearTimeout(wifiTimer);
  $("modal").classList.remove("wide");
}

async function loadWifi() {
  if (!wifiDev) return;
  clearTimeout(wifiTimer);
  let answer;
  try { answer = await call("GET", "api/wifi?device=" + encodeURIComponent(wifiDev.id)); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!wifiDev || !answer.ok) return;
  wifiDev.data = answer;
  renderWifi();
  if (wifiDev && wifiDev.wait) wifiTimer = setTimeout(loadWifi, 1000);
}

function wifiSay(text, kind) {
  const box = $("wifiState");
  if (!box) return;
  box.textContent = text;
  box.className = "wifistate" + (kind ? " " + kind : "");
}

function renderWifi() {
  const d = wifiDev.data, wait = wifiDev.wait;
  const rows = $("wifiRows");
  if (!rows) return;
  rows.replaceChildren();
  $("wifiAdd").disabled = !d.supported || !!wait;
  if (!d.supported) { rows.appendChild(emptyRow("这台小电视的固件还不支持在这里管理 Wi-Fi，升级后再来")); return; }
  if (d.key_changed) wifiSay("小电视的钥匙变了（刷过机？）：先在设备里点「重新配对」，再让它重新连一次网。", "bad");
  const names = d.networks || [];
  if (!names.length) rows.appendChild(emptyRow("还没有保存的 Wi-Fi"));
  names.forEach((name, i) => {
    const using = d.online && name === d.current;
    const up = button("上移", "linkbtn", () => wifiChange({ op: "up", i, ssid: name }, "「" + name + "」上移"));
    up.disabled = i === 0 || !!wait;
    const use = button("立即切换", "linkbtn", () => {
      if (!confirm("让小电视马上换到「" + name + "」？它会断开几秒；连不上时会自己回到原来的 Wi-Fi。")) return;
      wifiChange({ op: "switch", i, ssid: name }, "切换到「" + name + "」");
    });
    use.disabled = using || !!wait;
    const remove = button("删除", "linkbtn red", () => {
      const last = names.length === 1 ? "这是最后一个，删掉后小电视下次开机会进入配网模式。" : "";
      if (!confirm("从小电视上删掉「" + name + "」？" + last)) return;
      wifiChange({ op: "remove", i, ssid: name }, "删除「" + name + "」");
    });
    remove.disabled = !!wait;
    const row = listRow("wifirow", pad(i + 1) + "  " + name, using ? "正在用" : "", [up, use, remove]);
    rows.appendChild(row);
  });
  followWifi();
}

function followWifi() {
  const d = wifiDev.data, wait = wifiDev.wait;
  if (!wait) return;
  const p = d.pending;
  if (!p || p.seq !== wait.seq) return;
  if (p.state === "sent") { wifiSay(wait.label + "：正在发给小电视…", "busy"); return; }
  if (p.state !== "saved") { wifiSay(wait.label + "：" + p.error, "bad"); wifiDev.wait = null; renderWifi(); return; }
  if (wait.op !== "switch") { wifiSay(wait.label + "：已保存", "ok"); wifiDev.wait = null; renderWifi(); return; }
  const elapsed = (Date.now() - wait.sentAt) / 1000;
  if (d.online && d.current === wait.ssid) {
    wifiSay("已切换到「" + wait.ssid + "」", "ok");
  } else if (d.online && elapsed > 8 && d.current && d.reported_at * 1000 > wait.sentAt) {
    wifiSay("没能连上「" + wait.ssid + "」（密码不对或不在范围内），小电视回到了「" + d.current + "」", "bad");
  } else if (elapsed > 90) {
    wifiSay("小电视还没重新上线。过一会儿刷新看看；连不上时它会自己回到能用的 Wi-Fi。", "bad");
  } else {
    wifiSay("已保存，小电视正在切换到「" + wait.ssid + "」…", "busy");
    return;
  }
  wifiDev.wait = null;
  renderWifi();
}

async function wifiChange(body, label) {
  if (!wifiDev) return;
  let answer;
  try { answer = await call("POST", "api/wifi", Object.assign({ device: wifiDev.id }, body)); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer.ok) { wifiSay(label + "：" + answer.error, "bad"); return; }
  if (body.op === "add" && $("wifiSsid")) $("wifiSsid").value = "";
  wifiDev.wait = { seq: answer.seq, op: body.op, ssid: body.ssid, label, sentAt: Date.now() };
  wifiSay(label + "：正在发给小电视…", "busy");
  await loadWifi();
}

// 绑定码：云端 20 位（A–Z、2–7），自建 / 电脑客户端 6 位数字（/api/state 的 claim_digits）。两种都认，服务器说了算。
const CLAIM_CODE = /^(?:[0-9]{6}|[A-Z2-7]{20})$/;
function claimField() {
  const input = $("claim");
  if (!input || !data || !data.claim_digits || input.dataset.digits) return;
  input.dataset.digits = "1";
  input.placeholder = "小电视屏幕上的 6 位数字";
  input.inputMode = "numeric";
  input.setAttribute("autocapitalize", "off");
  input.setAttribute("enterkeyhint", "go");
}
function claimFrom(text) {
  const claim = String(text || "").replace(/[\s-]/g, "").toUpperCase();
  if (!claim) return { error: "请先输入绑定码" };
  if (!CLAIM_CODE.test(claim)) {
    return { error: data && data.claim_digits ? "绑定码是小电视屏幕上的 6 位数字" : "绑定码是小电视屏幕上的 20 位字母和数字" };
  }
  return { claim };
}
function bindDevice() {
  busy($("bind"), async () => {
    const { claim, error } = claimFrom($("claim").value);
    if (error) { toast(error, true); return; }
    const answer = await call("POST", "api/bind", { claim });
    if (!answer.ok) { toast(answer.error, true); return; }
    $("claim").value = "";
    toast("已绑定「" + answer.device.name + "」，小电视几秒后换成你的频道");
    loadDevices(); refresh(); loadTargets();
  });
}

// ======================================================================= 设置：登录的地方

async function loadSessions() {
  let answer;
  try { answer = await call("GET", "api/sessions"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  const rows = $("sessionRows");
  rows.replaceChildren();
  const kinds = { phone: "手机", pc: "电脑", guest: "访客" };
  for (const s of answer.sessions) {
    const notes = [];
    if (s.kind === "guest") notes.push(s.device_name || s.device_id);
    if (s.current) notes.push("这台电脑");
    if (s.via === "recover") notes.push("设备恢复登录");
    else if (s.via === "admin") notes.push("管理员给的链接");
    else if (s.via === "local") notes.push("电脑上的" + BRAND_ZH + "程序");
    const sub = [s.browser, s.ip_prefix || "", "最近 " + when(s.last_seen), "登录 " + when(s.created_at)].filter(Boolean).join(" · ");
    const acts = s.current ? [] : [button("退出", "linkbtn red", async () => {
      try {
        const result = await call("POST", "api/sessions/revoke", { id: s.id });
        if (!result.ok) toast(result.error, true);
      } catch (error) { if (error instanceof SignedOut) signedOut(); }
      loadSessions();
    })];
    const row = listRow(s.current ? "air" : "", (kinds[s.kind] || s.kind) + (notes.length ? " · " + notes.join(" · ") : ""), sub, acts);
    rows.appendChild(row);
  }
  if (!answer.sessions.length) rows.appendChild(emptyRow("没有别的登录"));
}
$("logoutOthers").onclick = () => busy($("logoutOthers"), async () => {
  if (!confirm("退出你在别的手机和电脑上的登录？它们要重新登录才能用。")) return;
  const answer = await call("POST", "api/sessions/revoke", { others: true });
  toast(answer.ok ? "已退出 " + answer.count + " 个登录" : answer.error, !answer.ok);
  loadSessions();
});

// ---------- 设置 → B 站账号（家庭服务器和电脑客户端；接口见 server/relay/bililogin.py） ----------
// 每个人扫码登录自己的 B 站账号。二维码 3 分钟过期；页面每 2.5 秒问一次结果，过期、连续出错或离开设置页就停。

let bili = null, biliQr = null, biliRun = 0, biliLoading = false;
function biliOn() { return !!(data && data.bili && me && me.role !== "guest"); }
function renderBiliGate() {
  renderYtImportGate();
  $("biliBlock").hidden = !biliOn();
  // 有「我的关注」（自动同步）时不用一个个导入了。
  $("biliImportRow").hidden = !biliOn() || feedsOn();
  $("biliFavRow").hidden = !biliOn();   // 收藏夹不受「我的关注」影响：登录了 B 站就能加
  if (biliOn() && route === "settings" && !bili && !biliQr) loadBili();
}
async function loadBili(fresh) {
  if (!biliOn()) { $("biliBlock").hidden = true; return; }
  $("biliBlock").hidden = false;
  if (biliQr) { renderBili(); return; }
  if (biliLoading && !fresh) return;
  biliLoading = true;
  let answer;
  try { answer = await call("GET", "api/bili/account" + (fresh ? "?fresh=1" : "")); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  finally { biliLoading = false; }
  bili = answer;
  renderBili();
}
function biliFace(face, cls) {
  return thumb({ cover: face || "", name: bili && bili.name || "B" }, "f", cls);
}
function renderBili() {
  const box = $("biliBox");
  box.replaceChildren();
  const acts = el("div", "biliacts");
  if (biliQr) {
    $("biliSum").textContent = "扫码登录";
    const wrap = el("div", "biliqr");
    const qrb = el("div", "qrbox");
    qrb.innerHTML = biliQr.svg;
    if (biliQr.state === "expired" || biliQr.stopped) {
      const over = el("div", "over");
      over.append(el("span", "", biliQr.state === "expired" ? "二维码过期" : biliQr.text),
                  button(biliQr.state === "expired" ? "换一个" : "再试一次", "go", () => biliStart()));
      qrb.appendChild(over);
    }
    const side = el("div");
    const ol = el("ol");
    ol.append(el("li", "", "打开手机上的哔哩哔哩 App"), el("li", "", "用 App 里的「扫一扫」扫左边的码"), el("li", "", "在手机上点「确认登录」"));
    const cls = biliQr.state === "scanned" ? " ok" : (biliQr.state === "error" || biliQr.state === "expired") ? " bad" : "";
    side.append(el("p", "bilistate" + cls, biliQr.text), ol, button("取消", "ghost", () => { biliCancel(); renderBili(); }));
    wrap.append(qrb, side);
    box.appendChild(wrap);
    return;
  }
  if (!bili) { box.appendChild(el("p", "hint", "正在读取…")); return; }
  if (!bili.login) {
    $("biliSum").textContent = "没有登录";
    box.appendChild(el("p", "", "没有登录：B 站按游客给清晰度（最高 720P），会员剧集只能试看、放不了。"));
    acts.appendChild(button("扫码登录", "go", () => biliStart()));
  } else {
    $("biliSum").textContent = bili.invalid ? "登录已失效" : bili.vip ? (bili.vip_label || "大会员") : "已登录";
    const who = el("div", "biliwho");
    const text = el("div");
    text.appendChild(el("b", "", bili.name || "（还没取到昵称）"));
    const meta = [bili.vip ? (bili.vip_label || "大会员") : "普通账号"];
    if (bili.level) meta.push("Lv" + bili.level);
    meta.push("电脑上看最高 " + (bili.vip ? "1080P+" : "1080P") + "，小电视 720P");
    text.appendChild(el("span", bili.vip ? "vip" : "", meta.join(" · ")));
    who.append(biliFace(bili.face), text);
    box.appendChild(who);
    if (bili.invalid) {
      box.appendChild(el("p", "bilistate bad", "登录已失效，请重新扫码"));
      acts.append(button("重新扫码", "go", () => biliStart()), button("删除登录信息", "ghost", biliLogout));
    } else {
      acts.append(button("刷新", "ghost", (event) => busy(event.target, () => loadBili(true))),
                  button("退出登录", "ghost", biliLogout));
    }
  }
  box.appendChild(acts);
  if (bili.error) box.appendChild(el("p", "bilistate bad", bili.error));
}
async function biliStart() {
  const run = ++biliRun;
  let answer;
  try { answer = await call("POST", "api/bili/login/start", {}); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (run !== biliRun) return;
  if (!answer.ok) { toast(answer.error, true); return; }
  biliQr = { svg: answer.svg, state: answer.state, text: answer.text, stopped: false };
  renderBili();
  biliPoll(run);
}
function biliCancel() {
  biliRun++;
  biliQr = null;
}
async function biliPoll(run) {
  let errors = 0;
  while (run === biliRun && biliQr) {
    await sleep(2500);
    if (run !== biliRun || !biliQr) return;
    if (route !== "settings" || $("app").hidden) { biliCancel(); return; }
    let answer;
    try { answer = await call("POST", "api/bili/login/poll", {}); }
    catch (error) {
      if (error instanceof SignedOut) { signedOut(); return; }
      answer = { state: "error", text: "网络不通" };
    }
    if (run !== biliRun || !biliQr) return;
    if (answer.state === "done") {
      biliQr = null;
      bili = answer;
      renderBili();
      toast("B 站登录成功" + (answer.name ? "：" + answer.name : ""));
      refresh();
      resetFeeds();
      return;
    }
    biliQr.state = answer.state;
    biliQr.text = answer.text || "";
    if (answer.state === "error") errors++; else errors = 0;
    // 连着三次出错就停下（不一直问），等人点「再试一次」。
    if (answer.state === "expired" || errors >= 3) { biliQr.stopped = true; renderBili(); return; }
    renderBili();
  }
}
async function biliLogout() {
  if (!confirm("退出 B 站登录？这台电脑上存的登录信息会马上删掉，之后按游客的清晰度放。")) return;
  try { bili = await call("POST", "api/bili/logout", {}); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  toast("已退出 B 站登录");
  renderBili();
  refresh();
  resetFeeds();
}

// ---------- UP 主 → 从 B 站导入关注的 UP 主（GET api/bili/followings，POST api/bili/followings/import） ----------

let follow = null;    // { items, picked: Set, q, max, count, total, note }
function followLeft() { return follow ? Math.max(0, follow.max - follow.count) : 0; }
$("biliImport").onclick = openFollow;
async function openFollow() {
  const b = data && data.bili;
  if (!b || !b.login || b.invalid) {
    toast(b && b.invalid ? "B 站登录已失效：先在「设置 → B 站账号」重新扫码" : "先在「设置 → B 站账号」扫码登录 B 站", true);
    location.hash = "#/settings/bili";
    return;
  }
  follow = { items: null, picked: new Set(), q: "", max: 12, count: 0, total: 0, note: "" };
  const q = el("input");
  q.type = "search"; q.placeholder = "在关注里找（名字或签名）"; q.maxLength = 40; q.autocomplete = "off"; q.spellcheck = false;
  q.oninput = () => { follow.q = q.value.trim().toLowerCase(); renderFollow(); };
  const tools = el("div", "followtools");
  tools.append(q, button("全选", "ghost", followAll), button("全不选", "ghost", () => { follow.picked.clear(); renderFollow(); }));
  const sum = el("p", "followsum", "正在取你关注的 UP 主…");
  sum.id = "followSum";
  const list = el("div", "follows");
  list.id = "followList";
  const go2 = button("导入选中的", "go", followImport);
  go2.id = "followGo"; go2.disabled = true;
  const row = el("div", "row");
  row.append(button("关闭", "ghost", closeOverlays), go2);
  modal("从 B 站导入关注的 UP 主", tools, sum, list,
        el("p", "", "最多 12 个 UP 主：每个 UP 主是小电视上的一个台，台名要放进小电视的设置包（大小有限），装不下更多。想换就先删掉几个。每个 UP 主从最新的投稿开始轮播；没有投稿的不会加。"),
        row);
  $("modal").classList.add("bfollow");
  let answer;
  try { answer = await call("GET", "api/bili/followings"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else sum.textContent = "网络不通"; return; }
  if (!follow) return;
  if (!answer.ok) {
    sum.textContent = answer.error || "取不到关注列表";
    if (answer.login === false) refresh();
    return;
  }
  Object.assign(follow, { items: answer.items, max: answer.max, count: answer.count, total: answer.total });
  renderFollow();
}
function followShown() {
  const q = follow.q;
  return follow.items.filter((f) => !q || f.name.toLowerCase().includes(q) || (f.sign || "").toLowerCase().includes(q));
}
function renderFollow() {
  if (!follow || !follow.items) return;
  const list = $("followList");
  list.replaceChildren();
  const shown = followShown();
  if (!follow.items.length) list.appendChild(el("div", "empty-t", "你还没有关注任何 UP 主"));
  else if (!shown.length) list.appendChild(el("div", "empty-t", "没有找到"));
  for (const f of shown) {
    const row = el("label", "frow" + (f.subscribed ? " had" : ""));
    const box = el("input");
    box.type = "checkbox";
    box.checked = f.subscribed || follow.picked.has(f.mid);
    box.disabled = f.subscribed;
    box.onchange = () => {
      if (box.checked && follow.picked.size >= followLeft()) {
        box.checked = false;
        toast(followLeft() ? "最多还能加 " + followLeft() + " 个 UP 主" : "UP 主已经满 12 个了，先删掉几个", true);
        return;
      }
      if (box.checked) follow.picked.add(f.mid); else follow.picked.delete(f.mid);
      followSum();
    };
    const name = el("div", "n", f.name);
    if (f.sign) name.appendChild(el("small", "", f.sign));
    row.append(box, thumb({ cover: f.face || "", name: f.name }, "f"), name, el("span", "tag2", f.subscribed ? "已订阅" : ""));
    list.appendChild(row);
  }
  followSum();
}
function followSum() {
  const had = follow.items.filter((f) => f.subscribed).length;
  $("followSum").textContent = "关注了 " + follow.total + " 个（其中 " + had + " 个已订阅）· UP 主 " + follow.count + " / " + follow.max +
    " · 选了 " + follow.picked.size + " 个，还能加 " + Math.max(0, followLeft() - follow.picked.size) + " 个" + (follow.note ? " · " + follow.note : "");
  $("followGo").disabled = !follow.picked.size;
}
function followAll() {
  if (!follow || !follow.items) return;
  let cut = false;
  for (const f of followShown()) {
    if (f.subscribed || follow.picked.has(f.mid)) continue;
    if (follow.picked.size >= followLeft()) { cut = true; break; }
    follow.picked.add(f.mid);
  }
  if (cut) toast("只选了前 " + followLeft() + " 个：UP 主最多 " + follow.max + " 个", true);
  renderFollow();
}
async function followImport() {
  const btn = $("followGo");
  const mids = Array.from(follow.picked);
  await busy(btn, async () => {
    toast("正在导入 " + mids.length + " 个 UP 主（每个要取一次投稿列表）…");
    const answer = await call("POST", "api/bili/followings/import", { mids });
    if (!follow) return;
    if (!answer.ok) { toast(answer.error, true); return; }
    const added = new Set(answer.added.map((a) => a.mid));
    for (const f of follow.items) if (added.has(f.mid)) f.subscribed = true;
    follow.count += answer.added.length;
    follow.picked.clear();
    const why = answer.skipped.map((x) => x.name + "（" + x.reason + "）");
    follow.note = why.length ? "没加：" + why.slice(0, 4).join("、") + (why.length > 4 ? " 等 " + why.length + " 个" : "") : "";
    toast(answer.added.length ? "导入了 " + answer.added.length + " 个 UP 主" + (why.length ? "，" + why.length + " 个没加" : "")
          : "一个也没加：" + (why[0] || ""), !answer.added.length);
    renderFollow();
    refresh();
    loadHome(true);
  });
}

// ---------- 从 B 站收藏夹加台（P1c；GET api/bili/favorites，POST api/bili/favorites/import，server/relay/bilifav.py） ----------
// 一个收藏夹一个台，按收藏先后从头放。标题是 B 站给的不可信文字：只用 textContent（el）放进页面。

let fav = null;    // { items, picked: Set, max, count }
$("biliFav").onclick = openFav;
async function openFav() {
  const b = data && data.bili;
  if (!b || !b.login || b.invalid) {
    toast(b && b.invalid ? "B 站登录已失效：先在「设置 → B 站账号」重新扫码" : "先在「设置 → B 站账号」扫码登录 B 站", true);
    location.hash = "#/settings/bili";
    return;
  }
  fav = { items: null, picked: new Set(), max: 8, count: 0 };
  const sum = el("p", "followsum", "正在取你的收藏夹…");
  sum.id = "favSum";
  const list = el("div", "follows");
  list.id = "favList";
  const go2 = button("加到小电视", "go", favImport);
  go2.id = "favGo"; go2.disabled = true;
  const row = el("div", "row");
  row.append(button("关闭", "ghost", closeOverlays), go2);
  modal("从 B 站收藏夹加台", sum, list,
        el("p", "", "每个收藏夹是小电视上的一个台，按你收藏的先后从头放，放完再从头；最多 8 个。"), row);
  $("modal").classList.add("bfollow");
  let answer;
  try { answer = await call("GET", "api/bili/favorites"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else sum.textContent = "网络不通"; return; }
  if (!fav) return;
  if (!answer.ok) {
    sum.textContent = answer.error || "取不到收藏夹";
    if (answer.login === false) refresh();
    return;
  }
  Object.assign(fav, { items: answer.items, max: answer.max, count: answer.count });
  renderFav();
}
function renderFav() {
  const list = $("favList"), sum = $("favSum"), go2 = $("favGo");
  if (!fav || !fav.items || !list) return;
  const left = Math.max(0, fav.max - fav.count);
  sum.textContent = fav.items.length
    ? `你有 ${fav.items.length} 个收藏夹；小电视上已有 ${fav.count} / ${fav.max} 个收藏夹台。`
    : "你还没有建收藏夹（或都是空的）。";
  list.replaceChildren(...fav.items.map((f) => {
    if (f.subscribed && f.channel) {
      // 已经是小电视上的台：不打勾，给「移除」（删掉这个台，位子空出来可以再加别的收藏夹）。
      const row = el("div", "frow had");
      row.style.gridTemplateColumns = "22px minmax(0, 1fr) auto auto";
      const drop = button("移除", "linkbtn red", () => favRemove(f));
      drop.setAttribute("aria-label", "从小电视上移除「" + f.title + "」");
      row.append(el("span"), el("div", "n", f.title), el("span", "tag2", "已在小电视上 · " + f.channel.toUpperCase()), drop);
      return row;
    }
    const row = el("label", "frow" + (f.subscribed ? " had" : ""));
    row.style.gridTemplateColumns = "22px minmax(0, 1fr) auto";
    const tick = el("input");
    tick.type = "checkbox";
    tick.checked = f.subscribed || fav.picked.has(f.id);
    tick.disabled = f.subscribed || f.count === 0 || (!fav.picked.has(f.id) && fav.picked.size >= left);
    tick.onchange = () => { if (tick.checked) fav.picked.add(f.id); else fav.picked.delete(f.id); renderFav(); };
    const name = el("div", "n", f.title);
    row.append(tick, name, el("span", "tag2", f.subscribed ? "已在小电视上" : f.count === 0 ? "空的" : `${f.count} 个视频`));
    return row;
  }));
  go2.disabled = fav.picked.size === 0;
}
async function favRemove(f) {
  if (!confirm("删除「" + f.title + "」这个台？看到哪里也会忘掉；以后可以再加。")) return;
  let answer;
  try { answer = await call("DELETE", "api/creators/" + f.channel); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer.ok) { toast(answer.error || "没删成", true); return; }
  toast("删掉了「" + f.title + "」");
  if (fav && fav.items) {
    Object.assign(f, { subscribed: false });
    delete f.channel;
    fav.count = Math.max(0, fav.count - 1);
    renderFav();
  }
  refresh();
  loadHome(true);
}
async function favImport() {
  const go2 = $("favGo");
  const ids = [...fav.picked];
  await busy(go2, async () => {
    const answer = await call("POST", "api/bili/favorites/import", { ids });
    if (!answer.ok) throw new Error(answer.error || "没加上");
    const skipped = answer.skipped.map((s) => `${s.title}：${s.reason}`).join("；");
    toast(answer.added.length ? `加了 ${answer.added.length} 个台${skipped ? "（" + skipped + "）" : ""}` : skipped || "没有可加的",
          !answer.added.length);
    closeOverlays();
    refresh();
  });
}

// ---------- 设置 → YouTube（家庭服务器和电脑客户端的管理员；接口见 server/relay/ytsettings.py） ----------

let yt = null, ytEdited = false, ytPoll = 0;
const YT_MODES = { off: "关闭", local: "本机", node: "自己的节点" };

async function loadYouTube() {
  if (!me || me.role !== "admin" || liteOff("youtube", EDITION)) return;   // 精简版没有 YouTube（接口 410）
  let answer;
  try { answer = await call("GET", "api/youtube/settings"); }
  catch (error) { $("ytLocal").hidden = true; return; }   // 云端没有这个接口（404）
  if (!answer.ok) return;
  yt = answer;
  renderYouTube();
}

function ytMode() {
  const picked = qs("input[name=ytMode]:checked");
  return picked ? picked.value : "off";
}

function renderYouTube() {
  if (!yt) return;
  $("ytLocal").hidden = false;
  $("ytBlock").hidden = true;
  if (!ytEdited) {
    for (const r of qsa("input[name=ytMode]")) r.checked = r.value === yt.mode;
    $("ytProxy").value = yt.proxy || "";
  }
  $("ytConfigError").hidden = !yt.config_error;
  $("ytConfigError").textContent = yt.config_error ? "config.toml 有错：" + yt.config_error : "";
  const health = { ok: "正常", login: "要求登录（导入或更新 cookies）", error: "上次出错了", unknown: "还没用过", unreachable: "没有响应" }[yt.health] || "";
  $("ytRun").textContent = "现在：" + (YT_MODES[yt.running] || yt.running) + (yt.running !== "off" && health ? " · " + health : "")
    + (yt.running !== yt.mode ? "（正在换成「" + (YT_MODES[yt.mode] || yt.mode) + "」）" : "");
  const mode = ytMode();
  $("ytProxyBox").hidden = mode !== "local";
  $("ytParts").hidden = mode !== "local";
  $("ytCookiesBox").hidden = mode !== "local";
  const c = yt.components;
  let line;
  if (!c.supported) line = "这台电脑的系统没有官方的 deno，本机模式用不了；可以用「自己的节点」。";
  else if (c.state === "working") line = "正在下载 " + (c.what || "") + (c.total ? "：" + Math.floor(c.done / c.total * 100) + "%（" + (c.done / 1e6).toFixed(1) + " / " + (c.total / 1e6).toFixed(1) + " MB）" : c.done ? "：" + (c.done / 1e6).toFixed(1) + " MB" : "…");
  else if (c.ready) line = "已安装：yt-dlp " + c.ytdlp + "，deno " + c.deno + (c.update ? "。有新版 yt-dlp " + c.latest + "，点「更新 yt-dlp」" : c.latest ? "（已是最新）" : "");
  else line = "还没安装" + (yt.mode === "local" ? "：点「安装」（经上面的代理下载）" : "");
  if (c.state === "failed" && c.error) line += "。上次失败：" + c.error;
  // yt-dlp 自动更新（server/relay/ytupdate.py）：每天查一次、解析失败像是 yt-dlp 跟不上时马上查。
  const au = yt.autoupdate;
  if (au && c.ready) line += au.enabled ? "。自动更新：每天检查一次" + (au.last ? "，上次：" + au.last + (au.last_at ? "（" + when(au.last_at) + "）" : "") : "")
    : "。自动更新：" + au.reason;
  $("ytPartsState").textContent = line;
  $("ytPartsState").style.color = c.state === "failed" ? "var(--bad)" : "";
  $("ytInstall").hidden = !c.supported || c.ready;
  $("ytUpdate").hidden = !c.ready;
  $("ytCheck").hidden = !c.ready;
  for (const b of [$("ytInstall"), $("ytUpdate"), $("ytCheck")]) b.disabled = c.state === "working";
  const k = yt.cookies;
  $("ytCookiesState").textContent = k.present ? "已导入（" + k.count + " 条，YouTube 域名，" + when(k.updated) + "）" : "没有导入";
  // YouTube 要求登录：最上面一直挂着一条，说清楚怎么办（重新导入 cookies 之后点「测试」，好了它就消失）。
  const login = yt.running === "local" && yt.health === "login";
  $("ytAlert").hidden = !login;
  if (login) {
    $("ytAlertTitle").textContent = k.present ? "YouTube 要求重新登录：导入的 cookies 失效了" : "YouTube 要求登录才肯回答";
    $("ytAlertText").textContent = (k.present ? "在浏览器无痕窗口里重新登录小号、打开 YouTube，导出 cookies.txt，在下面点「导入 cookies.txt」（或「从浏览器读取」），再点「测试」。"
      : "在下面导入一个小号的 cookies.txt（或「从浏览器读取」），再点「测试」。")
      + "cookies 刚换过还这样，多半是 YouTube 改了：yt-dlp 每天会自动检查更新，也可以点「检查更新」。";
  }
  $("notice").hidden = $("notice").hidden || (route === "settings" && setTab === "youtube" && login);
  $("ytCookiesDelete").hidden = !k.present;
  if (mode === "local" && route === "settings" && !ytBrowsers && !ytBrowserLoading) loadBrowsers();
  renderYtImportGate();
  clearTimeout(ytPoll);
  if (c.state === "working" || yt.running !== yt.mode) ytPoll = setTimeout(() => { if (route === "settings") loadYouTube(); }, 1500);
}
for (const r of qsa("input[name=ytMode]")) r.onchange = () => { ytEdited = true; renderYouTube(); };
$("ytProxy").oninput = () => { ytEdited = true; };

$("ytDetect").onclick = () => busy($("ytDetect"), async () => {
  const answer = await call("POST", "api/youtube/detect", {});
  if (answer.proxy) { $("ytProxy").value = answer.proxy; ytEdited = true; }
  $("ytDetected").textContent = answer.message || answer.error || "";
});

$("ytSave").onclick = () => busy($("ytSave"), async () => {
  const answer = await call("POST", "api/youtube/settings", { mode: ytMode(), proxy: $("ytProxy").value.trim() });
  if (!answer.ok) { toast(answer.error, true); return; }
  ytEdited = false;
  $("ytTestResult").textContent = "";
  toast(!answer.changed ? "没有改动" : answer.restart ? "已保存，正在重启 YouTube 和遥控服务（几秒钟）" : "已保存，几秒后生效");
  if (answer.changed) await ytAfterSave();
});

// 保存后服务会重启几秒：一直问到能回答为止（最多 30 秒）。
async function ytAfterSave() {
  for (let i = 0; i < 20; i++) {
    await sleep(1500);
    try {
      const answer = await call("GET", "api/youtube/settings");
      if (answer.ok) { yt = answer; renderYouTube(); if (answer.running === answer.mode) { refresh(); return; } }
    } catch (error) { if (error instanceof SignedOut) { signedOut(); return; } }
  }
}

$("ytTest").onclick = () => busy($("ytTest"), async () => {
  $("ytTestResult").style.color = "";
  $("ytTestResult").textContent = ytEdited ? "改动还没保存：先点「保存」，测试的是正在用的设置。" : "正在测试（解析一个公开的测试视频，最多 1 分钟）…";
  if (ytEdited) return;
  const answer = await call("POST", "api/youtube/test", {});
  $("ytTestResult").style.color = answer.ok ? "var(--ok)" : "var(--bad)";
  $("ytTestResult").textContent = answer.message || answer.error || "";
  loadYouTube();
});

async function ytParts(action, btn) {
  await busy(btn, async () => {
    const answer = await call("POST", "api/youtube/components", { action, mirror: $("ytMirror").value.trim() });
    if (!answer.ok) { toast(answer.error, true); return; }
    if (action === "check") toast(answer.update ? "有新版 yt-dlp：" + answer.latest : "yt-dlp " + answer.current + " 已是最新");
    if (answer.components && yt) { yt.components = answer.components; renderYouTube(); }
    loadYouTube();
  });
}
$("ytInstall").onclick = () => ytParts("install", $("ytInstall"));
$("ytUpdate").onclick = () => ytParts("update", $("ytUpdate"));
$("ytCheck").onclick = () => ytParts("check", $("ytCheck"));

// cookies.txt：只把 youtube.com、google.com 的行发给服务器（别的网站的 cookies 不离开这台电脑）。
$("ytCookiesPick").onclick = () => $("ytCookiesFile").click();
$("ytCookiesFile").onchange = () => {
  const file = $("ytCookiesFile").files[0];
  $("ytCookiesFile").value = "";
  if (!file) return;
  if (file.size > 20 * 1024 * 1024) { toast("文件太大了", true); return; }
  const reader = new FileReader();
  reader.onload = () => busy($("ytCookiesPick"), async () => {
    const keep = /(^|\.)(youtube|google)\.com$/i;
    const lines = String(reader.result).split(/\r?\n/).filter((line) => {
      const domain = line.replace(/^#HttpOnly_/, "").split("\t")[0];
      return (line.startsWith("#HttpOnly_") || !line.startsWith("#")) && line.split("\t").length === 7 && keep.test(domain.replace(/^\./, ""));
    });
    if (!lines.length) { toast("文件里没有 youtube.com 的 cookies（要 Netscape 格式的 cookies.txt）", true); return; }
    const text = "# Netscape HTTP Cookie File\n" + lines.join("\n") + "\n";
    if (text.length > 48 * 1024) { toast("YouTube 的 cookies 太多了：只导出 youtube.com 再试", true); return; }
    const answer = await call("POST", "api/youtube/cookies", { text });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已导入（" + answer.cookies.count + " 条，YouTube 域名）");
    if (yt) { yt.cookies = answer.cookies; renderYouTube(); }
  });
  reader.onerror = () => toast("读不了这个文件", true);
  reader.readAsText(file);
};
$("ytCookiesDelete").onclick = () => busy($("ytCookiesDelete"), async () => {
  if (!confirm("删除导入的 YouTube cookies？")) return;
  const answer = await call("POST", "api/youtube/cookies/delete", {});
  if (answer.ok && yt) { yt.cookies = answer.cookies; renderYouTube(); toast("已删除"); }
});

// ---------- 设置 → YouTube → 从浏览器读取（只在这台电脑上打开时有；接口见 server/relay/ytaccount.py） ----------
// 服务器只对「在运行它的这台电脑上直接打开」的电脑版回答（经隧道、局域网打开时 404），所以 404 就整块藏起来。
// 读取在服务器的后台做（macOS 的钥匙串窗口要等人点）：页面每 1.5 秒问一次结果。

let ytBrowsers = null, ytBrowserLoading = false, ytBrowserPick = "", ytBrowserPoll = 0;
const YT_BROWSER_NOTES = {
  mac: "macOS：读 Chrome、Edge、Brave 时会弹出钥匙串窗口，询问能否使用「Chrome Safe Storage」（Edge、Brave 是它们自己的名字）：输入这台 Mac 的登录密码，点「允许」。读 Safari 要先在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」里打开「小鼠电视」（RooTV），再退出、重新打开小鼠电视。",
  windows: "Windows：先完全退出要读的浏览器（开着时 cookies 文件被锁住）。新版 Chrome、Edge 的 cookies 只有浏览器自己能解开，读不了时换 Firefox，或用「导入 cookies.txt」。",
  linux: "Linux：Chrome、Edge、Brave 的 cookies 用系统钥匙环加密，可能要求解锁钥匙环。",
};
async function loadBrowsers() {
  if (!me || me.role !== "admin") return;
  ytBrowserLoading = true;
  let answer;
  try { answer = await call("GET", "api/youtube/browsers"); }
  catch (error) { $("ytBrowserBox").hidden = true; ytBrowsers = { hidden: true }; return; }  // 不是在这台电脑上打开的（404）
  finally { ytBrowserLoading = false; }
  if (!answer.ok) return;
  ytBrowsers = answer;
  renderBrowsers();
}
function renderBrowsers() {
  const a = ytBrowsers;
  if (!a || a.hidden) { $("ytBrowserBox").hidden = true; return; }
  $("ytBrowserBox").hidden = false;
  const box = $("ytBrowsers");
  box.replaceChildren();
  if (!a.browsers.some((b) => b.id === ytBrowserPick)) ytBrowserPick = a.browsers.length ? a.browsers[0].id : "";
  for (const b of a.browsers) {
    const btn = button(b.name, "", () => { ytBrowserPick = b.id; renderBrowsers(); });
    btn.setAttribute("aria-pressed", String(b.id === ytBrowserPick));
    box.appendChild(btn);
  }
  const chosen = a.browsers.find((b) => b.id === ytBrowserPick);
  const sel = $("ytProfile");
  const keep = sel.dataset.browser === ytBrowserPick ? sel.value : "";
  sel.replaceChildren();
  for (const p of (chosen && chosen.profiles) || []) {
    const o = el("option", "", p.name + (p.account ? " · " + p.account : ""));
    o.value = p.id;
    sel.appendChild(o);
  }
  if (keep && [...sel.options].some((o) => o.value === keep)) sel.value = keep;
  sel.dataset.browser = ytBrowserPick;
  sel.hidden = !chosen || !chosen.profiles.length;
  const working = a.job && a.job.state === "working";
  $("ytBrowserRead").disabled = !chosen || working || !a.ytdlp;
  $("ytBrowserRead").textContent = chosen ? "读取 " + chosen.name + " 里的 YouTube 登录" : "读取";
  let note = YT_BROWSER_NOTES[a.system] || "";
  if (!a.browsers.length) note = "这台电脑上没有找到 Chrome、Edge、Firefox、Safari 或 Brave。" ;
  else if (!a.ytdlp) note = "读取要用到 YouTube 组件里的 yt-dlp：先在上面点「安装」。" + note;
  $("ytBrowserNote").textContent = note + " 只存 youtube.com 和 google.com 的 cookies，别的网站的不会留下。";
  const j = a.job || {}, st = $("ytBrowserState");
  st.className = j.state === "failed" ? "bad" : j.state === "done" ? "ok" : "";
  const what = (j.browser_name || "") + (j.profile_name ? "「" + j.profile_name + "」" : "");
  if (j.state === "working") st.textContent = "正在读取 " + what + "…" + (a.system === "mac" && j.browser !== "safari" && j.browser !== "firefox" ? "弹出钥匙串窗口时点「允许」。" : "");
  else if (j.state === "done") st.textContent = "已读取（" + j.count + " 条，YouTube 域名）· " + (j.account ? "账号：" + j.account : "浏览器配置：" + (what || "—")) + " · " + when(j.at);
  else if (j.state === "failed") st.textContent = j.message || "读取失败";
  else st.textContent = "";
  clearTimeout(ytBrowserPoll);
  if (working) ytBrowserPoll = setTimeout(pollBrowsers, 1500);
}
async function pollBrowsers() {
  if (route !== "settings") return;
  const before = ytBrowsers && ytBrowsers.job ? ytBrowsers.job.state : "";
  await loadBrowsers();
  if (before === "working" && ytBrowsers && ytBrowsers.job && ytBrowsers.job.state !== "working") {
    if (ytBrowsers.job.state === "done") toast("已读取 YouTube 登录（" + ytBrowsers.job.count + " 条）");
    loadYouTube();
  }
}
$("ytBrowserRead").onclick = () => busy($("ytBrowserRead"), async () => {
  const chosen = ytBrowsers && ytBrowsers.browsers.find((b) => b.id === ytBrowserPick);
  if (!chosen) return;
  const profile = chosen.profiles.length ? $("ytProfile").value : "";
  const p = chosen.profiles.find((x) => x.id === profile);
  const who = chosen.name + (p ? "「" + p.name + "」" + (p.account ? "（" + p.account + "）" : "") : "");
  if (!confirm("从 " + who + " 读取 YouTube 登录？\n\n会读取这个浏览器里当前登录的账号，通常是你的主账号。建议专门建一个只登录小号的浏览器配置，再选它。\n\n只保存 youtube.com 和 google.com 的 cookies，替换现在的 cookies。")) return;
  const answer = await call("POST", "api/youtube/browsers/read", { browser: chosen.id, profile });
  if (!answer.ok) { toast(answer.error, true); return; }
  ytBrowsers.job = answer.job;
  renderBrowsers();
});

// ---------- UP 主 → 从 YouTube 导入订阅的频道（管理员、本机模式、有 cookies；接口见 server/relay/ytaccount.py） ----------
// 订阅列表要服务器跑一次 yt-dlp（几秒到一两分钟），导入时每个频道再跑一次：都在后台做，页面每 2 秒问一次。

let ysub = null, ysubPoll = 0;   // { items, picked: Set, q, max, count, total, note, importing }
function ytImportOn() { return !!(data && data.youtube && data.youtube.kind === "local" && me && me.role === "admin"); }
function renderYtImportGate() {
  const on = ytImportOn() && !feedsOn();
  $("ytImportRow").hidden = !on;
  if (!on) return;
  if (!yt && route === "up" && !ytImportAsked) { ytImportAsked = true; loadYouTube(); }
  const cookies = !!(yt && yt.cookies && yt.cookies.present);
  $("ytImport").disabled = !cookies;
  $("ytImportWhy").textContent = !yt ? "" : cookies ? "" : "先在「设置 → YouTube」导入 cookies 或从浏览器读取登录";
}
let ytImportAsked = false;
function ysubLeft() { return ysub ? Math.max(0, ysub.max - ysub.count) : 0; }
$("ytImport").onclick = openYsub;
function ytFans(n) { return n >= 10000 ? (n / 10000).toFixed(n >= 100000 ? 0 : 1) + " 万订阅" : n ? n + " 订阅" : ""; }
async function openYsub() {
  ysub = { items: null, picked: new Set(), q: "", max: 12, count: 0, total: 0, note: "", importing: false };
  const q = el("input");
  q.type = "search"; q.placeholder = "在订阅里找（频道名或 @）"; q.maxLength = 40; q.autocomplete = "off"; q.spellcheck = false;
  q.oninput = () => { if (ysub) { ysub.q = q.value.trim().toLowerCase(); renderYsub(); } };
  const tools = el("div", "followtools");
  tools.append(q, button("全选", "ghost", ysubAll), button("全不选", "ghost", () => { if (ysub) { ysub.picked.clear(); renderYsub(); } }));
  const sum = el("p", "followsum", "正在取你在 YouTube 订阅的频道（要跑一次 yt-dlp，订阅多时要一两分钟）…");
  sum.id = "ysubSum";
  const list = el("div", "follows");
  list.id = "ysubList";
  const go2 = button("导入选中的", "go", ysubImport);
  go2.id = "ysubGo"; go2.disabled = true;
  const row = el("div", "row");
  row.append(button("关闭", "ghost", closeOverlays), go2);
  modal("从 YouTube 导入订阅的频道", tools, sum, list,
        el("p", "", "订阅列表来自「设置 → YouTube」里的 cookies 那个账号。最多 12 个 UP 主（YouTube 频道也算）：每个是小电视上的一个台，台名要放进小电视的设置包（大小有限）。每个频道从最新的视频开始轮播；没有视频的不会加。导入时每个频道要取一次视频列表（十几秒）。"),
        row);
  $("modal").classList.add("bfollow");
  await ysubLoad(false);
}
async function ysubLoad(fresh) {
  const mine = ysub;
  for (let i = 0; i < 150 && ysub === mine; i++) {
    let answer;
    try { answer = await call("GET", "api/youtube/subscriptions" + (fresh && !i ? "?fresh=1" : "")); }
    catch (error) { if (error instanceof SignedOut) signedOut(); else if ($("ysubSum")) $("ysubSum").textContent = "网络不通"; return; }
    if (ysub !== mine) return;
    if (!answer.ok) { $("ysubSum").textContent = answer.error || "取不到订阅列表"; if (answer.login === false) refresh(); return; }
    if (answer.state === "ready") {
      Object.assign(ysub, { items: answer.items, max: answer.max, count: answer.count, total: answer.total });
      renderYsub();
      return;
    }
    await sleep(2000);
  }
}
function ysubShown() {
  const q = ysub.q;
  return ysub.items.filter((f) => !q || f.name.toLowerCase().includes(q) || (f.handle || "").toLowerCase().includes(q));
}
function renderYsub() {
  if (!ysub || !ysub.items) return;
  const list = $("ysubList");
  list.replaceChildren();
  const shown = ysubShown();
  if (!ysub.items.length) list.appendChild(el("div", "empty-t", "这个账号没有订阅任何频道"));
  else if (!shown.length) list.appendChild(el("div", "empty-t", "没有找到"));
  for (const f of shown.slice(0, 500)) {
    const row = el("label", "frow" + (f.subscribed ? " had" : ""));
    const box = el("input");
    box.type = "checkbox";
    box.checked = f.subscribed || ysub.picked.has(f.id);
    box.disabled = f.subscribed || ysub.importing;
    box.onchange = () => {
      if (box.checked && ysub.picked.size >= ysubLeft()) {
        box.checked = false;
        toast(ysubLeft() ? "最多还能加 " + ysubLeft() + " 个 UP 主" : "UP 主已经满 12 个了，先删掉几个", true);
        return;
      }
      if (box.checked) ysub.picked.add(f.id); else ysub.picked.delete(f.id);
      ysubSum();
    };
    const name = el("div", "n", f.name);
    const sub = [f.handle, ytFans(f.fans)].filter(Boolean).join(" · ");
    if (sub) name.appendChild(el("small", "", sub));
    row.append(box, thumb({ cover: "", name: f.name }, "f"), name, el("span", "tag2", f.subscribed ? "已订阅" : ""));
    list.appendChild(row);
  }
  ysubSum();
}
function ysubSum() {
  const had = ysub.items.filter((f) => f.subscribed).length;
  $("ysubSum").textContent = "订阅了 " + ysub.total + " 个频道（其中 " + had + " 个已订阅）· UP 主 " + ysub.count + " / " + ysub.max +
    " · 选了 " + ysub.picked.size + " 个，还能加 " + Math.max(0, ysubLeft() - ysub.picked.size) + " 个" + (ysub.note ? " · " + ysub.note : "");
  $("ysubGo").disabled = !ysub.picked.size || ysub.importing;
}
function ysubAll() {
  if (!ysub || !ysub.items || ysub.importing) return;
  let cut = false;
  for (const f of ysubShown()) {
    if (f.subscribed || ysub.picked.has(f.id)) continue;
    if (ysub.picked.size >= ysubLeft()) { cut = true; break; }
    ysub.picked.add(f.id);
  }
  if (cut) toast("只选了前 " + ysubLeft() + " 个：UP 主最多 " + ysub.max + " 个", true);
  renderYsub();
}
async function ysubImport() {
  if (!ysub || ysub.importing) return;
  const ids = Array.from(ysub.picked);
  let answer;
  try { answer = await call("POST", "api/youtube/subscriptions/import", { ids }); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (!answer.ok) { toast(answer.error, true); return; }
  ysub.importing = true;
  renderYsub();
  ysubProgress(answer.job);
}
function ysubProgress(job) {
  if (!ysub) return;
  if (job.state === "working") {
    ysub.note = "正在导入 " + (job.done + 1 > job.total ? job.total : job.done + 1) + " / " + job.total + (job.current ? "：" + job.current : "") + "…";
    ysubSum();
    clearTimeout(ysubPoll);
    ysubPoll = setTimeout(async () => {
      let next;
      try { next = await call("GET", "api/youtube/subscriptions/import"); }
      catch (error) { if (error instanceof SignedOut) signedOut(); return; }
      if (next.ok) ysubProgress(next.job);
    }, 2000);
    return;
  }
  const added = new Set(job.added.map((a) => a.id));
  for (const f of ysub.items) if (added.has(f.id)) f.subscribed = true;
  ysub.count += job.added.length;
  ysub.picked.clear();
  ysub.importing = false;
  const why = job.skipped.map((x) => x.name + "（" + x.reason + "）");
  ysub.note = why.length ? "没加：" + why.slice(0, 4).join("、") + (why.length > 4 ? " 等 " + why.length + " 个" : "") : "";
  toast(job.error ? job.error : job.added.length ? "导入了 " + job.added.length + " 个频道" + (why.length ? "，" + why.length + " 个没加" : "")
        : "一个也没加：" + (why[0] || ""), !job.added.length || !!job.error);
  renderYsub();
  refresh();
  loadHome(true);
}

// ---------- 让手机登录 & 局域网一键重连审批 ----------
let phoneRun = 0;
async function phoneLink() {
  let answer;
  try { answer = await call("POST", "api/phone-link", {}); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer.ok) { toast(answer.error, true); return; }
  const run = ++phoneRun;
  const box = el("div", "qrbox");
  box.innerHTML = answer.svg;   // 服务器画的二维码，只有数字和固定颜色
  const state = el("p", "", "5 分钟内有效，只能用一次。");
  const urls = el("div", "pqr-urls");
  const friendly = answer.friendly_url || (data && data.friendly_url) || "";
  const makeUrlRow = (label, url) => {
    const r = el("div", "pqr-url");
    r.append(el("span", "", label), el("code", "", url), button("复制", "ghost sm", () => copyText(url)));
    return r;
  };
  if (friendly) urls.appendChild(makeUrlRow("固定域名", friendly));
  urls.appendChild(makeUrlRow("局域网码页", answer.typed));
  const how = [el("p", "", "用手机相机扫这个二维码，点「在这台手机上登录」即可使用；添加到主屏幕后点图标直达。"),
               urls, el("p", "", "扫不了的话，在手机浏览器打开上面的地址，输入 8 位登录码："), el("div", "pcode", answer.code)];
  const finish = (text, live) => {
    for (const node of [box, ...how]) node.hidden = true;
    box.replaceChildren();
    state.className = live ? "live" : "";
    state.textContent = text;
  };
  const row = el("div", "row");
  row.append(button("刷新二维码", "ghost", () => phoneLink()), button("关闭", "go", closeOverlays));
  modal("手机遥控 · 扫码即连", box, ...how, state, el("p", "", "只给你自己的手机用：有这个码的人能以你的身份登录。"), row);
  const until = Date.now() + answer.ttl * 1000;
  while (run === phoneRun && !$("modal").hidden) {
    await sleep(2000);
    if (run !== phoneRun || $("modal").hidden) return;
    let status;
    try { status = await call("GET", "api/phone-link/status?poll=" + encodeURIComponent(answer.poll)); }
    catch (error) { if (error instanceof SignedOut) { signedOut(); return; } continue; }
    if (status.state === "used") {
      finish("手机已经连上了（" + status.phone + (status.network ? "，" + status.network : "") + "）。", true);
      toast("手机已连上（" + status.phone + "）");
      loadTargets();
      targetSessionsAt = 0;
      if (route === "settings") loadSessions();
      setTimeout(() => { if (run === phoneRun && !$("modal").hidden) closeOverlays(); }, 1000);
      return;
    }
    if (status.state === "expired" || Date.now() > until) {
      finish("过期了。需要的话点「刷新二维码」。", false);
      return;
    }
  }
}
$("phoneLink1").onclick = phoneLink;
$("phoneLink2").onclick = phoneLink;

const lanAuth = { items: [], timer: 0, off: false };
function stopLanAuth() {
  clearTimeout(lanAuth.timer);
  lanAuth.timer = 0;
  lanAuth.items = [];
  const bar = $("lanAuthBar");
  if (bar) { bar.hidden = true; bar.replaceChildren(); }
}
function startLanAuth() {
  lanAuth.off = false;
  clearTimeout(lanAuth.timer);
  if (!me || isGuest()) return;
  pollLanAuth();
}
function renderLanAuth() {
  const bar = $("lanAuthBar");
  if (!bar) return;
  if (!lanAuth.items.length || !me || isGuest()) {
    bar.hidden = true;
    bar.replaceChildren();
    return;
  }
  bar.hidden = false;
  bar.innerHTML = `<b>有手机请求连接家里的小鼠电视</b>` + lanAuth.items.map((item) => `
    <div class="lanauth-row">
      <span class="lcode">${esc(item.code)}</span>
      <span class="ltx"><b>${esc(item.device || "手机")}</b><small>来自 ${esc(item.ip || "局域网")} · ${Math.max(1, Math.round((item.expires_in || 0) / 60))} 分钟内有效</small></span>
      <span class="lacts">
        <button type="button" class="btn pri sm" data-lanaccept="${esc(item.req_id)}">允许连接</button>
        <button type="button" class="ghost sm" data-landeny="${esc(item.req_id)}">拒绝</button>
      </span>
    </div>`).join("");
}
async function pollLanAuth() {
  clearTimeout(lanAuth.timer);
  if (lanAuth.off || !me || isGuest()) return;
  if (!$("app").hidden && !document.hidden) {
    try {
      const resp = await fetch("api/lan-auth/pending", { credentials: "same-origin", cache: "no-store" });
      if (resp.status === 404) { lanAuth.off = true; stopLanAuth(); return; }
      if (resp.ok) {
        const ans = await resp.json();
        if (ans && ans.ok) { lanAuth.items = ans.items || []; renderLanAuth(); }
      }
    } catch (e) { /* ignore transient error */ }
  }
  lanAuth.timer = setTimeout(pollLanAuth, 4000);
}
$("lanAuthBar").addEventListener("click", async (event) => {
  const btn = event.target.closest("button");
  if (!btn) return;
  const acceptId = btn.dataset.lanaccept, denyId = btn.dataset.landeny;
  const reqId = acceptId || denyId;
  if (!reqId) return;
  btn.disabled = true;
  try {
    const ans = await call("POST", "api/lan-auth/decide", { req_id: reqId, accept: !!acceptId });
    if (!ans || !ans.ok) toast((ans && ans.error) || "操作没成功", true);
    else toast(acceptId ? "已允许这台手机连接" : "已拒绝请求");
    lanAuth.items = lanAuth.items.filter((x) => x.req_id !== reqId);
    renderLanAuth();
    if (route === "settings") loadSessions();
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
    else toast("网络不通", true);
  }
});

// ======================================================================= 自己账号的几排、我的关注
// 接口见 server/relay/accountfeeds.py、follows.py：家庭服务器和电脑客户端才有（/api/state 的 feeds），云端没有，
// 这里也就什么都不显示。每一排单独去问（GET api/feeds/row），不挡首页；YouTube 要十几秒，先显示「正在加载」。

let feedsInfo = null, feedsAt = 0;   // GET api/feeds：有哪几排、能不能用、设置
const feedRows = {};                 // 排 id → GET api/feeds/row 的回答
const feedShelfExtra = {};           // 排 id → { items, page, cursor, busy, done }（首页横向货架下拉/右滑加载更多）
const FEED_PAGED_KIND = {
  updates: "updates",
  bili_history: "bili_hist",
  bili_rec: "bili_rec",
  yt_history: "yt_hist",
  yt_rec: "yt_rec",
};
function feedRowItems(rid) {
  const base = (feedRows[rid] && feedRows[rid].items) || [];
  const ex = (feedShelfExtra[rid] && feedShelfExtra[rid].items) || [];
  if (!ex.length) return base;
  const seen = new Set(base.map((x) => x.id));
  return base.concat(ex.filter((x) => !seen.has(x.id)));
}
async function fetchFeedPage(kind, opts) {
  const o = opts || {};
  const page = Math.max(1, Number(o.page) || 1);
  const fresh = !!o.fresh;
  if (kind === "bili_hist") {
    const q = new URLSearchParams();
    if (!fresh && o.cursor) {
      q.set("max", o.cursor.max);
      q.set("view_at", o.cursor.view_at);
      if (o.cursor.business) q.set("business", o.cursor.business);
    } else if (fresh) {
      q.set("fresh", "1");
    }
    const qs2 = q.toString();
    return call("GET", "api/feeds/history" + (qs2 ? "?" + qs2 : ""));
  }
  if (kind === "yt_hist") {
    const q = new URLSearchParams({ site: "youtube", page: String(page) });
    if (fresh) q.set("fresh", "1");
    return call("GET", "api/feeds/history?" + q.toString());
  }
  const site = kind === "bili_rec" ? "bilibili" : kind === "yt_rec" ? "youtube" : "updates";
  const q = new URLSearchParams({ site, page: String(page) });
  if (fresh) q.set("fresh", "1");
  return call("GET", "api/feeds/page?" + q.toString());
}
let feedRowsAt = 0, feedTimer = 0, feedTries = 0;
const FEED_SUB = { updates: "关注的 UP 主新发的，新的在前", bili_history: "接着上次看到的地方", bili_rec: "B 站首页给你的推荐",
                   yt_history: "YouTube 上看过的", yt_rec: "YouTube 首页给你的推荐" };
// 登录、退出 B 站以后：几排和关注列表都重新问（服务器那边已经开始同步关注）。
function resetFeeds() {
  for (const id of Object.keys(feedRows)) delete feedRows[id];
  for (const id of Object.keys(feedShelfExtra)) delete feedShelfExtra[id];
  feedsInfo = null; feedsAt = 0; feedRowsAt = 0; fw = null;
  setTimeout(() => { loadFeeds(true); if (route === "up") loadFollows(); }, 600);
}
function feedsOn() { return !!(data && data.feeds && me && !isGuest()); }
async function loadFeeds(force) {
  if (!feedsOn()) return;
  if (!force && feedsInfo && Date.now() - feedsAt < 60000) { loadFeedRows(false); return; }
  feedsAt = Date.now();
  let answer;
  try { answer = await call("GET", "api/feeds"); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer || !answer.ok) return;
  const changed = JSON.stringify(feedsInfo) !== JSON.stringify(answer);
  feedsInfo = answer;
  applyFeedSettings();
  if (changed) { renderTop(); renderVideoPlatBar(route); if (isM()) renderMe(); }
  if (changed && route === "home") renderHome();
  loadFeedRows(force);
}
async function loadFeedRows(force) {
  if (!feedsInfo || (!force && Date.now() - feedRowsAt < 60000)) return;
  feedRowsAt = Date.now();
  await Promise.all(feedsInfo.rows.filter((r) => r.state === "ready").map((r) => loadFeedRow(r.id)));
  feedTries = 0;
  scheduleFeeds();
}
async function loadFeedRow(id, fresh) {
  let answer;
  try { answer = await call("GET", "api/feeds/row?id=" + encodeURIComponent(id) + (fresh ? "&fresh=1" : "")); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer || !answer.ok) return;
  const before = JSON.stringify(feedRows[id] || null);
  feedRows[id] = answer;
  if (before !== JSON.stringify(answer) && route === "home") renderHome();
}
const feedWaiting = (id) => feedRows[id] && (feedRows[id].loading || feedRows[id].state === "loading");
// 还在加载的（YouTube）：每 3 秒再问一次，最多两分钟。离开首页就停。
function scheduleFeeds() {
  clearTimeout(feedTimer);
  const ids = Object.keys(feedRows).filter(feedWaiting);
  if (!ids.length || ++feedTries > 40) return;
  feedTimer = setTimeout(async () => {
    if (route !== "home" || document.hidden) return;
    await Promise.all(ids.map((id) => loadFeedRow(id)));
    scheduleFeeds();
  }, 3000);
}
// 「换一批」：GET api/feeds/row?next=1。缓存过期了中转顺便在后台重新取（这时 loading，照常每 3 秒再问）。
async function nextFeedBatch(id, btn) {
  if (btn) btn.disabled = true;
  let answer;
  try { answer = await call("GET", "api/feeds/row?id=" + encodeURIComponent(id) + "&next=1"); }
  catch (error) { if (btn) btn.disabled = false; if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (btn) btn.disabled = false;
  if (!answer || !answer.ok) return;
  delete feedShelfExtra[id];
  feedRows[id] = answer;
  if (!answer.more && !answer.loading) toast("推荐就这些了，过几分钟会有新的");
  if (route !== "home") return;
  renderHome();
  const row = qs(`#homeBody [data-feed-next="${id}"]`);
  const sh = row && row.closest("section").querySelector(".shelf");
  if (sh) { sh.scrollLeft = 0; shelfEdges(sh); }
  if (answer.loading) { feedTries = 0; scheduleFeeds(); }
}
// 首页 B 站 / YouTube 货架「刷新」：GET api/feeds/row?id=<id>&fresh=1。
async function freshFeedRow(id, btn) {
  if (btn) btn.disabled = true;
  let answer;
  try { answer = await call("GET", "api/feeds/row?id=" + encodeURIComponent(id) + "&fresh=1"); }
  catch (error) { if (btn) btn.disabled = false; if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (btn) btn.disabled = false;
  if (!answer || !answer.ok) { toast((answer && answer.error) || "刷新失败", true); return; }
  if (answer.cooldown) {
    toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    return;
  }
  delete feedShelfExtra[id];
  feedRows[id] = answer;
  if (route === "home") {
    renderHome();
    const row = qs(`#homeBody [data-feed-fresh="${id}"]`);
    const sh = row && row.closest("section").querySelector(".shelf");
    if (sh) { sh.scrollLeft = 0; shelfEdges(sh); }
  }
  if (answer.loading) { feedTries = 0; scheduleFeeds(); toast("正在刷新…"); }
  else toast("已刷新");
}
// 首页横向货架滚到最右端或点末尾「加载更多」卡片：追加下一页。
async function loadFeedShelfMore(rid) {
  const kind = FEED_PAGED_KIND[rid];
  if (!kind || !feedRows[rid]) return;
  const ex = feedShelfExtra[rid] || (feedShelfExtra[rid] = { items: [], page: 1, cursor: null, busy: false, done: false });
  if (ex.busy || ex.done) return;
  ex.busy = true;
  if (route === "home") renderHome();
  let answer;
  try {
    if (kind === "bili_hist") {
      if (!ex.cursor) {
        const p1 = await fetchFeedPage(kind, { fresh: false });
        if (!p1 || !p1.ok) throw new Error((p1 && p1.error) || "取不到");
        const have0 = new Set(feedRowItems(rid).map((x) => x.id));
        const add0 = (p1.items || []).filter((x) => !have0.has(x.id));
        ex.items = ex.items.concat(add0);
        ex.cursor = p1.more || null;
        if (!ex.cursor) {
          answer = { ok: true, state: p1.state, items: [], more: null };
        } else if (add0.length) {
          answer = { ok: true, state: p1.state, items: [], more: ex.cursor };
        } else {
          answer = await fetchFeedPage(kind, { cursor: ex.cursor });
        }
      } else {
        answer = await fetchFeedPage(kind, { cursor: ex.cursor });
      }
    } else {
      answer = await fetchFeedPage(kind, { page: (ex.page || 1) + 1 });
    }
  } catch (error) {
    ex.busy = false;
    if (error instanceof SignedOut) { signedOut(); return; }
    toast("加载更多失败，请稍后重试", true);
    if (route === "home") renderHome();
    return;
  }
  ex.busy = false;
  if (!answer || !answer.ok) {
    toast((answer && answer.error) || "取不到更多内容", true);
    if (route === "home") renderHome();
    return;
  }
  if (answer.state === "loading" && !(answer.items && answer.items.length)) {
    toast("正在准备更多内容，请稍后再试");
    if (route === "home") renderHome();
    return;
  }
  const have = new Set(feedRowItems(rid).map((x) => x.id));
  const freshItems = (answer.items || []).filter((x) => !have.has(x.id));
  ex.items = ex.items.concat(freshItems);
  if (kind === "bili_hist") {
    ex.cursor = answer.more || null;
    ex.done = !ex.cursor;
  } else {
    ex.page = answer.page || (ex.page + 1);
    ex.done = !answer.more;
  }
  if (route === "home") renderHome();
}
function applyFeedSettings() {
  const s = (feedsInfo && feedsInfo.settings) || (fw && fw.settings) || {};
  $("writebackSw").setAttribute("aria-checked", String(!!s.writeback));
  if (s.writeback != null && hist.writeback != null) { hist.writeback = !!s.writeback; $("histSync").setAttribute("aria-checked", String(hist.writeback)); }
  $("autoTvSw").setAttribute("aria-checked", String(!!s.autotv));
  $("writebackRow").hidden = !feedsOn() || !(data.bili && data.bili.login && !data.bili.invalid);
}
async function setFeedSetting(key, sw) {
  const on = sw.getAttribute("aria-checked") !== "true";
  let answer;
  try { answer = await call("POST", "api/feeds/settings", { [key]: on }); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (!answer.ok) { toast(answer.error, true); return; }
  if (feedsInfo) feedsInfo.settings = answer.settings;
  if (fw) fw.settings = answer.settings;
  if (hist.writeback != null) hist.writeback = !!answer.settings.writeback;
  applyFeedSettings();
  $("histSync").setAttribute("aria-checked", String(!!answer.settings.writeback));
  toast(key === "writeback" ? (on ? "已打开：在这里看的 B 站视频会记进你的 B 站历史" : "已关掉同步到 B 站历史")
        : (on ? "已打开：以后同步到新关注，会自动放到小电视（放满为止）" : "已关掉自动放到小电视"));
}
$("writebackSw").onclick = (event) => setFeedSetting("writeback", event.currentTarget);
$("autoTvSw").onclick = (event) => setFeedSetting("autotv", event.currentTarget);

// ---- 推荐与右键菜单的纯函数（tests/console_feed_ux_test.mjs 截出这一段单独测）----
function fmtViews(n, site) {
  n = Number(n) || 0;
  if (!(n > 0)) return "";
  const unit = site === "youtube" ? "次观看" : "播放";
  if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, "") + "亿" + unit;
  if (n >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, "") + "万" + unit;
  return Math.round(n) + unit;
}
function filterFeedByDuration(items, durMode) {
  const list = items || [];
  if (!durMode || durMode === "all") return list;
  if (durMode === "long") return list.filter((x) => (x.duration || 0) >= 600);
  if (durMode === "mid") return list.filter((x) => (x.duration || 0) >= 180 && (x.duration || 0) < 600);
  if (durMode === "noshort") return list.filter((x) => !(x.duration > 0) || x.duration >= 60);
  return list;
}
function pickHeroRecs(biliItems, ytItems, fallbackHero) {
  const usable = (list) => {
    const withArt = (list || []).filter((x) => x && x.art && x.art.url);
    const nonShort = withArt.filter((x) => !(x.duration > 0) || x.duration >= 60);
    return nonShort.length ? nonShort : withArt;
  };
  const b = usable(biliItems), y = usable(ytItems);
  const out = [];
  for (let i = 0; i < 5 && out.length < 5; i++) {
    if (b[i]) out.push(Object.assign({}, b[i], { kicker: "B 站推荐", button: "立即播放", heroRec: true }));
    if (out.length < 5 && y[i]) out.push(Object.assign({}, y[i], { kicker: "YouTube 推荐", button: "立即播放", heroRec: true }));
  }
  return out.length ? out : (fallbackHero || []);
}
function ctxMenuPos(x, y, menuW, menuH, viewW, viewH) {
  const pad = 8;
  const maxL = Math.max(pad, viewW - menuW - pad);
  const maxT = Math.max(pad, viewH - menuH - pad);
  return {
    left: Math.min(maxL, Math.max(pad, Math.round(x))),
    top: Math.min(maxT, Math.max(pad, Math.round(y))),
  };
}
// ---- 推荐与右键菜单的纯函数到此 ----

function cardFeed(x) {
  const id = reg(x);
  const cr = x.creator || {};
  const face = cr.face ? `<img src="${esc(cr.face)}" alt="" loading="lazy">` : avatarSVG(cr.name || x.subtitle || "?", 20);
  const p = x.progress;
  const pct = p && p.duration ? (p.done ? 1 : p.position / p.duration) : 0;
  const isRec = /^(bili_rec|bili_page|bili_liked|yt_rec|yt_page|fav|bili_fav|yt_watchlater|yt_liked):/.test(String(x.id || ""));
  let badges = x.duration ? `<span class="badge r b num">${clock(x.duration)}</span>` : "";
  if (p && p.done) badges += '<span class="badge">看完了</span>';
  else if (x.reason) badges += `<span class="badge">${esc(x.reason)}</span>`;
  if (x.pc_only) badges += '<span class="badge r">电脑上看</span>';
  const moreBtn = isRec ? `<span class="cardmore" role="button" tabindex="0" data-card-menu="${esc(id)}" aria-label="更多操作" title="更多操作">⋯</span>` : "";
  const cname = cr.name || x.subtitle || "";
  const metaParts = [];
  if (x.id.startsWith("updates:")) metaParts.push(siteTag(x.source));
  const vw = fmtViews(x.views, x.source);
  if (vw) metaParts.push(vw);
  if (p) metaParts.push(p.done ? "" : p.position ? "看到 " + clock(p.position) : "", x.watched_at ? ago(x.watched_at) : "");
  else if (x.pubdate) metaParts.push(ago(x.pubdate));
  const tail = metaParts.filter(Boolean).join(" · ");
  const canAuthor = !!(cname && ((x.source === "bilibili" && cr.id) || x.source === "youtube"));
  const whoName = canAuthor
    ? `<span class="author-link" role="button" tabindex="0" data-open-creator="${esc(id)}">${esc(cname)}</span>`
    : esc(cname);
  const resume = x.play && x.play.start ? "，从 " + clock(x.play.start) + " 接着看" : "";
  return `<button class="card feed" data-play="${esc(id)}" data-k="f-${esc(id)}" aria-label="播放 ${esc(x.title)}${resume}"><span class="art">${itemArt(x, "w")}${badges}${moreBtn}${pbar(pct)}</span>
    <span class="t">${esc(x.title)}</span><span class="who">${face}<span class="s">${whoName}${tail ? (cname ? " · " : "") + esc(tail) : ""}</span></span></button>`;
}
const skelCards = (n) => Array.from({ length: n || 4 }, () => '<span class="card skel" aria-hidden="true"><span class="art"></span><span class="t"></span><span class="s"></span></span>').join("");
function noteCard(icon, title, text, href) {
  const tag = href ? `a class="card soon note" href="${href}"` : 'div class="card soon note"';
  return `<${tag}><span class="art"><span>${ic(icon, 30)}${esc(title)}</span></span><span class="t">${esc(title)}</span><span class="s2 wrap">${esc(text)}</span></${href ? "a" : "div"}>`;
}
// ---- 顶栏「网站」：其他网站的视频（websites.py，GET api/websites/info）----
// 粘贴网址 → 视频是一张卡片（「播放」按「播放到」放，旁边的箭头选放到哪）；作者页、播放列表列出里面的视频。
// 放的时候和粘贴 B 站链接一样是 {kind: "cast", url}：电脑上 watch_direct，小电视上投屏。
// ---- 「网站」的纯函数（tests/console_web_test.mjs 单独取出来测）
const WEB_SITES = Object.freeze({ "cctv.com": "央视网", "cntv.cn": "央视网", "ixigua.com": "西瓜视频", "douyin.com": "抖音",
  "dailymotion.com": "Dailymotion", "vimeo.com": "Vimeo", "acfun.cn": "AcFun", "weibo.com": "微博", "zhihu.com": "知乎",
  "xiaohongshu.com": "小红书", "qq.com": "腾讯视频", "youku.com": "优酷", "iqiyi.com": "爱奇艺", "mgtv.com": "芒果 TV",
  "sohu.com": "搜狐视频", "huya.com": "虎牙", "douyu.com": "斗鱼", "twitch.tv": "Twitch", "nicovideo.jp": "niconico" });
// 站点的键（主机的最后两段，xxx.com.cn 取三段），和服务器的 websites.site_key 一样。
function webSiteKey(url) {
  let host = "";
  try { host = new URL(url).hostname.toLowerCase(); } catch (_) { return ""; }
  const parts = host.split(".").filter(Boolean);
  if (parts.length < 2 || /^\d+$/.test(parts[parts.length - 1])) return "";
  const take = parts.length >= 3 && parts[parts.length - 1].length === 2 && ["com", "net", "org", "gov", "edu", "co", "ac"].includes(parts[parts.length - 2]) ? 3 : 2;
  return parts.slice(-take).join(".");
}
function webSiteName(key) { return WEB_SITES[key] || key; }
// 粘贴的文字里的网址（分享文字常带着标题）：要带 http(s)://；没有时空串。
function webUrlOf(text) {
  const m = /https?:\/\/[^\s<>"'，。、！？；：“”‘’（）【】《》]+/i.exec(String(text || ""));
  return m ? m[0].replace(/[.,;:!?)\]}>]+$/, "") : "";
}
// 节点给的一条（视频或列表里的一条）→ 卡片用的节目。
function webItem(x, siteKey) {
  return { id: "web:" + x.url, title: x.title || x.url, subtitle: webSiteName(siteKey), duration: x.duration || 0,
           creator: { name: x.uploader || webSiteName(siteKey) }, art: { url: x.thumb || "", ratio: "wide" },
           play: { kind: "cast", url: x.url } };
}
// ---- 「网站」的纯函数到此
const webState = { busy: false, answer: null, error: "", asked: "", sniffUrl: "" };
const webLib = { items: [], busy: false, at: 0 };
const hasMacSniff = () => !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow);
function openMacSniff(rawUrl) {
  const url = webUrlOf(rawUrl);
  if (!url) { toast("请先粘贴 http:// 或 https:// 开头的网页地址", true); return; }
  if (!hasMacSniff()) { toast("应用内捕获视频流需要在 macOS 版 RooTV 客户端里使用", true); return; }
  webState.sniffUrl = url;
  window.webkit.messageHandlers.rootvWindow.postMessage({ action: "sniff", url });
}
function webOn() { return !!(data && data.websites) && !isGuest() && !liteOff("youtube", EDITION); }
function webOpen() {
  if ($("webSniffTop")) $("webSniffTop").hidden = !hasMacSniff();
  webRender();
  setTimeout(() => { if (route === "lib" && libTab === "web" && !webState.answer && $("webUrl")) $("webUrl").focus(); }, 60);
}
async function loadWebLib(force) {
  if (!me || isGuest() || webLib.busy || (!force && webLib.at && Date.now() - webLib.at < 8000)) return;
  webLib.busy = true;
  try {
    const ans = await call("GET", "api/library/web-items");
    if (ans && ans.ok) { webLib.items = ans.items || []; webLib.at = Date.now(); }
  } catch (_) { /* 访客或云端无此接口 */ }
  finally { webLib.busy = false; }
  renderWebLib();
  if (route === "movies") renderMovies();
  if (route === "series" && !detailRoute()) renderSeriesGrid();
  if (route === "anime") renderAnime();
  if (route === "home" && homeData) renderHome();
}
function renderWebLib() {
  const box = $("webLibBox");
  if (!box) return;
  const items = webLib.items || [];
  let o = `<div class="h2"><h2>已收进私人片库的网址片源</h2><small>${items.length}</small></div>`;
  if (!items.length) {
    o += '<p class="hint">还没有存入私人片库的网址片源：在上面粘贴视频链接解析（或在应用内打开网页捕获）后点「加入片库」，就会自动出现在对应的「电影 / 剧集 / 动画」频道里。</p>';
  } else {
    const canSniff = hasMacSniff();
    o += `<div class="weblib-list">${items.map((x) => {
      const pid = reg(webLibPlayItem(x));
      const thumb = x.thumb ? `<img src="${esc(x.thumb)}" alt="" loading="lazy">` : ic("link", 18);
      const ch = CH_WEB_LABELS[x.channel] || "视频";
      const meta = [ch, webSiteName(x.site || webSiteKey(x.url)), x.added ? ago(x.added) : ""].filter(Boolean).join(" · ");
      const sniffBtn = canSniff && x.page_url ? `<button type="button" class="ghost sm" data-websniff="${esc(x.page_url)}" title="从原网页重新捕获视频流">重抓流</button>` : "";
      return `<div class="lfile"><span class="lfthumb">${thumb}</span><span class="lftx"><b title="${esc(x.url)}">${esc(x.title)}</b><small>${esc(meta)}</small></span>
        <span class="lfacts"><button type="button" class="btn pri sm" data-play="${esc(pid)}">播放</button>${sniffBtn}<button type="button" class="ghost sm red" data-weblibdel="${esc(x.id)}">移出</button></span></div>`;
    }).join("")}</div>`;
  }
  setKeepImgs(box, o);
}
async function webLookup(text) {
  const url = webUrlOf(text);
  if (!url) { webState.error = "请粘贴 http:// 或 https:// 开头的视频网址"; webState.answer = null; webRender(); return; }
  webState.busy = true; webState.error = ""; webState.asked = url; webRender();
  let answer;
  try { answer = await call("GET", "api/websites/info?url=" + encodeURIComponent(url)); }
  catch (error) { webState.busy = false; if (error instanceof SignedOut) signedOut(); else { webState.error = "网络不通"; webRender(); } return; }
  if (webState.asked !== url) return;       // 等回答时又粘了别的
  webState.busy = false;
  if (!answer || !answer.ok) { webState.answer = null; webState.error = (answer && answer.error) || "取不到"; }
  else { webState.answer = answer; webState.error = ""; }
  webRender();
}
function webRender() {
  if (!(route === "lib" && libTab === "web") && route !== "web") return;
  if ($("webSniffTop")) $("webSniffTop").hidden = !hasMacSniff();
  const w = webState, a = w.answer;
  let o = "";
  if (w.busy) o += `<p class="hint">正在解析（第一次要几秒到十几秒）…</p><div class="wgrid">${skelCards(1)}</div>`;
  else if (w.error) {
    o += `<p class="hint bad">${esc(w.error)}</p>`;
    if (hasMacSniff() && w.asked) {
      o += `<div class="weblib-sniff"><div class="tx"><b>在应用内打开原网页并捕获视频流</b><small>内置窗口打开网页后，如有验证/登录请自行操作并点播放，加载到 .m3u8 / .mp4 后自动抓取回这里。</small></div>
        <button type="button" class="btn pri sm" data-websniff="${esc(w.asked)}">应用内打开并捕获流</button></div>`;
    }
  } else if (a && a.kind === "video") {
    const item = webItem({ url: a.url, title: a.title, duration: a.duration, thumb: a.thumb, uploader: a.uploader }, a.site_key);
    const id = reg(item);
    const durBadge = a.duration ? `<span class="badge r b">${esc(clock(a.duration))}</span>` : "";
    const cover = a.thumb
      ? `<img src="${esc(a.thumb)}" alt="">`
      : `<span class="webthumb-ph">${ic("play", 34)}</span>`;
    o += `<div class="webone">
      <button type="button" class="webthumb" data-play="${esc(id)}" aria-label="播放 ${esc(a.title || a.url)}">${cover}${durBadge}<span class="webthumb-play" aria-hidden="true">${ic("play", 22)}</span></button>
      <div class="webact">
        <h2>${esc(a.title || a.url)}</h2>
        <p class="hint">${esc([webSiteName(a.site_key), a.uploader, a.duration ? clock(a.duration) : "", a.captured ? "应用内已捕获视频流" : ""].filter(Boolean).join(" · "))}</p>
        <div class="webacts">${splitHTML(id, "播放")}</div>
        <div class="weblib-add">
          <div class="weblib-add-h"><b>加入私人片库</b><small>存进对应频道，下次直接在「电影 / 剧集 / 动画」里点播</small></div>
          <div class="weblib-add-row"><input id="webSaveTitle" type="text" maxlength="120" value="${esc(a.title || a.url)}" placeholder="片名"><select class="field" id="webSaveChannel" aria-label="加入哪个频道"><option value="movie">电影</option><option value="series">剧集</option><option value="anime">动画</option><option value="video">视频</option></select><button type="button" class="btn pri sm" id="webSaveBtn">加入片库</button></div>
        </div>
      </div>
    </div>`;
  } else if (a && a.kind === "list") {
    o += `<h2 class="webh">${esc(a.title || "列表")} <small>${esc([webSiteName(a.site_key), a.uploader, a.entries.length + " 个视频"].filter(Boolean).join(" · "))}</small></h2>`;
    o += a.entries.length ? `<div class="wgrid">${a.entries.map((e) => cardFeed(webItem(e, webSiteKey(e.url) || a.site_key))).join("")}</div>`
      : `<p class="hint">这个列表里没有能放的视频。</p>`;
  } else {
    o += `<div class="webtip"><span class="webtip-ic" aria-hidden="true">${ic("play", 18)}</span><div class="webtip-tx"><b>粘贴网址或直链，或使用应用内捕获</b><p>支持常见视频站、.m3u8 / .mp4 直链；遇到 Cloudflare 验证的影视站，点右侧「应用内打开并捕获流」，在窗口里点一下播放即可自动抓取。</p></div></div>`;
  }
  $("webOut").innerHTML = o;
  $("webGo").disabled = w.busy;
  renderWebLib();
}
if ($("webSniffTop")) $("webSniffTop").onclick = () => openMacSniff($("webUrl").value);
$("webOut").addEventListener("click", async (event) => {
  const sn = event.target.closest("[data-websniff]");
  if (sn) { openMacSniff(sn.dataset.websniff); return; }
  if (event.target.id !== "webSaveBtn" || !webState.answer) return;
  const a = webState.answer;
  const btn = event.target;
  const title = ($("webSaveTitle") && $("webSaveTitle").value.trim()) || a.title || a.url;
  const channel = ($("webSaveChannel") && $("webSaveChannel").value) || "movie";
  btn.disabled = true;
  try {
    const ans = await call("POST", "api/library/web-items", {
      url: a.url, title, channel, thumb: a.thumb || "", site: a.site_key || "",
      referer: a.referer || "", page_url: a.page_url || "", stream_kind: a.stream_kind || "",
      duration: Number(a.duration) || 0,
    });
    btn.disabled = false;
    if (!ans || !ans.ok) { toast((ans && ans.error) || "没存成", true); return; }
    webLib.items = ans.items || webLib.items;
    webLib.at = Date.now();
    toast("已加入私人片库（" + (CH_WEB_LABELS[channel] || "片库") + "）");
    renderWebLib();
  } catch (error) {
    btn.disabled = false;
    if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
  }
});
$("webLibBox").addEventListener("click", async (event) => {
  const sn = event.target.closest("[data-websniff]");
  if (sn) { openMacSniff(sn.dataset.websniff); return; }
  const b = event.target.closest("[data-weblibdel]");
  if (!b) return;
  if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "确定移出？"; setTimeout(() => { if (b.isConnected) { b.dataset.sure = ""; b.textContent = "移出"; } }, 4000); return; }
  b.disabled = true;
  try {
    const ans = await call("POST", "api/library/web-items/delete", { id: b.dataset.weblibdel });
    b.disabled = false;
    if (ans && ans.ok) { webLib.items = ans.items || []; webLib.at = Date.now(); toast("已移出网址片源"); renderWebLib(); }
    else toast((ans && ans.error) || "没移出", true);
  } catch (error) {
    b.disabled = false;
    if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
  }
});
addEventListener("rootv-web-sniff", async (event) => {
  const d = event.detail || {};
  if (!d.url) return;
  if (route !== "lib" || libTab !== "web") location.hash = "#/lib/web";
  webState.busy = true;
  webState.error = "";
  webState.asked = d.pageUrl || d.url;
  if ($("webUrl") && d.pageUrl) $("webUrl").value = d.pageUrl;
  webRender();
  let ans;
  try {
    ans = await call("POST", "api/websites/capture", {
      url: d.url,
      kind: d.kind || "",
      title: d.title || "",
      thumb: d.thumb || "",
      referer: d.referer || "",
      page_url: d.pageUrl || "",
      user_agent: d.userAgent || "",
      duration: Number(d.duration) || 0,
    });
  } catch (error) {
    webState.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { webState.error = "登记捕获的视频流时网络不通"; webRender(); }
    return;
  }
  webState.busy = false;
  if (!ans || !ans.ok) {
    webState.answer = null;
    webState.error = (ans && ans.error) || "无法登记捕获到的视频流";
  } else {
    webState.answer = ans;
    webState.error = "";
    toast("已捕获视频流，可直接播放或加入私人片库");
  }
  webRender();
});
$("webForm").addEventListener("submit", (event) => { event.preventDefault(); webLookup($("webUrl").value); });
$("webUrl").addEventListener("paste", () => setTimeout(() => webLookup($("webUrl").value), 0));

// ---- 设置 → 其他网站（管理员）：每个站的 cookies 和代理 ----
let webSites = null;
async function webSettingsLoad() {
  try { const answer = await call("GET", "api/websites/settings"); if (answer.ok) { webSites = answer.sites; webSettingsRender(); } }
  catch (error) { if (error instanceof SignedOut) signedOut(); }
}
function webSettingsRender() {
  const rows = webSites || [];
  $("webSites").innerHTML = rows.length ? rows.map((r) => `<div class="li"><span class="tx">${esc(webSiteName(r.site))}${r.site !== webSiteName(r.site) ? ` <small>${esc(r.site)}</small>` : ""}<small>${r.cookies.present ? "cookies 已导入（" + r.cookies.count + " 条，" + when(r.cookies.updated) + "）" : "没有 cookies"}</small></span>
    <span class="segc" role="group" aria-label="${esc(r.site)} 的网络"><button data-web-proxy="direct" data-web-site="${esc(r.site)}" aria-pressed="${r.proxy === "direct"}">直连</button><button data-web-proxy="youtube" data-web-site="${esc(r.site)}" aria-pressed="${r.proxy === "youtube"}">走 YouTube 代理</button></span>
    ${r.cookies.present ? `<button class="ghost red sm" data-web-del="${esc(r.site)}">删除 cookies</button>` : ""}</div>`).join("")
    : `<p class="hint">还没有设置过哪个网站：不用登录的网站直接在「网站」页粘贴就行。</p>`;
}
$("webSites").addEventListener("click", (event) => {
  const t = event.target.closest("button");
  if (!t) return;
  if (t.dataset.webProxy) busy(t, async () => {
    const answer = await call("POST", "api/websites/proxy", { site: t.dataset.webSite, proxy: t.dataset.webProxy });
    if (!answer.ok) { toast(answer.error, true); return; }
    webSites = answer.sites; webSettingsRender();
  });
  if (t.dataset.webDel) busy(t, async () => {
    if (!confirm("删除 " + t.dataset.webDel + " 的 cookies？")) return;
    const answer = await call("POST", "api/websites/cookies/delete", { site: t.dataset.webDel });
    if (answer.ok) { webSites = answer.sites; webSettingsRender(); toast("已删除"); }
  });
});
$("webCookiesPick").onclick = () => {
  if (!$("webSite").value.trim()) { toast("先填上网站，比如 youku.com", true); $("webSite").focus(); return; }
  $("webCookiesFile").click();
};
$("webCookiesFile").onchange = () => {
  const file = $("webCookiesFile").files[0];
  $("webCookiesFile").value = "";
  if (!file) return;
  if (file.size > 20 * 1024 * 1024) { toast("文件太大了", true); return; }
  const site = $("webSite").value.trim();
  const reader = new FileReader();
  // 只把这个网站的行发给服务器（别的网站的 cookies 不离开这台电脑）；服务器再按站名筛一遍。
  reader.onload = () => busy($("webCookiesPick"), async () => {
    const key = webSiteKey(/^https?:\/\//i.test(site) ? site : "https://" + site);
    if (!key) { toast("看不懂这个网站：填域名，比如 youku.com", true); return; }
    const lines = String(reader.result).split(/\r?\n/).filter((line) => {
      const domain = line.replace(/^#HttpOnly_/, "").split("\t")[0].replace(/^\./, "").toLowerCase();
      return (line.startsWith("#HttpOnly_") || !line.startsWith("#")) && line.split("\t").length === 7 && (domain === key || domain.endsWith("." + key));
    });
    if (!lines.length) { toast("文件里没有 " + key + " 的 cookies（要 Netscape 格式的 cookies.txt）", true); return; }
    const answer = await call("POST", "api/websites/cookies", { site: key, text: "# Netscape HTTP Cookie File\n" + lines.join("\n") + "\n" });
    if (!answer.ok) { toast(answer.error, true); return; }
    toast("已导入 " + webSiteName(key) + " 的 cookies");
    $("webSite").value = "";
    webSites = answer.sites; webSettingsRender();
  });
  reader.onerror = () => toast("读不了这个文件", true);
  reader.readAsText(file);
};

// ---- 顶栏「B 站」「YouTube」：两个网站首页的推荐整页（GET api/feeds/page）----
// B 站：网页版首页的推荐，一页一页往下翻（滚到离底下 FP.NEAR_PX 以内就要下一页）；「刷新」从第 1 屏重新来。
// YouTube：第 1 页是推荐的池子（这台服务器登录的那个账号，看过的不要；节点在后台取时每 FP.POLL_MS 再问一次），往下滚
// 和 B 站一样一页一页要（中转让节点接着往下取，一页要等十来秒）；「换一批」让节点重新取（中转那边隔 30 秒以上才会真去
// 取），从第 1 页重新来。点卡片和首页一样，放到右上角选的地方（默认这台电脑）。
const FP = { NEAR_PX: 900, POLL_MS: 3000, POLLS: 40, STALE_MS: 10 * 60 * 1000 };
const FP_BILI_TABS = [["rec", "综合推荐"], ["popular", "全站热门"], ["weekly", "每周必看"], ["tech", "科技·知识"], ["anime", "影视·动画"], ["history", "观看历史"], ["fav", "收藏夹"], ["liked", "赞过的视频"]];
const FP_BILI_PERSONAL = new Set(["history", "fav", "liked"]);
const FP_YT_TABS = [["rec", "首页推荐"], ["history", "观看历史"], ["watchlater", "收藏 · 稍后再看"], ["liked", "赞过的视频"]];
const FP_DURS = [["all", "全部时长"], ["long", "长视频 ≥10m"], ["mid", "中视频 3–10m"], ["noshort", "过滤短视频"]];
const fp = {
  bili: { items: [], page: 0, more: true, busy: false, state: "", message: "", need: "", at: 0, tab: "rec", dur: "all", reqId: 0 },
  biliLiked: { items: [], state: "", message: "", busy: false, at: 0 },
  yt: { items: [], page: 0, more: false, busy: false, refreshing: false, pendingToast: "", state: "", message: "", need: "", at: 0, polls: 0, timer: 0, tab: "rec", dur: "all", reqId: 0 },
  ytLists: {
    watchlater: { items: [], page: 0, more: false, busy: false, state: "", message: "", at: 0, polls: 0, timer: 0 },
    liked: { items: [], page: 0, more: false, busy: false, state: "", message: "", at: 0, polls: 0, timer: 0 },
  },
  blocked: [],
};
// 顶栏、「我的」里列不列这两页：B 站要有自己账号的几排（家庭服务器、电脑客户端，不是访客）；YouTube 还要是管理员、
// 配了 YouTube（GET api/feeds 的 youtube.shown）。
function fpTab(id) {
  if (id === "web") return webOn();
  if (id === "videos") return !isGuest();
  if (id === "bili") return feedsOn();
  if (id === "yt") return feedsOn() && !!(feedsInfo && feedsInfo.youtube && feedsInfo.youtube.shown) && !liteOff("youtube", EDITION);
  return true;
}
async function fpLoadBlocked() {
  if (!feedsOn()) return;
  try {
    const res = await call("GET", "api/feeds/dismissed");
    if (res && res.ok) {
      const next = res.blocked_authors || [];
      if (JSON.stringify(fp.blocked || []) !== JSON.stringify(next)) {
        fp.blocked = next;
        if (route === "bili" || route === "yt") fpRenderBars(route);
      }
    }
  } catch (_) {}
}
function fpRenderBars(site) {
  if (site === "bili" && $("fpBiliTabs")) {
    const el = $("fpBiliTabs");
    if (el.childElementCount === 0) {
      el.innerHTML = FP_BILI_TABS.map(([id, label]) =>
        `${id === "history" ? `<span class="tab-sep" aria-hidden="true"></span>` : ""}<button type="button" data-fp-btab="${id}" aria-pressed="${fp.bili.tab === id}">${label}</button>`).join("");
    } else {
      for (const b of el.querySelectorAll("[data-fp-btab]")) b.setAttribute("aria-pressed", String(b.dataset.fpBtab === fp.bili.tab));
    }
  }
  if (site === "yt" && $("fpYtTabs")) {
    const el = $("fpYtTabs");
    if (el.childElementCount === 0) {
      el.innerHTML = FP_YT_TABS.map(([id, label]) =>
        `${id === "history" ? `<span class="tab-sep" aria-hidden="true"></span>` : ""}<button type="button" data-fp-ytab="${id}" aria-pressed="${fp.yt.tab === id}">${label}</button>`).join("");
    } else {
      for (const b of el.querySelectorAll("[data-fp-ytab]")) b.setAttribute("aria-pressed", String(b.dataset.fpYtab === fp.yt.tab));
    }
  }
  const bar = $(site === "bili" ? "fpBiliBar" : "fpYtBar");
  if (!bar) return;
  const f = fp[site];
  const hideBar = (site === "bili" && FP_BILI_PERSONAL.has(f.tab)) || (site === "yt" && f.tab !== "rec");
  bar.hidden = hideBar;
  if (hideBar) return;
  const blockedN = (fp.blocked || []).filter((x) => x.site === (site === "bili" ? "bilibili" : "youtube")).length;
  const sig = String(blockedN);
  if (bar._barSig === sig && bar.childElementCount > 0) {
    for (const b of bar.querySelectorAll("[data-fp-dur]")) b.setAttribute("aria-pressed", String(b.dataset.fpDur === f.dur));
    return;
  }
  bar._barSig = sig;
  bar.innerHTML = `<div class="chips" role="group" aria-label="时长筛选">${FP_DURS.map(([id, label]) =>
    `<button type="button" data-fp-dur="${id}" data-fp-site="${site}" aria-pressed="${f.dur === id}">${label}</button>`).join("")}</div>`
    + (blockedN ? `<button type="button" class="ghost sm fp-blocked" data-fp-blocked="${site}">已屏蔽 ${blockedN} 个作者</button>` : "");
}
async function loadBiliLiked(fresh) {
  const st = fp.biliLiked;
  if (st.busy || (!fresh && st.items.length && Date.now() - st.at < FP.STALE_MS)) return;
  st.busy = true;
  if (route === "bili" && fp.bili.tab === "liked") fpRender("bili");
  let answer;
  try { answer = await call("GET", "api/favorites/bilibili/liked" + (fresh ? "?fresh=1" : "")); }
  catch (error) {
    st.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { st.state = "error"; st.message = "网络不通，请重试"; if (route === "bili" && fp.bili.tab === "liked") fpRender("bili"); }
    return;
  }
  st.busy = false;
  if (!answer || !answer.ok) {
    st.state = "error"; st.message = (answer && answer.error) || "加载失败";
    if (route === "bili" && fp.bili.tab === "liked") fpRender("bili");
    return;
  }
  st.at = Date.now();
  st.state = answer.state || "ready";
  st.message = answer.message || "";
  st.items = Array.isArray(answer.items) ? answer.items : [];
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (st.state === "ready") toast("已刷新赞过的视频");
  }
  if (route === "bili" && fp.bili.tab === "liked") fpRender("bili");
}
async function loadFpYtList(kind, more, fresh, silent = false) {
  const st = fp.ytLists[kind];
  if (!st) return;
  clearTimeout(st.timer);
  if (!more && !fresh && !silent && st.items.length && Date.now() - st.at < FP.STALE_MS) return;
  if (st.busy && !silent) return;
  if (more && !st.more) return;
  const page = more ? st.page + 1 : 1;
  if (!silent) {
    st.busy = true;
    if (route === "yt" && fp.yt.tab === kind) fpRender("yt");
  }
  const params = new URLSearchParams({ kind, page: String(page) });
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/favorites/youtube?" + params.toString()); }
  catch (error) {
    if (!silent) st.busy = false;
    if (error instanceof SignedOut) signedOut();
    else if (!silent) { st.state = "error"; st.message = "网络不通，请重试"; if (route === "yt" && fp.yt.tab === kind) fpRender("yt"); }
    return;
  }
  if (!silent) st.busy = false;
  if (!answer || !answer.ok) {
    st.state = "error"; st.message = (answer && answer.error) || "加载失败";
    if (route === "yt" && fp.yt.tab === kind) fpRender("yt");
    return;
  }
  st.state = answer.state || "ready";
  st.message = answer.message || "";
  st.page = answer.page || page;
  st.more = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  if (more) {
    const have = new Set(st.items.map((x) => x.id));
    st.items = st.items.concat(rows.filter((x) => !have.has(x.id)));
  } else if (rows.length || !answer.loading) {
    st.items = rows;
    st.at = Date.now();
  }
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (!answer.loading && st.state === "ready") toast(`已刷新${kind === "liked" ? "赞过的视频" : "稍后再看"}`);
  }
  if ((answer.loading || st.state === "loading") && st.polls++ < 20 && route === "yt" && fp.yt.tab === kind) {
    st.timer = setTimeout(() => {
      if (route === "yt" && fp.yt.tab === kind && !document.hidden) loadFpYtList(kind, false, false, true);
    }, 2500);
  } else if (!answer.loading) {
    st.polls = 0;
  }
  if (route === "yt" && fp.yt.tab === kind) fpRender("yt");
}
function fpOpen(site) {
  const f = fp[site];
  fpRenderBars(site);
  fpLoadBlocked();
  if (site === "bili" && FP_BILI_PERSONAL.has(f.tab)) {
    fpRender("bili");
    if (f.tab === "history") loadHist(false, false);
    else if (f.tab === "fav") { loadFavs(false); if (!favs.bili.items.length && !favs.bili.busy) loadBiliFavs(false, false); }
    else if (f.tab === "liked") loadBiliLiked(false);
    return;
  }
  if (site === "yt" && f.tab !== "rec") {
    fpRender("yt");
    if (f.tab === "history") loadYtHist(false, false);
    else { loadFavs(false); loadFpYtList(f.tab, false, false); }
    return;
  }
  if (!f.items.length) fpLoad(site, true);
  else if (Date.now() - f.at > FP.STALE_MS) { fpRender(site); fpLoad(site, true, "", 0, true); }
  else fpRender(site);
}
async function fpLoad(site, first, mode, _hop = 0, silent = false) {
  const f = fp[site];
  if (!first && f.busy && _hop === 0) return;
  if (!first && !f.more) return;
  const act = mode === true ? (site === "bili" ? "fresh" : "next") : (mode || "");
  const isFresh = act === "fresh";
  const isNext = act === "next";
  const again = isFresh || isNext;
  const req = ++f.reqId;
  if (!silent) {
    f.busy = true;
    fpRender(site);
  }
  const q = `site=${site === "bili" ? "bilibili" : "youtube"}&page=${first ? 1 : f.page + 1}`
    + (site === "bili" ? `&tab=${encodeURIComponent(f.tab)}` : "")
    + (isFresh ? "&fresh=1" : isNext ? "&next=1" : "");
  let answer;
  try { answer = await call("GET", "api/feeds/page?" + q); }
  catch (error) {
    if (req !== f.reqId) return;
    if (!silent) f.busy = false;
    if (error instanceof SignedOut) signedOut();
    else if (!silent) { f.message = "网络不通，点下面「加载更多」重试"; fpRender(site); }
    return;
  }
  if (req !== f.reqId) return;
  if (!silent) f.busy = false;
  if (!answer || !answer.ok) {
    if (!silent) { f.message = (answer && answer.error) || "取不到"; fpRender(site); }
    return;
  }
  if (answer.cooldown && again) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  else if (again && answer.swapped) {
    toast("已换一批新推荐");
  } else if (again && !answer.loading && answer.state === "ready") {
    toast(isNext ? "已换一批" : "已刷新");
  }
  f.state = answer.state; f.message = answer.message || ""; f.need = answer.need || "";
  if (site === "bili") {
    if (first) {
      if (silent) {
        if (answer.state === "ready" && Array.isArray(answer.items) && answer.items.length) {
          f.items = answer.items; f.page = answer.page; f.more = !!answer.more; f.at = Date.now();
        }
      } else {
        f.items = []; f.page = 0;
        if (answer.state === "ready") { f.items = f.items.concat(answer.items); f.page = answer.page; f.more = !!answer.more; f.at = Date.now(); }
      }
    } else if (answer.state === "ready") { f.items = f.items.concat(answer.items); f.page = answer.page; f.more = !!answer.more; }
  } else if (!first) {
    // YouTube 往下的一页
    if (answer.state === "ready") {
      const have = new Set(f.items.map((x) => x.id));
      const newItems = (answer.items || []).filter((x) => !have.has(x.id));
      f.items = f.items.concat(newItems);
      f.page = answer.page || (f.page + 1);
      f.more = !!answer.more;
      if (newItems.length === 0 && f.more && _hop < 3) {
        return fpLoad(site, false, "", _hop + 1);
      }
    }
  } else {
    const keepPaged = silent && f.page > 1 && !f.pendingToast;
    if (answer.items.length && !keepPaged) { f.items = answer.items; f.at = Date.now(); f.page = 1; }
    if (!keepPaged) f.more = !!answer.more;
    f.refreshing = !!answer.loading;
    clearTimeout(f.timer);
    if (answer.loading && f.polls++ < FP.POLLS) {
      if (isFresh && !answer.swapped) { f.pendingToast = "已更新推荐"; toast("正在后台拉取最新推荐…"); }
      else if (isNext && !answer.swapped) { f.pendingToast = "已换一批推荐"; toast("正在获取新推荐…"); }
      fpPoll();
    } else if (!answer.loading) {
      f.polls = 0;
      f.refreshing = false;
      if (f.pendingToast) { toast(f.pendingToast); f.pendingToast = ""; }
    }
  }
  fpRender(site);
  if (first && again) $("main").scrollTop = 0;
  if (!silent) requestAnimationFrame(() => fpNear());      // 渲染完成后若一页没铺满屏幕，接着要下一页
}
function fpRender(site) {
  if (route !== site) return;
  fpRenderBars(site);
  const f = fp[site], box = $(site === "bili" ? "fpBili" : "fpYt");
  let o = "";
  if (site === "bili" && f.tab === "history") {
    const login = hist.state === "login" || hist.state === "off";
    const syncRow = (!login && hist.writeback != null)
      ? `<span class="hsync">同步到 B 站<button class="sw" role="switch" aria-checked="${String(!!hist.writeback)}" data-fp-wsync="1" aria-label="同步到 B 站观看记录"></button></span>` : "";
    if (login) {
      o = `<div class="wgrid">${noteCard("up", "登录 B 站", hist.message || "登录 B 站后，这里会显示你的观看历史", "#/settings/bili")}</div>`;
    } else if (hist.busy && !hist.items.length) {
      o = `<div class="wgrid">${skelCards(12)}</div>`;
    } else if (!hist.items.length) {
      o = `<p class="hint">${esc(hist.message || "还没有观看记录")}</p>`;
    } else {
      o = `<div class="fp-subbar"><p class="hint">你的 B 站观看历史（与私人片库同步）</p>${syncRow}</div>`
        + histList(hist.items, hist.message)
        + (hist.more ? `<p class="fpmore"><button class="btn sm" data-fp-bhist-more="1"${hist.busy ? " disabled" : ""}>${hist.busy ? "正在加载…" : "加载更多"}</button></p>` : `<p class="hint fpend">已经到底了</p>`);
    }
    setKeepImgs(box, o);
    if ($("fpBiliHint")) $("fpBiliHint").textContent = "你的 B 站观看历史，往下滚自动加载更多";
    if ($("fpBiliFresh")) { $("fpBiliFresh").disabled = !!hist.busy; $("fpBiliFresh").textContent = hist.busy ? "刷新中…" : "刷新"; }
    return;
  }
  if (site === "bili" && f.tab === "fav") {
    const b = favs.bili;
    const foldersHTML = b.folders.length
      ? `<div class="fav-folders" role="group" aria-label="B 站收藏夹">${b.folders.map((fd) => `<button type="button" data-fp-bfolder="${esc(fd.id)}" aria-pressed="${b.folder === fd.id}">${esc(fd.title)}<small>${fd.count || 0}</small></button>`).join("")}</div>`
      : "";
    if (b.state === "login") {
      o = `<div class="wgrid">${noteCard("up", "登录 B 站", b.message || "登录 B 站后，这里会显示你的 B 站收藏夹", "#/settings/bili")}</div>`;
    } else if (b.busy && !b.items.length) {
      o = foldersHTML + `<div class="wgrid">${skelCards(12)}</div>`;
    } else if (b.state === "blocked" || b.state === "error") {
      o = foldersHTML + `<p class="hint bad">${esc(b.message || "暂时取不到 B 站收藏夹")}</p>`;
    } else if (!b.items.length) {
      o = foldersHTML + `<p class="hint">这个收藏夹是空的，收藏视频后会显示在这里。</p>`;
    } else {
      o = foldersHTML + `<div class="wgrid">${b.items.map(cardFeed).join("")}</div>`
        + (b.more ? `<p class="fpmore"><button class="btn sm" data-fp-bfav-more="1"${b.busy ? " disabled" : ""}>${b.busy ? "正在加载…" : "加载更多"}</button></p>` : `<p class="hint fpend">已经到底了</p>`);
    }
    setKeepImgs(box, o);
    if ($("fpBiliHint")) $("fpBiliHint").textContent = "你的 B 站收藏夹，点收藏夹名称即可切换";
    if ($("fpBiliFresh")) { $("fpBiliFresh").disabled = !!b.busy; $("fpBiliFresh").textContent = b.busy ? "刷新中…" : "刷新"; }
    return;
  }
  if (site === "bili" && f.tab === "liked") {
    const st = fp.biliLiked;
    if (st.state === "login") {
      o = `<div class="wgrid">${noteCard("up", "登录 B 站", st.message || "登录 B 站后，这里会显示你赞过的视频", "#/settings/bili")}</div>`;
    } else if (st.busy && !st.items.length) {
      o = `<div class="wgrid">${skelCards(12)}</div>`;
    } else if (st.state === "error" || st.state === "blocked") {
      o = `<div class="fav-empty"><b>暂时取不到赞过的视频</b>${esc(st.message || "请稍后再试")}</div>`;
    } else if (!st.items.length) {
      o = `<p class="hint">还没有公开的点赞视频，去 B 站点赞后再刷新看看。</p>`;
    } else {
      o = `<div class="wgrid">${st.items.map(cardFeed).join("")}</div>`;
    }
    setKeepImgs(box, o);
    if ($("fpBiliHint")) $("fpBiliHint").textContent = "你最近在 B 站赞过的视频";
    if ($("fpBiliFresh")) { $("fpBiliFresh").disabled = !!st.busy; $("fpBiliFresh").textContent = st.busy ? "刷新中…" : "刷新"; }
    return;
  }
  if (site === "yt" && f.tab === "history") {
    if ($("fpYtNext")) $("fpYtNext").hidden = true;
    if (histYtState.state === "login") {
      o = `<div class="wgrid">${noteCard("play", "YouTube 要登录", histYtState.message || "导入 YouTube cookies 后，这里会显示你的观看历史", "#/settings/youtube")}</div>`;
    } else if (histYtState.state === "hidden") {
      o = `<p class="hint">YouTube 观看历史只给管理员看。</p>`;
    } else if ((histYtState.busy || histYtState.state === "loading") && !histYtState.items.length) {
      o = `<div class="wgrid">${skelCards(12)}</div>`;
    } else if (!histYtState.items.length) {
      o = `<p class="hint">${esc(histYtState.message || "还没有 YouTube 观看记录")}</p>`;
    } else {
      o = histList(histYtState.items, histYtState.message)
        + (histYtState.more ? `<p class="fpmore"><button class="btn sm" data-fp-ymore="history"${histYtState.busy ? " disabled" : ""}>${histYtState.busy ? "正在加载…" : "加载更多"}</button></p>` : `<p class="hint fpend">已经到底了</p>`);
    }
    setKeepImgs(box, o);
    if ($("fpYtHint")) $("fpYtHint").textContent = "你的 YouTube 观看历史，往下滚自动加载更多";
    if ($("fpYtFresh")) { $("fpYtFresh").disabled = !!histYtState.busy; $("fpYtFresh").textContent = histYtState.busy ? "刷新中…" : "刷新"; }
    return;
  }
  if (site === "yt" && (f.tab === "watchlater" || f.tab === "liked")) {
    if ($("fpYtNext")) $("fpYtNext").hidden = true;
    const kind = f.tab, st = fp.ytLists[kind];
    if (st.state === "login") {
      o = `<div class="wgrid">${noteCard("play", "YouTube 要登录", st.message || "导入 YouTube cookies 后可查看稍后再看和赞过的视频", "#/settings/youtube")}</div>`;
    } else if (st.state === "hidden") {
      o = `<p class="hint">YouTube 收藏与点赞只给管理员看。</p>`;
    } else if ((st.busy || st.state === "loading") && !st.items.length) {
      o = `<div class="wgrid">${skelCards(12)}</div>`;
    } else if (st.state === "error" || st.state === "blocked") {
      o = `<div class="fav-empty"><b>加载失败</b>${esc(st.message || "暂时取不到")}</div>`;
    } else if (!st.items.length) {
      o = `<p class="hint">这里还没有视频，去 YouTube 添加到「${kind === "liked" ? "赞过的视频" : "稍后再看"}」后再刷新看看。</p>`;
    } else {
      o = `<div class="wgrid">${st.items.map(cardFeed).join("")}</div>`
        + (st.more ? `<p class="fpmore"><button class="btn sm" data-fp-ymore="${kind}"${st.busy ? " disabled" : ""}>${st.busy ? "正在加载…" : "加载更多"}</button></p>` : `<p class="hint fpend">已经到底了</p>`);
    }
    if (kind === "watchlater") {
      const seen = new Set(st.items.map((x) => (x.play && x.play.id) || x.id));
      const localYt = (favs.items || []).filter((x) => x.source === "youtube" && !seen.has((x.play && x.play.id) || x.id));
      if (localYt.length) {
        o += `<div class="cn-recent" style="margin-top:24px"><h3>RooTV 本地收藏的 YouTube 视频</h3><div class="wgrid">${localYt.map(cardFeed).join("")}</div></div>`;
      }
    }
    setKeepImgs(box, o);
    if ($("fpYtHint")) $("fpYtHint").textContent = kind === "liked" ? "你在 YouTube 赞过的视频，往下滚自动加载更多" : "你在 YouTube 的「稍后再看」及本地收藏";
    if ($("fpYtFresh")) { $("fpYtFresh").disabled = !!st.busy; $("fpYtFresh").textContent = st.busy ? "刷新中…" : "刷新"; }
    return;
  }
  if (site === "yt" && $("fpYtNext")) $("fpYtNext").hidden = false;
  const shown = filterFeedByDuration(f.items, f.dur);
  if (f.state === "login") {
    o = site === "bili" ? `<div class="wgrid">${noteCard("up", "登录 B 站", f.message || "登录 B 站后，这里会显示你的 B 站首页推荐", "#/settings/bili")}</div>`
      : `<div class="wgrid">${noteCard("play", "YouTube 要登录", f.message || "导入 YouTube cookies 后，这里会显示 YouTube 首页推荐", "#/settings/youtube")}</div>`;
  } else if (f.state === "hidden") {
    o = `<p class="hint">YouTube 推荐只给管理员看（用的是这台服务器的 YouTube 账号）。</p>`;
  } else {
    const showSkel = f.busy || (f.state === "loading" && !shown.length);
    if (shown.length || showSkel) o += `<div class="wgrid">${shown.map((x) => cardFeed(x)).join("")}${showSkel ? skelCards(site === "bili" && shown.length ? 4 : 12) : ""}</div>`;
    if (f.message) o += `<p class="hint bad">${esc(f.message)}</p>`;
    if (!showSkel && !shown.length && !f.message) o += `<p class="hint">${f.items.length ? "当前时长筛选下没有视频，换个时长或点下面「加载更多」试试。" : "暂时没有推荐，过一会儿再来看看。"}</p>`;
    if (f.items.length && !f.busy) o += f.more ? `<p class="fpmore"><button class="btn sm" data-fp-more="1" data-k="fp-more">加载更多</button></p>` : `<p class="hint fpend">就到这里了，点上面的「刷新」再来一批</p>`;
  }
  setKeepImgs(box, o);
  if (site === "bili") {
    if ($("fpBiliHint")) $("fpBiliHint").textContent = "你的 B 站首页推荐，往下滚会接着加载";
    if ($("fpBiliFresh")) { $("fpBiliFresh").disabled = !!f.busy; $("fpBiliFresh").textContent = f.busy ? "刷新中…" : "刷新"; }
  } else {
    if ($("fpYtHint")) $("fpYtHint").textContent = f.refreshing ? "正在后台拉取最新推荐…" : "YouTube 首页推荐，往下滚自动加载更多，看过的不再出现";
    if ($("fpYtFresh")) { $("fpYtFresh").disabled = !!(f.busy || f.refreshing); $("fpYtFresh").textContent = (f.busy || f.refreshing) ? "刷新中…" : "刷新"; }
    if ($("fpYtNext")) $("fpYtNext").disabled = !!f.busy;
  }
}
// 节点还在取 YouTube 推荐：过 FP.POLL_MS 再问（silent 模式不闪骨架屏）。页面在后台时不问也不停，回到前台接着问；离开这一页就停。
function fpPoll() {
  const f = fp.yt;
  clearTimeout(f.timer);
  f.timer = setTimeout(() => {
    if (route !== "yt") return;
    if (document.hidden) { fpPoll(); return; }
    fpLoad("yt", true, "", 0, true);
  }, FP.POLL_MS);
}
// 往下滚到快到底：要下一页。
function fpNear() {
  if (route !== "bili" && route !== "yt") return;
  const m = $("main");
  if (m.scrollHeight - m.scrollTop - m.clientHeight >= FP.NEAR_PX) return;
  const f = fp[route];
  if (route === "bili") {
    if (f.tab === "history") { if (!hist.busy && hist.more && hist.state === "ready") loadHist(true); return; }
    if (f.tab === "fav") { if (!favs.bili.busy && favs.bili.more && favs.bili.state === "ready") loadBiliFavs(true, false); return; }
    if (f.tab === "liked") return;
  } else {
    if (f.tab === "history") { if (!histYtState.busy && histYtState.more && histYtState.state === "ready") loadYtHist(true, false); return; }
    if (f.tab === "watchlater" || f.tab === "liked") {
      const st = fp.ytLists[f.tab];
      if (st && !st.busy && st.more && st.state === "ready") loadFpYtList(f.tab, true, false);
      return;
    }
  }
  if (f.busy || !f.more || f.state !== "ready") return;
  fpLoad(route);
}
$("main").addEventListener("scroll", () => {
  if (nearScrollRaf) return;
  nearScrollRaf = requestAnimationFrame(() => {
    nearScrollRaf = 0;
    if (route === "bili" || route === "yt") fpNear();
    else if (isCNSite(route)) cnNear();
    else if (route === "lib" && libTab === "history") histNear();
    else if (route === "lib" && libTab === "favs") favsNear();
  });
}, { passive: true });
$("fpBili").addEventListener("click", (event) => {
  if (event.target.closest("[data-fp-more]")) { fpLoad("bili"); return; }
  if (event.target.closest("[data-fp-bhist-more]")) { loadHist(true); return; }
  if (event.target.closest("[data-fp-bfav-more]")) { loadBiliFavs(true, false); return; }
  const fld = event.target.closest("[data-fp-bfolder]");
  if (fld) {
    const fid = fld.dataset.fpBfolder;
    if (fid && fid !== favs.bili.folder) {
      favs.bili.folder = fid; favs.bili.items = []; favs.bili.page = 0; favs.bili.more = false;
      loadBiliFavs(false, false);
    }
    return;
  }
  const wsw = event.target.closest("[data-fp-wsync]");
  if (wsw) setFeedSetting("writeback", wsw);
});
$("fpYt").addEventListener("click", (event) => {
  if (event.target.closest("[data-fp-more]")) { fpLoad("yt"); return; }
  const ym = event.target.closest("[data-fp-ymore]");
  if (ym) {
    const k = ym.dataset.fpYmore;
    if (k === "history") loadYtHist(true, false);
    else loadFpYtList(k, true, false);
  }
});
$("fpBiliFresh").onclick = () => {
  if (fp.bili.tab === "history") loadHist(false, true);
  else if (fp.bili.tab === "fav") loadBiliFavs(false, true);
  else if (fp.bili.tab === "liked") loadBiliLiked(true);
  else fpLoad("bili", true, "fresh");
};
if ($("fpYtFresh")) $("fpYtFresh").onclick = () => {
  if (fp.yt.tab === "history") { histYtState.polls = 0; loadYtHist(false, true); }
  else if (fp.yt.tab === "watchlater" || fp.yt.tab === "liked") { fp.ytLists[fp.yt.tab].polls = 0; loadFpYtList(fp.yt.tab, false, true); }
  else { fp.yt.polls = 0; fpLoad("yt", true, "fresh"); }
};
$("fpYtNext").onclick = () => { fp.yt.polls = 0; fpLoad("yt", true, "next"); };
if ($("fpBiliTabs")) $("fpBiliTabs").addEventListener("click", (event) => {
  const b = event.target.closest("[data-fp-btab]");
  if (!b || b.dataset.fpBtab === fp.bili.tab) return;
  const next = b.dataset.fpBtab;
  fp.bili.tab = next;
  if (next === "history") {
    fpRender("bili");
    loadHist(false, false);
  } else if (next === "fav") {
    fpRender("bili");
    loadFavs(false);
    if (!favs.bili.items.length && !favs.bili.busy) loadBiliFavs(false, false);
  } else if (next === "liked") {
    fpRender("bili");
    loadBiliLiked(false);
  } else {
    fp.bili.items = [];
    fp.bili.page = 0;
    fp.bili.more = true;
    fp.bili.message = "";
    fpLoad("bili", true);
  }
});
if ($("fpYtTabs")) $("fpYtTabs").addEventListener("click", (event) => {
  const b = event.target.closest("[data-fp-ytab]");
  if (!b || b.dataset.fpYtab === fp.yt.tab) return;
  const next = b.dataset.fpYtab;
  fp.yt.tab = next;
  if (next === "history") {
    fpRender("yt");
    loadYtHist(false, false);
  } else if (next === "watchlater" || next === "liked") {
    fpRender("yt");
    loadFavs(false);
    loadFpYtList(next, false, false);
  } else {
    fpRender("yt");
    if (!fp.yt.items.length || Date.now() - fp.yt.at > FP.STALE_MS) fpLoad("yt", true);
  }
});
for (const barId of ["fpBiliBar", "fpYtBar"]) {
  if ($(barId)) $(barId).addEventListener("click", (event) => {
    const d = event.target.closest("[data-fp-dur]");
    if (d) { fp[d.dataset.fpSite].dur = d.dataset.fpDur; fpRender(d.dataset.fpSite); return; }
    const bl = event.target.closest("[data-fp-blocked]");
    if (bl) openBlockedAuthorsModal(bl.dataset.fpBlocked);
  });
}
function openBlockedAuthorsModal(siteKey) {
  const site = siteKey === "bili" ? "bilibili" : "youtube";
  const rows = (fp.blocked || []).filter((x) => x.site === site);
  const body = rows.length
    ? `<div class="fp-blocklist">${rows.map((x) =>
        `<div class="fp-blockrow"><b>${esc(x.name || x.key)}<small>${site === "youtube" ? "YouTube" : "B 站"}</small></b><button type="button" class="ghost sm" data-unblock-site="${esc(x.site)}" data-unblock-key="${esc(x.key)}">解除屏蔽</button></div>`
      ).join("")}</div>`
    : `<p class="hint">还没有屏蔽的作者。</p>`;
  openModal(`<h2>已屏蔽的${site === "youtube" ? " YouTube 频道" : " B 站 UP 主"}</h2><p class="hint">解除后，推荐流会重新展示他们的内容。</p>${body}<div class="macts"><button type="button" class="btn sm" data-mclose="1">关闭</button></div>`);
  $("modal").onclick = async (ev) => {
    if (ev.target.closest("[data-mclose]")) { closeModal(); return; }
    const ub = ev.target.closest("[data-unblock-key]");
    if (!ub) return;
    ub.disabled = true;
    try {
      const res = await call("POST", "api/feeds/dismiss", { site: ub.dataset.unblockSite, scope: "author", author_id: ub.dataset.unblockKey, undo: true });
      if (res && res.ok) {
        fp.blocked = res.blocked_authors || [];
        toast("已解除屏蔽");
        fpRenderBars(siteKey);
        openBlockedAuthorsModal(siteKey);
      }
    } catch (_) { toast("操作失败", true); }
  };
}

// 首页上自己账号的几排（在「直播 · 正在播」后面）。没登录：每个网站一张小卡片，点了去设置。
function feedShelves() {
  if (!feedsOn() || !feedsInfo) return "";
  let o = "";
  const asked = {};
  const login = (need, message) => {
    if (asked[need]) return "";
    asked[need] = true;
    return need === "bili"
      ? shelf("你的 B 站", "", noteCard("up", "登录 B 站", message || "登录 B 站后，这里会显示你的推荐和观看记录", "#/settings/bili"))
      : shelf("你的 YouTube", "", noteCard("search", "导入 YouTube cookies", message || "导入 YouTube cookies 后，这里会显示你的推荐", "#/settings/youtube"));
  };
  for (const r of feedsInfo.rows) {
    if (r.state === "hidden") continue;
    if (r.state === "login") { o += login(r.need, r.message); continue; }
    const a = feedRows[r.id];
    if (!a || (!a.items.length && a.state === "loading")) { o += shelf(r.title, "正在加载…", skelCards(8)); continue; }
    if (a.state === "hidden") continue;
    if (a.state === "login") { o += login(a.need || (r.id.startsWith("yt") ? "youtube" : "bili"), a.message); continue; }
    if (!a.items.length) {
      const freshBtn = `<button type="button" class="more fresh" data-feed-fresh="${esc(r.id)}" data-k="fresh-${esc(r.id)}" aria-label="${esc(r.title)}：刷新">刷新</button>`;
      o += shelf(r.title, "", a.state === "blocked" || a.state === "error" ? noteCard("warn", "暂时取不到", a.message)
                 : noteCard("info", r.id.endsWith("history") ? "还没有观看记录" : "暂时没有内容",
                            r.id === "updates" ? "关注的 UP 主发了新视频会出现在这里" : "过一会儿再来看看"), "", "", "", "", freshBtn);
      continue;
    }
    const allItems = feedRowItems(r.id);
    const sub = a.loading ? "正在更新…" : a.message ? a.message : FEED_SUB[r.id] || "";
    const freshBtn = `<button type="button" class="more fresh" data-feed-fresh="${esc(r.id)}" data-k="fresh-${esc(r.id)}" aria-label="${esc(r.title)}：刷新">刷新</button>`;
    const swap = a.rotate ? `<button type="button" class="more swap" data-feed-next="${esc(r.id)}" data-k="next-${esc(r.id)}" aria-label="${esc(r.title)}：换一批">换一批</button>` : "";
    const ex = feedShelfExtra[r.id];
    const moreCard = ex && ex.done ? ""
      : `<button type="button" class="card morecard" data-feed-more="${esc(r.id)}" data-k="more-${esc(r.id)}"${ex && ex.busy ? " disabled" : ""} aria-label="${esc(r.title)}：加载更多"><span class="art"><span>${ic(ex && ex.busy ? "refresh" : "plus", 22)}<b>${ex && ex.busy ? "正在加载…" : "加载更多"}</b></span></span><span class="t">&nbsp;</span><span class="s">&nbsp;</span></button>`;
    if (r.id === "updates") {
      // 关注的更新：上面一排头像，点一个只看他的（cfKey），再点一次或「全部」回来。
      const who = cfPeople(allItems), on = who.find((c) => c.key === cfKey);
      if (!on) cfKey = "";
      SHELF.updates = { title: r.title, items: () => feedRowItems("updates"), card: cardFeed, link: ["#/up", "我的关注"], filter: true, paged: "updates", freshRow: "updates" };
      o += shelf(r.title, on ? "只看「" + on.name + "」" : sub, cfItems(allItems).map(cardFeed).join("") + moreCard, "", "", "updates", cfHTML(who), freshBtn);
      continue;
    }
    const link = r.id === "bili_rec" ? ["#/bili", "B 站页"] : r.id === "yt_rec" ? ["#/yt", "YouTube 页"] : null;
    SHELF[r.id] = { title: r.title, items: () => feedRowItems(r.id), card: cardFeed, paged: FEED_PAGED_KIND[r.id] || "", freshRow: r.id, ...(link ? { link } : {}) };
    o += shelf(r.title, sub, allItems.map(cardFeed).join("") + moreCard, "", "", r.id, "", freshBtn + swap);
  }
  return o;
}

// ---------- UP 主 → 我的关注（GET api/follows；POST api/follows/sync、api/follows/tv） ----------

let fw = null, fwTimer = 0, fwShow = 60, fwQuery = "";
let fwFilter = lsGet("rootv.fwFilter", "all");
async function loadFollows(fresh) {
  if (!feedsOn()) { $("followsBox").hidden = true; return; }
  let answer;
  try { answer = await call("GET", "api/follows" + (fresh ? "?fresh=1" : "")); }
  catch (error) { if (error instanceof SignedOut) signedOut(); return; }
  if (!answer || !answer.ok) return;
  fw = answer;
  renderFollows();
  pollFollows();
}
function pollFollows() {
  clearTimeout(fwTimer);
  if (fw && fw.syncing) fwTimer = setTimeout(() => { if (route === "up" && !document.hidden) loadFollows(); }, 2500);
}
const fwKinds = [["all", "全部"], ["bilibili", "B 站"], ["youtube", "YouTube"], ["tv", "在小电视上"], ["gone", "已取关"]];
function fwMatch(f, kind) {
  return kind === "all" || (kind === "tv" ? !!f.tv : kind === "gone" ? f.unfollowed : f.site === kind && !f.unfollowed);
}
function fwSorted() {
  // 最近有新视频的在前；没记下新视频的按关注的先后。
  return fw.items.map((f, i) => [f, i]).sort((a, b) => ((b[0].latest && b[0].latest.at) || 0) - ((a[0].latest && a[0].latest.at) || 0) || a[1] - b[1]).map((x) => x[0]);
}
function renderFollows() {
  const on = feedsOn();
  $("followsBox").hidden = !on;
  if (!on) return;
  if (!fw) { $("fwList").innerHTML = '<p class="hint">正在读取你关注的 UP 主…</p>'; return; }
  const fk = focusKey();
  const s = fw.sites || {}, count = (site) => fw.items.filter((f) => f.site === site && !f.unfollowed).length;
  const parts = [];
  if (s.bilibili && s.bilibili.state !== "off") parts.push("B 站 " + count("bilibili"));
  if (s.youtube && !["hidden", "off"].includes(s.youtube.state)) parts.push("YouTube " + count("youtube"));
  parts.push(fw.syncing ? "正在同步…" : fw.synced_at ? "上次同步 " + ago(fw.synced_at) : "还没同步过");
  $("fwSum").textContent = parts.join(" · ");
  $("fwSync").disabled = !!fw.syncing;
  const notes = [];
  if (fw.message) notes.push(fw.message + liteText("fwWhere", "（「设置 → B 站账号」或「设置 → YouTube」）", EDITION));
  if (s.bilibili && s.bilibili.state === "login") notes.push("B 站：" + (s.bilibili.error || "登录已失效，请重新扫码"));
  else if (s.bilibili && s.bilibili.state === "error") notes.push("B 站这次没同步上：" + s.bilibili.error + "（先用上次的列表）");
  if (s.youtube && s.youtube.state === "login") notes.push("YouTube：" + s.youtube.error);
  else if (s.youtube && s.youtube.state === "error") notes.push("YouTube 这次没同步上：" + s.youtube.error);
  else if (s.youtube && s.youtube.state === "off" && s.youtube.error && s.bilibili && s.bilibili.state !== "off") notes.push("YouTube 订阅：" + s.youtube.error);
  if (!fw.message) notes.push("自动同步：登录时一次，之后每 6 小时一次；新关注的会出现，取关的会消失。小电视上取关了的 UP 主台不会悄悄删掉，会标「已取关」。");
  $("fwNote").textContent = notes.join(" ");
  const tv = fw.tv || {};
  $("fwCap").textContent = "小电视内存小，最多 " + (tv.max || 12) + " 个 UP 主台（现在 " + (tv.count || 0) + " / " + (tv.max || 12) + "）" +
    (tv.room && tv.room.fits === false ? "；频道列表已经满了" : "") + "；放满了要先关掉一个，关掉的随时可以再放";
  $("autoTvSw").setAttribute("aria-checked", String(!!(fw.settings && fw.settings.autotv)));
  const kinds = fwKinds.filter(([k]) => k === "all" || fw.items.some((f) => fwMatch(f, k)));
  if (!kinds.some(([k]) => k === fwFilter)) fwFilter = "all";
  $("fwChips").innerHTML = kinds.map(([k, t]) => `<button data-fwk="${k}" aria-pressed="${k === fwFilter}">${t} <em>${fw.items.filter((f) => fwMatch(f, k)).length}</em></button>`).join("");
  const q = fwQuery.toLowerCase();
  const list = fwSorted().filter((f) => fwMatch(f, fwFilter) && (!q || f.name.toLowerCase().includes(q) || (f.sign || "").toLowerCase().includes(q)));
  if (!fw.items.length) {
    $("fwList").innerHTML = `<div class="empty" style="grid-column:1/-1;padding:40px 24px"><div class="eic">${ic("up", 36)}</div><b>${fw.syncing ? "正在同步你关注的 UP 主…" : "还没有关注的 UP 主"}</b><p>${esc(fw.message || liteText("fwEmpty", "在 B 站关注的 UP 主（和 YouTube 订阅的频道）会自动列在这里，不用一个个添加。", EDITION))}</p>${fw.message ? '<a class="btn pri sm" href="#/settings/bili">去登录</a>' : ""}</div>`;
  } else if (!list.length) {
    $("fwList").innerHTML = '<p class="hint" style="grid-column:1/-1">没有找到</p>';
  } else {
    $("fwList").innerHTML = list.slice(0, fwShow).map(fwTile).join("");
  }
  $("fwMore").hidden = list.length <= fwShow;
  $("fwMore").textContent = "显示更多（还有 " + Math.max(0, list.length - fwShow) + " 个）";
  restoreFocus(fk);
}
function fwTile(f) {
  const face = `<span class="fwface">${avatarSVG(f.name || "?", 48)}${f.face ? `<img src="${esc(f.face)}" alt="" loading="lazy">` : ""}</span>`;
  const latest = f.latest && f.latest.title ? "最新：" + f.latest.title + (f.latest.at ? " · " + ago(f.latest.at) : "") : f.sign || (f.handle || "");
  const tag = f.unfollowed ? '<span class="fwtag gone">已取关</span>' : `<span class="fwtag ${f.site === "youtube" ? "yt" : ""}">${siteTag(f.site)}</span>`;
  return `<div class="fw${f.tv ? " on" : ""}${f.unfollowed ? " gone" : ""}"><button class="fwmain" data-fw="${esc(f.key)}" data-k="fw-${esc(f.key)}" aria-label="看「${esc(f.name)}」的投稿">${face}<span class="fwtx"><b>${esc(f.name)}</b><small>${tag}${esc(latest)}</small></span></button>
    <span class="fwtv"><small>${f.tv ? "在小电视上" : "放到小电视"}</small><button class="sw" role="switch" aria-checked="${!!f.tv}" data-fwtv="${esc(f.key)}" data-k="fwtv-${esc(f.key)}" aria-label="放到小电视：${esc(f.name)}"></button></span></div>`;
}
async function setFollowTv(key, on) {
  const f = fw && fw.items.find((x) => x.key === key);
  if (!f) return;
  if (!on && !confirm("把「" + f.name + "」从小电视上拿下来？这个台看到哪里会忘掉；以后可以再放。")) return;
  let answer;
  try { answer = await call("POST", "api/follows/tv", { key, on }); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  if (!answer.ok) { toast(answer.error, true); return; }
  toast(on ? "「" + f.name + "」放到小电视上了" : "「" + f.name + "」从小电视上拿下来了");
  await loadFollows();
  refresh();
  loadHome(true);
  if (dt.kind === "up" && dt.data && dt.data.key === key) loadDetail(true);
}
$("fwList").addEventListener("click", (event) => {
  const t = event.target.closest("button");
  if (!t) return;
  if (t.dataset.fwtv) { setFollowTv(t.dataset.fwtv, t.getAttribute("aria-checked") !== "true"); return; }
  if (t.dataset.fw) location.hash = "#/up/" + t.dataset.fw;
});
$("fwChips").addEventListener("click", (event) => {
  const t = event.target.closest("[data-fwk]");
  if (!t) return;
  fwFilter = t.dataset.fwk;
  lsSet("rootv.fwFilter", fwFilter);
  fwShow = 60;
  renderFollows();
});
$("fwQ").addEventListener("input", () => { fwQuery = $("fwQ").value.trim(); fwShow = 60; renderFollows(); });
$("fwMore").onclick = () => { fwShow += 120; renderFollows(); };
$("fwSync").onclick = () => busy($("fwSync"), async () => {
  const answer = await call("POST", "api/follows/sync", {});
  if (!answer.ok) { toast(answer.error, true); return; }
  fw = answer;
  toast(answer.note || "正在同步你关注的 UP 主…");
  renderFollows();
  pollFollows();
});

// ======================================================================= 片库：历史、我的片库、豆瓣
// 「历史」是自己 B 站的观看记录（GET api/feeds/history，accountfeeds.py 的 history_page）：每次打开都要新的
// （fresh=1；服务器至少隔 30 秒才真去问 B 站），「加载更多」按 B 站给的游标往下翻。每一行是首页那样的节目
// （data-play），点了按「播放到」接着看：视频是那一 P，剧集、番剧是那一集，都从看到的地方起。
// 「片库」那个标签是自己在我的片库里看过的（GET api/library/history，library.py 的 history；电脑上、小电视上看的都在，
// 一集一行）：点了从看到的地方接着放，看完了的从头放（服务器按 home.finished 定）；每行的 × 删一条，「清空片库历史」
// 两步确认后清掉（只是记录，片子不动）。「全部」里和 B 站的按时间穿插，封面上标「片库」。
// ---- 视频收藏的几个纯函数（tests/console_favs_test.mjs 截出这一段单独测） ----
function favCanonical(item) {
  if (!item || typeof item !== "object") return null;
  if (item.kind === "live") return null;
  const play = item.play && typeof item.play === "object" ? item.play : null;
  // watching 对象（正在播放的那一路）
  if (!play && (item.mode === "direct" || item.mode === "follow")) {
    if (item.item) {
      const inner = favCanonical(item.item);
      if (inner) return Object.assign({}, inner, {
        title: inner.title || item.title || item.name || inner.vid,
        art: inner.art || item.poster || "",
        duration: inner.duration || Math.round(item.duration || 0),
      });
    }
    if (item.kind === "live") return null;
    if (item.video && item.video.site && item.video.id) {
      const site = String(item.video.site).toLowerCase();
      const vid = String(item.video.id).trim();
      const title = String(item.title || item.name || vid).trim();
      return {
        key: `${site}:${vid}`, site, vid, title,
        author: String(item.name && item.name !== title ? item.name : "").slice(0, 40),
        author_id: "", face: "", art: String(item.poster || ""),
        duration: Math.max(0, Math.round(item.duration || 0)),
        play: { kind: "feed", site, id: vid, title },
      };
    }
    if (item.again && item.again.library) {
      const vid = String(item.again.library);
      const title = String(item.title || item.name || vid).trim();
      return {
        key: `library:${vid}`, site: "library", vid, title,
        author: "", author_id: "", face: "", art: String(item.poster || ""),
        duration: Math.max(0, Math.round(item.duration || 0)),
        play: { kind: "library", id: vid },
      };
    }
    return null;
  }
  const creator = item.creator && typeof item.creator === "object" ? item.creator : {};
  const art = typeof item.art === "string" ? item.art : (item.art && item.art.url ? String(item.art.url) : "");
  const title = String(item.title || (play && play.title) || "").trim();
  const duration = Math.max(0, Math.round(item.duration || (item.progress && item.progress.duration) || 0));
  const author = String(creator.name || item.subtitle || item.author || "").slice(0, 40);
  const authorId = String(creator.id || item.author_id || "");
  const face = String(creator.face || item.face || "");
  if (item.fav_key && String(item.fav_key).includes(":")) {
    const k = String(item.fav_key);
    const [site, ...rest] = k.split(":");
    const vid = rest.join(":");
    return {
      key: k, site, vid, title: title || vid, author, author_id: authorId, face, art, duration,
      play: play || { kind: site === "library" ? "library" : "feed", site, id: vid, title: title || vid },
    };
  }
  if (play && play.kind === "feed" && play.site && play.id) {
    const site = String(play.site).toLowerCase();
    const vid = String(play.id).trim();
    if (site !== "bilibili" && site !== "youtube") return null;
    const p = { kind: "feed", site, id: vid, title: title || vid };
    if (play.part > 1) p.part = Number(play.part);
    if (play.ep > 0) p.ep = Number(play.ep);
    return { key: `${site}:${vid}`, site, vid, title: title || vid, author, author_id: authorId, face, art, duration, play: p };
  }
  if (play && play.kind === "library" && play.id) {
    const vid = String(play.id).trim();
    return {
      key: `library:${vid}`, site: "library", vid, title: title || vid, author, author_id: authorId, face, art, duration,
      play: { kind: "library", id: vid },
    };
  }
  if (play && (play.kind === "web" || play.kind === "direct" || play.kind === "cast" || play.kind === "cnplat")) {
    const rawId = String(play.id || play.item || play.url || "").trim();
    if (!rawId) return null;
    const site = String(play.site || item.source || "web").toLowerCase();
    const key = site === "bilibili" && /^BV[0-9A-Za-z]{10}$/.test(rawId) ? `bilibili:${rawId}`
      : site === "youtube" && /^[A-Za-z0-9_-]{11}$/.test(rawId) ? `youtube:${rawId}`
      : (site === "qq" || site === "youku" || site === "iqiyi" || site === "mgtv") ? `${site}:${rawId}`
      : `web:${rawId}`;
    return {
      key, site: key.split(":")[0], vid: key.split(":").slice(1).join(":"),
      title: title || rawId, author, author_id: authorId, face, art, duration, play: Object.assign({}, play),
    };
  }
  const src = String(item.source || "").toLowerCase();
  const idStr = String(item.id || "").trim();
  if ((src === "bilibili" && /^(BV[0-9A-Za-z]{10}|ss\d+)$/.test(idStr)) || (src === "youtube" && /^[A-Za-z0-9_-]{11}$/.test(idStr))) {
    return {
      key: `${src}:${idStr}`, site: src, vid: idStr, title: title || idStr, author, author_id: authorId, face, art, duration,
      play: { kind: "feed", site: src, id: idStr, title: title || idStr },
    };
  }
  return null;
}
// ---- 视频收藏的纯函数到此 ----

const favs = {
  loaded: false, busy: false, items: [], keys: new Set(),
  settings: { bili_sync: true, bili_folder: "" },
  biliLogin: false, biliFolders: [], ytReady: false, ytHidden: true,
  tab: "local",
  bili: { state: "", message: "", folders: [], folder: "", items: [], page: 0, more: false, busy: false, at: 0 },
  yt: { kind: "watchlater", state: "", message: "", items: [], page: 0, more: false, busy: false, at: 0, polls: 0 },
};
let favsYtTimer = 0;

function syncPcFavBtn() {
  const btn = $("pcFavBtn");
  if (!btn) return;
  const c = watching ? favCanonical(watching) : null;
  btn.hidden = !c;
  if (!c) return;
  const on = favs.keys.has(c.key);
  btn.setAttribute("aria-pressed", String(on));
  btn.title = on ? "取消收藏" : "收藏视频";
  btn.setAttribute("aria-label", on ? "取消收藏" : "收藏视频");
}

async function loadFavs(force) {
  if (!me || isGuest() || !feedsOn()) return;
  if (favs.busy || (favs.loaded && !force)) return;
  favs.busy = true;
  let answer;
  try { answer = await call("GET", "api/favorites"); }
  catch (error) {
    favs.busy = false;
    if (error instanceof SignedOut) signedOut();
    return;
  }
  favs.busy = false;
  if (!answer || !answer.ok) return;
  favs.loaded = true;
  favs.items = Array.isArray(answer.items) ? answer.items : [];
  favs.keys = new Set(Array.isArray(answer.keys) ? answer.keys : favs.items.map((x) => x.fav_key).filter(Boolean));
  favs.settings = Object.assign({ bili_sync: true, bili_folder: "" }, answer.settings || {});
  favs.biliLogin = !!answer.bili_login;
  if (Array.isArray(answer.bili_folders) && answer.bili_folders.length) favs.biliFolders = answer.bili_folders;
  favs.ytReady = !!answer.yt_ready;
  favs.ytHidden = answer.yt_hidden !== false;
  syncPcFavBtn();
  if (route === "home") renderHome();
  if (route === "lib" && libTab === "favs") renderFavs();
}

async function toggleFavorite(rawItem, action) {
  if (!me || isGuest() || !feedsOn()) { toast("登录后可收藏视频", true); return; }
  const c = favCanonical(rawItem);
  if (!c) { toast("暂时不支持收藏这个条目", true); return; }
  let answer;
  try { answer = await call("POST", "api/favorites/toggle", { item: c, action: action || "toggle" }); }
  catch (error) {
    if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
    return;
  }
  if (!answer || !answer.ok) { toast((answer && answer.error) || "操作失败", true); return; }
  if (answer.saved) {
    favs.keys.add(answer.key);
    if (answer.item) {
      favs.items = [answer.item].concat(favs.items.filter((x) => x.fav_key !== answer.key));
    }
  } else {
    favs.keys.delete(answer.key);
    favs.items = favs.items.filter((x) => x.fav_key !== answer.key);
  }
  if (answer.bili_synced === true) {
    favs.bili.at = 0;
    toast(answer.saved ? "已收藏并同步到 B 站收藏夹" : "已取消收藏并从 B 站移除");
  } else if (answer.bili_error) {
    toast((answer.saved ? "已本地收藏" : "已取消本地收藏") + "（B 站未同步：" + answer.bili_error + "）");
  } else {
    toast(answer.saved ? "已收藏" : "已取消收藏");
  }
  syncPcFavBtn();
  if (route === "home") renderHome();
  if (route === "lib" && libTab === "favs") renderFavs();
}

function openFavs() {
  if (!favs.loaded) loadFavs(true);
  else renderFavs();
  if (favs.tab === "bilibili" && !favs.bili.items.length && !favs.bili.busy) loadBiliFavs(false, false);
  if (favs.tab === "youtube" && !favs.yt.items.length && !favs.yt.busy) loadYtFavs(false, false);
}

async function loadBiliFavs(more, fresh) {
  const b = favs.bili;
  if (b.busy) return;
  const page = more ? b.page + 1 : 1;
  b.busy = true;
  if (!more) renderFavs();
  const params = new URLSearchParams({ page: String(page) });
  if (b.folder) params.set("folder", b.folder);
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/favorites/bilibili?" + params.toString()); }
  catch (error) {
    b.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { b.state = "error"; b.message = "网络不通"; renderFavs(); }
    return;
  }
  b.busy = false;
  b.at = Date.now();
  b.state = answer.state || "error";
  b.message = answer.message || "";
  if (Array.isArray(answer.folders)) {
    b.folders = answer.folders;
    favs.biliFolders = answer.folders;
  }
  if (answer.folder) b.folder = answer.folder;
  b.page = answer.page || page;
  b.more = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  b.items = more ? b.items.concat(rows.filter((x) => !b.items.some((e) => e.id === x.id))) : rows;
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (b.state === "ready") toast("已刷新 B 站收藏夹");
  }
  renderFavs();
  if (route === "bili" && fp.bili.tab === "fav") fpRender("bili");
}

async function loadYtFavs(more, fresh) {
  clearTimeout(favsYtTimer);
  const y = favs.yt;
  if (y.busy) return;
  const page = more ? y.page + 1 : 1;
  y.busy = true;
  if (!more) renderFavs();
  const params = new URLSearchParams({ kind: y.kind, page: String(page) });
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/favorites/youtube?" + params.toString()); }
  catch (error) {
    y.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { y.state = "error"; y.message = "网络不通"; renderFavs(); }
    return;
  }
  y.busy = false;
  y.at = Date.now();
  y.state = answer.state || "error";
  y.message = answer.message || "";
  y.page = answer.page || page;
  y.more = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  if (!more) y.items = rows;
  else y.items = y.items.concat(rows.filter((x) => !y.items.some((e) => e.id === x.id)));
  if (fresh && answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  else if (fresh && !answer.loading && y.state === "ready") toast("已刷新 YouTube 收藏");
  renderFavs();
  if ((answer.loading || y.state === "loading") && y.polls < 15 && route === "lib" && libTab === "favs" && favs.tab === "youtube") {
    y.polls += 1;
    favsYtTimer = setTimeout(() => loadYtFavs(false, false), 2000);
  } else {
    y.polls = 0;
  }
}

function favsNear() {
  const m = $("main");
  if (!m || m.scrollHeight - m.scrollTop - m.clientHeight > 600) return;
  if (favs.tab === "bilibili" && favs.bili.state === "ready" && favs.bili.more && !favs.bili.busy) {
    loadBiliFavs(true, false);
  } else if (favs.tab === "youtube" && favs.yt.state === "ready" && favs.yt.more && !favs.yt.busy) {
    loadYtFavs(true, false);
  }
}

function renderFavs() {
  const box = $("favsBox");
  if (!box) return;
  if (!feedsOn()) {
    box.innerHTML = `<div class="fav-empty"><b>当前模式不支持视频收藏</b>仅自建服务与电脑客户端可用。</div>`;
    return;
  }
  const tabs = [["local", `本地收藏${favs.items.length ? " " + favs.items.length : ""}`], ["bilibili", "B 站收藏夹"]];
  if (!favs.ytHidden) tabs.push(["youtube", "YouTube"]);
  if (favs.tab === "youtube" && favs.ytHidden) favs.tab = "local";
  let syncHTML = "";
  if (favs.tab === "local" || favs.tab === "bilibili") {
    const folderOpts = favs.biliFolders.length
      ? `<select id="favBiliFolder" aria-label="同步目标收藏夹"><option value="">默认收藏夹</option>${favs.biliFolders.map((f) => `<option value="${esc(f.id)}"${favs.settings.bili_folder === f.id ? " selected" : ""}>${esc(f.title)}</option>`).join("")}</select>`
      : "";
    syncHTML = `<span class="fav-sync">同步 B 站<button class="sw" role="switch" aria-checked="${favs.settings.bili_sync}" id="favBiliSync" aria-label="收藏 B 站视频时同步写回 B 站收藏夹"></button>${favs.settings.bili_sync ? folderOpts : ""}</span>`;
  }
  let body = "";
  if (favs.tab === "local") {
    body = favs.items.length
      ? `<div class="wgrid">${favs.items.map(cardFeed).join("")}</div>`
      : `<div class="fav-empty"><b>还没有本地收藏</b>播放视频时点右上角星标，或在任意视频卡片上右键 / 点 ⋯ 即可收藏。</div>`;
  } else if (favs.tab === "bilibili") {
    const b = favs.bili;
    const foldersHTML = b.folders.length
      ? `<div class="fav-folders" role="group" aria-label="B 站收藏夹">${b.folders.map((f) => `<button type="button" data-fav-folder="${esc(f.id)}" aria-pressed="${b.folder === f.id}">${esc(f.title)}<small>${f.count || 0}</small></button>`).join("")}</div>`
      : "";
    if (b.state === "login") {
      body = `<div class="fav-empty"><b>尚未登录 B 站</b>${esc(b.message || "先在「设置 → B 站账号」扫码登录 B 站")}<br><a class="btn sm" style="margin-top:12px" href="#/settings/bili">去扫码登录</a></div>`;
    } else if (b.busy && !b.items.length) {
      body = foldersHTML + `<div class="wgrid">${skelCards(8)}</div>`;
    } else if (b.state === "blocked" || b.state === "error") {
      body = foldersHTML + `<div class="fav-empty"><b>加载失败</b>${esc(b.message || "暂时取不到 B 站收藏夹")}</div>`;
    } else if (!b.items.length) {
      body = foldersHTML + `<div class="fav-empty"><b>这个收藏夹是空的</b>在 B 站或播放器里收藏视频后会显示在这里。</div>`;
    } else {
      body = foldersHTML + `<div class="wgrid">${b.items.map(cardFeed).join("")}</div>` +
        (b.more ? `<div class="fav-more"><button type="button" class="ghost" data-fav-more="bilibili"${b.busy ? " disabled" : ""}>${b.busy ? "加载中…" : "加载更多"}</button></div>` : "");
    }
  } else {
    const y = favs.yt;
    const kindHTML = `<div class="fav-folders" role="group" aria-label="YouTube 收藏分类">
      <button type="button" data-fav-ytkind="watchlater" aria-pressed="${y.kind === "watchlater"}">稍后再看</button>
      <button type="button" data-fav-ytkind="liked" aria-pressed="${y.kind === "liked"}">赞过的视频</button>
    </div>`;
    if (y.state === "login") {
      body = kindHTML + `<div class="fav-empty"><b>YouTube 需要登录</b>${esc(y.message || "在「设置 → YouTube」导入 cookies 后可查看稍后再看和赞过的视频。")}<br><a class="btn sm" style="margin-top:12px" href="#/settings/youtube">去设置</a></div>`;
    } else if ((y.busy || y.state === "loading") && !y.items.length) {
      body = kindHTML + `<div class="wgrid">${skelCards(8)}</div>`;
    } else if (y.state === "error" || y.state === "blocked") {
      body = kindHTML + `<div class="fav-empty"><b>加载失败</b>${esc(y.message || "暂时取不到 YouTube 收藏")}</div>`;
    } else if (!y.items.length) {
      body = kindHTML + `<div class="fav-empty"><b>这里还没有视频</b>去 YouTube 添加到「稍后再看」或点赞后再刷新看看。</div>`;
    } else {
      body = kindHTML + `<div class="wgrid">${y.items.map(cardFeed).join("")}</div>` +
        (y.more ? `<div class="fav-more"><button type="button" class="ghost" data-fav-more="youtube"${y.busy ? " disabled" : ""}>${y.busy ? "加载中…" : "加载更多"}</button></div>` : "");
    }
  }
  box.innerHTML = `<div class="fav-bar"><div class="chips" role="group" aria-label="收藏来源">${tabs.map(([id, label]) => `<button type="button" data-fav-tab="${id}" aria-pressed="${favs.tab === id}">${esc(label)}</button>`).join("")}</div>${syncHTML}<button type="button" class="btn sm" data-fav-fresh="1">刷新</button></div>${body}`;
}

if ($("favsBox")) {
  $("favsBox").addEventListener("click", async (event) => {
    const tabBtn = event.target.closest("[data-fav-tab]");
    if (tabBtn) {
      const next = tabBtn.dataset.favTab;
      if (next !== favs.tab) {
        favs.tab = next;
        renderFavs();
        if (next === "bilibili" && !favs.bili.items.length && !favs.bili.busy) loadBiliFavs(false, false);
        if (next === "youtube" && !favs.yt.items.length && !favs.yt.busy) loadYtFavs(false, false);
      }
      return;
    }
    const folderBtn = event.target.closest("[data-fav-folder]");
    if (folderBtn) {
      const fid = folderBtn.dataset.favFolder;
      if (fid && fid !== favs.bili.folder) {
        favs.bili.folder = fid;
        favs.bili.items = [];
        favs.bili.page = 0;
        favs.bili.more = false;
        loadBiliFavs(false, false);
      }
      return;
    }
    const ytBtn = event.target.closest("[data-fav-ytkind]");
    if (ytBtn) {
      const kind = ytBtn.dataset.favYtkind;
      if (kind && kind !== favs.yt.kind) {
        favs.yt.kind = kind;
        favs.yt.items = [];
        favs.yt.page = 0;
        favs.yt.more = false;
        favs.yt.polls = 0;
        loadYtFavs(false, false);
      }
      return;
    }
    if (event.target.closest("[data-fav-fresh]")) {
      if (favs.tab === "bilibili") loadBiliFavs(false, true);
      else if (favs.tab === "youtube") { favs.yt.polls = 0; loadYtFavs(false, true); }
      else { await loadFavs(true); toast("已刷新收藏"); }
      return;
    }
    const moreBtn = event.target.closest("[data-fav-more]");
    if (moreBtn) {
      if (moreBtn.dataset.favMore === "bilibili") loadBiliFavs(true, false);
      else if (moreBtn.dataset.favMore === "youtube") loadYtFavs(true, false);
      return;
    }
    if (event.target.closest("#favBiliSync")) {
      const next = !favs.settings.bili_sync;
      try {
        const res = await call("POST", "api/favorites/settings", { bili_sync: next });
        if (res && res.ok) {
          favs.settings = Object.assign({}, favs.settings, res.settings);
          toast(next ? "已开启：收藏 B 站视频将同步到 B 站收藏夹" : "已关闭 B 站收藏夹自动同步");
          renderFavs();
        }
      } catch (_) { toast("设置保存失败", true); }
    }
  });
  $("favsBox").addEventListener("change", async (event) => {
    const sel = event.target.closest("#favBiliFolder");
    if (!sel) return;
    const folder = sel.value || "";
    try {
      const res = await call("POST", "api/favorites/settings", { bili_folder: folder });
      if (res && res.ok) {
        favs.settings = Object.assign({}, favs.settings, res.settings);
        toast("已切换默认同步收藏夹");
      }
    } catch (_) { toast("设置保存失败", true); }
  });
}

// ---- 优酷腾讯的几个纯函数（tests/console_cnplat_test.mjs 截出这一段单独测） ----
function cnPlatLabel(site) {
  return site === "qq" ? "腾讯视频" : site === "youku" ? "优酷" : site === "iqiyi" ? "爱奇艺" : site === "mgtv" ? "芒果 TV" : String(site || "");
}
function cnSafeUrl(site, url) {
  const s = String(url || "").trim();
  if (!s) return "";
  try {
    const u = new URL(s);
    if (u.protocol !== "https:" && u.protocol !== "http:") return "";
    const h = u.hostname.toLowerCase();
    if (site === "qq") return (h === "qq.com" || h.endsWith(".qq.com")) ? u.href : "";
    if (site === "youku") return (h === "youku.com" || h.endsWith(".youku.com")) ? u.href : "";
    if (site === "iqiyi") return (h === "iqiyi.com" || h.endsWith(".iqiyi.com")) ? u.href : "";
    if (site === "mgtv") return (h === "mgtv.com" || h.endsWith(".mgtv.com")) ? u.href : "";
    return "";
  } catch (_) { return ""; }
}
function cnPlayPayload(item, epIndex) {
  if (!item || !item.site) return null;
  const eps = Array.isArray(item.episodes) ? item.episodes : [];
  const ep = eps[epIndex || 0];
  const rawUrl = (ep && ep.url) || item.url || "";
  const url = cnSafeUrl(item.site, rawUrl);
  if (!url) return null;
  const title = item.title || cnPlatLabel(item.site);
  const epTitle = ep && ep.title ? ep.title : "";
  return {
    site: item.site,
    id: item.raw_id || item.id || url,
    url,
    title: epTitle && epTitle !== title ? `${title} · ${epTitle}` : title,
    episode: epTitle,
    art: item.art || "",
    play: { kind: "cnplat", site: item.site, id: item.raw_id || item.id || url, url, title },
  };
}
// ---- 优酷腾讯的纯函数到此 ----

const CN_TABS = [["tv", "热播剧集"], ["movie", "热门电影"], ["anime", "热门动漫"], ["variety", "热门综艺"], ["history", "观看历史"], ["fav", "我的收藏"], ["liked", "我的点赞"]];
const CN_CATALOG_TABS = new Set(["tv", "movie", "anime", "variety"]);
const CN_HISTORY_URL = {
  qq: "https://v.qq.com/biu/u/history/",
  youku: "https://www.youku.com/profile/history",
  iqiyi: "https://www.iqiyi.com/u/record",
  mgtv: "https://www.mgtv.com/",
};
const CN_LOGIN_URL = {
  qq: "https://v.qq.com/",
  youku: "https://www.youku.com/",
  iqiyi: "https://www.iqiyi.com/",
  mgtv: "https://www.mgtv.com/",
};
const CN_BOX_ID = { qq: "cnQqBox", youku: "cnYoukuBox", iqiyi: "cnIqiyiBox", mgtv: "cnMgtvBox" };
const cnItemCache = new Map();

async function loadCNStatus(force) {
  if (!feedsOn() || (cn.loaded && !force)) return false;
  try {
    const res = await call("GET", "api/cnplat/status");
    if (res && res.ok) {
      cn.loaded = true;
      if (res.sessions) cn.sessions = res.sessions;
      if (Array.isArray(res.recent)) cn.recent = res.recent;
      if (Array.isArray(res.likes)) cn.likes = res.likes;
      return true;
    }
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
  }
  return false;
}

async function loadCNHistory(site, fresh) {
  if (!isCNSite(site)) return;
  if (!feedsOn()) return;
  const h = cn[site].hist;
  if (h.busy || (!fresh && h.at && Date.now() - h.at < 30000)) return;
  h.busy = true;
  if (route === site && cn[site].tab === "history") renderCNPage(site);
  let answer;
  try { answer = await call("GET", `api/cnplat/history?site=${site}${fresh ? "&fresh=1" : ""}`); }
  catch (error) {
    h.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { h.state = "error"; h.message = "网络不通，请稍后重试"; if (route === site && cn[site].tab === "history") renderCNPage(site); }
    return;
  }
  h.busy = false;
  if (!answer || !answer.ok) {
    h.state = "error"; h.message = (answer && answer.error) || "观看历史拉取失败";
    if (route === site && cn[site].tab === "history") renderCNPage(site);
    return;
  }
  h.at = Date.now();
  h.state = answer.state || "ready";
  h.remote = !!answer.remote;
  h.message = answer.message || "";
  h.items = Array.isArray(answer.items) ? answer.items : [];
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (h.remote) toast(`已同步${cnPlatLabel(site)}真实观看历史`);
    else if (h.state === "login") toast(h.message || "请先扫码登录");
  }
  if (route === site && cn[site].tab === "history") renderCNPage(site);
}

async function loadCNFavorites(site, fresh) {
  if (!isCNSite(site) || !feedsOn()) return;
  const f = cn[site].favs;
  if (f.busy || (!fresh && f.at && Date.now() - f.at < 30000)) return;
  f.busy = true;
  if (route === site && cn[site].tab === "fav") renderCNPage(site);
  let answer;
  try { answer = await call("GET", `api/cnplat/favorites?site=${site}${fresh ? "&fresh=1" : ""}`); }
  catch (error) {
    f.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { f.state = "error"; f.message = "网络不通，请稍后重试"; if (route === site && cn[site].tab === "fav") renderCNPage(site); }
    return;
  }
  f.busy = false;
  if (!answer || !answer.ok) {
    f.state = "error"; f.message = (answer && answer.error) || "收藏列表拉取失败";
    if (route === site && cn[site].tab === "fav") renderCNPage(site);
    return;
  }
  f.at = Date.now();
  f.state = answer.state || "login";
  f.remote = !!answer.remote;
  f.message = answer.message || "";
  f.items = Array.isArray(answer.items) ? answer.items : [];
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (f.remote) toast(`已同步${cnPlatLabel(site)}账号追剧/收藏`);
    else if (f.state === "unsupported") toast(f.message || `已刷新${cnPlatLabel(site)}本地收藏`);
    else if (f.state === "login") toast(f.message || "请先扫码登录");
  }
  if (route === site && cn[site].tab === "fav") renderCNPage(site);
}

function openCNPlat(site) {
  if (!isCNSite(site)) return;
  if (!feedsOn()) { cn[site].waitingData = !data; renderCNPage(site); return; }
  cn[site].waitingData = false;
  loadCNStatus(false).then((changed) => { if (changed && route === site) renderCNPage(site); });
  if (!favs.loaded) loadFavs(false).then(() => { if (route === site && cn[site].tab === "fav") renderCNPage(site); });
  const st = cn[site];
  if (st.tab === "history") loadCNHistory(site, false);
  else if (st.tab === "fav") loadCNFavorites(site, false);
  else if (CN_CATALOG_TABS.has(st.tab) && !st.searched && !st.items.length && !st.busy) loadCNCatalog(site, false, false);
  else renderCNPage(site);
}

function cnNear() {
  if (!isCNSite(route)) return;
  const st = cn[route];
  if (!st || st.busy || !st.more) return;
  if (!st.searched && !CN_CATALOG_TABS.has(st.tab)) return;
  const m = $("main");
  if (m.scrollHeight - m.scrollTop - m.clientHeight >= FP.NEAR_PX) {
    if (st.searched) searchCN(route, st.q, true, false);
    else loadCNCatalog(route, true, false);
  }
}

async function loadCNCatalog(site, more, fresh) {
  const st = cn[site];
  if (!st || st.busy) return;
  const page = more ? st.page + 1 : 1;
  st.busy = true; st.error = "";
  if (!more) renderCNPage(site);
  const params = new URLSearchParams({ site, tab: st.tab, page: String(page) });
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/cnplat/catalog?" + params.toString()); }
  catch (error) {
    st.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { st.error = "网络不通，请稍后重试"; renderCNPage(site); }
    return;
  }
  st.busy = false;
  if (!answer || !answer.ok) { st.error = (answer && answer.error) || "加载失败"; renderCNPage(site); return; }
  st.page = answer.page || page;
  st.more = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) cnItemCache.set(it.id, it);
  st.items = more ? st.items.concat(rows.filter((x) => !st.items.some((e) => e.id === x.id))) : rows;
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else toast(`已刷新${cnPlatLabel(site)}（换了新一批）`);
  }
  renderCNPage(site);
  if (fresh && !more) $("main").scrollTop = 0;
  requestAnimationFrame(() => cnNear());
}

async function searchCN(site, q, more, fresh) {
  const st = cn[site];
  if (!st) return;
  const kw = String(q || "").trim();
  st.q = kw;
  if (!kw) { st.searched = false; st.items = []; st.page = 0; st.more = false; loadCNCatalog(site, false, false); return; }
  if (st.busy) return;
  const page = more ? st.page + 1 : 1;
  st.searched = true; st.busy = true; st.error = "";
  if (!more) renderCNPage(site);
  const params = new URLSearchParams({ site, q: kw, page: String(page) });
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/cnplat/search?" + params.toString()); }
  catch (error) {
    st.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { st.error = "网络不通，请稍后重试"; renderCNPage(site); }
    return;
  }
  st.busy = false;
  if (!answer || !answer.ok) { st.error = (answer && answer.error) || "搜索失败"; renderCNPage(site); return; }
  st.page = answer.page || page;
  st.more = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) cnItemCache.set(it.id, it);
  st.items = more ? st.items.concat(rows.filter((x) => !st.items.some((e) => e.id === x.id))) : rows;
  if (fresh && answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  renderCNPage(site);
}

async function cnSearchPage(site) {
  const q = $("bsQuery").value.trim().replace(/\s+/g, " ");
  const st = cn[site];
  if (!q) { st.pageQ = ""; st.pageItems = []; bsSay(`输入片名搜索${cnPlatLabel(site)}正片资源`); renderSearch(); return; }
  st.pageQ = q; st.pageBusy = true;
  bsSay(`正在${cnPlatLabel(site)}搜索「${q}」…`, "busy");
  let answer;
  try { answer = await call("GET", "api/cnplat/search?" + new URLSearchParams({ site, q, page: "1" }).toString()); }
  catch (error) {
    st.pageBusy = false;
    if (error instanceof SignedOut) signedOut(); else bsSay("网络不通，请稍后重试", "bad");
    return;
  }
  st.pageBusy = false;
  if (searchSrc !== site) return;
  if (!answer || !answer.ok) { st.pageItems = []; bsSay((answer && answer.error) || "搜索失败", "bad"); renderSearch(); return; }
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) cnItemCache.set(it.id, it);
  st.pageItems = rows;
  bsSay(rows.length ? `${cnPlatLabel(site)}找到 ${rows.length} 条「${q}」结果` : `没有搜到「${q}」`);
  renderSearch();
}

function cnCardHTML(it) {
  const badge = it.badge ? `<span class="cn-badge">${esc(it.badge)}</span>` : "";
  const score = it.score ? `<span class="cn-score">★ ${esc(it.score)}</span>` : "";
  const media = it.art ? `<img src="${esc(it.art)}" alt="" loading="lazy" decoding="async">` : `<span class="ph-art">${esc(it.title)}</span>`;
  const sub = [it.year, it.area, it.subtitle].filter(Boolean).join(" · ") || (it.ep_count ? `共 ${it.ep_count} 集` : cnPlatLabel(it.site));
  return `<button type="button" class="cn-card" data-cn-open="${esc(it.id)}"><span class="art">${media}${badge}${score}</span><span class="t">${esc(it.title)}</span><span class="s">${esc(sub)}</span></button>`;
}

function renderCNSearchHits(site, box) {
  const st = cn[site];
  const tip = `<div class="ps-search-tip"><span>电脑上点击默认走 RooTV 内嵌官方播放器（支持扫码登录 VIP 1080P/4K）</span><a class="linkbtn" href="#/${site}">打开${cnPlatLabel(site)}频道 ›</a></div>`;
  if (!st.pageQ && !st.pageBusy) { box.innerHTML = tip; return; }
  box.innerHTML = tip + (st.pageItems.length
    ? `<div class="cn-grid">${st.pageItems.map(cnCardHTML).join("")}</div>`
    : (st.pageBusy ? `<p class="hint">正在检索…</p>` : `<p class="hint">暂无结果，换个关键词试试。</p>`));
}

function renderCNPage(site) {
  const box = $(CN_BOX_ID[site] || "cnQqBox");
  if (!box) return;
  const label = cnPlatLabel(site);
  if (!feedsOn()) {
    setKeepImgs(box, !data
      ? `<p class="hint">正在连接电视服务…</p>`
      : `<div class="fav-empty"><b>当前模式不支持${label}</b>仅自建服务与电脑客户端可用。</div>`);
    return;
  }
  const st = cn[site];
  const sess = cn.sessions[site] || { logged_in: false };
  const isMac = hasMacWindowBridge();
  const loginPill = `<span class="cn-login-pill${sess.logged_in ? " on" : ""}"><i></i>${sess.logged_in ? "已登录 · VIP 播放就绪" : "未登录"}</span>`;
  const loginBtn = isMac
    ? `<button type="button" class="btn sm${sess.logged_in ? "" : " pri"}" data-cn-login="${site}">${sess.logged_in ? "重新扫码 / 切换账号" : "扫码登录" + label}</button>${sess.logged_in ? `<button type="button" class="ghost sm" data-cn-logout="${site}">退出登录</button>` : ""}`
    : `<a class="btn sm" href="${esc(CN_LOGIN_URL[site] || "https://v.qq.com/")}" target="_blank" rel="noopener noreferrer">打开官网登录</a>`;
  const headHTML = `<header class="cn-head"><h1 class="lt">${label}</h1><p class="hint">${isMac ? "内置官方播放内核，支持 VIP 1080P/4K 完整播放" : "浏览器模式下将在新标签打开官方播放页"}</p><span class="sp"></span><div class="cn-head-acts">${loginPill}${loginBtn}<button type="button" class="btn sm" data-cn-fresh="${site}"${st.busy ? " disabled" : ""}>${st.busy ? "刷新中…" : "刷新"}</button></div></header>`;
  const barHTML = `<div class="cn-bar"><form class="cn-search" data-cn-form="${site}" autocomplete="off">${ic("search", 17)}<input type="search" value="${esc(st.q)}" placeholder="搜索${label}剧集、电影、动漫、综艺" maxlength="80"><button type="submit" class="btn sm pri">搜索</button></form>${st.searched ? `<button type="button" class="ghost sm" data-cn-back="${site}">返回榜单</button>` : ""}</div>`;
  const tabsHTML = !st.searched
    ? `<div class="chips cn-tabs" role="group" aria-label="${label}分类">${CN_TABS.map(([id, t]) => `${id === "history" ? `<span class="tab-sep" aria-hidden="true"></span>` : ""}<button type="button" data-cn-tab="${id}" data-cn-site="${site}" aria-pressed="${st.tab === id}">${t}</button>`).join("")}</div>`
    : "";
  let body = "";
  if (!st.searched && st.tab === "history") {
    const h = st.hist || { items: [], state: "", remote: false, message: "", busy: false };
    const localRecent = (cn.recent || []).filter((r) => r.site === site);
    const list = (h.items && h.items.length) ? h.items : (h.remote ? [] : localRecent);
    const officialUrl = CN_HISTORY_URL[site] || "";
    const officialBtn = officialUrl
      ? (isMac
          ? `<button type="button" class="btn sm" data-cn-official="${site}" data-cn-url="${esc(officialUrl)}" data-cn-title="${label} · 官网观看历史">打开官网观看历史</button>`
          : `<a class="btn sm" href="${esc(officialUrl)}" target="_blank" rel="noopener noreferrer">打开官网观看历史</a>`)
      : "";
    const loginGuide = (h.state === "login" && isMac)
      ? `<button type="button" class="btn sm pri" data-cn-login="${site}">扫码登录同步真实观看历史</button>` : "";
    const clearBtn = localRecent.length ? `<button type="button" class="ghost sm" data-cn-hclear="${site}">清空本地记录</button>` : "";
    const subHint = h.busy && !list.length
      ? `正在拉取${label}账号观看历史…`
      : h.remote
      ? `已同步账号真实观看历史 · 共 ${list.length} 条`
      : h.state === "login"
      ? (h.message || `请先扫码登录${label}以同步真实观看历史`)
      : h.message || `在 RooTV 观看过的${label}记录${list.length ? ` · 共 ${list.length} 条` : ""}`;
    body = `<div class="cn-subbar"><p class="hint">${esc(subHint)}</p><div class="cn-subbar-acts">${loginGuide}${officialBtn}${clearBtn}</div></div>`;
    if (h.busy && !list.length) {
      body += `<p class="hint">正在同步账号观看记录…</p>`;
    } else if (!list.length) {
      body += `<div class="fav-empty"><b>${h.state === "login" ? `未同步${label}账号历史` : `还没有${label}观看历史`}</b>${h.state === "login" ? `点击上方「扫码登录同步真实观看历史」即可拉取你账号里的真实播放记录。` : `在${label}观看任意剧集或电影后会自动出现在这里。`}</div>`;
    } else {
      body += `<div class="cn-grid">${list.map((r) => {
        const fakeId = "rc:" + r.id + ":" + (r.at || 0);
        const pct = r.duration > 0 ? (r.done ? 100 : Math.min(100, Math.round((r.position || 0) * 100 / r.duration))) : (r.done ? 100 : 0);
        const progText = r.done ? "已看完" : (r.position > 0 ? "看到 " + clock(r.position) : "");
        const subParts = [r.episode, progText, r.device, r.at ? ago(r.at) : ""].filter(Boolean).join(" · ");
        cnItemCache.set(fakeId, { id: fakeId, raw_id: r.id, site: r.site, title: r.title, subtitle: subParts || "继续观看", art: r.art, url: r.url, episodes: [] });
        const pbarHTML = pct > 0 ? `<span class="cn-pbar"><i style="width:${pct}%"></i></span>` : "";
        const media = r.art ? `<img src="${esc(r.art)}" alt="" loading="lazy" decoding="async">` : `<span class="ph-art">${esc(r.title)}</span>`;
        const card = `<button type="button" class="cn-card" data-cn-open="${esc(fakeId)}"><span class="art">${media}${pbarHTML}</span><span class="t">${esc(r.title)}</span><span class="s">${esc(subParts || "继续观看")}</span></button>`;
        const delBtn = !r.remote ? `<button type="button" class="cn-card-del" data-cn-hdel="${site}" data-cn-url="${esc(r.url)}" aria-label="删除「${esc(r.title)}」观看记录" title="删除记录">${ic("x", 13)}</button>` : "";
        return `<div class="cn-card-wrap">${card}${delBtn}</div>`;
      }).join("")}</div>`;
    }
  } else if (!st.searched && st.tab === "fav") {
    const f = st.favs || { items: [], state: "", remote: false, message: "", busy: false };
    const remoteItems = (f.state === "ready" && f.remote && Array.isArray(f.items)) ? f.items : [];
    const remoteUrls = new Set(remoteItems.map((r) => r.url).filter(Boolean));
    const localFavs = (favs.items || []).filter((x) => {
      if (x.source !== site) return false;
      const u = (x.play && x.play.url) || "";
      return !u || !remoteUrls.has(u);
    });
    const combined = [
      ...remoteItems.map((r) => {
        const fakeId = "rfv:" + r.id;
        const it = {
          id: fakeId, raw_id: r.raw_id || r.id, site: r.site || site,
          title: r.title, subtitle: r.subtitle || label, badge: r.badge || "",
          art: r.art || "", url: r.url || "", episodes: [],
        };
        cnItemCache.set(fakeId, it);
        return it;
      }),
      ...localFavs.map((x) => {
        const fakeId = "fv:" + (x.fav_key || x.id);
        const it = {
          id: fakeId, raw_id: (x.play && x.play.id) || x.id, site,
          title: x.title, subtitle: x.subtitle || label,
          art: (x.art && x.art.url) || "", url: (x.play && x.play.url) || "", episodes: [],
        };
        cnItemCache.set(fakeId, it);
        return it;
      }),
    ];
    const subHint = f.busy && !combined.length
      ? `正在拉取${label}账号追剧/收藏…`
      : f.state === "ready" && f.remote
      ? `已同步账号追剧/收藏 · 共 ${combined.length} 条${localFavs.length ? `（含 RooTV 本地收藏 ${localFavs.length} 条）` : ""}`
      : f.state === "unsupported"
      ? `已登录 · ${f.message || `${label}暂不支持自动同步云端追剧列表，以下为 RooTV 本地收藏`}`
      : f.state === "login"
      ? (f.message || `请先扫码登录${label}`)
      : f.message || `RooTV 本地收藏${combined.length ? ` · 共 ${combined.length} 条` : ""}`;
    const loginGuide = (f.state === "login" && isMac)
      ? `<button type="button" class="btn sm pri" data-cn-login="${site}">扫码登录同步追剧</button>` : "";
    body = `<div class="cn-subbar"><p class="hint">${esc(subHint)}</p><div class="cn-subbar-acts">${loginGuide}</div></div>`;
    if (f.busy && !combined.length) {
      body += `<p class="hint">正在同步账号收藏…</p>`;
    } else if (!combined.length) {
      body += `<div class="fav-empty"><b>还没有收藏${label}视频</b>${f.state === "login" ? `点击上方「扫码登录同步追剧」或` : ""}在剧集/电影详情页点「收藏视频」，即可收藏到这里。</div>`;
    } else {
      body += `<div class="cn-grid">${combined.map(cnCardHTML).join("")}</div>`;
    }
  } else if (!st.searched && st.tab === "liked") {
    const siteLikes = (cn.likes || []).filter((r) => r.site === site);
    if (!siteLikes.length) {
      body = `<div class="fav-empty"><b>还没有点赞${label}视频</b>打开任意剧集或电影详情页，点击「点赞」即可收藏到这里。</div>`;
    } else {
      body = `<div class="cn-grid">${siteLikes.map((r) => {
        const fakeId = "lk:" + r.id + ":" + (r.at || 0);
        cnItemCache.set(fakeId, { id: fakeId, raw_id: r.id, site: r.site, title: r.title, subtitle: r.episode || (r.at ? ago(r.at) : label), art: r.art, url: r.url, episodes: [] });
        return cnCardHTML(cnItemCache.get(fakeId));
      }).join("")}</div>`;
    }
  } else if (st.busy && !st.items.length) body = `<p class="hint">正在加载${label}…</p>`;
  else if (st.error && !st.items.length) body = `<div class="fav-empty"><b>加载失败</b>${esc(st.error)}</div>`;
  else if (!st.items.length) body = `<div class="fav-empty"><b>暂无内容</b>换个关键词或点「刷新」试试。</div>`;
  else body = `<div class="cn-grid">${st.items.map(cnCardHTML).join("")}</div>` + (st.more ? `<div class="ps-more"><button type="button" class="ghost" data-cn-more="${site}"${st.busy ? " disabled" : ""}>${st.busy ? "加载中…" : "加载更多"}</button></div>` : "");
  setKeepImgs(box, headHTML + barHTML + tabsHTML + body);
}

function canCastCNToPc() {
  return !hasMacWindowBridge() && !!(remotePcInfo() && remotePcInfo().online);
}

function openCNSheet(item) {
  if (!item) return;
  const sheet = $("cnSheet"), titleEl = $("cnSheetTitle"), subEl = $("cnSheetSub"), bodyEl = $("cnSheetBody");
  if (!sheet) return;
  if (!anyOverlay()) lastFocus = document.activeElement;
  for (const id of SHEETS) if (id !== "cnSheet") $(id).hidden = true;
  titleEl.textContent = item.title || cnPlatLabel(item.site);
  subEl.textContent = [cnPlatLabel(item.site), item.year, item.area, item.type_name, item.score ? "★ " + item.score : ""].filter(Boolean).join(" · ");
  const media = item.art ? `<img src="${esc(item.art)}" alt="">` : "";
  const eps = Array.isArray(item.episodes) ? item.episodes : [];
  const fPayload = cnPlayPayload(item, 0);
  const faved = fPayload ? favs.keys.has(`${fPayload.site}:${fPayload.id}`) : false;
  const liked = fPayload ? (cn.likes || []).some((r) => r.site === fPayload.site && r.url === fPayload.url) : false;
  const epHTML = eps.length
    ? `<h4 style="margin:12px 0 6px;font-size:13.5px;color:var(--label-2)">选集（共 ${eps.length} 集）</h4><div class="cn-epgrid">${eps.map((ep, idx) => `<button type="button" class="cn-epbtn${ep.vip ? " vip" : ""}" data-cn-play="${esc(item.id)}" data-cn-ep="${idx}" data-cn-mode="official" title="${esc(ep.title)}">${esc(ep.title)}</button>`).join("")}</div>`
    : "";
  const canCastPc = canCastCNToPc();
  const onTv = currentTarget() !== PC;
  const primaryMode = canCastPc ? "pc_cn" : "official";
  const primaryLabel = canCastPc
    ? "投到电脑剧场窗（VIP / 4K）"
    : hasMacWindowBridge()
    ? "立即播放（支持 VIP / 4K）"
    : "打开官方播放页";
  const secondaryBrowserBtn = canCastPc
    ? `<button type="button" class="btn sm" data-cn-play="${esc(item.id)}" data-cn-ep="0" data-cn-mode="official">本机浏览器打开官网</button>`
    : "";
  const nativeBtn = onTv
    ? `<button type="button" class="btn sm" data-cn-play="${esc(item.id)}" data-cn-ep="0" data-cn-mode="native">尝试投到小电视（仅无加密视频）</button>`
    : "";
  bodyEl.innerHTML = `<div class="cn-detail">
      ${media ? `<div class="cn-detail-art">${media}</div>` : ""}
      <div class="cn-detail-info">
        <p>${esc(item.subtitle || "点击下方按钮开始播放，登录账号后可完整观看 VIP 1080P/4K 正片。")}</p>
        <div class="cn-acts">
          <button type="button" class="btn sm pri" data-cn-play="${esc(item.id)}" data-cn-ep="0" data-cn-mode="${primaryMode}">${ic("play", 15)}${primaryLabel}</button>
          ${secondaryBrowserBtn}
          ${nativeBtn}
          <button type="button" class="btn sm" data-cn-fav="${esc(item.id)}">${ic("star", 15)}${faved ? "取消收藏" : "收藏视频"}</button>
          <button type="button" class="btn sm" data-cn-pl="${esc(item.id)}">${ic("list", 15)}+ 片单</button>
          <button type="button" class="btn sm${liked ? " liked" : ""}" data-cn-like="${esc(item.id)}">${liked ? "已点赞" : "点赞"}</button>
        </div>
      </div>
    </div>${epHTML}`;
  $("scrim").hidden = sheet.hidden = false;
}

async function playCNItem(item, epIndex, mode) {
  const payload = cnPlayPayload(item, epIndex);
  if (!payload) { toast("播放链接无效", true); return; }
  if (mode === "native") {
    if (currentTarget() === PC) {
      toast(`${cnPlatLabel(payload.site)}正片含官方版权加密，请点「立即播放（支持 VIP / 4K）」`, true);
      return;
    }
    closeSheets(true);
    return play({ kind: "cast", url: payload.url, title: payload.title }, null, payload.title, payload.art);
  }
  closeSheets(true);
  if (mode === "pc_cn" || (!hasMacWindowBridge() && currentTarget() === REMOTE_PC && remotePcInfo()?.online && mode === "official")) {
    await sendPcCmd("open_cn", {
      site: payload.site,
      url: payload.url,
      title: payload.title,
      art: payload.art || "",
    }, "已投到电脑剧场窗：" + shortText(payload.title, 18));
    return;
  }
  if (feedsOn()) {
    call("POST", "api/cnplat/watch", {
      site: payload.site, id: payload.id, url: payload.url,
      title: item.title || payload.title, episode: payload.episode || "", poster: payload.art || "",
    }).then((res) => { if (res && res.ok && Array.isArray(res.recent)) { cn.recent = res.recent; if (route === payload.site) renderCNPage(payload.site); } }).catch(() => {});
  }
  if (hasMacWindowBridge()) {
    try {
      cn.player = { active: true, site: payload.site, title: payload.title, url: payload.url, pip: false, pinned: false, art: payload.art || "" };
      renderMini();
      window.webkit.messageHandlers.rootvWindow.postMessage({
        action: "openCNPlayer", site: payload.site, url: payload.url, title: payload.title,
      });
      toast(`已在内置播放器打开${cnPlatLabel(payload.site)}：「${shortText(payload.title, 20)}」`);
      return;
    } catch (_) {}
  }
  window.open(payload.url, "_blank", "noopener,noreferrer");
}

window.addEventListener("rootv-cnplat-session", async (event) => {
  const d = event.detail || {};
  if (!isCNSite(d.site)) return;
  try {
    const res = await call("POST", "api/cnplat/session", {
      site: d.site, logged_in: !!d.logged_in, cookies_netscape: String(d.cookies_netscape || ""),
    });
    if (res && res.ok) {
      cn.sessions[d.site] = { logged_in: !!res.logged_in, updated_at: res.updated_at || 0, cookie_count: res.cookie_count || 0 };
      cn[d.site].hist.at = 0;
      cn[d.site].favs.at = 0;
      if (res.logged_in) {
        toast(`${cnPlatLabel(d.site)}登录态已同步`);
        if (route === d.site && cn[d.site].tab === "history") loadCNHistory(d.site, true);
        if (route === d.site && cn[d.site].tab === "fav") loadCNFavorites(d.site, true);
      }
      if (route === d.site) renderCNPage(d.site);
    }
  } catch (_) {}
});

window.addEventListener("rootv-cnplat-fav", (event) => {
  const d = event.detail || {};
  if (!isCNSite(d.site) || !d.url) return;
  const url = cnSafeUrl(d.site, d.url);
  if (!url) return;
  toggleFavorite({
    source: d.site, id: url, title: d.title || cnPlatLabel(d.site),
    subtitle: cnPlatLabel(d.site),
    play: { kind: "cnplat", site: d.site, id: url, url, title: d.title || cnPlatLabel(d.site) },
  });
});

window.addEventListener("rootv-cnplat-state", (event) => {
  const d = event.detail || {};
  const keep = d.active && d.site === cn.player.site ? cn.player : {};
  const sameUrl = !!(keep.url && d.url && keep.url === d.url);
  cn.player = {
    active: !!d.active,
    site: d.site || "",
    title: d.title || "",
    url: d.url || "",
    pip: !!d.pip,
    pinned: !!d.pinned,
    art: keep.art || "",
    paused: !!keep.paused,
    position: Number(keep.position || 0),
    duration: Number(keep.duration || 0),
    volume: keep.volume != null ? Number(keep.volume) : 100,
    muted: !!keep.muted,
    rate: Number(keep.rate || 1),
    fullscreen: !!keep.fullscreen,
    _lastSavedAt: sameUrl ? (keep._lastSavedAt || 0) : 0,
  };
  renderMini();
  pcRemotePush(true);
});

function flushCNProgress(force) {
  if (!feedsOn() || !cn || !cn.player) return;
  const p = cn.player;
  const site = p.site, url = p.url;
  const pos = Number(p.position || 0), dur = Number(p.duration || 0);
  if (!isCNSite(site) || !url || !(pos >= 15) || !(dur > 0)) return;
  const now = Date.now();
  if (!force && p._lastSavedAt && now - p._lastSavedAt < 30000) return;
  p._lastSavedAt = now;
  const safeUrl = cnSafeUrl(site, url);
  if (!safeUrl) return;
  call("POST", "api/cnplat/watch", {
    site, id: safeUrl, url: safeUrl,
    title: p.title || cnPlatLabel(site),
    poster: typeof p.art === "string" ? p.art : "",
    position: Math.round(pos),
    duration: Math.round(dur),
  }).then((res) => {
    if (res && res.ok && Array.isArray(res.recent)) {
      cn.recent = res.recent;
      if (route === site && cn[site].tab === "history") renderCNPage(site);
    }
  }).catch(() => {});
}

window.addEventListener("rootv-cnplat-telemetry", (event) => {
  const d = event.detail || {};
  if (!cn.player.active) return;
  const nextUrl = d.url || cn.player.url;
  const urlChanged = !!(cn.player.url && nextUrl && nextUrl !== cn.player.url);
  cn.player = Object.assign({}, cn.player, {
    site: d.site || cn.player.site,
    title: d.title || cn.player.title,
    url: nextUrl,
    paused: !!d.paused,
    position: Number(d.position || 0),
    duration: Number(d.duration || 0),
    volume: d.volume != null ? Number(d.volume) : cn.player.volume,
    muted: !!d.muted,
    rate: Number(d.rate || 1),
    fullscreen: !!d.fullscreen,
    pip: !!d.pip,
    pinned: typeof d.pinned === "boolean" ? d.pinned : !!cn.player.pinned,
    _lastSavedAt: urlChanged ? 0 : (cn.player._lastSavedAt || 0),
  });
  flushCNProgress(false);
  pcRemotePush(false);
});

window.addEventListener("rootv-cnplat-closed", (event) => {
  const d = event.detail || {};
  if (cn.player && cn.player.url && cn.player.position >= 15 && cn.player.duration > 0) {
    flushCNProgress(true);
  }
  cn.player.active = false;
  cn.player.pip = false;
  cn.player.paused = false;
  cn.player.fullscreen = false;
  renderMini();
  pcRemotePush(true);
  if (!isCNSite(d.site)) return;
  cn[d.site].hist.at = 0;
  if (route === d.site && cn[d.site].tab === "history") {
    setTimeout(() => { if (route === d.site && cn[d.site].tab === "history") loadCNHistory(d.site, true); }, 600);
  }
});

document.addEventListener("submit", (event) => {
  const f = event.target.closest("[data-cn-form]");
  if (!f) return;
  event.preventDefault();
  const site = f.dataset.cnForm;
  const input = f.querySelector("input");
  searchCN(site, input ? input.value : "", false, false);
});
document.addEventListener("click", (event) => {
  const openCard = event.target.closest("[data-cn-open]");
  if (openCard) {
    const it = cnItemCache.get(openCard.dataset.cnOpen);
    if (it) openCNSheet(it);
    return;
  }
  const playBtn = event.target.closest("[data-cn-play]");
  if (playBtn) {
    const it = cnItemCache.get(playBtn.dataset.cnPlay);
    if (it) playCNItem(it, Number(playBtn.dataset.cnEp || 0), playBtn.dataset.cnMode || "official");
    return;
  }
  const favBtn = event.target.closest("[data-cn-fav]");
  if (favBtn) {
    const it = cnItemCache.get(favBtn.dataset.cnFav);
    const p = it && cnPlayPayload(it, 0);
    if (p) {
      toggleFavorite({
        source: p.site, id: p.id, title: it.title || p.title, subtitle: cnPlatLabel(p.site),
        art: p.art ? { url: p.art } : undefined, play: p.play,
      }).then(() => {
        if (!$("cnSheet").hidden) openCNSheet(it);
        if (isCNSite(route) && cn[route].tab === "fav") renderCNPage(route);
      });
    }
    return;
  }
  const plBtn = event.target.closest("[data-cn-pl]");
  if (plBtn) {
    const it = cnItemCache.get(plBtn.dataset.cnPl);
    const p = it && cnPlayPayload(it, 0);
    if (p) {
      openPlaylistPicker(plCanonical({
        source: p.site, id: p.id, title: it.title || p.title, subtitle: cnPlatLabel(p.site),
        art: p.art ? { url: p.art, ratio: "poster" } : undefined,
        play: p.play, url: p.url,
      }));
    }
    return;
  }
  const likeBtn = event.target.closest("[data-cn-like]");
  if (likeBtn) {
    const it = cnItemCache.get(likeBtn.dataset.cnLike);
    const p = it && cnPlayPayload(it, 0);
    if (p) {
      call("POST", "api/cnplat/like", {
        site: p.site, id: p.id, url: p.url, title: it.title || p.title,
        episode: p.episode || "", poster: p.art || "", action: "toggle",
      }).then((res) => {
        if (res && res.ok && Array.isArray(res.likes)) {
          cn.likes = res.likes;
          toast(res.liked ? "已点赞" : "已取消点赞");
          if (!$("cnSheet").hidden) openCNSheet(it);
          if (isCNSite(route) && cn[route].tab === "liked") renderCNPage(route);
        } else toast((res && res.error) || "操作失败", true);
      }).catch(() => toast("网络不通", true));
    }
    return;
  }
  const hdelBtn = event.target.closest("[data-cn-hdel]");
  if (hdelBtn) {
    const site = hdelBtn.dataset.cnHdel, url = hdelBtn.dataset.cnUrl;
    if (site && url) {
      call("POST", "api/cnplat/watch", { site, url, action: "remove" }).then((res) => {
        if (res && res.ok && Array.isArray(res.recent)) {
          cn.recent = res.recent;
          cn[site].hist.items = (cn[site].hist.items || []).filter((x) => x.remote || x.url !== url);
          toast("已删除观看记录");
          if (route === site) renderCNPage(site);
        }
      }).catch(() => toast("操作失败", true));
    }
    return;
  }
  const hclearBtn = event.target.closest("[data-cn-hclear]");
  if (hclearBtn) {
    if (hclearBtn.dataset.sure !== "1") {
      hclearBtn.dataset.sure = "1";
      hclearBtn.textContent = "确定清空？再点一下";
      setTimeout(() => { if (hclearBtn.isConnected) { hclearBtn.dataset.sure = ""; hclearBtn.textContent = "清空本地记录"; } }, 4000);
      return;
    }
    const site = hclearBtn.dataset.cnHclear;
    call("POST", "api/cnplat/watch", { site, action: "clear" }).then((res) => {
      if (res && res.ok && Array.isArray(res.recent)) {
        cn.recent = res.recent;
        cn[site].hist.items = (cn[site].hist.items || []).filter((x) => x.remote);
        toast(`已清空${cnPlatLabel(site)}观看历史`);
        if (route === site) renderCNPage(site);
      }
    }).catch(() => toast("操作失败", true));
    return;
  }
  const offBtn = event.target.closest("[data-cn-official]");
  if (offBtn && hasMacWindowBridge()) {
    try {
      window.webkit.messageHandlers.rootvWindow.postMessage({
        action: "openCNPlayer", site: offBtn.dataset.cnOfficial, url: offBtn.dataset.cnUrl, title: offBtn.dataset.cnTitle || "观看历史",
      });
    } catch (_) {}
    return;
  }
  const tabBtn = event.target.closest("[data-cn-tab]");
  if (tabBtn) {
    const site = tabBtn.dataset.cnSite, next = tabBtn.dataset.cnTab;
    if (site && cn[site] && next !== cn[site].tab) {
      cn[site].tab = next;
      if (CN_CATALOG_TABS.has(next)) {
        cn[site].items = []; cn[site].page = 0; cn[site].more = false;
        loadCNCatalog(site, false, false);
      } else {
        renderCNPage(site);
        if (next === "fav") {
          loadFavs(false).then(() => { if (route === site && cn[site].tab === "fav") renderCNPage(site); });
          loadCNFavorites(site, false);
        }
        else if (next === "history") loadCNHistory(site, false);
        else loadCNStatus(true).then(() => { if (route === site) renderCNPage(site); });
      }
    }
    return;
  }
  const backBtn = event.target.closest("[data-cn-back]");
  if (backBtn) {
    const site = backBtn.dataset.cnBack;
    if (site && cn[site]) {
      cn[site].searched = false;
      if (CN_CATALOG_TABS.has(cn[site].tab)) { cn[site].items = []; cn[site].page = 0; loadCNCatalog(site, false, false); }
      else renderCNPage(site);
    }
    return;
  }
  const moreBtn = event.target.closest("[data-cn-more]");
  if (moreBtn) {
    const site = moreBtn.dataset.cnMore;
    if (site && cn[site]) {
      if (cn[site].searched) searchCN(site, cn[site].q, true, false);
      else loadCNCatalog(site, true, false);
    }
    return;
  }
  const freshBtn = event.target.closest("[data-cn-fresh]");
  if (freshBtn) {
    const site = freshBtn.dataset.cnFresh;
    if (site && cn[site]) {
      if (cn[site].searched) searchCN(site, cn[site].q, false, true);
      else if (CN_CATALOG_TABS.has(cn[site].tab)) loadCNCatalog(site, false, true);
      else if (cn[site].tab === "fav") Promise.all([loadFavs(true), loadCNFavorites(site, true)]).then(() => { if (route === site) renderCNPage(site); });
      else if (cn[site].tab === "history") loadCNHistory(site, true);
      else loadCNStatus(true).then(() => { toast(`已刷新${cnPlatLabel(site)}点赞`); if (route === site) renderCNPage(site); });
    }
    return;
  }
  const loginBtn = event.target.closest("[data-cn-login]");
  if (loginBtn && hasMacWindowBridge()) {
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "openCNLogin", site: loginBtn.dataset.cnLogin }); } catch (_) {}
    return;
  }
  const logoutBtn = event.target.closest("[data-cn-logout]");
  if (logoutBtn && hasMacWindowBridge()) {
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "clearCNCookies", site: logoutBtn.dataset.cnLogout }); } catch (_) {}
    toast(`已退出${cnPlatLabel(logoutBtn.dataset.cnLogout)}`);
  }
});

// ---- 盘搜的几个纯函数（tests/console_pansou_test.mjs 截出这一段单独测） ----
const PS_PLAT_MAP = {
  quark: "夸克网盘", baidu: "百度网盘", uc: "UC 网盘", aliyun: "阿里云盘",
  xunlei: "迅雷云盘", 115: "115 网盘", tianyi: "天翼云盘", 123: "123 云盘",
  pikpak: "PikPak", magnet: "磁力链接", ed2k: "电驴",
};
function psPlatformLabel(p) {
  const k = String(p || "").trim().toLowerCase();
  const norm = ({ ali: "aliyun", alipan: "aliyun", aliyundrive: "aliyun", baidupan: "baidu", baiduyun: "baidu", "115pan": "115", "123pan": "123", thunder: "xunlei" })[k] || k;
  return PS_PLAT_MAP[norm] || (norm ? norm.toUpperCase() : "网盘");
}
function psCopyText(url, passcode) {
  const u = String(url || "").trim();
  const p = String(passcode || "").trim();
  if (!u) return p;
  return p ? `${u} 提取码：${p}` : u;
}
function psMatchesPlatform(item, plat) {
  const want = String(plat || "").trim().toLowerCase();
  if (!want) return true;
  if (!item || typeof item !== "object") return false;
  if (String(item.platform || "").toLowerCase() === want) return true;
  if (Array.isArray(item.links)) return item.links.some((l) => l && String(l.platform || "").toLowerCase() === want);
  return false;
}
// ---- 盘搜的纯函数到此 ----

function psSortLabel(sort) {
  if (sort === "time") return "最新发布";
  if (sort === "quality") return "画质优先";
  return "智能推荐";
}
const PS_SORT_TABS = [["smart", "智能推荐"], ["time", "最新发布"], ["quality", "画质优先"]];

const PS_PLAT_TABS = [["", "全部"], ["quark", "夸克"], ["baidu", "百度"], ["uc", "UC"], ["aliyun", "阿里"], ["xunlei", "迅雷"], ["115", "115"]];
const psCacheItems = new Map();
const psPlatCls = (p) => (p === "115" ? "p115" : ["quark", "baidu", "uc", "aliyun", "xunlei"].includes(p) ? p : "");

async function psCopy(text, label) {
  if (!text) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      throw new Error("no clipboard");
    }
    toast("已复制" + (label || ""));
  } catch (_) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.cssText = "position:fixed;left:-9999px;top:-9999px";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      toast("已复制" + (label || ""));
    } catch (__) {
      toast("复制失败，请手动选中复制", true);
    }
  }
}

async function loadPsConfig(force) {
  if (!feedsOn() || (ps.cfgLoaded && !force)) return;
  try {
    const res = await call("GET", "api/pansou/config");
    if (res && res.ok) { ps.cfg = res; ps.cfgLoaded = true; }
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
  }
}

function openPanSou() {
  if (!feedsOn()) { renderPanSou(); return; }
  loadPsConfig(false).then(() => { if (route === "lib" && libTab === "pansou") renderPanSou(); });
  if (ps.searched && ps.q) renderPanSou();
  else if (!ps.squareItems.length && !ps.busy && ps.squareSupported) loadPsSquare(false, false);
  else renderPanSou();
}

async function loadPsSquare(more, fresh) {
  if (ps.busy) return;
  const page = more ? ps.squarePage + 1 : 1;
  ps.busy = true; ps.error = "";
  if (!more) renderPanSou();
  const params = new URLSearchParams({ category: String(ps.cat || 0), page: String(page) });
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/pansou/square?" + params.toString()); }
  catch (error) {
    ps.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { ps.error = "网络不通，请稍后重试"; renderPanSou(); }
    return;
  }
  ps.busy = false;
  if (!answer || !answer.ok) {
    ps.error = (answer && answer.error) || "加载失败";
    if (answer && Array.isArray(answer.categories) && answer.categories.length) ps.categories = answer.categories;
    renderPanSou();
    return;
  }
  ps.squareSupported = answer.supported !== false;
  ps.squareMsg = answer.message || "";
  if (Array.isArray(answer.categories)) ps.categories = answer.categories;
  if (Array.isArray(answer.hot)) ps.hot = answer.hot;
  ps.squarePage = answer.page || page;
  ps.squareMore = !!answer.more;
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) psCacheItems.set(it.id, it);
  ps.squareItems = more ? ps.squareItems.concat(rows.filter((x) => !ps.squareItems.some((e) => e.id === x.id))) : rows;
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else if (ps.squareSupported) toast("已刷新盘搜广场");
  }
  renderPanSou();
}

async function runPsSearch(q, platform, fresh) {
  const kw = String(q || "").trim();
  ps.q = kw;
  if (platform !== undefined) ps.platform = platform;
  if (!kw) { ps.searched = false; ps.searchItems = []; ps.error = ""; renderPanSou(); return; }
  ps.searched = true; ps.busy = true; ps.error = "";
  renderPanSou();
  const params = new URLSearchParams({ q: kw, sort: ps.sort || "smart", hide_dead: ps.hideDead ? "1" : "0" });
  if (ps.platform) params.set("platform", ps.platform);
  if (fresh) params.set("fresh", "1");
  let answer;
  try { answer = await call("GET", "api/pansou/search?" + params.toString()); }
  catch (error) {
    ps.busy = false;
    if (error instanceof SignedOut) signedOut();
    else { ps.error = "网络不通，请稍后重试"; renderPanSou(); }
    return;
  }
  ps.busy = false;
  if (!answer || !answer.ok) { ps.error = (answer && answer.error) || "搜索失败"; ps.searchItems = []; ps.filteredDead = 0; renderPanSou(); return; }
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) psCacheItems.set(it.id, it);
  ps.searchItems = rows;
  ps.filteredDead = Number(answer.filtered_dead || 0);
  if (fresh) {
    if (answer.cooldown) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
    else toast(`找到 ${rows.length} 条网盘资源`);
  }
  renderPanSou();
}

async function checkPsLinks() {
  if (ps.checking) return;
  const visible = ps.searchItems.filter((it) => psMatchesPlatform(it, ps.platform));
  const urls = [];
  for (const it of visible) {
    if (it.url && /^https?:\/\//i.test(it.url) && !urls.includes(it.url)) urls.push(it.url);
    if (Array.isArray(it.links)) {
      for (const lk of it.links) {
        if (lk && lk.url && /^https?:\/\//i.test(lk.url) && !urls.includes(lk.url)) urls.push(lk.url);
        if (urls.length >= 12) break;
      }
    }
    if (urls.length >= 12) break;
  }
  if (!urls.length) { toast("当前结果没有可直接检测的链接"); return; }
  ps.checking = true;
  renderPanSou();
  try {
    const ans = await call("POST", "api/pansou/check", { urls: urls.slice(0, 12) });
    ps.checking = false;
    if (ans && ans.ok && ans.results && typeof ans.results === "object") {
      ps.checkMap = Object.assign({}, ps.checkMap, ans.results);
      toast(`检测完成：发现 ${Number(ans.dead_count || 0)} 条可能已失效`);
    } else {
      toast((ans && ans.error) || "链接检测失败", true);
    }
  } catch (error) {
    ps.checking = false;
    if (error instanceof SignedOut) signedOut();
    else toast("链接检测失败，请稍后重试", true);
  }
  renderPanSou();
}

async function panSearchPage() {
  const q = $("bsQuery").value.trim().replace(/\s+/g, " ");
  if (!q) { ps.pageQ = ""; ps.pageItems = []; bsSay("输入片名搜索夸克 / 百度 / UC / 阿里等网盘资源"); renderSearch(); return; }
  ps.pageQ = q; ps.pageBusy = true;
  bsSay(`正在网盘中搜索「${q}」…`, "busy");
  const params = new URLSearchParams({ q });
  if (ps.pagePlat) params.set("platform", ps.pagePlat);
  let answer;
  try { answer = await call("GET", "api/pansou/search?" + params.toString()); }
  catch (error) {
    ps.pageBusy = false;
    if (error instanceof SignedOut) signedOut(); else bsSay("网络不通，请稍后重试", "bad");
    return;
  }
  ps.pageBusy = false;
  if (searchSrc !== "pan") return;
  if (!answer || !answer.ok) { ps.pageItems = []; bsSay((answer && answer.error) || "搜索失败", "bad"); renderSearch(); return; }
  const rows = Array.isArray(answer.items) ? answer.items : [];
  for (const it of rows) psCacheItems.set(it.id, it);
  ps.pageItems = rows;
  bsSay(rows.length ? `网盘找到 ${rows.length} 条「${q}」相关资源` : `没有搜到「${q}」的网盘资源，可试试切换盘搜源`);
  renderSearch();
}

function psItemRowHTML(it) {
  const hasLinks = Array.isArray(it.links) && it.links.length > 0;
  const plat = it.platform || (hasLinks ? it.links[0].platform : "");
  const label = it.platform_label || psPlatformLabel(plat);
  const meta = [it.source, it.datetime ? String(it.datetime).slice(0, 10) : ""].filter(Boolean).join(" · ");
  const primaryUrl = it.url || (hasLinks && it.links[0] && it.links[0].url) || "";
  const liveStatus = (primaryUrl && ps.checkMap && ps.checkMap[primaryUrl]) || (it.dead ? "dead" : "");
  const isDead = liveStatus === "dead" || !!it.dead;
  const liveHTML = liveStatus === "alive"
    ? `<span class="ps-live ps-live-alive">有效</span>`
    : liveStatus === "dead"
      ? `<span class="ps-live ps-live-dead">已失效</span>`
      : liveStatus === "unknown"
        ? `<span class="ps-live ps-live-unknown">待确认</span>`
        : "";
  const tagsHTML = Array.isArray(it.tags) && it.tags.length
    ? it.tags.slice(0, 5).map((tg) => {
        const s = String(tg || "");
        const warn = /枪版|ts|tc|cam/i.test(s);
        return `<span class="ps-tag${warn ? " warn" : ""}">${esc(s)}</span>`;
      }).join("")
    : "";
  const actBtn = hasLinks
    ? it.links.slice(0, 2).map((lk, idx) => `<button type="button" class="btn sm${idx === 0 ? " pri" : ""}" data-ps-open="${esc(it.id)}" data-ps-link="${idx}">${esc(lk.platform_label || psPlatformLabel(lk.platform))} · 获取</button>`).join("")
    : `<button type="button" class="btn sm pri" data-ps-open="${esc(it.id)}" data-ps-link="0">获取链接 / 扫码</button>`;
  return `<div class="ps-row${isDead ? " dead" : ""}"><div class="ps-row-body"><div class="ps-row-title">${esc(it.title)}</div><div class="ps-row-meta"><span class="ps-plat ${psPlatCls(plat)}">${esc(label)}</span>${tagsHTML}${liveHTML}${meta ? `<span>${esc(meta)}</span>` : ""}</div>${it.description ? `<div class="ps-row-desc">${esc(it.description)}</div>` : ""}</div><div class="ps-row-acts">${actBtn}</div></div>`;
}

function renderPanSearchHits(box) {
  const tip = `<div class="ps-search-tip"><span>转存到你的网盘收录目录后，回到私人片库刷新即可自动刮削播放</span><a class="linkbtn" href="#/lib/pansou">盘搜广场 / 换源 ›</a></div>`;
  const rows = ps.pageItems.filter((it) => psMatchesPlatform(it, ps.pagePlat));
  if (!ps.pageQ && !ps.pageBusy) {
    box.innerHTML = tip;
    return;
  }
  box.innerHTML = tip + (rows.length ? `<div class="ps-list">${rows.map(psItemRowHTML).join("")}</div>` : (ps.pageBusy ? `<p class="hint">正在检索…</p>` : `<p class="hint">暂无结果，可以换个关键词或到「盘搜广场 / 换源」切换盘搜源。</p>`));
}

function psItemCardHTML(it) {
  const hasLinks = Array.isArray(it.links) && it.links.length > 0;
  const plat = it.platform || (hasLinks ? it.links[0].platform : "");
  const label = it.platform_label || psPlatformLabel(plat);
  const dateStr = it.datetime ? String(it.datetime).slice(0, 10) : "";
  return `<article class="ps-card"><div class="ps-card-top"><span class="ps-plat ${psPlatCls(plat)}">${esc(label)}</span><span class="ps-card-meta">${esc(dateStr || it.source || "")}</span></div><div class="ps-card-title">${esc(it.title)}</div>${it.description ? `<div class="ps-card-desc">${esc(it.description)}</div>` : ""}<div class="ps-card-foot"><span class="ps-card-meta">${hasLinks ? `${it.links.length} 个链接` : "需换取链接"}</span><button type="button" class="btn sm pri" data-ps-open="${esc(it.id)}" data-ps-link="0">${hasLinks ? "获取 / 扫码" : "换取链接"}</button></div></article>`;
}

function renderPanSou() {
  const box = $("pansouBox");
  if (!box) return;
  if (!feedsOn()) {
    box.innerHTML = `<div class="fav-empty"><b>当前模式不支持网盘找片</b>仅自建服务与电脑客户端可用。</div>`;
    return;
  }
  const srcHost = (() => { try { return new URL(ps.cfg.base_url).host; } catch (_) { return ps.cfg.base_url; } })();
  const cfgHTML = ps.cfgOpen ? `<div class="ps-cfg"><h4>盘搜源设置（方案 C · 支持切换自建 fish2018/pansou）</h4>
    <div class="ps-cfg-row"><input id="psBaseUrl" type="url" value="${esc(ps.cfg.base_url)}" placeholder="https://www.pansou1.com 或你的 PanSou 地址"${ps.cfg.can_edit ? "" : " disabled"}>
    <select id="psMode" aria-label="接口格式"${ps.cfg.can_edit ? "" : " disabled"}>
      <option value="auto"${ps.cfg.mode === "auto" ? " selected" : ""}>自动识别</option>
      <option value="panhub"${ps.cfg.mode === "panhub" ? " selected" : ""}>PanHub（含广场）</option>
      <option value="pansou"${ps.cfg.mode === "pansou" ? " selected" : ""}>fish2018/pansou API</option>
    </select></div>
    <div class="ps-acts">${ps.cfg.can_edit ? `<button type="button" class="btn sm pri" id="psCfgSave">保存并切换</button><button type="button" class="btn sm" id="psCfgReset">恢复默认源</button>` : `<span class="hint">只有管理员可以修改盘搜源</span>`}</div>
    <p class="hint">默认使用盘搜 PanHub（pansou1.com）。如果公站限流或失效，填入你自建 Docker 版 <code>fish2018/pansou</code> 地址即可无缝切换（自定义 PanSou 源仅支持关键词搜索）。</p></div>` : "";
  const barHTML = `<div class="ps-bar">
    <form class="ps-search" id="psForm" autocomplete="off">${ic("search", 17)}<input id="psQuery" type="search" value="${esc(ps.q)}" placeholder="输入电影、剧集、动漫名称搜网盘资源" maxlength="80"><button type="submit" class="btn sm pri">搜索</button></form>
    <div class="ps-bar-acts"><span class="ps-src-pill" title="${esc(ps.cfg.base_url)}">${esc(srcHost)}</span><button type="button" class="btn sm" id="psCfgToggle">${ps.cfgOpen ? "收起源设置" : "换源设置"}</button><button type="button" class="btn sm" id="psFresh">刷新</button></div>
  </div>${cfgHTML}`;
  const hotHTML = ps.hot.length && !ps.searched
    ? `<div class="ps-hot"><span>热搜</span>${ps.hot.slice(0, 10).map((w) => `<button type="button" data-ps-hot="${esc(w)}">${esc(w)}</button>`).join("")}</div>`
    : "";
  let body = "";
  if (ps.searched) {
    const platHTML = `<div class="chips" role="group" aria-label="网盘平台" style="margin:0 0 10px">${PS_PLAT_TABS.map(([k, t]) => `<button type="button" data-ps-plat="${k}" aria-pressed="${ps.platform === k}">${t}</button>`).join("")}<button type="button" class="ghost sm" id="psBackSquare" style="margin-left:auto">返回广场</button></div>`;
    let clientDead = 0;
    const rows = ps.searchItems.filter((it) => {
      if (!psMatchesPlatform(it, ps.platform)) return false;
      const primaryUrl = it.url || (Array.isArray(it.links) && it.links[0] && it.links[0].url) || "";
      const dead = !!it.dead || (primaryUrl && ps.checkMap[primaryUrl] === "dead");
      if (ps.hideDead && dead) { clientDead++; return false; }
      return true;
    });
    const deadTotal = Math.max(ps.filteredDead || 0, clientDead);
    const toolHTML = `<div class="ps-toolbar">
      <div class="ps-sorts" role="group" aria-label="排序方式">${PS_SORT_TABS.map(([k]) => `<button type="button" class="ps-sort-btn" data-ps-sort="${k}" aria-pressed="${ps.sort === k}">${psSortLabel(k)}</button>`).join("")}</div>
      <div class="ps-tool-acts">
        <button type="button" class="btn sm${ps.hideDead ? " pri" : ""}" id="psHideDead" aria-pressed="${ps.hideDead}">隐藏已失效${deadTotal > 0 ? ` (${deadTotal})` : ""}</button>
        <button type="button" class="btn sm" id="psCheckLinks"${ps.checking ? " disabled" : ""}>${ps.checking ? "检测中…" : "检测链接有效性"}</button>
      </div>
    </div>`;
    if (ps.busy) body = platHTML + toolHTML + `<div class="ps-list"><p class="hint">正在搜索「${esc(ps.q)}」…</p></div>`;
    else if (ps.error) body = platHTML + toolHTML + `<div class="fav-empty"><b>搜索失败</b>${esc(ps.error)}</div>`;
    else if (!rows.length) body = platHTML + toolHTML + `<div class="fav-empty"><b>没有找到「${esc(ps.q)}」的网盘资源</b>可以换个关键词、切换平台，或点右上角「换源设置」切换 PanSou 服务。</div>`;
    else body = platHTML + toolHTML + `<div class="ps-head"><p class="hint">共 ${rows.length} 条结果 · 转存到网盘片库目录后点「刷新网盘片库」即可入库</p>${isAdmin() && ps.cfg.drive_ready ? `<button type="button" class="btn sm" data-ps-rescan="1">刷新网盘片库</button>` : ""}</div><div class="ps-list">${rows.map(psItemRowHTML).join("")}</div>`;
  } else if (!ps.squareSupported) {
    body = `<div class="fav-empty"><b>当前盘搜源为搜索模式</b>${esc(ps.squareMsg || "请在上方输入片名直接搜索网盘资源")}</div>`;
  } else {
    const cats = [{ id: 0, name: "全部", icon: "" }].concat(ps.categories);
    const catHTML = cats.length > 1
      ? `<div class="chips" role="group" aria-label="影视分类" style="margin:0 0 14px">${cats.map((c) => `<button type="button" data-ps-cat="${c.id}" aria-pressed="${ps.cat === c.id}">${c.icon ? esc(c.icon) + " " : ""}${esc(c.name)}</button>`).join("")}</div>`
      : "";
    const filtered = ps.squareItems.filter((it) => psMatchesPlatform(it, ps.platform));
    if (ps.busy && !ps.squareItems.length) body = catHTML + `<div class="ps-grid"><p class="hint">正在加载盘搜广场…</p></div>`;
    else if (ps.error && !ps.squareItems.length) body = catHTML + `<div class="fav-empty"><b>加载失败</b>${esc(ps.error)}</div>`;
    else if (!filtered.length) body = catHTML + `<div class="fav-empty"><b>暂无资源</b>换个分类或点「刷新」试试。</div>`;
    else body = catHTML + `<div class="ps-grid">${filtered.map(psItemCardHTML).join("")}</div>` +
      (ps.squareMore ? `<div class="ps-more"><button type="button" class="ghost" id="psMore"${ps.busy ? " disabled" : ""}>${ps.busy ? "加载中…" : "加载更多"}</button></div>` : "");
  }
  box.innerHTML = barHTML + hotHTML + body;
}

async function openPsResolve(item, linkIndex) {
  const sheet = $("psSheet"), titleEl = $("psSheetTitle"), subEl = $("psSheetSub"), bodyEl = $("psSheetBody");
  if (!sheet || !item) return;
  if (!anyOverlay()) lastFocus = document.activeElement;
  for (const id of SHEETS) if (id !== "psSheet") $(id).hidden = true;
  titleEl.textContent = item.title || "获取网盘资源";
  const hasLinks = Array.isArray(item.links) && item.links.length > 0;
  const lk = hasLinks ? (item.links[linkIndex] || item.links[0]) : null;
  subEl.textContent = (lk ? (lk.platform_label || psPlatformLabel(lk.platform)) : (item.platform_label || psPlatformLabel(item.platform))) + " · 扫码或复制链接转存到你的网盘";
  bodyEl.innerHTML = `<p class="hint">正在准备分享链接与二维码…</p>`;
  $("scrim").hidden = sheet.hidden = false;
  const payload = lk ? { url: lk.url, passcode: lk.passcode || "", platform: lk.platform || "" } : { token: item.token || "" };
  let answer;
  try { answer = await call("POST", "api/pansou/resolve", payload); }
  catch (error) {
    if (error instanceof SignedOut) { closeSheets(); signedOut(); return; }
    bodyEl.innerHTML = `<div class="fav-empty"><b>获取失败</b>网络不通，请稍后重试。</div>`;
    return;
  }
  if (!answer || !answer.ok) {
    bodyEl.innerHTML = `<div class="fav-empty"><b>获取失败</b>${esc((answer && answer.error) || "无法取得分享链接")}</div>`;
    return;
  }
  const url = answer.url || "";
  const pwd = answer.passcode || "";
  const qrHTML = answer.qr_svg ? `<div class="ps-qr"><div class="ps-qr-box">${answer.qr_svg}</div></div>` : "";
  const pwdHTML = pwd ? `<div class="ps-pwd"><span>提取码</span><code>${esc(pwd)}</code><button type="button" class="btn sm" data-ps-copy="${esc(pwd)}" data-ps-label="提取码">复制提取码</button></div>` : "";
  const rescanBtn = isAdmin() && ps.cfg.drive_ready ? `<button type="button" class="btn sm" data-ps-rescan="1">我已转存，刷新网盘片库</button>` : "";
  bodyEl.innerHTML = `${qrHTML}
    <div class="ps-linkbox"><code>${esc(url)}</code></div>
    ${pwdHTML}
    <div class="ps-acts">
      <button type="button" class="btn sm pri" data-ps-copy="${esc(psCopyText(url, pwd))}" data-ps-label="链接">复制${pwd ? "链接+提取码" : "链接"}</button>
      <a class="btn sm" href="${esc(url)}" target="_blank" rel="noopener noreferrer">打开网页转存</a>
      ${rescanBtn}
      <a class="btn sm ghost" href="#/lib/local" data-close>去私人片库</a>
    </div>
    <p class="ps-tip">建议转存到你网盘里的专属收录目录（例如 <b>/RooTV片库</b>），再点击「刷新网盘片库」，即可自动刮削海报并投到电脑或小电视播放，不会把整个网盘混进片库。</p>`;
}

function pollLibScanAfterRescan(prevTotal, tries = 0) {
  clearTimeout(libScanPollTimer);
  libScanPollTimer = setTimeout(async () => {
    let answer;
    try { answer = await call("GET", "api/library"); }
    catch (error) { if (error instanceof SignedOut) signedOut(); return; }
    if (!answer || !answer.ok) return;
    lib.data = answer;
    lib.at = Date.now();
    if (route === "lib" && libTab === "local") renderLib();
    if (route === "movies") renderMovies();
    if (route === "series" && !detailRoute()) renderSeriesGrid();
    if (route === "anime") renderAnime();
    if (answer.scan && (answer.scan.running || answer.scan.queued)) {
      if (tries < 30) pollLibScanAfterRescan(prevTotal, tries + 1);
      return;
    }
    loadHome(true);
    const total = answer.total || 0;
    const added = Math.max(0, total - (prevTotal || 0));
    toast(added > 0 ? `网盘片库刷新完成，新增 ${added} 个视频（共 ${total} 个）` : `网盘片库刷新完成（共 ${total} 个视频）`);
  }, 2500);
}

let libRescanRefreshTimer = null;
function libRescanToast(answer) {
  if (answer && answer.queued) return "网盘正在扫描中，已排入重新扫描队列…";
  const added = Number(answer && answer.added) || 0;
  if (added > 0) return `已扫描网盘，新增 ${added} 部影片，正在优先匹配海报…`;
  return answer && answer.note ? `已扫描网盘，暂无新增影片（${answer.note}）` : "已扫描网盘，暂无新增影片";
}
function libRescanAfter(prevTotal, answer) {
  lib.at = 0;
  toast(libRescanToast(answer));
  loadLib(true);
  clearTimeout(libRescanRefreshTimer);
  if (answer && answer.queued) {
    pollLibScanAfterRescan(prevTotal, 0);
  } else {
    libRescanRefreshTimer = setTimeout(() => {
      if (route === "lib") loadLib(true);
    }, 3500);
  }
}

async function psRescanDrive(btn) {
  if (!isAdmin()) { toast("只有管理员可以触发片库扫描", true); return; }
  if (btn) btn.disabled = true;
  const prevTotal = (lib.data && lib.data.total) || 0;
  try {
    const answer = await call("POST", "api/admin/clouddrive/rescan", {});
    if (answer && answer.ok) {
      libRescanAfter(prevTotal, answer);
    } else toast((answer && answer.error) || "扫描没启动，请检查网盘组件", true);
  } catch (error) {
    if (error instanceof SignedOut) signedOut(); else toast("触发扫描失败", true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

if ($("psSheet")) {
  $("psSheet").addEventListener("click", (event) => {
    const cp = event.target.closest("[data-ps-copy]");
    if (cp) { psCopy(cp.dataset.psCopy, cp.dataset.psLabel || ""); return; }
    const rs = event.target.closest("[data-ps-rescan]");
    if (rs) { psRescanDrive(rs); return; }
    if (event.target.closest("[data-close]")) closeSheets();
  });
}
if ($("panKinds")) {
  $("panKinds").addEventListener("click", (event) => {
    const b = event.target.closest("[data-pplat]");
    if (!b || b.dataset.pplat === ps.pagePlat) return;
    ps.pagePlat = b.dataset.pplat;
    renderSearchSource();
    if (ps.pageQ) panSearchPage();
    else renderSearch();
  });
}
document.addEventListener("click", (event) => {
  const op = event.target.closest("[data-ps-open]");
  if (!op) return;
  const it = psCacheItems.get(op.dataset.psOpen);
  if (it) openPsResolve(it, Number(op.dataset.psLink || 0));
});
if ($("pansouBox")) {
  $("pansouBox").addEventListener("submit", (event) => {
    if (event.target.id === "psForm") {
      event.preventDefault();
      const input = $("psQuery");
      runPsSearch(input ? input.value : "", ps.platform, false);
    }
  });
  $("pansouBox").addEventListener("click", async (event) => {
    const hot = event.target.closest("[data-ps-hot]");
    if (hot) { runPsSearch(hot.dataset.psHot, ps.platform, false); return; }
    const cat = event.target.closest("[data-ps-cat]");
    if (cat) {
      const next = Number(cat.dataset.psCat || 0);
      if (next !== ps.cat) { ps.cat = next; ps.squareItems = []; ps.squarePage = 0; ps.squareMore = false; loadPsSquare(false, false); }
      return;
    }
    const plat = event.target.closest("[data-ps-plat]");
    if (plat) {
      const next = plat.dataset.psPlat || "";
      if (next !== ps.platform) { ps.platform = next; if (ps.searched && ps.q) runPsSearch(ps.q, next, false); else renderPanSou(); }
      return;
    }
    const sortBtn = event.target.closest("[data-ps-sort]");
    if (sortBtn) {
      const next = sortBtn.dataset.psSort || "smart";
      if (next !== ps.sort) {
        ps.sort = next;
        if (ps.searched && ps.q) runPsSearch(ps.q, ps.platform, false);
        else renderPanSou();
      }
      return;
    }
    if (event.target.closest("#psHideDead")) {
      ps.hideDead = !ps.hideDead;
      if (ps.searched && ps.q) runPsSearch(ps.q, ps.platform, false);
      else renderPanSou();
      return;
    }
    if (event.target.closest("#psCheckLinks")) {
      checkPsLinks();
      return;
    }
    if (event.target.closest("#psBackSquare")) {
      ps.searched = false; ps.error = "";
      if (!ps.squareItems.length && ps.squareSupported) loadPsSquare(false, false);
      else renderPanSou();
      return;
    }
    if (event.target.closest("#psMore")) { loadPsSquare(true, false); return; }
    if (event.target.closest("#psFresh")) {
      if (ps.searched && ps.q) runPsSearch(ps.q, ps.platform, true);
      else loadPsSquare(false, true);
      return;
    }
    if (event.target.closest("#psCfgToggle")) { ps.cfgOpen = !ps.cfgOpen; renderPanSou(); return; }
    if (event.target.closest("#psCfgReset")) {
      try {
        const res = await call("POST", "api/pansou/config", { base_url: "", mode: "auto" });
        if (res && res.ok) {
          ps.cfg = res; ps.squareItems = []; ps.squareSupported = true; ps.searched = false; ps.cfgOpen = false;
          toast("已恢复默认盘搜源");
          loadPsSquare(false, true);
        } else toast((res && res.error) || "恢复失败", true);
      } catch (_) { toast("网络不通", true); }
      return;
    }
    if (event.target.closest("#psCfgSave")) {
      const urlEl = $("psBaseUrl"), modeEl = $("psMode");
      const base_url = urlEl ? urlEl.value.trim() : "";
      const mode = modeEl ? modeEl.value : "auto";
      try {
        const res = await call("POST", "api/pansou/config", { base_url, mode });
        if (res && res.ok) {
          ps.cfg = res; ps.squareItems = []; ps.squareSupported = true; ps.searched = false; ps.cfgOpen = false;
          toast("已切换盘搜源");
          loadPsSquare(false, true);
        } else toast((res && res.error) || "保存失败", true);
      } catch (_) { toast("保存失败，请检查地址格式", true); }
      return;
    }
    const rs = event.target.closest("[data-ps-rescan]");
    if (rs) { psRescanDrive(rs); }
  });
}

// ---- 跨平台自定义片单（#10，对接 server/relay/playlists.py） ----
const PL_SITE_LABELS = {
  library: "片库", bilibili: "B 站", youtube: "YouTube",
  qq: "腾讯视频", youku: "优酷", iqiyi: "爱奇艺", mgtv: "芒果 TV",
  web: "网址", cast: "投屏",
};
const plSiteLabel = (s) => PL_SITE_LABELS[String(s || "").toLowerCase()] || String(s || "视频");
function plCanonical(x) {
  if (!x || typeof x !== "object") return null;
  const play = x.play && typeof x.play === "object" ? x.play : null;
  let site = String(x.source || (play && play.site) || (play && play.kind) || "").toLowerCase();
  if (site === "feed" || site === "history") site = String((play && play.site) || "").toLowerCase();
  if (site === "cnplat") site = String((play && play.site) || "").toLowerCase();
  if (!PL_SITE_LABELS[site]) return null;
  let rawId = String((play && (play.id || play.item || play.url)) || x.id || x.url || "").trim();
  if (!rawId) return null;
  const safeId = rawId.slice(0, 175).replace(/[^A-Za-z0-9:_./=%?-]/g, "_");
  const key = `${site}:${safeId}`.slice(0, 200);
  const art = (x.art && typeof x.art === "object" ? x.art.url : (typeof x.art === "string" ? x.art : "")) || "";
  const ratio = (x.art && typeof x.art === "object" ? x.art.ratio : x.ratio) || "";
  return {
    key,
    site,
    title: String(x.title || "").trim().slice(0, 120) || "未命名视频",
    subtitle: String(x.subtitle || "").trim().slice(0, 160),
    art: String(art || "").trim(),
    ratio: (ratio === "wide" || ratio === "poster" || ratio === "square") ? ratio : "",
    duration: Number(x.duration || 0) > 0 ? Math.round(Number(x.duration)) : 0,
    play: play || { kind: site === "library" ? "library" : "feed", site, id: rawId },
    open: x.open && typeof x.open === "object" ? x.open : null,
    url: String(x.url || (play && play.url) || "").trim(),
  };
}
function plReorderKeys(items, index, delta) {
  const keys = (items || []).map((it) => it.key);
  const next = index + delta;
  if (index < 0 || index >= keys.length || next < 0 || next >= keys.length) return keys;
  const tmp = keys[index];
  keys[index] = keys[next];
  keys[next] = tmp;
  return keys;
}
const plState = { list: [], loaded: false, busy: false, at: 0, error: "", activeId: "", creating: false, editing: false, pickItem: null };
async function loadPlaylists(force) {
  if (plState.busy) return;
  if (!force && plState.loaded && Date.now() - plState.at < 8000) {
    if (route === "lib" && libTab === "playlists") renderPlaylists();
    return;
  }
  plState.busy = true;
  plState.error = "";
  if (route === "lib" && libTab === "playlists" && !plState.loaded) renderPlaylists();
  try {
    const ans = await call("GET", "api/playlists");
    plState.busy = false;
    if (!ans || !ans.ok) {
      plState.error = (ans && ans.error) || "读取片单失败";
    } else {
      plState.list = Array.isArray(ans.playlists) ? ans.playlists : [];
      plState.loaded = true;
      plState.at = Date.now();
    }
  } catch (error) {
    plState.busy = false;
    if (error instanceof SignedOut) { signedOut(); return; }
    plState.error = "网络不通";
  }
  if (route === "lib" && libTab === "playlists") renderPlaylists();
  if ($("plSheet") && !$("plSheet").hidden && plState.pickItem) renderPlaylistPicker();
}
function openPlaylists() {
  renderPlaylists();
  loadPlaylists(false);
}
function plCoverHTML(covers) {
  const cs = (covers || []).filter(Boolean).slice(0, 4);
  if (!cs.length) return `<div class="pl-cover"><span class="pl-ph">${ic("list", 30)}</span></div>`;
  const cls = cs.length === 1 ? " n1" : cs.length === 2 ? " n2" : "";
  return `<div class="pl-cover${cls}">${cs.map((u) => `<img src="${esc(u)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">`).join("")}</div>`;
}
function plPlayItem(it, queueAfter) {
  if (!it) return;
  const playObj = it.play && typeof it.play === "object" ? it.play : null;
  if (playObj && playObj.kind === "cnplat") {
    playCNItem({
      id: "pl:" + it.key,
      raw_id: playObj.id || it.key,
      site: it.site,
      title: it.title,
      subtitle: it.subtitle,
      art: it.art,
      url: it.url || playObj.url || "",
      episodes: [],
    }, 0, canCastCNToPc() ? "pc_cn" : "official");
    return;
  }
  if (!playObj) { toast("该条目缺少播放信息", true); return; }
  if (Array.isArray(queueAfter) && queueAfter.length) {
    playCtx.list = queueAfter.map((q) => ({
      id: "pl:" + q.key, title: q.title, subtitle: q.subtitle || plSiteLabel(q.site),
      art: q.art ? { url: q.art, ratio: q.ratio || "wide" } : undefined,
      play: q.play,
    }));
    playCtx.current = playCtx.list[0];
  }
  play(playObj, null, it.title, it.art || "");
}
function renderPlaylists() {
  const box = $("plBox");
  if (!box || route !== "lib" || libTab !== "playlists") return;
  if (plState.busy && !plState.loaded) { box.innerHTML = `<p class="hint">正在加载片单…</p>`; return; }
  if (plState.error && !plState.loaded) {
    box.innerHTML = `<p class="hint bad">${esc(plState.error)}</p><button type="button" class="ghost sm" data-pl-refresh="1">重试</button>`;
    return;
  }
  const active = plState.activeId ? plState.list.find((p) => p.id === plState.activeId) : null;
  if (active) {
    const items = active.items || [];
    const editForm = plState.editing ? `<form class="pl-form" id="plEditForm" autocomplete="off">
      <input type="text" name="name" class="field" maxlength="60" required value="${esc(active.name)}" placeholder="片单名称">
      <textarea name="desc" class="field" maxlength="200" rows="2" placeholder="简介（可选）">${esc(active.desc || "")}</textarea>
      <div class="inline"><button type="submit" class="btn pri sm">保存</button><button type="button" class="ghost sm" data-pl-edit="0">取消</button></div>
    </form>` : "";
    const rows = items.length ? items.map((it, idx) => {
      const thumb = it.art ? `<img src="${esc(it.art)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">` : "";
      const sub = [it.subtitle, it.duration > 0 ? clock(it.duration) : ""].filter(Boolean).join(" · ");
      return `<div class="pl-row">
        <button type="button" class="pl-row-play" data-pl-play="${idx}">
          <span class="pl-row-art">${thumb}</span>
          <span class="pl-row-tx"><b>${esc(it.title)}</b><small><span class="pl-badge">${esc(plSiteLabel(it.site))}</span>${esc(sub || "点击播放")}</small></span>
        </button>
        <div class="pl-row-acts">
          <button type="button" class="ghost sm" data-pl-move="${idx}" data-pl-dir="-1"${idx === 0 ? " disabled" : ""} title="上移" aria-label="上移">↑</button>
          <button type="button" class="ghost sm" data-pl-move="${idx}" data-pl-dir="1"${idx === items.length - 1 ? " disabled" : ""} title="下移" aria-label="下移">↓</button>
          <button type="button" class="ghost sm red" data-pl-rm="${esc(it.key)}" title="移出片单" aria-label="移出片单">移除</button>
        </div>
      </div>`;
    }).join("") : `<div class="fav-empty"><b>片单还是空的</b>在任意视频卡片上右键或点击「+ 片单」即可跨平台收录到这里。</div>`;
    box.innerHTML = `<div class="pl-head">
      <div class="pl-head-l">
        <button type="button" class="ghost sm" data-pl-back="1">${ic("back", 16)}全部片单</button>
        <h2>${esc(active.name)}</h2>
        <span class="hint">${items.length} 条${active.desc ? " · " + esc(active.desc) : ""}</span>
      </div>
      <div class="inline">
        ${items.length ? `<button type="button" class="btn pri sm" data-pl-playall="1">${ic("play", 15)}全部连播</button>` : ""}
        <button type="button" class="ghost sm" data-pl-edit="${plState.editing ? "0" : "1"}">编辑</button>
        <button type="button" class="ghost sm red" data-pl-del="${esc(active.id)}">删除片单</button>
      </div>
    </div>${editForm}<div class="pl-items">${rows}</div>`;
    return;
  }
  const createForm = plState.creating ? `<form class="pl-form" id="plCreateForm" autocomplete="off">
    <input type="text" name="name" class="field" maxlength="60" required placeholder="片单名称（例如：周末必看、学习收藏）">
    <textarea name="desc" class="field" maxlength="200" rows="2" placeholder="简介（可选）"></textarea>
    <div class="inline"><button type="submit" class="btn pri sm">创建</button><button type="button" class="ghost sm" data-pl-create="0">取消</button></div>
  </form>` : "";
  const cards = plState.list.length ? `<div class="pl-grid">${plState.list.map((p) => {
    const sub = [p.count + " 条", p.updated_at ? ago(p.updated_at) : ""].filter(Boolean).join(" · ");
    return `<button type="button" class="pl-card" data-pl-open="${esc(p.id)}">${plCoverHTML(p.covers)}<b>${esc(p.name)}</b><small>${esc(p.desc || sub)}</small></button>`;
  }).join("")}</div>` : `<div class="fav-empty"><b>还没有自定义片单</b>点击「新建片单」，把片库、B 站、YouTube、腾讯/优酷/爱奇艺/芒果 TV 的内容编排在一起。</div>`;
  box.innerHTML = `<div class="pl-head">
    <div class="pl-head-l"><h2>我的片单</h2><span class="hint">${plState.list.length} 个片单</span></div>
    <div class="inline">
      <button type="button" class="btn pri sm" data-pl-create="${plState.creating ? "0" : "1"}">${ic("plus", 15)}新建片单</button>
      <button type="button" class="ghost sm" data-pl-refresh="1">刷新</button>
    </div>
  </div>${createForm}${cards}`;
}
function openPlaylistPicker(item) {
  if (!item) return;
  plState.pickItem = item;
  const sheet = $("plSheet");
  if (!sheet) return;
  $("plSheetTitle").textContent = "加入片单";
  $("plSheetSub").textContent = item.title || "";
  openSheet(sheet);
  renderPlaylistPicker();
  if (!plState.loaded) loadPlaylists(false);
}
function renderPlaylistPicker() {
  const body = $("plSheetBody"), item = plState.pickItem;
  if (!body || !item) return;
  if (plState.busy && !plState.loaded) { body.innerHTML = `<p class="hint">正在加载片单…</p>`; return; }
  const rows = plState.list.length ? `<div class="pl-pick-list">${plState.list.map((p) => {
    const has = (p.items || []).some((x) => x.key === item.key);
    return `<button type="button" class="pl-pick-btn" data-pl-add="${esc(p.id)}"${has ? " disabled" : ""}><b>${esc(p.name)}</b><small>${has ? "已收录" : p.count + " 条"}</small></button>`;
  }).join("")}</div>` : `<p class="hint" style="margin-bottom:10px">还没有片单，在下方直接新建并加入。</p>`;
  body.innerHTML = `${rows}<form class="pl-quick" id="plQuickForm" autocomplete="off"><input type="text" name="name" class="field" maxlength="60" required placeholder="新建片单名称并立即加入"><button type="submit" class="btn pri sm">新建并加入</button></form>`;
}
function plReplaceLocal(updated) {
  if (!updated || !updated.id) return;
  const idx = plState.list.findIndex((p) => p.id === updated.id);
  if (idx >= 0) plState.list[idx] = updated;
  else plState.list.unshift(updated);
}
if ($("plBox")) {
  $("plBox").addEventListener("click", async (event) => {
    const t = event.target.closest("button");
    if (!t) return;
    const ds = t.dataset;
    if (ds.plRefresh) { loadPlaylists(true); return; }
    if (ds.plCreate !== undefined) { plState.creating = ds.plCreate === "1"; renderPlaylists(); return; }
    if (ds.plOpen) { plState.activeId = ds.plOpen; plState.editing = false; renderPlaylists(); return; }
    if (ds.plBack) { plState.activeId = ""; plState.editing = false; renderPlaylists(); return; }
    if (ds.plEdit !== undefined) { plState.editing = ds.plEdit === "1"; renderPlaylists(); return; }
    const active = plState.list.find((p) => p.id === plState.activeId);
    if (ds.plDel) {
      if (t.dataset.sure !== "1") {
        t.dataset.sure = "1"; t.textContent = "确定删除？";
        setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "删除片单"; } }, 4000);
        return;
      }
      try {
        const ans = await call("POST", "api/playlists/delete", { id: ds.plDel });
        if (ans && ans.ok) {
          plState.list = plState.list.filter((p) => p.id !== ds.plDel);
          plState.activeId = ""; plState.editing = false;
          toast("已删除片单");
          renderPlaylists();
        } else toast((ans && ans.error) || "删除失败", true);
      } catch (_) { toast("网络不通", true); }
      return;
    }
    if (ds.plPlayall && active && (active.items || []).length) {
      const queueable = active.items.filter((x) => x.play && x.play.kind !== "cnplat");
      plPlayItem(active.items[0], queueable.length ? queueable : null);
      return;
    }
    if (ds.plPlay !== undefined && active) {
      const idx = Number(ds.plPlay);
      const it = (active.items || [])[idx];
      if (it) {
        const rest = active.items.slice(idx).filter((x) => x.play && x.play.kind !== "cnplat");
        plPlayItem(it, rest.length ? rest : null);
      }
      return;
    }
    if (ds.plMove !== undefined && active) {
      const idx = Number(ds.plMove), dir = Number(ds.plDir || 0);
      const keys = plReorderKeys(active.items, idx, dir);
      try {
        const ans = await call("POST", "api/playlists/reorder", { id: active.id, keys });
        if (ans && ans.ok && ans.playlist) { plReplaceLocal(ans.playlist); renderPlaylists(); }
        else toast((ans && ans.error) || "排序失败", true);
      } catch (_) { toast("网络不通", true); }
      return;
    }
    if (ds.plRm && active) {
      try {
        const ans = await call("POST", "api/playlists/remove", { id: active.id, key: ds.plRm });
        if (ans && ans.ok && ans.playlist) { plReplaceLocal(ans.playlist); toast("已移出片单"); renderPlaylists(); }
        else toast((ans && ans.error) || "移除失败", true);
      } catch (_) { toast("网络不通", true); }
    }
  });
  $("plBox").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target, fd = new FormData(form);
    const name = String(fd.get("name") || "").trim(), desc = String(fd.get("desc") || "").trim();
    if (!name) return;
    if (form.id === "plCreateForm") {
      try {
        const ans = await call("POST", "api/playlists/create", { name, desc });
        if (ans && ans.ok && ans.playlist) {
          plReplaceLocal(ans.playlist);
          plState.creating = false;
          toast("已创建片单「" + ans.playlist.name + "」");
          renderPlaylists();
        } else toast((ans && ans.error) || "创建失败", true);
      } catch (_) { toast("网络不通", true); }
    } else if (form.id === "plEditForm" && plState.activeId) {
      try {
        const ans = await call("POST", "api/playlists/update", { id: plState.activeId, name, desc });
        if (ans && ans.ok && ans.playlist) {
          plReplaceLocal(ans.playlist);
          plState.editing = false;
          toast("已保存修改");
          renderPlaylists();
        } else toast((ans && ans.error) || "保存失败", true);
      } catch (_) { toast("网络不通", true); }
    }
  });
}
if ($("plSheetBody")) {
  $("plSheetBody").addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-pl-add]");
    if (!btn || !plState.pickItem) return;
    const pid = btn.dataset.plAdd;
    btn.disabled = true;
    try {
      const ans = await call("POST", "api/playlists/add", { id: pid, item: plState.pickItem });
      if (ans && ans.ok && ans.playlist) {
        plReplaceLocal(ans.playlist);
        toast(ans.already ? "已经在「" + ans.playlist.name + "」里了" : "已加入「" + ans.playlist.name + "」");
        closeSheets(true);
        if (route === "lib" && libTab === "playlists") renderPlaylists();
      } else { btn.disabled = false; toast((ans && ans.error) || "加入失败", true); }
    } catch (_) { btn.disabled = false; toast("网络不通", true); }
  });
  $("plSheetBody").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (event.target.id !== "plQuickForm" || !plState.pickItem) return;
    const name = String(new FormData(event.target).get("name") || "").trim();
    if (!name) return;
    try {
      const made = await call("POST", "api/playlists/create", { name });
      if (!made || !made.ok || !made.playlist) { toast((made && made.error) || "创建失败", true); return; }
      const added = await call("POST", "api/playlists/add", { id: made.playlist.id, item: plState.pickItem });
      if (added && added.ok && added.playlist) {
        plReplaceLocal(added.playlist);
        toast("已创建并加入「" + added.playlist.name + "」");
        closeSheets(true);
        if (route === "lib" && libTab === "playlists") renderPlaylists();
      } else toast((added && added.error) || "加入失败", true);
    } catch (_) { toast("网络不通", true); }
  });
}

const LIB_TABS = [["local", "我的片库", "lib"], ["pansou", "网盘找片", "search"], ["web", "网址片源", "link"], ["history", "历史", "hist"], ["calendar", "日历", "cal"], ["favs", "收藏", "star"], ["bookmarks", "书签", "bookmark"], ["playlists", "片单", "list"], ["douban", "豆瓣", "star"]];

const bmState = { items: [], busy: false, error: "", at: 0 };
const bmItemMap = new Map();
function openBookmarks() {
  renderBookmarks();
  if (!bmState.items.length || Date.now() - bmState.at > 10000) loadBookmarks();
}
async function loadBookmarks() {
  if (bmState.busy) return;
  bmState.busy = true;
  bmState.error = "";
  renderBookmarks();
  try {
    const ans = await call("GET", "api/bookmarks");
    bmState.busy = false;
    if (!ans || !ans.ok) {
      bmState.error = (ans && ans.error) || "加载书签失败";
    } else {
      bmState.items = Array.isArray(ans.items) ? ans.items : [];
      bmState.at = Date.now();
    }
  } catch (err) {
    bmState.busy = false;
    if (err instanceof SignedOut) signedOut();
    else bmState.error = "网络不通，请稍后重试";
  }
  if (route === "lib" && libTab === "bookmarks") renderBookmarks();
}
function renderBookmarks() {
  const box = $("bmBox");
  if (!box) return;
  bmItemMap.clear();
  const bar = `<div class="bm-bar"><p>跨平台时间轴书签（共 ${bmState.items.length} 条）</p><button type="button" class="btn sm" id="bmFresh">${ic("refresh", 15)}刷新</button></div>`;
  let body = "";
  if (bmState.busy && !bmState.items.length) {
    body = `<div class="fav-empty"><p class="hint">正在加载书签…</p></div>`;
  } else if (bmState.error && !bmState.items.length) {
    body = `<div class="fav-empty"><b>加载失败</b>${esc(bmState.error)}</div>`;
  } else if (!bmState.items.length) {
    body = `<div class="fav-empty"><b>还没有书签</b>播放视频时点控制栏的书签按钮或按 B 键即可打点记录。</div>`;
  } else {
    body = `<div class="bm-list">` + bmState.items.map((bm) => {
      bmItemMap.set(bm.id, bm);
      const cover = bm.art ? `<img src="${esc(bm.art)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : art(bm.title || "书签", "w");
      const meta = [bm.site || "", bm.duration ? "总长 " + clock(bm.duration) : ""].filter(Boolean).join(" · ");
      return `<div class="bm-row">
        <button type="button" class="bm-main" data-bm-play="${esc(bm.id)}">
          <span class="bm-art">${cover}<span class="bm-time">${esc(clock(bm.position || 0))}</span></span>
          <span class="bm-tx"><b>${esc(bm.title || bm.key || "视频")}</b>${bm.note ? `<span class="bm-note">${esc(bm.note)}</span>` : ""}${meta ? `<span class="bm-meta">${esc(meta)}</span>` : ""}</span>
        </button>
        <button type="button" class="btn sm bm-del" data-bm-del="${esc(bm.id)}" aria-label="删除书签">删除</button>
      </div>`;
    }).join("") + `</div>`;
  }
  box.innerHTML = bar + body;
}
if ($("bmBox")) {
  $("bmBox").addEventListener("click", async (event) => {
    if (event.target.closest("#bmFresh")) {
      loadBookmarks();
      return;
    }
    const delBtn = event.target.closest("[data-bm-del]");
    if (delBtn) {
      const id = delBtn.dataset.bmDel;
      if (!id) return;
      delBtn.disabled = true;
      try {
        const ans = await call("POST", "api/bookmarks/delete", { id });
        if (!ans || !ans.ok) {
          toast((ans && ans.error) || "删除失败", true);
          delBtn.disabled = false;
          return;
        }
        bmState.items = bmState.items.filter((x) => x.id !== id);
        pcBookmarks = pcBookmarks.filter((x) => x.id !== id);
        renderPcMarks();
        renderBookmarks();
        toast("已删除书签");
      } catch (err) {
        delBtn.disabled = false;
        if (err instanceof SignedOut) signedOut();
        else toast("删除失败", true);
      }
      return;
    }
    const playBtn = event.target.closest("[data-bm-play]");
    if (playBtn) {
      const bm = bmItemMap.get(playBtn.dataset.bmPlay);
      if (!bm) return;
      if (watching && pcMediaKey(watching) === bm.key && watching.seekable) {
        pcSeek(Number(bm.position) || 0, true);
        pcOsd("bookmark", "书签 " + clock(bm.position || 0));
        return;
      }
      if (bm.play && typeof bm.play === "object") {
        pendingBookmarkSeek = { key: bm.key, position: Number(bm.position) || 0 };
        play(bm.play, PC, bm.title || "", bm.art || "");
      } else {
        toast("该书签没有可直接播放的链接", true);
      }
    }
  });
}

// ---- 追更日历与桌面通知的纯函数 (#11) ----
function calFilterItems(days, kind) {
  const want = String(kind || "").trim();
  const list = Array.isArray(days) ? days : [];
  if (!want || want === "all") return list.filter((d) => d && Array.isArray(d.items) && d.items.length > 0);
  const out = [];
  for (const d of list) {
    if (!d || !Array.isArray(d.items)) continue;
    const filtered = d.items.filter((it) => it && it.kind === want);
    if (filtered.length > 0) out.push(Object.assign({}, d, { items: filtered }));
  }
  return out;
}
function pickNewNotifications(latest, notifiedIds, maxCount = 3) {
  const list = Array.isArray(latest) ? latest : [];
  const seen = new Set(
    notifiedIds && typeof notifiedIds[Symbol.iterator] === "function" && typeof notifiedIds !== "string"
      ? notifiedIds
      : [],
  );
  const limit = Math.max(0, Number(maxCount) || 0);
  const out = [];
  for (const it of list) {
    if (!it || !it.id) continue;
    const id = String(it.id);
    if (seen.has(id)) continue;
    out.push(it);
    if (out.length >= limit) break;
  }
  return out;
}
const CAL_KINDS = [["", "全部"], ["library", "片库上新"], ["series", "剧集追更"], ["creator", "UP 主更新"], ["wish", "想看到片"]];
const CAL_KIND_LABEL = { library: "片库上新", series: "剧集追更", creator: "UP 主更新", wish: "想看到片" };
const calState = { days: [], latest: [], total: 0, kind: "", busy: false, error: "", at: 0 };
const calItemMap = new Map();
function openCalendar() {
  renderCalendar();
  if (!calState.days.length || Date.now() - calState.at > 60000) loadCalendar(false, false);
}
async function loadCalendar(fresh, silent) {
  if (calState.busy) return;
  if (!silent) { calState.busy = true; calState.error = ""; renderCalendar(); }
  try {
    const ans = await call("GET", "api/updates/calendar?days=14" + (fresh ? "&fresh=1" : ""));
    calState.busy = false;
    if (!ans || !ans.ok) {
      if (!silent) { calState.error = (ans && ans.error) || "加载日历失败"; renderCalendar(); }
      return;
    }
    calState.days = Array.isArray(ans.days) ? ans.days : [];
    calState.latest = Array.isArray(ans.latest) ? ans.latest : [];
    calState.total = Number(ans.total || 0);
    calState.at = Date.now();
    dispatchDesktopNotifications(calState.latest);
  } catch (error) {
    calState.busy = false;
    if (error instanceof SignedOut) signedOut();
    else if (!silent) calState.error = "网络不通，请稍后重试";
  }
  if (!silent && route === "lib" && libTab === "calendar") renderCalendar();
}
function renderCalendar() {
  const box = $("calBox");
  if (!box) return;
  const notifyOn = isNotifyUpdates();
  const chipsHTML = `<div class="chips" role="group" aria-label="更新来源">${CAL_KINDS.map(([k, t]) => `<button type="button" data-cal-kind="${k}" aria-pressed="${calState.kind === k}">${t}</button>`).join("")}</div>`;
  const barHTML = `<div class="cal-bar">${chipsHTML}<div class="cal-bar-acts"><button type="button" class="btn sm${notifyOn ? " pri" : ""}" data-cal-notify="1" aria-pressed="${notifyOn}">${ic("bell", 15)}新剧更新桌面通知</button><button type="button" class="btn sm" id="calFresh">${ic("refresh", 15)}刷新</button></div></div>`;
  const filteredDays = calFilterItems(calState.days, calState.kind);
  calItemMap.clear();
  let body = "";
  if (calState.busy && !calState.days.length) {
    body = `<div class="cal-empty"><p class="hint">正在整理最近 14 天的更新…</p></div>`;
  } else if (calState.error && !calState.days.length) {
    body = `<div class="fav-empty"><b>加载失败</b>${esc(calState.error)}</div>`;
  } else if (!filteredDays.length) {
    body = `<div class="fav-empty"><b>暂无更新</b>${calState.kind ? "换个来源分类看看，或点击右上角刷新。" : "最近 14 天暂时没有片库上新、追更或 UP 主更新。"}</div>`;
  } else {
    body = `<div class="cal-days">` + filteredDays.map((d) => {
      const itemsHTML = d.items.map((it) => {
        const id = String(it.id || Math.random().toString(36).slice(2));
        calItemMap.set(id, it);
        const kindLabel = CAL_KIND_LABEL[it.kind] || it.source || "更新";
        const cover = it.art ? `<img src="${esc(it.art)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : art(it.title || "更新", "w");
        return `<button type="button" class="cal-row" data-cal-item="${esc(id)}">
          <span class="cal-art">${cover}</span>
          <span class="cal-tx"><b>${esc(it.title || "")}</b><small>${esc(it.subtitle || "")}</small></span>
          <span class="cal-pill cal-k-${esc(it.kind || "other")}">${esc(kindLabel)}</span>
        </button>`;
      }).join("");
      return `<section class="cal-day${d.is_today ? " today" : ""}"><h3 class="cal-day-h"><span>${esc(d.label || d.date || "")}</span>${d.is_today ? `<i class="cal-today-badge">今天</i>` : ""}<small>${d.items.length} 条</small></h3><div class="cal-list">${itemsHTML}</div></section>`;
    }).join("") + `</div>`;
  }
  box.innerHTML = barHTML + body;
}
if ($("calBox")) {
  $("calBox").addEventListener("click", (event) => {
    const kBtn = event.target.closest("[data-cal-kind]");
    if (kBtn) {
      calState.kind = kBtn.dataset.calKind || "";
      renderCalendar();
      return;
    }
    if (event.target.closest("[data-cal-notify]")) {
      const next = !isNotifyUpdates();
      setNotifyUpdates(next, true);
      toast(next ? "已开启新剧更新桌面通知" : "已关闭新剧更新桌面通知");
      renderCalendar();
      return;
    }
    if (event.target.closest("#calFresh")) {
      loadCalendar(true, false);
      toast("正在刷新追更日历…");
      return;
    }
    const row = event.target.closest("[data-cal-item]");
    if (row) {
      const it = calItemMap.get(row.dataset.calItem);
      if (!it) return;
      if (it.play && typeof it.play === "object" && it.play.playable !== false) {
        play(it.play, null, it.title || "", it.art || "");
      } else if (it.open) {
        location.hash = "#/" + String(it.open).replace(/^#?\/?/, "");
      }
    }
  });
}
const HIST_KINDS = [["all", "全部"], ["video", "视频"], ["pgc", "剧集·番剧"], ["yt", "YouTube"], ["lib", "片库"]];
// ---- 片库播放历史的几个纯函数（tests/console_libhist_test.mjs 截出这一段单独测）----
// 片库的一行 → 「历史」那样的一条（histRow 画）：标题「X医生 · 第 2 季 第 5 集」（片库里这部剧不止一季才写第几季），
// 下面一行是这一集的名字（电影、其他视频写「电影」「视频」）；finished 的进度条画满、写「看完了」。
function libHistItem(r) {
  const ep = r.kind === "episode";
  let head = r.name || r.title || "?";
  if (ep && r.episode) head += " · " + (r.seasons > 1 ? "第 " + r.season + " 季 " : "") + "第 " + r.episode + " 集";
  // 这一集的名字只是「第 5 集」「S02E05」（文件名里只有集数）时不再写一遍。
  const plain = !r.title || r.title === r.name || /^(第\s*\d+\s*集|s\d{1,2}\s*e\d{1,4}|ep?\s*\d{1,4})$/i.test(r.title.trim());
  const sub = ep ? (plain ? "" : r.title) : r.kind === "movie" ? "电影" : "视频";
  return { id: "lh-" + r.id, title: head, subtitle: sub, source: "library", lib: r.id,
           hist: { head, ep: sub, type: "lib", device: r.device || "" },
           progress: { position: r.position || 0, duration: r.duration || 0, done: !!r.finished },
           watched_at: r.at || 0, art: { url: r.art || "", ratio: "poster" },
           play: { kind: "library", id: r.id, playable: r.playable !== false } };
}
// 「全部」：B 站的和片库的按看的时间穿插，最近的在前（一样时 B 站的在前）。B 站的还能往下翻（more）时，比已经取到的
// 最旧那条还早的片库记录先不放，免得翻一页顺序就乱跳；翻到底了（或没有 B 站的）全放上。
function histMerge(bili, libs, more) {
  const floor = more && bili.length ? Math.min(...bili.map((x) => x.watched_at || 0)) : -Infinity;
  const mixed = bili.concat(libs.filter((x) => (x.watched_at || 0) >= floor)).map((x, i) => [x, i]);
  mixed.sort((a, b) => (b[0].watched_at || 0) - (a[0].watched_at || 0) || a[1] - b[1]);
  return mixed.map(([x]) => x);
}
// ---- 片库播放历史的纯函数到此 ----
const hist = { items: [], more: null, state: "", message: "", busy: false, at: 0, writeback: null, kind: "all", ytAsked: false };
const histYtState = { items: [], page: 0, more: true, busy: false, state: "", message: "", at: 0, polls: 0 };
// 片库的播放历史：ok 是问到过（没有片库的——云端、访客——是 404，标签不出来）；failed 是这次没取到（只在「片库」里说一句）。
const libHist = { rows: [], ok: false, off: false, failed: false, busy: false, at: 0 };
let libTab = "", libNavHTML = "", histTimer = 0;
function libNav() {
  if (!me) return;
  const want = route === "lib" ? routeParts()[1] || "" : "";
  const cur = LIB_TABS.some(([id]) => id === want) ? want : "local";
  const html = LIB_TABS.map(([id, t, i]) => `<a href="#/lib/${id}" data-k="lib-${id}"${id === cur ? ' aria-current="page"' : ""}>${ic(i, 16)}${t}</a>`).join("");
  if (html !== libNavHTML) {
    const k = focusKey();
    $("libNav").innerHTML = libNavHTML = html;
    restoreFocus(k);
  }
  for (const pane of qsa("#app .lpane")) pane.hidden = pane.dataset.pane !== cur;
  libTab = cur;
  if (cur === "history") { renderHist(); loadHist(false); loadLibHist(false); }
  if (cur === "calendar") { openCalendar(); }
  if (cur === "bookmarks") { openBookmarks(); }
  if (cur === "pansou") { openPanSou(); }
  if (cur === "favs") { openFavs(); }
  if (cur === "playlists") { openPlaylists(); }
  if (cur === "web") { webOpen(); loadWebLib(false); }
  if (cur === "local") {
    renderLib(); loadLib(false); loadDrive();
    if (lib.view === "folders") loadLibBrowse(lib.browse.source, lib.browse.dir, lib.browse.sort);
    if (lib.view === "recent") loadLibRecent(false);
  }
  if (cur === "douban") dbRoute();
}
// YouTube 观看记录（管理员、YouTube 开着）：就是首页那一排（feedRows.yt_history），在这里多一个标签。
const histYt = () => !!(feedsInfo && feedsInfo.rows.some((r) => r.id === "yt_history" && r.state !== "hidden"));
async function loadHist(more, again) {
  if (!data) return;               // /api/state 还没到：到了以后 render() 再叫
  if (!feedsOn()) { hist.state = "off"; renderHist(); return; }
  if (hist.busy || (!more && !again && Date.now() - hist.at < 5000)) return;
  hist.busy = true;
  renderHistMore();
  const c = hist.more;
  const q = more && c ? "?max=" + c.max + "&view_at=" + c.view_at + (c.business ? "&business=" + encodeURIComponent(c.business) : "") : "?fresh=1";
  let answer;
  try { answer = await call("GET", "api/feeds/history" + q); }
  catch (error) {
    hist.busy = false;
    if (error instanceof SignedOut) signedOut(); else { toast("网络不通", true); renderHist(); }
    return;
  }
  hist.busy = false;
  if (!answer.ok) { toast(answer.error, true); renderHist(); return; }
  if (answer.cooldown && !more && again) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  if (!more) hist.at = Date.now();
  hist.state = answer.state;
  hist.message = answer.message || "";
  hist.writeback = answer.writeback;
  if (more) {
    const have = new Set(hist.items.map((x) => x.id));
    hist.items = hist.items.concat(answer.items.filter((x) => !have.has(x.id)));
  } else if (answer.items.length || answer.state !== "loading") hist.items = answer.items;
  hist.more = answer.more;
  // 首页那一排正好在取（后台线程）：等一下再问。
  clearTimeout(histTimer);
  if (answer.state === "loading") histTimer = setTimeout(() => {
    if ((route === "lib" && libTab === "history") || (route === "bili" && fp.bili.tab === "history")) loadHist(false, true);
  }, 1500);
  renderHist();
  if (route === "bili" && fp.bili.tab === "history") fpRender("bili");
}
// 在这台电脑上看完、关掉窗口以后：中转已经报给 B 站（开着同步时），过一会儿重新取一次；片库的看到哪里马上就有。
function histAfterPlay() {
  if (route === "bili" && fp.bili.tab === "history") {
    clearTimeout(histTimer);
    histTimer = setTimeout(() => loadHist(false, true), 3000);
    return;
  }
  if (route !== "lib" || libTab !== "history") return;
  loadLibHist(true);
  clearTimeout(histTimer);
  histTimer = setTimeout(() => loadHist(false, true), 3000);
}
async function loadLibHist(force) {
  if (!me || isGuest() || libHist.off || libHist.busy || (!force && Date.now() - libHist.at < 5000)) return;
  libHist.busy = true;
  let answer = null;
  try { answer = await call("GET", "api/library/history"); }
  catch (error) {
    // 404：这里没有片库（云端）或不是家里人，不出这个标签；别的（断网）只在「片库」里说一句，不挡 B 站的。
    if (error instanceof SignedOut) libHist.off = true; else libHist.failed = true;
  }
  libHist.busy = false;
  libHist.at = Date.now();
  if (answer && answer.ok) Object.assign(libHist, { rows: answer.items, ok: true, failed: false });
  else if (answer) libHist.failed = true;
  renderHist();
}
async function libHistRemove(body, btn) {
  let answer;
  btn.disabled = true;
  try { answer = await call("POST", "api/library/history/remove", body); }
  catch (error) { answer = { ok: false, error: "网络不通" }; }
  btn.disabled = false;
  if (!answer.ok) { toast(answer.error || "没删掉", true); return; }
  if (body.all) libHist.rows = [];
  else libHist.rows = libHist.rows.filter((r) => r.id !== body.id);
  toast(body.all ? "片库的播放历史清空了（片子本身不动）" : "删掉了这条记录");
  renderHist();
  loadHome(true);                  // 首页的「继续观看」跟着变
}
function histGroup(at) {
  const t = new Date(), start = new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime() / 1000;
  return at >= start ? "今天" : at >= start - 86400 ? "昨天" : "更早";
}
function histRow(x, group) {
  const id = reg(x);
  const h = x.hist || { head: x.title, ep: x.subtitle || "" };
  const p = x.progress || {};
  const pct = p.duration ? (p.done ? 1 : p.position / p.duration) : 0;
  const at = x.watched_at || 0, d = new Date(at * 1000);
  const time = !at ? "" : group !== "更早" ? hm(at)
    : (d.getFullYear() === new Date().getFullYear() ? "" : d.getFullYear() + "年") + (d.getMonth() + 1) + "月" + d.getDate() + "日";
  const how = p.done ? "看完了" : p.position ? "看到 " + clock(p.position) + (p.duration ? " / " + clock(p.duration) : "") : "";
  const lib = h.type === "lib";
  const resume = lib ? (p.done ? "，从头看" : p.position ? "，从 " + clock(p.position) + " 接着看" : "")
    : x.play && x.play.start ? "，从 " + clock(x.play.start) + " 接着看" : "";
  // 片库的海报是竖的：模糊的放大一张垫底，整张放在中间；左上角标「片库」。
  const look = lib ? `<span class="art lp">${art(x.title, "w")}${imgTag(x.art.url, "bg")}${imgTag(x.art.url)}<span class="badge">片库</span>${pbar(pct)}</span>`
    : `<span class="art">${itemArt(x, "w")}${pbar(pct)}</span>`;
  const row = `<button class="hrow" data-play="${esc(id)}" data-k="h-${esc(id)}" aria-label="播放 ${esc(x.title)}${resume}">${look}
    <span class="htx"><b>${esc(h.head)}</b>${h.ep ? `<small>${esc(h.ep)}</small>` : ""}<small class="hm">${esc([how, h.device, time].filter(Boolean).join(" · "))}</small></span></button>`;
  return lib ? `<div class="hitem">${row}<button class="hdel" data-lhdel="${esc(x.lib)}" data-k="hd-${esc(x.lib)}" aria-label="从片库历史里删掉「${esc(x.title)}」" title="删掉这条记录">${ic("x", 16)}</button></div>` : row;
}
function histList(items, note) {
  let o = note ? `<p class="hint">${esc(note)}</p>` : "", last = null;
  for (const x of items) {
    const g = histGroup(x.watched_at);
    if (g !== last) { o += (last === null ? "" : "</div>") + `<h3 class="hgrp">${g}</h3><div class="hlist">`; last = g; }
    o += histRow(x, g);
  }
  return last === null ? o : o + "</div>";
}
// 「片库」标签：空的、没取到的各说一句；有记录时上面一个「清空片库历史」（两步确认）。
function libHistHTML() {
  if (libHist.failed && !libHist.rows.length) return '<p class="hint">片库的播放历史没取到。<button class="linkbtn" data-lhretry>再试一次</button></p>';
  if (!libHist.rows.length) {
    return `<div class="empty sm"><b>${libHist.ok ? "还没有片库的播放记录" : "正在加载…"}</b>${libHist.ok ? '<p>在「我的片库」里看过的电影、每一集都会记在这里，点一下接着看</p><a class="btn sm" href="#/lib/local">去我的片库</a>' : ""}</div>`;
  }
  return `<div class="lhbar"><button class="ghost" data-lhclear>清空片库历史</button></div>` + histList(libHist.rows.map(libHistItem), "");
}
async function loadYtHist(more, fresh, silent = false) {
  if (!data || !feedsOn()) return;
  if (!silent && (histYtState.busy || (!more && !fresh && histYtState.items.length && Date.now() - histYtState.at < 5000))) return;
  if (more && !histYtState.more) return;
  if (!silent) {
    histYtState.busy = true;
    renderHistMore();
    if (route === "yt" && fp.yt.tab === "history") fpRender("yt");
  }
  const page = more ? (histYtState.page || 1) + 1 : 1;
  let answer;
  try { answer = await fetchFeedPage("yt_hist", { page, fresh: !!fresh }); }
  catch (error) {
    if (!silent) histYtState.busy = false;
    if (error instanceof SignedOut) signedOut();
    else if (!silent) {
      histYtState.message = "网络不通，请重试";
      renderHist();
      if (route === "yt" && fp.yt.tab === "history") fpRender("yt");
    }
    return;
  }
  if (!silent) histYtState.busy = false;
  if (!answer || !answer.ok) {
    if (!silent) {
      toast((answer && answer.error) || "取不到 YouTube 观看记录", true);
      renderHist();
      if (route === "yt" && fp.yt.tab === "history") fpRender("yt");
    }
    return;
  }
  if (answer.cooldown && fresh) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  histYtState.state = answer.state || "";
  histYtState.message = answer.message || "";
  if (more) {
    const have = new Set(histYtState.items.map((x) => x.id));
    histYtState.items = histYtState.items.concat((answer.items || []).filter((x) => !have.has(x.id)));
    histYtState.page = answer.page || page;
    histYtState.more = !!answer.more;
  } else {
    histYtState.at = Date.now();
    if ((answer.items && answer.items.length) || answer.state !== "loading") {
      histYtState.items = answer.items || [];
      histYtState.page = 1;
    }
    histYtState.more = !!answer.more;
    clearTimeout(histTimer);
    if (answer.loading && histYtState.polls++ < 30) {
      histTimer = setTimeout(() => {
        if ((route === "lib" && libTab === "history" && hist.kind === "yt") || (route === "yt" && fp.yt.tab === "history")) loadYtHist(false, false, true);
      }, 3000);
    } else if (!answer.loading) histYtState.polls = 0;
  }
  renderHist();
  if (route === "yt" && fp.yt.tab === "history") fpRender("yt");
}
function histNear() {
  if (route !== "lib" || libTab !== "history") return;
  const m = $("main");
  if (m.scrollHeight - m.scrollTop - m.clientHeight > 600) return;
  if (hist.kind === "yt") {
    if (!histYtState.busy && histYtState.more && histYtState.state === "ready") loadYtHist(true, false);
  } else if (hist.kind !== "lib") {
    if (!hist.busy && hist.more && hist.state === "ready") loadHist(true);
  }
}
function renderHistMore() {
  const btn = $("histMore");
  if (hist.kind === "yt") {
    btn.hidden = !histYtState.items.length || !histYtState.more || histYtState.state === "login" || histYtState.state === "hidden";
    btn.disabled = histYtState.busy;
    btn.textContent = histYtState.busy ? "正在加载…" : "加载更多";
    return;
  }
  btn.hidden = hist.kind === "lib" || !hist.more || hist.state === "login" || hist.state === "off";
  btn.disabled = hist.busy;
  btn.textContent = hist.busy && hist.items.length ? "正在加载…" : "加载更多";
}
function renderHist() {
  if (route !== "lib" || libTab !== "history") return;
  const login = hist.state === "login" || hist.state === "off";
  // 没登录 B 站（或这里没有 B 站的记录）时只剩「全部」和「片库」；没有片库时没有「片库」。
  const kinds = HIST_KINDS.filter(([id]) => (id !== "yt" || histYt()) && (id !== "lib" || libHist.ok) && (!login || id === "all" || id === "lib"));
  if (!kinds.some(([id]) => id === hist.kind)) hist.kind = "all";
  $("histChips").hidden = login && !libHist.ok;
  $("histChips").innerHTML = kinds.map(([id, t]) => `<button data-hk="${id}" aria-pressed="${id === hist.kind}">${t}</button>`).join("");
  $("histSyncRow").hidden = login || hist.writeback == null || hist.kind === "lib";
  $("histSync").setAttribute("aria-checked", String(!!hist.writeback));
  renderHistMore();
  const box = $("histBox");
  const libs = libHist.rows.map(libHistItem);
  if (hist.kind === "lib") {
    const k = focusKey();
    box.innerHTML = libHistHTML();
    restoreFocus(k);
    return;
  }
  if (login) {
    // B 站那边没有记录可给：先说一句，片库的照样列在下面。
    const k = focusKey();
    box.innerHTML = (hist.state === "off" ? '<div class="empty sm"><b>这里没有 B 站的观看记录</b><p>电脑客户端和家庭服务器才有</p></div>'
      : `<div class="empty sm"><b>登录 B 站后，这里是你的观看记录</b><a class="btn pri sm" href="#/settings/bili">去登录</a></div>`)
      + (libs.length ? histList(libs, "") : "");
    restoreFocus(k);
    return;
  }
  let items = hist.items, note = hist.message;
  if (hist.kind === "yt") {
    items = histYtState.items;
    note = histYtState.message;
    if (!histYtState.at && !histYtState.busy) {
      loadYtHist(false, false);
    }
  } else if (hist.kind !== "all") items = items.filter((x) => (x.hist && x.hist.type) === hist.kind);
  else items = histMerge(items, libs, !!hist.more);
  const k = focusKey();
  if (!items.length) {
    const waiting = hist.kind === "yt" ? histYtState.busy || histYtState.state === "loading" || !histYtState.at
      : hist.busy || hist.state === "loading" || !hist.at;
    box.innerHTML = `<p class="hint">${esc(waiting ? "正在加载…" : note || (hist.more ? "这一页里没有，点「加载更多」" : "还没有观看记录"))}</p>`;
    restoreFocus(k);
    return;
  }
  box.innerHTML = histList(items, note);
  restoreFocus(k);
}
$("histChips").addEventListener("click", (event) => {
  const b = event.target.closest("[data-hk]");
  if (!b || b.dataset.hk === hist.kind) return;
  hist.kind = b.dataset.hk;
  renderHist();
  if (hist.kind === "yt") loadYtHist(false, false);
  else if (hist.kind === "lib" || hist.kind === "all") loadLibHist(false);
});
$("histBox").addEventListener("click", (event) => {
  const t = event.target.closest("[data-lhdel], [data-lhclear], [data-lhretry]");
  if (!t) return;
  if (t.dataset.lhretry !== undefined) { libHist.failed = false; renderHist(); loadLibHist(true); return; }
  if (t.dataset.lhdel) { libHistRemove({ id: t.dataset.lhdel }, t); return; }
  // 两步：先变成「确定清空？」，4 秒内再点一下才清（有的窗口里没有 confirm()）。
  if (t.dataset.sure !== "1") {
    t.dataset.sure = "1";
    t.textContent = "确定清空？再点一下";
    setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "清空片库历史"; } }, 4000);
    return;
  }
  libHistRemove({ all: true }, t);
});
$("histMore").onclick = () => { if (hist.kind === "yt") loadYtHist(true, false); else loadHist(true); };
if ($("histFresh")) $("histFresh").onclick = () => {
  if (hist.kind === "yt") { histYtState.polls = 0; loadYtHist(false, true); }
  else if (hist.kind === "lib") loadLibHist(true);
  else loadHist(false, true);
};
$("histSync").onclick = (event) => setFeedSetting("writeback", event.currentTarget);

// ---- 片库 → 我的片库（GET api/library，library.py）：网盘（OpenList 的 WebDAV）和电脑上的文件夹 ----
// 上面一排是来源（管理员能扫描、删除、添加），下面是海报墙：电影、剧集（点进去是各集）、其他视频，搜索框按片名筛。
// 和别的节目一样「播放到」：这台电脑上浏览器能直接放的直接放，别的中转封装或转码（library.py 的 plan）；小电视上
// 中转缩好画面推过去（library.py 的 play_tv）。只有里面没有画面也没有声音的标「放不了」。家里人都能看，访客没有这一页。
const lib = { data: null, busy: false, at: 0, q: "", show: "", item: "", season: 0, kind: "webdav", form: false, timer: 0, failed: false,
              match: null, more: false, tmdbForm: false, sort: "added", genre: "", country: "", going: false,
              ver: "", asg: null, vsel: {}, vadj: null,
              view: "all", manage: false, cat: "",
              browse: { source: "", dir: "", sort: "recent", data: null, busy: false, error: "" },
              recent: { items: null, busy: false, error: "", at: 0 },
              dirPick: null,
              batch: { on: false, ids: new Set(), show: "", season: "1", startEp: "1", busy: false },
              detailsCache: new Map(), detailsOpen: {},
              dup: { data: null, busy: false, error: "" },
              artPending: null };
async function loadLibDirs(sid, relDir) {
  const dp = lib.dirPick || { sid, name: "", dir: "", breadcrumbs: [], dirs: [], selected: new Set(), busy: false, saving: false, error: "" };
  dp.sid = sid;
  dp.dir = relDir || "";
  dp.busy = true;
  dp.error = "";
  lib.dirPick = dp;
  renderLib();
  try {
    const ans = await call("GET", "api/admin/library/dirs?" + new URLSearchParams({ id: sid, dir: dp.dir }));
    if (lib.dirPick !== dp) return;
    if (!ans || !ans.ok) { dp.error = (ans && ans.error) || "读取目录失败"; }
    else {
      dp.name = ans.source_name || dp.name;
      dp.dir = ans.dir || "";
      dp.breadcrumbs = ans.breadcrumbs || [];
      dp.dirs = ans.dirs || [];
      if (!dp._init) { dp.selected = new Set(ans.paths || []); dp._init = true; }
    }
  } catch (error) {
    if (lib.dirPick !== dp) return;
    dp.error = error instanceof SignedOut ? "登录已失效" : "网络不通";
  }
  dp.busy = false;
  renderLib();
}
function libDirCovered(path, selected) {
  for (const r of selected) { if (r !== path && path.startsWith(r + "/")) return true; }
  return false;
}
function libDirPickerHTML() {
  const dp = lib.dirPick;
  if (!dp || !dp.sid) return "";
  const sel = [...dp.selected].sort();
  const tags = sel.length
    ? sel.map((p) => `<span class="ldirtag"><span>${esc(p)}</span><button type="button" data-ldpuncheck="${esc(p)}" aria-label="移除 ${esc(p)}">×</button></span>`).join("")
      + `<button type="button" class="ghost sm" data-ldpclear="1">清空（全盘同步）</button>`
    : '<span class="hint">当前未限制目录（同步整个来源）</span>';
  const crumbs = [`<button type="button" data-ldpnav=""${!dp.dir ? ' aria-current="location"' : ""}>根目录</button>`]
    .concat((dp.breadcrumbs || []).map((c) => `<i>/</i><button type="button" data-ldpnav="${esc(c.path)}"${c.path === dp.dir ? ' aria-current="location"' : ""}>${esc(c.name)}</button>`));
  let body = "";
  if (dp.busy && !dp.dirs.length) body = '<p class="hint">正在读取目录…</p>';
  else if (dp.error) body = `<p class="hint bad">${esc(dp.error)}</p>`;
  else if (!dp.dirs.length) body = '<p class="hint">这个目录下面没有子文件夹。</p>';
  else {
    body = `<div class="ldirrows">${dp.dirs.map((d) => {
      const covered = libDirCovered(d.path, dp.selected);
      const checked = dp.selected.has(d.path) || covered;
      return `<div class="ldirrow"><label><input type="checkbox" data-ldpchk="${esc(d.path)}"${checked ? " checked" : ""}${covered ? " disabled" : ""}><span>${esc(d.name)}</span></label>${covered ? '<small class="cov">已随上级目录同步</small>' : ""}<button type="button" class="ghost sm" data-ldpnav="${esc(d.path)}">进入 ›</button></div>`;
    }).join("")}</div>`;
  }
  return `<div class="ldirpick"><div class="ldirhead"><b>选择「${esc(dp.name || "来源")}」要同步的目录</b><small>勾选只收进私人片库的文件夹（网盘太大时很实用）</small></div>
    <div class="ldirtags">${tags}</div><div class="lcrumbs">${crumbs.join("")}</div>${body}
    <div class="inline"><button type="button" class="btn pri sm" data-ldpsave="1"${dp.saving ? " disabled" : ""}>${dp.saving ? "正在保存…" : "保存并立即扫描"}</button><button type="button" class="ghost sm" data-ldpx="1">取消</button></div></div>`;
}
async function loadLibBrowse(source, dir, sort) {
  const b = lib.browse;
  b.source = source || "";
  b.dir = b.source ? (dir || "") : "";
  b.sort = sort === "name" ? "name" : "recent";
  b.busy = true;
  b.error = "";
  renderLib();
  try {
    const qsParams = new URLSearchParams({ source: b.source, dir: b.dir, sort: b.sort });
    const ans = await call("GET", "api/library/browse?" + qsParams);
    if (!ans || !ans.ok) b.error = (ans && ans.error) || "打不开这个目录";
    else b.data = ans;
  } catch (error) {
    if (error instanceof SignedOut) { lib.failed = true; }
    else b.error = "网络不通";
  }
  b.busy = false;
  renderLib();
}
async function loadLibRecent(force) {
  const r = lib.recent;
  if (r.busy || (!force && r.items && Date.now() - r.at < 8000)) return;
  r.busy = true;
  r.error = "";
  renderLib();
  try {
    const ans = await call("GET", "api/library/recent?limit=50");
    if (!ans || !ans.ok) r.error = (ans && ans.error) || "取不到最近加入的列表";
    else { r.items = ans.items || []; r.at = Date.now(); }
  } catch (error) {
    if (error instanceof SignedOut) { lib.failed = true; }
    else r.error = "网络不通";
  }
  r.busy = false;
  renderLib();
}
async function loadLib(force, poll) {
  if (lib.busy || (!force && lib.data && Date.now() - lib.at < 30000)) return;
  lib.busy = true;
  let answer;
  // 打开这一页时（不是轮询）带 open=1：上次扫描过了十分钟的来源顺手再扫一遍（library.py 的 freshen）。
  try { answer = await call("GET", poll ? "api/library" : "api/library?open=1"); }
  catch (error) {
    lib.busy = false;
    if (error instanceof SignedOut) { lib.failed = true; renderLib(); } else toast("网络不通", true);
    return;
  }
  lib.busy = false;
  lib.at = Date.now();
  lib.failed = false;
  lib.going = false;
  const wasScanning = !!(lib.data && lib.data.scan && (lib.data.scan.running || lib.data.scan.queued));
  if (answer.ok) lib.data = answer;
  const nowScanning = !!(answer.ok && answer.scan && (answer.scan.running || answer.scan.queued));
  if (wasScanning && !nowScanning) loadHome(true);
  // 正在填「添加来源」或正在输入搜索词时不重画整个容器（保留输入法候选状态）。
  const form = qs("#libAdd"), panel = qs("#libBox .ldrive"), box = qs("#libMatch"), key = qs("#libTmdb"), dp = qs("#libBox .ldirpick"), qEl = qs("#libQ");
  const typingQ = !!(qEl && document.activeElement === qEl);
  if (typingQ && $("libResults")) {
    const c = $("libCount");
    if (c && lib.data) c.textContent = lib.data.total + " 个视频";
    renderLibResults();
  } else if (!(poll && [form, panel, box, key, dp].some((f) => f && f.contains(document.activeElement)))) renderLib();
  if (route === "movies") renderMovies();
  if (route === "series" && !detailRoute()) renderSeriesGrid();
  if (route === "anime") renderAnime();
  if (route === "home" && homeData) renderHome();
  // 正在扫描：过几秒再问一次，扫完了墙上就有了。
  clearTimeout(lib.timer);
  const keepPoll = (route === "lib" && (libTab === "local" || libTab === "pansou")) || route === "movies" || route === "series" || route === "anime";
  if (nowScanning) lib.timer = setTimeout(() => { if (keepPoll) loadLib(true, true); }, 3000);
  // 后台还在查豆瓣（pending）：隔一会儿再问，查到的海报和片名就换上了。
  else if (answer.ok && answer.pending) lib.timer = setTimeout(() => { if (route === "lib" && libTab === "local") loadLib(true, true); }, 20000);
}
const libKind = (k) => k === "webdav" ? "网盘" : "本机文件夹";
// 边看边缓存：能选的上限（GB，0 是关）、用了多少、一集下好了多少（c.cached，0..1；没下过的没有）。
const LIB_FULL = [0, 5, 10, 30];
const libGB = (n) => n < 1073741824 ? Math.round(n / 1048576) + " MB" : (n / 1073741824).toFixed(1) + " GB";
const libCached = (c) => !c.cached ? "" : c.cached >= 1 ? "已缓存" : "已缓存 " + Math.floor(c.cached * 100) + "%";
// ---- 片库筛选的几个纯函数（tests/console_libfilter_test.mjs 截出这一段单独测）----
// 我的片库按豆瓣评分 / 最近加入 / 片名排，按类型、地区筛：都用 GET api/library 里每张卡片已经有的 meta（libmeta.public），
// 没对上豆瓣的没有。「最近加入」就是中转给的顺序（新加的在前），不再排；评分一样、没有评分的照原来的顺序（没有的在后）。
// 有好几季的剧、剧本身没对上时，用第一个对上了的那一季的资料。
const LIB_SORTS = [["added", "最近加入"], ["rating", "豆瓣评分"], ["title", "片名"]];
function libMetaOf(x) {
  const ok = (m) => (m && m.state === "matched" ? m : null);
  return ok(x.meta) || (x.season_rows || []).map((r) => ok(r.meta)).find(Boolean) || null;
}
// 有哪些类型、地区（[[名字, 几部], …]，多的在前）：只数电影和剧。
function libFacets(lists) {
  const count = (key) => {
    const n = new Map();
    for (const x of lists.flat()) {
      const m = libMetaOf(x);
      for (const v of new Set((m && m[key]) || [])) n.set(v, (n.get(v) || 0) + 1);
    }
    return [...n].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  };
  return { genres: count("genres"), countries: count("countries") };
}
function libFilter(list, f) {
  if (!f.genre && !f.country) return list;
  return list.filter((x) => {
    const m = libMetaOf(x);
    return !!m && (!f.genre || (m.genres || []).includes(f.genre)) && (!f.country || (m.countries || []).includes(f.country));
  });
}
const LIB_TITLE_ORDER = typeof Intl !== "undefined" && Intl.Collator ? new Intl.Collator("zh-Hans-CN", { numeric: true, sensitivity: "base" }) : null;
function libSort(list, how) {
  if (how !== "rating" && how !== "title") return list;
  const rate = (x) => { const m = libMetaOf(x); return (m && m.rating) || 0; };
  const at = new Map(list.map((x, i) => [x, i]));
  const plain = (a, b) => ((a.title || "") < (b.title || "") ? -1 : (a.title || "") > (b.title || "") ? 1 : 0);
  const title = (a, b) => (LIB_TITLE_ORDER ? LIB_TITLE_ORDER.compare(a.title || "", b.title || "") : plain(a, b));
  return list.slice().sort(how === "rating" ? (a, b) => rate(b) - rate(a) || at.get(a) - at.get(b) : (a, b) => title(a, b) || at.get(a) - at.get(b));
}
function libNormSearch(s) {
  return String(s || "").toLowerCase().replace(/[\s\-_·—–.,:;'"`~!@#$%^&*()+=[\]{}|\\/<>?，。、；：！？（）【】《》「」『』]+/g, "");
}
function libQueryHit(text, q) {
  const raw = String(q || "").trim().toLowerCase();
  if (!raw) return true;
  const src = String(text || "").toLowerCase();
  if (src.includes(raw)) return true;
  const nq = libNormSearch(raw);
  return !!nq && libNormSearch(src).includes(nq);
}
// ---- 片库筛选的纯函数到此 ----
// ---- 片库归集的几个纯函数（tests/console_libassign_test.mjs 截出这一段单独测）----
// 剧的集数分两种说法：「已收录 N 集」是片库里有的不同的集（同一集的几个版本只算一集，library.py 的 logical_count），
// 「全 M 集」是豆瓣 / TMDB 资料上这部剧一共几集；两个数从不混着用。
function libHave(n) { return "已收录 " + (n || 0) + " 集"; }
function libTotal(m) { return m && m.type === "tv" && m.episodes ? "全 " + m.episodes + " 集" : ""; }
// 画面的大小（探测过才有）：2160 → 4K。
function libRes(h) { return !h ? "" : h >= 2000 ? "4K" : h >= 1400 ? "2K" : h >= 1000 ? "1080p" : h >= 700 ? "720p" : h + "p"; }
function libSize(n) { return !n ? "" : n < 1073741824 ? Math.round(n / 1048576) + " MB" : (n / 1073741824).toFixed(1) + " GB"; }
// 文件夹的最后一段（「蒸蒸日上/4K」→「4K」）；在来源的根上是「根目录」。
function libFolderName(path) { return String(path || "").split("/").filter(Boolean).pop() || "根目录"; }
// 同一集的一个版本怎么写：文件夹、画面、大小、格式、来源（分得清是哪个文件就行）。
function libVersionLabel(v) {
  return [libFolderName(v.folder), libRes(v.height), libSize(v.size), (v.ext || "").toUpperCase(), v.source].filter(Boolean).join(" · ");
}
// 从文件名猜第几集（归集面板里先填的，管理员可以改）：「缩写-01」、第 3 集、EP03 / E03、S01E03、再不行是最后一个一到三位数
// （画质、年份不算）。猜不出 0。
function asgGuess(file) {
  const stem = String(file || "").replace(/\.[A-Za-z0-9]{2,4}$/, "");
  let m = stem.match(/^[A-Za-z]{2,12}[ ._-]?(\d{1,3})(?![0-9])/) || stem.match(/[Ss]\d{1,2}[ ._-]?[Ee](\d{1,4})(?!\d)/)
    || stem.match(/第\s*(\d{1,4})\s*[集话話期]/) || stem.match(/(?:^|[^A-Za-z0-9])(?:EP|Ep|ep|E|e)[ ._-]?(\d{1,3})(?!\d)/);
  if (m) return Number(m[1]);
  const rest = stem.replace(/(?:19|20)\d{2}|\d{3,4}[pPiI]|[248][kK]|[xXhH]\.?26[45]|\d+bit/g, " ");
  const all = rest.match(/(?<!\d)\d{1,3}(?!\d)/g);
  return all ? Number(all[all.length - 1]) : 0;
}
// 「其他视频」里按缩写分的待确认组（同一个文件夹、同一个缩写的两个以上）：[{key, label, ids}]，多的在前。只是线索：
// 管理员点一下全选这一组，再自己看、去掉不是的。
function asgGroups(videos) {
  const groups = new Map();
  for (const v of videos) {
    const m = String(v.file || "").match(/^([A-Za-z]{2,12})[ ._-]?\d{1,3}(?![0-9])/);
    if (!m) continue;
    const key = (v.folder || "") + "\u0000" + m[1].toLowerCase();
    if (!groups.has(key)) groups.set(key, { key, label: m[1].toUpperCase(), ids: [] });
    groups.get(key).ids.push(v.id);
  }
  return [...groups.values()].filter((g) => g.ids.length >= 2).sort((a, b) => b.ids.length - a.ids.length || a.label.localeCompare(b.label));
}
// 归集前的检查：rows 是选中的 [{id, episode}]，have 是那部剧（同一季）已经有的集号（不含这次选中的）。
// bad：集号不对的（挡着不让提交）；twice：这次选了不止一个文件的集号（会成同一集的几个版本）；clash：剧里已经有的集号
// （也成另一个版本）；missing：1 到最大集号之间缺的。
function asgCheck(rows, have) {
  const seen = new Map(), bad = [];
  for (const r of rows) {
    if (!Number.isInteger(r.episode) || r.episode < 1 || r.episode > 9999) { bad.push(r.id); continue; }
    seen.set(r.episode, (seen.get(r.episode) || 0) + 1);
  }
  const owned = new Set(have || []);
  const twice = [...seen].filter(([, n]) => n > 1).map(([e]) => e).sort((a, b) => a - b);
  const clash = [...seen.keys()].filter((e) => owned.has(e)).sort((a, b) => a - b);
  const all = new Set([...seen.keys(), ...owned]);
  const top = all.size ? Math.max(...all) : 0, missing = [];
  for (let e = 1; e <= top && missing.length < 50; e++) if (!all.has(e)) missing.push(e);
  return { bad, twice, clash, missing };
}
// 一串集号写短一点：[1,2,3,5,7,8] → 「1–3、5、7–8」。
function asgRange(list) {
  const out = [];
  for (let i = 0; i < list.length; i++) {
    let j = i;
    while (j + 1 < list.length && list[j + 1] === list[j] + 1) j++;
    out.push(j > i ? list[i] + "–" + list[j] : String(list[i]));
    i = j;
  }
  return out.join("、");
}
// ---- 片库归集的纯函数到此 ----
// ---- 剧集版本的纯函数（tests/console_libver_test.mjs 截出这一段单独测）----
// 剧的版本（library.py → libversions.summarize）：{key, label, detail, manual, count, files, seasons, conflicts, unknown, ids}。
// 详情页先选版本、再看这个版本的各集：版本里认出集号的同一季同一集只出一行（有好几个文件时那一行「N 个候选 · 待确认」，
// 展开能挑），认不出集号的另列「集号未知」，不算集数。
const libSeasonOf = (c) => (c.season == null ? 1 : c.season);
// 这一季（season 为 null 时不分季）里有集的版本。
function libVersIn(versions, cards, season) {
  return (versions || []).map((v) => {
    const mine = v.ids.map((id) => cards.get(id)).filter((c) => c && (season == null || libSeasonOf(c) === season || (c.episode == null && c.season == null)));
    return Object.assign({}, v, { cards: mine, count: new Set(mine.filter((c) => c.episode != null).map((c) => libSeasonOf(c) + ":" + c.episode)).size });
  }).filter((v) => v.cards.length);
}
// 现在显示哪个版本：这次点过的（pick）> 记住的（saved，这台电脑上次在这部剧选的）> 最近看的那一集的版本（now）> 第一个
// （集多的在前）。记住的那个不在了（文件夹改了名、删了）：不悄悄换一个，gone 为 true、cur 为 null，让人重新选。
function libVerChoose(vers, pick, saved, now) {
  const has = (k) => k && vers.find((v) => v.key === k);
  if (has(pick)) return { cur: has(pick), gone: false };
  if (saved && !pick) return has(saved) ? { cur: has(saved), gone: false } : { cur: null, gone: true };
  return { cur: has(now) || vers[0] || null, gone: false };
}
// 一个版本的各集：[{card（默认放的那个）, all（这一集的全部文件）}]，按季、集号；unknown 是认不出集号的。
function libVerRows(v) {
  const rows = [], at = new Map(), unknown = [];
  for (const c of v.cards) {
    if (c.episode == null) { unknown.push(c); continue; }
    const k = libSeasonOf(c) + ":" + c.episode;
    if (!at.has(k)) { at.set(k, rows.length); rows.push({ card: c, all: [] }); }
    rows[at.get(k)].all.push(c);
  }
  return { rows, unknown };
}
// ---- 剧集版本的纯函数到此 ----
// 电影、其他视频的卡片：点开是资料页（libInfoHTML），在那里放；豆瓣的评分跟在年份后面。
function libCard(c, wide) {
  const no = !c.playable ? '<span class="badge">放不了</span>'
    : (isAdmin() && !c.art && c.meta && c.meta.state === "miss" && c.key
      ? `<span class="badge warn badge-act" role="button" tabindex="0" data-libmatch="${esc(c.key)}" aria-label="手动匹配海报" title="点击手动匹配海报">未匹配</span>`
      : "");
  const m = c.meta && c.meta.state === "matched" ? c.meta : null;
  const sub = [c.year, m && m.rating ? "★ " + m.rating : "", wide ? c.source : "", libCached(c)].filter(Boolean).join(" · ") || (c.ext || "").toUpperCase();
  return `<button class="card${wide ? "" : " p"}${c.playable ? "" : " dead"}" data-libitem="${esc(c.id)}" data-k="lc-${esc(c.id)}" aria-label="${esc(c.title)}${c.playable ? "" : "（放不了）"}，详情" title="${esc(c.plot || c.title)}"><span class="art">${art(c.title, wide ? "w" : "p", wide ? {} : { title: c.title, kick: "片库" })}${imgTag(c.art)}${no}</span>
    <span class="t">${esc(c.title)}</span><span class="s">${esc(sub)}</span></button>`;
}
function libShowCard(s) {
  const m = s.meta && s.meta.state === "matched" ? s.meta : null;
  const sub = [s.year, m && m.rating ? "★ " + m.rating : "", (s.seasons > 1 ? s.seasons + " 季 · " : "") + libHave(s.count)].filter(Boolean).join(" · ");
  const wait = s.pending ? '<span class="badge">待识别</span>'
    : (isAdmin() && !s.art && s.meta && s.meta.state === "miss" && s.key
      ? `<span class="badge warn badge-act" role="button" tabindex="0" data-libmatch="${esc(s.key)}" aria-label="手动匹配海报" title="点击手动匹配海报">未匹配</span>`
      : "");
  return `<button class="card p${s.playable ? "" : " dead"}" data-libshow="${esc(s.id)}" data-k="ls-${esc(s.id)}" aria-label="${esc(s.title)}，${libHave(s.count)}${s.pending ? "，待识别" : ""}，选集"><span class="art">${art(s.title, "p", { title: s.title, kick: "剧集" })}${imgTag(s.art)}${wait}</span>
    <span class="t">${esc(s.title)}</span><span class="s">${esc(sub)}</span></button>`;
}
// ---- 片库的资料页（剧的选集页上面、电影点开）：海报、片名和原名、年份、评分、类型、导演、主演、简介（长的折起来）。
// 资料来自豆瓣（library.py、libmeta.py，后台慢慢查；本地 .nfo 和海报优先），管理员填了 TMDB 的密钥时豆瓣没对上的
// 再查 TMDB（备用）；事实那一行标着资料来自哪儿。管理员能「匹配豆瓣 / 改匹配」：小框里按片名搜豆瓣和 TMDB
// （GET api/admin/library/douban），每个候选标着来源，选一个存下；「不匹配」不用网上的资料。
const libD = () => lib.data || {};
const libTmdb = () => !!(libD().tmdb && libD().tmdb.set);
const libSrc = (m) => m && m.src === "tmdb" ? "TMDB" : "豆瓣";
// 好几季的剧现在显示哪一季：点过的；没点过时是这个人最近在看的那一季（now_season），都没有时第一季。
function libSeason(show) {
  const rows = show.season_rows;
  return rows.find((r) => r.n === lib.season) || rows.find((r) => r.n === show.now_season) || rows[0];
}
// 手动匹配一季时搜索框里先填的：「剧名 第 3 季」。
function libSeasonGuess(show, n) { return (show.guess || show.title) + " 第" + n + "季"; }
// 打开片库的详情页：先让中转把「播放」会放的那一段下到本机（librarypre.py），点下去少等。不等回答。
function libPreread(body) { call("POST", "api/library/preread", body).catch(() => {}); }
function maybePrereadNext(pos, dur) {
  if (!watching || watching.mode !== "direct" || !watching.parts || watching.parts.kind !== "library") return;
  const next = nextPart();
  const nextId = next && next.body && next.body.library ? next.body.library : "";
  if (!shouldPrereadNext(pos, dur, watching.prereadNext || "", nextId)) return;
  watching.prereadNext = nextId;
  libPreread({ id: nextId });
}
// 片库的一集出画面了：报给中转记一行日志（等了多久、网盘多快、片子码率、按没按「先放」），起播慢时查得出是哪一步。
// ---- 播放诊断：偶尔「跳一下」查得出是哪种（rootv：画面跳帧）----
// 片库的片子放着时记三种：播放器自己跳过缓冲里的空档（gap：空档多大、缓冲到哪儿）、位置突然比走过的时间多出去
// 半秒以上（jump：浏览器自己越过了接缝）、10 秒里丢了 DIAG.DROPPED 帧以上（dropped：解码跟不上）、卡住等数据
// （stall）。攒着，至多每 DIAG.FLUSH_MS 报一次给中转记日志（POST api/library/playdiag）。
const DIAG = { TICK_MS: 1000, FLUSH_MS: 30000, MAX: 20, JUMP_S: 0.5, DROPPED: 5, DROP_WINDOW_MS: 10000, STALL_S: 0.5 };
const playDiag = { id: "", events: [], timer: 0, sent: 0, lastT: 0, lastWall: 0, moved: 0, frames: null, stallAt: 0 };
// ---- 播放诊断的纯函数（tests/console_diag_test.mjs 截出这一段单独测）----
// 一秒前在 t0、现在在 t1，墙钟过了 wall 秒、速度 rate：多走出去的秒数（不是跳就 0）。
function diagJump(t0, t1, wall, rate) {
  const extra = (t1 - t0) - wall * (rate || 1);
  return extra > DIAG.JUMP_S ? Math.round(extra * 100) / 100 : 0;
}
// 一段时间里丢的帧：(这次的 dropped, total) 减上次的；丢得多（>= DROPPED）时给 {n, of}，不然 null。
function diagDropped(before, now) {
  if (!before || !now) return null;
  const n = now.dropped - before.dropped, of = now.total - before.total;
  return n >= DIAG.DROPPED && of >= 0 ? { n, of } : null;
}
// ---- 播放诊断的纯函数到此 ----
// 缓冲的几截（换成片子里的秒，至多 4 截）：「10:01–12:34 12:35–13:10」那样记进日志。
function diagRanges(b, player) {
  const shift = player && player.origin != null && watching ? (watching.start || 0) - player.origin : 0;
  const out = [];
  for (let i = 0; i < b.length && out.length < 4; i++) out.push([Math.round((b.start(i) + shift) * 10) / 10, Math.round((b.end(i) + shift) * 10) / 10]);
  return out;
}
function diagStart(id) {
  diagFlush();
  playDiag.id = id; playDiag.events = []; playDiag.frames = null; playDiag.lastWall = 0; playDiag.stallAt = 0;
  clearInterval(playDiag.timer);
  if (id) playDiag.timer = setInterval(diagTick, DIAG.TICK_MS);
}
function diagNote(kind, data) {
  if (!playDiag.id || playDiag.events.length >= DIAG.MAX) return;
  playDiag.events.push(Object.assign({ kind, at: Math.round(pcPos() * 10) / 10 }, data || {}));
}
function diagTick() {
  const v = $("watchVideo");
  if (!watching || !playDiag.id || !v) { diagStart(""); return; }
  const now = performance.now();
  if (!v.paused && !v.seeking && playDiag.lastWall && now - playDiag.moved > 1500) {
    const extra = diagJump(playDiag.lastT, v.currentTime, (now - playDiag.lastWall) / 1000, v.playbackRate);
    if (extra) diagNote("jump", { extra });
  }
  playDiag.lastT = v.currentTime; playDiag.lastWall = now;
  const q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : null;
  if (q) {
    const cur = { dropped: q.droppedVideoFrames, total: q.totalVideoFrames, at: now };
    if (!playDiag.frames) playDiag.frames = cur;
    else if (now - playDiag.frames.at >= DIAG.DROP_WINDOW_MS) {
      const lost = diagDropped(playDiag.frames, cur);
      if (lost && !v.paused) diagNote("dropped", lost);
      playDiag.frames = cur;
    }
  }
  if (playDiag.events.length && now - playDiag.sent >= DIAG.FLUSH_MS) diagFlush();
}
function diagFlush() {
  if (!playDiag.id || !playDiag.events.length) return;
  const events = playDiag.events.splice(0, DIAG.MAX);
  playDiag.sent = performance.now();
  call("POST", "api/library/playdiag", { id: playDiag.id, events }).catch(() => {});
}
// 卡住等数据（不是为攒缓冲停着、不是用户暂停）：从 waiting 到 playing 多久。
$("watchVideo").addEventListener("waiting", () => { if (playDiag.id) playDiag.stallAt = performance.now(); });
$("watchVideo").addEventListener("playing", () => {
  const p = watching && watching.player;
  if (playDiag.id && playDiag.stallAt && p && p.started && !p.hold) {
    const secs = (performance.now() - playDiag.stallAt) / 1000;
    if (secs >= DIAG.STALL_S) diagNote("stall", { secs: Math.round(secs * 10) / 10 });
  }
  playDiag.stallAt = 0;
});
$("watchVideo").addEventListener("seeking", () => { playDiag.moved = performance.now(); playDiag.stallAt = 0; });
function libStarted(id, player, ms) {
  const speed = player ? vodSpeed(player.feed) : 0;
  // 点下去以后的第一次起播从点的那一下算；之后的重起（跳转、重连）从那一路起的时候算（ms）。
  const wait = openedAt ? Math.round(performance.now() - openedAt) : ms;
  openedAt = 0;
  call("POST", "api/library/started", { id, wait_ms: wait, speed: isFinite(speed) ? speed : 0, rate: player ? player.rate() : 0,
                                         rushed: !!(player && player.rushed) }).catch(() => {});
}
function libInfoHTML(o, playHTML) {
  const m = o.meta && o.meta.state === "matched" ? o.meta : null, admin = isAdmin(), online = !!libD().online;
  const src = libSrc(m), web = libTmdb() ? "网上" : "豆瓣";
  const facts = m ? [o.year || m.year, m.rating ? `<b class="lrate">${src} ${esc(m.rating)}</b>` : "", (m.genres || []).join(" / "),
    o.have || "", libTotal(m) ? libTotal(m) + "（资料）" : "", (m.countries || []).slice(0, 2).join(" / "),
    `<span class="lfrom" title="片名、海报和简介来自${src}">资料：${src}</span>`].filter(Boolean)
    : [o.year, o.have || o.sub].filter(Boolean);
  const people = (label, list) => list && list.length ? `<p class="lppl"><span>${label}</span>${esc(list.join(" / "))}</p>` : "";
  let state = "";
  if (!m && admin) state = o.meta && o.meta.state === "none" ? "设成了不用" + web + "的资料" : !online ? "在线资料关着"
    : o.meta ? (libTmdb() ? "豆瓣和 TMDB 上都没找到有把握的条目，可以手动匹配" : "豆瓣上没找到有把握的条目，可以手动匹配")
    : o.kind === "video" ? "其他视频不自动往" + web + "查（名字不往外发），需要时手动匹配" : "还没查" + web + "的资料（后台慢慢查）";
  else if (m && m.partial) state = src + "的详细资料还没取全，过一会儿再补";
  // 只有「缩写-集号」的一组视频（library.py 的 _prefix_episodes）：剧名是猜的缩写，不往外查，等管理员指定。
  if (o.pending) state = "待识别：「" + o.title + "」是按文件名里的缩写猜的一组剧集，没有往" + web + "查。"
    + (admin ? "点「指定作品」写上剧名、核对集号，归到正确的剧下。" : "请管理员指定是哪部剧。");
  const acts = o.pending ? "" : admin && online ? (m
    ? `<button class="ghost sm" data-libmatch="${esc(o.key)}">改匹配</button><button class="ghost sm" data-librefresh="${esc(o.key)}">重新取资料</button><button class="ghost sm red" data-libunmatch="${esc(o.key)}">不匹配</button>`
    : `<button class="btn sm" data-libmatch="${esc(o.key)}">${libTmdb() ? "手动匹配" : "匹配豆瓣"}</button><button class="ghost sm" data-librefresh="${esc(o.key)}">自动找一次</button>${!libTmdb() ? `<button class="ghost sm" type="button" data-libtmdb="${lib.tmdbForm ? "0" : "1"}">配置 TMDB</button>` : ""}`) : "";
  const artBtns = admin && o.key && !o.pending
    ? `<button class="ghost sm" type="button" data-libart-up="${esc(o.key)}" data-libart-slot="poster">上传海报</button><button class="ghost sm" type="button" data-libart-up="${esc(o.key)}" data-libart-slot="backdrop">上传背景</button>${(o.custom_poster || o.custom_backdrop) ? `<button class="ghost sm red" type="button" data-libart-del="${esc(o.key)}" data-libart-slot="all">恢复默认图</button>` : ""}`
    : "";
  const plBtn = o.id && !o.pending && (!o.episodes || !o.episodes.length)
    ? `<button class="ghost sm" type="button" data-libpl="${esc(o.id)}">${ic("list", 14)}+ 片单</button>`
    : "";
  const plot = m && m.plot ? m.plot : o.plot || "";
  const matchBox = lib.match && lib.match.key === o.key ? libMatchHTML() : "";
  const tmdbBox = admin && online && lib.tmdbForm ? `<div class="lformbox">${libTmdbHTML()}</div>` : "";
  const techBox = o.techHTML || "";
  const box = matchBox + tmdbBox;
  return infoHTML({ title: o.title, art: o.art, backdrop: o.backdrop || "", orig: m && m.original && m.original !== o.title ? m.original : "",
                    facts: facts.map((f) => /^<(b|span) /.test(String(f)) ? f : esc(f)),
                    people: m ? people("导演", m.directors) + people("主演", (m.actors || []).slice(0, 5)) : "",
                    plot, more: lib.more, moreKey: "libmore", state, acts: (playHTML || "") + plBtn + acts + artBtns, extra: techBox, box });
}
// 资料页的头，片库、剧集、UP 主三处共用一个样子：左边海报（UP 主是圆头像），右边标题、原名、一行事实（已经转义好的
// HTML）、人、简介（三行以上折起来，moreKey 是「展开」按钮的 data-…）、看到哪儿的进度线、提示、按钮。
function infoHTML(o) {
  const pr = o.progress, bg = o.backdrop ? `<div class="linfo-bg" style="background-image:url('${esc(o.backdrop)}')" aria-hidden="true"></div>` : "";
  return `<div class="linfo${o.round ? " round" : ""}${o.backdrop ? " has-backdrop" : ""}">${bg}<span class="lpost">${o.round ? avatarSVG(o.title, 200) : art(o.title, "p", { title: o.title })}${imgTag(o.art)}</span>
    <div class="linx"><h2>${esc(o.title)}</h2>${o.orig ? `<p class="lorig">${esc(o.orig)}</p>` : ""}
    ${o.facts && o.facts.length ? `<p class="lfacts">${o.facts.join('<i aria-hidden="true">·</i>')}</p>` : ""}
    ${o.people || ""}
    ${o.plot ? `<p class="lplot${o.more ? " open" : ""}">${esc(o.plot)}</p>${o.plot.length > 24 ? `<button class="lmore" data-${o.moreKey}="1" aria-expanded="${!!o.more}">${o.more ? "收起" : "展开"}</button>` : ""}` : ""}
    ${pr ? `<div class="dprog"><span class="dbar" aria-hidden="true"><i style="width:${(Math.min(1, Math.max(0, pr.pct)) * 100).toFixed(1)}%"></i></span><small>${esc(pr.text)}</small></div>` : ""}
    ${o.state ? `<p class="hint lstate">${esc(o.state)}</p>` : ""}
    ${o.acts ? `<div class="inline lacts">${o.acts}</div>` : ""}${o.extra || ""}${o.box || ""}</div></div>`;
}
function libMatchHTML() {
  const M = lib.match, both = libTmdb();
  // 每个候选前面标着来源（豆瓣 / TMDB）：两边搜出来的同一部片子长得一样，要看得出选的是哪边的。
  const rows = (M.list || []).map((c) => {
    const src = c.src === "tmdb" ? "TMDB" : "豆瓣";
    return `<button class="lcand" type="button" data-libpick="${esc(c.id)}" aria-label="${esc(src + "：" + c.title + (c.year ? "（" + c.year + "）" : ""))}"${M.busy ? " disabled" : ""}><span class="lthumb">${art(c.title, "p")}${imgTag(c.thumb)}</span>
    <span class="lctx"><b>${esc(c.title)}</b><small><em class="lsrctag${c.src === "tmdb" ? " t" : ""}">${src}</em>${esc([c.year, c.type === "tv" ? "电视剧" + (c.episodes ? " · " + c.episodes + " 集" : "") : "电影", c.sub_title].filter(Boolean).join(" · "))}</small></span></button>`;
  }).join("");
  const notes = (M.notes || []).map((n) => `<p class="hint">${esc(n)}</p>`).join("");
  return `<form class="lmatch" id="libMatch" autocomplete="off"><div class="inline"><input type="search" name="q" value="${esc(M.q)}" placeholder="${both ? "片名（豆瓣和 TMDB 一起搜）" : "豆瓣上的片名"}" aria-label="${both ? "在豆瓣和 TMDB 上搜片名" : "在豆瓣上搜片名"}"><button class="btn pri sm" type="submit"${M.busy ? " disabled" : ""}>${M.busy ? "正在查…" : "搜索"}</button><button class="ghost sm" type="button" data-libmatchx="1">取消</button></div>
    ${M.error ? `<p class="hint bad">${esc(M.error)}</p>` : M.list && !M.list.length ? `<p class="hint">${both ? "豆瓣和 TMDB 上都" : "豆瓣上"}没搜到，换个写法试试（中文名、英文名、去掉季数）${!both ? ` <button class="ghost sm" type="button" data-libtmdb="1">配置 TMDB 备用资料</button>` : ""}</p>` : ""}${notes}
    ${rows ? `<div class="lcands">${rows}</div>` : ""}</form>`;
}
// 备用资料 TMDB 的密钥（管理员；POST api/admin/library/settings {tmdb_key}）：存在中转的 secrets/ 里，页面从不拿回来，
// 只知道填了没有（d.tmdb.set）和出没出错（d.tmdb.error）。
function libTmdbHTML() {
  const t = libD().tmdb || {};
  return `<form class="ltmdb" id="libTmdb" autocomplete="off"><b>备用资料：TMDB</b>
    <p class="hint">豆瓣没对上、拦着或连不上时，再到 TMDB（The Movie Database）查片名、海报、简介和演员；豆瓣永远先查。要一个免费的密钥：在 themoviedb.org 注册并登录 → 头像 → 设置 → API → 申请一个（个人用途）→ 复制「API 读访问令牌」（eyJ 开头的一长串）或「API 密钥」粘贴到这里。在国内连不上 TMDB 时，会走「设置 → YouTube」里填的代理。</p>
    ${t.set ? `<p class="hint">${t.error ? `<span class="bad">${esc(t.error)}</span>` : "已设置（密钥存在这台电脑上，页面看不到）"}</p>` : ""}
    <div class="inline"><input type="password" name="tmdb" placeholder="${t.set ? "换一个密钥" : "粘贴密钥"}" aria-label="TMDB 的密钥" autocomplete="off" spellcheck="false" maxlength="2000"><button class="btn pri sm" type="submit">保存</button>${t.set ? '<button class="ghost sm red" type="button" data-libtmdbclear="1">清掉</button>' : ""}<button class="ghost sm" type="button" data-libtmdb="0">取消</button></div></form>`;
}
async function libSearch(q) {
  const M = lib.match;
  if (!M || !q.trim()) return;
  M.q = q; M.busy = true; M.error = ""; renderLib();
  let answer;
  try { answer = await call("GET", "api/admin/library/douban?q=" + encodeURIComponent(q.trim())); }
  catch (error) { answer = { ok: false, error: error instanceof SignedOut ? "登录已失效" : "网络不通" }; }
  if (lib.match !== M) return;
  M.busy = false;
  if (answer.ok) { M.list = answer.candidates; M.notes = answer.notes || []; } else { M.list = null; M.notes = []; M.error = answer.error || "没查成"; }
  renderLib();
  const f = qs("#libMatch input"); if (f && !answer.ok) f.focus();
}
async function libMetaCall(path, body, btn) {
  const answer = await libAdmin(path, body, btn);
  if (answer && answer.ok) { lib.match = null; lib.at = 0; await loadLib(true); loadHome(true); }
  return answer;
}
// 剧的一集：封面是这一集自己的（c.art：视频旁边的图片，或中转没人在看时截的一帧，librarythumb.py），还没有时是画的图，
// 从不用剧的海报。管理员多一个「换封面」：重新截一张（POST api/admin/library/thumb，从下一个位置截）。
// 同一集有好几个文件（不同画质、不同文件夹、两个来源）：只出一行，点这一行放默认的版本（能放的、画面大的），
// 「N 个版本」展开每个版本一行（文件夹 · 画面 · 大小 · 格式 · 来源），各自能放；集数只算一集。
function libEpisode(c) {
  const vs = c.versions || [], open = vs.length > 1 && lib.ver === c.id, unsure = !!c.unsure;
  const id = reg({ id: "lib:" + c.id, title: c.show + " " + c.title, subtitle: c.show, art: { url: c.art, ratio: "wide" },
                   play: { kind: "library", id: c.id, playable: c.playable } });
  const se = c.season === 0 ? "特别篇" : c.season ? "第 " + c.season + " 季" : "";
  const facts = unsure ? [se, vs.length + " 个候选 · 待确认", c.file] : c.ver != null ? [se, c.episode == null ? "集号未知" : "", c.playable ? "" : "放不了", libCached(c)]
    : vs.length > 1 ? [se, vs.length + " 个版本", libVersionLabel(c)] : [se, c.playable ? "" : "放不了", c.source, libCached(c)];
  const row = `<button class="hrow${c.playable ? "" : " dead"}" data-play="${esc(id)}" data-k="le-${esc(c.id)}" aria-label="播放 ${esc(c.title)}${vs.length > 1 ? "（" + vs.length + " 个版本，默认 " + esc(libVersionLabel(c)) + "）" : ""}"><span class="art">${art(c.show || c.title, "w")}${imgTag(c.art)}</span>
    <span class="htx"><b>${esc(c.title)}</b><small>${esc(facts.filter(Boolean).join(" · "))}</small></span></button>`;
  const verBtn = vs.length > 1 ? `<button class="ghost sm" data-libver="${esc(c.id)}" data-k="lv-${esc(c.id)}" aria-expanded="${open}" title="${unsure ? "这个版本里这一集有 " + vs.length + " 个文件，分不清是哪个：看看是哪个文件再放" : "这一集有 " + vs.length + " 个文件，选一个放"}">${unsure ? "待确认（" + vs.length + "）" : vs.length + " 个版本"}</button>` : "";
  const thumb = isAdmin() ? `<button class="ghost sm" data-libthumb="${esc(c.id)}" data-k="lt-${esc(c.id)}" aria-label="${esc(c.title)}：重新截一张封面" title="从这一集里重新截一张封面（没人在看时截）">换封面</button>` : "";
  const list = open ? `<div class="lvers" role="group" aria-label="${esc(c.title)}的版本">${vs.map((v) => {
    const vid = reg({ id: "lib:" + v.id, title: v.show + " " + v.title, subtitle: v.show, art: { url: v.art, ratio: "wide" },
                      play: { kind: "library", id: v.id, playable: v.playable } });
    const tOpen = !!lib.detailsOpen[v.id];
    const tPanel = tOpen ? `<div class="ltech-inline">${libTechHTML(v.id, true)}</div>` : "";
    return `<div class="lver-wrap"><div class="lver-head"><button class="lver${v.playable ? "" : " dead"}" data-play="${esc(vid)}" data-k="lvp-${esc(v.id)}" title="${esc((v.folder ? v.folder + "/" : "") + v.file)}"><b>${esc(libVersionLabel(v))}</b><small>${esc([v.file, v.playable ? "" : "放不了", libCached(v)].filter(Boolean).join(" · "))}</small></button><button type="button" class="ghost sm lver-tech" data-libtech="${esc(v.id)}" aria-expanded="${tOpen}">详情</button></div>${tPanel}</div>`;
  }).join("")}</div>` : "";
  if (!verBtn && !thumb) return row;
  return `<div class="lerow">${row}${verBtn}${thumb}</div>${list}`;
}
// 版本选择 + 这个版本的各集（剧的详情页；season 为 null 时不分季）。
const LIBVER_KEY = "rootv.libver";
function libVerSaved(id) { try { return (JSON.parse(lsGet(LIBVER_KEY, "{}")) || {})[id] || ""; } catch (_) { return ""; } }
function libVerSave(id, key) {
  let all = {};
  try { all = JSON.parse(lsGet(LIBVER_KEY, "{}")) || {}; } catch (_) { all = {}; }
  all[id] = key;
  const keys = Object.keys(all);
  if (keys.length > 300) delete all[keys[0]];
  lsSet(LIBVER_KEY, JSON.stringify(all));
}
function libCardsOf(show) { return new Map(show.episodes.flatMap((e) => e.versions || [e]).map((c) => [c.id, c])); }
function libEpsHTML(show, season) {
  const cards = libCardsOf(show), vers = libVersIn(show.versions, cards, season);
  const ch = libVerChoose(vers, lib.vsel[show.id], libVerSaved(show.id), show.now_ver);
  const where = season == null ? "" : "第 " + season + " 季 · ";
  let o = "";
  const name = (v) => v.label + (v.detail ? " · " + v.detail : "");
  if (vers.length > 1 || ch.gone) {
    o += `<div class="chips lversions" role="group" aria-label="选版本">${vers.map((v) => `<button type="button" data-libvsel="${esc(v.key)}" data-k="lvs-${esc(v.key)}" aria-pressed="${ch.cur === v}" title="${esc(name(v) + " · " + v.cards.length + " 个视频文件")}">${esc(name(v))} <em>${v.count} 集</em>${v.conflicts && v.conflicts.length ? ' <span class="badge">待确认</span>' : ""}</button>`).join("")}</div>`;
  }
  if (isAdmin()) o += `<div class="inline lveracts"><button class="ghost sm" data-libvadj="${esc(show.id)}" data-k="lvadj" aria-expanded="${!!(lib.vadj && lib.vadj.show === show.id)}" title="把文件指到别的版本、新建版本、给版本起名字">调整版本</button></div>`;
  o += libVadjPanel(show);
  if (!ch.cur) {
    const why = ch.gone ? "上次在这里选的版本已经不在了（文件夹改了名、移走或删了），请重新选一个版本。" : "这一季还没有可以放的版本。";
    return o + `<div class="h2 leps"><h2>选集</h2><small>${esc(where)}请选择版本</small></div><p class="hint">${why}</p>`;
  }
  const v = ch.cur, got = libVerRows(v);
  const files = v.cards.length > v.count ? " · " + v.cards.length + " 个视频文件" : "";
  const label = vers.length > 1 ? name(v) + " · " : "";
  o += `<div class="h2 leps"><h2>选集</h2><small>${esc(where + label + libHave(v.count) + files)}</small></div>`;
  if (got.rows.some((r) => r.all.length > 1)) o += `<p class="hint">标「待确认」的集在这个版本里有不止一个文件，分不清该放哪个：展开看是哪个文件再放${isAdmin() ? "，或者在「调整版本」里把多出来的指到别的版本" : ""}。</p>`;
  o += `<div class="hlist">${got.rows.map((r) => libEpisode(r.all.length > 1 ? Object.assign({}, r.card, { unsure: true, versions: r.all }) : r.card)).join("")}</div>`;
  if (got.unknown.length) o += `<div class="h2 leps"><h2>集号未知</h2><small>${got.unknown.length} 个视频 · 不算集数，不自动连播</small></div><div class="hlist">${got.unknown.map(libEpisode).join("")}</div>`;
  return o;
}
// ---- 调整版本（管理员；POST api/admin/library/versions，libversions.Store.change）----
// lib.vadj：{show, to: id → 选的去处（"" 不改、版本键、"auto"、"new"）, name（新版本的名字）, ren（给现在的版本起的名字）, busy}。
function libVadjPanel(show) {
  const A = lib.vadj;
  if (!A || A.show !== show.id) return "";
  const cards = [...libCardsOf(show).values()].sort((a, b) => libSeasonOf(a) - libSeasonOf(b) || (a.episode == null) - (b.episode == null) || (a.episode || 0) - (b.episode || 0) || String(a.file).localeCompare(String(b.file)));
  const vers = show.versions || [], label = new Map(vers.map((v) => [v.key, v.label]));
  const opts = (c) => [`<option value="">${esc(label.get(c.ver) || "现在的版本")}（不改）</option>`]
    .concat(vers.filter((v) => v.key !== c.ver).map((v) => `<option value="${esc(v.key)}"${A.to[c.id] === v.key ? " selected" : ""}>改到：${esc(v.label)}</option>`))
    .concat([`<option value="new"${A.to[c.id] === "new" ? " selected" : ""}>改到：新版本</option>`, `<option value="auto"${A.to[c.id] === "auto" ? " selected" : ""}>回到自动识别</option>`]).join("");
  const rows = cards.map((c) => {
    const ep = c.episode == null ? "集号未知" : (c.season === 0 ? "特别篇 " : (show.seasons > 1 ? "第 " + libSeasonOf(c) + " 季 " : "")) + "第 " + c.episode + " 集";
    return `<div class="lasgrow"><span class="lasgfn"><b title="${esc((c.folder ? c.folder + "/" : "") + c.file)}">${esc(c.file || c.title)}</b><small>${esc([ep, label.get(c.ver) || "", libRes(c.height), libSize(c.size)].filter(Boolean).join(" · "))}</small></span>
      <select class="field lsel" data-vadjto="${esc(c.id)}" data-k="vadj-${esc(c.id)}" aria-label="${esc(c.file)} 归到哪个版本">${opts(c)}</select></div>`;
  }).join("");
  const ren = vers.map((v) => `<div class="inline"><input type="text" data-vadjren="${esc(v.key)}" value="${esc(A.ren[v.key] != null ? A.ren[v.key] : v.label)}" maxlength="40" aria-label="版本「${esc(v.label)}」的名字"><button type="button" class="ghost sm" data-vadjrensave="${esc(v.key)}">改名</button><small>${v.count} 集 · ${v.files} 个文件${v.manual ? " · 手动" : ""}</small></div>`).join("");
  const changed = Object.values(A.to).filter(Boolean).length;
  return `<form class="lformbox lasg" id="libVadj" autocomplete="off"><b>调整版本</b>
    <p class="hint">版本按文件夹自动分（同一个文件夹，或者它下面的各季文件夹，是一个版本）。分错了可以把文件指到别的版本或新建一个版本，也可以给版本起名字。只改片库里的分组，文件不动；以后重新扫描也保留。</p>
    <div class="lvadjren">${ren}</div>
    <div class="inline"><input type="text" name="vadjname" value="${esc(A.name)}" placeholder="新版本的名字（选了「改到：新版本」时要写）" aria-label="新版本的名字" maxlength="40"></div>
    <div class="lasgrows">${rows}</div>
    <p class="hint" aria-live="polite">${changed ? "要改 " + changed + " 个视频" : "还没有要改的"}${A.error ? ` · <span class="bad">${esc(A.error)}</span>` : ""}</p>
    <div class="inline"><button class="btn pri sm" type="submit"${changed && !A.busy ? "" : " disabled"}>${A.busy ? "正在保存…" : "保存"}</button><button class="ghost sm" type="button" data-vadjx="1">取消</button></div></form>`;
}
async function libVadjSubmit(form) {
  const A = lib.vadj;
  if (!A || A.busy) return;
  const items = Object.entries(A.to).filter(([, v]) => v).map(([id, v]) => ({ id, v }));
  if (!items.length) return;
  if (items.some((x) => x.v === "new") && !A.name.trim()) { A.error = "给新版本写一个名字"; renderLib(); return; }
  A.busy = true; A.error = ""; renderLib();
  let answer;
  try { answer = await call("POST", "api/admin/library/versions", { items, name: A.name.trim() }); }
  catch (error) { answer = { ok: false, error: error instanceof SignedOut ? "登录已失效" : "网络不通，可以再试" }; }
  if (lib.vadj !== A) return;
  A.busy = false;
  if (!answer.ok) { A.error = answer.error || "没存成"; renderLib(); return; }
  lib.vadj = null;
  if (answer.key) lib.vsel[A.show] = answer.key;
  toast("改好了：" + answer.count + " 个视频");
  await loadLib(true);
}
function libSourceRow(s, admin, scan) {
  const busy = scan && scan.running && scan.source === s.id;
  const paths = s.paths || [];
  const scope = paths.length ? "仅 " + paths.length + " 个目录" : "全盘同步";
  const state = busy ? "正在扫描… 已经看了 " + (scan.walked || 0) + " 个"
    : s.ok === false ? "没扫成：" + (s.error || "出错了") : s.last_scan ? s.count + " 个视频 · " + ago(s.last_scan) + "扫描" + (s.kind === "webdav" ? " · 每小时自动扫" : "") : "还没扫描";
  // 网盘组件的来源（library.py 的 managed）：不能删，「网盘」打开组件的面板。
  const dirsBtn = admin ? `<button class="ghost sm" data-libdirs="${esc(s.id)}" title="${esc(paths.length ? "当前同步：" + paths.join("、") : "选择只同步哪些文件夹")}">选目录</button>` : "";
  const second = s.managed ? `<button class="ghost sm" data-libdrive="1" data-k="ld-open">网盘</button>` : `<button class="ghost sm red" data-libdel="${esc(s.id)}">删除</button>`;
  const acts = admin ? `<button class="ghost sm" data-libscan="${esc(s.id)}"${busy ? " disabled" : ""}>扫描</button>${dirsBtn}${second}` : "";
  const kind = s.managed ? "网盘组件" : libKind(s.kind);
  return `<div class="lsrc"><span class="lsic">${ic(s.kind === "webdav" ? "link" : "lib", 20)}</span><span class="lstx"><b>${esc(s.name)}</b><small${s.ok === false && !busy ? ' class="bad"' : ""}>${esc(kind + " · " + scope + " · " + state + (s.note ? " · " + s.note : ""))}</small></span>${acts}</div>`;
}

// ---- 片库 → 我的片库 → 网盘（管理员；GET / POST api/admin/clouddrive，server/relay/clouddrive.py） ----
// 网盘组件就是 OpenList（AGPL-3.0）：第一次点「安装」才从它的官方发布下载，只在这台电脑的 127.0.0.1 上跑，
// 装好后片库里自动多一个「网盘」来源。它的管理页面要自己登录（用户名、密码在这里看），百度网盘、夸克在那里加。
const drive = { data: null, open: false, timer: 0, mirror: "", pw: "", busy: false,
                list: null, listBusy: false, baidu: false, baiduMount: "", tok: "", adv: false };
$("libBox").addEventListener("toggle", (event) => { if (event.target.dataset && event.target.dataset.driveadv) drive.adv = event.target.open; }, true);
async function loadDrive() {
  if (!isAdmin() || drive.busy) return;
  drive.busy = true;
  let answer;
  try { answer = await call("GET", "api/admin/clouddrive"); }
  catch (error) { drive.busy = false; return; }          // 云端没有（404）
  drive.busy = false;
  const before = drive.data && drive.data.ok ? drive.data : null;
  drive.data = answer;
  renderLib();
  // 刚装好、刚起来：片库里的「网盘」来源要过一会儿才出现。
  if (answer.ok && before && (before.running !== answer.running || before.component.state !== answer.component.state
      || !!before.source !== !!answer.source)) loadLib(true);
  if (answer.ok && answer.running && (!drive.list || !before || !before.running)) loadDriveList();
  clearTimeout(drive.timer);
  const c = answer.ok ? answer.component : null;
  if (c && (c.state === "working" || (c.installed && c.enabled && (!answer.running || !answer.source))))
    drive.timer = setTimeout(() => { if (route === "lib" && libTab === "local") loadDrive(); }, 2000);
}
async function driveCall(body, btn) {
  const answer = await libAdmin("api/admin/clouddrive", body, btn);
  if (answer && answer.component && drive.data && drive.data.ok) drive.data.component = answer.component;
  return answer;
}
// ---- 网盘 → 加了哪些网盘、一键添加（GET api/admin/clouddrive/storages，POST …/quark/start、check、baidu） ----
// 夸克、UC 用 TV 版的扫码登录（页面每 3 秒问一次扫了没有）；百度网盘在 OpenList 的取令牌页拿刷新令牌、粘贴进来。
async function loadDriveList() {
  if (drive.listBusy) return;
  drive.listBusy = true;
  try { drive.list = await call("GET", "api/admin/clouddrive/storages"); }
  catch (error) { return; }
  finally { drive.listBusy = false; }
  // 正在粘贴令牌时不重画（会打断输入）。
  if (!(document.activeElement && document.activeElement.id === "driveBaiduTok")) renderLib();
}
function driveRow(s) {
  const tone = s.state === "ok" ? "ok" : s.state === "off" ? "" : "bad";
  const why = s.reason ? "：" + s.reason : "";
  const again = s.state !== "ok" && s.state !== "off" && s.relogin
    ? `<button class="ghost sm" data-drvre="${esc(s.relogin)}" data-m="${esc(s.mount_path)}">${s.relogin === "baidu" ? "重新登录" : "扫码登录"}</button>` : "";
  return `<div class="ldrv"><span class="lstx"><b>${esc(s.name)}</b><small class="${tone}">${esc(s.kind + " · " + s.label + why)}</small></span>
    <span class="ldrvacts">${again}<button class="ghost sm" data-drvconn="${esc(s.mount_path)}" title="让网盘组件重新登录这个网盘（会员升级后速度没上来、或者一直出错时点）">重新连接</button><button class="ghost sm red" data-drvdel="${esc(s.mount_path)}">删除</button></span></div>`;
}
function drivesHTML(docs) {
  const L = drive.list;
  let o = "";
  if (!L) o += '<p class="hint">正在读取加了哪些网盘…</p>';
  else if (!L.ok || !L.running) o += `<p class="hint">${esc(L.error || "网盘组件还没在运行")}</p>`;
  else if (L.storages.length) o += `<div class="ldrvs">${L.storages.map(driveRow).join("")}</div>`;
  else o += "<p>还没有加网盘。</p>";
  o += `<div class="inline ldadd"><button class="btn pri sm" data-drvqr="quark" data-k="ld-quark">添加夸克（扫码）</button><button class="btn sm" data-drvbaidu="1" data-k="ld-baidu">添加百度网盘</button><button class="ghost sm" data-drvqr="uc" data-k="ld-uc">UC 网盘（扫码）</button></div>`;
  if (drive.baidu) {
    o += `<div class="ldbaidu">
      <p>① 打开取令牌页，选「百度网盘」，用 OpenList 提供的参数（不用自己申请），登录百度后复制刷新令牌（refresh_token）。</p>
      <div class="inline"><a class="btn sm" href="${esc(docs.baidu_token)}" target="_blank" rel="noopener noreferrer" data-k="ld-token">打开取令牌页</a><small>${outLink(docs.baidu, "说明")}</small></div>
      <p>② 粘贴到这里：</p>
      <div class="inline"><input type="text" id="driveBaiduTok" value="${esc(drive.tok || "")}" placeholder="刷新令牌" aria-label="百度网盘的刷新令牌" autocomplete="off" spellcheck="false" autocapitalize="off"><button class="btn pri sm" data-drvbaiduadd="1">${drive.baiduMount ? "重新登录" : "添加"}</button><button class="ghost sm" data-drvbaidu="0">取消</button></div>
    </div>`;
  }
  if (L && L.ok && L.running && L.storages.length) o += '<div class="inline"><button class="ghost sm" data-drvscan="1" data-k="ld-rescan">重新扫描片库</button></div>';
  return o;
}
function driveAdded(answer) {
  toast("加好了「" + String(answer.mount_path || "").replace(/^\//, "") + "」，正在扫描片库");
  loadDriveList();
  loadDrive();
  loadLib(true);
  setTimeout(() => loadHome(true), 4000);
}
// 扫码登录：二维码在弹窗里，每 3 秒问一次；过期了点「换一个」（还是同一个网盘，不再多挂一个）。
let drvRun = 0;
async function driveQr(kind, mount, btn) {
  const text = btn.textContent;
  btn.textContent = "正在要二维码…";
  const answer = await libAdmin("api/admin/clouddrive/quark/start", { kind, mount_path: mount || "" }, btn);
  if (btn.isConnected) btn.textContent = text;
  loadDriveList();
  if (!answer || !answer.ok) return;
  if (answer.state === "done") { driveAdded(answer); return; }
  const run = ++drvRun, at = answer.mount_path;
  const qrb = el("div", "qrbox ldqr"), img = el("img");
  img.alt = "登录二维码";
  img.src = answer.qr;
  qrb.appendChild(img);
  const app = kind === "uc" ? "UC 浏览器 App" : "夸克 App";
  const state = el("p", "ldqrstate", "用" + app + "扫一扫");
  const row = el("div", "row");
  row.append(button("取消", "go", closeOverlays));
  modal("添加" + answer.kind, qrb, state, el("p", "hint", "扫完在手机上点「确认」，这里会自己关上。"), row);
  $("modal").classList.add("ldqrm");
  const expired = () => {
    const over = el("div", "over");
    over.append(el("span", "", "二维码过期了"), button("换一个", "go", (event) => driveQr(kind, at, event.target)));
    qrb.appendChild(over);
    state.textContent = "过期了，点「换一个」";
  };
  while (run === drvRun && !$("modal").hidden) {
    await sleep(3000);
    if (run !== drvRun || $("modal").hidden) return;
    let s;
    try { s = await call("POST", "api/admin/clouddrive/quark/check", { mount_path: at }); }
    catch (error) { if (error instanceof SignedOut) { signedOut(); return; } continue; }
    if (run !== drvRun || $("modal").hidden) return;
    if (!s.ok) { state.textContent = s.error || "出错了"; continue; }
    if (s.qr) img.src = s.qr;
    if (s.state === "done") { closeOverlays(); driveAdded(s); return; }
    if (s.state === "expired") { expired(); loadDriveList(); return; }
    state.textContent = s.note ? "等扫码…（" + s.note + "）" : "用" + app + "扫一扫";
  }
}
async function driveBaidu(btn) {
  const input = qs("#driveBaiduTok"), token = input ? input.value.trim() : "";
  if (!token) { toast("先粘贴刷新令牌", true); if (input) input.focus(); return; }
  const text = btn.textContent;
  btn.textContent = "正在登录百度网盘…";
  const answer = await libAdmin("api/admin/clouddrive/baidu", { refresh_token: token, mount_path: drive.baiduMount }, btn);
  btn.textContent = text;
  loadDriveList();
  if (!answer || !answer.ok) return;
  drive.baidu = false;
  drive.baiduMount = "";
  drive.tok = "";
  driveAdded(answer);
}
function copyText(text) {
  if (!navigator.clipboard) { toast("复制不了，请手动选中复制", true); return; }
  navigator.clipboard.writeText(text).then(() => toast("已复制"), () => toast("复制不了，请手动选中复制", true));
}
const outLink = (href, text) => `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`;
function driveHTML() {
  const d = drive.data;
  if (!d) return '<p class="hint">正在加载…</p>';
  if (!d.ok) return `<p class="hint">${esc(d.error || "这里没有网盘组件")}</p>`;
  const c = d.component, docs = d.docs;
  const credit = `<p class="hint ldcredit">网盘由 ${outLink(docs.repo, "OpenList")}（${esc(d.license)}）提供</p>`;
  let o = '<div class="ldrive"><h3>网盘</h3>';
  if (!c.supported) return o + '<p class="hint">这台电脑的系统没有 OpenList 的官方版本，用不了网盘组件。</p>' + credit + "</div>";
  const working = c.state === "working";
  const mb = (n) => (n / 1e6).toFixed(1) + " MB";
  const progress = working ? "正在" + (/^OpenList /.test(c.what || "") ? "下载 " : "") + (c.what || "准备")
    + (c.total ? "：" + Math.floor(c.done / c.total * 100) + "%（" + mb(c.done) + " / " + mb(c.total) + "）" : c.done ? "：" + mb(c.done) : "…") : "";
  const failed = c.state === "failed" && c.error ? `<p class="hint bad">没成功：${esc(c.error)}</p>` : "";
  const mirror = `<details class="ldmore"${drive.mirror ? " open" : ""}><summary>下载太慢？</summary><input type="text" id="driveMirror" placeholder="GitHub 镜像前缀，例如 https://加速站/https://github.com" aria-label="GitHub 镜像前缀" value="${esc(drive.mirror)}"><small>也会经「设置 → YouTube」里的代理下载。</small></details>`;
  if (!c.installed) {
    o += '<p>把百度网盘、夸克里的视频加进片库。</p>';
    o += working ? `<p class="hint">${esc(progress)}</p>`
      : `<button class="btn pri sm" data-drive="install" data-k="ld-install">安装网盘组件（约 ${Math.max(1, Math.round(c.size / 1e6))} MB，来自 OpenList 官方发布）</button>`;
    return o + failed + (working ? "" : mirror) + credit + "</div>";
  }
  const state = !c.enabled ? "已停用" : working ? progress : d.running ? "正在运行" : "正在启动…";
  const newer = c.update ? " · 有新版 " + c.latest : c.latest && c.checked_at ? " · 已是最新" : "";
  o += `<p class="ldstate">OpenList ${esc(c.version)} · ${esc(state)}${esc(newer)}</p>` + failed;
  if (!c.enabled) {
    o += '<div class="inline"><button class="btn pri sm" data-drive="enable" data-k="ld-enable">启用网盘组件</button></div>';
    return o + credit + "</div>";
  }
  if (d.running) o += drivesHTML(docs);
  // 高级：自己在 OpenList 的网页里加（夸克 Cookie、别家网盘、改 WebDAV 策略）。
  let adv = "";
  if (d.running && d.local) adv += `<div class="inline"><a class="btn sm" href="${esc(d.url)}@manage" target="_blank" rel="noopener noreferrer" data-k="ld-manage">打开网盘管理</a></div>`;
  else if (d.running) adv += `<p class="hint">网盘管理只能在运行小鼠电视的这台电脑上打开（${esc(d.url)}）。</p>`;
  const pw = drive.pw ? `<code>${esc(drive.pw)}</code><button class="ghost sm" data-drivecopy="pw">复制</button>`
    : d.local ? '<code>••••••••</code><button class="ghost sm" data-drivereveal="1" data-k="ld-reveal">显示</button>' : "<small>在运行小鼠电视的电脑上才能看</small>";
  adv += `<div class="ldlogin"><span>用户名</span><code>${esc(d.user)}</code><button class="ghost sm" data-drivecopy="user">复制</button>
    <span>密码</span>${pw}</div>`;
  adv += `<ol class="ldhow">
    <li>在网盘管理的「存储」里添加别的网盘（${outLink(docs.quark, "夸克 Cookie")}、${outLink(docs.baidu, "百度网盘")}）。</li>
    <li>加好后回来点「重新扫描」；放不了时把那个存储的 WebDAV 策略改成「本地代理」（${outLink(docs.proxy, "说明")}）。</li>
  </ol>`;
  o += `<details class="ldmore"${drive.adv ? " open" : ""} data-driveadv="1"><summary>高级：在网盘管理里自己加</summary><div class="ldadv">${adv}</div></details>`;
  const src = d.source;
  if (src && src.ok === false && /用户名或密码不对/.test(src.error || ""))
    o += '<p class="hint bad">片库连网盘时密码不对（在网盘管理里改过密码？）<button class="ghost sm" data-drive="repair" data-k="ld-repair">改回来</button></p>';
  o += `<div class="inline ldacts"><button class="ghost sm" data-drive="check" data-k="ld-check"${working ? " disabled" : ""}>检查更新</button>${c.update ? `<button class="ghost sm" data-drive="update" data-k="ld-update"${working ? " disabled" : ""}>更新到 ${esc(c.latest)}</button>` : ""}<button class="ghost sm red" data-drive="disable" data-k="ld-disable">停用</button></div>`;
  return o + (c.update ? mirror : "") + credit + "</div>";
}
function libFormHTML() {
  const dav = lib.kind === "webdav";
  return `<form class="libadd" id="libAdd" autocomplete="off">
    <div class="chips" role="group" aria-label="来源的种类"><button type="button" data-libkind="webdav" aria-pressed="${dav}">WebDAV 地址</button><button type="button" data-libkind="local" aria-pressed="${!dav}">本机文件夹</button></div>
    ${dav ? `<input type="text" name="url" placeholder="地址，例如 http://127.0.0.1:5244/dav" aria-label="WebDAV 地址" required>
    <div class="inline"><input type="text" name="user" placeholder="用户名" aria-label="用户名"><input type="password" name="password" placeholder="密码" aria-label="密码" autocomplete="new-password"></div>`
    : `<input type="text" name="path" placeholder="文件夹路径，例如 /Users/你/Movies" aria-label="文件夹路径" required>`}
    <div class="inline"><input type="text" name="name" placeholder="名字（可以不填）" aria-label="名字" maxlength="40"><button class="btn pri sm" type="submit">添加</button>${lib.data && lib.data.sources.length ? '<button class="ghost sm" type="button" data-libform="0">取消</button>' : ""}</div>
  </form>`;
}
function libBrowseHTML() {
  const b = lib.browse, bd = b.data;
  if (b.busy && !bd) return '<p class="hint">正在读取目录…</p>';
  if (b.error) return `<p class="hint bad">${esc(b.error)}</p><button class="ghost sm" data-browsesrc="">回到全部来源</button>`;
  if (!bd) return '<p class="hint">正在准备目录…</p>';
  const curSrc = bd.source_id || "";
  const crumbs = [`<button type="button" data-browsesrc=""${!curSrc ? ' aria-current="location"' : ""}>全部来源</button>`];
  if (curSrc) {
    crumbs.push(`<i>/</i><button type="button" data-browsesrc="${esc(curSrc)}" data-browsedir=""${!bd.dir ? ' aria-current="location"' : ""}>${esc(bd.source_name || "来源")}</button>`);
    for (const c of bd.breadcrumbs || []) {
      const cur = c.path === bd.dir;
      crumbs.push(`<i>/</i><button type="button" data-browsesrc="${esc(curSrc)}" data-browsedir="${esc(c.path)}"${cur ? ' aria-current="location"' : ""}>${esc(c.name)}</button>`);
    }
  }
  const sortBar = `<span class="lbrsort"><button type="button" data-browsesort="recent" aria-pressed="${b.sort !== "name"}">最新</button><button type="button" data-browsesort="name" aria-pressed="${b.sort === "name"}">名称</button></span>`;
  let o = `<div class="lcrumbs" aria-label="目录位置">${crumbs.join("")}${sortBar}</div>`;
  const folders = bd.folders || [];
  if (folders.length) {
    o += `<div class="lfgrid">${folders.map((f) => {
      const attr = curSrc ? `data-browsesrc="${esc(curSrc)}" data-browsedir="${esc(f.path)}"` : `data-browsesrc="${esc(f.id)}" data-browsedir=""`;
      const artBox = f.sample_art ? `<img src="${esc(f.sample_art)}" alt="" loading="lazy">` : ic("lib", 22);
      const sub = [f.video_count ? f.video_count + " 个视频" : "空目录", f.latest_added ? ago(f.latest_added) : ""].filter(Boolean).join(" · ");
      return `<button type="button" class="lfcard" ${attr}><span class="lfart">${artBox}</span><span class="lftx"><b>${esc(f.name)}</b><small>${esc(sub)}</small></span></button>`;
    }).join("")}</div>`;
  }
  const files = bd.files || [];
  if (files.length) {
    o += `<div class="lfiles">${files.map((f) => libFileRow(f, curSrc, bd.dir || "")).join("")}</div>`;
  } else if (!folders.length) {
    o += '<p class="hint">这个目录里还没有视频。</p>';
  }
  return o;
}
function libFileRow(f, sourceId, folderPath) {
  const pid = reg({ id: "lib:" + f.id, title: f.title || f.name, subtitle: f.show || "", art: { url: f.art || "", ratio: "poster" },
                    play: { kind: "library", id: f.id, playable: f.playable !== false } });
  const thumb = f.art ? `<img src="${esc(f.art)}" alt="" loading="lazy">` : ic("play", 18);
  const p = f.progress;
  const prog = p ? (p.finished ? "已看完" : p.position ? "看到 " + clock(p.position) : "") : "";
  const meta = [f.show ? f.show + (f.episode ? " · 第 " + f.episode + " 集" : "") : "", (f.ext || "").toUpperCase(), libSize(f.size), f.added ? ago(f.added) : "", prog].filter(Boolean).join(" · ");
  const playBtn = f.playable !== false ? `<button type="button" class="btn pri sm" data-play="${esc(pid)}">播放</button>` : '<span class="hint">放不了</span>';
  const asgBtn = isAdmin() && f.kind === "video" ? `<button type="button" class="ghost sm" data-asgopen="item:${esc(f.id)}">归集</button>` : "";
  const openBtn = f.show_id ? `<button type="button" class="ghost sm" data-libshow="${esc(f.show_id)}">详情</button>`
    : (sourceId && lib.view === "recent" ? `<button type="button" class="ghost sm" data-openfolder="${esc(sourceId)}" data-folder="${esc(folderPath || "")}">目录</button>` : "");
  return `<div class="lfile"><span class="lfthumb">${thumb}</span><span class="lftx"><b title="${esc(f.name || f.title)}">${esc(f.title || f.name)}</b><small>${esc(meta)}</small></span><span class="lfacts">${playBtn}${asgBtn}${openBtn}</span></div>`;
}
function libRecentHTML() {
  const r = lib.recent;
  if (r.busy && !r.items) return '<p class="hint">正在读取最近加入…</p>';
  if (r.error) return `<p class="hint bad">${esc(r.error)}</p>`;
  const items = r.items || [];
  if (!items.length) return '<p class="hint">最近还没有新加入的视频。</p>';
  return `<div class="lfiles">${items.map((x) => {
    const head = x.show ? (x.episode ? `${x.show} · 第 ${x.episode} 集` : `${x.show} · ${x.title || x.file}`) : (x.title || x.file);
    const pid = reg({ id: "lib:" + x.id, title: head, subtitle: x.show || "", art: { url: x.art || "", ratio: "poster" },
                      play: { kind: "library", id: x.id, playable: x.playable !== false } });
    const thumb = x.art ? `<img src="${esc(x.art)}" alt="" loading="lazy">` : ic("play", 18);
    const p = x.progress;
    const prog = p ? (p.finished ? "已看完" : p.position ? "看到 " + clock(p.position) : "") : "";
    const meta = [x.source, x.folder || "根目录", x.added ? ago(x.added) : "", prog].filter(Boolean).join(" · ");
    const playBtn = x.playable !== false ? `<button type="button" class="btn pri sm" data-play="${esc(pid)}">播放</button>` : '<span class="hint">放不了</span>';
    const jump = x.show_id ? `<button type="button" class="ghost sm" data-libshow="${esc(x.show_id)}">详情</button>`
      : `<button type="button" class="ghost sm" data-libitem="${esc(x.id)}">详情</button>`;
    const dirBtn = x.source_id ? `<button type="button" class="ghost sm" data-openfolder="${esc(x.source_id)}" data-folder="${esc(x.folder || "")}">目录</button>` : "";
    return `<div class="lfile"><span class="lfthumb">${thumb}</span><span class="lftx"><b title="${esc(x.file || x.title)}">${esc(head)}</b><small>${esc(meta)}</small></span><span class="lfacts">${playBtn}${jump}${dirBtn}</span></div>`;
  }).join("")}</div>`;
}
async function loadLibDetails(iid) {
  if (!iid || !/^[0-9a-f]{16}$/.test(iid)) return;
  const cached = lib.detailsCache.get(iid);
  if (cached && (cached.loading || cached.data)) return;
  lib.detailsCache.set(iid, { loading: true, data: null, error: "" });
  try {
    const ans = await call("GET", "api/library/details/" + iid);
    if (ans && ans.ok) lib.detailsCache.set(iid, { loading: false, data: ans, error: "" });
    else lib.detailsCache.set(iid, { loading: false, data: null, error: (ans && ans.error) || "读取失败" });
  } catch (error) {
    if (error instanceof SignedOut) { signedOut(); return; }
    lib.detailsCache.set(iid, { loading: false, data: null, error: "网络不通" });
  }
  if (route === "lib" && libTab === "local") renderLib();
}
function libTechHTML(iid, forceOpen) {
  const entry = lib.detailsCache.get(iid);
  const open = !!forceOpen || !!lib.detailsOpen[iid];
  if (!entry) return `<div class="ltech-wrap"><div class="ltech-badges"><button type="button" class="ghost sm ltech-toggle" data-libtech="${esc(iid)}">媒体技术详情</button></div></div>`;
  if (entry.loading) return `<div class="ltech-wrap"><p class="hint">正在读取媒体信息…</p></div>`;
  if (!entry.data) return `<div class="ltech-wrap"><p class="hint">${esc(entry.error || "暂无媒体信息")}</p></div>`;
  const d = entry.data, v = d.video || {}, badges = mediaTechBadges(d);
  const badgeHTML = badges.map((b) => `<span class="ltech-pill${b.cls ? " " + b.cls : ""}">${esc(b.text)}</span>`).join("");
  let panel = "";
  if (open) {
    const resStr = v.width && v.height ? `${v.width}×${v.height}${v.resolution ? " (" + v.resolution + ")" : ""}` : (v.resolution || "—");
    const vidStr = [v.codec ? String(v.codec).toUpperCase() : "", v.profile || "", v.pix_fmt || "", v.bit_depth ? v.bit_depth + "-bit" : ""].filter(Boolean).join(" · ") || "—";
    const brStr = d.bitrate > 0 ? (d.bitrate_estimated ? "≈" : "") + formatBitrate(d.bitrate) : "—";
    const rows = [
      ["分辨率", resStr],
      ["视频编码", vidStr],
      ["动态范围", v.hdr || "SDR"],
      ["帧率", v.fps ? v.fps + " fps" : "—"],
      ["总码率", brStr],
      ["文件体积", formatBytes(d.size)],
      ["时长", d.duration > 0 ? clock(d.duration) : "—"],
      ["来源", d.source || "—"],
    ];
    const auds = (d.audios || []).length
      ? `<ul class="ltech-list">${(d.audios || []).map((a, idx) => `<li><b>音轨 ${idx + 1}</b><span>${esc([a.label, a.bitrate ? formatBitrate(a.bitrate) : "", a.default ? "默认" : ""].filter(Boolean).join(" · "))}</span></li>`).join("")}</ul>`
      : "";
    const subs = (d.subtitles || []).length
      ? `<ul class="ltech-list">${(d.subtitles || []).map((s, idx) => `<li><b>字幕 ${idx + 1}</b><span>${esc([s.label, s.source === "sidecar" ? "外挂" : "内封"].filter(Boolean).join(" · "))}</span></li>`).join("")}</ul>`
      : "";
    panel = `<div class="ltech-panel"><dl class="ltech-grid">${rows.map(([k, val]) => `<div><dt>${esc(k)}</dt><dd>${esc(val)}</dd></div>`).join("")}</dl>${auds}${subs}<p class="ltech-path">${esc((d.folder ? d.folder + "/" : "") + (d.file || d.path || ""))}</p></div>`;
  }
  const toggleBtn = forceOpen ? "" : `<button type="button" class="ghost sm ltech-toggle" data-libtech="${esc(iid)}" aria-expanded="${open}">${open ? "收起详情" : "媒体详情"}</button>`;
  return `<div class="ltech-wrap">${forceOpen ? "" : `<div class="ltech-badges">${badgeHTML}${toggleBtn}</div>`}${panel}</div>`;
}
async function loadLibDuplicates(force) {
  if (lib.dup.busy) return;
  if (!force && lib.dup.data) { renderLib(); return; }
  lib.dup.busy = true;
  lib.dup.error = "";
  renderLib();
  try {
    const ans = await call("GET", "api/library/duplicates");
    lib.dup.busy = false;
    if (!ans || !ans.ok) lib.dup.error = (ans && ans.error) || "读取重复列表失败";
    else lib.dup.data = ans;
  } catch (error) {
    lib.dup.busy = false;
    if (error instanceof SignedOut) { signedOut(); return; }
    lib.dup.error = "网络不通";
  }
  if (route === "lib" && libTab === "local") renderLib();
}
function libDuplicatesHTML() {
  if (lib.dup.busy) return `<p class="hint">正在检测重复视频…</p>`;
  if (lib.dup.error) return `<p class="hint bad">${esc(lib.dup.error)}</p><button type="button" class="ghost sm" data-libduprefresh="1">重试</button>`;
  const d = lib.dup.data;
  if (!d) return `<p class="hint">正在加载…</p>`;
  const admin = !!d.admin;
  if (!d.groups || !d.groups.length) {
    return `<div class="ldup-sum"><b>未发现重复视频，片库很干净</b><button type="button" class="ghost sm" data-libduprefresh="1">重新检测</button></div>`;
  }
  const sum = `<div class="ldup-sum"><b>共 ${d.total_groups} 组重复 · ${d.total_extra_files} 个冗余文件 · 可释放 ${esc(formatBytes(d.reclaimable_bytes))}</b><button type="button" class="ghost sm" data-libduprefresh="1">重新检测</button></div>`;
  const body = d.groups.map((g) => {
    const sub = [g.kind === "movie" ? "电影" : g.kind === "episode" ? "剧集" : "视频", g.year || "", g.season != null && g.episode != null ? `S${String(g.season).padStart(2, "0")}E${String(g.episode).padStart(2, "0")}` : "", `可释放 ${formatBytes(g.reclaimable_bytes)}`].filter(Boolean).join(" · ");
    const cards = (g.items || []).map((it) => {
      const meta = [it.resolution || "", (it.ext || "").toUpperCase(), formatBytes(it.size), it.source || "", it.playable ? "" : "放不了"].filter(Boolean).join(" · ");
      const act = it.can_trash && admin
        ? `<button type="button" class="ghost sm red" data-libtrash="${esc(it.id)}">移到废纸篓</button>`
        : it.can_trash ? `<span class="hint">需管理员清理</span>` : `<span class="hint">网盘文件请到网盘清理</span>`;
      return `<div class="ldup-card${it.recommended_keep ? " keep" : ""}"><div class="ldup-ctop"><b>${esc(it.title || it.file)}</b>${it.recommended_keep ? `<span class="ldup-keep">推荐保留</span>` : ""}</div><div class="ldup-meta">${esc(meta)}</div><div class="ldup-file">${esc((it.folder ? it.folder + "/" : "") + (it.file || it.path || ""))}</div><div class="ldup-acts">${act}</div></div>`;
    }).join("");
    return `<section class="ldup-group"><div class="ldup-ghead"><h3>${esc(g.title)}</h3><small class="hint">${esc(sub)}</small></div><div class="ldup-items">${cards}</div></section>`;
  }).join("");
  return sum + body;
}
function triggerLibArtUpload(key, slot) {
  const inp = $("libArtFile");
  if (!inp || !key) return;
  lib.artPending = { key, slot };
  inp.value = "";
  inp.click();
}
let lastLibView = "";
function renderLib() {
  if (route !== "lib" || libTab !== "local") return;
  const box = $("libBox"), d = lib.data;
  const admin = isAdmin();
  if (!d) { box.innerHTML = `<p class="hint">${lib.failed ? "这里只有登录的家里人能看" : "正在加载…"}</p>`; return; }
  const k = focusKey();
  const keep = qs("#libAdd") ? Object.fromEntries(new FormData(qs("#libAdd"))) : null;
  let o = "";
  const hasDrive = drive.data && drive.data.ok;
  const driveBtn = admin && hasDrive && !d.sources.some((s) => s.managed) && !drive.open
    ? `<button class="ghost sm" data-libdrive="1" data-k="ld-add">${ic("plus", 16)}添加网盘</button>` : "";
  // 第一次点开时数据还没到：先显示「正在加载…」（driveHTML）。
  const drivePanel = admin && drive.open ? `<div class="lformbox">${driveHTML()}</div>` : "";
  if (!d.sources.length) {
    o = `<div class="empty sm lempty"><div class="eic">${ic("lib", 40)}</div><b>还没有片库</b><p>${admin ? "加百度网盘、夸克（网盘组件），或电脑上的文件夹。" : "请管理员在这里添加网盘或文件夹。"}</p>${driveBtn}${drivePanel}${admin ? libFormHTML() : ""}</div>`;
  } else {
    const show = lib.show && d.shows.find((s) => s.id === lib.show);
    const item = !show && lib.item && (d.movies.find((c) => c.id === lib.item) || d.videos.find((c) => c.id === lib.item));
    if (show) {
      const folderBtn = show.source_id ? `<button class="ghost sm" data-openfolder="${esc(show.source_id)}" data-folder="${esc(show.folder || "")}">打开所在目录</button>` : "";
      o += `<div class="lshow"><button class="ghost sm" data-libback="1">${ic("back", 16)}全部</button>${folderBtn}</div>`;
      const rows = show.season_rows || [];
      if (rows.length) {
        const row = libSeason(show);
        const eps = show.episodes.filter((e) => (e.season || 1) === row.n);
        o += libInfoHTML(Object.assign({}, show, { key: row.key, meta: row.meta, art: row.art || show.art,
                                                   backdrop: row.backdrop || show.backdrop || "",
                                                   custom_poster: !!(row.custom_poster || show.custom_poster),
                                                   custom_backdrop: !!(row.custom_backdrop || show.custom_backdrop),
                                                   title: row.title || show.title + " 第 " + row.n + " 季",
                                                   year: row.year || (row.n === rows[0].n ? show.year : null), guess: libSeasonGuess(show, row.n), have: libHave(row.count) }), libAsgActs(show));
        o += libAsgPanel("show:" + show.id);
        o += `<div class="chips lseasons" role="group" aria-label="选季">${rows.map((r) => `<button type="button" data-libseason="${r.n}" aria-pressed="${r.n === row.n}">第 ${r.n} 季</button>`).join("")}</div>`;
        o += show.versions ? libEpsHTML(show, row.n) : `<div class="h2 leps"><h2>选集</h2><small>第 ${row.n} 季 · ${libHave(row.count)}</small></div><div class="hlist">${eps.map(libEpisode).join("")}</div>`;
      } else {
        o += libInfoHTML(Object.assign({}, show, { have: libHave(show.count) }), libAsgActs(show));
        o += libAsgPanel("show:" + show.id);
        const files = show.files > show.count ? " · " + show.files + " 个视频文件" : "";
        o += show.versions ? libEpsHTML(show, null) : `<div class="h2 leps"><h2>选集</h2><small>${libHave(show.count)}${files}</small></div><div class="hlist">${show.episodes.map(libEpisode).join("")}</div>`;
      }
      o += libMoreHTML(libDetailDid(), true);
    } else if (item) {
      const id = reg({ id: "lib:" + item.id, title: item.title, subtitle: item.year ? String(item.year) : "", art: { url: item.art, ratio: "poster" },
                       play: { kind: "library", id: item.id, playable: item.playable } });
      const to = currentTarget();
      const play = item.playable ? splitHTML(id, "播放", to ? (to === PC ? "在" + localDeviceName() + "上" : "到" + targetName(to)) : "") : '<span class="hint">这个文件放不了</span>';
      const folderBtn = item.source_id ? `<button class="ghost sm" data-openfolder="${esc(item.source_id)}" data-folder="${esc(item.folder || "")}">打开所在目录</button>` : "";
      o += `<div class="lshow"><button class="ghost sm" data-libback="1">${ic("back", 16)}全部</button>${folderBtn}</div>`;
      const where = [(item.ext || "").toUpperCase(), item.source, (item.folder ? item.folder + "/" : "") + (item.file || "")].filter(Boolean).join(" · ");
      const toShow = admin && item.kind === "video" ? `<button class="ghost sm" data-asgopen="item:${esc(item.id)}" data-k="asg-item">归到一部剧</button>` : "";
      o += libInfoHTML(Object.assign({}, item, { sub: where, techHTML: libTechHTML(item.id, false) }), play + toShow);
      o += libAsgPanel("item:" + item.id);
      o += libMoreHTML(libDetailDid(), true);
      if (!lib.detailsCache.has(item.id)) setTimeout(() => loadLibDetails(item.id), 0);
    } else {
      if (!lib.going) { lib.show = ""; lib.item = ""; }
      const regularShows = d.shows.filter((s) => !s.pending);
      const pendingShows = d.shows.filter((s) => s.pending);
      const pendingCount = d.videos.length + pendingShows.length;
      const unmatchedShows = admin && d.online ? regularShows.filter((s) => s.meta && s.meta.state === "miss") : [];
      const unmatchedMovies = admin && d.online ? d.movies.filter((c) => c.meta && c.meta.state === "miss") : [];
      const unmatchedCount = unmatchedShows.length + unmatchedMovies.length;
      const pendingTotal = pendingCount + unmatchedCount;
      const views = [["all", "全部"], ["movies", "电影", d.movies.length], ["shows", "剧集", regularShows.length],
                     ["folders", "文件夹"], ["recent", "最近加入"]];
      if (pendingTotal || lib.view === "pending") views.push(["pending", "待整理", pendingTotal]);
      const manageOpen = admin && (lib.manage || lib.form || drive.open || lib.tmdbForm || (lib.dirPick && lib.dirPick.sid));
      const scanBadge = d.scan.running ? `<span class="lscanpill">正在扫描 · ${d.scan.walked || 0}</span>`
        : d.scan.queued ? '<span class="lscanpill">排队扫描中…</span>' : "";
      const dupBtn = `<button type="button" class="ghost sm${lib.view === "duplicates" ? " on" : ""}" data-libview="duplicates" aria-pressed="${lib.view === "duplicates"}">重复清理</button>`;
      const manageBtn = admin ? `<button type="button" class="ghost sm" data-libmanage="${manageOpen ? "0" : "1"}" aria-expanded="${!!manageOpen}">${ic("sliders", 15)}管理片库</button>` : "";
      o += `<div class="lhead"><div class="chips lviewchips" role="group" aria-label="片库视图">${views.map(([vid, label, cnt]) =>
        `<button type="button" data-libview="${vid}" aria-pressed="${lib.view === vid}">${label}${cnt ? ` <em>${cnt}</em>` : ""}</button>`).join("")}</div><div class="lheadr">${scanBadge}${dupBtn}${manageBtn}</div></div>`;
      if (manageOpen) {
        const onlineBtn = `<button class="ghost sm" data-libonline="${d.online ? "0" : "1"}" aria-pressed="${!!d.online}" title="从豆瓣（填了密钥时还有备用的 TMDB）取片名、海报、评分和简介（不登录，只发片名）">在线资料：${d.online ? "开" : "关"}</button>`;
        const tm = d.tmdb || {};
        const tmdbBtn = d.online ? `<button class="ghost sm${tm.error ? " red" : ""}" data-libtmdb="${lib.tmdbForm ? "0" : "1"}" aria-expanded="${!!lib.tmdbForm}" title="豆瓣没对上时再查 TMDB">备用资料 TMDB：${tm.set ? (tm.error ? "出错了" : "已设置") : "没设置"}</button>` : "";
        const fullGb = d.full_gb || 0;
        const fullBtn = d.sources.some((s) => s.kind === "webdav")
          ? `<button class="ghost sm" data-libfull="${LIB_FULL[(LIB_FULL.indexOf(fullGb) + 1) % LIB_FULL.length]}" title="边看边把网盘上正在看的地方前后一段下到这台电脑；现在用了 ${esc(libGB(d.full_used || 0))}">边看边缓存：${fullGb ? fullGb + " GB" : "关"}</button>` : "";
        o += `<div class="lmanage"><div class="lsrcs">${d.sources.map((s) => libSourceRow(s, admin, d.scan)).join("")}${driveBtn}${!lib.form ? `<button class="ghost sm" data-libform="1">${ic("plus", 16)}添加来源</button>` : ""}${onlineBtn}${tmdbBtn}${fullBtn}<a class="ghost sm" href="#/lib/web">${ic("link", 15)}添加网址片源</a></div>`;
        if (d.online && lib.tmdbForm) o += `<div class="lformbox">${libTmdbHTML()}</div>`;
        o += libDirPickerHTML();
        o += drivePanel;
        if (lib.form) o += `<div class="lformbox">${libFormHTML()}</div>`;
        o += `</div>`;
      }
      if (d.scan.error && !d.scan.running) o += `<p class="hint bad">${esc(d.scan.error)}</p>`;

      const viewChanged = lastLibView !== "" && lastLibView !== lib.view;
      lastLibView = lib.view;
      o += `<div class="lview-body${viewChanged ? " anim" : ""}">`;
      if (lib.view === "folders") {
        o += libBrowseHTML();
        if (libAsgOpen("videos") || (lib.asg && lib.asg.from.startsWith("item:"))) o += libAsgPanel(lib.asg.from);
      } else if (lib.view === "recent") {
        o += libRecentHTML();
        if (libAsgOpen("videos") || (lib.asg && lib.asg.from.startsWith("item:"))) o += libAsgPanel(lib.asg.from);
      } else if (lib.view === "duplicates") {
        o += libDuplicatesHTML();
      } else if (lib.view === "pending") {
        if (unmatchedCount) {
          const tmdbHintBtn = !libTmdb() ? `<button type="button" class="ghost sm" data-libtmdb="${lib.tmdbForm ? "0" : "1"}">配置 TMDB 备用资料</button>` : "";
          const missRows = unmatchedShows.map((s) => {
            const sub = ["剧集", s.year, libHave(s.count), s.source].filter(Boolean).join(" · ");
            return `<div class="lfile"><span class="lfthumb">${art(s.title, "p", { title: s.title, kick: "剧集" })}</span><span class="lftx"><b title="${esc(s.guess || s.title)}">${esc(s.title)}</b><small>${esc(sub)}</small></span><span class="lfacts"><button type="button" class="btn pri sm" data-libquickmatch="${esc(s.key)}" data-libqm-kind="show" data-libqm-id="${esc(s.id)}">手动匹配</button><button type="button" class="ghost sm" data-libshow="${esc(s.id)}">详情</button></span></div>`;
          }).concat(unmatchedMovies.map((c) => {
            const sub = ["电影", c.year, (c.ext || "").toUpperCase(), c.source].filter(Boolean).join(" · ");
            return `<div class="lfile"><span class="lfthumb">${art(c.title, "p", { title: c.title, kick: "电影" })}</span><span class="lftx"><b title="${esc(c.guess || c.title)}">${esc(c.title)}</b><small>${esc(sub)}</small></span><span class="lfacts"><button type="button" class="btn pri sm" data-libquickmatch="${esc(c.key)}" data-libqm-kind="item" data-libqm-id="${esc(c.id)}">手动匹配</button><button type="button" class="ghost sm" data-libitem="${esc(c.id)}">详情</button></span></div>`;
          })).join("");
          o += `<section aria-label="未匹配海报或资料"><div class="h2"><h2>未匹配海报 / 资料</h2><small>${unmatchedCount}</small>${tmdbHintBtn}</div><div class="lfiles">${missRows}</div></section>`;
        }
        if (pendingShows.length) {
          o += `<section aria-label="待识别剧集"><div class="h2"><h2>待识别剧集</h2><small>${pendingShows.length}</small></div><div class="pgrid">${pendingShows.map(libShowCard).join("")}</div></section>`;
        }
        const batchBtn = admin && d.videos.length ? `<button type="button" class="ghost sm${lib.batch.on ? " on" : ""}" data-batch-toggle="1" aria-pressed="${!!lib.batch.on}">${lib.batch.on ? "退出批量归集" : "批量归集"}</button>` : "";
        const asgBtn = admin && d.videos.length ? `<button class="ghost sm" data-asgopen="videos" data-k="asg-videos" aria-expanded="${!!(lib.asg && lib.asg.from === "videos")}">批量归到一部剧</button>` : "";
        if (d.videos.length || libAsgOpen("videos")) {
          const names = [...new Set(d.shows.filter((s) => !s.pending).map((s) => s.title))].sort();
          const batchBar = admin && lib.batch.on ? `<div class="lbatch-bar" id="lbatchBar">
            <span class="lbatch-cnt">已选 <b id="lbatchCnt">${lib.batch.ids.size}</b> 个</span>
            <button type="button" class="ghost sm" data-batch-all="1">全选</button>
            <button type="button" class="ghost sm" data-batch-none="1">取消选择</button>
            <input type="text" id="lbatchShow" class="field lbatch-show" list="libBatchShows" value="${esc(lib.batch.show)}" placeholder="剧名（可自动猜测）" aria-label="剧名" maxlength="120">
            <datalist id="libBatchShows">${names.map((n) => `<option value="${esc(n)}">`).join("")}</datalist>
            <label class="lbatch-num">第<input type="number" id="lbatchSeason" min="1" max="99" value="${esc(String(lib.batch.season))}" aria-label="季数">季</label>
            <label class="lbatch-num">从第<input type="number" id="lbatchStartEp" min="1" max="9999" value="${esc(String(lib.batch.startEp))}" aria-label="起始集数">集起</label>
            <button type="button" class="btn pri sm" data-batch-go="1"${lib.batch.ids.size && lib.batch.show.trim() && !lib.batch.busy ? "" : " disabled"}>${lib.batch.busy ? "归集中…" : "一键归集"}</button>
          </div>` : "";
          const vidGrid = admin && lib.batch.on
            ? d.videos.map((c) => {
                const checked = lib.batch.ids.has(c.id);
                return `<div class="lbatch-wrap${checked ? " on" : ""}"><input type="checkbox" class="lbatch-chk" data-batch-chk="${esc(c.id)}" aria-label="选择 ${esc(c.title)}"${checked ? " checked" : ""}>${libCard(c, true)}</div>`;
              }).join("")
            : d.videos.map((c) => libCard(c, true)).join("");
          o += `<section aria-label="未归集视频"><div class="h2"><h2>未归集视频</h2><small>${d.videos.length}</small>${batchBtn}${asgBtn}</div>${batchBar}${libAsgPanel("videos")}<div class="wgrid">${vidGrid}</div></section>`;
        }
        if (!pendingShows.length && !d.videos.length && !unmatchedCount) o += '<p class="hint">片库整理得很干净，暂时没有待处理的视频。</p>';
      } else {
        const facets = libFacets([d.movies, regularShows]);
        if (lib.genre && !facets.genres.some(([g]) => g === lib.genre)) lib.genre = "";
        if (lib.country && !facets.countries.some(([c]) => c === lib.country)) lib.country = "";
        const opt = (v, t, cur) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(t)}</option>`;
        const sel = `<select class="field lsel" id="libSort" data-k="lsort" aria-label="排序">${LIB_SORTS.map(([v, t]) => opt(v, t, lib.sort)).join("")}</select>`
          + (facets.genres.length ? `<select class="field lsel" id="libGenre" data-k="lgenre" aria-label="按类型筛">${opt("", "全部类型", lib.genre)}${facets.genres.map(([g, n]) => opt(g, g + "（" + n + "）", lib.genre)).join("")}</select>` : "")
          + (facets.countries.length ? `<select class="field lsel" id="libCountry" data-k="lcountry" aria-label="按地区筛">${opt("", "全部地区", lib.country)}${facets.countries.map(([c, n]) => opt(c, c + "（" + n + "）", lib.country)).join("")}</select>` : "");
        o += `<div class="lbar"><input type="search" id="libQ" placeholder="搜片名" aria-label="搜片名" value="${esc(lib.q)}">${sel}<small id="libCount">${d.total} 个视频</small></div>`;
        if (lib.view === "shows") {
          const cats = [["", "全部"], ["tv", "剧集"], ["anime", "动漫"], ["variety", "综艺"]];
          o += `<div class="chips" style="margin:12px 0 0" role="group" aria-label="剧集分类">${cats.map(([cid, cname]) => `<button type="button" data-libcat="${cid}" aria-pressed="${lib.cat === cid}">${cname}</button>`).join("")}</div>`;
        }
        o += `<div id="libResults">${libResultsHTML(d, regularShows, pendingCount, unmatchedCount, pendingTotal, admin)}</div>`;
      }
      o += "</div>";
    }
  }
  const focusQ = document.activeElement && document.activeElement.id === "libQ";
  if (focusQ && $("libResults") && lib.data) {
    const c = $("libCount");
    if (c) c.textContent = lib.data.total + " 个视频";
    renderLibResults();
    return;
  }
  setKeepImgs(box, o);
  const plotP = qs("#libBox .lplot"), plotB = qs("#libBox [data-libmore]");
  if (plotP && plotB && !lib.more && plotP.scrollHeight <= plotP.clientHeight + 1) plotB.hidden = true;
  if (keep && qs("#libAdd")) for (const [name, value] of Object.entries(keep)) { const f = qs(`#libAdd [name="${name}"]`); if (f) f.value = value; }
  restoreFocus(k);
}
function libResultsHTML(d, regularShows, pendingCount, unmatchedCount, pendingTotal, admin) {
  const q = lib.q.trim();
  const hit = (t) => libQueryHit(t, lib.q);
  const f = { genre: lib.genre, country: lib.country }, filtered = !!(f.genre || f.country);
  const movies = lib.view === "shows" ? [] : libSort(libFilter(d.movies.filter((c) => hit(c.title) || hit(c.guess) || hit(c.file)), f), lib.sort);
  let shows = lib.view === "movies" ? [] : libSort(libFilter(regularShows.filter((s) => hit(s.title) || hit(s.guess) || s.episodes.some((e) => hit(e.title))), f), lib.sort);
  if (lib.view === "shows" && lib.cat) shows = shows.filter((s) => (s.category || "tv") === lib.cat);
  const showLoose = lib.view === "all" && (!!q || (!d.movies.length && !regularShows.length));
  const videos = showLoose ? libSort(libFilter(d.videos.filter((c) => hit(c.title) || hit(c.folder) || hit(c.file)), f), lib.sort) : [];
  let r = "";
  if (movies.length) r += `<section aria-label="电影"><div class="h2"><h2>电影</h2><small>${movies.length}</small></div><div class="pgrid">${movies.map((c) => libCard(c)).join("")}</div></section>`;
  if (shows.length) r += `<section aria-label="剧集"><div class="h2"><h2>剧集</h2><small>${shows.length}</small></div><div class="pgrid">${shows.map(libShowCard).join("")}</div></section>`;
  if (videos.length) {
    const asgBtn = admin ? `<button class="ghost sm" data-asgopen="videos" data-k="asg-videos" aria-expanded="${!!(lib.asg && lib.asg.from === "videos")}">归到一部剧</button>` : "";
    r += `<section aria-label="其他视频"><div class="h2"><h2>其他视频</h2><small>${videos.length}</small>${asgBtn}</div>${libAsgPanel("videos")}<div class="wgrid">${videos.map((c) => libCard(c, true)).join("")}</div></section>`;
  }
  if (lib.view === "all" && !q && pendingTotal) {
    const note = unmatchedCount ? `另有 ${pendingTotal} 个待整理条目（含 ${unmatchedCount} 部未匹配海报）。` : `另有 ${pendingCount} 个未归集或待识别视频（已从主海报墙收起，方便找片）。`;
    r += `<div class="lpendnote"><span>${note}</span><button type="button" class="ghost sm" data-libview="pending">前往「待整理」</button></div>`;
  }
  if (!movies.length && !shows.length && !videos.length) {
    r += `<p class="hint">${q ? "没有找到「" + esc(lib.q) + "」" + (filtered ? "（还按类型、地区筛着）" : "") : filtered ? "没有这一类的片子" : d.scan.running || d.scan.queued ? "正在扫描，稍等…" : "这个分类里还没有视频"}</p>`;
  }
  if (d.more) r += `<p class="hint">视频太多，只列出了最近的一部分</p>`;
  return r;
}
function renderLibResults() {
  const el = $("libResults"), d = lib.data;
  if (!el || !d) return;
  const admin = isAdmin();
  const regularShows = d.shows.filter((s) => !s.pending);
  const pendingShows = d.shows.filter((s) => s.pending);
  const unmatchedMovies = d.movies.filter((m) => !m.meta || m.meta.state === "miss").length;
  const unmatchedShows = regularShows.filter((s) => !libMetaOf(s)).length;
  const unmatchedCount = unmatchedMovies + unmatchedShows;
  const pendingCount = pendingShows.length + d.videos.length;
  const pendingTotal = pendingCount + unmatchedCount;
  setKeepImgs(el, libResultsHTML(d, regularShows, pendingCount, unmatchedCount, pendingTotal, admin));
}
// ---- 片库 → 归到一部剧（管理员；POST api/admin/library/assign，library.py 的 assign）----
// 只转存了视频、没带外层写着剧名的文件夹时，文件名常只有缩写（「MTJBYDD-01」）：扫描认不出是哪部剧，进「其他视频」，
// 或者成了一部剧名是缩写的「待识别」剧。这里选中属于同一部剧的视频（按缩写分的组只是线索，点一下全选，自己去掉不是的），
// 写剧名（可以选片库里已有的剧）、季（可不填），每个文件的集号先按文件名猜、可以改；确认前说清楚哪些集号重复、剧里已有
// （都成同一集的另一个版本）、缺哪几集。存下以后重新扫描也不变（手动的盖在自动识别上），「撤销手动归集」退回按文件名识别。
// lib.asg：{from: "videos" | "show:<id>" | "item:<id>", on: 选中的 id 的 Set, num: id → 集号, show, season, busy, error}。
const libAsgOpen = (from) => !!(lib.asg && lib.asg.from === from);
function libAsgCands() {
  const d = lib.data, A = lib.asg;
  if (!d || !A) return [];
  if (A.from === "videos") return d.videos;
  if (A.from.startsWith("item:")) {
    const id = A.from.slice(5);
    const it = d.videos.find((c) => c.id === id);
    if (it) return d.videos.filter((c) => c.folder === it.folder);
    const bfile = lib.browse.data && (lib.browse.data.files || []).find((f) => f.id === id);
    if (bfile) return (lib.browse.data.files || []).filter((f) => f.kind === "video").map((f) => Object.assign({}, f, { file: f.name, folder: lib.browse.data.dir || "", source: lib.browse.data.source_name || "" }));
    const rfile = (lib.recent.items || []).find((r) => r.id === id);
    return rfile ? [rfile] : [];
  }
  const show = d.shows.find((s) => s.id === A.from.slice(5));
  return show ? show.episodes.flatMap((e) => e.versions || [e]) : [];
}
function libAsgStart(from) {
  const d = lib.data;
  lib.asg = { from, on: new Set(), num: {}, show: "", season: "", busy: false, error: "" };
  const A = lib.asg, cands = libAsgCands();
  for (const c of cands) A.num[c.id] = c.kind === "episode" && c.episode ? c.episode : asgGuess(c.file);
  if (from.startsWith("item:")) A.on.add(from.slice(5));
  if (from.startsWith("show:")) {
    const show = d.shows.find((s) => s.id === from.slice(5));
    cands.forEach((c) => A.on.add(c.id));
    if (show && !show.pending) A.show = show.title;
  }
}
// 选中的要归到的那部剧（同一季）已经有的集号：片库里同名的剧（不含这次选中的文件）。
function libAsgHave() {
  const A = lib.asg, name = A.show.trim().toLowerCase(), season = A.season === "" ? 1 : Number(A.season) || 0;
  if (!name) return [];
  const show = lib.data.shows.find((s) => s.title.toLowerCase() === name || (s.guess || "").toLowerCase() === name);
  if (!show) return [];
  return show.episodes.flatMap((e) => e.versions || [e])
    .filter((e) => !A.on.has(e.id) && (e.season == null ? 1 : e.season) === season && e.episode).map((e) => e.episode);
}
function libAsgRows() {
  const A = lib.asg;
  return libAsgCands().filter((c) => A.on.has(c.id)).map((c) => ({ id: c.id, episode: Number(A.num[c.id]) }));
}
function libAsgStat() {
  const A = lib.asg, rows = libAsgRows(), chk = asgCheck(rows, libAsgHave());
  const lines = [`已选 ${rows.length} 个视频`];
  if (chk.bad.length) lines.push(`<span class="bad">${chk.bad.length} 个集号没填对（1 到 9999）</span>`);
  if (chk.twice.length) lines.push(`第 ${asgRange(chk.twice)} 集选了不止一个文件：会成同一集的几个版本`);
  if (chk.clash.length) lines.push(`剧里已经有第 ${asgRange(chk.clash)} 集：会成那一集的另一个版本`);
  if (chk.missing.length) lines.push(`缺第 ${asgRange(chk.missing)} 集`);
  if (A.error) lines.push(`<span class="bad">${esc(A.error)}</span>`);
  return { html: lines.map((l) => `<span>${l}</span>`).join(""), ok: rows.length > 0 && !chk.bad.length && !!A.show.trim() && !A.busy };
}
function libAsgRefresh() {
  const box = qs("#libAsg");
  if (!box || !lib.asg) return;
  const st = libAsgStat();
  qs("#libAsgStat", box).innerHTML = st.html;
  qs("button[type=submit]", box).disabled = !st.ok;
}
function libAsgActs(show) {
  if (!isAdmin()) return "";
  const mine = show.episodes.flatMap((e) => e.versions || [e]).filter((e) => e.assigned);
  const open = libAsgOpen("show:" + show.id);
  return (show.pending ? `<button class="btn pri sm" data-asgopen="show:${esc(show.id)}" data-k="asg-show" aria-expanded="${open}">指定作品</button>`
    : `<button class="ghost sm" data-asgopen="show:${esc(show.id)}" data-k="asg-show" aria-expanded="${open}" title="把这部剧的视频改归到别的剧、改集号">调整归集</button>`)
    + (mine.length ? `<button class="ghost sm red" data-asgundo="${esc(show.id)}" title="退回按文件名识别（下次扫描时）">撤销手动归集（${mine.length}）</button>` : "");
}
function libAsgPanel(from) {
  if (!libAsgOpen(from)) return "";
  const A = lib.asg, cands = libAsgCands(), st = libAsgStat();
  const groups = from === "videos" ? asgGroups(cands) : [];
  const names = [...new Set(lib.data.shows.filter((s) => !s.pending).map((s) => s.title))].sort();
  const rows = cands.map((c) => `<div class="lasgrow"><label><input type="checkbox" data-asgon="${esc(c.id)}" data-k="asgo-${esc(c.id)}"${A.on.has(c.id) ? " checked" : ""}>
    <span class="lasgfn"><b title="${esc(c.file)}">${esc(c.file || c.title)}</b><small>${esc([libFolderName(c.folder), libRes(c.height), libSize(c.size), c.source].filter(Boolean).join(" · "))}</small></span></label>
    <span class="lasgep">第<input type="number" min="1" max="9999" step="1" inputmode="numeric" data-asgnum="${esc(c.id)}" data-k="asgn-${esc(c.id)}" value="${A.num[c.id] || ""}" aria-label="${esc(c.file)} 是第几集">集</span></div>`).join("");
  return `<form class="lformbox lasg" id="libAsg" autocomplete="off"><b>归到一部剧</b>
    <p class="hint">勾选属于同一部剧的视频，写上完整的剧名，核对每个文件是第几集再确认。只改片库里的归类，网盘上的文件不动；以后重新扫描也保留。</p>
    ${groups.length ? `<div class="chips lasgchips" role="group" aria-label="按文件名的缩写选（只是线索）">${groups.map((g) => `<button type="button" data-asggroup="${esc(g.key)}">${esc(g.label)} <em>${g.ids.length}</em></button>`).join("")}</div>` : ""}
    <div class="inline"><input type="text" name="asgshow" data-k="asg-name" list="libAsgShows" value="${esc(A.show)}" placeholder="剧名（可以选片库里已有的）" aria-label="剧名" maxlength="120"><input type="number" name="asgseason" data-k="asg-season" class="lasgseason" min="0" max="99" value="${esc(String(A.season))}" placeholder="第几季（可不填）" aria-label="第几季，可不填"></div>
    <datalist id="libAsgShows">${names.map((n) => `<option value="${esc(n)}">`).join("")}</datalist>
    <div class="inline lasgsel"><button type="button" class="ghost sm" data-asgall="1">全选</button><button type="button" class="ghost sm" data-asgnone="1">全不选</button></div>
    <div class="lasgrows">${rows || '<p class="hint">没有可以归集的视频</p>'}</div>
    <p class="hint lasgstat" id="libAsgStat" aria-live="polite">${st.html}</p>
    <div class="inline"><button class="btn pri sm" type="submit"${st.ok ? "" : " disabled"}>${A.busy ? "正在保存…" : "确认归集"}</button><button class="ghost sm" type="button" data-asgx="1">取消</button></div></form>`;
}
async function libAsgSubmit(form) {
  const A = lib.asg;
  if (!A || A.busy) return;                                     // 连点两下只发一次
  const rows = libAsgRows(), st = libAsgStat();
  if (!st.ok) return;
  const season = A.season === "" ? null : Number(A.season);
  A.busy = true; A.error = ""; libAsgRefresh();
  const btn = qs("button[type=submit]", form); btn.textContent = "正在保存…";
  let answer;
  try { answer = await call("POST", "api/admin/library/assign", { show: A.show.trim(), season, items: rows }); }
  catch (error) { answer = { ok: false, error: error instanceof SignedOut ? "登录已失效" : "网络不通，选的都还在，可以再试" }; }
  if (lib.asg !== A) return;
  A.busy = false;
  if (!answer.ok) { A.error = answer.error || "没存成"; btn.textContent = "确认归集"; libAsgRefresh(); return; }
  lib.asg = null;
  toast("归到了「" + A.show.trim() + "」：" + answer.count + " 个视频");
  lib.show = answer.show; lib.item = ""; lib.season = season == null ? 0 : season; lib.ver = "";
  await loadLib(true);
  loadHome(true);
}
async function libAdmin(path, body, btn) {
  let answer;
  btn.disabled = true;
  try { answer = await call("POST", path, body); }
  catch (error) { btn.disabled = false; if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return null; }
  btn.disabled = false;
  if (!answer.ok) toast(answer.error || "没成功", true);
  return answer;
}
function openLibMatch(matchKey) {
  const d = lib.data;
  if (!d || !matchKey) return;
  const show = (d.shows || []).find((s) => s.key === matchKey);
  const seasonOwner = !show ? (d.shows || []).find((s) => (s.season_rows || []).some((r) => r.key === matchKey)) : null;
  const seasonRow = seasonOwner ? (seasonOwner.season_rows || []).find((r) => r.key === matchKey) : null;
  const item = !show && !seasonRow ? (d.movies || []).concat(d.videos || []).find((c) => c.key === matchKey) : null;
  let q = "";
  if (show) {
    lib.show = show.id; lib.item = ""; lib.season = 0; lib.more = false; lib.asg = null; lib.ver = ""; lib.vadj = null;
    q = show.guess || show.title || "";
  } else if (seasonOwner && seasonRow) {
    lib.show = seasonOwner.id; lib.item = ""; lib.season = seasonRow.n; lib.more = false; lib.asg = null; lib.ver = ""; lib.vadj = null;
    q = libSeasonGuess(seasonOwner, seasonRow.n);
  } else if (item) {
    lib.item = item.id; lib.show = ""; lib.season = 0; lib.more = false; lib.asg = null; lib.ver = ""; lib.vadj = null;
    q = item.guess || item.title || "";
  }
  lib.match = { key: matchKey, q, list: null, busy: false, error: "" };
  if (route !== "lib" || libTab !== "local") location.hash = "#/lib/local";
  renderLib();
  if ($("libBox") && (show || item || seasonRow)) $("libBox").scrollIntoView({ block: "start" });
  const f = qs("#libMatch input"); if (f) f.focus();
  if (lib.match.q) libSearch(lib.match.q);
}
$("libBox").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const badge = event.target.closest("[data-libmatch]");
  if (!badge || badge.tagName === "BUTTON") return;
  event.preventDefault();
  event.stopPropagation();
  openLibMatch(badge.dataset.libmatch);
});
function libNaturalSort(a, b) {
  return String(a.file || a.title || "").localeCompare(String(b.file || b.title || ""), undefined, { numeric: true, sensitivity: "base" });
}
function libGuessShowPrefix(items) {
  if (!items.length) return "";
  const stems = items.map((c) => String(c.file || c.title || "").replace(/\.[A-Za-z0-9]{2,4}$/, "").trim()).filter(Boolean);
  if (!stems.length) return "";
  let prefix = stems[0];
  for (let i = 1; i < stems.length; i++) {
    const s = stems[i];
    let j = 0;
    while (j < prefix.length && j < s.length && prefix[j] === s[j]) j++;
    prefix = prefix.slice(0, j);
    if (!prefix) break;
  }
  prefix = prefix
    .replace(/[\s._\-–—\[\(（【]+$/g, "")
    .replace(/(?:^|[\s._\-–—])(?:S\d{1,2}(?:E\d{0,4})?|EP?\d{0,4}|第\d*[集话話期]?)$/i, "")
    .replace(/(?:19|20)\d{2}|\d{3,4}[pi]|[248]k|[xh]\.?26[45]/gi, "")
    .replace(/[\s._\-–—\[\(（【]+$/g, "")
    .trim();
  return prefix.length >= 2 ? prefix : "";
}
function libBatchAutoGuess() {
  if (lib.batch.show.trim() || !lib.data) return;
  const sel = lib.data.videos.filter((v) => lib.batch.ids.has(v.id));
  const guessed = libGuessShowPrefix(sel);
  if (guessed) lib.batch.show = guessed;
}
async function libBatchSubmit(btn) {
  if (!lib.data || lib.batch.busy) return;
  const show = lib.batch.show.trim();
  const season = Math.max(1, parseInt(lib.batch.season, 10) || 1);
  const startEp = Math.max(1, parseInt(lib.batch.startEp, 10) || 1);
  const ordered = lib.data.videos.filter((v) => lib.batch.ids.has(v.id)).sort(libNaturalSort);
  if (!ordered.length || !show) { toast("请先选择视频并填写剧名", true); return; }
  const items = ordered.map((v, i) => ({ id: v.id, episode: startEp + i }));
  lib.batch.busy = true;
  if (btn) { btn.disabled = true; btn.textContent = "归集中…"; }
  let answer;
  try { answer = await call("POST", "api/admin/library/assign", { show, season, items }); }
  catch (error) {
    lib.batch.busy = false;
    if (error instanceof SignedOut) signedOut(); else toast("网络不通，请重试", true);
    renderLib();
    return;
  }
  if (!answer || !answer.ok) {
    lib.batch.busy = false;
    toast((answer && answer.error) || "归集失败", true);
    renderLib();
    return;
  }
  toast(`已归集 ${items.length} 个视频到「${show}」第 ${season} 季`);
  lib.batch = { on: false, ids: new Set(), show: "", season: "1", startEp: "1", busy: false };
  await loadLib(true);
  loadHome(true);
}
const libArtInp = $("libArtFile");
if (libArtInp) {
  libArtInp.addEventListener("change", () => {
    const pending = lib.artPending;
    lib.artPending = null;
    const file = libArtInp.files && libArtInp.files[0];
    libArtInp.value = "";
    if (!pending || !file) return;
    if (file.size > 6 * 1024 * 1024) { toast("图片不能超过 6 MB", true); return; }
    if (!/^image\/(jpeg|png|webp)$/i.test(file.type || "")) { toast("仅支持 JPG、PNG 或 WebP 图片", true); return; }
    const reader = new FileReader();
    reader.onload = async () => {
      const dataUrl = String(reader.result || "");
      const ans = await libAdmin("api/admin/library/artwork", { key: pending.key, slot: pending.slot, data: dataUrl });
      if (ans && ans.ok) {
        toast(pending.slot === "backdrop" ? "背景图已更新" : "海报已更新");
        lib.at = 0;
        await loadLib(true);
        loadHome(true);
      }
    };
    reader.onerror = () => toast("读取图片失败", true);
    reader.readAsDataURL(file);
  });
}
$("libBox").addEventListener("input", (event) => {
  const el = event.target;
  if (!el) return;
  if (el.id === "lbatchShow") {
    lib.batch.show = el.value;
    const go = qs("#lbatchBar [data-batch-go]");
    if (go) go.disabled = !(lib.batch.ids.size && lib.batch.show.trim() && !lib.batch.busy);
  } else if (el.id === "lbatchSeason") {
    lib.batch.season = el.value;
  } else if (el.id === "lbatchStartEp") {
    lib.batch.startEp = el.value;
  }
});
$("libBox").addEventListener("click", async (event) => {
  const chk = event.target.closest("[data-batch-chk]");
  if (chk) {
    event.stopPropagation();
    const id = chk.dataset.batchChk;
    if (chk.checked) lib.batch.ids.add(id); else lib.batch.ids.delete(id);
    libBatchAutoGuess();
    renderLib();
    return;
  }
  const matchBadge = event.target.closest("[data-libmatch]");
  if (matchBadge && matchBadge.tagName !== "BUTTON") {
    event.preventDefault();
    event.stopPropagation();
    openLibMatch(matchBadge.dataset.libmatch);
    return;
  }
  const t = event.target.closest("button");
  if (!t) return;
  const ds = t.dataset;
  if (ds.batchToggle) {
    lib.batch.on = !lib.batch.on;
    if (!lib.batch.on) { lib.batch.ids.clear(); lib.batch.show = ""; }
    renderLib();
    return;
  }
  if (ds.batchAll && lib.data) {
    for (const v of lib.data.videos) lib.batch.ids.add(v.id);
    libBatchAutoGuess();
    renderLib();
    return;
  }
  if (ds.batchNone) {
    lib.batch.ids.clear();
    renderLib();
    return;
  }
  if (ds.batchGo) {
    libBatchSubmit(t);
    return;
  }
  if (lib.batch.on && lib.view === "pending" && ds.libitem && t.closest(".lbatch-wrap")) {
    const id = ds.libitem;
    if (lib.batch.ids.has(id)) lib.batch.ids.delete(id); else lib.batch.ids.add(id);
    libBatchAutoGuess();
    renderLib();
    return;
  }
  if (ds.libshow || ds.libitem) {
    lib.show = ds.libshow || ""; lib.item = ds.libitem || ""; lib.match = null; lib.more = false; lib.season = 0; lib.ver = ""; lib.asg = null; lib.vadj = null; renderLib();
    libPreread(ds.libitem ? { id: ds.libitem } : { show: ds.libshow });
    $("libBox").scrollIntoView({ block: "start" }); const b = qs("#libBox [data-libback]"); if (b) b.focus({ preventScroll: true }); return;
  }
  if (ds.libview) {
    lib.view = ds.libview;
    lib.asg = null;
    if (lib.view !== "pending") lib.batch.on = false;
    if (lib.view === "folders") loadLibBrowse(lib.browse.source, lib.browse.dir, lib.browse.sort);
    else if (lib.view === "recent") loadLibRecent(false);
    else if (lib.view === "duplicates") loadLibDuplicates(false);
    else renderLib();
    return;
  }
  if (ds.libduprefresh) { loadLibDuplicates(true); return; }
  if (ds.libtech) {
    const iid = ds.libtech;
    lib.detailsOpen[iid] = !lib.detailsOpen[iid];
    renderLib();
    if (!lib.detailsCache.has(iid)) loadLibDetails(iid);
    return;
  }
  if (ds.libartUp) { triggerLibArtUpload(ds.libartUp, ds.libartSlot || "poster"); return; }
  if (ds.libpl && lib.data) {
    const it = (lib.data.movies || []).concat(lib.data.videos || []).find((c) => c.id === ds.libpl);
    if (it) {
      openPlaylistPicker(plCanonical({
        source: "library", id: it.id, title: it.title,
        subtitle: it.year ? String(it.year) : "片库",
        art: it.art ? { url: it.art, ratio: "poster" } : undefined,
        play: { kind: "library", id: it.id, playable: it.playable !== false },
      }));
    }
    return;
  }
  if (ds.libartDel) {
    const key = ds.libartDel, slot = ds.libartSlot || "all";
    const ans = await libAdmin("api/admin/library/artwork/delete", { key, slot }, t);
    if (ans && ans.ok) { toast("已恢复默认图片"); lib.at = 0; await loadLib(true); loadHome(true); }
    return;
  }
  if (ds.libtrash) {
    if (t.dataset.sure !== "1") {
      t.dataset.sure = "1";
      t.textContent = "确认移入废纸篓？";
      setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "移到废纸篓"; } }, 4000);
      return;
    }
    const ans = await libAdmin("api/admin/library/trash-file", { id: ds.libtrash }, t);
    if (ans && ans.ok) {
      toast("已移到废纸篓：" + (ans.trash_name || ""));
      lib.at = 0;
      await Promise.all([loadLib(true), loadLibDuplicates(true)]);
      loadHome(true);
    }
    return;
  }
  if (ds.libmanage !== undefined) { lib.manage = ds.libmanage === "1"; renderLib(); return; }
  if (ds.libcat !== undefined) { lib.cat = ds.libcat; renderLib(); return; }
  if (ds.browsesrc !== undefined) { loadLibBrowse(ds.browsesrc, ds.browsedir || "", lib.browse.sort); return; }
  if (ds.browsesort) { loadLibBrowse(lib.browse.source, lib.browse.dir, ds.browsesort); return; }
  if (ds.openfolder !== undefined) {
    lib.show = ""; lib.item = ""; lib.match = null; lib.asg = null; lib.view = "folders";
    loadLibBrowse(ds.openfolder, ds.folder || "", lib.browse.sort);
    return;
  }
  if (ds.libback) {
    if (libBackRoute) {
      const back = libBackRoute;
      libBackRoute = "";
      lib.show = ""; lib.item = ""; lib.match = null; lib.ver = ""; lib.asg = null; lib.vadj = null;
      location.hash = "#/" + back;
      return;
    }
    const was = lib.show ? `[data-libshow="${CSS.escape(lib.show)}"]` : `[data-libitem="${CSS.escape(lib.item)}"]`;
    lib.show = ""; lib.item = ""; lib.match = null; lib.ver = ""; lib.asg = null; lib.vadj = null; renderLib(); const c = qs("#libBox " + was); if (c) c.focus(); return;
  }
  if (ds.libmore) { lib.more = !lib.more; renderLib(); return; }
  if (ds.libthumb) {
    const answer = await libAdmin("api/admin/library/thumb", { id: ds.libthumb }, t);
    if (answer && answer.ok) toast("排上了：没人在看时重新截一张，过一会儿刷新就能看到");
    return;
  }
  if (ds.libseason) { lib.season = Number(ds.libseason); lib.match = null; lib.more = false; renderLib(); return; }
  if (ds.libquickmatch) {
    const d = lib.data;
    const isShow = ds.libqmKind === "show";
    const o = isShow ? d.shows.find((s) => s.id === ds.libqmId) : d.movies.concat(d.videos).find((c) => c.id === ds.libqmId);
    lib.show = isShow ? (ds.libqmId || "") : "";
    lib.item = isShow ? "" : (ds.libqmId || "");
    lib.season = 0; lib.more = false; lib.asg = null; lib.ver = ""; lib.vadj = null;
    lib.match = { key: ds.libquickmatch, q: o ? (o.guess || o.title) : "", list: null, busy: false, error: "" };
    renderLib();
    const f = qs("#libMatch input"); if (f) f.focus();
    if (lib.match.q) libSearch(lib.match.q);
    return;
  }
  if (ds.libmatch) {
    openLibMatch(ds.libmatch);
    return;
  }
  if (ds.libmatchx) { lib.match = null; renderLib(); return; }
  if (ds.libver) { lib.ver = lib.ver === ds.libver ? "" : ds.libver; renderLib(); return; }
  if (ds.libvsel) { lib.vsel[lib.show] = ds.libvsel; libVerSave(lib.show, ds.libvsel); lib.ver = ""; renderLib(); return; }
  if (ds.libvadj) { lib.vadj = lib.vadj && lib.vadj.show === ds.libvadj ? null : { show: ds.libvadj, to: {}, name: "", ren: {}, busy: false, error: "" }; renderLib(); return; }
  if (ds.vadjx) { lib.vadj = null; renderLib(); return; }
  if (ds.vadjrensave) {
    const key = ds.vadjrensave, name = lib.vadj && lib.vadj.ren[key] != null ? lib.vadj.ren[key].trim() : null;
    if (name == null) return;
    const answer = await libAdmin("api/admin/library/versions", { rename: key, name }, t);
    if (answer && answer.ok) { toast(name ? "版本改名为「" + name + "」" : "版本回到按文件夹起的名字"); delete lib.vadj.ren[key]; loadLib(true); }
    return;
  }
  if (ds.asgopen) {
    if (libAsgOpen(ds.asgopen)) lib.asg = null; else libAsgStart(ds.asgopen);
    renderLib();
    const f = qs("#libAsg input[name=asgshow]"); if (f) f.focus();
    return;
  }
  if (ds.asgx) { lib.asg = null; renderLib(); return; }
  if (ds.asgall || ds.asgnone) {
    for (const c of libAsgCands()) { if (ds.asgall) lib.asg.on.add(c.id); else lib.asg.on.delete(c.id); }
    renderLib(); return;
  }
  if (ds.asggroup) {
    const g = asgGroups(libAsgCands()).find((x) => x.key === ds.asggroup);
    if (g) g.ids.forEach((id) => lib.asg.on.add(id));
    renderLib(); return;
  }
  if (ds.asgundo) {
    const show = lib.data.shows.find((s) => s.id === ds.asgundo);
    const ids = show ? show.episodes.flatMap((e) => e.versions || [e]).filter((e) => e.assigned).map((e) => e.id) : [];
    if (!ids.length || !confirm("撤销「" + show.title + "」里 " + ids.length + " 个视频的手动归集？会马上重新扫描，按文件名重新识别。")) return;
    const answer = await libAdmin("api/admin/library/assign", { clear: ids }, t);
    if (answer && answer.ok) { toast("撤销了，正在重新扫描"); lib.show = ""; lib.asg = null; loadLib(true); }
    return;
  }
  if (ds.libpick) {
    const answer = await libMetaCall("api/admin/library/match", { key: lib.match.key, id: ds.libpick }, t);
    if (answer && answer.ok) toast("对上了" + libSrc(answer.meta) + "的「" + (answer.meta.title || "") + "」");
    return;
  }
  if (ds.libunmatch) {
    const answer = await libMetaCall("api/admin/library/match", { key: ds.libunmatch, none: true }, t);
    if (answer && answer.ok) toast("不用网上的资料了");
    return;
  }
  if (ds.libtmdb) { lib.tmdbForm = ds.libtmdb === "1"; renderLib(); const f = qs("#libTmdb input"); if (f) f.focus(); return; }
  if (ds.libtmdbclear) {
    const answer = await libAdmin("api/admin/library/settings", { tmdb_key: "" }, t);
    if (answer && answer.ok) { toast("清掉了 TMDB 的密钥：不再查 TMDB"); lib.tmdbForm = false; loadLib(true); }
    return;
  }
  if (ds.librefresh) {
    t.textContent = "正在查…";
    const answer = await libMetaCall("api/admin/library/meta/refresh", { key: ds.librefresh }, t);
    if (answer && answer.ok) toast(answer.meta && answer.meta.state === "matched" ? "从" + libSrc(answer.meta) + "取到了「" + answer.meta.title + "」的资料" : (libTmdb() ? "豆瓣和 TMDB 上都" : "豆瓣上") + "没找到有把握的条目，可以手动匹配");
    else renderLib();
    return;
  }
  if (ds.libonline) {
    const answer = await libAdmin("api/admin/library/settings", { online: ds.libonline === "1" }, t);
    if (answer && answer.ok) { toast(answer.online ? "在线资料开了：后台慢慢从豆瓣取" : "在线资料关了：不再往豆瓣" + (libTmdb() ? "和 TMDB" : "") + "发请求"); loadLib(true); }
    return;
  }
  if (ds.libfull !== undefined) {
    const gb = Number(ds.libfull);
    // 换成「关」会删掉已经缓存的：两步，4 秒内再按一下才关。
    if (gb === 0 && (libD().full_used || 0) > 0 && t.dataset.sure !== "1") {
      const was = t.textContent;
      t.dataset.sure = "1"; t.textContent = "确定关掉？已缓存的会删掉";
      setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = was; } }, 4000);
      return;
    }
    const answer = await libAdmin("api/admin/library/settings", { full_gb: gb }, t);
    if (answer && answer.ok) { toast(gb ? "边看边缓存：至多用 " + gb + " GB，正在看的前后一段下到这台电脑" : "边看边缓存关了，已经缓存的删掉了"); loadLib(true); }
    return;
  }
  if (ds.libkind) { lib.kind = ds.libkind; renderLib(); return; }
  if (ds.libdrive) { drive.open = !drive.open; renderLib(); if (drive.open) loadDrive(); return; }
  if (ds.drivecopy) { copyText(ds.drivecopy === "pw" ? drive.pw : drive.data.user); return; }
  if (ds.drivereveal) {
    const answer = await libAdmin("api/admin/clouddrive/reveal", {}, t);
    if (answer && answer.ok) { drive.pw = answer.password; renderLib(); setTimeout(() => { drive.pw = ""; renderLib(); }, 60000); }
    return;
  }
  if (ds.drvqr) { driveQr(ds.drvqr, "", t); return; }
  if (ds.drvbaidu) {
    drive.baidu = ds.drvbaidu === "1";
    if (!drive.baidu) { drive.baiduMount = ""; drive.tok = ""; }
    renderLib();
    const f = qs("#driveBaiduTok");
    if (f) f.focus();
    return;
  }
  if (ds.drvbaiduadd) { driveBaidu(t); return; }
  if (ds.drvre) {
    if (ds.drvre !== "baidu") { driveQr(ds.drvre, ds.m, t); return; }
    drive.baidu = true; drive.baiduMount = ds.m; renderLib();
    const f = qs("#driveBaiduTok");
    if (f) f.focus();
    return;
  }
  if (ds.drvscan) {
    const prevTotal = (lib.data && lib.data.total) || 0;
    const answer = await libAdmin("api/admin/clouddrive/rescan", {}, t);
    if (answer && answer.ok) libRescanAfter(prevTotal, answer);
    return;
  }
  if (ds.drvconn) {
    // 网盘组件丢掉这个网盘的会话、重新登录（会员升级后它还按以前的等级限速时用）；Cookie、令牌不动。
    const answer = await libAdmin("api/admin/clouddrive/storages/reconnect", { mount_path: ds.drvconn }, t);
    if (answer && answer.ok) {
      const name = ds.drvconn.replace(/^\//, "");
      toast(answer.state === "ok" ? "「" + name + "」重新连接好了" : "「" + name + "」" + answer.label + (answer.reason ? "：" + answer.reason : ""), answer.state !== "ok");
      loadDriveList();
    }
    return;
  }
  if (ds.drvdel) {
    // 两步：4 秒内再点一下才删。只是从网盘组件里去掉，网盘里的文件不动。
    if (t.dataset.sure !== "1") { t.dataset.sure = "1"; t.textContent = "确定删除？"; setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "删除"; } }, 4000); return; }
    const answer = await libAdmin("api/admin/clouddrive/storages/delete", { mount_path: ds.drvdel }, t);
    if (answer && answer.ok) { toast("删掉了「" + ds.drvdel.replace(/^\//, "") + "」（网盘里的文件不动）"); loadDriveList(); loadLib(true); }
    return;
  }
  if (ds.drive) {
    const what = ds.drive;
    if (what === "disable" && t.dataset.sure !== "1") {
      t.dataset.sure = "1"; t.textContent = "确定停用？片库里的「网盘」会去掉";
      setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "停用"; } }, 4000);
      return;
    }
    const answer = await driveCall({ action: what, mirror: drive.mirror.trim() }, t);
    if (!answer || !answer.ok) return;
    if (what === "check") toast(answer.update ? "有新版 OpenList " + answer.latest : "OpenList " + answer.current + " 已是最新");
    if (what === "disable") { toast("网盘组件停用了"); drive.pw = ""; loadLib(true); }
    if (what === "repair") toast("改回来了，正在重新扫描");
    if (what === "repair" && drive.data.source) libAdmin("api/admin/library/scan", { id: drive.data.source.id }, t);
    renderLib();
    loadDrive();
    return;
  }
  if (ds.libdirs) {
    if (lib.dirPick && lib.dirPick.sid === ds.libdirs) { lib.dirPick = null; renderLib(); }
    else { lib.dirPick = null; loadLibDirs(ds.libdirs, ""); }
    return;
  }
  if (ds.ldpnav !== undefined && lib.dirPick) { loadLibDirs(lib.dirPick.sid, ds.ldpnav); return; }
  if (ds.ldpuncheck && lib.dirPick) { lib.dirPick.selected.delete(ds.ldpuncheck); renderLib(); return; }
  if (ds.ldpclear && lib.dirPick) { lib.dirPick.selected.clear(); renderLib(); return; }
  if (ds.ldpx) { lib.dirPick = null; renderLib(); return; }
  if (ds.ldpsave && lib.dirPick && !lib.dirPick.saving) {
    const dp = lib.dirPick;
    dp.saving = true; renderLib();
    const answer = await libAdmin("api/admin/library/paths", { id: dp.sid, paths: [...dp.selected] }, t);
    dp.saving = false;
    if (answer && answer.ok) {
      toast(answer.paths && answer.paths.length ? "已保存同步目录（" + answer.paths.length + " 个），正在重新扫描" : "已设为全盘同步，正在重新扫描");
      lib.dirPick = null;
      loadLib(true);
    } else { renderLib(); }
    return;
  }
  if (ds.libform) { lib.form = ds.libform === "1"; renderLib(); const f = qs("#libAdd input:not([type=hidden])"); if (f && lib.form) f.focus(); return; }
  if (ds.libscan) {
    const answer = await libAdmin("api/admin/library/scan", { id: ds.libscan }, t);
    if (answer && answer.ok) { toast("开始扫描"); loadLib(true); }
    return;
  }
  if (ds.libdel) {
    // 两步：先变成「确定删除？」，4 秒内再点一下才删（有的窗口里没有 confirm()）。
    if (t.dataset.sure !== "1") { t.dataset.sure = "1"; t.textContent = "确定删除？"; setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "删除"; } }, 4000); return; }
    const answer = await libAdmin("api/admin/library/delete", { id: ds.libdel }, t);
    if (answer && answer.ok) { toast("删掉了来源「" + answer.name + "」（文件本身不动）"); loadLib(true); loadHome(true); }
  }
});
$("libBox").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (event.target.id === "libMatch") { libSearch(new FormData(event.target).get("q") || ""); return; }
  if (event.target.id === "libAsg") { libAsgSubmit(event.target); return; }
  if (event.target.id === "libVadj") { libVadjSubmit(event.target); return; }
  if (event.target.id === "libTmdb") {
    // 密钥只发这一次，存在中转的 secrets/ 里；发完马上清掉输入框。
    const form = event.target, field = qs("input[name=tmdb]", form), btn = qs("button[type=submit]", form);
    const key = field.value.trim();
    if (!key) { field.focus(); return; }
    const answer = await libAdmin("api/admin/library/settings", { tmdb_key: key }, btn);
    field.value = "";
    if (answer && answer.ok) { toast("TMDB 的密钥存好了：豆瓣没对上的会再查 TMDB"); lib.tmdbForm = false; loadLib(true); }
    return;
  }
  const form = event.target, btn = qs("button[type=submit]", form);
  const body = Object.assign({ kind: lib.kind }, Object.fromEntries(new FormData(form)));
  btn.textContent = lib.kind === "webdav" ? "正在连网盘…" : "正在添加…";
  const answer = await libAdmin("api/admin/library", body, btn);
  btn.textContent = "添加";
  if (!answer || !answer.ok) return;
  form.reset();
  lib.form = false;
  toast("加好了「" + answer.source.name + "」，正在扫描");
  loadLib(true);
  setTimeout(() => loadHome(true), 4000);
});
$("libBox").addEventListener("input", (event) => {
  if (event.target.id === "driveMirror") { drive.mirror = event.target.value; return; }
  if (event.target.id === "driveBaiduTok") { drive.tok = event.target.value; return; }
  if (lib.match && event.target.closest("#libMatch")) { lib.match.q = event.target.value; return; }
  if (lib.asg && event.target.closest("#libAsg")) {
    const f = event.target;
    if (f.dataset.asgnum) lib.asg.num[f.dataset.asgnum] = f.value === "" ? "" : Number(f.value);
    else if (f.name === "asgshow") lib.asg.show = f.value;
    else if (f.name === "asgseason") lib.asg.season = f.value;
    lib.asg.error = "";
    libAsgRefresh();
    return;
  }
  if (lib.vadj && event.target.closest("#libVadj")) {
    const f = event.target;
    if (f.name === "vadjname") lib.vadj.name = f.value;
    else if (f.dataset.vadjren) lib.vadj.ren[f.dataset.vadjren] = f.value;
    return;
  }
  if (event.target.id !== "libQ") return;
  lib.q = event.target.value;
  if (event.isComposing || libComposing) return;
  if ($("libResults")) renderLibResults(); else renderLib();
});
$("libBox").addEventListener("compositionstart", (event) => {
  if (event.target.id === "libQ") libComposing = true;
});
$("libBox").addEventListener("compositionend", (event) => {
  if (event.target.id !== "libQ") return;
  libComposing = false;
  lib.q = event.target.value;
  if ($("libResults")) renderLibResults(); else renderLib();
});
$("libBox").addEventListener("change", (event) => {
  const id = event.target.id, v = event.target.value;
  if (lib.dirPick && event.target.dataset.ldpchk) {
    const p = event.target.dataset.ldpchk;
    if (event.target.checked) {
      for (const prev of [...lib.dirPick.selected]) { if (prev.startsWith(p + "/")) lib.dirPick.selected.delete(prev); }
      lib.dirPick.selected.add(p);
    } else {
      lib.dirPick.selected.delete(p);
    }
    renderLib();
    return;
  }
  if (lib.asg && event.target.dataset.asgon) {
    if (event.target.checked) lib.asg.on.add(event.target.dataset.asgon); else lib.asg.on.delete(event.target.dataset.asgon);
    libAsgRefresh();
    return;
  }
  if (lib.vadj && event.target.dataset.vadjto) {
    if (v) lib.vadj.to[event.target.dataset.vadjto] = v; else delete lib.vadj.to[event.target.dataset.vadjto];
    lib.vadj.error = "";
    renderLib();
    return;
  }
  if (id === "libSort") lib.sort = v;
  else if (id === "libGenre") lib.genre = v;
  else if (id === "libCountry") lib.country = v;
  else return;
  renderLib();
});

// ======================================================================= 片库 → 豆瓣（GET api/library/douban，libdouban.py）
// 豆瓣的榜单（电影、剧集、综艺 · 动画三组，每组几个）和每个人自己的「想看」。中转在后台慢慢取、存好（不登录豆瓣），
// 这一页只问正看着的那一个榜单（?list=），读存好的；还在取（loading）时过几秒再问。先有 50 部，最后「加载更多」让中转往后
// 再取一页（POST api/library/douban/more）。海报都经中转（api/library/douban/poster/<id>），页面从不直接连豆瓣。片库里
// 对上了的标「片库里有」，点了打开片库的详情页；别的点开是豆瓣的详情（#/lib/douban/<豆瓣 id>，dbDetailHTML），可以
// 「想看」（POST api/library/wish，只记在这台中转上），片库后来有了，首页多一排「想看的片子到了」。
// lists：各个榜单上次拿到的那一份（带片子的）；details：详情页的回答；lastIn：每组上次看的是哪个榜单。
const db = { data: null, busy: false, at: 0, tab: "movie_showing", timer: 0, polls: 0, failed: false, subjects: {},
             lists: {}, lastIn: {}, detail: "", details: {}, more: false, scroll: 0 };
async function loadDb(force, poll) {
  const want = db.tab;
  if (db.busy || (!force && db.data && Date.now() - db.at < 30000 && (want === "wish" || db.lists[want]))) return;
  db.busy = true;
  let answer;
  try { answer = await call("GET", "api/library/douban" + (want === "wish" ? "" : "?list=" + encodeURIComponent(want))); }
  catch (error) {
    db.busy = false;
    if (error instanceof SignedOut) { db.failed = true; renderDb(); } else toast("网络不通", true);
    return;
  }
  db.busy = false;
  db.at = Date.now();
  db.failed = false;
  if (answer.ok) {
    db.data = answer;
    for (const r of answer.lists) if (r.items) db.lists[r.name] = r;
  }
  renderDb();
  // 取的时候换了榜单：再取一次换过去的那个。
  if (want !== db.tab) { loadDb(true); return; }
  // 后台还在取（第一次打开、过了 6 小时、「加载更多」）：隔几秒再问，至多问 30 次。
  clearTimeout(db.timer);
  if (!poll) db.polls = 0;
  const row = answer.ok && answer.lists.find((r) => r.name === want);
  if (row && row.loading && db.polls++ < 30)
    db.timer = setTimeout(() => { if (route === "lib" && libTab === "douban" && db.tab === want) loadDb(true, true); }, 4000);
}
// 片库里的哪一部（libdouban 的 have：{item} 或 {show, season}）→ data-dbgo 的「i:<条目 id>」「s:<剧 id>:<第几季，0 是不限>」。
const dbGo = (h) => (h.item ? "i:" + h.item : "s:" + h.show + ":" + (h.season || 0));
// 一部豆瓣的片子：海报（经中转）、片名、年份、评分；点海报和片名：片库里有的打开片库的详情页，没有的打开豆瓣的详情。
// 下面一个按钮：「去片库看」或「想看」。wishView：「想看」列表里的。
function dbCard(c, wishView) {
  const sub = [c.year, c.rating ? "★ " + c.rating : "", c.type === "tv" ? "剧集" : ""].filter(Boolean).join(" · ");
  const badge = c.have ? `<span class="badge new">${wishView ? "片库里有了" : "片库里有"}</span>` : c.wished && !wishView ? '<span class="badge">想看</span>' : "";
  const go = c.have ? `<button class="ghost sm" data-dbgo="${esc(dbGo(c.have))}"${wishView ? ` data-dbseen="${esc(c.id)}"` : ""} data-k="dg-${esc(c.id)}">去片库看</button>` : "";
  const wish = wishView ? `<button class="ghost sm" data-dbwish="${esc(c.id)}" data-on="0" data-k="dw-${esc(c.id)}">不想看了</button>`
    : c.have ? "" : dbWishBtn(c, "ghost sm");
  const pan = isAdmin() && feedsOn() ? `<button class="ghost sm" data-db-pansou="${esc(c.title)}" data-k="dps-${esc(c.id)}">网盘找片</button>` : "";
  const open = c.have ? `data-dbgo="${esc(dbGo(c.have))}"${wishView ? ` data-dbseen="${esc(c.id)}"` : ""} aria-label="${esc(c.title)}，片库里有，打开"`
    : `data-dbopen="${esc(c.id)}" aria-label="${esc(c.title)}，豆瓣详情"`;
  return `<div class="card p dbc" title="${esc(c.info ? c.title + " · " + c.info : c.title)}"><button type="button" class="dbhit" ${open} data-k="do-${esc(c.id)}"><span class="art">${art(c.title, "p", { title: c.title, kick: "豆瓣" })}${imgTag(c.art)}${badge}</span>
    <span class="t">${esc(c.title)}</span><span class="s">${esc(sub)}</span></button><span class="dbacts">${go}${wish}${pan}</span></div>`;
}
const dbWishBtn = (c, cls) => `<button class="${cls}" data-dbwish="${esc(c.id)}" data-on="${c.wished ? "0" : "1"}" aria-pressed="${!!c.wished}" aria-label="${esc((c.wished ? "不想看了：" : "想看：") + c.title)}" data-k="dw-${esc(c.id)}">${ic(c.wished ? "check" : "plus", 14)}想看</button>`;
const dbGroupOf = (name) => { const r = db.data && db.data.lists.find((x) => x.name === name); return r ? r.group : ""; };
function renderDb() {
  if (route !== "lib" || libTab !== "douban") return;
  const box = $("dbBox"), d = db.data;
  if (db.detail) { dbRenderDetail(); return; }
  if (!d) { box.innerHTML = `<p class="hint">${db.failed ? "电脑客户端和家庭服务器才有，登录的家里人能看" : "正在加载…"}</p>`; return; }
  const k = focusKey();
  if (db.tab !== "wish" && !d.lists.some((r) => r.name === db.tab)) db.tab = d.lists[0].name;
  const group = db.tab === "wish" ? "wish" : dbGroupOf(db.tab);
  // 上面一排分组（电影、剧集、综艺 · 动画）和「想看」，下面一排是这一组的几个榜单。
  let o = `<div class="chips" role="group" aria-label="豆瓣榜单的分组">${(d.groups || []).map((g) => `<button type="button" data-dbgroup="${esc(g.id)}" aria-pressed="${g.id === group}" data-k="dgp-${esc(g.id)}">${esc(g.title)}</button>`).join("")}<button type="button" data-dbtab="wish" aria-pressed="${group === "wish"}" data-k="dt-wish">${ic("check", 16)}想看${d.wish.length ? `<em>${d.wish.length}</em>` : ""}</button></div>`;
  if (group !== "wish") o += `<div class="chips dbsub" role="group" aria-label="榜单">${d.lists.filter((r) => r.group === group).map((r) => `<button type="button" data-dbtab="${esc(r.name)}" aria-pressed="${r.name === db.tab}" data-k="dt-${esc(r.name)}">${esc(r.title)}</button>`).join("")}</div>`;
  const note = !d.online ? "片库的在线资料关着：不往豆瓣取新的（管理员在「我的片库」里能打开）" : d.blocked ? "豆瓣暂时不让查了，过一会儿再来" : "";
  if (db.tab === "wish") {
    o += `<p class="hint">只记在这台电脑（中转）上，不同步到豆瓣。片库里有了的，首页会提醒一次。</p>`;
    o += d.wish.length ? `<div class="pgrid dbgrid">${d.wish.map((c) => dbCard(c, true)).join("")}</div>`
      : `<div class="empty sm"><b>还没有想看的</b><p>在豆瓣榜单、详情和「喜欢这部的人也喜欢」里点「想看」</p></div>`;
  } else {
    const meta = d.lists.find((r) => r.name === db.tab), row = db.lists[db.tab];
    if (note) o += `<p class="hint">${esc(note)}</p>`;
    if (row && row.items.length) {
      const have = row.items.filter((c) => c.have).length;
      o += `<p class="hint">来自豆瓣${meta.at ? " · " + ago(meta.at) + "更新" : ""} · ${row.items.length} 部${have ? " · 片库里有 " + have + " 部" : ""}</p>`;
      o += `<div class="pgrid dbgrid">${row.items.map((c) => dbCard(c)).join("")}</div>`;
      // 还有往后的：「加载更多」（中转在后台取下一页，取好了这里接着长）。
      if (meta.more) o += `<div class="bsmore"><button class="ghost" data-dbpage="${esc(db.tab)}" data-k="dm-${esc(db.tab)}"${meta.loading ? " disabled" : ""}>${meta.loading ? "正在加载…" : "加载更多"}</button></div>`;
    } else o += `<p class="hint">${!row || meta.loading ? (note && !meta.loading ? "" : "正在从豆瓣取，稍等…") : note ? "" : "这个榜单还没取到，过一会儿再来"}</p>`;
  }
  box.innerHTML = o;
  restoreFocus(k);
}
async function dbPage(name, btn) {
  btn.disabled = true;
  btn.textContent = "正在加载…";
  let answer;
  try { answer = await call("POST", "api/library/douban/more", { list: name }); }
  catch (error) { if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); renderDb(); return; }
  if (!answer.ok) toast(answer.error || "没成功", true);
  else if (!answer.queued) toast("这个榜单没有更多了");
  loadDb(true);
}
$("dbBox").addEventListener("click", (event) => {
  const t = event.target.closest("button");
  if (!t) return;
  const ds = t.dataset;
  if (ds.dbgroup) {
    const first = db.data.lists.find((r) => r.group === ds.dbgroup);
    db.tab = db.lastIn[ds.dbgroup] || (first ? first.name : db.tab);
    renderDb(); loadDb(false); return;
  }
  if (ds.dbtab) {
    if (ds.dbtab === db.tab) return;
    db.tab = ds.dbtab;
    if (db.tab !== "wish") db.lastIn[dbGroupOf(db.tab)] = db.tab;
    renderDb();
    loadDb(db.tab === "wish");                    // 「片库里有了」要新的
    return;
  }
  if (ds.dbpage) { dbPage(ds.dbpage, t); return; }
  if (ds.dbback) { location.hash = "#/lib/douban"; return; }
  if (ds.dbmore) { db.more = !db.more; renderDb(); }
});
// 地址 #/lib/douban/<豆瓣 id> 是豆瓣的详情（libNav 叫这里）：进去时记下列表滚到哪儿，回来时滚回去、焦点回到那张海报上。
function dbRoute() {
  const id = routeParts()[2] || "";
  const did = /^\d{1,12}$/.test(id) ? id : "";
  if (did === db.detail) { renderDb(); if (did) dbLoadDetail(did); else loadDb(false); return; }
  const back = db.detail && !did ? db.detail : "";
  if (did && !db.detail) db.scroll = $("main").scrollTop;
  db.detail = did;
  db.more = false;
  renderDb();
  if (did) { $("main").scrollTop = 0; dbLoadDetail(did); return; }
  $("main").scrollTop = db.scroll || 0;
  const c = back && qs(`#dbBox [data-k="do-${CSS.escape(back)}"]`);
  if (c) c.focus({ preventScroll: true });
  loadDb(false);
}
// ---- 豆瓣的详情（GET api/library/douban/detail/<id>）：中转有存好的马上给，没有时先给榜单里已经知道的几样（片名、年份、
// 评分、海报），后台取完整的，这里隔 4 秒再问（至多 8 次）。下面是短评和推荐（libMoreHTML）。
async function dbLoadDetail(did, tries = 0) {
  const a = db.details[did];
  if (a && (a.busy || (a.state === "ready" && !tries))) return;
  db.details[did] = Object.assign(a || {}, { busy: true });
  let answer;
  try { answer = await call("GET", "api/library/douban/detail/" + did); }
  catch (error) { answer = { ok: false }; }
  const cur = db.details[did];
  cur.busy = false;
  if (answer.ok) Object.assign(cur, { state: answer.state, detail: answer.detail || cur.detail || null });
  else cur.state = "none";
  const here = () => route === "lib" && libTab === "douban" && db.detail === did;
  // 豆瓣的请求排着队（海报、榜单的下一页），慢的时候要一两分钟：至多问 30 次。
  if (cur.state === "loading" && tries < 30) setTimeout(() => { if (here()) dbLoadDetail(did, tries + 1); }, 4000);
  if (here()) renderDb();
}
// 评分人数：「27.4 万人评价」「1234 人评价」。
const dbVotes = (n) => (n >= 10000 ? (Math.round(n / 1000) / 10) + " 万" : String(n)) + " 人评价";
function dbRenderDetail() {
  const box = $("dbBox"), did = db.detail, a = db.details[did], d = a && a.detail;
  const k = focusKey();
  const meta = db.data && db.data.lists.find((r) => r.name === db.tab);
  let o = `<div class="lshow"><button class="ghost sm" data-dbback="1" data-k="dback">${ic("back", 16)}${esc(db.tab === "wish" ? "想看" : meta ? meta.title : "豆瓣")}</button></div>`;
  if (!d) {
    o += `<p class="hint">${!a || a.busy || a.state === "loading" ? "正在从豆瓣取…" : "这一部的豆瓣资料没取到，过一会儿再来"}</p>`;
  } else {
    const kind = d.type === "tv" ? (d.episodes ? d.episodes + " 集" : "剧集") : "";
    const len = (d.durations || [])[0] ? (d.type === "tv" ? "单集 " : "") + d.durations[0] : "";
    const facts = [d.year ? esc(d.year) : "", d.rating ? `<b class="lrate">豆瓣 ${esc(d.rating)}</b>` + (d.votes ? `<span class="lvotes">${esc(dbVotes(d.votes))}</span>` : "") : "",
      esc((d.genres || []).join(" / ")), esc((d.countries || []).slice(0, 3).join(" / ")), esc(kind), esc(len)].filter(Boolean);
    const people = (label, list) => list && list.length ? `<p class="lppl"><span>${label}</span>${esc(list.join(" / "))}</p>` : "";
    const acts = (d.have ? `<button class="btn pri sm" data-dbgo="${esc(dbGo(d.have))}" data-k="dg-${esc(did)}">${ic("play", 16)}去片库看</button>`
      : dbWishBtn(d, "btn sm" + (d.wished ? "" : " pri")))
      + (feedsOn()
        ? (isAdmin()
          ? `<button class="btn sm" data-db-pansou="${esc(d.title)}" data-k="dp-${esc(did)}">${ic("search", 16)}网盘找片</button>`
          : `<button class="btn sm" data-dbpan="${esc(d.title)}" data-k="dp-${esc(did)}">${ic("search", 16)}搜网盘资源</button>`)
        : "");
    const state = a.state === "loading" ? "正在从豆瓣取详细资料…" : a.state === "none" && !d.plot ? "豆瓣的详细资料没取到，过一会儿再来" : "";
    o += infoHTML({ title: d.title, art: d.art, orig: d.original && d.original !== d.title ? d.original : "", facts,
                    people: people("导演", d.directors) + people("主演", (d.actors || []).slice(0, 6))
                      + people(d.type === "tv" ? "首播" : "上映", d.pubdate) + people("又名", (d.aka || []).slice(0, 4)),
                    plot: d.plot || "", more: db.more, moreKey: "dbmore", state, acts });
    o += libMoreHTML(did);
  }
  setKeepImgs(box, o);
  // 简介没被折起来（三行放得下）就不要「展开」。
  const plotP = qs("#dbBox .lplot"), plotB = qs("#dbBox [data-dbmore]");
  if (plotP && plotB && !db.more && plotP.scrollHeight <= plotP.clientHeight + 1) plotB.hidden = true;
  restoreFocus(k);
}
// 打开片库里的那一部（豆瓣页、详情页的推荐、首页「想看的到了」）：go 是 dbGo 的；seen 是「想看的到了」的豆瓣 id
// （点开了就不再提醒）。
function libGo(go, seen) {
  const [kind, id, n] = go.split(":");
  lib.show = kind === "s" ? id : ""; lib.item = kind === "i" ? id : ""; lib.season = Number(n) || 0;
  lib.match = null; lib.more = false; lib.going = true; lib.at = 0;
  libPreread(kind === "i" ? { id } : { show: id });
  if (seen) call("POST", "api/library/wish", { id: seen, seen: true }).then(() => loadHome(true)).catch(() => {});
  if (route === "lib" && libTab === "local") { renderLib(); loadLib(true); $("main").scrollTop = 0; }
  else location.hash = "#/lib/local";
}
async function dbWish(id, on, btn) {
  btn.disabled = true;
  let answer;
  try { answer = await call("POST", "api/library/wish", { id, on }); }
  catch (error) { btn.disabled = false; if (error instanceof SignedOut) signedOut(); else toast("网络不通", true); return; }
  btn.disabled = false;
  if (!answer.ok) { toast(answer.error || "没成功", true); return; }
  toast(on ? "加进了「想看」：片库里有了会在首页提醒" : "从「想看」里拿掉了");
  const mark = (c) => { if (c && c.id === id) { if (on) c.wished = true; else delete c.wished; } };
  for (const r of Object.values(db.lists)) r.items.forEach(mark);
  if (db.data && answer.wish) db.data.wish = answer.wish;
  for (const s of Object.values(db.subjects)) (s.recs || []).forEach(mark);
  for (const a of Object.values(db.details)) mark(a.detail);
  renderDb();
  renderLib();
}
// ---- 片库详情页、豆瓣详情下面的豆瓣短评和「喜欢这部的人也喜欢」（GET api/library/douban/subject/<豆瓣 id>）：详情页
// 画好以后再取；中转有存好的马上给，没有就在后台取（state loading，过 5 秒再问，至多 6 次）；取不到（none）不显示这一块。
function libDoubanId(o) {
  const m = o && o.meta && o.meta.state === "matched" ? o.meta : null;
  return m && m.src !== "tmdb" && m.id ? String(m.id) : "";
}
// 现在打开着的详情页对上的豆瓣 id（好几季的剧是看着的那一季）；不在详情页 ""。
function libDetailDid() {
  const d = lib.data;
  if (!d) return "";
  const show = lib.show && d.shows.find((s) => s.id === lib.show);
  if (show) return libDoubanId(show.season_rows && show.season_rows.length ? libSeason(show) : show);
  const item = lib.item && (d.movies.find((c) => c.id === lib.item) || d.videos.find((c) => c.id === lib.item));
  return item ? libDoubanId(item) : "";
}
async function dbSubject(did, tries = 0) {
  const s = db.subjects[did] || (db.subjects[did] = { state: "loading", comments: [], recs: [] });
  if (s.busy || s.state !== "loading") return;
  s.busy = true;
  let answer;
  try { answer = await call("GET", "api/library/douban/subject/" + did); }
  catch (error) { answer = { ok: false }; }
  s.busy = false;
  if (answer.ok) Object.assign(s, { state: answer.state, comments: answer.comments || [], recs: answer.recs || [] });
  else s.state = "none";
  // 在片库的详情页上，或者在豆瓣的详情上。
  const onLib = () => route === "lib" && libTab === "local" && libDetailDid() === did;
  const onDb = () => route === "lib" && libTab === "douban" && db.detail === did;
  if (s.state === "loading") {
    if (tries >= 5) s.state = "none";
    else setTimeout(() => { if (onLib() || onDb()) dbSubject(did, tries + 1); else delete db.subjects[did]; }, 5000);
  }
  if (s.state !== "ready") return;
  if (onDb()) renderDb();
  // 正在填匹配的小框时不重画（会打断输入）；下次重画时就有了。
  else if (onLib() && !(qs("#libMatch") && qs("#libMatch").contains(document.activeElement))) renderLib();
}
const dbStars = (n) => (n ? `<span class="dbstar" role="img" aria-label="${n} 星">${"★".repeat(n)}${"☆".repeat(5 - n)}</span>` : "");
function dbComment(c) {
  return `<div class="dbcmt"><p class="dbcmh"><b>${esc(c.author)}</b>${dbStars(c.stars)}<small>${esc([c.date, c.votes ? c.votes + " 人觉得有用" : ""].filter(Boolean).join(" · "))}</small></p><p class="dbcmx">${esc(c.text)}</p></div>`;
}
// link：片库的详情页上，第一段的标题旁边放一个「豆瓣详情 ›」。
function libMoreHTML(did, link) {
  if (!did) return "";
  const s = db.subjects[did];
  if (!s) { setTimeout(() => dbSubject(did), 0); return ""; }
  if (s.state !== "ready") return "";
  let o = "", more = link ? `<a class="more" href="#/lib/douban/${esc(did)}" data-k="dlink-${esc(did)}">豆瓣详情 ›</a>` : "";
  if (s.comments.length) { o += `<section class="dbsec dbcm" aria-label="豆瓣短评"><div class="h2"><h2>豆瓣短评</h2><small>热门</small>${more}</div>${s.comments.map(dbComment).join("")}</section>`; more = ""; }
  if (s.recs.length) o += `<section class="dbsec" aria-label="喜欢这部的人也喜欢"><div class="h2"><h2>喜欢这部的人也喜欢</h2><small>豆瓣</small>${more}</div><div class="pgrid dbgrid">${s.recs.map((c) => dbCard(c)).join("")}</div></section>`;
  return o;
}

// ======================================================================= 首页（/api/home）

// 页面上的节目：data-play / data-pick 指到这里（id → {title, subtitle, play}）。
const ITEMS = {};
function reg(item) { ITEMS[item.id] = item; return item.id; }
const pbar = (p) => p > 0 ? `<span class="pbar"><i style="width:${(Math.min(1, p) * 100).toFixed(1)}%"></i></span>` : "";
function splitHTML(id, label, small) {
  const to = currentTarget();
  return `<span class="split"><button class="btn pri" data-play="${esc(id)}">${ic("play", 17)}${esc(label)}${small ? ` <small>${esc(small)}</small>` : ""}</button><button class="btn pri caret" data-pick="${esc(id)}" aria-label="选择播放到哪里（现在是 ${esc(to ? targetName(to) : "还没选")}）">${ic("down", 17)}</button></span>`;
}
function itemArt(x, ratio, opt) {
  const r = ratio || (x.art && x.art.ratio === "poster" ? "p" : "w");
  return art(x.title || "?", r, opt || {}) + imgTag(x.art && x.art.url);
}
function left(p) {
  if (!p || !p.duration) return "";
  const m = Math.max(1, Math.round((p.duration - p.position) / 60));
  return "还剩 " + m + " 分钟";
}
const CONT_SRC_BADGE = {
  youku: ["youku", "优酷"],
  qq: ["qq", "腾讯"],
  iqiyi: ["iqiyi", "爱奇艺"],
  mgtv: ["mgtv", "芒果 TV"],
  bilibili: ["bili", "B 站"],
  youtube: ["yt", "YouTube"],
  library: ["lib", "片库"],
  web: ["web", "网址"],
};
function cardContinue(x) {
  const id = reg(x);
  const p = x.progress || {};
  const sb = CONT_SRC_BADGE[x.source];
  const badge = sb ? `<span class="srcbadge ${sb[0]}">${sb[1]}</span>` : "";
  return `<button class="card" data-play="${esc(id)}" data-k="c-${esc(id)}" aria-label="继续播放 ${esc(x.title)}"><span class="art">${itemArt(x, "w")}${badge}${pbar(p.duration ? p.position / p.duration : 0)}</span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc([x.subtitle, left(p), p.device].filter(Boolean).join(" · "))}</span></button>`;
}
function cardLive(x) {
  const id = reg(x);
  const c = x.channel || {};
  const l = x.live;
  const now = Date.now() / 1000;
  const pct = l && l.start && l.end ? (now - l.start) / (l.end - l.start) : 0;
  const logo = `<span class="logo-on ${c.logo ? "img" : ""}">${badgeSVG(c.name || x.title)}${c.logo ? `<img src="${esc(c.logo)}" alt="" loading="lazy" style="position:absolute;inset:4px;margin:auto">` : ""}</span>`;
  return `<button class="card" data-play="${esc(id)}" data-k="l-${esc(id)}" aria-label="播放 ${esc(c.name || x.title)}${l && l.title ? "，正在播 " + esc(l.title) : ""}"><span class="art">${itemArt(x, "w", { motif: 2 })}<span class="badge live">直播</span>${x.on_tv ? `<span class="badge r">${esc(deviceName())}在播</span>` : ""}${logo}${pbar(pct)}</span>
    <span class="t">${esc(l && l.title ? l.title : c.name || x.title)}</span><span class="s">${esc(c.name || "")}${l && l.start ? " · " + hm(l.start) + "–" + hm(l.end) : ""}</span>${l && l.next_title ? `<span class="s2">接下来 ${hm(l.next_start)} ${esc(l.next_title)}</span>` : ""}</button>`;
}
function cardVideo(x) {
  const id = reg(x);
  const cr = x.creator || {};
  const face = cr.face ? `<img src="${esc(cr.face)}" alt="" loading="lazy">` : avatarSVG(cr.name || "?", 20);
  return `<button class="card" data-play="${esc(id)}" data-k="v-${esc(id)}" aria-label="播放 ${esc(x.title)}"><span class="art">${itemArt(x, "w")}${x.duration ? `<span class="badge r b num">${clock(x.duration)}</span>` : ""}${x.new ? '<span class="badge new">新</span>' : ""}</span>
    <span class="t">${esc(x.title)}</span><span class="who">${face}<span class="s">${esc(cr.name || x.subtitle || "")}${x.pubdate ? " · " + ago(x.pubdate) : ""}</span></span></button>`;
}
function cardLib(x) {
  const id = reg(x);
  const p = x.play || {};
  return `<button class="card p${p.playable === false ? " dead" : ""}" data-play="${esc(id)}" data-k="lib-${esc(id)}" aria-label="播放 ${esc(x.title)}"><span class="art">${art(x.title, "p", { title: x.title, kick: "片库" })}${imgTag(x.art && x.art.url)}${p.playable === false ? '<span class="badge">放不了</span>' : ""}</span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc(x.subtitle || "")}</span></button>`;
}
function cardWish(x) {
  return `<button class="card p" data-dbgo="${esc(dbGo(x.have))}" data-dbseen="${esc(x.wish)}" data-k="wish-${esc(x.wish)}" aria-label="${esc(x.title)}，想看的到了，打开"><span class="art">${art(x.title, "p", { title: x.title, kick: "想看" })}${imgTag(x.art && x.art.url)}<span class="badge new">到了</span></span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc(x.subtitle || "")}</span></button>`;
}
function cardSeries(x) {
  const id = reg(x);
  const s = x.series || {};
  // 进度是统一的（detail.py）：和剧集海报墙、资料页一样。点开是这部剧的资料页。
  const badge = s.done ? '<span class="badge">看完了</span>' : s.fresh ? '<span class="badge new">新加</span>' : s.new ? '<span class="badge new">更新</span>' : `<span class="badge new">第 ${s.episode} 集</span>`;
  return `<button class="card p" data-series="${esc(s.id)}" data-k="s-${esc(id)}" aria-label="${esc(x.title)}，${esc(x.subtitle || "")}"><span class="art">${art(x.title, "p", { title: x.title, kick: siteTag(x.source) })}${imgTag(x.art && x.art.url)}${badge}${!s.fresh && !s.done && s.total ? pbar(seriesPct({ total: s.total, watched: s.watched, position: s.position, duration: 0 })) : ""}</span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc(x.subtitle || "")}</span></button>`;
}
// 一排货架。all：「全部 ›」打开的弹窗（SHELF 里的键）；没有 all 时 more 是跳到别的页的链接。pre：标题和货架之间的一行
// （「关注的更新」的头像筛选）。货架两头的箭头只给鼠标（不能聚焦，键盘照旧用方向键），滚到头的那一边藏起来。
const shelf = (title, sub, inner, more, moreT, all, pre, tools) => `<section aria-label="${esc(title)}"><div class="h2"><h2>${esc(title)}</h2>${sub ? `<small>${esc(sub)}</small>` : ""}${tools || ""}${all ? `<button class="more" data-all="${esc(all)}" data-k="all-${esc(all)}" aria-label="${esc(title)}：全部">全部 ›</button>` : more ? `<a class="more" href="${more}">${esc(moreT || "全部")} ›</a>` : ""}</div>${pre || ""}<div class="sbox"><div class="shelf">${inner}</div><span class="sarr l" data-sarr="-1" aria-hidden="true">${ic("back", 22)}</span><span class="sarr r" data-sarr="1" aria-hidden="true">${ic("fwd", 22)}</span></div></section>`;
const banner = (kind, t, p, btn, href) => `<div class="banner ${kind}" role="note"><span class="ico">${ic(kind === "warn" ? "warn" : "info", 22)}</span><div><b>${esc(t)}</b><p>${esc(p)}</p></div>${btn ? `<a class="btn sm" href="${href}">${esc(btn)}</a>` : ""}</div>`;

// ---- 大图的图：先按真实尺寸量一下（B 站图床要 s=h：只限宽、不放大；YouTube 要最大的 maxresdefault），
// 够铺满这块大图（宽图、宽度至少是大图的 85%，高分屏是 100%）就铺满；不够就把同一张图放大、模糊、调暗当底色，
// 清楚的原图作为一张海报（竖图按原比例，横图 16:9）放在右边，标题和按钮在左边。量好以前只有深色底，不闪占位图。
const heroImgs = {};       // art.url → {state: "loading" | "ok" | "bad", src, w, h, shown}
function heroProbe(url) {
  if (heroImgs[url]) return heroImgs[url];
  const rec = heroImgs[url] = { state: "loading" };
  const big = heroSrc(url, location.href), list = big !== url ? [big, url] : [url];
  const next = () => {
    const src = list.shift(), img = new Image();
    img.decoding = "async";
    img.onload = () => { Object.assign(rec, { state: "ok", src, w: img.naturalWidth, h: img.naturalHeight }); heroLoaded(); };
    img.onerror = () => { if (list.length) next(); else { rec.state = "bad"; heroLoaded(); } };
    img.src = src;
  };
  next();
  return rec;
}
function heroLoaded() { if (route === "home" && homeData) renderHome(); }
function heroFill(rec) {
  return heroFits(rec.w, rec.h, (qs("#homeBody .hero") || {}).clientWidth || innerWidth, devicePixelRatio);
}
// onWall：大图后面垫着壁纸时，节目自己的图一律作为海报放在右边（不铺满、不模糊当底），露出壁纸。
function heroLook(url, onWall, preferFull) {
  const none = { cls: "", bg: "", poster: "" };
  if (!url) return none;
  const rec = heroProbe(url);
  if (rec.state === "loading") return { cls: " wait", bg: "", poster: "" };
  if (rec.state !== "ok") return none;
  const fresh = !rec.shown ? " in" : "";
  rec.shown = true;
  const src = esc(rec.src);
  if (!onWall && (heroFill(rec) || (preferFull && rec.w >= 480 && rec.h > 0 && rec.w / rec.h >= 1.25))) {
    return { cls: fresh, bg: `<img class="fill" src="${src}" alt="" decoding="async">`, poster: "" };
  }
  const tall = rec.h > rec.w;
  // 海报最多放大到原图的 1.6 倍（再大就糊了），也不超过右边那块地方。
  const hmax = Math.round((tall ? rec.h : rec.w * 9 / 16) * 1.6);
  return { cls: " soft" + fresh, bg: onWall ? "" : `<img class="blur" src="${src}" alt="" decoding="async">`,
           poster: `<div class="hposter" aria-hidden="true"><img class="${tall ? "p" : "w"}" src="${src}" alt="" decoding="async" style="height:min(100%, ${hmax}px);aspect-ratio:${tall ? rec.w + " / " + rec.h : "16 / 9"}"></div>` };
}

function activeHeroList() {
  return pickHeroRecs(
    feedRows.bili_rec && feedRows.bili_rec.items,
    feedRows.yt_rec && feedRows.yt_rec.items,
    (homeData && homeData.hero) || []
  );
}
let heroAutoTimer = 0, heroHovering = false;
function scheduleHeroAuto(len) {
  clearInterval(heroAutoTimer);
  if (len <= 1) return;
  heroAutoTimer = setInterval(() => {
    if (route !== "home" || document.hidden || heroHovering) return;
    if ($("pcwin") && !$("pcwin").hidden && ($("pcwin").classList.contains("big") || pcIsFull())) return;
    const list = activeHeroList();
    if (list.length <= 1) return;
    heroIndex = (heroIndex + 1) % list.length;
    renderHome();
  }, 9000);
}
$("homeBody").addEventListener("mouseenter", (e) => { if (e.target.closest && e.target.closest(".hero")) heroHovering = true; }, true);
$("homeBody").addEventListener("mouseleave", (e) => { if (e.target.closest && e.target.closest(".hero")) heroHovering = false; }, true);

function heroHTML(list) {
  if (!list.length) return "";
  heroIndex = heroIndex % list.length;
  const h = list[heroIndex];
  const id = reg(h);
  const live = h.kind === "live";
  const c = h.channel || {};
  const title = live ? (h.live && h.live.title ? h.live.title : c.name || h.title) : h.title;
  const meta = [];
  if (live) {
    // 大字是正在播的节目时小字写台名；没有节目单（大字已经是台名）时写分组，不把台名写两遍。
    meta.push(title !== (c.name || h.title) ? c.name || "" : c.group || "直播");
    if (h.live && h.live.start) meta.push(hm(h.live.start) + "–" + hm(h.live.end), "还有 " + Math.max(1, Math.round((h.live.end - Date.now() / 1000) / 60)) + " 分钟");
  } else if (h.kind === "series") {
    meta.push(siteTag(h.source), h.subtitle || "");
  } else {
    meta.push((h.creator && h.creator.name) || h.subtitle || "", siteTag(h.source));
    if (h.views) meta.push(fmtViews(h.views, h.source));
    if (h.duration) meta.push(clock(h.duration));
    if (h.heroRec && h.reason) meta.push(h.reason);
  }
  const syn = live ? (h.live && h.live.next_title ? "接下来 " + hm(h.live.next_start) + " 《" + h.live.next_title + "》" : "")
    : h.kind === "series" ? "每部剧是一个台，按顺序播，换台回来接着上次的地方。" : "";
  const L = [...title].length;
  const second = h.heroRec ? `<a class="btn" href="#/${h.source === "youtube" ? "yt" : "bili"}">更多${h.source === "youtube" ? " YouTube" : " B 站"}推荐</a>`
    : h.kind === "series" ? `<button class="btn" data-series="${esc(h.series.id)}">选集</button>`
    : live ? `<a class="btn" href="#/live">全部直播</a>` : `<a class="btn" href="#/up">UP 主</a>`;
  const W = (h.heroRec && h.art && h.art.url) ? null : (wallOn() ? wall : null);
  const look = heroLook(h.art && h.art.url, !!W, !!h.heroRec);
  if (list.length > 1) {
    const nxt = list[(heroIndex + 1) % list.length];
    if (nxt && nxt.art && nxt.art.url) heroProbe(nxt.art.url);
  }
  const wbg = W ? `<img class="wimg${W.fresh ? " in" : ""}" src="${esc(W.url)}" alt="" decoding="async">` : "";
  // 仓库没写许可证：一直写明出处（主题和文件名），旁边是「换一张」。
  const wbar = W ? `<div class="wbar"><span class="wcr" title="${esc(W.credit + " · " + W.theme + "/" + W.name)}">${esc(W.credit)}<span aria-hidden="true"> · </span>${esc(W.theme)} / ${esc(W.name)}</span><button class="wnext" data-wall-next data-k="wall-next" aria-label="换一张壁纸">${ic("r30", 14)}换一张</button></div>` : "";
  if (W) W.fresh = false;
  return `<section class="hero dk${look.cls}${W ? " wall" : ""}" aria-label="推荐"><div class="bg">${W ? wbg : art(title, "w", { motif: live ? 2 : h.kind === "series" ? 1 : 0 }) + look.bg}</div><div class="shade"></div>${look.poster}${wbar}
    <div class="copy"><div class="kicker">${live ? '<span class="badge live">直播</span>' : ""}${esc(h.kicker || "")}</div>
      <div class="tart${L > 12 ? " xs" : L > 6 ? " sm" : ""}" style="--h:${hsh(title) % 360}" role="heading" aria-level="2">${esc(title)}</div>
      <div class="meta">${meta.filter(Boolean).map(esc).join('<span aria-hidden="true">·</span>')}</div>${syn ? `<p class="syn">${esc(syn)}</p>` : ""}
      <div class="actions">${splitHTML(id, h.button || "播放", currentTarget() ? (currentTarget() === PC ? "在电脑上" : "到" + targetName(currentTarget())) : "")}${second}</div></div>
    ${list.length > 1 ? `<div class="hnav"><button class="iconbtn" data-hero="-1" aria-label="上一个">${ic("back", 18)}</button>${list.map((_, i) => `<button class="dotb" data-hero-i="${i}" aria-label="第 ${i + 1} 个" ${i === heroIndex ? 'aria-current="true"' : ""}></button>`).join("")}<button class="iconbtn" data-hero="1" aria-label="下一个">${ic("fwd", 18)}</button></div>` : ""}</section>`;
}

function renderHome() {
  const box = $("homeBody");
  if (!homeData) { box.innerHTML = `<div class="ph"><h1 class="lt">首页</h1></div><p class="hint">正在准备…</p>`; return; }
  if (!wallAsked && wallOn()) loadWall();
  const fk = focusKey();
  const scrolls = qsa("#homeBody .shelf").map((e) => e.scrollLeft);
  const H = activeHeroList();
  let o = heroHTML(H);
  scheduleHeroAuto(H.length);
  o += H.length ? '<div class="after">' : `<header class="ph"><h1 class="lt">首页</h1></header><div>`;
  if (data && !hasTv() && !isGuest()) {
    o += data.watch ? banner("info", "没有小电视也能用" + BRAND_ZH, "点任何节目都会在这台电脑上播放。以后买了小电视，输入屏幕上的绑定码就能「播放到」它。", "绑定小电视", "#/devices")
      : banner("info", "还没有小电视", liteText("noTvHint", "绑定以后，点任何节目都能播到它上面；订阅、剧集现在就可以先加。", EDITION), "绑定小电视", "#/devices");
  }
  if (data && data.youtube && data.youtube.state === "unreachable") o += banner("warn", "YouTube 暂时不可用", $("noticeText").textContent || "", "", "");
  if (data && data.youtube && data.youtube.state === "login") o += banner("warn", "YouTube 需要重新登录", ytLoginText(), isAdmin() && data.youtube.kind === "local" ? "去设置" : "", "#/settings/youtube");
  // 内容频道快捷栏：精简版没有的页和用户隐藏的频道自动隐藏。
  const qchips = [["movies", "电影", "series"], ["series", "剧集", "series"], ["anime", "动画", "star"],
                  ["live", "直播", "live"], ["videos", "视频", "up"], ["lib", "私人片库", "lib"]]
    .filter(([id]) => (id === "videos" || liteRoute(id, EDITION) === id) && (id === "lib" || !homeLayout.hiddenChannels.includes(id)));
  if (!isGuest()) o += `<div class="qchips" aria-label="内容频道">${qchips.map(([id, t, icn]) => `<a href="#/${id}">${ic(icn, 16)}<span>${t}</span></a>`).join("")}<button type="button" class="qchip-cfg" data-home-layout="1">${ic("sliders", 14)}<span>自定义首页</span></button></div>`;
  SHELF.continue = { title: "继续观看", items: () => homeData.continue, card: cardContinue };
  SHELF.live = { title: "直播 · 正在播", items: () => homeData.live_now, card: cardLive, link: ["#/live", "直播页"] };
  SHELF.creators = { title: "UP 主更新", items: () => homeData.creator_updates, card: cardVideo, link: ["#/up", "UP 主"] };
  SHELF.series = { title: "剧集追更", items: () => homeData.series_updates, card: cardSeries, link: ["#/series", "剧集"], poster: true };
  const shelfMap = {};
  if (homeData.continue.length) shelfMap.continue = shelf("继续观看", "在哪台上看的都算；电脑上的进度另记", homeData.continue.map(cardContinue).join(""), "", "", "continue");
  const L = homeData.library || {};
  if (!homeData.guest && L.enabled && (homeData.library_recent || []).length) {
    const libTools = `<a class="linkbtn" href="#/movies">电影</a><a class="linkbtn" href="#/series">剧集</a><a class="linkbtn" href="#/anime">动画</a><button type="button" class="linkbtn" data-libquick="folders">按文件夹</button>`;
    shelfMap.library = shelf("私人片库 · 影视精选", "网盘与本地收录，海报墙点播", homeData.library_recent.map(cardLib).join(""), "#/lib/local", "全部片库", "", "", libTools);
  } else if (!homeData.guest && L.enabled && !(homeData.library_recent || []).length) {
    shelfMap.library = shelf("私人片库", "", `<a class="card soon" href="#/lib/local"><span class="art"><span>${ic("lib", 30)}${L.admin ? "添加片库来源" : "还没有片库"}</span></span><span class="t">私人片库</span><span class="s">${L.admin ? "勾选网盘目录或电脑文件夹" : "请管理员添加"}</span></a>`);
  }
  if (homeData.live_now.length) shelfMap.live = shelf("直播 · 正在播", homeData.epg ? "节目信息来自节目单（EPG）" : "", homeData.live_now.map(cardLive).join(""), "", "", "live");
  if (!homeData.guest && favs.items.length) {
    SHELF.favs = { title: "我的收藏", items: () => favs.items, card: cardFeed, link: ["#/lib/favs", "全部收藏"] };
    shelfMap.favs = shelf("我的收藏", favs.items.length + " 个本地收藏", favs.items.slice(0, 16).map(cardFeed).join(""), "#/lib/favs", "全部收藏", "favs");
  }
  if (!homeData.guest && homeData.series_updates.length) shelfMap.series = shelf("剧集追更", "B 站与 YouTube 更新", homeData.series_updates.map(cardSeries).join(""), "#/series", "全部剧集", "series");
  shelfMap.feeds = feedShelves();
  let onbHTML = "";
  if (!homeData.guest) {
    const none = !homeData.creator_updates.length && !homeData.series_updates.length && data && !data.creators.length && !(data.series || []).length;
    if (none && !((homeData.library_recent || []).length)) {
      onbHTML = `<div class="h2"><h2>开始收集你爱看的</h2></div><div class="onb">
        <a href="#/search"><b>${ic("up")}订阅一个 UP 主</b><p>${esc(liteText("upCard", "B 站或 YouTube 的 UP 主，每个都变成一个台，新视频自动排上。", EDITION))}</p></a>
        ${liteRoute("series", EDITION) === "series" ? `<a href="#/series"><b>${ic("series")}加一部剧</b><p>番剧、多集视频、合集、播放列表都行，按顺序播，接着上次的地方。</p></a>` : ""}
        ${homeData.library && homeData.library.enabled ? `<a href="#/lib/local"><b>${ic("lib")}我的片库</b><p>网盘或电脑上的电影、剧集和家庭视频。</p></a>` : ""}</div>`;
    } else if (homeData.creator_updates.length) {
      shelfMap.creators = shelf("UP 主更新", homeData.creator_updates.length + " 个没看的视频", homeData.creator_updates.map(cardVideo).join(""), "", "", "creators");
    }
    if ((homeData.library_wished || []).length) shelfMap.wished = shelf("想看的片子到了", "豆瓣「想看」里的，片库里有了", homeData.library_wished.map(cardWish).join(""), "#/lib/douban", "想看");
    if ((webLib.items || []).length) shelfMap.weblib = shelf("私人网址片源", "手工收藏的影视网页与直链", webLib.items.slice(0, 12).map(webLibCard).join(""), "#/lib/web", "管理网址");
  }
  const hiddenSet = new Set(homeLayout.hiddenShelves);
  for (const id of homeLayout.order) {
    if (!hiddenSet.has(id) && shelfMap[id]) o += shelfMap[id];
  }
  if (onbHTML) o += onbHTML;
  const fullHtml = o + "</div>";
  if (box.dataset.homeSig === fullHtml && box.childElementCount) {
    ytPrefetchView();
    if (al && SHELF[al.key] && !al.paged) renderAll();
    return;
  }
  box.dataset.homeSig = fullHtml;
  setKeepImgs(box, fullHtml);
  qsa("#homeBody .shelf").forEach((e, i) => { if (scrolls[i] !== undefined) e.scrollLeft = scrolls[i]; shelfEdges(e); });
  restoreFocus(fk);
  ytPrefetchView();
  if (al && SHELF[al.key] && !al.paged) renderAll();
}

// ======================================================================= 货架：鼠标翻页、「全部」弹窗、按 UP 主筛选

// ---- 货架和大图的几个纯函数（tests/console_shelves_test.mjs 把这一段单独拿出来测） ----
// 首页大图：图够不够铺满。要是横图（宽高比至少 1.3），宽度至少是大图宽度的 85%（高分屏按 2 倍算时是 100%）。
function heroFits(w, h, heroW, dpr) {
  return w > 0 && h > 0 && w / h >= 1.3 && w >= heroW * Math.max(0.85, Math.min(dpr || 1, 2) * 0.5);
}
// 大图要的那张：本站缩略图代理的 B 站图换成 s=h（只限宽、图床不放大），YouTube 换成最大的 maxresdefault。
function heroSrc(url, base) {
  try {
    const u = new URL(url, base);
    if (!/\/api\/bili\/thumb$/.test(u.pathname)) return url;
    const raw = u.searchParams.get("u") || "";
    if (/^https:\/\/i\.ytimg\.com\/vi\/[\w-]{11}\/\w+\.jpg$/.test(raw)) u.searchParams.set("u", raw.replace(/\w+\.jpg$/, "maxresdefault.jpg"));
    else u.searchParams.set("s", "h");
    return "api/bili/thumb?" + u.searchParams;
  } catch (error) { return url; }
}
// 真的鼠标滚轮（不是触摸板）：按行滚的（deltaMode 1），或一格一格的整数大步、没有横向分量。触摸板的小步、
// 带横向的、按着 Shift 的都照浏览器自己的来。
function mouseWheel(e) {
  if (e.deltaX || !e.deltaY || e.shiftKey || e.ctrlKey || e.metaKey) return false;
  if (e.deltaMode === 1) return true;
  if (e.deltaMode !== 0) return false;
  const w = Math.abs(e.wheelDeltaY || 0);
  return (w >= 120 && w % 120 === 0) || (Number.isInteger(e.deltaY) && Math.abs(e.deltaY) >= 50);
}
// 滚轮这一下算几格（一格走一张卡片）。
function wheelNotches(e) {
  return Math.max(1, Math.round(Math.abs(e.deltaY) / (e.deltaMode === 1 ? 3 : 100)));
}
// 货架还能不能往 dir（1 右、-1 左）那边走（留 4px 的余量，滚到头时的小数像素不算）。
function shelfCan(left, scrollW, clientW, dir) {
  return dir > 0 ? left < scrollW - clientW - 4 : dir < 0 ? left > 4 : false;
}
// 「关注的更新」里一项是谁发的（网站 + UP 主 id；没有 id 时用名字）；按这个排出头像（新发的在前）、筛选。
const cfOf = (x) => (x.source || "bilibili") + ":" + ((x.creator && (x.creator.id || x.creator.name)) || x.subtitle || "");
function cfPeople(items) {
  const seen = new Map();
  for (const x of items || []) {
    const key = cfOf(x), cr = x.creator || {};
    if (!seen.has(key)) seen.set(key, { key, name: cr.name || x.subtitle || "?", face: cr.face || "", site: x.source || "bilibili" });
    else if (!seen.get(key).face && cr.face) seen.get(key).face = cr.face;
  }
  return [...seen.values()];
}
function cfFilter(items, key) { return key ? (items || []).filter((x) => cfOf(x) === key) : items || []; }
// ---- 货架和大图的纯函数到此

// ---- 「关注的更新」按 UP 主筛选：头像排成一行（新发视频的在前），点一个只看他的，再点一次或「全部」回来 ----
let cfKey = "";
const cfItems = (items) => cfFilter(items, cfKey);
function cfHTML(who) {
  if (who.length < 2) return "";
  return `<div class="cfil" role="group" aria-label="按 UP 主筛选"><button class="cfall" data-cf="" data-k="cf-" aria-pressed="${!cfKey}">全部</button>${who.slice(0, 40).map((c) =>
    `<button class="cav" data-cf="${esc(c.key)}" data-k="cf-${esc(c.key)}" aria-pressed="${cfKey === c.key}" title="${esc(c.name)}" aria-label="只看「${esc(c.name)}」（${siteTag(c.site)}）"><span class="face">${avatarSVG(c.name, 44)}${c.face ? `<img src="${esc(c.face)}" alt="" loading="lazy" decoding="async">` : ""}</span><i class="${c.site === "youtube" ? "yt" : "bl"}" aria-hidden="true"></i></button>`).join("")}</div>`;
}
function cfPick(key) {
  cfKey = cfKey === key ? "" : key;
  if (route === "home") renderHome();
  if (al && al.key === "updates") renderAll(true);
}

// ---- 横向货架：两头的箭头（鼠标移上去才出来，滚到头的那边不出），鼠标滚轮在货架上横着翻 ----
function shelfEdges(sh) {
  const box = sh.parentElement;
  if (!box || !box.classList.contains("sbox")) return;
  box.classList.toggle("can-l", shelfCan(sh.scrollLeft, sh.scrollWidth, sh.clientWidth, -1));
  box.classList.toggle("can-r", shelfCan(sh.scrollLeft, sh.scrollWidth, sh.clientWidth, 1));
  const art = sh.querySelector(".card .art");
  if (art) box.style.setProperty("--ay", Math.round(art.getBoundingClientRect().top - box.getBoundingClientRect().top + art.offsetHeight / 2) + "px");
  if (sh.scrollWidth - sh.scrollLeft - sh.clientWidth < 360) {
    const moreBtn = sh.querySelector("[data-feed-more]");
    if (moreBtn && !moreBtn.disabled && moreBtn.dataset.feedMore) loadFeedShelfMore(moreBtn.dataset.feedMore);
  }
}
// 一步走几张卡片：正好落在卡片的开头（货架有 scroll-snap，走半张会被弹回去）。
function shelfStep(sh) {
  const c = sh.querySelector(".card");
  const gap = parseFloat(getComputedStyle(sh).columnGap) || 24;
  return c ? c.offsetWidth + gap : 320;
}
function shelfGo(sh, delta) {
  const max = sh.scrollWidth - sh.clientWidth, now = performance.now();
  const from = sh._goAt && now - sh._goAt < 600 ? sh._goTo : sh.scrollLeft;
  sh._goTo = Math.max(0, Math.min(max, from + delta));
  sh._goAt = now;
  sh.scrollTo({ left: sh._goTo, behavior: RM.matches ? "auto" : "smooth" });
}
function shelfPage(sh, dir) {
  const step = shelfStep(sh);
  shelfGo(sh, dir * Math.max(step, Math.floor(sh.clientWidth * 0.8 / step) * step));
}
function refreshShelfEdges() {
  for (const sh of qsa("#homeBody .shelf")) shelfEdges(sh);
}
let shelfEdgeRaf = 0;
function refreshShelfEdgesSoon() {
  if (shelfEdgeRaf) return;
  shelfEdgeRaf = requestAnimationFrame(() => { shelfEdgeRaf = 0; refreshShelfEdges(); });
}
let edgeRaf = 0;
document.addEventListener("scroll", (event) => {
  const t = event.target;
  if (!t.classList || !t.classList.contains("shelf") || edgeRaf) return;
  edgeRaf = requestAnimationFrame(() => { edgeRaf = 0; shelfEdges(t); });
}, true);
addEventListener("resize", refreshShelfEdges);
$("view").addEventListener("transitionend", (event) => {
  if (event.target === $("view") && event.propertyName === "padding-right") refreshShelfEdges();
});
$("homeBody").addEventListener("click", (event) => {
  const q = event.target.closest("[data-libquick]");
  if (q) {
    lib.show = ""; lib.item = ""; lib.match = null; lib.view = q.dataset.libquick;
    if (lib.view === "recent") loadLibRecent(false);
    if (lib.view === "folders") loadLibBrowse(lib.browse.source, lib.browse.dir, lib.browse.sort);
    location.hash = "#/lib/local";
    return;
  }
  const a = event.target.closest("[data-sarr]");
  if (a) { const sh = a.parentElement.querySelector(".shelf"); if (sh) shelfPage(sh, Number(a.dataset.sarr)); return; }
  const all = event.target.closest("[data-all]");
  if (all) { openAll(all.dataset.all); return; }
  const ff = event.target.closest("[data-feed-fresh]");
  if (ff) { freshFeedRow(ff.dataset.feedFresh, ff); return; }
  const fm = event.target.closest("[data-feed-more]");
  if (fm) { loadFeedShelfMore(fm.dataset.feedMore); return; }
  const cf = event.target.closest("[data-cf]");
  if (cf) cfPick(cf.dataset.cf);
});
$("alFil").addEventListener("click", (event) => {
  const cf = event.target.closest("[data-cf]");
  if (!cf) return;
  const key = cf.dataset.cf, again = qs(`[data-cf="${CSS.escape(key)}"]`, $("alFil"));
  cfPick(key);
  const now = qs(`[data-cf="${CSS.escape(key)}"]`, $("alFil"));      // 重画过了：焦点放回点的那个
  if (now && now !== again) now.focus({ preventScroll: true });
});
// 一串滚轮（中间停不到 WHEEL_GAP_MS）归同一个：开始时指针在一排还能往那边走的货架上，这一串就横着翻它；
// 开始时是在滚页面，这一串就一直滚页面（页面往下滚时货架滑到指针底下，不会突然改成横着走）。货架走到头，
// 后面的滚轮还给页面。
const WHEEL_GAP_MS = 300;
let wheelAt = 0, wheelOwner = null;
$("homeBody").addEventListener("wheel", (e) => {
  const now = performance.now(), going = now - wheelAt < WHEEL_GAP_MS;
  wheelAt = now;
  const dir = Math.sign(e.deltaY);
  const can = (sh) => sh && sh.isConnected && shelfCan(sh.scrollLeft, sh.scrollWidth, sh.clientWidth, dir);
  if (!going) {
    const sh = e.target.closest && e.target.closest("#homeBody .shelf");
    wheelOwner = sh && mouseWheel(e) && can(sh) ? sh : null;
  }
  if (!wheelOwner) return;
  if (!mouseWheel(e) || !can(wheelOwner)) { wheelOwner = null; return; }
  e.preventDefault();
  shelfGo(wheelOwner, dir * wheelNotches(e) * shelfStep(wheelOwner));
}, { passive: false });

// ---- 「全部 ›」：一个大弹窗，这一排的全部节目排成网格；所有 B 站 / YouTube 排及 UP 主投稿支持「刷新」和滚到底自动加载更多 ----
// SHELF[键] = {title, items(), card, link: [地址, 字], poster, filter, paged, freshRow}；renderHome 每次重画时登记。
const SHELF = {};
let al = null;   // 开着的弹窗：{key, run, items, more, page, busy, done, error, paged, freshRow, polls, sig, space}
function allSay() {
  const box = $("alMore");
  if (!box || !al) return;
  const list = allList();
  if (al.busy) {
    box.innerHTML = `<span class="hint">正在加载更多…</span>`;
  } else if (al.error) {
    box.innerHTML = `<span class="hint bad">${esc(al.error)}</span> <button type="button" class="btn sm" id="alRetryBtn">重试</button>`;
  } else if (!al.done) {
    box.innerHTML = `<button type="button" class="btn sm" id="alMoreBtn">加载更多</button>`;
  } else if (list.length && al.paged) {
    box.innerHTML = `<span class="hint">已经到底了，点右上角「刷新」获取最新</span>`;
  } else if (!list.length) {
    box.innerHTML = `<span class="hint">这里还没有内容</span>`;
  } else {
    box.innerHTML = "";
  }
}
function openAll(key) {
  const sh = SHELF[key];
  if (!sh) return;
  const ex = sh.freshRow && feedShelfExtra[sh.freshRow];
  const initItems = sh.paged ? (sh.items() || []).slice() : [];
  al = {
    key,
    run: (al ? al.run : 0) + 1,
    paged: sh.paged || "",
    freshRow: sh.freshRow || "",
    items: initItems,
    page: ex ? ex.page : (initItems.length ? 1 : 0),
    more: ex ? ex.cursor : null,
    busy: false,
    done: !sh.paged || !!(ex && ex.done),
    error: "",
    polls: 0,
    sig: "",
  };
  $("alName").textContent = sh.title;
  $("alFace").hidden = true;
  $("alActs").replaceChildren();
  if (sh.freshRow) {
    const fb = el("button", "btn sm", "刷新");
    fb.type = "button";
    fb.id = "alFresh";
    fb.onclick = () => allRefresh();
    $("alActs").append(fb);
  }
  if (sh.link) { const a = el("a", "btn sm", sh.link[1] + " ›"); a.href = sh.link[0]; a.dataset.close = ""; $("alActs").append(a); }
  $("alBody").scrollTop = 0;
  renderAll(true);
  openSheet($("allsheet"));
}
function allRefresh() {
  if (!al || !al.freshRow) return Promise.resolve();
  delete feedShelfExtra[al.freshRow];
  al.run += 1;
  al.page = 0;
  al.more = null;
  al.done = false;
  al.error = "";
  al.busy = false;
  al.polls = 0;
  $("alBody").scrollTop = 0;
  return allMore(true);
}
function allList() {
  if (!al) return [];
  if (al.space || al.paged) return al.items;
  const sh = SHELF[al.key];
  return sh ? sh.items() || [] : [];
}
function renderAll(force) {
  if (!al) return;
  const sh = SHELF[al.key] || {}, card = al.space ? cardPlain : sh.card || cardFeed;
  let list = allList();
  const filter = !!sh.filter && !al.space;
  if (filter) {
    const who = cfPeople(list);
    if (!who.some((c) => c.key === cfKey)) cfKey = "";
    $("alFil").innerHTML = cfHTML(who);
    list = cfItems(list);
  }
  $("alFil").hidden = !filter || !$("alFil").innerHTML;
  const sig = list.map((x) => x.id).join("|") + "#" + cfKey + "#" + al.busy + al.done + "#" + (al.error || "");
  if (!force && sig === al.sig) return;
  al.sig = sig;
  if (!al.space) {
    const on = filter && cfKey ? cfPeople(allList()).find((c) => c.key === cfKey) : null;
    $("alSum").textContent = (on ? "只看「" + on.name + "」 · " : "") + (list.length ? list.length + " 个" : "");
  }
  $("alGrid").className = sh.poster && !al.space ? "pgrid" : "wgrid";
  setKeepImgs($("alGrid"), list.length ? list.map(card).join("") : !al.done ? skelCards(6) : "");
  const fb = $("alFresh");
  if (fb) fb.disabled = al.busy;
  allSay();
  allFill();
}
// 内容还撑不满一屏、或滚到离底不到 600px：接着取下一页。
function allFill() {
  const b = $("alBody");
  if (al && !al.done && !al.busy && !al.error && b.scrollHeight - b.scrollTop - b.clientHeight < 600) allMore(false);
}
$("alBody").addEventListener("scroll", allFill, { passive: true });
$("alMore").addEventListener("click", (event) => {
  if (event.target.closest("#alMoreBtn")) allMore(false);
  else if (event.target.closest("#alRetryBtn") && al) { al.error = ""; renderAll(true); allMore(false); }
});
async function allMore(fresh) {
  if (!al || al.busy || (!fresh && al.done)) return;
  const run = al.run;
  al.busy = true;
  al.error = "";
  const fb = $("alFresh");
  if (fb) fb.disabled = true;
  allSay();
  let answer;
  try {
    if (al.space) {
      answer = await call("GET", "api/bili/space?" + new URLSearchParams({ mid: al.space.mid, page: String((al.page || 0) + 1) }));
    } else if (al.paged === "bili_hist") {
      if (!fresh && !al.more) {
        const p1 = await fetchFeedPage("bili_hist", { fresh: false });
        if (!al || al.run !== run) return;
        if (!p1 || !p1.ok) answer = p1;
        else {
          const have0 = new Set(al.items.map((x) => x.id));
          const add0 = (p1.items || []).filter((x) => !have0.has(x.id));
          al.more = p1.more || null;
          if (!al.more || add0.length) answer = p1;
          else answer = await fetchFeedPage("bili_hist", { cursor: al.more });
        }
      } else {
        answer = await fetchFeedPage("bili_hist", { cursor: fresh ? null : al.more, fresh: !!fresh });
      }
    } else {
      const nextPage = fresh ? 1 : (al.page || 1) + 1;
      answer = await fetchFeedPage(al.paged, { page: nextPage, fresh: !!fresh });
    }
  } catch (error) {
    if (error instanceof SignedOut) { signedOut(); return; }
    if (al && al.run === run) { al.busy = false; al.error = "网络不通，请重试"; renderAll(true); }
    return;
  }
  if (!al || al.run !== run) return;
  al.busy = false;
  if (!answer || !answer.ok) {
    al.error = (answer && answer.error) || "取不到";
    if (answer && answer.retry) setTimeout(() => { if (al && al.run === run) { al.error = ""; allMore(false); } }, answer.retry * 1000);
    renderAll(true);
    return;
  }
  if (answer.cooldown && fresh) toast(`刚刚刷新过，请 ${answer.cooldown} 秒后再试`);
  if (al.space) {
    const have = new Set(al.items.map((x) => x.id));
    const u = al.space;
    al.page = answer.page;
    const items = answer.items.map((v) => ({ id: "sp:" + u.mid + ":" + v.id, kind: "video", title: v.title, subtitle: u.name, source: "bilibili",
      duration: v.duration, pubdate: v.pubdate, art: { url: v.cover ? "api/bili/thumb?" + new URLSearchParams({ s: "v", u: v.cover }) : "", ratio: "wide" },
      play: { kind: "cast", url: "https://www.bilibili.com/video/" + v.id, title: v.title } }));
    al.items = al.items.concat(items.filter((x) => !have.has(x.id)));
    al.done = answer.page >= answer.pages || !answer.items.length;
    if ((answer.face && !u.face) || (answer.total && answer.total !== u.total)) { u.face = u.face || answer.face; u.total = u.total || answer.total; spaceHead(); }
  } else {
    if (answer.state === "loading" && !(answer.items && answer.items.length)) {
      if (al.polls++ < 30) {
        if (fresh) toast("正在刷新…");
        setTimeout(() => { if (al && al.run === run) allMore(false); }, 2500);
      } else {
        al.error = "加载超时，请重试";
      }
      renderAll(true);
      return;
    }
    al.polls = 0;
    const incoming = answer.items || [];
    if (fresh) {
      al.items = incoming.slice();
      if (al.freshRow && feedRows[al.freshRow] && incoming.length) {
        feedRows[al.freshRow] = Object.assign({}, feedRows[al.freshRow], { items: incoming.slice(), loading: !!answer.loading });
        if (route === "home") renderHome();
      }
      if (answer.loading) {
        if (al.polls++ < 30) {
          toast("正在刷新…");
          setTimeout(() => { if (al && al.run === run) allMore(true); }, 2500);
        }
      } else if (!answer.cooldown) {
        toast("已刷新");
      }
    } else {
      const have = new Set(al.items.map((x) => x.id));
      al.items = al.items.concat(incoming.filter((x) => !have.has(x.id)));
    }
    if (al.paged === "bili_hist") {
      al.more = answer.more || null;
      al.done = !al.more;
    } else {
      al.page = answer.page || (fresh ? 1 : (al.page || 1) + 1);
      al.done = !answer.more;
    }
    if (al.freshRow) {
      const baseIds = new Set(((feedRows[al.freshRow] && feedRows[al.freshRow].items) || []).map((x) => x.id));
      feedShelfExtra[al.freshRow] = {
        items: al.items.filter((x) => !baseIds.has(x.id)),
        page: al.page,
        cursor: al.more,
        busy: false,
        done: al.done,
      };
    }
    if (answer.state !== "ready" && answer.message && !al.items.length) al.error = answer.message;
  }
  renderAll(true);
}
// 没有 UP 主名字、头像的卡片（弹窗里都是同一个人的）：封面、标题、几天前。
function cardPlain(x) {
  const id = reg(x);
  return `<button class="card" data-play="${esc(id)}" data-k="sp-${esc(id)}" aria-label="播放 ${esc(x.title)}"><span class="art">${itemArt(x, "w")}${x.duration ? `<span class="badge r b num">${clock(x.duration)}</span>` : ""}</span>
    <span class="t">${esc(x.title)}</span><span class="s">${esc(x.pubdate ? ago(x.pubdate) : "")}</span></button>`;
}

// ---- 搜索里点一个 UP 主（头像、名字）：同一个弹窗，他的投稿新的在前，滚到底接着取；右上角「订阅 UP 主」 ----
function spaceHead() {
  if (!al || !al.space) return;
  const u = al.space;
  $("alFace").innerHTML = avatarSVG(u.name, 48) + (u.face ? `<img src="${esc("api/bili/thumb?" + new URLSearchParams({ s: "f", u: u.face }))}" alt="" decoding="async">` : "");
  $("alFace").hidden = false;
  const parts = [];
  if (u.fans) parts.push("粉丝 " + bigNumber(u.fans));
  if (u.total || u.videos) parts.push(bigNumber(u.total || u.videos) + " 个视频");
  $("alSum").textContent = parts.join(" · ");
}
function openSpace(u) {
  if (!u || !u.mid) return;
  al = { key: "space", run: (al ? al.run : 0) + 1, items: [], page: 0, busy: false, done: false, sig: "", space: { ...u } };
  $("alName").textContent = u.name;
  $("alActs").replaceChildren(subscribeUp(u.mid, u.name));
  $("alFil").hidden = true;
  $("alBody").scrollTop = 0;
  spaceHead();
  openSheet($("allsheet"));
  markSubscribed();
  renderAll(true);
  allMore();
}

// ---- YouTube 预取（server/relay/ytvod.py）：看得见的前几个、鼠标停住或焦点到的那个，先让中转取好地址 ----
// 只在本机模式（data.youtube.kind === "local"）、这台电脑能看时发；中转说 off 就不再发。中转那边一次一个、
// 不耽误真正的播放；同一个视频 10 分钟内不再问。
const YT_PREFETCH = { FIRST: 3, HOVER_MS: 250, AGAIN_MS: 600000 };
let ytPrefetchOff = false, ytHoverTimer = 0;
const ytAsked = {};
function ytPrefetchOk() {
  return !ytPrefetchOff && VOD_OK && !!(data && data.watch && data.youtube && data.youtube.kind === "local") && !!me && !isGuest();
}
// 首页的卡片（ITEMS）是哪个 YouTube 视频：节目里写着，或者封面是 i.ytimg.com/vi/<id>/。
function ytIdOfCard(x) {
  if (!x) return "";
  const id = x.play ? ytIdOfItem(x.play) : "";
  if (id) return id;
  let url = (x.art && x.art.url) || "";
  try { url = decodeURIComponent(url); } catch (error) { /* 原样 */ }
  const m = url.match(/i\.ytimg\.com\/vi\/([A-Za-z0-9_-]{11})\//);
  return m ? m[1] : "";
}
function ytIdAt(node) {
  const card = node && node.closest && node.closest("[data-play], [data-ytid]");
  if (!card) return "";
  return card.dataset.ytid || ytIdOfCard(ITEMS[card.dataset.play]);
}
function ytPrefetch(ids) {
  if (!ytPrefetchOk()) return;
  const now = Date.now();
  const want = [...new Set(ids)].filter((id) => id && !(now - (ytAsked[id] || 0) < YT_PREFETCH.AGAIN_MS)).slice(0, 6);
  if (!want.length) return;
  for (const id of want) ytAsked[id] = now;
  call("POST", "api/yt/prefetch", { ids: want, q: ytQualityPref() })
    .then((answer) => { if (answer && answer.off) ytPrefetchOff = true; }).catch(() => {});
}
function ytPrefetchVisible(root) {
  if (!ytPrefetchOk() || !root) return;
  const h = window.innerHeight, w = window.innerWidth, ids = [];
  for (const node of root.querySelectorAll("[data-play], [data-ytid]")) {
    const r = node.getBoundingClientRect();
    if (r.bottom <= 0 || r.top >= h || r.right <= 0 || r.left >= w || !r.width) continue;
    const id = ytIdAt(node);
    if (id && !ids.includes(id)) ids.push(id);
    if (ids.length >= YT_PREFETCH.FIRST) break;
  }
  ytPrefetch(ids);
}
// 页面画好、滚动停下以后（横排的卡片也算）再看一眼哪些看得见。
let ytViewTimer = 0;
function ytPrefetchView() {
  clearTimeout(ytViewTimer);
  ytViewTimer = setTimeout(() => ytPrefetchVisible($("view")), 400);
}
addEventListener("scroll", () => { if (ytPrefetchOk()) ytPrefetchView(); }, { capture: true, passive: true });
function ytPrefetchSoon(event) {
  const id = ytIdAt(event.target);
  if (!id) return;
  clearTimeout(ytHoverTimer);
  ytHoverTimer = setTimeout(() => ytPrefetch([id]), YT_PREFETCH.HOVER_MS);
}
document.addEventListener("mouseover", ytPrefetchSoon);
document.addEventListener("focusin", ytPrefetchSoon);

// ---- B 站预取（server/relay/bilivod.py）：鼠标在一个 B 站视频的卡片上停住 300 毫秒（或焦点到了它），先让中转把
// 地址取好（只取地址，不取视频）。只在这台电脑是播放的地方时发；中转那边排队、每分钟有上限；同一个 10 分钟内不再问。
const BILI_PREFETCH = { HOVER_MS: 300, AGAIN_MS: 600000 };
let biliPrefetchOff = false, biliHoverTimer = 0;
const biliAsked = {};
function biliPrefetchOk() {
  return !biliPrefetchOff && VOD_OK && !!(data && data.watch) && !!me && !isGuest() && currentTarget() === PC;
}
const BV_RE = /^BV[0-9A-Za-z]{10}$/;
// 一个节目是哪个 B 站视频（BV 号）：链接里的、投屏历史的、首页卡片的 id（「v:<台>:<BV>」「pc:v:bilibili:<BV>」）。
function bvOfCard(x) {
  if (!x) return "";
  const p = x.play || {};
  const m = String(p.url || "").match(/bilibili\.com\/video\/(BV[0-9A-Za-z]{10})/);
  if (m) return m[1];
  if (p.video && p.video.site === "bilibili" && BV_RE.test(p.video.id || "")) return p.video.id;
  if (p.kind === "feed" && p.site === "bilibili" && BV_RE.test(p.id || "")) return p.id;
  if (p.kind === "history" && p.site === "bilibili" && BV_RE.test(p.id || "")) return p.id;
  if (x.source === "bilibili") { const last = String(x.id || "").split(":").pop(); if (BV_RE.test(last)) return last; }
  return "";
}
function bvAt(node) {
  const card = node && node.closest && node.closest("[data-play], [data-bvid]");
  if (!card) return "";
  return card.dataset.bvid || bvOfCard(ITEMS[card.dataset.play]);
}
function biliPrefetchSoon(event) {
  const id = bvAt(event.target);
  clearTimeout(biliHoverTimer);
  if (!id || !biliPrefetchOk() || Date.now() - (biliAsked[id] || 0) < BILI_PREFETCH.AGAIN_MS) return;
  biliHoverTimer = setTimeout(() => {
    biliAsked[id] = Date.now();
    call("POST", "api/bili/prefetch", { ids: [id] })
      .then((answer) => { if (answer && answer.off) biliPrefetchOff = true; }).catch(() => {});
  }, BILI_PREFETCH.HOVER_MS);
}
document.addEventListener("mouseover", biliPrefetchSoon);
document.addEventListener("focusin", biliPrefetchSoon);

// ======================================================================= 点击（委托）

// ---- 全局毛玻璃右键菜单 ----
function ctxMenuClose() {
  const m = $("ctxMenu");
  if (m) m.hidden = true;
}
function ctxMenuOpen(x, y, title, items) {
  const m = $("ctxMenu");
  if (!m || !items.length) { ctxMenuClose(); return; }
  let html = title ? `<div class="ctxhead" title="${esc(title)}">${esc(title)}</div>` : "";
  for (const it of items) {
    if (it.sep) { html += '<div class="ctxsep"></div>'; continue; }
    html += `<button type="button" role="menuitem"${it.danger ? ' class="danger"' : ""} data-ctx-i="${it._idx}">${it.icon ? ic(it.icon, 16) : ""}<span>${esc(it.label)}</span></button>`;
  }
  m.innerHTML = html;
  m.hidden = false;
  const r = m.getBoundingClientRect();
  const pos = ctxMenuPos(x, y, r.width || 210, r.height || 140, innerWidth, innerHeight);
  m.style.left = pos.left + "px";
  m.style.top = pos.top + "px";
  m._actions = items;
}
function ctxBuildActions(target) {
  const playCard = target.closest("[data-play]");
  if (playCard) {
    const x = ITEMS[playCard.dataset.play];
    if (!x) return null;
    const acts = [];
    const isCont = x.id && ["pc:", "tv:", "cn:", "bili_history:", "yt_history:"].some((p) => String(x.id).startsWith(p));
    const isFeed = x.play && x.play.kind === "feed";
    const fc = favCanonical(x);
    const faved = fc ? favs.keys.has(fc.key) : false;
    const canQueuePc = !hasMacWindowBridge() && !!(remotePcInfo() && remotePcInfo().online) && x.play && x.play.kind !== "cnplat";
    const queuePcAct = () => ({
      icon: "plus",
      label: "加入电脑队列",
      run: () => sendPcCmd("queue_add", {
        item: x.play,
        title: x.title || "",
        subtitle: x.subtitle || "",
        art: (x.art && x.art.url) || "",
      }, "已加入电脑播放队列"),
    });
    if (isCont) {
      acts.push({ icon: "play", label: "继续播放", run: () => pressed(playCard, play(x.play, null, x.title, x.art && x.art.url)) });
      if (canQueuePc) acts.push(queuePcAct());
      if (x.play && x.play.kind === "library" && x.play.id) {
        acts.push({ icon: "lib", label: "查看详情", run: () => { lib.item = x.play.id; lib.show = ""; location.hash = "#/lib/local"; } });
      }
      if (fc) acts.push({ icon: "star", label: faved ? "取消收藏" : "收藏视频", run: () => toggleFavorite(x) });
      const plc = plCanonical(x);
      if (plc) acts.push({ icon: "list", label: "加入片单…", run: () => openPlaylistPicker(plc) });
      acts.push({ sep: true });
      acts.push({ icon: "x", label: "删除这条观看记录", danger: true, run: () => removeContinueItem(x.id) });
    } else if (isFeed) {
      acts.push({ icon: "play", label: "播放", run: () => pressed(playCard, play(x.play, null, x.title, x.art && x.art.url)) });
      if (canQueuePc) acts.push(queuePcAct());
      if (fc) acts.push({ icon: "star", label: faved ? "取消收藏" : "收藏视频", run: () => toggleFavorite(x) });
      const plc = plCanonical(x);
      if (plc) acts.push({ icon: "list", label: "加入片单…", run: () => openPlaylistPicker(plc) });
      if (x.creator && (x.creator.id || x.creator.name)) {
        acts.push({ icon: "up", label: `打开「${x.creator.name || "作者"}」`, run: () => openCreatorFromItem(x) });
      }
      if (!String(x.id || "").startsWith("fav:")) {
        acts.push({ sep: true });
        acts.push({ icon: "x", label: "不感兴趣（隐藏这条）", run: () => dismissFeedItem(x, "video") });
        if (x.creator && (x.creator.id || x.creator.name)) {
          acts.push({ icon: "warn", label: `屏蔽「${x.creator.name || "该作者"}」`, danger: true, run: () => dismissFeedItem(x, "author") });
        }
      }
    } else if (x.kind === "live") {
      acts.push({ icon: "play", label: "播放直播", run: () => pressed(playCard, play(x.play, null, x.title, x.art && x.art.url)) });
      if (canQueuePc) acts.push(queuePcAct());
      acts.push({ icon: "live", label: "打开直播页", run: () => { location.hash = "#/live"; } });
    } else {
      acts.push({ icon: "play", label: "播放", run: () => pressed(playCard, play(x.play, null, x.title, x.art && x.art.url)) });
      if (canQueuePc) acts.push(queuePcAct());
      if (fc) acts.push({ icon: "star", label: faved ? "取消收藏" : "收藏视频", run: () => toggleFavorite(x) });
      const plc = plCanonical(x);
      if (plc) acts.push({ icon: "list", label: "加入片单…", run: () => openPlaylistPicker(plc) });
    }
    return { title: x.title || "", items: acts };
  }
  const libShowCard = target.closest("[data-libshow]");
  if (libShowCard) {
    const sid = libShowCard.dataset.libshow;
    const s = lib.data && (lib.data.shows || []).find((i) => i.id === sid);
    const acts = [{ icon: "lib", label: "查看详情", run: () => libShowCard.click() }];
    if (s && s.key && isAdmin()) {
      const matched = s.meta && s.meta.state === "matched";
      acts.push({ icon: "search", label: matched ? "修改匹配" : "手动匹配海报", run: () => openLibMatch(s.key) });
      acts.push({ icon: "image", label: "上传海报", run: () => triggerLibArtUpload(s.key, "poster") });
      acts.push({ icon: "image", label: "上传背景", run: () => triggerLibArtUpload(s.key, "backdrop") });
    }
    return { title: s ? s.title : "", items: acts };
  }
  const libItemCard = target.closest("[data-libitem]");
  if (libItemCard) {
    const iid = libItemCard.dataset.libitem;
    const c = lib.data && ((lib.data.movies || []).concat(lib.data.videos || [])).find((i) => i.id === iid);
    const acts = [{ icon: "lib", label: "查看详情", run: () => libItemCard.click() }];
    if (c) {
      acts.push({
        icon: "list",
        label: "加入片单…",
        run: () => openPlaylistPicker(plCanonical({
          source: "library", id: c.id, title: c.title,
          subtitle: c.year ? String(c.year) : "片库",
          art: c.art ? { url: c.art, ratio: "poster" } : undefined,
          play: { kind: "library", id: c.id, playable: c.playable !== false },
        })),
      });
    }
    if (c && c.key && isAdmin()) {
      const matched = c.meta && c.meta.state === "matched";
      acts.push({ icon: "search", label: matched ? "修改匹配" : "手动匹配海报", run: () => openLibMatch(c.key) });
      acts.push({ icon: "image", label: "上传海报", run: () => triggerLibArtUpload(c.key, "poster") });
      acts.push({ icon: "image", label: "上传背景", run: () => triggerLibArtUpload(c.key, "backdrop") });
    }
    return { title: c ? c.title : "", items: acts };
  }
  const cnCard = target.closest("[data-cn-open]");
  if (cnCard) {
    const it = cnItemCache.get(cnCard.dataset.cnOpen);
    if (!it) return null;
    const acts = [{ icon: "play", label: "打开详情", run: () => openCNSheet(it) }];
    const p = cnPlayPayload(it, 0);
    if (p) {
      const plc = plCanonical({
        source: p.site, id: p.id, title: it.title || p.title, subtitle: cnPlatLabel(p.site),
        art: p.art ? { url: p.art, ratio: "poster" } : undefined,
        play: p.play, url: p.url,
      });
      if (plc) acts.push({ icon: "list", label: "加入片单…", run: () => openPlaylistPicker(plc) });
    }
    return { title: it.title || cnPlatLabel(it.site), items: acts };
  }
  const serCard = target.closest("[data-series]");
  if (serCard) {
    return { title: "", items: [{ icon: "series", label: "查看选集", run: () => { location.hash = "#/series/" + serCard.dataset.series; } }] };
  }
  return null;
}
function openCreatorFromItem(x) {
  const cr = x.creator || {};
  if (x.source === "bilibili" && cr.id) {
    openSpace({ mid: cr.id, name: cr.name || x.subtitle || "UP 主", face: cr.face || "" });
    return;
  }
  if (x.source === "youtube" && (cr.name || x.subtitle)) {
    const q = cr.name || x.subtitle;
    location.hash = "#/search";
    setTimeout(() => {
      if (searchSrc !== "yt") setSource("yt");
      if ($("bsQuery")) {
        $("bsQuery").value = q;
        renderSearchSource();
        bsSearch(true);
      }
    }, 60);
  }
}
async function removeContinueItem(id) {
  try {
    const res = await call("POST", "api/home/continue/remove", { id });
    if (!res || !res.ok) { toast((res && res.error) || "删除失败", true); return; }
    if (homeData && Array.isArray(homeData.continue)) {
      homeData.continue = homeData.continue.filter((x) => x.id !== id);
    }
    toast("已删除观看记录");
    if (route === "home") renderHome();
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
    else toast("网络不通", true);
  }
}
async function dismissFeedItem(x, scope) {
  const site = x.source;
  const cr = x.creator || {};
  const payload = scope === "author"
    ? { site, scope: "author", author_id: cr.id || "", author: cr.name || x.subtitle || "" }
    : { site, id: x.play && x.play.id };
  try {
    const res = await call("POST", "api/feeds/dismiss", payload);
    if (!res || !res.ok) { toast((res && res.error) || "操作失败", true); return; }
    fp.blocked = res.blocked_authors || fp.blocked;
    const drop = (list) => (list || []).filter((item) => {
      if (item.source !== site) return true;
      if (scope === "author") {
        const icr = item.creator || {};
        return !((cr.id && icr.id === cr.id) || (cr.name && icr.name === cr.name));
      }
      return !(item.play && x.play && item.play.id === x.play.id);
    });
    for (const k of ["bili", "yt"]) fp[k].items = drop(fp[k].items);
    for (const rid of Object.keys(feedRows)) {
      if (feedRows[rid] && Array.isArray(feedRows[rid].items)) feedRows[rid].items = drop(feedRows[rid].items);
    }
    for (const rid of Object.keys(feedShelfExtra)) {
      if (feedShelfExtra[rid] && Array.isArray(feedShelfExtra[rid].items)) feedShelfExtra[rid].items = drop(feedShelfExtra[rid].items);
    }
    if (al && Array.isArray(al.items)) { al.items = drop(al.items); renderAll(true); }
    toast(scope === "author" ? `已屏蔽「${cr.name || "该作者"}」` : "已隐藏，不再推荐");
    if (route === "bili" || route === "yt") fpRender(route);
    if (route === "home") renderHome();
  } catch (error) {
    if (error instanceof SignedOut) signedOut();
    else toast("网络不通", true);
  }
}
document.addEventListener("contextmenu", (event) => {
  const t = event.target;
  if (t.closest("input, textarea, [contenteditable='true']")) return;
  const sel = String(window.getSelection && window.getSelection() || "").trim();
  if (sel) return;
  const built = ctxBuildActions(t);
  event.preventDefault();
  if (!built) { ctxMenuClose(); return; }
  built.items.forEach((it, idx) => { it._idx = idx; });
  ctxMenuOpen(event.clientX, event.clientY, built.title, built.items);
});
document.addEventListener("click", (event) => {
  const m = $("ctxMenu");
  if (m && !m.hidden) {
    const btn = event.target.closest("#ctxMenu button[data-ctx-i]");
    if (btn && m._actions) {
      const act = m._actions[Number(btn.dataset.ctxI)];
      ctxMenuClose();
      if (act && act.run) act.run();
      return;
    }
    if (!event.target.closest("#ctxMenu")) ctxMenuClose();
  }
  const cm = event.target.closest("[data-card-menu]");
  if (cm) {
    event.preventDefault();
    event.stopPropagation();
    const built = ctxBuildActions(cm);
    if (built) {
      const r = cm.getBoundingClientRect();
      built.items.forEach((it, idx) => { it._idx = idx; });
      ctxMenuOpen(r.left, r.bottom + 6, built.title, built.items);
    }
    return;
  }
  const oc = event.target.closest("[data-open-creator]");
  if (oc) {
    event.preventDefault();
    event.stopPropagation();
    const x = ITEMS[oc.dataset.openCreator];
    if (x) openCreatorFromItem(x);
    return;
  }
  if (!event.target.closest("#topMoreBtn, #topMoreMenu")) closeTopMore();
  const t = event.target.closest("button, a");
  if (!t) return;
  const ds = t.dataset;
  if (ds.close !== undefined) { closeSheets(); return; }
  if (ds.tvToggle !== undefined) {
    closeTopMore();
    const next = !isTvMode();
    applyTvMode(next);
    toast(next ? "已开启客厅 TV 模式（Esc 退出）" : "已退出客厅 TV 模式");
    return;
  }
  if (ds.dlnaScan !== undefined) { scanDlnaDevices(); return; }
  if (ds.dlnaAirplay !== undefined) {
    const v = $("watchVideo");
    try {
      if (v && typeof v.webkitShowPlaybackTargetPicker === "function") v.webkitShowPlaybackTargetPicker();
      else toast("当前浏览器不支持 AirPlay 选择器", true);
    } catch (_) { toast("打开 AirPlay 失败", true); }
    return;
  }
  if (ds.dlnaCast) { castToDlna(ds.dlnaCast); return; }
  if (ds.dlnaCtl) { controlDlna(ds.dlnaCtl); return; }
  if (ds.tgAddphone !== undefined) { closeSheets(true); phoneLink(); return; }
  if (ds.play) {
    event.preventDefault();
    const x = ITEMS[ds.play];
    rememberRow(t);
    if (t.closest("#allsheet")) closeSheets(true);
    if (x) pressed(t, play(x.play, null, x.title, x.art && x.art.url));
    return;
  }
  if (ds.pick) { const x = ITEMS[ds.pick]; if (x) openTarget(x.play, "", x.title, x.art && x.art.url); return; }
  if (ds.chlibshow || ds.chlibitem) {
    libBackRoute = ds.chback || route;
    lib.show = ds.chlibshow || ""; lib.item = ds.chlibitem || "";
    lib.match = null; lib.more = false; lib.season = 0; lib.ver = ""; lib.asg = null; lib.vadj = null; lib.going = true;
    location.hash = "#/lib/local";
    return;
  }
  if (ds.series) { location.hash = "#/series/" + ds.series; return; }
  // 片库的豆瓣页、详情页的推荐、首页「想看的到了」（libdouban.py）：打开片库里的那一部、想看 / 不想看了。
  if (ds.dbgo) { libGo(ds.dbgo, ds.dbseen); return; }
  if (ds.dbopen) { location.hash = "#/lib/douban/" + ds.dbopen; return; }
  if (ds.dbwish) { dbWish(ds.dbwish, ds.on === "1", t); return; }
  if (ds.dbpan) {
    ps.q = ds.dbpan; ps.searched = true;
    location.hash = "#/lib/pansou";
    setTimeout(() => runPsSearch(ps.q, ps.platform, false), 0);
    return;
  }
  if (ds.dbPansou) {
    const q = ds.dbPansou.trim();
    closeSheets(true);
    ps.q = q;
    ps.searched = true;
    location.hash = "#/lib/pansou";
    const inp = $("psQuery");
    if (inp) inp.value = q;
    setTimeout(() => {
      const box = $("psQuery");
      if (box) box.value = q;
      runPsSearch(q, ps.platform, false);
    }, 0);
    return;
  }
  if (ds.sheet === "target") { openTarget(null); return; }
  if (ds.tg) {
    if (t.getAttribute("aria-disabled") === "true") { toast(targetName(ds.tg) + "离线了，看看电源和 Wi-Fi"); return; }
    if (pendingItem) {
      const item = pendingItem, label = pendingLabel, poster = pendingPoster;
      if (remember) setTarget(ds.tg, true);
      closeSheets(true);
      play(item, ds.tg, label, poster);
    } else { setTarget(ds.tg); closeSheets(); if (route === "home") renderHome(); }
    return;
  }
  if (ds.remember !== undefined) { setRemember(!remember); return; }
  if (ds.rdev) {
    remoteTarget = ds.rdev;
    lsSet("console.remoteTarget", ds.rdev);
    if (ds.rdev === REMOTE_PC) {
      renderRemoteDevs(); renderScreen(); renderPlayer(); renderDials(); renderPets();
    } else {
      pick(ds.rdev);
    }
    return;
  }
  if (ds.hero) { const n = activeHeroList().length || 1; heroIndex = (heroIndex + Number(ds.hero) + n) % n; renderHome(); return; }
  if (ds.wallNext !== undefined) { nextWall(t); return; }
  if (ds.feedNext) { nextFeedBatch(ds.feedNext, t); return; }
  if (ds.feedFresh) { freshFeedRow(ds.feedFresh, t); return; }
  if (ds.heroI !== undefined) { heroIndex = Number(ds.heroI); renderHome(); return; }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") ctxMenuClose();
});
$("main").addEventListener("scroll", () => { if ($("ctxMenu") && !$("ctxMenu").hidden) ctxMenuClose(); }, { passive: true });

// ======================================================================= 键盘：方向键移动焦点、回车、Esc 返回、/ 搜索

const FOC = 'a[href], button:not([disabled]), input:not([type=hidden]):not([disabled]), select, textarea, [tabindex="0"]';
const vis = (node) => node.offsetParent !== null || getComputedStyle(node).position === "fixed";
function overlayRoot() {
  if (!$("modal").hidden) return $("modal");
  if (!$("gpop").hidden) return $("gpop");
  for (const id of SHEETS) if (!$(id).hidden) return $(id);
  return null;
}
// 重画时记住焦点在哪（同一个 data-k / data-play / href …），画完放回去，像电视上那样按完回车焦点不丢。
const FKEYS = ["data-k", "data-mk", "data-play", "data-series", "data-hero-i", "data-tg", "href"];
function focusKey() {
  const a = document.activeElement;
  if (!a || a === document.body) return null;
  const zone = a.closest("#view, #top, #mini, #tabs");
  if (!zone) return null;
  for (const at of FKEYS) if (a.hasAttribute(at)) {
    const sel = `[${at}="${CSS.escape(a.getAttribute(at))}"]`;
    return { z: "#" + zone.id, sel, i: qsa(sel, zone).indexOf(a) };
  }
  return null;
}
document.addEventListener("keydown", (event) => {
  if (["Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) {
    document.documentElement.classList.add("kb");
  }
}, true);
document.addEventListener("pointerdown", () => {
  document.documentElement.classList.remove("kb");
}, true);
function restoreFocus(k) {
  if (!k || !document.documentElement.classList.contains("kb")) return;
  const list = qsa(`${k.z} ${k.sel}`);
  const node = list[k.i] || list[0];
  if (node && node !== document.activeElement) node.focus({ preventScroll: true });
}
function goBack() {
  const bar = isM() ? "#tabs" : "#top .ttabs", a = document.activeElement;
  const r = detailRoute();
  if (r && !(a && a.closest && a.closest(bar))) { location.hash = "#/" + r.kind; return; }
  if (!(a && a.closest && a.closest(bar))) {
    const t = qs(`${bar} a[aria-current=page]`) || qs(`${bar} a`);
    if (t) { t.focus(); return; }
  }
  if (route !== "home") location.hash = "#/home";
}
document.addEventListener("keydown", (event) => {
  if ($("app").hidden) return;
  const tag = (event.target.tagName || "").toLowerCase();
  const isEditable = !!(event.target && event.target.isContentEditable);
  const typing = isEditable || (["input", "select", "textarea"].includes(tag) && event.target.type !== "range" && event.target.type !== "checkbox" && event.target.type !== "radio");
  // Shift+T 切换客厅 10 英尺 TV 模式 (#19)
  if (!typing && event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && (event.key === "T" || event.key === "t")) {
    event.preventDefault();
    const next = !isTvMode();
    applyTvMode(next);
    toast(next ? "已开启客厅 TV 模式（Esc 退出）" : "已退出客厅 TV 模式");
    return;
  }
  // Esc = 遥控器上的「返回」：关面板 → 退出输入框 → 退出 TV 模式 → 焦点回到标签栏 → 回首页
  if (event.key === "Escape") {
    if ($("topMoreMenu") && !$("topMoreMenu").hidden) { event.preventDefault(); closeTopMore(); return; }
    if (!$("gpop").hidden) { event.preventDefault(); closeGuidePop(true); return; }
    if (anyOverlay()) { event.preventDefault(); if (wifiDev) closeWifi(); closeSheets(); return; }
    if (typing) { event.target.blur(); return; }
    if (macPipOn) { event.preventDefault(); setMacPip(false); return; }
    if ($("pcMenu") && !$("pcMenu").hidden) { event.preventDefault(); $("pcMenu").hidden = true; return; }
    if (!$("pcwin").hidden && $("pcwin").classList.contains("big")) { $("watchBig").click(); return; }
    if (isTvMode()) { event.preventDefault(); applyTvMode(false); toast("已退出客厅 TV 模式"); return; }
    event.preventDefault();
    goBack();
    return;
  }
  if (typing) return;
  if (event.target.type === "range" && (event.key === "ArrowLeft" || event.key === "ArrowRight")) return;   // 滑块只吃左右键
  if (event.target.id === "pcSeek" && (event.key === "ArrowLeft" || event.key === "ArrowRight")) return;
  if (isTvMode() && event.key.startsWith("Arrow") && !event.altKey && !event.metaKey && !event.ctrlKey) {
    const dirMap = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };
    const dir = dirMap[event.key];
    if (dir) {
      const ov = overlayRoot();
      const scope = ov ? [ov] : qsa("#top, #app .page:not([hidden]), #mini");
      const cands = [];
      for (const rootEl of scope) {
        if (!rootEl) continue;
        for (const node of qsa('a[href], button:not(:disabled), [tabindex="0"]', rootEl)) {
          if (vis(node) && !cands.includes(node)) cands.push(node);
        }
      }
      if (cands.length) {
        const cur = document.activeElement;
        const curIdx = cands.indexOf(cur);
        if (curIdx < 0) {
          event.preventDefault();
          cands[0].focus({ preventScroll: true });
          cands[0].scrollIntoView({ block: "nearest", inline: "nearest" });
          return;
        }
        const origin = cur.getBoundingClientRect();
        const rects = cands.map((n) => n.getBoundingClientRect());
        const nextIdx = tvSpatialNext(origin, rects, dir);
        if (nextIdx >= 0 && cands[nextIdx]) {
          event.preventDefault();
          cands[nextIdx].focus({ preventScroll: true });
          cands[nextIdx].scrollIntoView({ block: "nearest", inline: "nearest" });
          return;
        }
      }
    }
  }
  if (event.key === "/" && !anyOverlay()) {
    event.preventDefault();
    if (route !== "search") location.hash = "#/search";
    setTimeout(() => $("bsQuery").focus(), 0);
    return;
  }
  if (event.key === "Tab" && (anyOverlay() || !$("gpop").hidden)) {   // 面板里 Tab 不跑出去
    const f = qsa(FOC, overlayRoot()).filter(vis);
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (event.shiftKey && i <= 0) { event.preventDefault(); f[f.length - 1].focus(); }
    else if (!event.shiftKey && i === f.length - 1) { event.preventDefault(); f[0].focus(); }
    return;
  }
  if (event.key.startsWith("Arrow") && !event.altKey && !event.metaKey && !event.ctrlKey) { if (spatial(event.key)) event.preventDefault(); }
});
// 方向键：在屏幕上找那个方向最近的可聚焦元素（电视遥控器式的焦点引擎）。
function spatial(key) {
  const root = overlayRoot() || $("app"), cur = document.activeElement;
  const all = qsa(FOC, root).filter(vis);
  if (!cur || cur === document.body || !root.contains(cur)) {
    const f = all.find((n) => n.closest("#view")) || all[0];
    if (f) { f.focus({ preventScroll: true }); keepVisible(f); return true; }
    return false;
  }
  const r = cur.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, h = key === "ArrowLeft" || key === "ArrowRight", sg = key === "ArrowRight" || key === "ArrowDown" ? 1 : -1;
  // 先在同一块里找（内容区、顶栏、播放器、播放条、底栏、面板各是一块），找不到再跨块：走到边上才进标签栏。
  const zone = (n) => n.closest("#view, #top, #pcwin, #mini, #tabs, .sheet, #modal"), z = zone(cur);
  // 同一排货架里左右移动只在这一排里找，排尾不会跳到别的排。
  const row = h && cur.closest(".shelf, .cfil, .chips, .rdevs, .seg, .segc, .petgrid, .grow");
  return (row && pick2(qsa(FOC, row).filter(vis))) || (!row && pick2(all.filter((n) => zone(n) === z))) || (!row && pick2(all)) || false;
  function pick2(list) {
    let best = null, bs2 = Infinity;
    for (const n of list) {
      if (n === cur || n.contains(cur)) continue;
      const b = n.getBoundingClientRect();
      if (!b.width || !b.height) continue;
      const bc = h ? b.left + b.width / 2 : b.top + b.height / 2, rc = h ? cx : cy;
      if ((bc - rc) * sg <= 1) continue;                       // 中心必须往那个方向走了
      const gap = Math.max(0, h ? (sg > 0 ? b.left - r.right : r.left - b.right) : (sg > 0 ? b.top - r.bottom : r.top - b.bottom));
      const overlap = h ? Math.min(b.bottom, r.bottom) - Math.max(b.top, r.top) : Math.min(b.right, r.right) - Math.max(b.left, r.left);
      const cross = overlap > 0 ? 0 : (h ? Math.abs(b.top + b.height / 2 - cy) : Math.abs(b.left + b.width / 2 - cx));
      const sc = gap + Math.abs(bc - rc) * .1 + cross * 2.5;
      if (sc < bs2) { bs2 = sc; best = n; }
    }
    if (best) { best.focus({ preventScroll: true }); keepVisible(best); return true; }
    return false;
  }
}
// 货架横向滚到焦点卡片完整可见，页面纵向滚到这一排不被顶栏和播放条挡住（scroll-margin 定的边距）。
function keepVisible(node) {
  if (node.closest("#top, #tabs, #mini")) return;
  node.scrollIntoView({ block: "nearest", inline: "nearest", behavior: RM.matches ? "auto" : "smooth" });
}
// 鼠标：卡片跟着指针轻微倾斜、反光点跟着走；指到一张卡片时把键盘焦点也挪过来，免得同时有两张浮起。
let tiltEl = null, pmEv = null, pmRaf = 0, lastXY = "";
const resetTilt = (a) => ["--rx", "--ry", "--mx", "--my"].forEach((p) => a.style.removeProperty(p));
function tilt() {
  pmRaf = 0;
  if (isPowerSave()) { if (tiltEl) { resetTilt(tiltEl); tiltEl = null; } return; }
  const e = pmEv;
  const a = e.target.closest ? e.target.closest(".card:not(:disabled) .art") : null;
  if (tiltEl && tiltEl !== a) resetTilt(tiltEl);
  tiltEl = a;
  if (!a || RM.matches) return;
  const r = a.getBoundingClientRect(), x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
  a.style.setProperty("--rx", ((.5 - y) * 8).toFixed(2) + "deg"); a.style.setProperty("--ry", ((x - .5) * 10).toFixed(2) + "deg");
  a.style.setProperty("--mx", (x * 100).toFixed(1) + "%"); a.style.setProperty("--my", (y * 100).toFixed(1) + "%");
}
// 只认真的移动：页面重画后浏览器会对停着不动的指针补发 pointerover，那不能把键盘焦点抢走。
document.addEventListener("pointermove", (e) => {
  if (e.pointerType !== "mouse" || performance.now() < scrollingUntil) return;
  const xy = e.clientX + "," + e.clientY;
  if (xy === lastXY) return;
  lastXY = xy;
  if (isPowerSave()) { if (tiltEl) { resetTilt(tiltEl); tiltEl = null; } }
  else { pmEv = e; if (!pmRaf) pmRaf = requestAnimationFrame(tilt); }
  const c = e.target.closest && e.target.closest("#view .card:not(:disabled)"), a = document.activeElement;
  if (c && a && a !== c && a.closest && a.closest("#view") && a.matches(":focus-visible")) c.focus({ preventScroll: true });
}, { passive: true });
document.addEventListener("pointerleave", () => { if (tiltEl) { resetTilt(tiltEl); tiltEl = null; } });

// ---- 窗口模式（原生 App 与浏览器软件模式切换，仅 macOS 原生壳内显示） ----
function hasMacWindowBridge() {
  return !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow);
}
function syncLaunchModeUI(mode) {
  const row = $("launchModeRow");
  if (!row) return;
  const isMac = hasMacWindowBridge();
  row.hidden = !isMac;
  if (!isMac) return;
  const active = mode === "browser_app" ? "browser_app" : "native";
  for (const b of qsa("[data-launch-mode]")) b.setAttribute("aria-pressed", String(b.dataset.launchMode === active));
}
window.addEventListener("rootv-launch-mode", (e) => syncLaunchModeUI(e.detail && e.detail.mode));
for (const b of qsa("[data-launch-mode]")) {
  b.addEventListener("click", () => {
    const mode = b.dataset.launchMode === "browser_app" ? "browser_app" : "native";
    if (!hasMacWindowBridge()) return;
    syncLaunchModeUI(mode);
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "setLaunchMode", mode }); } catch (_) {}
    toast(mode === "browser_app" ? "默认启动已切换为浏览器软件模式，正在打开窗口…" : "默认启动已切换为原生软件窗口");
  });
}
if ($("openBrowserAppBtn")) {
  $("openBrowserAppBtn").addEventListener("click", () => {
    if (!hasMacWindowBridge()) return;
    try { window.webkit.messageHandlers.rootvWindow.postMessage({ action: "openBrowserApp", tab: false }); } catch (_) {}
    toast("正在打开浏览器软件窗口…");
  });
}

// ---- 下拉刷新的几个纯函数（tests/console_ptr_test.mjs 截出这一段单独测） ----
function ptrPullDistance(rawDy, maxPx = 88) {
  if (!(rawDy > 0)) return 0;
  return Math.min(maxPx, Math.round(rawDy * 0.48));
}
function ptrWheelDistance(accum, maxPx = 88, scale = 0.34) {
  if (!(accum > 0)) return 0;
  return Math.min(maxPx, Math.round(accum * scale));
}
function ptrPhase(pullPx, threshold = 56, busy = false) {
  if (busy) return "loading";
  if (pullPx >= threshold) return "ready";
  if (pullPx > 6) return "pull";
  return "idle";
}
// ---- 下拉刷新的纯函数到此 ----

async function refreshHomeFeeds() {
  if (!feedsOn() || !feedsInfo || !Array.isArray(feedsInfo.rows)) return { refreshed: 0, cooldown: 0 };
  const readyRows = feedsInfo.rows.filter((r) => r.state === "ready");
  if (!readyRows.length) return { refreshed: 0, cooldown: 0 };
  let refreshed = 0, cooldown = 0, maxWait = 0, loadingAny = false;
  await Promise.all(readyRows.map(async (r) => {
    try {
      const answer = await call("GET", "api/feeds/row?id=" + encodeURIComponent(r.id) + "&fresh=1");
      if (!answer || !answer.ok) return;
      if (answer.cooldown) {
        cooldown += 1;
        maxWait = Math.max(maxWait, Number(answer.cooldown) || 0);
        return;
      }
      delete feedShelfExtra[r.id];
      feedRows[r.id] = answer;
      refreshed += 1;
      if (answer.loading) loadingAny = true;
    } catch (error) {
      if (error instanceof SignedOut) signedOut();
    }
  }));
  if (route === "home") renderHome();
  if (loadingAny) { feedTries = 0; scheduleFeeds(); }
  return { refreshed, cooldown, maxWait, loadingAny };
}
async function triggerTopRefresh(btn) {
  const curBtn = btn || $("topRefresh");
  if (!curBtn || curBtn.dataset.busy === "1") return;
  curBtn.dataset.busy = "1";
  curBtn.classList.add("spinning");
  const work = (!$("allsheet").hidden && al && al.freshRow) ? allRefresh() : refreshCurrentPage();
  try {
    await Promise.all([Promise.resolve().then(() => work), new Promise((r) => setTimeout(r, 420))]);
  } catch (_) {}
  const doneBtn = $("topRefresh") || curBtn;
  doneBtn.dataset.busy = "";
  doneBtn.classList.remove("spinning");
}
async function refreshCurrentPage() {
  if (!me) return;
  if (route === "home") {
    const [, , feedRes] = await Promise.all([loadHome(true), feedsOn() ? loadFeeds(true) : null, refreshHomeFeeds()]);
    if (feedRes && !feedRes.refreshed && feedRes.cooldown) {
      toast(`已刷新首页（推荐刚刚刷新过，请 ${feedRes.maxWait} 秒后再试）`);
    } else if (feedRes && feedRes.loadingAny) {
      toast("正在刷新首页推荐…");
    } else {
      toast("已刷新首页");
    }
    return;
  }
  if (route === "bili") {
    if (fp.bili.tab === "history") await loadHist(false, true);
    else if (fp.bili.tab === "fav") await loadBiliFavs(false, true);
    else if (fp.bili.tab === "liked") await loadBiliLiked(true);
    else await fpLoad("bili", true, "fresh");
    return;
  }
  if (route === "yt") {
    if (fp.yt.tab === "history") { histYtState.polls = 0; await loadYtHist(false, true); }
    else if (fp.yt.tab === "watchlater" || fp.yt.tab === "liked") { fp.ytLists[fp.yt.tab].polls = 0; await loadFpYtList(fp.yt.tab, false, true); }
    else { fp.yt.polls = 0; await fpLoad("yt", true, "fresh"); }
    return;
  }
  if (isCNSite(route)) {
    if (cn[route].searched) await searchCN(route, cn[route].q, false, true);
    else if (CN_CATALOG_TABS.has(cn[route].tab)) await loadCNCatalog(route, false, true);
    else if (cn[route].tab === "fav") { await Promise.all([loadFavs(true), loadCNFavorites(route, true)]); renderCNPage(route); }
    else if (cn[route].tab === "history") await loadCNHistory(route, true);
    else { await loadCNStatus(true); toast(`已刷新${cnPlatLabel(route)}点赞`); renderCNPage(route); }
    return;
  }
  if (route === "live") {
    if (livePlat !== "tv") { await loadPlatLive(livePlat, true); return; }
    await refresh();
    if (liveView === "guide") await loadGuide(true);
    toast("已刷新直播");
    return;
  }
  if (route === "movies" || route === "anime" || route === "series") {
    await Promise.all([loadLib(true), loadHome(true), loadWebLib(true), refresh()]);
    toast("已刷新");
    return;
  }
  if (route === "up") {
    await Promise.all([loadFollows(true), loadHome(true), refresh()]);
    toast("已刷新关注");
    return;
  }
  if (route === "lib") {
    if (libTab === "local") {
      const hasDrive = isAdmin() && lib.data && (lib.data.sources || []).some((s) => s.managed === "openlist");
      const prevTotal = (lib.data && lib.data.total) || 0;
      if (hasDrive) {
        try {
          const rs = await call("POST", "api/admin/clouddrive/rescan", {});
          if (rs && rs.ok) {
            libRescanAfter(prevTotal, rs);
            return;
          }
        } catch (_) {}
      }
      await loadLib(true);
      if (lib.view === "folders") await loadLibBrowse(lib.browse.source, lib.browse.dir, lib.browse.sort);
      if (lib.view === "recent") await loadLibRecent(true);
      toast("已刷新片库");
    } else if (libTab === "pansou") {
      if (ps.searched && ps.q) await runPsSearch(ps.q, ps.platform, true);
      else await loadPsSquare(false, true);
    } else if (libTab === "web") {
      await loadWebLib(true);
      toast("已刷新网址片源");
    } else if (libTab === "history") {
      if (hist.kind === "yt") { histYtState.polls = 0; await loadYtHist(false, true); }
      else if (hist.kind === "lib") await loadLibHist(true);
      else await loadHist(false, true);
    } else if (libTab === "calendar") {
      await loadCalendar(true, false);
      toast("已刷新追更日历");
    } else if (libTab === "favs") {
      if (favs.tab === "bilibili") await loadBiliFavs(false, true);
      else if (favs.tab === "youtube") { favs.yt.polls = 0; await loadYtFavs(false, true); }
      else { await loadFavs(true); toast("已刷新收藏"); }
    } else if (libTab === "playlists") {
      await loadPlaylists(true);
      toast("已刷新片单");
    } else if (libTab === "douban") {
      await loadDb(true);
      toast("已刷新豆瓣榜单");
    }
    return;
  }
  await refresh();
  toast("已刷新");
}
function bindPullToRefresh(scroller, indicator, labelEl, onRefresh, opts) {
  if (!scroller || !indicator || !labelEl) return;
  const allow = (opts && opts.allow) || (() => true);
  const threshold = 56, maxPx = 88, deadzone = 42;
  let busy = false, tracking = false, startY = 0, startX = 0, pullPx = 0, phase = "idle";
  let wheelAccum = 0, wheelTimer = 0;
  const isBlocked = (t, isWheel) => {
    if (!t || !t.closest) return false;
    if (t.closest('input, textarea, select, [role="slider"], #pcwin')) return true;
    if (isWheel && t.closest(".gscroll, .shelf")) return true;
    return false;
  };
  const apply = (px, nextBusy) => {
    pullPx = px;
    phase = ptrPhase(px, threshold, nextBusy);
    indicator.classList.toggle("pulling", !nextBusy && phase === "pull");
    indicator.classList.toggle("ready", !nextBusy && phase === "ready");
    indicator.classList.toggle("loading", nextBusy);
    const y = nextBusy ? threshold : px;
    indicator.style.setProperty("--ptr-y", y + "px");
    indicator.style.setProperty("--ptr-op", Math.min(1, y / threshold).toFixed(2));
    labelEl.textContent = phase === "loading" ? "正在刷新…" : phase === "ready" ? "松开刷新" : "下拉刷新";
  };
  const reset = () => {
    clearTimeout(wheelTimer);
    wheelTimer = 0;
    wheelAccum = 0;
    tracking = false;
    apply(0, false);
  };
  const trigger = async () => {
    if (busy) return;
    busy = true;
    clearTimeout(wheelTimer);
    wheelTimer = 0;
    wheelAccum = 0;
    tracking = false;
    apply(threshold, true);
    try {
      await Promise.all([Promise.resolve().then(onRefresh), new Promise((r) => setTimeout(r, 480))]);
    } catch (_) {}
    busy = false;
    apply(0, false);
  };
  scroller.addEventListener("touchstart", (e) => {
    if (busy || e.touches.length !== 1 || scroller.scrollTop > 0 || !allow() || isBlocked(e.target, false)) {
      tracking = false;
      return;
    }
    tracking = true;
    startY = e.touches[0].clientY;
    startX = e.touches[0].clientX;
  }, { passive: true });
  scroller.addEventListener("touchmove", (e) => {
    if (!tracking || busy || e.touches.length !== 1) return;
    if (scroller.scrollTop > 0) { reset(); return; }
    const dy = e.touches[0].clientY - startY;
    const dx = e.touches[0].clientX - startX;
    if (dy <= 0 || Math.abs(dx) > dy * 0.85) {
      if (Math.abs(dx) > 10 && Math.abs(dx) > dy) reset();
      return;
    }
    const px = ptrPullDistance(dy, maxPx);
    apply(px, false);
    if (dy > 12 && e.cancelable) e.preventDefault();
  }, { passive: false });
  const endTouch = () => {
    if (!tracking) return;
    tracking = false;
    if (phase === "ready") trigger();
    else reset();
  };
  scroller.addEventListener("touchend", endTouch, { passive: true });
  scroller.addEventListener("touchcancel", reset, { passive: true });
  scroller.addEventListener("wheel", (e) => {
    if (busy || !allow() || scroller.scrollTop > 1 || e.ctrlKey || e.metaKey || isBlocked(e.target, true)) {
      if (!busy && wheelAccum) reset();
      return;
    }
    if (e.deltaY >= 0 || Math.abs(e.deltaY) < Math.abs(e.deltaX)) {
      if (wheelAccum) reset();
      return;
    }
    wheelAccum = Math.min(320, wheelAccum + Math.min(48, -e.deltaY));
    if (wheelAccum <= deadzone) return;
    apply(ptrWheelDistance(wheelAccum - deadzone, maxPx, 0.42), false);
    clearTimeout(wheelTimer);
    wheelTimer = setTimeout(() => {
      if (phase === "ready") trigger();
      else reset();
    }, 200);
  }, { passive: true });
}

// ======================================================================= 开始

syncLaunchModeUI(window.__rootvLaunchMode || "native");
hydrateIcons(document);
applyLayout(true);
boot();
