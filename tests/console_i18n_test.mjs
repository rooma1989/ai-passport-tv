// Tests for RooTV Milestone 10 (v0.5.8) lazy zero-dependency English i18n bundle (#38).
// Run: node --check server/relay/assets/console-i18n.js && node tests/console_i18n_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const i18nPath = new URL("../server/relay/assets/console-i18n.js", import.meta.url);
const src = fs.readFileSync(i18nPath, "utf8");

// ---- Syntax check via vm.Script ----
const script = new vm.Script(src, { filename: "console-i18n.js" });
assert.ok(!/\beval\s*\(/.test(src), "bundle must not use eval");

const mockWindow = {};
const sandbox = { window: mockWindow };
script.runInNewContext(sandbox);

const i18n = mockWindow.__rootvI18n;
assert.ok(i18n, "window.__rootvI18n must be exposed");
assert.equal(typeof i18n.DICT_EN, "object");
assert.equal(typeof i18n.translateText, "function");
assert.equal(typeof i18n.applyLocale, "function");
assert.equal(i18n.currentLocale, "zh", "initial locale defaults to zh");

// ---- Dictionary coverage ----
const keys = Object.keys(i18n.DICT_EN);
assert.ok(keys.length >= 120, `expected >= 120 entries, got ${keys.length}`);

const requiredKeys = [
  // Top nav
  "首页", "直播", "电影", "剧集", "动画", "视频", "片库", "搜索", "设置", "管理",
  // Player controls
  "播放", "暂停", "全屏", "退出全屏", "画中画", "静音", "取消静音", "字幕", "音轨", "倍速",
  "清晰度", "选集", "纯音频 / 播客模式", "退出纯音频", "定时休眠", "录制 (DVR)", "停止录制",
  "待播队列", "视频技术信息面板", "退出四分屏", "全部静音", "上一集", "下一集", "片头片尾", "视听效果",
  // Settings
  "常规", "外观", "深色", "浅色", "主题色", "卡片密度", "紧凑", "舒适", "宽松", "节能模式",
  "客厅 TV 模式", "高对比度模式", "自定义快捷键", "界面语言", "儿童模式", "系统健康体检",
  "Webhook 告警", "访客点播台", "对比最近备份差异", "异地备份归档", "记住「播放到」",
  "新剧更新桌面通知", "自定义首页与频道", "手机横屏自动全屏", "窗口模式", "原生软件", "浏览器模式",
  // Actions & Modals
  "保存", "取消", "关闭", "删除", "导入", "导出", "刷新", "重置", "确认", "确定", "返回",
  "今晚看什么", "今晚看什么盲盒", "洗版雷达", "家庭共享", "家庭共享片单", "保存为片单",
  "保存短评", "换一个", "立即播放", "加入队列", "接着看", "忽略", "恢复默认快捷键",
  "四分屏 (2×2)", "直播四分屏 (2×2)", "导出净化 M3U", "默认排序", "最快响应", "健康度",
  "批量已看", "批量未看", "去网盘找 4K", "我的录播", "全部", "全部类型", "全部地区",
  "最近加入", "待整理", "高分佳作", "未看电影", "推到电脑搜", "开播提醒", "取消提醒",
  "生成 6 小时派对链接", "立即撤销", "复制链接", "测试发送", "繁转简并导出 SRT",
  "应用偏移导出 VTT", "简体中文", "英文", "退出登录", "登录", "切换账号", "清空", "加载更多",
  "管理片库", "导出 NFO", "导入片单", "导出 JSON", "导出 M3U", "离线缓存", "智能合集",
  "观影统计", "隐私保险箱", "一起看", "小电视伴侣", "像素时钟看板", "番茄钟专注",
  "海报数字相框", "桌面观影联动", "播放剪贴板链接", "悬浮迷你置顶窗",
];
for (const k of requiredKeys) {
  assert.ok(Object.prototype.hasOwnProperty.call(i18n.DICT_EN, k), `missing required key: ${k}`);
  assert.equal(typeof i18n.DICT_EN[k], "string", `value for ${k} must be string`);
  assert.ok(i18n.DICT_EN[k].trim().length > 0, `value for ${k} must be non-empty`);
}

// ---- translateText ----
assert.equal(i18n.translateText("首页", "en"), "Home");
assert.equal(i18n.translateText("  设置\n", "en"), "  Settings\n", "preserves leading/trailing whitespace");
assert.equal(i18n.translateText("\t直播四分屏 (2×2)  ", "en"), "\tLive Quad View (2×2)  ");
assert.equal(i18n.translateText("首页", "zh"), "首页", "zh passthrough");
assert.equal(i18n.translateText("未知标签XYZ", "en"), "未知标签XYZ", "unknown text passthrough");
assert.equal(i18n.translateText("toString", "en"), "toString", "prototype key ignored");
assert.equal(i18n.translateText("", "en"), "");
assert.equal(i18n.translateText("   ", "en"), "   ");

// ---- Lightweight mock DOM helpers ----
function makeText(value) {
  return { nodeType: 3, nodeValue: value };
}

function makeEl(tagName, attrs = {}, childNodes = []) {
  const store = { ...attrs };
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    childNodes,
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(store, name) ? store[name] : null;
    },
    setAttribute(name, value) {
      store[name] = String(value);
    },
    _attrs: store,
  };
}

const navHomeText = makeText("首页");
const navSettingsText = makeText("  设置 ");
const unknownText = makeText("阿凡达 2009");
const btn = makeEl(
  "button",
  { title: "录制 (DVR)", "aria-label": "  画中画 ", "data-raw": "保存" },
  [makeText("立即播放")],
);
const input = makeEl("input", { placeholder: "搜索片名、演员或频道", "aria-label": "搜索" });

// Skipped tags
const scriptText = makeText("首页");
const scriptEl = makeEl("script", { title: "设置" }, [scriptText]);
const styleText = makeText("深色");
const styleEl = makeEl("style", {}, [styleText]);
const textareaText = makeText("保存");
const textareaEl = makeEl("textarea", { placeholder: "保存短评" }, [textareaText]);
const codeText = makeText("导入");
const codeEl = makeEl("code", { title: "导出" }, [codeText]);
const preText = makeText("刷新");
const preEl = makeEl("pre", { "aria-label": "重置" }, [preText]);
const nestedInCode = makeText("管理");
const codeParent = makeEl("code", {}, [makeEl("span", { title: "关闭" }, [nestedInCode])]);

const body = makeEl("body", {}, [
  makeEl("nav", {}, [
    makeEl("a", {}, [navHomeText]),
    makeEl("a", {}, [navSettingsText]),
  ]),
  unknownText,
  btn,
  input,
  scriptEl,
  styleEl,
  textareaEl,
  codeEl,
  preEl,
  codeParent,
]);

const mockDoc = {
  documentElement: { lang: "zh-CN" },
  body,
};

// ---- applyLocale("en") ----
const resEn = i18n.applyLocale("en", mockDoc);
assert.equal(resEn.locale, "en");
assert.ok(resEn.textNodes > 0);
assert.ok(resEn.attrs > 0);
assert.equal(i18n.currentLocale, "en");
assert.equal(mockDoc.documentElement.lang, "en");

assert.equal(navHomeText.nodeValue, "Home");
assert.equal(navSettingsText.nodeValue, "  Settings ");
assert.equal(unknownText.nodeValue, "阿凡达 2009");
assert.equal(btn.childNodes[0].nodeValue, "Play Now");
assert.equal(btn.getAttribute("title"), "Record (DVR)");
assert.equal(btn.getAttribute("aria-label"), "  Picture-in-Picture ");
assert.equal(btn.getAttribute("data-raw"), "保存", "non-translatable attr untouched");
assert.equal(input.getAttribute("placeholder"), "Search titles, cast, or channels");
assert.equal(input.getAttribute("aria-label"), "Search");

// Verify skipped tags untouched (both own attrs and nested text)
assert.equal(scriptText.nodeValue, "首页");
assert.equal(scriptEl.getAttribute("title"), "设置");
assert.equal(styleText.nodeValue, "深色");
assert.equal(textareaText.nodeValue, "保存");
assert.equal(textareaEl.getAttribute("placeholder"), "保存短评");
assert.equal(codeText.nodeValue, "导入");
assert.equal(codeEl.getAttribute("title"), "导出");
assert.equal(preText.nodeValue, "刷新");
assert.equal(preEl.getAttribute("aria-label"), "重置");
assert.equal(nestedInCode.nodeValue, "管理");
assert.equal(codeParent.childNodes[0].getAttribute("title"), "关闭");

// Idempotent re-apply in "en"
const resEn2 = i18n.applyLocale("en", mockDoc);
assert.equal(resEn2.textNodes, 0);
assert.equal(resEn2.attrs, 0);
assert.equal(navHomeText.nodeValue, "Home");

// ---- Round-trip applyLocale("zh") ----
const resZh = i18n.applyLocale("zh", mockDoc);
assert.equal(resZh.locale, "zh");
assert.equal(i18n.currentLocale, "zh");
assert.equal(mockDoc.documentElement.lang, "zh-CN");

assert.equal(navHomeText.nodeValue, "首页");
assert.equal(navSettingsText.nodeValue, "  设置 ");
assert.equal(unknownText.nodeValue, "阿凡达 2009");
assert.equal(btn.childNodes[0].nodeValue, "立即播放");
assert.equal(btn.getAttribute("title"), "录制 (DVR)");
assert.equal(btn.getAttribute("aria-label"), "  画中画 ");
assert.equal(btn.getAttribute("data-raw"), "保存");
assert.equal(input.getAttribute("placeholder"), "搜索片名、演员或频道");
assert.equal(input.getAttribute("aria-label"), "搜索");

// Verify second round-trip en -> zh works with cached WeakMap entries
i18n.applyLocale("en", mockDoc);
assert.equal(navHomeText.nodeValue, "Home");
assert.equal(btn.getAttribute("title"), "Record (DVR)");
i18n.applyLocale("zh", mockDoc);
assert.equal(navHomeText.nodeValue, "首页");
assert.equal(btn.getAttribute("title"), "录制 (DVR)");

// Dynamic text change while in "en" updates cache cleanly
i18n.applyLocale("en", mockDoc);
navHomeText.nodeValue = "片库";
i18n.applyLocale("en", mockDoc);
assert.equal(navHomeText.nodeValue, "Library");
i18n.applyLocale("zh", mockDoc);
assert.equal(navHomeText.nodeValue, "片库");

// ---- Live-DOM mutation guard on "en" -> "zh" (Track C #3) ----
{
  const liveText = makeText("播放");
  const liveBtn = makeEl("button", { "aria-label": "播放", title: "播放" }, [liveText]);
  const liveDoc = { documentElement: { lang: "zh-CN" }, body: makeEl("body", {}, [liveBtn]) };

  i18n.applyLocale("en", liveDoc);
  assert.equal(liveText.nodeValue, "Play");
  assert.equal(liveBtn.getAttribute("aria-label"), "Play");
  assert.equal(liveBtn.getAttribute("title"), "Play");

  // Simulate playback state change mutating textNode and aria-label in-place while in "en"
  liveText.nodeValue = "暂停";
  liveBtn.setAttribute("aria-label", "暂停");
  // Leave title untouched ("Play") to verify unmutated cached attributes still restore properly

  i18n.applyLocale("zh", liveDoc);
  assert.equal(liveText.nodeValue, "暂停", "must NOT clobber live mutated textNode '暂停' with stale '播放'");
  assert.equal(liveBtn.getAttribute("aria-label"), "暂停", "must NOT clobber live mutated aria-label '暂停' with stale '播放'");
  assert.equal(liveBtn.getAttribute("title"), "播放", "unmutated attribute 'Play' restores to '播放'");

  // Because stale cache entries were evicted, subsequent "en" -> "zh" translates and restores "暂停" <-> "Pause"
  i18n.applyLocale("en", liveDoc);
  assert.equal(liveText.nodeValue, "Pause");
  assert.equal(liveBtn.getAttribute("aria-label"), "Pause");
  i18n.applyLocale("zh", liveDoc);
  assert.equal(liveText.nodeValue, "暂停");
  assert.equal(liveBtn.getAttribute("aria-label"), "暂停");
}

// ---- MutationObserver translates dynamically inserted nodes in "en" and disconnects on "zh" ----
{
  let observerCb = null;
  let observeCount = 0;
  let disconnectCount = 0;
  class MockMutationObserver {
    constructor(cb) { observerCb = cb; }
    observe() { observeCount++; }
    disconnect() { disconnectCount++; }
  }
  const obsWin = {};
  const obsScript = new vm.Script(src, { filename: "console-i18n.js#observer" });
  obsScript.runInNewContext({ window: obsWin, MutationObserver: MockMutationObserver, queueMicrotask });
  const obsI18n = obsWin.__rootvI18n;
  const obsDoc = { documentElement: { lang: "zh-CN" }, body: makeEl("body", {}, []) };
  obsI18n.applyLocale("en", obsDoc);
  assert.equal(observeCount, 1, "observer attached in en");
  const dynText = makeText("立即播放");
  const dynBtn = makeEl("button", { title: "录制 (DVR)" }, [dynText]);
  observerCb([{ addedNodes: [dynBtn] }]);
  await new Promise((r) => queueMicrotask(r));
  assert.equal(dynText.nodeValue, "Play Now", "MutationObserver translates inserted text");
  assert.equal(dynBtn.getAttribute("title"), "Record (DVR)", "MutationObserver translates inserted attrs");
  const beforeZh = disconnectCount;
  obsI18n.applyLocale("zh", obsDoc);
  assert.ok(disconnectCount > beforeZh, "observer disconnected on zh");
}

console.log(`console_i18n_test: OK (${keys.length} dictionary entries)`);
