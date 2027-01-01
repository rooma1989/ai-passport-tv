import Cocoa
import WebKit

struct CNEpisodeItem {
    let label: String
    let title: String
    let url: String
    let vip: Bool
    let tag: String
    let current: Bool
    let domIndex: Int
}

private final class CNFlippedView: NSView {
    override var isFlipped: Bool { true }
}

private final class CNBackdropView: NSView {
    var onClick: (() -> Void)?
    override func mouseDown(with event: NSEvent) {
        onClick?()
    }
}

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
    private let episodesButton = NSButton(title: "选集", target: nil, action: nil)
    private let nextEpButton = NSButton(title: "下一集", target: nil, action: nil)
    private let danmakuButton = NSButton(title: "弹幕", target: nil, action: nil)
    private let speedButton = NSButton(title: "1×", target: nil, action: nil)
    private let volumeSlider = NSSlider(value: 1.0, minValue: 0.0, maxValue: 1.0, target: nil, action: nil)
    private let pinButton = NSButton(title: "置顶", target: nil, action: nil)
    private let pipButton = NSButton(title: "画中画", target: nil, action: nil)
    private let theaterButton = NSButton(title: "完整网页", target: nil, action: nil)
    private let syncButton = NSButton(title: "同步登录", target: nil, action: nil)
    private let favButton = NSButton(title: "收藏到 RooTV", target: nil, action: nil)

    private let episodeBackdropView = CNBackdropView()
    private let episodeDrawerView = NSView()
    private let episodeTitleLabel = NSTextField(labelWithString: "选集")
    private let episodeCountLabel = NSTextField(labelWithString: "")
    private let episodeRefreshButton = NSButton(title: "↻", target: nil, action: nil)
    private let episodeCloseButton = NSButton(title: "×", target: nil, action: nil)
    private let episodeScrollView = NSScrollView()
    private let episodeListContainer = CNFlippedView()
    private var episodeDrawerTrailingConstraint: NSLayoutConstraint?
    private var isEpisodeDrawerOpen: Bool = false
    private var isLoadingEpisodes: Bool = false
    private var seedEpisodes: [CNEpisodeItem] = []
    private var domEpisodes: [CNEpisodeItem] = []
    private var episodeFetchWorkItems: [DispatchWorkItem] = []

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

    private static let mediaBridgeScript = #"""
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
      window.__rootvCNEpisodeNodes = [];
      function normalizeEpUrl(raw) {
        if (!raw) return "";
        try {
          var u = new URL(String(raw), location.href);
          if (u.protocol !== "http:" && u.protocol !== "https:") return "";
          return u.href;
        } catch (_) {
          return "";
        }
      }
      function extractYoukuVid(raw) {
        var s = String(raw || "");
        var m = s.match(/id_(X[A-Za-z0-9=_-]{6,})/i);
        if (m) return m[1];
        if (/^X[A-Za-z0-9=_-]{6,}$/.test(s)) return s;
        return "";
      }
      function isEpisodeNoise(text) {
        var t = String(text || "").trim();
        if (!t) return true;
        return /^(查看全部|展开全部|展开|收起|全部剧集|选集|正片|讨论|详情|简介|更多|陪看\d*|花絮|精彩看点|周边视频|抢先看|会员抢先)$/.test(t);
      }
      function extractEpBadge(el, rawText) {
        var combined = String(rawText || "");
        var vip = false;
        var tag = "";
        if (el && el.querySelectorAll) {
          var badges = el.querySelectorAll("[class*='badge'], [class*='corner'], [class*='mark'], [class*='tag'], [class*='vip'], [class*='icon-text'], sup, i");
          for (var i = 0; i < badges.length; i++) {
            var bt = (badges[i].textContent || "").trim();
            if (!bt || bt.length > 8) continue;
            if (/vip|会员/i.test(bt)) { vip = true; if (!tag) tag = "VIP"; }
            else if (/预告/.test(bt) && !tag) { tag = "预告"; }
            else if (/限免/.test(bt) && !tag) { tag = "限免"; }
            else if (/付费|点映|超前/.test(bt)) { vip = true; if (!tag) tag = bt; }
          }
        }
        if (/VIP|会员/i.test(combined)) { vip = true; if (!tag) tag = "VIP"; }
        else if (/预告/.test(combined) && !tag) { tag = "预告"; }
        else if (/限免/.test(combined) && !tag) { tag = "限免"; }
        else if (/付费|超前点播|点映/.test(combined)) { vip = true; if (!tag) tag = "付费"; }
        return { vip: vip, tag: tag };
      }
      function cleanEpLabel(raw) {
        var t = String(raw || "")
          .replace(/\bVIP\b/gi, "")
          .replace(/会员|预告|限免|付费|超前点播|点映|正片|独播/g, "")
          .replace(/\s+/g, " ")
          .trim();
        return t;
      }
      function isElDisplayed(el) {
        if (!el || !el.isConnected) return false;
        try {
          var st = window.getComputedStyle(el);
          if (st && st.display === "none") return false;
        } catch (_) {}
        return true;
      }
      function findHeadingSection(titles) {
        var nodes = document.querySelectorAll("h1, h2, h3, h4, h5, div, span, p");
        for (var i = 0; i < nodes.length; i++) {
          var n = nodes[i];
          if (!isElDisplayed(n)) continue;
          if (n.children && n.children.length > 2) continue;
          var txt = (n.textContent || "").trim();
          if (!txt || txt.length > 10) continue;
          var hit = false;
          for (var j = 0; j < titles.length; j++) {
            if (txt === titles[j]) { hit = true; break; }
          }
          if (!hit) continue;
          var p = n.parentElement;
          for (var step = 0; step < 5 && p && p !== document.body; step++) {
            var count = p.querySelectorAll("a, button, li, [class*='item'], [class*='episode'], [class*='anthology']").length;
            if (count >= 2 && count <= 400) return p;
            p = p.parentElement;
          }
        }
        return null;
      }
      function isCurrentMarker(el, url) {
        if (url && location.href) {
          var curPath = location.pathname;
          try {
            var u = new URL(url, location.href);
            if (u.pathname === curPath && u.pathname.length > 6) return true;
          } catch (_) {}
        }
        if (!el) return false;
        var cls = (typeof el.className === "string" ? el.className : "").toLowerCase();
        if (/(^|\s|[-_])(active|current|selected|playing|on|cur|checked)(\s|[-_]|$)/.test(cls)) return true;
        if (el.getAttribute && (el.getAttribute("aria-current") === "true" || el.getAttribute("aria-selected") === "true")) return true;
        if (el.querySelector && el.querySelector("[class*='playing'], [class*='wave'], [class*='equalizer'], .icon-play-active")) return true;
        return false;
      }
      function collectFromNodes(nodeList, opts) {
        opts = opts || {};
        var out = [];
        var seen = new Set();
        var lastNum = 0;
        for (var i = 0; i < nodeList.length; i++) {
          if (out.length >= 200) break;
          var el = nodeList[i];
          if (!isElDisplayed(el)) continue;
          var anchor = (el.tagName === "A") ? el : (el.querySelector ? el.querySelector("a[href]") : null);
          var rawHref = anchor ? (anchor.getAttribute("href") || anchor.href || "") : "";
          var url = normalizeEpUrl(rawHref);
          if (opts.urlFilter && url && !opts.urlFilter(url)) continue;
          if (opts.requireUrl && !url) continue;
          var rawText = (el.getAttribute && (el.getAttribute("data-title") || el.getAttribute("aria-label") || el.getAttribute("title"))) || "";
          var visibleText = (el.innerText || el.textContent || "").trim();
          var pickText = visibleText || rawText;
          if (isEpisodeNoise(pickText) && !isCurrentMarker(el, url)) continue;
          var badge = extractEpBadge(el, visibleText + " " + rawText);
          var label = cleanEpLabel(visibleText) || cleanEpLabel(rawText);
          var title = cleanEpLabel(rawText) || label;
          if (!label) {
            if (isCurrentMarker(el, url)) {
              var hasSvg = !!(el.querySelector && el.querySelector("svg, canvas, img, [class*='icon'], [class*='wave'], [class*='play']"));
              if (hasSvg && lastNum > 0) {
                label = String(lastNum + 1);
                title = "第" + label + "集";
              } else if (hasSvg) {
                label = String(out.length + 1);
                title = "第" + label + "集";
              }
            }
          }
          if (!label || isEpisodeNoise(label)) continue;
          if (opts.maxLabelLen && label.length > opts.maxLabelLen) continue;
          if (opts.labelPattern && !opts.labelPattern.test(label)) continue;
          var numMatch = label.match(/^0*(\d{1,4})$/);
          if (!numMatch) numMatch = label.match(/^第\s*0*(\d{1,4})\s*[集话期]/);
          if (numMatch) {
            var nVal = parseInt(numMatch[1], 10);
            if (nVal > 0 && nVal < 5000) lastNum = nVal;
          }
          var dedupeKey = url ? ("u:" + url.split("?")[0].split("#")[0]) : ("l:" + label);
          if (seen.has(dedupeKey)) continue;
          seen.add(dedupeKey);
          var domIdx = window.__rootvCNEpisodeNodes.length;
          window.__rootvCNEpisodeNodes.push(anchor || el);
          out.push({
            label: label.length > 24 ? label.slice(0, 24) : label,
            title: title || label,
            url: url,
            vip: !!badge.vip,
            tag: badge.tag || "",
            current: isCurrentMarker(el, url),
            domIndex: domIdx
          });
        }
        return out;
      }
      function collectYoukuFromInitialData() {
        var root = window.__INITIAL_DATA__;
        if (!root || typeof root !== "object") return [];
        var visited = typeof WeakSet === "function" ? new WeakSet() : null;
        var queue = [root];
        var steps = 0;
        var best = [];
        while (queue.length && steps < 3500) {
          var cur = queue.shift();
          steps++;
          if (!cur || typeof cur !== "object") continue;
          if (visited) {
            if (visited.has(cur)) continue;
            visited.add(cur);
          }
          if (Array.isArray(cur)) {
            if (cur.length >= 2 && cur.length <= 300) {
              var cand = [];
              var cSeen = new Set();
              for (var i = 0; i < cur.length; i++) {
                var item = cur[i];
                if (!item || typeof item !== "object") continue;
                var rawVal = (item.action && item.action.value) || item.videoId || item.vid || "";
                var vid = extractYoukuVid(rawVal);
                if (!vid) continue;
                var rawT = item.stage || item.showSeq || item.title || item.displayName || item.subtitle || "";
                if (!rawT && item.data && typeof item.data === "object") {
                  rawT = item.data.stage || item.data.title || item.data.subtitle || "";
                }
                var label = cleanEpLabel(String(rawT || ""));
                if (!label || isEpisodeNoise(label)) continue;
                var u = "https://v.youku.com/v_show/id_" + vid + ".html";
                if (cSeen.has(vid)) continue;
                cSeen.add(vid);
                var badgeText = String(item.mark || item.cornerText || item.tag || "");
                var vip = /vip|会员|付费|点映/i.test(badgeText) || !!item.isVip;
                var tag = vip ? (badgeText || "VIP") : (/预告/.test(badgeText) ? "预告" : "");
                cand.push({
                  label: label.length > 24 ? label.slice(0, 24) : label,
                  title: String(item.title || item.displayName || ("第" + label + "集")),
                  url: u,
                  vip: vip,
                  tag: tag.slice(0, 6),
                  current: location.href.indexOf(vid) !== -1,
                  domIndex: -1
                });
              }
              if (cand.length > best.length) best = cand;
            }
            for (var ai = 0; ai < Math.min(cur.length, 40); ai++) {
              if (cur[ai] && typeof cur[ai] === "object") queue.push(cur[ai]);
            }
          } else {
            var keys = Object.keys(cur);
            for (var ki = 0; ki < Math.min(keys.length, 40); ki++) {
              var k = keys[ki];
              if (k === "parent" || k === "owner" || k === "window" || k === "document") continue;
              var val = cur[k];
              if (val && typeof val === "object") queue.push(val);
            }
          }
        }
        return best;
      }
      function collectQQFromState(cid) {
        var roots = [window.__PINIA__, window.__INITIAL_STATE__];
        var visited = typeof WeakSet === "function" ? new WeakSet() : null;
        var best = [];
        for (var r = 0; r < roots.length; r++) {
          var root = roots[r];
          if (!root || typeof root !== "object") continue;
          var queue = [root];
          var steps = 0;
          while (queue.length && steps < 3000) {
            var cur = queue.shift();
            steps++;
            if (!cur || typeof cur !== "object") continue;
            if (visited) {
              if (visited.has(cur)) continue;
              visited.add(cur);
            }
            if (Array.isArray(cur)) {
              if (cur.length >= 2 && cur.length <= 300) {
                var cand = [];
                var cSeen = new Set();
                for (var i = 0; i < cur.length; i++) {
                  var it = cur[i];
                  if (!it || typeof it !== "object") continue;
                  var vid = typeof it.vid === "string" ? it.vid.trim() : "";
                  if (!vid || !/^[A-Za-z0-9_-]{6,32}$/.test(vid)) continue;
                  var rawT = String(it.title || it.union_title || it.play_title || "").trim();
                  var label = cleanEpLabel(rawT);
                  if (!label || isEpisodeNoise(label)) continue;
                  if (cSeen.has(vid)) continue;
                  cSeen.add(vid);
                  var url = cid ? ("https://v.qq.com/x/cover/" + cid + "/" + vid + ".html") : "";
                  cand.push({
                    label: label.length > 24 ? label.slice(0, 24) : label,
                    title: rawT || label,
                    url: url,
                    vip: !!(it.is_vip || it.vip || it.pay_status === 6),
                    tag: (it.is_trailer ? "预告" : (it.is_vip ? "VIP" : "")),
                    current: location.href.indexOf(vid) !== -1,
                    domIndex: -1
                  });
                }
                if (cand.length > best.length) best = cand;
              }
              for (var ai = 0; ai < Math.min(cur.length, 40); ai++) {
                if (cur[ai] && typeof cur[ai] === "object") queue.push(cur[ai]);
              }
            } else {
              var keys = Object.keys(cur);
              for (var ki = 0; ki < Math.min(keys.length, 40); ki++) {
                var val = cur[keys[ki]];
                if (val && typeof val === "object") queue.push(val);
              }
            }
          }
        }
        return best;
      }
      window.__rootvCNCollectEpisodes = function(site) {
        window.__rootvCNEpisodeNodes = [];
        var eps = [];
        try {
          if (site === "youku") {
            var domList = [];
            var containers = document.querySelectorAll('[class*="anthology"], [class*="episode"]');
            for (var ci = 0; ci < containers.length; ci++) {
              var c = containers[ci];
              if (!isElDisplayed(c)) continue;
              var items = c.querySelectorAll('a[href*="/v_show/"], a[href*="/v_nextstage/"], [class*="pic-text-item"], [class*="box-item"], [class*="item"], button, li');
              var got = collectFromNodes(items, { maxLabelLen: 30 });
              if (got.length > domList.length) domList = got;
            }
            if (domList.length < 2) {
              var sec = findHeadingSection(["选集", "剧集", "全部剧集"]);
              if (sec) {
                var sItems = sec.querySelectorAll('a[href*="/v_show/"], a[href*="/v_nextstage/"], [class*="item"], button, li');
                var sGot = collectFromNodes(sItems, { maxLabelLen: 30 });
                if (sGot.length > domList.length) domList = sGot;
              }
            }
            var dataList = collectYoukuFromInitialData();
            if (domList.length >= 2) {
              eps = domList.slice();
              if (dataList.length > domList.length) {
                var seenKeys = new Set();
                for (var di = 0; di < eps.length; di++) {
                  var dv = extractYoukuVid(eps[di].url);
                  seenKeys.add(dv ? ("v:" + dv) : ("l:" + eps[di].label));
                }
                for (var xi = 0; xi < dataList.length; xi++) {
                  var x = dataList[xi];
                  var xv = extractYoukuVid(x.url);
                  var xk = xv ? ("v:" + xv) : ("l:" + x.label);
                  if (!seenKeys.has(xk) && eps.length < 200) {
                    seenKeys.add(xk);
                    eps.push(x);
                  }
                }
              }
            } else {
              eps = dataList;
            }
          } else if (site === "qq") {
            var cidMatch = location.pathname.match(/\/x\/cover\/([A-Za-z0-9_-]+)/);
            var cid = cidMatch ? cidMatch[1] : "";
            var qqNodes = document.querySelectorAll('.playlist-item, [class*="episode-item"], [class*="episode_item"], [data-vid], a[href*="/x/cover/"]');
            eps = collectFromNodes(qqNodes, {
              maxLabelLen: 30,
              urlFilter: cid ? function(u) { return u.indexOf("/x/cover/" + cid) !== -1; } : null
            });
            if (eps.length < 2) {
              eps = collectQQFromState(cid);
            }
          } else if (site === "iqiyi") {
            var iqNodes = document.querySelectorAll('.qy-episode-num a, .qy-episode-txt a, [class*="episode"] a[href*="/v_"], [data-pb-list*="episode"] a, [class*="album-list"] a[href*="/v_"]');
            eps = collectFromNodes(iqNodes, { maxLabelLen: 30 });
            if (eps.length < 2) {
              var iqSec = findHeadingSection(["选集", "剧集"]);
              if (iqSec) {
                eps = collectFromNodes(iqSec.querySelectorAll('a[href*="/v_"], li, button'), { maxLabelLen: 30 });
              }
            }
          } else if (site === "mgtv") {
            var clipMatch = location.pathname.match(/\/b\/(\d+)\//);
            var clipId = clipMatch ? clipMatch[1] : "";
            var mgSel = clipId ? ('a[href*="/b/' + clipId + '/"]') : '[class*="episode"] a[href*="/b/"], [class*="playlist"] a[href*="/b/"]';
            eps = collectFromNodes(document.querySelectorAll(mgSel), {
              maxLabelLen: 30,
              urlFilter: clipId ? function(u) { return u.indexOf("/b/" + clipId + "/") !== -1; } : null
            });
          }
          if (eps.length < 2) {
            var fbSec = findHeadingSection(["选集", "剧集", "全部剧集", "正片"]);
            if (fbSec) {
              var fbGot = collectFromNodes(fbSec.querySelectorAll("a, button, li, [class*='item']"), {
                maxLabelLen: 24,
                labelPattern: /^(\d{1,4}|第?\d{1,4}[集话期]|EP?\d{1,4}|\d{4}-\d{2}-\d{2})$/i
              });
              if (fbGot.length > eps.length) eps = fbGot;
            }
          }
        } catch (_) {}
        return { ok: true, episodes: eps.slice(0, 200) };
      };
      window.__rootvCNSelectEpisode = function(domIndex, fallbackUrl) {
        try {
          if (typeof domIndex === "number" && domIndex >= 0) {
            var el = window.__rootvCNEpisodeNodes && window.__rootvCNEpisodeNodes[domIndex];
            if (el && el.isConnected) {
              var beforeHref = location.href;
              var v0 = getActiveVideo();
              var beforeSrc = v0 ? (v0.currentSrc || v0.src || "") : "";
              el.click();
              var safeFb = normalizeEpUrl(fallbackUrl);
              if (safeFb && safeFb !== beforeHref) {
                setTimeout(function() {
                  var v1 = getActiveVideo();
                  var afterSrc = v1 ? (v1.currentSrc || v1.src || "") : "";
                  if (location.href === beforeHref && afterSrc === beforeSrc) {
                    location.href = safeFb;
                  }
                }, 550);
              }
              return { ok: true, method: "dom" };
            }
          }
        } catch (_) {}
        return { ok: false, method: "url" };
      };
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
          send({ action: "escape" });
          return;
        }
        if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
        var t = e.target;
        var tag = (t && t.tagName) ? t.tagName.toUpperCase() : "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (t && t.isContentEditable)) return;
        if (e.key === "e" || e.key === "E") {
          send({ action: "toggle_episodes" });
        }
      }, true);
    })();
    """#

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

        episodesButton.bezelStyle = .rounded
        episodesButton.font = .systemFont(ofSize: 12, weight: .medium)
        episodesButton.target = self
        episodesButton.action = #selector(handleEpisodesToggle)
        episodesButton.toolTip = "打开选集列表（快捷键 E）"
        episodesButton.setContentHuggingPriority(.required, for: .horizontal)
        episodesButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        episodesButton.translatesAutoresizingMaskIntoConstraints = false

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

        // Slide-over episode drawer (hidden by default)
        episodeBackdropView.wantsLayer = true
        episodeBackdropView.layer?.backgroundColor = NSColor.black.withAlphaComponent(0.32).cgColor
        episodeBackdropView.isHidden = true
        episodeBackdropView.translatesAutoresizingMaskIntoConstraints = false
        episodeBackdropView.onClick = { [weak self] in
            self?.setEpisodeDrawerOpen(false)
        }

        episodeDrawerView.wantsLayer = true
        episodeDrawerView.layer?.backgroundColor = NSColor(srgbRed: 18.0 / 255.0, green: 19.0 / 255.0, blue: 24.0 / 255.0, alpha: 0.97).cgColor
        episodeDrawerView.isHidden = true
        episodeDrawerView.translatesAutoresizingMaskIntoConstraints = false

        let drawerBorder = NSView()
        drawerBorder.wantsLayer = true
        drawerBorder.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.12).cgColor
        drawerBorder.translatesAutoresizingMaskIntoConstraints = false

        let drawerHeader = NSView()
        drawerHeader.translatesAutoresizingMaskIntoConstraints = false

        let drawerHeaderSep = NSView()
        drawerHeaderSep.wantsLayer = true
        drawerHeaderSep.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.08).cgColor
        drawerHeaderSep.translatesAutoresizingMaskIntoConstraints = false

        episodeTitleLabel.font = .systemFont(ofSize: 14, weight: .semibold)
        episodeTitleLabel.textColor = .labelColor
        episodeTitleLabel.translatesAutoresizingMaskIntoConstraints = false

        episodeCountLabel.font = .systemFont(ofSize: 12, weight: .regular)
        episodeCountLabel.textColor = .secondaryLabelColor
        episodeCountLabel.translatesAutoresizingMaskIntoConstraints = false

        configureNavButton(episodeRefreshButton, title: "↻", action: #selector(handleEpisodesRefresh))
        episodeRefreshButton.font = .systemFont(ofSize: 14, weight: .semibold)
        episodeRefreshButton.toolTip = "重新识别选集"

        configureNavButton(episodeCloseButton, title: "×", action: #selector(handleEpisodesClose))
        episodeCloseButton.font = .systemFont(ofSize: 17, weight: .semibold)
        episodeCloseButton.toolTip = "关闭选集"

        drawerHeader.addSubview(episodeTitleLabel)
        drawerHeader.addSubview(episodeCountLabel)
        drawerHeader.addSubview(episodeRefreshButton)
        drawerHeader.addSubview(episodeCloseButton)

        episodeScrollView.drawsBackground = false
        episodeScrollView.hasVerticalScroller = true
        episodeScrollView.hasHorizontalScroller = false
        episodeScrollView.autohidesScrollers = true
        episodeScrollView.borderType = .noBorder
        episodeScrollView.translatesAutoresizingMaskIntoConstraints = false
        episodeScrollView.documentView = episodeListContainer

        episodeDrawerView.addSubview(drawerBorder)
        episodeDrawerView.addSubview(drawerHeader)
        episodeDrawerView.addSubview(drawerHeaderSep)
        episodeDrawerView.addSubview(episodeScrollView)

        contentView.addSubview(bar)
        contentView.addSubview(sep)
        contentView.addSubview(webView)
        contentView.addSubview(episodeBackdropView)
        contentView.addSubview(episodeDrawerView)
        contentView.addSubview(pipOverlayBar)

        for v in [backButton, forwardButton, reloadButton, siteBadge, titleLabel, statusLabel, episodesButton, nextEpButton, danmakuButton, speedButton, volumeSlider, pinButton, pipButton, theaterButton, favButton, syncButton] {
            bar.addSubview(v)
        }

        let badgeLead = siteBadge.leadingAnchor.constraint(equalTo: bar.leadingAnchor, constant: 110)
        siteBadgeLeadingConstraint = badgeLead
        let reloadLead = reloadButton.leadingAnchor.constraint(equalTo: bar.leadingAnchor, constant: 76)
        reloadButtonLeadingConstraint = reloadLead
        let statusTrailQuick = statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: episodesButton.leadingAnchor, constant: -10)
        statusTrailingToQuickConstraint = statusTrailQuick
        let statusTrailPin = statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: pinButton.leadingAnchor, constant: -10)
        statusTrailingToPinConstraint = statusTrailPin
        let barHeight = bar.heightAnchor.constraint(equalToConstant: 44)
        barHeightConstraint = barHeight
        let drawerTrail = episodeDrawerView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor, constant: 320)
        episodeDrawerTrailingConstraint = drawerTrail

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

            episodesButton.trailingAnchor.constraint(equalTo: nextEpButton.leadingAnchor, constant: -6),
            episodesButton.centerYAnchor.constraint(equalTo: bar.centerYAnchor),

            episodeBackdropView.topAnchor.constraint(equalTo: sep.bottomAnchor),
            episodeBackdropView.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            episodeBackdropView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            episodeBackdropView.bottomAnchor.constraint(equalTo: contentView.bottomAnchor),

            episodeDrawerView.topAnchor.constraint(equalTo: sep.bottomAnchor),
            episodeDrawerView.bottomAnchor.constraint(equalTo: contentView.bottomAnchor),
            episodeDrawerView.widthAnchor.constraint(equalToConstant: 320),
            drawerTrail,

            drawerBorder.topAnchor.constraint(equalTo: episodeDrawerView.topAnchor),
            drawerBorder.bottomAnchor.constraint(equalTo: episodeDrawerView.bottomAnchor),
            drawerBorder.leadingAnchor.constraint(equalTo: episodeDrawerView.leadingAnchor),
            drawerBorder.widthAnchor.constraint(equalToConstant: 1),

            drawerHeader.topAnchor.constraint(equalTo: episodeDrawerView.topAnchor),
            drawerHeader.leadingAnchor.constraint(equalTo: episodeDrawerView.leadingAnchor),
            drawerHeader.trailingAnchor.constraint(equalTo: episodeDrawerView.trailingAnchor),
            drawerHeader.heightAnchor.constraint(equalToConstant: 44),

            drawerHeaderSep.topAnchor.constraint(equalTo: drawerHeader.bottomAnchor),
            drawerHeaderSep.leadingAnchor.constraint(equalTo: episodeDrawerView.leadingAnchor),
            drawerHeaderSep.trailingAnchor.constraint(equalTo: episodeDrawerView.trailingAnchor),
            drawerHeaderSep.heightAnchor.constraint(equalToConstant: 1),

            episodeTitleLabel.leadingAnchor.constraint(equalTo: drawerHeader.leadingAnchor, constant: 14),
            episodeTitleLabel.centerYAnchor.constraint(equalTo: drawerHeader.centerYAnchor),

            episodeCountLabel.leadingAnchor.constraint(equalTo: episodeTitleLabel.trailingAnchor, constant: 8),
            episodeCountLabel.centerYAnchor.constraint(equalTo: drawerHeader.centerYAnchor),

            episodeCloseButton.trailingAnchor.constraint(equalTo: drawerHeader.trailingAnchor, constant: -10),
            episodeCloseButton.centerYAnchor.constraint(equalTo: drawerHeader.centerYAnchor),
            episodeCloseButton.widthAnchor.constraint(equalToConstant: 26),
            episodeCloseButton.heightAnchor.constraint(equalToConstant: 26),

            episodeRefreshButton.trailingAnchor.constraint(equalTo: episodeCloseButton.leadingAnchor, constant: -4),
            episodeRefreshButton.centerYAnchor.constraint(equalTo: drawerHeader.centerYAnchor),
            episodeRefreshButton.widthAnchor.constraint(equalToConstant: 26),
            episodeRefreshButton.heightAnchor.constraint(equalToConstant: 26),

            episodeScrollView.topAnchor.constraint(equalTo: drawerHeaderSep.bottomAnchor),
            episodeScrollView.leadingAnchor.constraint(equalTo: episodeDrawerView.leadingAnchor),
            episodeScrollView.trailingAnchor.constraint(equalTo: episodeDrawerView.trailingAnchor),
            episodeScrollView.bottomAnchor.constraint(equalTo: episodeDrawerView.bottomAnchor),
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

    func open(site: String, url: URL, title: String, isLogin: Bool, episodes: [CNEpisodeItem] = []) {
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
        seedEpisodes = isLogin ? [] : episodes
        domEpisodes = []
        isLoadingEpisodes = false
        setEpisodeDrawerOpen(false, animated: false)
        updateEpisodesButtonUI()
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
        for item in episodeFetchWorkItems { item.cancel() }
        episodeFetchWorkItems.removeAll()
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
        episodesButton.isHidden = !showQuick
        nextEpButton.isHidden = !showQuick
        danmakuButton.isHidden = !showQuick
        speedButton.isHidden = !showQuick
        volumeSlider.isHidden = !showQuick
        if !showQuick && isEpisodeDrawerOpen {
            setEpisodeDrawerOpen(false, animated: false)
        }
        if showQuick {
            statusTrailingToPinConstraint?.isActive = false
            statusTrailingToQuickConstraint?.isActive = true
        } else {
            statusTrailingToQuickConstraint?.isActive = false
            statusTrailingToPinConstraint?.isActive = true
        }
    }

    private func effectiveEpisodes() -> [CNEpisodeItem] {
        let base = domEpisodes.isEmpty ? seedEpisodes : domEpisodes
        guard !base.isEmpty else { return [] }
        let curURL = webView.url?.absoluteString ?? lastRequestedURL?.absoluteString ?? ""
        let curPath = webView.url?.path ?? lastRequestedURL?.path ?? ""
        let hasMarked = base.contains { $0.current }
        if hasMarked || curURL.isEmpty { return base }
        return base.map { ep in
            var matched = false
            if !ep.url.isEmpty, let epURL = URL(string: ep.url) {
                if epURL.path == curPath && curPath.count > 6 {
                    matched = true
                } else if curURL.contains(epURL.lastPathComponent) && epURL.lastPathComponent.count > 6 {
                    matched = true
                }
            }
            guard matched else { return ep }
            return CNEpisodeItem(
                label: ep.label,
                title: ep.title,
                url: ep.url,
                vip: ep.vip,
                tag: ep.tag,
                current: true,
                domIndex: ep.domIndex
            )
        }
    }

    private func updateEpisodesButtonUI() {
        let accent = NSColor(srgbRed: 1.0, green: 0.45, blue: 0.25, alpha: 1.0)
        episodesButton.contentTintColor = isEpisodeDrawerOpen ? accent : nil
        let count = effectiveEpisodes().count
        if count > 0 {
            episodesButton.toolTip = "选集列表（共 \(count) 集，快捷键 E）"
            episodeCountLabel.stringValue = "共 \(count) 集"
        } else if isLoadingEpisodes {
            episodesButton.toolTip = "正在识别选集（快捷键 E）"
            episodeCountLabel.stringValue = "识别中…"
        } else {
            episodesButton.toolTip = "打开选集列表（快捷键 E）"
            episodeCountLabel.stringValue = ""
        }
    }

    private func setEpisodeDrawerOpen(_ open: Bool, animated: Bool = true) {
        if open && (isLoginMode || pipMode) { return }
        isEpisodeDrawerOpen = open
        updateEpisodesButtonUI()
        let drawerWidth: CGFloat = 320
        if open {
            episodeBackdropView.isHidden = false
            episodeDrawerView.isHidden = false
            renderEpisodeDrawer()
            if domEpisodes.isEmpty {
                refreshEpisodesFromWebView(force: false)
            }
            window?.contentView?.layoutSubtreeIfNeeded()
            if animated {
                episodeDrawerTrailingConstraint?.constant = drawerWidth
                window?.contentView?.layoutSubtreeIfNeeded()
                NSAnimationContext.runAnimationGroup { ctx in
                    ctx.duration = 0.2
                    ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                    self.episodeDrawerTrailingConstraint?.animator().constant = 0
                }
            } else {
                episodeDrawerTrailingConstraint?.constant = 0
            }
        } else {
            if animated && !episodeDrawerView.isHidden {
                NSAnimationContext.runAnimationGroup({ ctx in
                    ctx.duration = 0.16
                    ctx.timingFunction = CAMediaTimingFunction(name: .easeIn)
                    self.episodeDrawerTrailingConstraint?.animator().constant = drawerWidth
                }, completionHandler: { [weak self] in
                    guard let self = self, !self.isEpisodeDrawerOpen else { return }
                    self.episodeBackdropView.isHidden = true
                    self.episodeDrawerView.isHidden = true
                })
            } else {
                episodeDrawerTrailingConstraint?.constant = drawerWidth
                episodeBackdropView.isHidden = true
                episodeDrawerView.isHidden = true
            }
        }
    }

    private func scheduleEpisodeExtractions(generation: Int) {
        for item in episodeFetchWorkItems { item.cancel() }
        episodeFetchWorkItems.removeAll()
        for delay in [0.6, 2.0] {
            let work = DispatchWorkItem { [weak self] in
                guard let self = self,
                      self.loadGeneration == generation,
                      !self.isLoginMode,
                      self.window?.isVisible == true else {
                    return
                }
                self.refreshEpisodesFromWebView(force: false)
            }
            episodeFetchWorkItems.append(work)
            DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
        }
    }

    private func refreshEpisodesFromWebView(force: Bool) {
        guard !isLoginMode, let suffix = Self.domainSuffix[currentSite] else { return }
        if isLoadingEpisodes && !force { return }
        isLoadingEpisodes = true
        updateEpisodesButtonUI()
        if isEpisodeDrawerOpen && effectiveEpisodes().isEmpty {
            renderEpisodeDrawer()
        }
        let gen = loadGeneration
        let site = currentSite
        let js = "window.__rootvCNCollectEpisodes ? window.__rootvCNCollectEpisodes(\"\(site)\") : { ok: false, episodes: [] };"
        webView.evaluateJavaScript(js) { [weak self] result, _ in
            guard let self = self, self.loadGeneration == gen else { return }
            self.isLoadingEpisodes = false
            var parsed: [CNEpisodeItem] = []
            if let dict = result as? [String: Any],
               let arr = dict["episodes"] as? [[String: Any]] {
                for raw in arr.prefix(200) {
                    let label = ((raw["label"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let title = ((raw["title"] as? String) ?? label).trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !label.isEmpty else { continue }
                    var safeURL = ""
                    if let urlStr = raw["url"] as? String,
                       !urlStr.isEmpty,
                       let u = URL(string: urlStr),
                       let scheme = u.scheme?.lowercased(),
                       scheme == "http" || scheme == "https",
                       let host = u.host?.lowercased(),
                       host == suffix || host.hasSuffix("." + suffix) {
                        safeURL = u.absoluteString
                    }
                    let vip = (raw["vip"] as? Bool) ?? false
                    let tag = ((raw["tag"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let current = (raw["current"] as? Bool) ?? false
                    let domIndex = (raw["domIndex"] as? Int) ?? -1
                    parsed.append(CNEpisodeItem(
                        label: label,
                        title: title.isEmpty ? label : title,
                        url: safeURL,
                        vip: vip,
                        tag: tag,
                        current: current,
                        domIndex: domIndex
                    ))
                }
            }
            if !parsed.isEmpty || force {
                self.domEpisodes = parsed
            }
            self.updateEpisodesButtonUI()
            if self.isEpisodeDrawerOpen {
                self.renderEpisodeDrawer()
            }
        }
    }

    private func renderEpisodeDrawer() {
        let items = effectiveEpisodes()
        let width: CGFloat = 320
        for sub in episodeListContainer.subviews { sub.removeFromSuperview() }
        updateEpisodesButtonUI()

        if isLoadingEpisodes && items.isEmpty {
            let hint = NSTextField(labelWithString: "正在获取选集列表…")
            hint.font = .systemFont(ofSize: 13)
            hint.textColor = .secondaryLabelColor
            hint.alignment = .center
            hint.frame = NSRect(x: 16, y: 36, width: width - 32, height: 22)
            episodeListContainer.addSubview(hint)
            episodeListContainer.frame = NSRect(x: 0, y: 0, width: width, height: 120)
            return
        }

        if items.isEmpty {
            let hint = NSTextField(labelWithString: "当前页面暂未识别到选集")
            hint.font = .systemFont(ofSize: 13)
            hint.textColor = .secondaryLabelColor
            hint.alignment = .center
            hint.frame = NSRect(x: 16, y: 32, width: width - 32, height: 22)
            episodeListContainer.addSubview(hint)

            let retryBtn = NSButton(title: "重新识别", target: self, action: #selector(handleEpisodesRefresh))
            retryBtn.bezelStyle = .rounded
            retryBtn.font = .systemFont(ofSize: 12, weight: .medium)
            retryBtn.frame = NSRect(x: (width - 104) / 2, y: 68, width: 104, height: 28)
            episodeListContainer.addSubview(retryBtn)

            let fullBtn = NSButton(title: "切到完整网页选集", target: self, action: #selector(handleEpisodesFallbackFullPage))
            fullBtn.bezelStyle = .rounded
            fullBtn.font = .systemFont(ofSize: 12, weight: .medium)
            fullBtn.frame = NSRect(x: (width - 136) / 2, y: 106, width: 136, height: 28)
            episodeListContainer.addSubview(fullBtn)

            episodeListContainer.frame = NSRect(x: 0, y: 0, width: width, height: 160)
            return
        }

        let shortCount = items.filter { $0.label.count <= 6 }.count
        let useGrid = Double(shortCount) >= Double(items.count) * 0.6
        let pad: CGFloat = 14
        let gap: CGFloat = 8
        let tileH: CGFloat = 36
        let accent = NSColor(srgbRed: 1.0, green: 0.45, blue: 0.25, alpha: 1.0)
        let gold = NSColor(srgbRed: 0.96, green: 0.78, blue: 0.36, alpha: 1.0)
        var currentFrame: NSRect?

        if useGrid {
            let cols = 5
            let innerW = width - pad * 2
            let tileW = floor((innerW - gap * CGFloat(cols - 1)) / CGFloat(cols))
            for (idx, ep) in items.enumerated() {
                let row = idx / cols
                let col = idx % cols
                let x = pad + CGFloat(col) * (tileW + gap)
                let y = pad + CGFloat(row) * (tileH + gap)
                let btn = NSButton(frame: NSRect(x: x, y: y, width: tileW, height: tileH))
                btn.isBordered = false
                btn.wantsLayer = true
                btn.layer?.cornerRadius = 7
                btn.layer?.masksToBounds = true
                btn.layer?.backgroundColor = (ep.current ? accent : NSColor.white.withAlphaComponent(0.08)).cgColor
                if ep.vip && !ep.current {
                    btn.layer?.borderWidth = 0.75
                    btn.layer?.borderColor = gold.withAlphaComponent(0.42).cgColor
                }
                let text = ep.label
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 12.5, weight: ep.current ? .semibold : .medium),
                    .foregroundColor: ep.current ? NSColor.white : NSColor.white.withAlphaComponent(0.92),
                ]
                btn.attributedTitle = NSAttributedString(string: text, attributes: attrs)
                if !ep.tag.isEmpty {
                    let badge = NSTextField(labelWithString: ep.tag == "VIP" ? "VIP" : ep.tag)
                    badge.font = .systemFont(ofSize: 7.5, weight: .bold)
                    badge.textColor = ep.current ? NSColor.white.withAlphaComponent(0.92) : gold
                    badge.alignment = .right
                    badge.frame = NSRect(x: 2, y: 1, width: tileW - 5, height: 10)
                    btn.addSubview(badge)
                }
                btn.toolTip = ep.title + (ep.tag.isEmpty ? "" : " · \(ep.tag)")
                btn.tag = idx
                btn.target = self
                btn.action = #selector(handleEpisodeTileClick(_:))
                episodeListContainer.addSubview(btn)
                if ep.current { currentFrame = btn.frame }
            }
            let rows = (items.count + cols - 1) / cols
            let totalH = max(episodeScrollView.contentSize.height, pad * 2 + CGFloat(rows) * tileH + CGFloat(max(0, rows - 1)) * gap)
            episodeListContainer.frame = NSRect(x: 0, y: 0, width: width, height: totalH)
        } else {
            let itemW = width - pad * 2
            for (idx, ep) in items.enumerated() {
                let y = pad + CGFloat(idx) * (tileH + gap)
                let btn = NSButton(frame: NSRect(x: pad, y: y, width: itemW, height: tileH))
                btn.isBordered = false
                btn.alignment = .left
                btn.wantsLayer = true
                btn.layer?.cornerRadius = 7
                btn.layer?.masksToBounds = true
                btn.layer?.backgroundColor = (ep.current ? accent : NSColor.white.withAlphaComponent(0.08)).cgColor
                let displayTitle = ep.tag.isEmpty ? ep.title : "[\(ep.tag)] \(ep.title)"
                let pStyle = NSMutableParagraphStyle()
                pStyle.lineBreakMode = .byTruncatingTail
                pStyle.headIndent = 10
                pStyle.firstLineHeadIndent = 10
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 12.5, weight: ep.current ? .semibold : .regular),
                    .foregroundColor: ep.current ? NSColor.white : NSColor.white.withAlphaComponent(0.92),
                    .paragraphStyle: pStyle,
                ]
                btn.attributedTitle = NSAttributedString(string: displayTitle, attributes: attrs)
                btn.toolTip = displayTitle
                btn.tag = idx
                btn.target = self
                btn.action = #selector(handleEpisodeTileClick(_:))
                episodeListContainer.addSubview(btn)
                if ep.current { currentFrame = btn.frame }
            }
            let totalH = max(episodeScrollView.contentSize.height, pad * 2 + CGFloat(items.count) * tileH + CGFloat(max(0, items.count - 1)) * gap)
            episodeListContainer.frame = NSRect(x: 0, y: 0, width: width, height: totalH)
        }

        if let targetFrame = currentFrame {
            DispatchQueue.main.async { [weak self] in
                self?.episodeListContainer.scrollToVisible(targetFrame.insetBy(dx: 0, dy: -24))
            }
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

    private static func cleanWebTitle(_ raw: String) -> String {
        var title = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty else { return "" }
        let patterns = [
            #"\s*[-_—|]\s*(?:电视剧|电影|动漫|综艺|纪录片|少儿|正片|高清|完整|正版|蓝光|超清|1080[pP]|4[kK]|视频|在线观看|全集|免费观看|优酷|腾讯视频|爱奇艺|芒果\s*TV).*$"#,
            #"\s*[-_—|]\s*(?:优酷|腾讯视频|爱奇艺|芒果\s*TV|youku|iqiyi|mgtv|qq)\s*$"#,
        ]
        for pattern in patterns {
            if let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) {
                let range = NSRange(title.startIndex..., in: title)
                let cleaned = regex.stringByReplacingMatches(in: title, options: [], range: range, withTemplate: "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if !cleaned.isEmpty {
                    title = cleaned
                }
            }
        }
        return title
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

    @objc private func handleEpisodesToggle() {
        setEpisodeDrawerOpen(!isEpisodeDrawerOpen)
    }

    @objc private func handleEpisodesClose() {
        setEpisodeDrawerOpen(false)
    }

    @objc private func handleEpisodesRefresh() {
        refreshEpisodesFromWebView(force: true)
    }

    @objc private func handleEpisodesFallbackFullPage() {
        setEpisodeDrawerOpen(false)
        if theaterMode {
            theaterMode = false
            setBaseStatus("完整网页模式 · 可查看选集/评论/登录")
            applyTheaterMode()
        }
    }

    @objc private func handleEpisodeTileClick(_ sender: NSButton) {
        let items = effectiveEpisodes()
        let idx = sender.tag
        guard idx >= 0 && idx < items.count else { return }
        let ep = items[idx]
        setEpisodeDrawerOpen(false)
        showTemporaryStatus("正在切换到 \(ep.label)")

        let validatedURL: URL? = {
            guard !ep.url.isEmpty,
                  let suffix = Self.domainSuffix[currentSite],
                  let u = URL(string: ep.url),
                  let scheme = u.scheme?.lowercased(),
                  scheme == "http" || scheme == "https",
                  let host = u.host?.lowercased(),
                  host == suffix || host.hasSuffix("." + suffix) else {
                return nil
            }
            return u
        }()

        if ep.domIndex >= 0 {
            let fbJSON: String = {
                guard let u = validatedURL,
                      let data = try? JSONSerialization.data(withJSONObject: [u.absoluteString]),
                      let arr = String(data: data, encoding: .utf8),
                      arr.count >= 2 else {
                    return "\"\""
                }
                return String(arr.dropFirst().dropLast())
            }()
            let js = "window.__rootvCNSelectEpisode ? window.__rootvCNSelectEpisode(\(ep.domIndex), \(fbJSON)) : { ok: false };"
            webView.evaluateJavaScript(js) { [weak self] result, _ in
                guard let self = self else { return }
                let ok = (result as? [String: Any])?["ok"] as? Bool ?? false
                if !ok, let targetURL = validatedURL {
                    self.lastRequestedURL = targetURL
                    self.loadGeneration += 1
                    self.startLoad(targetURL, generation: self.loadGeneration)
                } else {
                    self.scheduleEpisodeExtractions(generation: self.loadGeneration)
                }
            }
        } else if let targetURL = validatedURL {
            lastRequestedURL = targetURL
            loadGeneration += 1
            startLoad(targetURL, generation: loadGeneration)
        } else {
            showTemporaryStatus("未找到该集的播放链接")
        }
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
        case "toggle_episodes":
            guard !isLoginMode, !pipMode, window?.isVisible == true else { return }
            setEpisodeDrawerOpen(!isEpisodeDrawerOpen)
        case "escape":
            if isEpisodeDrawerOpen {
                setEpisodeDrawerOpen(false)
            } else if pipMode {
                setPipMode(false)
            } else if window?.styleMask.contains(.fullScreen) == true {
                setNativeFullscreen(false)
            }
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
        seedEpisodes = []
        domEpisodes = []
        isLoadingEpisodes = false
        setEpisodeDrawerOpen(false, animated: false)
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
        if let rawTitle = webView.title?.trimmingCharacters(in: .whitespacesAndNewlines), !rawTitle.isEmpty {
            let t = Self.cleanWebTitle(rawTitle)
            if !t.isEmpty {
                titleLabel.stringValue = t
                if !isLoginMode && window?.isVisible == true {
                    currentPlaybackSummary.title = t
                    currentPlaybackSummary.siteLabel = Self.siteLabels[currentSite] ?? currentSite
                    currentPlaybackSummary.active = true
                    notifyPlaybackState(active: true)
                }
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
        if !isLoginMode && Self.isWatchURL(site: currentSite, url: url) {
            scheduleEpisodeExtractions(generation: loadGeneration)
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
