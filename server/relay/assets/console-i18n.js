/* RooTV Console i18n Bundle (lazy-loaded, zero-dependency)
 * 提供轻量中英界面字典 DICT_EN、精确文本翻译函数 translateText，
 * 以及基于 WeakMap 缓存原始中文的非破坏式 DOM 语言切换 applyLocale。
 */
(() => {
  "use strict";
  if (window.__rootvI18n && window.__rootvI18n.DICT_EN) return;

  const DICT_EN = {
    // 顶部导航 / Top nav
    "首页": "Home",
    "直播": "Live",
    "电影": "Movies",
    "剧集": "Series",
    "动画": "Anime",
    "视频": "Videos",
    "片库": "Library",
    "搜索": "Search",
    "设置": "Settings",
    "管理": "Admin",
    "收藏": "Favorites",
    "历史": "History",
    "片单": "Playlists",
    "频道": "Channels",
    "发现": "Discover",
    "下载": "Downloads",

    // 播放器控制 / Player controls
    "播放": "Play",
    "暂停": "Pause",
    "全屏": "Fullscreen",
    "退出全屏": "Exit Fullscreen",
    "画中画": "Picture-in-Picture",
    "静音": "Mute",
    "取消静音": "Unmute",
    "字幕": "Subtitles",
    "音轨": "Audio Track",
    "倍速": "Speed",
    "清晰度": "Quality",
    "选集": "Episodes",
    "纯音频 / 播客模式": "Audio / Podcast Mode",
    "退出纯音频": "Exit Audio Mode",
    "定时休眠": "Sleep Timer",
    "录制 (DVR)": "Record (DVR)",
    "停止录制": "Stop Recording",
    "待播队列": "Up Next Queue",
    "视频技术信息面板": "Stats for Nerds",
    "退出四分屏": "Exit Quad View",
    "全部静音": "Mute All",
    "上一集": "Previous Episode",
    "下一集": "Next Episode",
    "片头片尾": "Intro & Outro",
    "视听效果": "A/V Effects",
    "播放/暂停": "Play / Pause",
    "快退": "Rewind",
    "快进": "Forward",
    "音量": "Volume",
    "跳过片头": "Skip Intro",
    "自动连播": "Auto-Play Next",
    "截图": "Screenshot",
    "循环播放": "Loop",
    "关闭字幕": "Subtitles Off",
    "外挂字幕": "External Subtitles",
    "加载字幕": "Load Subtitles",
    "字幕偏移": "Subtitle Offset",
    "画面比例": "Aspect Ratio",
    "亮度": "Brightness",
    "对比度": "Contrast",
    "饱和度": "Saturation",
    "夜间模式": "Night Mode",
    "播放失败": "Playback Failed",
    "重试": "Retry",
    "缓冲中": "Buffering",
    "正在播放": "Now Playing",
    "已暂停": "Paused",
    "继续播放": "Resume",

    // 设置项 / Settings
    "常规": "General",
    "外观": "Appearance",
    "深色": "Dark",
    "浅色": "Light",
    "主题色": "Accent Color",
    "卡片密度": "Card Density",
    "紧凑": "Compact",
    "舒适": "Comfortable",
    "宽松": "Spacious",
    "节能模式": "Power Saver",
    "客厅 TV 模式": "Living Room TV Mode",
    "高对比度模式": "High Contrast Mode",
    "自定义快捷键": "Custom Shortcuts",
    "界面语言": "Interface Language",
    "儿童模式": "Kids Mode",
    "系统健康体检": "System Health Check",
    "Webhook 告警": "Webhook Alerts",
    "访客点播台": "Guest Request Desk",
    "对比最近备份差异": "Compare Latest Backup",
    "异地备份归档": "Offsite Backup Archive",
    "记住「播放到」": "Remember Playback Target",
    "新剧更新桌面通知": "Episode Update Notifications",
    "自定义首页与频道": "Customize Home & Channels",
    "手机横屏自动全屏": "Auto Fullscreen on Rotate",
    "窗口模式": "Window Mode",
    "原生软件": "Native App",
    "浏览器模式": "Browser Mode",
    "跟随系统": "System Default",
    "自动": "Auto",
    "开启": "On",
    "已开启": "Enabled",
    "已关闭": "Disabled",
    "动画效果": "Animations",
    "隐私与安全": "Privacy & Security",
    "缓存管理": "Cache Management",
    "清除缓存": "Clear Cache",
    "检查更新": "Check for Updates",
    "关于": "About",
    "版本": "Version",
    "备份与恢复": "Backup & Restore",
    "创建备份": "Create Backup",
    "恢复备份": "Restore Backup",
    "快捷键": "Shortcuts",
    "语言": "Language",
    "简体中文": "Simplified Chinese",
    "英文": "English",

    // 操作与弹窗 / Actions & Modals
    "保存": "Save",
    "取消": "Cancel",
    "关闭": "Close",
    "删除": "Delete",
    "导入": "Import",
    "导出": "Export",
    "刷新": "Refresh",
    "重置": "Reset",
    "确认": "Confirm",
    "确定": "OK",
    "返回": "Back",
    "今晚看什么": "What to Watch",
    "今晚看什么盲盒": "Tonight's Blind Box",
    "洗版雷达": "Upgrade Radar",
    "家庭共享": "Family Share",
    "家庭共享片单": "Family Shared Playlists",
    "保存为片单": "Save as Playlist",
    "保存短评": "Save Review",
    "换一个": "Pick Another",
    "立即播放": "Play Now",
    "加入队列": "Add to Queue",
    "接着看": "Continue Watching",
    "忽略": "Dismiss",
    "恢复默认快捷键": "Reset Default Shortcuts",
    "四分屏 (2×2)": "Quad View (2×2)",
    "直播四分屏 (2×2)": "Live Quad View (2×2)",
    "导出净化 M3U": "Export Clean M3U",
    "默认排序": "Default Order",
    "最快响应": "Fastest Response",
    "健康度": "Health",
    "批量已看": "Mark All Watched",
    "批量未看": "Mark All Unwatched",
    "去网盘找 4K": "Find 4K on Cloud",
    "我的录播": "My Recordings",
    "全部": "All",
    "全部类型": "All Genres",
    "全部地区": "All Regions",
    "最近加入": "Recently Added",
    "待整理": "Needs Organizing",
    "高分佳作": "Top Rated",
    "未看电影": "Unwatched Movies",
    "推到电脑搜": "Send Search to PC",
    "开播提醒": "Notify on Air",
    "取消提醒": "Remove Reminder",
    "生成 6 小时派对链接": "Generate 6h Party Link",
    "立即撤销": "Revoke Now",
    "复制链接": "Copy Link",
    "测试发送": "Send Test",
    "繁转简并导出 SRT": "TC→SC & Export SRT",
    "应用偏移导出 VTT": "Apply Offset & Export VTT",
    "退出登录": "Sign Out",
    "登录": "Sign In",
    "切换账号": "Switch Account",
    "清空": "Clear",
    "加载更多": "Load More",
    "管理片库": "Manage Library",
    "导出 NFO": "Export NFO",
    "导入片单": "Import Playlist",
    "导出 JSON": "Export JSON",
    "导出 M3U": "Export M3U",
    "离线缓存": "Offline Cache",
    "智能合集": "Smart Collections",
    "观影统计": "Watch Stats",
    "隐私保险箱": "Privacy Vault",
    "一起看": "Watch Party",
    "小电视伴侣": "Mini TV Companion",
    "像素时钟看板": "Pixel Clock Board",
    "番茄钟专注": "Pomodoro Focus",
    "海报数字相框": "Poster Photo Frame",
    "桌面观影联动": "Now Playing Mirror",
    "播放剪贴板链接": "Play Clipboard Link",
    "悬浮迷你置顶窗": "Floating Mini Window",
    "新建片单": "New Playlist",
    "编辑": "Edit",
    "重命名": "Rename",
    "复制": "Copy",
    "已复制": "Copied",
    "已保存": "Saved",
    "保存成功": "Saved Successfully",
    "删除成功": "Deleted",
    "操作失败": "Action Failed",
    "暂无数据": "No Data",
    "加载中": "Loading",
    "搜索片名、演员或频道": "Search titles, cast, or channels",
    "添加": "Add",
    "移除": "Remove",
    "应用": "Apply",
    "完成": "Done",
    "下一步": "Next",
    "上一步": "Previous",
    "更多": "More",
    "展开": "Expand",
    "收起": "Collapse",
    "全选": "Select All",
    "反选": "Invert Selection",
    "取消全选": "Deselect All",
    "筛选": "Filter",
    "排序": "Sort",
    "已看": "Watched",
    "未看": "Unwatched",
    "标记已看": "Mark Watched",
    "标记未看": "Mark Unwatched",
    "收藏夹": "Favorites",
    "取消收藏": "Unfavorite",
    "详情": "Details",
    "简介": "Synopsis",
    "评分": "Rating",
    "年份": "Year",
    "地区": "Region",
    "类型": "Genre",
    "时长": "Duration",
    "分辨率": "Resolution",
    "更新": "Update",
    "同步": "Sync",
    "扫描片库": "Scan Library",
    "预览": "Preview",
    "下载字幕": "Download Subtitles",
    "节目单": "EPG Guide",
    "直播源": "Live Sources",
    "测速": "Speed Test",
    "健康": "Healthy",
    "异常": "Warning",
    "离线": "Offline",
    "在线": "Online",
    "连接中": "Connecting",
    "断开连接": "Disconnect",
    "重新连接": "Reconnect",
  };

  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE"]);
  const TRANSLATABLE_ATTRS = ["placeholder", "title", "aria-label"];
  const origTextMap = new WeakMap();
  const origAttrMap = new WeakMap();

  let currentLocale = "zh";
  let observer = null;
  let observedRoot = null;
  const pendingNodes = new Set();
  let flushScheduled = false;

  const scheduleMicrotask = typeof queueMicrotask === "function"
    ? queueMicrotask
    : (fn) => Promise.resolve().then(fn);

  function disconnectObserver() {
    if (observer) {
      try { observer.disconnect(); } catch (_) {}
      observer = null;
    }
    observedRoot = null;
    pendingNodes.clear();
    flushScheduled = false;
  }

  function applyLocaleToSubtree(start, target) {
    let textNodes = 0;
    let attrs = 0;
    const stack = [start];
    while (stack.length > 0) {
      const node = stack.pop();
      if (!node) continue;
      if (node.nodeType === 3) {
        textNodes += applyLocaleToTextNode(node, target);
        continue;
      }
      if (node.nodeType === 1) {
        const tag = String(node.tagName || node.nodeName || "").toUpperCase();
        if (SKIP_TAGS.has(tag)) continue;
        attrs += applyLocaleToElementAttrs(node, target);
      }
      const children = node.childNodes;
      if (children && children.length) {
        for (let i = children.length - 1; i >= 0; i--) {
          stack.push(children[i]);
        }
      }
    }
    return { textNodes, attrs };
  }

  function flushMutations() {
    flushScheduled = false;
    if (currentLocale !== "en") {
      pendingNodes.clear();
      return;
    }
    if (!pendingNodes.size) return;
    const nodes = Array.from(pendingNodes);
    pendingNodes.clear();
    const obs = observer;
    const root = observedRoot;
    if (obs) {
      try { obs.disconnect(); } catch (_) {}
    }
    try {
      for (let i = 0; i < nodes.length; i++) {
        applyLocaleToSubtree(nodes[i], "en");
      }
    } finally {
      if (obs && root && currentLocale === "en") {
        try { obs.observe(root, { childList: true, subtree: true }); } catch (_) {}
      }
    }
  }

  function ensureObserver(doc) {
    const root = doc && doc.body;
    if (!root || typeof MutationObserver !== "function") return;
    if (observer && observedRoot === root) return;
    disconnectObserver();
    try {
      observer = new MutationObserver((mutations) => {
        if (currentLocale !== "en" || !mutations) return;
        for (let i = 0; i < mutations.length; i++) {
          const added = mutations[i] && mutations[i].addedNodes;
          if (!added || !added.length) continue;
          for (let j = 0; j < added.length; j++) {
            const n = added[j];
            if (n && (n.nodeType === 1 || n.nodeType === 3)) pendingNodes.add(n);
          }
        }
        if (pendingNodes.size && !flushScheduled) {
          flushScheduled = true;
          scheduleMicrotask(flushMutations);
        }
      });
      observer.observe(root, { childList: true, subtree: true });
      observedRoot = root;
    } catch (_) {
      disconnectObserver();
    }
  }

  function normalizeLocale(locale) {
    return locale === "en" ? "en" : "zh";
  }

  function hasKey(key) {
    return Object.prototype.hasOwnProperty.call(DICT_EN, key);
  }

  function translateText(text, locale) {
    if (typeof text !== "string" || !text) return text;
    if (normalizeLocale(locale) !== "en") return text;
    const match = text.match(/^(\s*)([\s\S]*?)(\s*)$/);
    if (!match) return text;
    const leading = match[1];
    const core = match[2];
    const trailing = match[3];
    if (!core || !hasKey(core)) return text;
    return leading + DICT_EN[core] + trailing;
  }

  function applyLocaleToElementAttrs(el, target) {
    if (typeof el.getAttribute !== "function" || typeof el.setAttribute !== "function") {
      return 0;
    }
    let changed = 0;
    let cached = origAttrMap.get(el);
    for (let i = 0; i < TRANSLATABLE_ATTRS.length; i++) {
      const attr = TRANSLATABLE_ATTRS[i];
      const cur = el.getAttribute(attr);
      if (typeof cur !== "string") continue;
      if (target === "en") {
        if (cached && Object.prototype.hasOwnProperty.call(cached, attr)) {
          const orig = cached[attr];
          const expected = translateText(orig, "en");
          if (cur === expected) {
            continue;
          }
          if (cur === orig) {
            el.setAttribute(attr, expected);
            changed++;
            continue;
          }
        }
        const next = translateText(cur, "en");
        if (next !== cur) {
          if (!cached) {
            cached = Object.create(null);
            origAttrMap.set(el, cached);
          }
          cached[attr] = cur;
          el.setAttribute(attr, next);
          changed++;
        } else if (cached && Object.prototype.hasOwnProperty.call(cached, attr)) {
          delete cached[attr];
        }
      } else if (cached && Object.prototype.hasOwnProperty.call(cached, attr)) {
        const orig = cached[attr];
        const expected = translateText(orig, "en");
        if (cur === expected && cur !== orig) {
          el.setAttribute(attr, orig);
          changed++;
        } else if (cur !== expected && cur !== orig) {
          delete cached[attr];
        }
      }
    }
    return changed;
  }

  function applyLocaleToTextNode(node, target) {
    const cur = node.nodeValue;
    if (typeof cur !== "string") return 0;
    if (target === "en") {
      if (origTextMap.has(node)) {
        const orig = origTextMap.get(node);
        const expected = translateText(orig, "en");
        if (cur === expected) return 0;
        if (cur === orig) {
          node.nodeValue = expected;
          return 1;
        }
      }
      const next = translateText(cur, "en");
      if (next !== cur) {
        origTextMap.set(node, cur);
        node.nodeValue = next;
        return 1;
      }
      if (origTextMap.has(node)) {
        origTextMap.delete(node);
      }
      return 0;
    }
    if (origTextMap.has(node)) {
      const orig = origTextMap.get(node);
      const expected = translateText(orig, "en");
      if (cur === expected && cur !== orig) {
        node.nodeValue = orig;
        return 1;
      }
      if (cur !== expected && cur !== orig) {
        origTextMap.delete(node);
      }
    }
    return 0;
  }

  function applyLocale(locale, rootDoc) {
    const target = normalizeLocale(locale);
    currentLocale = target;
    if (target !== "en") disconnectObserver();
    const doc = rootDoc || (typeof document !== "undefined" ? document : null);
    if (!doc) {
      return { locale: target, textNodes: 0, attrs: 0 };
    }
    if (doc.documentElement) {
      doc.documentElement.lang = target === "en" ? "en" : "zh-CN";
    }
    const start = doc.body || doc.documentElement;
    if (!start) {
      return { locale: target, textNodes: 0, attrs: 0 };
    }

    const res = applyLocaleToSubtree(start, target);
    if (target === "en") ensureObserver(doc);
    return { locale: target, textNodes: res.textNodes, attrs: res.attrs };
  }

  window.__rootvI18n = {
    DICT_EN,
    translateText,
    applyLocale,
    get currentLocale() {
      return currentLocale;
    },
  };
})();
