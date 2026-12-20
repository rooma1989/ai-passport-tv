import Cocoa
import WebKit

struct CapturedWebStream {
    let streamUrl: String
    let kind: String
    let pageUrl: String
    let title: String
    let thumb: String
    let referer: String
    let userAgent: String
    var duration: Int

    func toDictionary() -> [String: Any] {
        [
            "url": streamUrl,
            "kind": kind,
            "pageUrl": pageUrl,
            "title": title,
            "thumb": thumb,
            "referer": referer,
            "userAgent": userAgent,
            "duration": duration,
        ]
    }
}

private final class WeakSniffScriptHandler: NSObject, WKScriptMessageHandler {
    weak var delegate: WKScriptMessageHandler?

    init(_ delegate: WKScriptMessageHandler) {
        self.delegate = delegate
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        delegate?.userContentController(userContentController, didReceive: message)
    }
}

final class WebSniffWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let webView: WKWebView
    private let backButton = NSButton()
    private let forwardButton = NSButton()
    private let reloadButton = NSButton()
    private let statusLabel = NSTextField(labelWithString: "正在加载网页…")
    private let streamPopup = NSPopUpButton()
    private let useButton = NSButton(title: "等待视频流…", target: nil, action: nil)

    private var captured: [CapturedWebStream] = []
    private var initialURL: URL?

    var onCapture: ((CapturedWebStream) -> Void)?

    // Passive observer script injected into the page and embedded iframes.
    // Never clicks, solves challenges, or alters site behavior; only observes loaded media URLs.
    private static let observerScript = """
    (function() {
      if (window.__rootvSniffInstalled) return;
      window.__rootvSniffInstalled = true;

      var seen = Object.create(null);
      var IGNORED_EXT = /\\.(?:ts|m4s|mpd|vtt|srt|ass|png|jpe?g|webp|gif|svg|ico|css|woff2?|ttf|otf)(?:[?#]|$)/i;
      var M3U8_RE = /(?:\\.m3u8(?:[?#]|$)|[?&](?:type|format)=m3u8\\b|\\/(?:hls|m3u8)\\b[^?#]*\\.m3u8)/i;
      var MEDIA_RE = /\\.(mp4|webm|m4v|mov|mkv|flv)(?:[?#]|$)/i;

      function absUrl(raw) {
        if (!raw || typeof raw !== "string") return "";
        var s = raw.trim();
        if (!s || s.indexOf("blob:") === 0 || s.indexOf("data:") === 0) return "";
        try {
          var u = new URL(s, location.href);
          if (u.protocol !== "http:" && u.protocol !== "https:") return "";
          if (u.hostname === "127.0.0.1" || u.hostname === "localhost") return "";
          return u.href;
        } catch (_) {
          return "";
        }
      }

      function classify(u) {
        if (!u) return "";
        var pathOnly = u.split(/[?#]/)[0];
        if (IGNORED_EXT.test(pathOnly) && !M3U8_RE.test(u)) return "";
        if (M3U8_RE.test(u)) return "hls";
        var m = MEDIA_RE.exec(pathOnly);
        return m ? m[1].toLowerCase() : "";
      }

      function pageMeta() {
        var title = "";
        var thumb = "";
        var duration = 0;
        try {
          var mTitle = document.querySelector('meta[property="og:title"], meta[name="twitter:title"]');
          title = (mTitle && mTitle.getAttribute("content")) || document.title || "";
          var mThumb = document.querySelector('meta[property="og:image"], meta[name="twitter:image"]');
          var rawThumb = (mThumb && mThumb.getAttribute("content")) || "";
          thumb = rawThumb ? absUrl(rawThumb) : "";
          var vids = document.querySelectorAll("video");
          for (var i = 0; i < vids.length; i++) {
            var d = vids[i].duration;
            if (isFinite(d) && d > duration && d >= 15) duration = Math.round(d);
          }
        } catch (_) {}
        return { title: String(title || "").trim().slice(0, 120), thumb: thumb, duration: duration };
      }

      function report(rawUrl) {
        var full = absUrl(rawUrl);
        if (!full) return;
        var kind = classify(full);
        if (!kind) return;
        var key = kind + "|" + full;
        if (seen[key]) return;
        seen[key] = true;
        var meta = pageMeta();
        try {
          window.webkit.messageHandlers.rootvSniff.postMessage({
            url: full,
            kind: kind,
            frameUrl: location.href || "",
            title: meta.title,
            thumb: meta.thumb,
            duration: meta.duration
          });
        } catch (_) {}
      }

      if (typeof window.fetch === "function") {
        var origFetch = window.fetch;
        window.fetch = function(input, init) {
          try {
            var u = typeof input === "string" ? input : (input && input.url);
            if (u) report(u);
          } catch (_) {}
          return origFetch.apply(this, arguments);
        };
      }

      if (window.XMLHttpRequest && XMLHttpRequest.prototype && XMLHttpRequest.prototype.open) {
        var origOpen = XMLHttpRequest.prototype.open;
        XMLHttpRequest.prototype.open = function(method, url) {
          try {
            if (url) report(url);
          } catch (_) {}
          return origOpen.apply(this, arguments);
        };
      }

      try {
        var mediaDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "src");
        if (mediaDesc && mediaDesc.set) {
          Object.defineProperty(HTMLMediaElement.prototype, "src", {
            configurable: true,
            enumerable: mediaDesc.enumerable,
            get: mediaDesc.get,
            set: function(val) {
              report(val);
              return mediaDesc.set.call(this, val);
            }
          });
        }
      } catch (_) {}

      document.addEventListener("loadstart", function(e) {
        var t = e.target;
        if (t && (t.tagName === "VIDEO" || t.tagName === "SOURCE")) {
          report(t.currentSrc || t.src || t.getAttribute("src") || "");
        }
      }, true);
      document.addEventListener("loadedmetadata", function(e) {
        var t = e.target;
        if (t && t.tagName === "VIDEO" && isFinite(t.duration) && t.duration >= 15) {
          try {
            window.webkit.messageHandlers.rootvSniff.postMessage({
              url: "",
              kind: "meta",
              duration: Math.round(t.duration)
            });
          } catch (_) {}
        }
      }, true);

      function scanPerf() {
        try {
          if (performance && typeof performance.getEntriesByType === "function") {
            var list = performance.getEntriesByType("resource");
            for (var i = 0; i < list.length; i++) {
              if (list[i] && list[i].name) report(list[i].name);
            }
          }
          var nodes = document.querySelectorAll("video[src], video source[src]");
          for (var j = 0; j < nodes.length; j++) {
            report(nodes[j].currentSrc || nodes[j].src || nodes[j].getAttribute("src") || "");
          }
        } catch (_) {}
      }

      if (typeof PerformanceObserver === "function") {
        try {
          var po = new PerformanceObserver(function(list) {
            var entries = list.getEntries();
            for (var i = 0; i < entries.length; i++) {
              if (entries[i] && entries[i].name) report(entries[i].name);
            }
          });
          po.observe({ entryTypes: ["resource"] });
        } catch (_) {}
      }

      setInterval(scanPerf, 1500);
    })();
    """

    init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = WKWebsiteDataStore.default()
        if #available(macOS 12.3, *) {
            config.preferences.isElementFullscreenEnabled = true
        } else {
            config.preferences.setValue(true, forKey: "fullScreenEnabled")
        }
        config.mediaTypesRequiringUserActionForPlayback = []

        let script = WKUserScript(
            source: Self.observerScript,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: false
        )
        config.userContentController.addUserScript(script)

        self.webView = WKWebView(frame: NSRect(x: 0, y: 0, width: 1080, height: 740), configuration: config)
        self.webView.allowsBackForwardNavigationGestures = true
        self.webView.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15"

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1080, height: 740),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "应用内打开网页并捕获视频流"
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 15.0 / 255.0, green: 15.0 / 255.0, blue: 18.0 / 255.0, alpha: 1.0)
        window.minSize = NSSize(width: 720, height: 520)
        window.isReleasedWhenClosed = false
        window.center()

        super.init(window: window)
        window.delegate = self

        config.userContentController.add(WeakSniffScriptHandler(self), name: "rootvSniff")
        webView.navigationDelegate = self
        webView.uiDelegate = self

        setupLayout(in: window)
        updateUI()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    private func setupLayout(in window: NSWindow) {
        guard let contentView = window.contentView else { return }

        let toolbar = NSView()
        toolbar.translatesAutoresizingMaskIntoConstraints = false
        toolbar.wantsLayer = true
        toolbar.layer?.backgroundColor = NSColor(srgbRed: 24.0 / 255.0, green: 24.0 / 255.0, blue: 29.0 / 255.0, alpha: 1.0).cgColor

        let divider = NSView()
        divider.translatesAutoresizingMaskIntoConstraints = false
        divider.wantsLayer = true
        divider.layer?.backgroundColor = NSColor(white: 1.0, alpha: 0.1).cgColor

        func configureNavButton(_ btn: NSButton, title: String, action: Selector) {
            btn.title = title
            btn.bezelStyle = .rounded
            btn.target = self
            btn.action = action
            btn.translatesAutoresizingMaskIntoConstraints = false
            btn.setContentHuggingPriority(.required, for: .horizontal)
        }

        configureNavButton(backButton, title: "‹", action: #selector(goBack))
        configureNavButton(forwardButton, title: "›", action: #selector(goForward))
        configureNavButton(reloadButton, title: "↻", action: #selector(reloadPage))

        statusLabel.translatesAutoresizingMaskIntoConstraints = false
        statusLabel.font = NSFont.systemFont(ofSize: 13, weight: .medium)
        statusLabel.textColor = NSColor(white: 0.9, alpha: 0.88)
        statusLabel.lineBreakMode = .byTruncatingMiddle
        statusLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)

        streamPopup.translatesAutoresizingMaskIntoConstraints = false
        streamPopup.isHidden = true
        streamPopup.setContentHuggingPriority(.defaultHigh, for: .horizontal)

        useButton.translatesAutoresizingMaskIntoConstraints = false
        useButton.bezelStyle = .rounded
        useButton.target = self
        useButton.action = #selector(useSelectedStream)
        useButton.contentTintColor = .white
        if #available(macOS 11.0, *) {
            useButton.bezelColor = NSColor(srgbRed: 1.0, green: 107.0 / 255.0, blue: 61.0 / 255.0, alpha: 1.0)
        }
        useButton.keyEquivalent = "\r"
        useButton.setContentHuggingPriority(.required, for: .horizontal)

        webView.translatesAutoresizingMaskIntoConstraints = false

        toolbar.addSubview(backButton)
        toolbar.addSubview(forwardButton)
        toolbar.addSubview(reloadButton)
        toolbar.addSubview(statusLabel)
        toolbar.addSubview(streamPopup)
        toolbar.addSubview(useButton)
        toolbar.addSubview(divider)

        contentView.addSubview(toolbar)
        contentView.addSubview(webView)

        NSLayoutConstraint.activate([
            toolbar.topAnchor.constraint(equalTo: contentView.topAnchor),
            toolbar.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            toolbar.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            toolbar.heightAnchor.constraint(equalToConstant: 52),

            divider.leadingAnchor.constraint(equalTo: toolbar.leadingAnchor),
            divider.trailingAnchor.constraint(equalTo: toolbar.trailingAnchor),
            divider.bottomAnchor.constraint(equalTo: toolbar.bottomAnchor),
            divider.heightAnchor.constraint(equalToConstant: 1),

            backButton.leadingAnchor.constraint(equalTo: toolbar.leadingAnchor, constant: 12),
            backButton.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),
            backButton.widthAnchor.constraint(equalToConstant: 30),

            forwardButton.leadingAnchor.constraint(equalTo: backButton.trailingAnchor, constant: 4),
            forwardButton.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),
            forwardButton.widthAnchor.constraint(equalToConstant: 30),

            reloadButton.leadingAnchor.constraint(equalTo: forwardButton.trailingAnchor, constant: 4),
            reloadButton.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),
            reloadButton.widthAnchor.constraint(equalToConstant: 32),

            statusLabel.leadingAnchor.constraint(equalTo: reloadButton.trailingAnchor, constant: 12),
            statusLabel.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),
            statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: streamPopup.leadingAnchor, constant: -10),

            useButton.trailingAnchor.constraint(equalTo: toolbar.trailingAnchor, constant: -14),
            useButton.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),

            streamPopup.trailingAnchor.constraint(equalTo: useButton.leadingAnchor, constant: -8),
            streamPopup.centerYAnchor.constraint(equalTo: toolbar.centerYAnchor),
            streamPopup.widthAnchor.constraint(lessThanOrEqualToConstant: 260),

            webView.topAnchor.constraint(equalTo: toolbar.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            webView.bottomAnchor.constraint(equalTo: contentView.bottomAnchor),
        ])
    }

    func open(url: URL) {
        initialURL = url
        captured.removeAll()
        updateUI()
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        webView.load(URLRequest(url: url))
    }

    func stopAndClose() {
        captured.removeAll()
        if let blank = URL(string: "about:blank") {
            webView.load(URLRequest(url: blank))
        }
        window?.orderOut(nil)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        stopAndClose()
        return false
    }

    @objc private func goBack() {
        if webView.canGoBack {
            webView.goBack()
        }
    }

    @objc private func goForward() {
        if webView.canGoForward {
            webView.goForward()
        }
    }

    @objc private func reloadPage() {
        captured.removeAll()
        updateUI()
        webView.reload()
    }

    @objc private func useSelectedStream() {
        guard !captured.isEmpty else { return }
        let idx = max(0, min(captured.count - 1, streamPopup.indexOfSelectedItem))
        let picked = captured[idx]
        stopAndClose()
        onCapture?(picked)
    }

    private func updateUI() {
        backButton.isEnabled = webView.canGoBack
        forwardButton.isEnabled = webView.canGoForward
        let host = (webView.url ?? initialURL)?.host ?? "网页"
        if captured.isEmpty {
            statusLabel.stringValue = "\(host) · 如需人机验证或点播放请直接操作，视频流加载后自动捕获"
            streamPopup.isHidden = true
            useButton.title = "等待视频流…"
            useButton.isEnabled = false
        } else {
            statusLabel.stringValue = "\(host) · 已捕获 \(captured.count) 条视频流，点右侧按钮播放或入库"
            streamPopup.removeAllItems()
            for item in captured {
                let tag = item.kind == "hls" ? "[HLS]" : "[\(item.kind.uppercased())]"
                let tail = URL(string: item.streamUrl)?.lastPathComponent ?? item.streamUrl
                let shortTail = tail.isEmpty ? item.streamUrl : tail
                streamPopup.addItem(withTitle: "\(tag) \(shortTail.prefix(40))")
            }
            streamPopup.isHidden = captured.count < 2
            useButton.title = captured.count > 1 ? "使用此视频流 (\(captured.count))" : "使用此视频流"
            useButton.isEnabled = true
        }
    }

    // MARK: - WKScriptMessageHandler

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "rootvSniff",
              let body = message.body as? [String: Any],
              let kind = body["kind"] as? String else {
            return
        }
        let durNum = (body["duration"] as? NSNumber)?.intValue ?? 0
        if kind == "meta" {
            if durNum >= 15 {
                for i in captured.indices where durNum > captured[i].duration {
                    captured[i].duration = durNum
                }
            }
            return
        }
        guard let rawUrl = body["url"] as? String,
              !rawUrl.isEmpty, !kind.isEmpty else {
            return
        }
        if let existing = captured.firstIndex(where: { $0.streamUrl == rawUrl }) {
            if durNum >= 15 && durNum > captured[existing].duration {
                captured[existing].duration = durNum
            }
            return
        }

        let topUrl = webView.url?.absoluteString ?? initialURL?.absoluteString ?? ""
        let frameUrl = (body["frameUrl"] as? String) ?? ""
        let rawTitle = (body["title"] as? String) ?? ""
        let mainTitle = webView.title ?? ""
        let chosenTitle = !mainTitle.isEmpty ? mainTitle : rawTitle
        let thumb = (body["thumb"] as? String) ?? ""
        let referer = !topUrl.isEmpty ? topUrl : frameUrl
        let ua = webView.customUserAgent ?? ""

        let item = CapturedWebStream(
            streamUrl: rawUrl,
            kind: kind,
            pageUrl: !topUrl.isEmpty ? topUrl : frameUrl,
            title: chosenTitle,
            thumb: thumb,
            referer: referer,
            userAgent: ua,
            duration: durNum >= 15 ? durNum : 0
        )

        if kind == "hls" {
            // Prefer HLS streams at the front of the list.
            let insertAt = captured.firstIndex(where: { $0.kind != "hls" }) ?? captured.count
            captured.insert(item, at: insertAt)
        } else {
            captured.append(item)
        }
        updateUI()
    }

    // MARK: - WKNavigationDelegate & WKUIDelegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        updateUI()
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        updateUI()
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if navigationAction.targetFrame == nil {
            webView.load(navigationAction.request)
        }
        return nil
    }
}
