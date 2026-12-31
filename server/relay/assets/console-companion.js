/* RooTV Console Companion Bundle (lazy-loaded)
 * 包含：ESP32 小电视伴侣卡片渲染与交互、Web Audio 纯合成环境白噪音、
 * 海报数字相框全屏浮层控制器、iOS 快捷指令 / rootv:// 快捷入口卡片。
 */
(() => {
  "use strict";
  if (window.__rootvCompanion && window.__rootvCompanion.__ready) return;

  const COMP_MODES = [
    ["off", "关闭"],
    ["mirror", "桌面观影联动"],
    ["pomodoro", "番茄钟专注"],
    ["photoframe", "海报数字相框"],
  ];
  const COMP_NOISES = [
    ["off", "静音"],
    ["rain", "雨声"],
    ["fireplace", "壁炉"],
    ["ocean", "海浪"],
    ["cafe", "咖啡馆"],
  ];
  const SHORTCUT_DEFS = [
    { id: "continue", title: "继续观看", desc: "一键续播最近观看的节目", hash: "#/action/continue", url: "rootv://action/continue" },
    { id: "tv-mode", title: "客厅 TV 模式", desc: "切换 10 英尺大字遥控视图", hash: "#/action/tv-mode", url: "rootv://action/tv-mode" },
    { id: "mute-tv", title: "小电视静音", desc: "一键静音当前在线小电视", hash: "#/action/mute-tv", url: "rootv://action/mute-tv" },
    { id: "pause-pc", title: "暂停电脑播放", desc: "快速暂停正在播放的视频", hash: "#/action/pause-pc", url: "rootv://action/pause-pc" },
    { id: "vault-lock", title: "锁定私密保险箱", desc: "立即锁定全部会话保险箱", hash: "#/action/vault-lock", url: "rootv://action/vault-lock" },
    { id: "remote", title: "手机遥控面板", desc: "直达遥控与伴侣控制界面", hash: "#/remote", url: "rootv://remote" },
  ];

  let lastPomoTickKey = "";
  function postNativeBridge(payload) {
    if (typeof postRootvWindow === "function") return postRootvWindow(payload);
    try {
      const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvWindow;
      if (h && typeof h.postMessage === "function") {
        h.postMessage(payload);
        return true;
      }
    } catch (_) {}
    return false;
  }
  function emitPomodoroTick(st) {
    const s = st || (typeof comp !== "undefined" && comp && comp.state) || {};
    const p = s.pomodoro || {};
    const running = !!(s.mode === "pomodoro" && p.running);
    let label = "";
    if (running) {
      if (typeof formatMenuPomoLabel === "function") {
        label = formatMenuPomoLabel({ running: true, remainSec: p.remaining_sec });
      } else {
        const sec = Number(p.remaining_sec);
        if (Number.isFinite(sec) && sec >= 0) {
          const total = Math.floor(sec);
          label = `🍅 ${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
        }
      }
    }
    const key = `${running ? 1 : 0}|${label}`;
    const holder = typeof comp !== "undefined" && comp ? comp : null;
    const prev = holder ? (holder.lastPomoTickKey || "") : lastPomoTickKey;
    if (key === prev) return false;
    if (holder) holder.lastPomoTickKey = key;
    else lastPomoTickKey = key;
    return postNativeBridge({ action: "pomodoroTick", running, label });
  }

  function copyQuickText(text, label) {
    hapticTap(10);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toast(`已复制${label}`)).catch(() => toast(text));
    } else {
      toast(text);
    }
  }

  function renderShortcutsCard() {
    const box = $("shortcutsCard");
    if (!box) return;
    const base = location.origin + location.pathname;
    box.innerHTML = SHORTCUT_DEFS.map((s) => {
      const httpUrl = base + s.hash;
      return `<div class="sc-row"><div class="sc-tx"><b>${esc(s.title)}</b><small>${esc(s.desc)} · ${esc(s.hash)}</small></div>
      <div class="sc-acts"><button type="button" class="ghost sm" data-sc-copy="${esc(httpUrl)}" data-sc-lbl="网页链接">复制网页链接</button><button type="button" class="ghost sm" data-sc-copy="${esc(s.url)}" data-sc-lbl="macOS 链接">复制 rootv://</button></div></div>`;
    }).join("") + `<p class="sc-guide">iOS 快捷指令设置 3 步：① 打开「快捷指令」App 新建快捷指令 → ② 添加操作「打开 URL」并粘贴上方网页链接 → ③ 添加到主屏幕或通过 Siri 呼出。macOS 上可直接使用 <code>rootv://</code> 链接唤起软件。</p>`;
  }

  function stopAmbientNoise() {
    if (comp.noiseStop) {
      try { comp.noiseStop(); } catch (_) {}
      comp.noiseStop = null;
    }
    comp.noiseKind = "off";
  }

  function startAmbientNoise(kind) {
    stopAmbientNoise();
    if (!kind || kind === "off") return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!comp.noiseCtx) comp.noiseCtx = new AC();
      const ctx = comp.noiseCtx;
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      const bufLen = ctx.sampleRate * 2;
      const buf = ctx.createBuffer(1, bufLen, ctx.sampleRate);
      const data = buf.getChannelData(0);
      let lastOut = 0;
      for (let i = 0; i < bufLen; i++) {
        const white = Math.random() * 2 - 1;
        if (kind === "fireplace" || kind === "ocean") {
          data[i] = (lastOut + 0.02 * white) / 1.02;
          lastOut = data[i];
          data[i] *= 2.8;
        } else {
          data[i] = white * 0.45;
        }
      }
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.loop = true;
      const filter = ctx.createBiquadFilter();
      filter.type = kind === "cafe" ? "bandpass" : "lowpass";
      filter.frequency.value = kind === "rain" ? 1400 : kind === "fireplace" ? 420 : kind === "ocean" ? 360 : 900;
      const gain = ctx.createGain();
      gain.gain.value = kind === "ocean" ? 0.14 : 0.1;
      let lfo = null, lfoGain = null;
      if (kind === "ocean") {
        lfo = ctx.createOscillator();
        lfo.frequency.value = 0.12;
        lfoGain = ctx.createGain();
        lfoGain.gain.value = 0.08;
        lfo.connect(lfoGain).connect(gain.gain);
        lfo.start();
      }
      src.connect(filter).connect(gain).connect(ctx.destination);
      src.start();
      comp.noiseKind = kind;
      comp.noiseStop = () => {
        try { src.stop(); src.disconnect(); } catch (_) {}
        try { if (lfo) { lfo.stop(); lfo.disconnect(); } } catch (_) {}
        try { if (lfoGain) { lfoGain.disconnect(); } } catch (_) {}
        try { filter.disconnect(); gain.disconnect(); } catch (_) {}
      };
    } catch (_) {}
  }

  function openPhotoFrame() {
    const pf = (comp.state && comp.state.photoframe) || {};
    const cur = pf.current;
    if (cur && cur.poster && $("photoFrameOverlay")) {
      $("pfFullImg").src = cur.poster;
      $("pfFullTitle").textContent = cur.title || "";
      $("pfFullIdx").textContent = `${(pf.index || 0) + 1} / ${pf.total || 1}`;
      $("photoFrameOverlay").hidden = false;
    }
  }

  function closePhotoFrame() {
    if ($("photoFrameOverlay")) $("photoFrameOverlay").hidden = true;
  }

  function renderCompanionCard() {
    const box = $("companionCard");
    if (!box) return;
    if (isGuest()) { box.hidden = true; return; }
    box.hidden = false;
    const st = comp.state || { mode: "off", pomodoro: {}, photoframe: {}, mirror: {} };
    const mode = st.mode || "off";
    const modesHTML = `<div class="comp-modes" role="group" aria-label="伴侣模式">${COMP_MODES.map(([id, label]) => `<button type="button" data-comp-mode="${id}" aria-pressed="${mode === id}">${label}</button>`).join("")}</div>`;
    let bodyHTML = `<p class="hint">选择一种伴侣模式，让桌面端与 ESP32 小电视深度联动。</p>`;
    if (mode === "mirror") {
      const np = (st.mirror && st.mirror.now_playing) || {};
      bodyHTML = `<div class="comp-mirror"><b>${esc(np.title || "当前没有正在播放的视频")}</b><small>${np.duration ? `${formatPomodoroClock(np.position)} / ${formatPomodoroClock(np.duration)} · ` : ""}${np.paused ? "已暂停" : np.title ? "正在联动播放" : "开始播放后自动同步进度与状态"}</small></div>`;
    } else if (mode === "pomodoro") {
      const p = st.pomodoro || {};
      const phaseTxt = p.phase === "break" ? "休息时间" : "专注时间";
      bodyHTML = `<div class="comp-pomo"><div class="comp-clock" id="compPomoClock">${esc(formatPomodoroClock(p.remaining_sec ?? (p.work_min || 25) * 60))}</div>
        <div class="vault-acts"><span class="lcache-pill on">${phaseTxt} · 已完成 ${p.completed_rounds || 0} 轮</span>
        <button type="button" class="btn pri sm" data-pomo-act="${p.running ? "pause" : "start"}">${p.running ? "暂停" : "开始专注"}</button>
        <button type="button" class="ghost sm" data-pomo-act="reset">重置</button>
        <button type="button" class="ghost sm" data-pomo-act="skip">跳过阶段</button></div></div>
        <div class="comp-noises" role="group" aria-label="环境白噪音">${COMP_NOISES.map(([id, lbl]) => `<button type="button" data-pomo-noise="${id}" aria-pressed="${(p.noise || "off") === id}">${lbl}</button>`).join("")}</div>`;
    } else if (mode === "photoframe") {
      const pf = st.photoframe || {};
      const cur = pf.current || null;
      const thumb = cur && cur.poster ? `<img src="${esc(cur.poster)}" alt="">` : ic("image", 24);
      bodyHTML = `<div class="comp-pf"><div class="comp-pf-thumb">${thumb}</div>
        <div><b>${esc((cur && cur.title) || "暂无已匹配海报")}</b><p class="hint" style="margin:4px 0 10px">第 ${pf.total ? (pf.index || 0) + 1 : 0} / ${pf.total || 0} 张 · 每 ${pf.interval_sec || 20} 秒轮播</p>
        <div class="vault-acts"><button type="button" class="ghost sm" data-pf-act="prev">上一张</button><button type="button" class="ghost sm" data-pf-act="next">下一张</button><button type="button" class="btn pri sm" data-pf-full="1"${cur && cur.poster ? "" : " disabled"}>全屏相框</button></div></div></div>`;
    }
    box.innerHTML = `<div class="comp-head"><div><h2>ESP32 小电视伴侣</h2><small>桌面联动 · 专注番茄钟与白噪音 · 片库海报相框</small></div>${modesHTML}</div><div class="comp-body">${bodyHTML}</div>`;
    emitPomodoroTick(st);
  }

  function bindCompanionEvents() {
    if ($("shortcutsCard")) {
      $("shortcutsCard").addEventListener("click", (e) => {
        const b = e.target.closest("[data-sc-copy]");
        if (b) copyQuickText(b.dataset.scCopy, b.dataset.scLbl || "链接");
      });
    }
    if ($("companionCard")) {
      $("companionCard").addEventListener("click", (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        if (b.dataset.compMode) compSetMode(b.dataset.compMode);
        else if (b.dataset.pomoAct) compPomoAction(b.dataset.pomoAct);
        else if (b.dataset.pomoNoise) {
          const noise = b.dataset.pomoNoise;
          compPomoAction("config", { noise });
          if (noise === "off") stopAmbientNoise();
          else startAmbientNoise(noise);
        } else if (b.dataset.pfAct) compPfAction(b.dataset.pfAct);
        else if (b.dataset.pfFull) openPhotoFrame();
      });
    }
    if ($("pfCloseBtn")) $("pfCloseBtn").onclick = closePhotoFrame;
  }

  bindCompanionEvents();

  window.__rootvCompanion = {
    __ready: true,
    SHORTCUT_DEFS,
    COMP_MODES,
    COMP_NOISES,
    copyQuickText,
    renderShortcutsCard,
    startAmbientNoise,
    stopAmbientNoise,
    openPhotoFrame,
    closePhotoFrame,
    renderCompanionCard,
    emitPomodoroTick,
  };
})();
