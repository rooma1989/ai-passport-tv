import Cocoa
import WebKit

private final class CNWeakScriptHandler: NSObject, WKScriptMessageHandler {
    weak var delegate: WKScriptMessageHandler?
    init(_ delegate: WKScriptMessageHandler) {
        self.delegate = delegate
    }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        delegate?.userContentController(userContentController, didReceive: message)
    }
}

private final class CNPipDragBar: NSView {
    private var hoverArea: NSTrackingArea?
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let old = hoverArea { removeTrackingArea(old) }
        let area = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self, userInfo: nil)
        addTrackingArea(area)
        hoverArea = area
    }
    override func mouseEntered(with event: NSEvent) {
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.16
            animator().alphaValue = 1.0
        }
    }
    override func mouseExited(with event: NSEvent) {
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.22
            animator().alphaValue = 0.22
        }
    }
    override func mouseDown(with event: NSEvent) {
        window?.performDrag(with: event)
    }
}

final class CNPlatformWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let webView: WKWebView
    private let barView = NSView()
    private let sepView = NSView()
    private let pipOverlayBar = CNPipDragBar()
    private let pipRestoreButton = NSButton(title: "还原", target: nil, action: nil)
    private let pipCloseButton = NSButton(title: "×", target: nil, action: nil)
    private let backButton = NSButton()
    private let forwardButton = NSButton()
    private let reloadButton = NSButton()
    private let siteBadge = NSTextField(labelWithString: "腾讯视频")
    private let titleLabel = NSTextField(labelWithString: "")
    private let statusLabel = NSTextField(labelWithString: "")
    private let nextEpButton = NSButton(title: "下一集", target: nil, action: nil)
    private let danmakuButton = NSButton(title: "弹幕", target: nil, action: nil)
    private let speedButton = NSButton(title: "1×", target: nil, action: nil)
    private let volumeSlider = NSSlider(value: 1.0, minValue: 0.0, maxValue: 1.0, target: nil, action: nil)
    private let pinButton = NSButton(title: "置顶", target: nil, action: nil)
    private let pipButton = NSButton(title: "画中画", target: nil, action: nil)
    private let theaterButton = NSButton(title: "完整网页", target: nil, action: nil)
    private let syncButton = NSButton(title: "同步登录", target: nil, action: nil)
    private let favButton = NSButton(title: "收藏到 RooTV", target: nil, action: nil)

    private var currentSite: String = "qq"
    private var isLoginMode: Bool = false
    private var theaterMode: Bool = true
    private var pipMode: Bool = false
    private var isAlwaysOnTop: Bool = false
    private var isTransitioningFullScreen: Bool = false
    private var pendingPipAfterFullScreen: Bool = false
    private var restoreTheaterAfterFullscreen: Bool?
    private var savedNormalFrame: NSRect?
    private var lastSyncedLoggedIn: Bool?
    private var siteBadgeLeadingConstraint: NSLayoutConstraint?
    private var reloadButtonLeadingConstraint: NSLayoutConstraint?
    private var statusTrailingToQuickConstraint: NSLayoutConstraint?
    private var statusTrailingToPinConstraint: NSLayoutConstraint?
    private var barHeightConstraint: NSLayoutConstraint?
    private var lastRequestedURL: URL?
    private var loadGeneration: Int = 0
    private var autoRetryCount: Int = 0
    private var isAutoRetrying: Bool = false
    private var hasWarmedCookieStore: Bool = false
    private var preferredPlaybackRate: Double = 1.0
    private var lastVolumeSliderChangeAt: CFAbsoluteTime = 0
    private var baseStatusText: String = ""
    private var statusResetWorkItem: DispatchWorkItem?
    private var watchdogWorkItem: DispatchWorkItem?
    private var earlyTheaterWorkItem: DispatchWorkItem?
    private var delayedCacheCleanupWorkItem: DispatchWorkItem?
    private var isUnloadedForClose: Bool = false

    private static let delayedCacheCleanupDelay: TimeInterval = 60.0
    private static let cacheOnlyWebsiteDataTypes: Set<String> = [
        WKWebsiteDataTypeMemoryCache,
        WKWebsiteDataTypeDiskCache,
    ]

    var currentPlaybackSummary: (active: Bool, title: String, siteLabel: String, paused: Bool, position: Double, duration: Double, rate: Double) = (
        active: false,
        title: "",
        siteLabel: "",
        paused: true,
        position: 0.0,
        duration: 0.0,
        rate: 1.0
    )

    var onSessionSync: ((String, Bool, String) -> Void)?
    var onFavorite: ((String, String, String) -> Void)?
    var onWindowClosed: ((String) -> Void)?
    var onPlaybackStateChanged: ((_ active: Bool, _ site: String, _ title: String, _ url: String, _ pip: Bool, _ pinned: Bool) -> Void)?
    var onTelemetry: (([String: Any]) -> Void)?

    var isWindowOpen: Bool {
        window?.isVisible == true || window?.isMiniaturized == true
    }

    private static let authCookieNames: [String: Set<String>] = [
        "qq": ["vqq_vusession", "vqq_access_token", "main_login", "p_skey", "skey", "uin"],
        "youku": ["P_pck_rm", "yktk", "ytid", "_nk_", "u_l_v_t"],
        "iqiyi": ["P00001", "P00003"],
        "mgtv": ["HDCN", "mgtv_token", "uuid"],
    ]

    private static let domainSuffix: [String: String] = [
        "qq": "qq.com",
        "youku": "youku.com",
        "iqiyi": "iqiyi.com",
        "mgtv": "mgtv.com",
    ]

    private static let siteLabels: [String: String] = [
        "qq": "腾讯视频",
        "youku": "优酷",
        "iqiyi": "爱奇艺",
        "mgtv": "芒果 TV",
    ]

    private static let playbackSpeedCycle: [Double] = [1.0, 1.25, 1.5, 2.0, 0.75]

    private static let mediaBridgeScript = """
    (function() {
      var pipEl = null;
      var inPip = false;
      var fsEl = null;
      var fsTarget = null;
      var inFs = false;
      function send(payload) {
        try {
          if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rootvCNPlayer) {
            window.webkit.messageHandlers.rootvCNPlayer.postMessage(payload);
          }
        } catch (_) {}
      }
      function setPipState(on, target) {
        var next = !!on;
        var el = next ? (target || document.querySelector("video") || document.documentElement) : null;
        if (inPip === next && pipEl === el) return;
        inPip = next;
        pipEl = el;
        try {
          var ev = new Event(next ? "enterpictureinpicture" : "leavepictureinpicture");
          if (target && target.dispatchEvent) target.dispatchEvent(ev);
          else if (next && el && el.dispatchEvent) el.dispatchEvent(ev);
        } catch (_) {}
      }
      function dispatchFsChange(target) {
        var names = ["fullscreenchange", "webkitfullscreenchange"];
        for (var i = 0; i < names.length; i++) {
          try {
            var ev = new Event(names[i], { bubbles: true });
            if (target && target.dispatchEvent) target.dispatchEvent(ev);
          } catch (_) {}
          try {
            document.dispatchEvent(new Event(names[i], { bubbles: true }));
          } catch (_) {}
        }
        try { window.dispatchEvent(new Event("resize")); } catch (_) {}
      }
      window.__rootvSetCNPipState = function(on) {
        setPipState(on, on ? (pipEl || document.querySelector("video")) : pipEl);
        scheduleTelemetry(true);
      };
      window.__rootvSetCNFullscreenState = function(on) {
        var next = !!on;
        var prev = fsEl;
        inFs = next;
        fsEl = next ? (fsTarget || document.querySelector("#ykPlayer, #main-player, #flashbox, .iqp-player, #mgtv-player-wrap, video") || document.documentElement) : null;
        dispatchFsChange(next ? fsEl : prev);
        scheduleTelemetry(true);
      };
      function getActiveVideo() {
        var videos = document.querySelectorAll("video");
        var best = null, bestScore = -1;
        for (var i = 0; i < videos.length; i++) {
          var v = videos[i];
          var r = v.getBoundingClientRect();
          var area = r.width * r.height;
          if (area <= 0 && v.readyState < 1) continue;
          var score = area + ((!v.paused && !v.ended) ? 10000000 : 0) + (v.readyState >= 1 ? 500000 : 0);
          if (score > bestScore) { bestScore = score; best = v; }
        }
        return best;
      }
      var lastTelAt = 0;
      var telTimer = 0;
      function emitTelemetry(force) {
        if (document.hidden) return;
        var now = Date.now();
        if (!force && now - lastTelAt < 180) return;
        var v = getActiveVideo();
        if (!v) return;
        lastTelAt = now;
        var dur = (isFinite(v.duration) && v.duration > 0) ? v.duration : 0;
        var pos = (isFinite(v.currentTime) && v.currentTime >= 0) ? v.currentTime : 0;
        var vol = (typeof v.volume === "number" && isFinite(v.volume)) ? Math.round(Math.max(0, Math.min(1, v.volume)) * 100) : 100;
        var rate = (typeof v.playbackRate === "number" && isFinite(v.playbackRate)) ? v.playbackRate : 1;
        send({
          action: "telemetry",
          paused: !!v.paused,
          position: pos,
          duration: dur,
          volume: vol,
          muted: !!v.muted,
          rate: rate,
          fullscreen: !!inFs,
          pip: !!inPip
        });
      }
      function scheduleTelemetry(force) {
        if (force) {
          if (telTimer) { clearTimeout(telTimer); telTimer = 0; }
          emitTelemetry(true);
          return;
        }
        if (telTimer) return;
        telTimer = setTimeout(function() {
          telTimer = 0;
          emitTelemetry(false);
        }, 120);
      }
      window.__rootvCNPreferredRate = null;
      window.__rootvCNEmitTelemetry = function() { emitTelemetry(true); };
      function isVisibleClickable(el) {
        if (!el || !el.getBoundingClientRect) return false;
        if (el.disabled || el.getAttribute("disabled") !== null) return false;
        if (el.getAttribute("aria-disabled") === "true") return false;
        var st = window.getComputedStyle(el);
        if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") <= 0.05) return false;
        if (st.pointerEvents === "none") return false;
        var r = el.getBoundingClientRect();
        return r.width > 4 && r.height > 4;
      }
      function findVisibleBySelectors(selectors) {
        for (var i = 0; i < selectors.length; i++) {
          var list;
          try { list = document.querySelectorAll(selectors[i]); } catch (_) { continue; }
          for (var j = 0; j < list.length; j++) {
            if (isVisibleClickable(list[j])) return list[j];
          }
        }
        return null;
      }
      function findNextEpisodeButton() {
        var selectors = [
          '.txp_btn_next_u',
          '.txp_btn_next',
          '[data-role="txp-ui-next-btn"]',
          '.kui-next-icon-0',
          '.icon-next',
          '[class*="next-icon"]',
          '.iqp-btn-next',
          '[data-player-hook="nextbtn"]',
          '.mango-control-next',
          '.m-player-next',
          '[class*="btn-next"]'
        ];
        var el = findVisibleBySelectors(selectors);
        if (el) return el;
        var candidates = document.querySelectorAll('button, a, [role="button"]');
        for (var i = 0; i < candidates.length; i++) {
          var c = candidates[i];
          if (!isVisibleClickable(c)) continue;
          var aria = (c.getAttribute("aria-label") || "").trim();
          var title = (c.getAttribute("title") || "").trim();
          var text = (c.textContent || "").trim();
          if (aria.indexOf("下一集") !== -1 || title.indexOf("下一集") !== -1 || text.indexOf("下一集") !== -1) {
            return c;
          }
        }
        return null;
      }
      function findDanmakuSwitch() {
        var selectors = [
          '.txp_barrage_switch',
          '[data-role="txp-ui-barrage-switch"]',
          '.barrage-switch',
          '[class*="danmu"][class*="switch"]',
          '.turn-on-danmu',
          '.turn-off-danmu',
          '.iqp-barrage-switch',
          '[data-player-hook="barragebtn"]',
          '.mango-danmu-switch',
          '[class*="danmu"][class*="btn"]'
        ];
        var el = findVisibleBySelectors(selectors);
        if (el) return el;
        var candidates = document.querySelectorAll('button, a, [role="button"], [role="switch"], div[aria-label], span[aria-label], div[title], span[title]');
        for (var i = 0; i < candidates.length; i++) {
          var c = candidates[i];
          var tag = (c.tagName || "").toUpperCase();
          if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") continue;
          if (!isVisibleClickable(c)) continue;
          var aria = (c.getAttribute("aria-label") || "").trim();
          var title = (c.getAttribute("title") || "").trim();
          if (aria.indexOf("弹幕") !== -1 || title.indexOf("弹幕") !== -1) {
            return c;
          }
        }
        return null;
      }
      function applyPreferredRate(v) {
        if (!v || typeof window.__rootvCNPreferredRate !== "number" || !isFinite(window.__rootvCNPreferredRate)) return;
        var target = Math.max(0.5, Math.min(2.0, window.__rootvCNPreferredRate));
        if (Math.abs((v.playbackRate || 1) - target) > 0.01) {
          try { v.playbackRate = target; } catch (_) {}
        }
      }
      window.__rootvCNExec = function(cmd, payload) {
        payload = payload || {};
        if (cmd === "next_episode") {
          var nextBtn = findNextEpisodeButton();
          if (nextBtn) {
            try { nextBtn.click(); } catch (_) {}
            send({ action: "shortcut_feedback", kind: "next_episode", ok: true, message: "已切换下一集" });
            return true;
          }
          send({ action: "shortcut_feedback", kind: "next_episode", ok: false, message: "未找到下一集按钮" });
          return false;
        }
        if (cmd === "toggle_danmaku") {
          var dmBtn = findDanmakuSwitch();
          if (dmBtn) {
            try { dmBtn.click(); } catch (_) {}
            send({ action: "shortcut_feedback", kind: "danmaku", ok: true, message: "已切换弹幕" });
            return true;
          }
          send({ action: "shortcut_feedback", kind: "danmaku", ok: false, message: "未找到弹幕开关" });
          return false;
        }
        if (cmd === "rate") {
          if (typeof payload.rate === "number" && isFinite(payload.rate)) {
            var r = Math.max(0.5, Math.min(2.0, payload.rate));
            window.__rootvCNPreferredRate = r;
            var rv = getActiveVideo();
            if (rv) {
              try { rv.playbackRate = r; } catch (_) {}
              scheduleTelemetry(true);
            }
            return true;
          }
          return false;
        }
        var v = getActiveVideo();
        if (!v) return false;
        try {
          if (cmd === "pause") { v.pause(); }
          else if (cmd === "resume") { var pr = v.play(); if (pr && pr.catch) pr.catch(function(){}); }
          else if (cmd === "toggle") { if (v.paused) { var pt = v.play(); if (pt && pt.catch) pt.catch(function(){}); } else { v.pause(); } }
          else if (cmd === "seek") {
            var dur = (isFinite(v.duration) && v.duration > 0) ? v.duration : 0;
            var next = v.currentTime || 0;
            if (typeof payload.position === "number" && isFinite(payload.position)) next = payload.position;
            else if (typeof payload.delta === "number" && isFinite(payload.delta)) next = (v.currentTime || 0) + payload.delta;
            if (next < 0) next = 0;
            if (dur > 0 && next > dur) next = dur;
            v.currentTime = next;
          }
          else if (cmd === "volume") {
            if (typeof payload.volume === "number" && isFinite(payload.volume)) {
              var vol = Math.max(0, Math.min(100, payload.volume));
              v.volume = vol / 100;
              if (vol > 0 && v.muted) v.muted = false;
            }
          }
          else if (cmd === "mute") {
            v.muted = (typeof payload.muted === "boolean") ? payload.muted : !v.muted;
          }
          scheduleTelemetry(true);
          return true;
        } catch (_) {
          return false;
        }
      };
      function kickVideoLayer(v) {
        if (!v || !v.style) return;
        try {
          var prevWillChange = v.style.willChange;
          var prevOpacity = v.style.opacity;
          v.style.willChange = "transform, opacity";
          v.style.opacity = "0.999";
          void v.offsetHeight;
          requestAnimationFrame(function() {
            try {
              v.style.opacity = prevOpacity;
              v.style.willChange = prevWillChange;
              void v.offsetHeight;
            } catch (_) {}
          });
        } catch (_) {}
      }
      window.__rootvCNKickVideoRepaint = function() {
        var videos = document.querySelectorAll("video");
        for (var i = 0; i < videos.length; i++) {
          kickVideoLayer(videos[i]);
        }
        try { window.dispatchEvent(new Event("resize")); } catch (_) {}
      };
      window.__rootvCNStopTimers = function() {
        if (telTimer) { clearTimeout(telTimer); telTimer = 0; }
        if (window.__rootvCNTelemetryInterval) {
          clearInterval(window.__rootvCNTelemetryInterval);
          window.__rootvCNTelemetryInterval = 0;
        }
        if (window.__rootvTheaterTimer) {
          clearInterval(window.__rootvTheaterTimer);
          window.__rootvTheaterTimer = 0;
        }
        if (window.__rootvTheaterObserverTimer) {
          clearTimeout(window.__rootvTheaterObserverTimer);
          window.__rootvTheaterObserverTimer = 0;
        }
        if (window.__rootvTheaterObserver) {
          try { window.__rootvTheaterObserver.disconnect(); } catch (_) {}
          window.__rootvTheaterObserver = null;
        }
      };
      var isHttpPage = (location.protocol === "http:" || location.protocol === "https:");
      if (window === window.top && isHttpPage) {
        window.__rootvCNTelemetryInterval = setInterval(function() { emitTelemetry(false); }, 1500);
      }
      var telEvents = ["play", "pause", "seeked", "volumechange", "ratechange", "loadedmetadata", "playing"];
      for (var ti = 0; ti < telEvents.length; ti++) {
        (function(evName) {
          document.addEventListener(evName, function(e) {
            if (e.target && e.target.tagName === "VIDEO") {
              if (evName === "play" || evName === "pause") kickVideoLayer(e.target);
              if (evName === "loadedmetadata" || evName === "playing") applyPreferredRate(e.target);
              scheduleTelemetry(evName === "play" || evName === "pause" || evName === "seeked");
            }
          }, true);
        })(telEvents[ti]);
      }
      document.addEventListener("webkitendfullscreen", function(e) {
        if (e && e.target && e.target.tagName === "VIDEO") {
          var targetVideo = e.target;
          kickVideoLayer(targetVideo);
          setTimeout(function() { kickVideoLayer(targetVideo); }, 80);
        } else {
          window.__rootvCNKickVideoRepaint();
        }
      }, true);
      try {
        Object.defineProperty(document, "pictureInPictureEnabled", {
          configurable: true,
          get: function() { return true; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "pictureInPictureElement", {
          configurable: true,
          get: function() { return pipEl; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "fullscreenEnabled", {
          configurable: true,
          get: function() { return true; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "webkitFullscreenEnabled", {
          configurable: true,
          get: function() { return true; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "fullscreenElement", {
          configurable: true,
          get: function() { return fsEl; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "webkitFullscreenElement", {
          configurable: true,
          get: function() { return fsEl; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "webkitCurrentFullScreenElement", {
          configurable: true,
          get: function() { return fsEl; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(document, "webkitIsFullScreen", {
          configurable: true,
          get: function() { return inFs; }
        });
      } catch (_) {}
      try {
        Object.defineProperty(HTMLVideoElement.prototype, "webkitDisplayingFullscreen", {
          configurable: true,
          get: function() { return inFs; }
        });
      } catch (_) {}
      function reqFs() {
        fsTarget = this;
        send({ action: "fullscreen", on: true });
        return Promise.resolve();
      }
      try { Element.prototype.requestFullscreen = reqFs; } catch (_) {}
      try { Element.prototype.webkitRequestFullscreen = reqFs; } catch (_) {}
      try { Element.prototype.webkitRequestFullScreen = reqFs; } catch (_) {}
      function exitFs() {
        send({ action: "fullscreen", on: false });
        return Promise.resolve();
      }
      try { document.exitFullscreen = exitFs; } catch (_) {}
      try { document.webkitExitFullscreen = exitFs; } catch (_) {}
      try { document.webkitCancelFullScreen = exitFs; } catch (_) {}
      function enterVideoFs() {
        fsTarget = this;
        send({ action: "fullscreen", on: true });
      }
      function exitVideoFs() {
        send({ action: "fullscreen", on: false });
      }
      try { HTMLVideoElement.prototype.webkitEnterFullscreen = enterVideoFs; } catch (_) {}
      try { HTMLVideoElement.prototype.webkitEnterFullScreen = enterVideoFs; } catch (_) {}
      try { HTMLVideoElement.prototype.webkitExitFullscreen = exitVideoFs; } catch (_) {}
      try { HTMLVideoElement.prototype.webkitExitFullScreen = exitVideoFs; } catch (_) {}
      try {
        HTMLVideoElement.prototype.requestPictureInPicture = function() {
          var self = this;
          setPipState(true, self);
          send({ action: "pip", on: true });
          return Promise.resolve({ width: self.videoWidth || 1280, height: self.videoHeight || 720, addEventListener: function() {}, removeEventListener: function() {} });
        };
      } catch (_) {}
      try {
        document.exitPictureInPicture = function() {
          var prev = pipEl;
          setPipState(false, prev);
          send({ action: "pip", on: false });
          return Promise.resolve();
        };
      } catch (_) {}
      try {
        var origSupports = HTMLVideoElement.prototype.webkitSupportsPresentationMode;
        HTMLVideoElement.prototype.webkitSupportsPresentationMode = function(mode) {
          if (mode === "picture-in-picture" || mode === "fullscreen") return true;
          if (typeof origSupports === "function") return origSupports.call(this, mode);
          return false;
        };
      } catch (_) {}
      try {
        var origSetMode = HTMLVideoElement.prototype.webkitSetPresentationMode;
        HTMLVideoElement.prototype.webkitSetPresentationMode = function(mode) {
          if (mode === "picture-in-picture") {
            setPipState(true, this);
            send({ action: "pip", on: true });
            return;
          }
          if (mode === "fullscreen") {
            fsTarget = this;
            send({ action: "fullscreen", on: true });
            return;
          }
          if (inPip && mode === "inline") {
            setPipState(false, this);
            send({ action: "pip", on: false });
          } else if (inFs && mode === "inline") {
            send({ action: "fullscreen", on: false });
          }
          if (typeof origSetMode === "function") return origSetMode.call(this, mode);
        };
      } catch (_) {}
      document.addEventListener("keydown", function(e) {
        if (e.key === "Escape") {
          if (inPip) {
            setPipState(false, pipEl);
            send({ action: "pip", on: false });
          } else if (inFs) {
            send({ action: "fullscreen", on: false });
          }
        }
      }, true);
    })();
    """

    init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        if #available(macOS 12.3, *) {
            config.preferences.isElementFullscreenEnabled = false
        } else {
            config.preferences.setValue(false, forKey: "fullScreenEnabled")
        }
        config.allowsAirPlayForMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        let prefs = WKWebpagePreferences()
        prefs.allowsContentJavaScript = true
        config.defaultWebpagePreferences = prefs
        config.userContentController.addUserScript(WKUserScript(
            source: Self.mediaBridgeScript,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: false
        ))

        self.webView = WKWebView(frame: .zero, configuration: config)
        self.webView.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15"
        self.webView.setValue(false, forKey: "drawsBackground")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "小鼠电视 · 视频播放"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isMovableByWindowBackground = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 10.0 / 255.0, green: 10.0 / 255.0, blue: 14.0 / 255.0, alpha: 1.0)
        window.minSize = NSSize(width: 960, height: 540)
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("RooTVCNPlatformWindow")
        window.collectionBehavior.insert(.fullScreenPrimary)

        super.init(window: window)
        window.delegate = self

        config.userContentController.add(CNWeakScriptHandler(self), name: "rootvCNPlayer")
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.translatesAutoresizingMaskIntoConstraints = false

        setupLayout(in: window)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    deinit {
        cancelPendingTimers()
        cancelDelayedCacheCleanup()
    }

    private func setupLayout(in window: NSWindow) {
        guard let contentView = window.contentView else { return }

        let bar = barView
        bar.wantsLayer = true
        bar.layer?.backgroundColor = NSColor(srgbRed: 16.0 / 255.0, green: 16.0 / 255.0, blue: 20.0 / 255.0, alpha: 0.96).cgColor
        bar.translatesAutoresizingMaskIntoConstraints = false

        let sep = sepView
        sep.wantsLayer = true
        sep.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.08).cgColor
        sep.translatesAutoresizingMaskIntoConstraints = false

        configureNavButton(backButton, title: "‹", action: #selector(goBack))
        configureNavButton(forwardButton, title: "›", action: #selector(goForward))
        configureNavButton(reloadButton, title: "↻", action: #selector(reloadPage))
        reloadButton.toolTip = "重新加载页面"

        siteBadge.font = .systemFont(ofSize: 12, weight: .semibold)
        siteBadge.textColor = NSColor(srgbRed: 1.0, green: 0.45, blue: 0.25, alpha: 1.0)
        siteBadge.setContentHuggingPriority(.required, for: .horizontal)
        siteBadge.setContentCompressionResistancePriority(.required, for: .horizontal)
        siteBadge.translatesAutoresizingMaskIntoConstraints = false

        titleLabel.font = .systemFont(ofSize: 13, weight: .medium)
        titleLabel.textColor = .labelColor
        titleLabel.lineBreakMode = .byTruncatingTail
        titleLabel.setContentHuggingPriority(.defaultHigh, for: .horizontal)
        titleLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        titleLabel.translatesAutoresizingMaskIntoConstraints = false

        statusLabel.font = .systemFont(ofSize: 11.5, weight: .regular)
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.lineBreakMode = .byTruncatingTail
        statusLabel.setContentHuggingPriority(.defaultLow, for: .horizontal)
        statusLabel.setContentCompressionResistancePriority(.init(100), for: .horizontal)
        statusLabel.translatesAutoresizingMaskIntoConstraints = false

        nextEpButton.bezelStyle = .rounded
        nextEpButton.font = .systemFont(ofSize: 12, weight: .medium)
        nextEpButton.target = self
        nextEpButton.action = #selector(handleNextEpClick)
        nextEpButton.toolTip = "切换到下一集"
        nextEpButton.setContentHuggingPriority(.required, for: .horizontal)
        nextEpButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        nextEpButton.translatesAutoresizingMaskIntoConstraints = false

        danmakuButton.bezelStyle = .rounded
        danmakuButton.font = .systemFont(ofSize: 12, weight: .medium)
        danmakuButton.target = self
        danmakuButton.action = #selector(handleDanmakuClick)
        danmakuButton.toolTip = "开/关弹幕"
        danmakuButton.setContentHuggingPriority(.required, for: .horizontal)
        danmakuButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        danmakuButton.translatesAutoresizingMaskIntoConstraints = false

        speedButton.bezelStyle = .rounded
        speedButton.font = .systemFont(ofSize: 12, weight: .medium)
        speedButton.target = self
        speedButton.action = #selector(handleSpeedCycle)
        speedButton.toolTip = "切换播放倍速（1×/1.25×/1.5×/2×/0.75×）"
        speedButton.setContentHuggingPriority(.required, for: .horizontal)
        speedButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        speedButton.translatesAutoresizingMaskIntoConstraints = false

        volumeSlider.controlSize = .mini
        volumeSlider.isContinuous = true
        volumeSlider.target = self
        volumeSlider.action = #selector(handleVolumeSliderChanged(_:))
        volumeSlider.toolTip = "调节网页音量"
        volumeSlider.setContentHuggingPriority(.required, for: .horizontal)
        volumeSlider.setContentCompressionResistancePriority(.required, for: .horizontal)
        volumeSlider.translatesAutoresizingMaskIntoConstraints = false

        pinButton.bezelStyle = .rounded
        pinButton.font = .systemFont(ofSize: 12, weight: .medium)
        pinButton.target = self
        pinButton.action = #selector(handlePinToggle)
        pinButton.toolTip = "锁定窗口始终浮在所有应用最上层"
        pinButton.setContentHuggingPriority(.required, for: .horizontal)
        pinButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        pinButton.translatesAutoresizingMaskIntoConstraints = false

        pipButton.bezelStyle = .rounded
        pipButton.font = .systemFont(ofSize: 12, weight: .medium)
        pipButton.target = self
        pipButton.action = #selector(handlePipToggle)
        pipButton.setContentHuggingPriority(.required, for: .horizontal)
        pipButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        pipButton.translatesAutoresizingMaskIntoConstraints = false

        theaterButton.bezelStyle = .rounded
        theaterButton.font = .systemFont(ofSize: 12, weight: .medium)
        theaterButton.target = self
        theaterButton.action = #selector(handleTheaterToggle)
        theaterButton.setContentHuggingPriority(.required, for: .horizontal)
        theaterButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        theaterButton.translatesAutoresizingMaskIntoConstraints = false

        syncButton.bezelStyle = .rounded
        syncButton.font = .systemFont(ofSize: 12, weight: .medium)
        syncButton.target = self
        syncButton.action = #selector(handleSyncClick)
        syncButton.setContentHuggingPriority(.required, for: .horizontal)
        syncButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        syncButton.translatesAutoresizingMaskIntoConstraints = false

        favButton.bezelStyle = .rounded
        favButton.font = .systemFont(ofSize: 12, weight: .medium)
        favButton.target = self
        favButton.action = #selector(handleFavClick)
        favButton.setContentHuggingPriority(.required, for: .horizontal)
        favButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        favButton.translatesAutoresizingMaskIntoConstraints = false

        // PiP floating overlay bar (shown only while in native PiP mode)
        pipOverlayBar.wantsLayer = true
        pipOverlayBar.layer?.backgroundColor = NSColor.black.withAlphaComponent(0.58).cgColor
        pipOverlayBar.alphaValue = 0.22
        pipOverlayBar.isHidden = true
        pipOverlayBar.translatesAutoresizingMaskIntoConstraints = false

        pipRestoreButton.bezelStyle = .recessed
        pipRestoreButton.isBordered = true
        pipRestoreButton.font = .systemFont(ofSize: 11, weight: .semibold)
        pipRestoreButton.contentTintColor = .white
        pipRestoreButton.target = self
        pipRestoreButton.action = #selector(handlePipExit)
        pipRestoreButton.translatesAutoresizingMaskIntoConstraints = false

        pipCloseButton.bezelStyle = .recessed
        pipCloseButton.isBordered = false
        pipCloseButton.font = .systemFont(ofSize: 15, weight: .bold)
        pipCloseButton.contentTintColor = .white
        pipCloseButton.target = self
        pipCloseButton.action = #selector(handlePipWindowClose)
        pipCloseButton.translatesAutoresizingMaskIntoConstraints = false

        pipOverlayBar.addSubview(pipRestoreButton)
        pipOverlayBar.addSubview(pipCloseButton)

        contentView.addSubview(bar)
        contentView.addSubview(sep)
        contentView.addSubview(webView)
        contentView.addSubview(pipOverlayBar)

        for v in [backButton, forwardButton, reloadButton, siteBadge, titleLabel, statusLabel, nextEpButton, danmakuButton, speedButton, volumeSlider, pinButton, pipButton, theaterButton, favButton, syncButton] {
            bar.addSubview(v)
        }

        let badgeLead = siteBadge.leadingAnchor.constraint(equalTo: bar.leadingAnchor, constant: 110)
        siteBadgeLeadingConstraint = badgeLead
        let reloadLead = reloadButton.leadingAnchor.constraint(equalTo: bar.leadingAnchor, constant: 76)
        reloadButtonLeadingConstraint = reloadLead
        let statusTrailQuick = statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: nextEpButton.leadingAnchor, constant: -10)
        statusTrailingToQuickConstraint = statusTrailQuick
        let statusTrailPin = statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: pinButton.leadingAnchor, constant: -10)
        statusTrailingToPinConstraint = statusTrailPin
        let barHeight = bar.heightAnchor.constraint(equalToConstant: 44)
        barHeightConstraint = barHeight

        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo: contentView.topAnchor),
            bar.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            bar.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            barHeight,

            sep.topAnchor.constraint(equalTo: bar.bottomAnchor),
            sep.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            sep.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            sep.heightAnchor.constraint(equalToConstant: 1),

            webView.topAnchor.constraint(equalTo: sep.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            webView.bottomAnchor.constraint(equalTo: contentView.bottomAnchor),

            pipOverlayBar.topAnchor.constraint(equalTo: contentView.topAnchor),
            pipOverlayBar.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            pipOverlayBar.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            pipOverlayBar.heightAnchor.constraint(equalToConstant: 32),

            pipCloseButton.trailingAnchor.constraint(equalTo: pipOverlayBar.trailingAnchor, constant: -8),
            pipCloseButton.centerYAnchor.constraint(equalTo: pipOverlayBar.centerYAnchor),
            pipCloseButton.widthAnchor.constraint(equalToConstant: 24),
            pipCloseButton.heightAnchor.constraint(equalToConstant: 24),

            pipRestoreButton.trailingAnchor.constraint(equalTo: pipCloseButton.leadingAnchor, constant: -6),
            pipRestoreButton.centerYAnchor.constraint(equalTo: pipOverlayBar.centerYAnchor),

            backButton.leadingAnchor.constraint(equalTo: bar.leadingAnchor, constant: 76),
            backButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            backButton.widthAnchor.constraint(equalToConstant: 28),
            backButton.heightAnchor.constraint(equalToConstant: 28),

            forwardButton.leadingAnchor.constraint(equalTo: backButton.trailingAnchor, constant: 2),
            forwardButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            forwardButton.widthAnchor.constraint(equalToConstant: 28),
            forwardButton.heightAnchor.constraint(equalToConstant: 28),

            reloadLead,
            reloadButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            reloadButton.widthAnchor.constraint(equalToConstant: 28),
            reloadButton.heightAnchor.constraint(equalToConstant: 28),

            badgeLead,
            siteBadge.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            titleLabel.leadingAnchor.constraint(equalTo: siteBadge.trailingAnchor, constant: 8),
            titleLabel.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            titleLabel.widthAnchor.constraint(lessThanOrEqualToConstant: 280),

            statusLabel.leadingAnchor.constraint(equalTo: titleLabel.trailingAnchor, constant: 10),
            statusLabel.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            statusTrailQuick,

            syncButton.trailingAnchor.constraint(equalTo: bar.trailingAnchor, constant: -12),
            syncButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            favButton.trailingAnchor.constraint(equalTo: syncButton.leadingAnchor, constant: -8),
            favButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            theaterButton.trailingAnchor.constraint(equalTo: favButton.leadingAnchor, constant: -8),
            theaterButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            pipButton.trailingAnchor.constraint(equalTo: theaterButton.leadingAnchor, constant: -8),
            pipButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            pinButton.trailingAnchor.constraint(equalTo: pipButton.leadingAnchor, constant: -8),
            pinButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            volumeSlider.trailingAnchor.constraint(equalTo: pinButton.leadingAnchor, constant: -8),
            volumeSlider.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
            volumeSlider.widthAnchor.constraint(equalToConstant: 64),

            speedButton.trailingAnchor.constraint(equalTo: volumeSlider.leadingAnchor, constant: -6),
            speedButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            danmakuButton.trailingAnchor.constraint(equalTo: speedButton.leadingAnchor, constant: -6),
            danmakuButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            nextEpButton.trailingAnchor.constraint(equalTo: danmakuButton.leadingAnchor, constant: -6),
            nextEpButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),
        ])
    }

    private func configureNavButton(_ button: NSButton, title: String, action: Selector) {
        button.title = title
        button.bezelStyle = .recessed
        button.isBordered = false
        button.font = .systemFont(ofSize: 16, weight: .semibold)
        button.contentTintColor = .labelColor
        button.target = self
        button.action = action
        button.translatesAutoresizingMaskIntoConstraints = false
    }

    // MARK: - Public API

    func open(site: String, url: URL, title: String, isLogin: Bool) {
        guard let suffix = Self.domainSuffix[site],
              let host = url.host?.lowercased(),
              host == suffix || host.hasSuffix("." + suffix) else {
            return
        }
        cancelDelayedCacheCleanup()
        cancelPendingTimers()
        if pipMode {
            setPipMode(false, animated: false, notifyState: false)
        } else {
            savedNormalFrame = nil
            pipOverlayBar.isHidden = true
            setTrafficLightsHidden(false)
            window?.collectionBehavior = [.fullScreenPrimary]
            window?.minSize = NSSize(width: 960, height: 540)
            if window?.styleMask.contains(.fullScreen) != true {
                setTopBarHidden(false)
            }
        }
        if window?.styleMask.contains(.fullScreen) != true {
            isTransitioningFullScreen = false
        }
        pendingPipAfterFullScreen = false
        restoreTheaterAfterFullscreen = nil
        isUnloadedForClose = false
        loadGeneration += 1
        autoRetryCount = 0
        isAutoRetrying = false
        lastRequestedURL = url
        currentSite = site
        isLoginMode = isLogin
        let isWatchPage = Self.isWatchURL(site: site, url: url)
        theaterMode = !isLogin && isWatchPage
        lastSyncedLoggedIn = nil
        let label = Self.siteLabels[site] ?? site
        let displayTitle = title.isEmpty ? label : title
        siteBadge.stringValue = label
        titleLabel.stringValue = displayTitle
        currentPlaybackSummary = (
            active: !isLogin,
            title: isLogin ? "" : displayTitle,
            siteLabel: label,
            paused: isLogin,
            position: 0.0,
            duration: 0.0,
            rate: isLogin ? 1.0 : preferredPlaybackRate
        )
        window?.title = "小鼠电视 · \(label)" + (title.isEmpty ? "" : " - \(title)")
        setBaseStatus(isLogin ? "请在页面右上角点击登录并扫码，登录成功后会自动同步" : (theaterMode ? "纯净剧场模式 · 支持 VIP 1080P/4K" : "支持 VIP 1080P/4K 完整播放"))
        favButton.isHidden = isLogin
        pipButton.isHidden = isLogin || !isWatchPage
        theaterButton.isHidden = isLogin || !isWatchPage
        updateQuickControlsVisibility()
        updateSpeedButtonUI(rate: preferredPlaybackRate)
        updatePinButtonUI()
        applyWindowLevel()
        updateChromeForTheaterMode()

        showWindow(nil)
        if let win = window {
            if win.isMiniaturized { win.deminiaturize(nil) }
            win.orderFrontRegardless()
            win.makeKeyAndOrderFront(nil)
        }
        NSApp.activate(ignoringOtherApps: true)
        let gen = loadGeneration
        DispatchQueue.main.async { [weak self] in
            guard let self = self, self.loadGeneration == gen, let win = self.window else { return }
            if win.isMiniaturized { win.deminiaturize(nil) }
            guard win.isVisible else { return }
            win.orderFrontRegardless()
            win.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        notifyPlaybackState(active: !isLogin)
        if !hasWarmedCookieStore {
            webView.configuration.websiteDataStore.httpCookieStore.getAllCookies { [weak self] _ in
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.hasWarmedCookieStore = true
                    self.startLoad(url, generation: gen)
                }
            }
        } else {
            startLoad(url, generation: gen)
        }
    }

    private func cancelPendingTimers() {
        watchdogWorkItem?.cancel()
        watchdogWorkItem = nil
        earlyTheaterWorkItem?.cancel()
        earlyTheaterWorkItem = nil
        statusResetWorkItem?.cancel()
        statusResetWorkItem = nil
    }

    private func cancelDelayedCacheCleanup() {
        delayedCacheCleanupWorkItem?.cancel()
        delayedCacheCleanupWorkItem = nil
    }

    private func scheduleDelayedCacheCleanup(generation: Int) {
        cancelDelayedCacheCleanup()
        let work = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            self.delayedCacheCleanupWorkItem = nil
            guard self.loadGeneration == generation, !self.isWindowOpen else { return }
            let store = self.webView.configuration.websiteDataStore
            let suffixes = Array(Self.domainSuffix.values)
            store.fetchDataRecords(ofTypes: Self.cacheOnlyWebsiteDataTypes) { records in
                let cnRecords = records.filter { rec in
                    let name = rec.displayName.lowercased()
                    return suffixes.contains { name == $0 || name.hasSuffix("." + $0) }
                }
                guard !cnRecords.isEmpty else { return }
                store.removeData(ofTypes: Self.cacheOnlyWebsiteDataTypes, for: cnRecords) {}
            }
        }
        delayedCacheCleanupWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.delayedCacheCleanupDelay, execute: work)
    }

    func pauseForSystemOrBossHide() {
        pauseAllMedia()
    }

    private func pauseAllMedia() {
        let js = """
        (function() {
          if (window.__rootvCNStopTimers) {
            try { window.__rootvCNStopTimers(); } catch (_) {}
          }
          var media = document.querySelectorAll('video,audio');
          for (var i = 0; i < media.length; i++) {
            try { media[i].pause(); } catch (_) {}
          }
        })();
        """
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func setBaseStatus(_ text: String) {
        statusResetWorkItem?.cancel()
        statusResetWorkItem = nil
        baseStatusText = text
        statusLabel.stringValue = text
    }

    private func showTemporaryStatus(_ message: String, duration: TimeInterval = 3.0) {
        let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if statusResetWorkItem == nil {
            baseStatusText = statusLabel.stringValue
        }
        statusResetWorkItem?.cancel()
        statusLabel.stringValue = trimmed
        let restoreText = baseStatusText
        let work = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            self.statusResetWorkItem = nil
            self.statusLabel.stringValue = restoreText
        }
        statusResetWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + duration, execute: work)
    }

    private static func formatPlaybackRate(_ rate: Double) -> String {
        if abs(rate - 1.0) < 0.01 { return "1×" }
        if abs(rate - 1.25) < 0.01 { return "1.25×" }
        if abs(rate - 1.5) < 0.01 { return "1.5×" }
        if abs(rate - 2.0) < 0.01 { return "2×" }
        if abs(rate - 0.75) < 0.01 { return "0.75×" }
        let trimmed = String(format: "%.2f", rate)
            .replacingOccurrences(of: #"\.?0+$"#, with: "", options: .regularExpression)
        return "\(trimmed)×"
    }

    private func updateSpeedButtonUI(rate: Double) {
        let clamped = max(0.5, min(2.0, rate))
        speedButton.title = Self.formatPlaybackRate(clamped)
        let isDefault = abs(clamped - 1.0) < 0.01
        speedButton.contentTintColor = isDefault ? nil : NSColor(srgbRed: 1.0, green: 0.45, blue: 0.25, alpha: 1.0)
    }

    private func updateQuickControlsVisibility() {
        let showQuick = !isLoginMode && !pipMode
        nextEpButton.isHidden = !showQuick
        danmakuButton.isHidden = !showQuick
        speedButton.isHidden = !showQuick
        volumeSlider.isHidden = !showQuick
        if showQuick {
            statusTrailingToPinConstraint?.isActive = false
            statusTrailingToQuickConstraint?.isActive = true
        } else {
            statusTrailingToQuickConstraint?.isActive = false
            statusTrailingToPinConstraint?.isActive = true
        }
    }

    private func startLoad(_ url: URL, generation: Int) {
        guard generation == loadGeneration else { return }
        cancelDelayedCacheCleanup()
        isUnloadedForClose = false
        webView.stopLoading()
        webView.load(URLRequest(url: url, cachePolicy: .useProtocolCachePolicy, timeoutInterval: 20))
        if !isLoginMode && Self.isWatchURL(site: currentSite, url: url) {
            schedulePlayerWatchdog(generation: generation, delay: 9.0)
        }
    }

    private func schedulePlayerWatchdog(generation: Int, delay: TimeInterval) {
        watchdogWorkItem?.cancel()
        let item = DispatchWorkItem { [weak self] in
            guard let self = self,
                  self.loadGeneration == generation,
                  self.window?.isVisible == true,
                  !self.isLoginMode,
                  self.autoRetryCount < 1 else {
                return
            }
            let js = """
            (function() {
              var videos = document.querySelectorAll("video");
              for (var i = 0; i < videos.length; i++) {
                var v = videos[i];
                var r = v.getBoundingClientRect();
                if ((v.readyState >= 1 || v.videoWidth > 0 || !v.paused || v.currentTime > 0 || (v.networkState !== 3 && !v.error)) && (r.width > 100 || v.readyState >= 1 || v.currentSrc || v.src)) {
                  return "ok";
                }
              }
              var modals = document.querySelectorAll("[class*='login'], [class*='qrcode'], [class*='captcha'], [class*='vip-dialog'], [id*='login']");
              for (var j = 0; j < modals.length; j++) {
                var mr = modals[j].getBoundingClientRect();
                var st = window.getComputedStyle(modals[j]);
                if (mr.width > 160 && mr.height > 120 && st.display !== "none" && st.visibility !== "hidden" && parseFloat(st.opacity || "1") > 0.1) {
                  return "modal";
                }
              }
              return "stuck";
            })();
            """
            self.webView.evaluateJavaScript(js) { [weak self] result, error in
                guard let self = self,
                      self.loadGeneration == generation,
                      self.window?.isVisible == true else {
                    return
                }
                if error != nil || (result as? String) == "stuck" {
                    self.triggerAutoRetry(reason: "播放器初始化超时，正在自动重试…")
                }
            }
        }
        watchdogWorkItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: item)
    }

    private func triggerAutoRetry(reason: String) {
        guard autoRetryCount < 1, window?.isVisible == true else { return }
        let currentHTTPURL: URL? = {
            guard let u = webView.url, let s = u.scheme?.lowercased(), s == "http" || s == "https" else { return nil }
            return u
        }()
        guard let url = currentHTTPURL ?? lastRequestedURL else { return }
        autoRetryCount += 1
        isAutoRetrying = true
        cancelPendingTimers()
        loadGeneration += 1
        statusLabel.stringValue = reason
        startLoad(url, generation: loadGeneration)
    }

    private func applyWindowLevel() {
        guard let win = window else { return }
        if win.styleMask.contains(.fullScreen) {
            win.level = .normal
        } else if pipMode || isAlwaysOnTop {
            win.level = .floating
        } else {
            win.level = .normal
        }
    }

    private func updatePinButtonUI() {
        pinButton.title = isAlwaysOnTop ? "已置顶" : "置顶"
        pinButton.contentTintColor = isAlwaysOnTop ? NSColor(srgbRed: 1.0, green: 0.45, blue: 0.25, alpha: 1.0) : nil
    }

    private func notifyPlaybackState(active: Bool) {
        if active && isLoginMode { return }
        let currentHTTPURL: String? = {
            guard let u = webView.url, let s = u.scheme?.lowercased(), s == "http" || s == "https" else { return nil }
            return u.absoluteString
        }()
        let urlStr = currentHTTPURL ?? lastRequestedURL?.absoluteString ?? ""
        onPlaybackStateChanged?(active, currentSite, titleLabel.stringValue, urlStr, pipMode, isAlwaysOnTop)
    }

    func bringToFront(makeKey: Bool = true) {
        guard let win = window else { return }
        cancelDelayedCacheCleanup()
        if win.isMiniaturized { win.deminiaturize(nil) }
        if makeKey {
            win.makeKeyAndOrderFront(nil)
        } else {
            win.orderFront(nil)
        }
        NSApp.activate(ignoringOtherApps: true)
    }

    func orderAboveIfVisible(mainWindow: NSWindow) {
        guard let win = window,
              win.isVisible,
              !win.isMiniaturized,
              !win.styleMask.contains(.fullScreen),
              !mainWindow.styleMask.contains(.fullScreen) else {
            return
        }
        if win.level == .normal {
            win.order(.above, relativeTo: mainWindow.windowNumber)
        }
    }

    func togglePipFromHost() {
        guard window?.isVisible == true, !isLoginMode else { return }
        setPipMode(!pipMode)
    }

    func restoreNormalFrameIfPip() {
        if pipMode {
            setPipMode(false, animated: false)
        }
    }

    func closeFromHost() {
        pauseAllMedia()
        cancelPendingTimers()
        guard let win = window else {
            if !isUnloadedForClose {
                reclaimResourcesForClose(notifyClosed: false)
            }
            return
        }
        if win.isVisible || win.isMiniaturized {
            win.performClose(nil)
            if win.isVisible || win.isMiniaturized {
                win.close()
            }
        } else if !isUnloadedForClose {
            reclaimResourcesForClose(notifyClosed: false)
        }
    }

    private static func doubleValue(_ raw: Any?) -> Double? {
        if let d = raw as? Double { return d.isFinite ? d : nil }
        if let i = raw as? Int { return Double(i) }
        if let n = raw as? NSNumber {
            if CFGetTypeID(n) == CFBooleanGetTypeID() { return nil }
            let d = n.doubleValue
            return d.isFinite ? d : nil
        }
        if let s = raw as? String, let d = Double(s), d.isFinite { return d }
        return nil
    }

    func execRemoteControl(action: String, payload: [String: Any]) {
        guard window?.isVisible == true, !isLoginMode else { return }
        let cmd = action.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch cmd {
        case "stop":
            closeFromHost()
            return
        case "fullscreen":
            let currentlyFull = window?.styleMask.contains(.fullScreen) == true
            let want = (payload["on"] as? Bool) ?? !currentlyFull
            setNativeFullscreen(want)
            return
        case "pip":
            let want = (payload["on"] as? Bool) ?? !pipMode
            setPipMode(want)
            return
        case "pin":
            let want = (payload["on"] as? Bool) ?? !isAlwaysOnTop
            isAlwaysOnTop = want
            updatePinButtonUI()
            applyWindowLevel()
            notifyPlaybackState(active: true)
            return
        case "pause", "resume", "toggle":
            dispatchMediaExec(cmd: cmd, jsPayload: [:])
        case "seek":
            var jsPayload: [String: Any] = [:]
            if let pos = Self.doubleValue(payload["position"]) {
                jsPayload["position"] = max(0.0, pos)
            } else if let delta = Self.doubleValue(payload["delta"]) {
                jsPayload["delta"] = delta
            } else {
                return
            }
            dispatchMediaExec(cmd: "seek", jsPayload: jsPayload)
        case "volume":
            guard let vol = Self.doubleValue(payload["volume"]) else { return }
            dispatchMediaExec(cmd: "volume", jsPayload: ["volume": max(0.0, min(100.0, vol))])
        case "mute":
            var jsPayload: [String: Any] = [:]
            if let muted = payload["muted"] as? Bool {
                jsPayload["muted"] = muted
            }
            dispatchMediaExec(cmd: "mute", jsPayload: jsPayload)
        case "rate":
            guard let rate = Self.doubleValue(payload["rate"]) else { return }
            let clamped = max(0.5, min(2.0, rate))
            preferredPlaybackRate = clamped
            updateSpeedButtonUI(rate: clamped)
            currentPlaybackSummary.rate = clamped
            dispatchMediaExec(cmd: "rate", jsPayload: ["rate": clamped])
        default:
            break
        }
    }

    private func dispatchMediaExec(cmd: String, jsPayload: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: jsPayload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.__rootvCNExec && window.__rootvCNExec(\"\(cmd)\", \(jsonText));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func setTopBarHidden(_ hidden: Bool) {
        barView.isHidden = hidden
        sepView.isHidden = hidden
        barHeightConstraint?.constant = hidden ? 0 : 44
    }

    private func setTrafficLightsHidden(_ hidden: Bool) {
        guard let win = window else { return }
        for type: NSWindow.ButtonType in [.closeButton, .miniaturizeButton, .zoomButton] {
            win.standardWindowButton(type)?.isHidden = hidden
        }
    }

    private func clampedFrameOnVisibleScreen(_ frame: NSRect) -> NSRect {
        if NSScreen.screens.contains(where: { $0.visibleFrame.intersects(frame) }) {
            return frame
        }
        guard let visible = NSScreen.main?.visibleFrame else {
            return frame
        }
        let w = min(frame.width, visible.width)
        let h = min(frame.height, visible.height)
        let x = visible.midX - w / 2.0
        let y = visible.midY - h / 2.0
        return NSRect(x: x.rounded(), y: y.rounded(), width: w, height: h)
    }

    private func setPipMode(_ on: Bool, animated: Bool = true, notifyState: Bool = true) {
        if animated && isTransitioningFullScreen { return }
        guard let win = window, on != pipMode else { return }
        if on {
            if win.styleMask.contains(.fullScreen) {
                pendingPipAfterFullScreen = true
                if !isTransitioningFullScreen {
                    isTransitioningFullScreen = true
                    win.toggleFullScreen(nil)
                }
                return
            }
            pendingPipAfterFullScreen = false
            savedNormalFrame = win.frame
            pipMode = true
            if !isLoginMode && !theaterMode {
                theaterMode = true
                applyTheaterMode()
            }
            setTopBarHidden(true)
            setTrafficLightsHidden(true)
            pipOverlayBar.alphaValue = 0.22
            pipOverlayBar.isHidden = false
            win.level = .floating
            win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            win.minSize = NSSize(width: 300, height: 169)
            let screenFrame = (win.screen ?? NSScreen.main)?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            let pipW: CGFloat = 460
            let pipH: CGFloat = 259
            let target = NSRect(
                x: screenFrame.maxX - pipW - 24,
                y: screenFrame.minY + 24,
                width: pipW,
                height: pipH
            )
            win.setFrame(target, display: true, animate: animated)
            win.makeKeyAndOrderFront(nil)
            pipButton.title = "退出画中画"
            updateQuickControlsVisibility()
        } else {
            pendingPipAfterFullScreen = false
            pipMode = false
            pipOverlayBar.isHidden = true
            applyWindowLevel()
            win.collectionBehavior = [.fullScreenPrimary]
            win.minSize = NSSize(width: 960, height: 540)
            setTrafficLightsHidden(false)
            let isFull = win.styleMask.contains(.fullScreen)
            setTopBarHidden(isFull && theaterMode && !isLoginMode)
            if let restore = savedNormalFrame {
                savedNormalFrame = nil
                win.setFrame(clampedFrameOnVisibleScreen(restore), display: true, animate: animated)
            }
            pipButton.title = "画中画"
            updateQuickControlsVisibility()
            updateChromeForTheaterMode()
        }
        webView.evaluateJavaScript("window.__rootvSetCNPipState && window.__rootvSetCNPipState(\(on ? "true" : "false"));", completionHandler: nil)
        if notifyState && !isLoginMode && window?.isVisible == true {
            notifyPlaybackState(active: true)
        }
    }

    private static func isWatchURL(site: String, url: URL) -> Bool {
        let host = (url.host ?? "").lowercased()
        let path = url.path.lowercased()
        if site == "youku" {
            return host.contains("youku.com") && (path.contains("/v_show/") || path.contains("/v_nextstage/"))
        }
        if site == "qq" {
            return host.contains("qq.com") && (path.contains("/x/cover/") || path.contains("/x/page/"))
        }
        if site == "iqiyi" {
            return host.contains("iqiyi.com") && (path.contains("/v_") || path.contains("/w_"))
        }
        if site == "mgtv" {
            return host.contains("mgtv.com") && (path.contains("/b/") || path.contains("/l/"))
        }
        return false
    }

    private func updateChromeForTheaterMode() {
        let clean = theaterMode && !isLoginMode
        backButton.isHidden = clean
        forwardButton.isHidden = clean
        reloadButton.isHidden = false
        reloadButtonLeadingConstraint?.constant = clean ? 76 : 136
        siteBadgeLeadingConstraint?.constant = clean ? 110 : 172
        theaterButton.title = clean ? "完整网页" : "纯净剧场"
        updateQuickControlsVisibility()
    }

    private func applyTheaterMode() {
        let currentURL = webView.url
        let isWatch = currentURL.map { Self.isWatchURL(site: currentSite, url: $0) } ?? false
        pipButton.isHidden = isLoginMode || !isWatch
        theaterButton.isHidden = isLoginMode || !isWatch
        if !isWatch || isLoginMode {
            if theaterMode {
                theaterMode = false
            }
            updateChromeForTheaterMode()
            removeTheaterCSS()
            return
        }
        updateChromeForTheaterMode()
        if theaterMode {
            injectTheaterCSS()
        } else {
            removeTheaterCSS()
        }
    }

    private func injectTheaterCSS() {
        let siteLiteral = Self.domainSuffix[currentSite] != nil ? currentSite : "qq"
        let js = """
        (function() {
          var SITE = "\(siteLiteral)";
          if (window.__rootvTheaterTimer) { clearInterval(window.__rootvTheaterTimer); window.__rootvTheaterTimer = 0; }
          if (window.__rootvTheaterObserverTimer) { clearTimeout(window.__rootvTheaterObserverTimer); window.__rootvTheaterObserverTimer = 0; }
          if (window.__rootvTheaterObserver) { try { window.__rootvTheaterObserver.disconnect(); } catch (_) {} window.__rootvTheaterObserver = null; }
          var style = document.getElementById("rootv-theater-css");
          if (!style) {
            style = document.createElement("style");
            style.id = "rootv-theater-css";
            style.textContent =
              "html, body { background: #000 !important; overflow: hidden !important; margin: 0 !important; padding: 0 !important; }" +
              ".rootv-theater-player { position: fixed !important; inset: 0 !important; left: 0 !important; top: 0 !important; right: 0 !important; bottom: 0 !important; width: 100vw !important; height: 100vh !important; max-width: 100vw !important; max-height: 100vh !important; z-index: 2147483000 !important; margin: 0 !important; padding: 0 !important; background: #000 !important; }" +
              ".rootv-theater-ancestor { transform: none !important; filter: none !important; contain: none !important; overflow: visible !important; z-index: auto !important; }" +
              ".rootv-theater-hide { visibility: hidden !important; pointer-events: none !important; }" +
              "[class*='download-app']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='download_app']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='app-guide']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='qr-float']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='vip-banner']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='client-guide']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='open-app-banner']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              "[class*='float-download']:not([class*='login']):not([class*='passport']):not([class*='auth']):not([class*='captcha']):not([class*='qrcode'])," +
              ".txp_ad_skip," +
              "#yk-download-banner { display: none !important; visibility: hidden !important; pointer-events: none !important; }";
            (document.head || document.documentElement).appendChild(style);
          }
          function isOverlaySafe(el) {
            if (!el || !el.getAttribute) return false;
            var marker = ((el.id || "") + " " + (typeof el.className === "string" ? el.className : "")).toLowerCase();
            return /login|passport|qrcode|qr-code|auth-modal|sign-in|captcha/.test(marker);
          }
          function findPlayer() {
            var selsMap = {
              youku: ["#ykPlayer", ".player-container"],
              qq: ["#main-player", "#player-container", ".main-player-wrapper", ".txp_player"],
              iqiyi: ["#flashbox", ".iqp-player", ".pw-video"],
              mgtv: ["#mgtv-player-wrap", ".mango-layer", ".container-player"]
            };
            var sels = selsMap[SITE] || selsMap.qq;
            for (var i = 0; i < sels.length; i++) {
              var el = document.querySelector(sels[i]);
              if (el && el.getBoundingClientRect().height > 120) return el;
            }
            var videos = document.querySelectorAll("video");
            var best = null, bestArea = 0;
            for (var j = 0; j < videos.length; j++) {
              var r = videos[j].getBoundingClientRect();
              var area = r.width * r.height;
              if (area > bestArea && r.width > 240 && r.height > 140) { best = videos[j]; bestArea = area; }
            }
            if (best) {
              var cur = best.parentElement;
              while (cur && cur !== document.body && cur.parentElement && cur.parentElement !== document.body) {
                var cr = cur.getBoundingClientRect();
                if (cr.width >= window.innerWidth * 0.45 && cr.height >= 240) {
                  var pr = cur.parentElement.getBoundingClientRect();
                  if (pr.height > cr.height * 1.35) return cur;
                }
                cur = cur.parentElement;
              }
              return best.parentElement || best;
            }
            return null;
          }
          function clearMarks() {
            var marked = document.querySelectorAll(".rootv-theater-player, .rootv-theater-ancestor, .rootv-theater-hide");
            for (var i = 0; i < marked.length; i++) {
              marked[i].classList.remove("rootv-theater-player", "rootv-theater-ancestor", "rootv-theater-hide");
            }
          }
          function apply() {
            var existing = document.querySelector(".rootv-theater-player");
            if (existing && existing.isConnected) return true;
            var p = findPlayer();
            if (!p) return false;
            if (p.classList.contains("rootv-theater-player")) return true;
            clearMarks();
            p.classList.add("rootv-theater-player");
            var anc = p.parentElement;
            while (anc && anc !== document.documentElement) {
              if (anc !== document.body) anc.classList.add("rootv-theater-ancestor");
              var kids = anc.children;
              for (var k = 0; k < kids.length; k++) {
                var kid = kids[k];
                if (kid === p || kid.contains(p) || isOverlaySafe(kid)) continue;
                kid.classList.add("rootv-theater-hide");
              }
              anc = anc.parentElement;
            }
            window.dispatchEvent(new Event("resize"));
            return true;
          }
          if (!apply()) {
            var tries = 0;
            window.__rootvTheaterTimer = setInterval(function() {
              tries++;
              if (apply() || tries >= 25) {
                clearInterval(window.__rootvTheaterTimer);
                window.__rootvTheaterTimer = 0;
              }
            }, 350);
          } else {
            setTimeout(function() { window.dispatchEvent(new Event("resize")); }, 260);
          }
          if (typeof MutationObserver === "function") {
            var scheduleApply = function() {
              if (window.__rootvTheaterObserverTimer) {
                clearTimeout(window.__rootvTheaterObserverTimer);
              }
              window.__rootvTheaterObserverTimer = setTimeout(function() {
                window.__rootvTheaterObserverTimer = 0;
                apply();
              }, 120);
            };
            var rootNode = document.body || document.documentElement;
            if (rootNode) {
              var mo = new MutationObserver(function() {
                scheduleApply();
              });
              mo.observe(rootNode, { childList: true, subtree: true });
              window.__rootvTheaterObserver = mo;
            }
          }
        })();
        """
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func removeTheaterCSS() {
        let js = """
        (function() {
          if (window.__rootvTheaterTimer) { clearInterval(window.__rootvTheaterTimer); window.__rootvTheaterTimer = 0; }
          if (window.__rootvTheaterObserverTimer) { clearTimeout(window.__rootvTheaterObserverTimer); window.__rootvTheaterObserverTimer = 0; }
          if (window.__rootvTheaterObserver) { try { window.__rootvTheaterObserver.disconnect(); } catch (_) {} window.__rootvTheaterObserver = null; }
          var style = document.getElementById("rootv-theater-css");
          if (style) style.remove();
          var marked = document.querySelectorAll(".rootv-theater-player, .rootv-theater-ancestor, .rootv-theater-hide");
          for (var i = 0; i < marked.length; i++) {
            marked[i].classList.remove("rootv-theater-player", "rootv-theater-ancestor", "rootv-theater-hide");
          }
          window.dispatchEvent(new Event("resize"));
        })();
        """
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func syncCookies(for site: String, completion: ((Bool, String) -> Void)? = nil) {
        guard let suffix = Self.domainSuffix[site] else {
            completion?(false, "")
            return
        }
        let store = webView.configuration.websiteDataStore.httpCookieStore
        store.getAllCookies { [weak self] cookies in
            guard let self = self else { return }
            let filtered = cookies.filter { cookie in
                let domain = cookie.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
                return domain == suffix || domain.hasSuffix("." + suffix)
            }
            let authNames = Self.authCookieNames[site] ?? []
            let loggedIn = filtered.contains { authNames.contains($0.name) && !$0.value.isEmpty }
            var lines = ["# Netscape HTTP Cookie File"]
            for c in filtered {
                let d = c.domain
                let includeSub = d.hasPrefix(".") ? "TRUE" : "FALSE"
                let path = c.path.isEmpty ? "/" : c.path
                let secure = c.isSecure ? "TRUE" : "FALSE"
                let exp = c.expiresDate.map { String(max(0, Int($0.timeIntervalSince1970))) } ?? "0"
                lines.append([d, includeSub, path, secure, exp, c.name, c.value].joined(separator: "\t"))
            }
            let netscape = lines.count > 1 ? lines.joined(separator: "\n") + "\n" : ""
            DispatchQueue.main.async {
                if self.currentSite == site {
                    if loggedIn {
                        self.statusLabel.stringValue = self.isLoginMode ? "已检测到登录状态，已自动同步到 RooTV" : "已同步登录态"
                    } else if self.isLoginMode {
                        self.statusLabel.stringValue = "请在页面右上角点击登录并扫码，登录成功后点「同步登录」"
                    }
                }
                if self.lastSyncedLoggedIn != loggedIn || completion != nil {
                    self.lastSyncedLoggedIn = loggedIn
                    self.onSessionSync?(site, loggedIn, netscape)
                }
                completion?(loggedIn, netscape)
            }
        }
    }

    func clearCookies(for site: String, completion: (() -> Void)? = nil) {
        guard let suffix = Self.domainSuffix[site] else {
            completion?()
            return
        }
        let store = webView.configuration.websiteDataStore.httpCookieStore
        store.getAllCookies { [weak self] cookies in
            let targets = cookies.filter { cookie in
                let domain = cookie.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
                return domain == suffix || domain.hasSuffix("." + suffix)
            }
            let group = DispatchGroup()
            for c in targets {
                group.enter()
                store.delete(c) {
                    group.leave()
                }
            }
            group.notify(queue: .main) {
                self?.lastSyncedLoggedIn = false
                self?.onSessionSync?(site, false, "")
                completion?()
            }
        }
    }

    // MARK: - Actions

    @objc private func goBack() {
        if webView.canGoBack { webView.goBack() }
    }

    @objc private func goForward() {
        if webView.canGoForward { webView.goForward() }
    }

    @objc private func reloadPage() {
        cancelPendingTimers()
        loadGeneration += 1
        autoRetryCount = 0
        isAutoRetrying = false
        webView.stopLoading()
        let currentHTTPURL: URL? = {
            guard let u = webView.url, let s = u.scheme?.lowercased(), s == "http" || s == "https" else { return nil }
            return u
        }()
        guard let url = currentHTTPURL ?? lastRequestedURL else { return }
        lastRequestedURL = url
        setBaseStatus("正在重新加载…")
        startLoad(url, generation: loadGeneration)
    }

    @objc private func handleNextEpClick() {
        dispatchMediaExec(cmd: "next_episode", jsPayload: [:])
    }

    @objc private func handleDanmakuClick() {
        dispatchMediaExec(cmd: "toggle_danmaku", jsPayload: [:])
    }

    @objc private func handleSpeedCycle() {
        let cycle = Self.playbackSpeedCycle
        let current = preferredPlaybackRate
        let nextRate: Double
        if let idx = cycle.firstIndex(where: { abs($0 - current) < 0.01 }) {
            nextRate = cycle[(idx + 1) % cycle.count]
        } else {
            nextRate = cycle[0]
        }
        preferredPlaybackRate = nextRate
        updateSpeedButtonUI(rate: nextRate)
        currentPlaybackSummary.rate = nextRate
        dispatchMediaExec(cmd: "rate", jsPayload: ["rate": nextRate])
        showTemporaryStatus("播放倍速 \(Self.formatPlaybackRate(nextRate))")
    }

    @objc private func handleVolumeSliderChanged(_ sender: NSSlider) {
        let vol = max(0.0, min(1.0, sender.doubleValue))
        let volLiteral = String(format: "%.3f", vol)
        lastVolumeSliderChangeAt = CFAbsoluteTimeGetCurrent()
        let js = """
        (function() {
          var media = document.querySelectorAll('video,audio');
          for (var i = 0; i < media.length; i++) {
            try {
              media[i].volume = \(volLiteral);
              if (\(volLiteral) > 0 && media[i].muted) media[i].muted = false;
            } catch (_) {}
          }
        })();
        """
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    @objc private func handleTheaterToggle() {
        theaterMode.toggle()
        setBaseStatus(theaterMode ? "纯净剧场模式 · 支持 VIP 1080P/4K" : "完整网页模式 · 可查看评论/登录")
        applyTheaterMode()
    }

    @objc private func handlePinToggle() {
        isAlwaysOnTop.toggle()
        updatePinButtonUI()
        applyWindowLevel()
        if !isLoginMode && window?.isVisible == true {
            notifyPlaybackState(active: true)
        }
    }

    @objc private func handlePipToggle() {
        setPipMode(!pipMode)
    }

    @objc private func handlePipExit() {
        setPipMode(false)
    }

    @objc private func handlePipWindowClose() {
        window?.performClose(nil)
    }

    // MARK: - WKScriptMessageHandler

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "rootvCNPlayer",
              let body = message.body as? [String: Any],
              let action = body["action"] as? String else {
            return
        }
        switch action {
        case "pip":
            let want = (body["on"] as? Bool) ?? !pipMode
            setPipMode(want)
        case "fullscreen":
            let currentlyFull = window?.styleMask.contains(.fullScreen) == true
            let want = (body["on"] as? Bool) ?? !currentlyFull
            setNativeFullscreen(want)
        case "drag":
            if pipMode, let ev = NSApp.currentEvent {
                window?.performDrag(with: ev)
            }
        case "shortcut_feedback":
            guard !isLoginMode, window?.isVisible == true else { return }
            if let message = body["message"] as? String {
                showTemporaryStatus(message)
            }
        case "telemetry":
            guard !isLoginMode, window?.isVisible == true else { return }
            let paused = (body["paused"] as? Bool) ?? false
            let position = Self.doubleValue(body["position"]) ?? 0.0
            let duration = Self.doubleValue(body["duration"]) ?? 0.0
            let volume = max(0.0, min(100.0, Self.doubleValue(body["volume"]) ?? 100.0))
            let muted = (body["muted"] as? Bool) ?? false
            if CFAbsoluteTimeGetCurrent() - lastVolumeSliderChangeAt > 0.6 {
                volumeSlider.doubleValue = muted ? 0.0 : (volume / 100.0)
            }
            let rawRate = Self.doubleValue(body["rate"])
            let rate = max(0.5, min(2.0, rawRate ?? 1.0))
            if rawRate != nil {
                updateSpeedButtonUI(rate: rate)
            }
            let isFull = (window?.styleMask.contains(.fullScreen) == true) || ((body["fullscreen"] as? Bool) ?? false)
            let isPip = pipMode || ((body["pip"] as? Bool) ?? false)
            let currentHTTPURL: String? = {
                guard let u = webView.url, let s = u.scheme?.lowercased(), s == "http" || s == "https" else { return nil }
                return u.absoluteString
            }()
            let siteLabel = Self.siteLabels[currentSite] ?? currentSite
            currentPlaybackSummary = (
                active: true,
                title: titleLabel.stringValue,
                siteLabel: siteLabel,
                paused: paused,
                position: position,
                duration: duration,
                rate: rate
            )
            onTelemetry?([
                "site": currentSite,
                "title": titleLabel.stringValue,
                "url": currentHTTPURL ?? lastRequestedURL?.absoluteString ?? "",
                "paused": paused,
                "position": position,
                "duration": duration,
                "volume": volume,
                "muted": muted,
                "rate": rate,
                "fullscreen": isFull,
                "pip": isPip,
                "pinned": isAlwaysOnTop,
            ])
        default:
            break
        }
    }

    private func syncFullscreenStateToJS(_ isFull: Bool) {
        webView.evaluateJavaScript(
            "window.__rootvSetCNFullscreenState && window.__rootvSetCNFullscreenState(\(isFull ? "true" : "false"));",
            completionHandler: nil
        )
    }

    private func setNativeFullscreen(_ want: Bool) {
        guard let win = window else { return }
        let currentlyFull = win.styleMask.contains(.fullScreen)
        if currentlyFull == want {
            syncFullscreenStateToJS(currentlyFull)
            return
        }
        guard !isTransitioningFullScreen else { return }
        if want {
            if pipMode {
                setPipMode(false, animated: false)
            }
            if !isLoginMode && !theaterMode {
                restoreTheaterAfterFullscreen = false
                theaterMode = true
                applyTheaterMode()
            }
        }
        isTransitioningFullScreen = true
        win.toggleFullScreen(nil)
    }

    @objc private func handleSyncClick() {
        syncButton.isEnabled = false
        syncCookies(for: currentSite) { [weak self] loggedIn, _ in
            guard let self = self else { return }
            self.syncButton.isEnabled = true
            self.statusLabel.stringValue = loggedIn ? "登录态已同步到 RooTV" : "尚未检测到登录态，请先完成扫码登录"
        }
    }

    @objc private func handleFavClick() {
        guard let url = webView.url?.absoluteString,
              let suffix = Self.domainSuffix[currentSite],
              let host = webView.url?.host?.lowercased(),
              host == suffix || host.hasSuffix("." + suffix) else {
            return
        }
        let rawTitle = (webView.title ?? titleLabel.stringValue).trimmingCharacters(in: .whitespacesAndNewlines)
        let title = rawTitle.isEmpty ? (Self.siteLabels[currentSite] ?? currentSite) : rawTitle
        onFavorite?(currentSite, url, title)
        statusLabel.stringValue = "已发送到 RooTV 收藏"
    }

    // MARK: - NSWindowDelegate

    func windowWillEnterFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = true
        applyWindowLevel()
        if theaterMode && !isLoginMode {
            setTopBarHidden(true)
        }
    }

    func windowDidEnterFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = false
        applyWindowLevel()
        syncFullscreenStateToJS(true)
    }

    func windowWillExitFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = true
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = false
        applyWindowLevel()
        syncFullscreenStateToJS(false)
        if pendingPipAfterFullScreen {
            pendingPipAfterFullScreen = false
            restoreTheaterAfterFullscreen = nil
            setPipMode(true)
            return
        }
        if !pipMode {
            setTopBarHidden(false)
        }
        if let prevTheater = restoreTheaterAfterFullscreen {
            restoreTheaterAfterFullscreen = nil
            if !prevTheater && theaterMode {
                theaterMode = false
                applyTheaterMode()
            }
        }
        webView.evaluateJavaScript(
            "window.__rootvCNKickVideoRepaint && window.__rootvCNKickVideoRepaint();",
            completionHandler: nil
        )
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
            self?.webView.evaluateJavaScript(
                "window.__rootvCNKickVideoRepaint && window.__rootvCNKickVideoRepaint();",
                completionHandler: nil
            )
        }
    }

    func windowDidFailToEnterFullScreen(_ window: NSWindow) {
        isTransitioningFullScreen = false
        syncFullscreenStateToJS(window.styleMask.contains(.fullScreen))
    }

    func windowDidFailToExitFullScreen(_ window: NSWindow) {
        isTransitioningFullScreen = false
        pendingPipAfterFullScreen = false
        syncFullscreenStateToJS(window.styleMask.contains(.fullScreen))
    }

    private func reclaimResourcesForClose(notifyClosed: Bool) {
        let isCurrentlyFullScreen = window?.styleMask.contains(.fullScreen) == true
        pendingPipAfterFullScreen = false
        if pipMode {
            setPipMode(false, animated: false, notifyState: false)
        } else {
            savedNormalFrame = nil
            pipOverlayBar.isHidden = true
            setTrafficLightsHidden(false)
            window?.collectionBehavior = [.fullScreenPrimary]
            window?.minSize = NSSize(width: 960, height: 540)
            if !isCurrentlyFullScreen {
                setTopBarHidden(false)
            }
        }
        theaterMode = false
        if !isCurrentlyFullScreen {
            isTransitioningFullScreen = false
        }
        restoreTheaterAfterFullscreen = nil
        cancelPendingTimers()
        loadGeneration += 1
        let closeGeneration = loadGeneration
        lastRequestedURL = nil
        autoRetryCount = 0
        isAutoRetrying = false
        syncCookies(for: currentSite)
        pauseAllMedia()
        removeTheaterCSS()
        webView.stopLoading()
        webView.loadHTMLString("", baseURL: nil)
        isUnloadedForClose = true
        currentPlaybackSummary = (
            active: false,
            title: "",
            siteLabel: "",
            paused: true,
            position: 0.0,
            duration: 0.0,
            rate: 1.0
        )
        notifyPlaybackState(active: false)
        scheduleDelayedCacheCleanup(generation: closeGeneration)
        if notifyClosed {
            onWindowClosed?(currentSite)
        }
    }

    func windowWillClose(_ notification: Notification) {
        reclaimResourcesForClose(notifyClosed: true)
    }

    // MARK: - WKNavigationDelegate

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let scheme = (url.scheme ?? "").lowercased()
        if scheme == "http" || scheme == "https" || scheme == "about" || scheme == "data" || scheme == "blob" {
            decisionHandler(.allow)
            return
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        guard let url = webView.url,
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return
        }
        if isAutoRetrying {
            isAutoRetrying = false
        } else if lastRequestedURL != url {
            lastRequestedURL = url
            autoRetryCount = 0
            loadGeneration += 1
        }
        backButton.isEnabled = webView.canGoBack
        forwardButton.isEnabled = webView.canGoForward
        let gen = loadGeneration
        earlyTheaterWorkItem?.cancel()
        let theaterWork = DispatchWorkItem { [weak self] in
            guard let self = self, self.loadGeneration == gen else { return }
            self.applyTheaterMode()
        }
        earlyTheaterWorkItem = theaterWork
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35, execute: theaterWork)
        if !isLoginMode && Self.isWatchURL(site: currentSite, url: url) {
            schedulePlayerWatchdog(generation: gen, delay: 4.8)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url,
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return
        }
        _ = url
        backButton.isEnabled = webView.canGoBack
        forwardButton.isEnabled = webView.canGoForward
        if let t = webView.title?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty {
            titleLabel.stringValue = t
            if !isLoginMode && window?.isVisible == true {
                currentPlaybackSummary.title = t
                currentPlaybackSummary.siteLabel = Self.siteLabels[currentSite] ?? currentSite
                currentPlaybackSummary.active = true
                notifyPlaybackState(active: true)
            }
        }
        applyTheaterMode()
        syncFullscreenStateToJS(window?.styleMask.contains(.fullScreen) == true)
        webView.evaluateJavaScript(
            "window.__rootvSetCNPipState && window.__rootvSetCNPipState(\(pipMode ? "true" : "false"));",
            completionHandler: nil
        )
        if !isLoginMode && abs(preferredPlaybackRate - 1.0) > 0.01 {
            dispatchMediaExec(cmd: "rate", jsPayload: ["rate": preferredPlaybackRate])
        }
        syncCookies(for: currentSite)
    }

    private func handleNavigationError(_ error: Error) {
        let nsErr = error as NSError
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        if nsErr.domain == "WebKitErrorDomain" && nsErr.code == 102 {
            return
        }
        if autoRetryCount < 1 && window?.isVisible == true {
            let gen = loadGeneration
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
                guard let self = self, self.loadGeneration == gen else { return }
                self.triggerAutoRetry(reason: "页面加载中断，正在自动重试…")
            }
        } else {
            statusLabel.stringValue = "加载失败，请点击左上角 ↻ 重试"
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleNavigationError(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleNavigationError(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard window?.isVisible == true else { return }
        let currentHTTPURL: URL? = {
            guard let u = webView.url, let s = u.scheme?.lowercased(), s == "http" || s == "https" else { return nil }
            return u
        }()
        guard let url = currentHTTPURL ?? lastRequestedURL else { return }
        cancelPendingTimers()
        loadGeneration += 1
        statusLabel.stringValue = "播放内核已恢复，正在重新加载…"
        startLoad(url, generation: loadGeneration)
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            let scheme = (url.scheme ?? "").lowercased()
            if scheme == "http" || scheme == "https" {
                webView.load(URLRequest(url: url))
            }
        }
        return nil
    }
}
