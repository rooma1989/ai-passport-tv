import Cocoa
import WebKit
import LocalAuthentication
import Security
import CryptoKit

private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    weak var delegate: WKScriptMessageHandler?

    init(_ delegate: WKScriptMessageHandler) {
        self.delegate = delegate
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        delegate?.userContentController(userContentController, didReceive: message)
    }
}

final class MainWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    struct NowPlayingInfo {
        let active: Bool
        let isCN: Bool
        let paused: Bool
        let title: String
        let artist: String
        let position: Double
        let duration: Double
        let rate: Double
    }

    private let webView: WKWebView
    private var hasLoadedConsole = false
    private var hasFinishedConsoleLoad = false
    private var isAppReady = false
    private var consoleNavigation: WKNavigation?
    private var appReadyFallbackWorkItem: DispatchWorkItem?
    private var transientRetryCount = 0
    private var transientRetryWorkItem: DispatchWorkItem?
    private var pendingRoute: String?
    private var pendingCommandPalette = false
    private var pendingOpenUrl: String?
    private var pendingLocalFiles: [String] = []
    private var currentConsoleURL: URL?
    private var sniffWindowController: WebSniffWindowController?
    private var cnWindowController: CNPlatformWindowController?
    private var isPipActive = false
    private var isTransitioningFullScreen = false
    private var pendingPipAspect: Double?
    private var savedPrePipFrame: NSRect?
    private var savedPrePipMinSize = NSSize(width: 820, height: 560)
    private var savedPipFrame: NSRect?
    private struct MiniModeSavedState {
        let frame: NSRect
        let level: NSWindow.Level
        let collectionBehavior: NSWindow.CollectionBehavior
        let contentAspectRatio: NSSize
        let resizeIncrements: NSSize
        let minSize: NSSize
    }
    private var isMiniModeActive = false
    private var pendingMiniMode = false
    private var savedMiniState: MiniModeSavedState?
    private var isSnappingMiniWindow = false
    private var miniSnapWorkItem: DispatchWorkItem?

    var onOpenPhoneQR: (() -> Void)?
    var onRequestReloadOrReconnect: (() -> Void)?
    var onOpenBrowserApp: ((Bool) -> Void)?
    var onSetLaunchMode: ((String) -> Void)?
    var onNowPlayingChanged: ((NowPlayingInfo) -> Void)?
    var onNotify: ((_ id: String, _ title: String, _ body: String, _ route: String) -> Void)?
    var onPomodoroTick: ((Bool, String) -> Void)?
    private var lastBuiltInNowPlaying: NowPlayingInfo?
    private var currentLaunchMode: String = "native"
    private var playbackSleepActivity: NSObjectProtocol?

    private static let macOSBridgeScript = """
    (function() {
      var docEl = document.documentElement;
      if (docEl) docEl.classList.add("rootv-macos-app");
      var interactive = 'a, button, input, select, textarea, label, [role="button"], [tabindex], .ttabs, .tbtns, .tchip, .topqr, .wml, .me, .signin';
      var pipControls = 'a, button, input, select, textarea, label, [role="button"], [role="slider"], #pcCtl, .pcmenu, .pckeys, .pcparts, .pcend, .pcbanner';
      var pipSuppressClickUntil = 0;
      document.addEventListener("click", function(e) {
        if (Date.now() < pipSuppressClickUntil) {
          e.preventDefault();
          e.stopPropagation();
        }
      }, true);
      document.addEventListener("mousedown", function(e) {
        if (e.button !== 0 || e.altKey || e.ctrlKey || e.metaKey) return;
        var el = e.target instanceof Element ? e.target : (e.target && e.target.parentElement);
        if (!el) return;
        var inPip = docEl && docEl.classList.contains("rootv-macos-pip");
        if (inPip) {
          if (el.closest(pipControls)) return;
          if (el.closest("#pcwin .pchead")) {
            try {
              window.webkit.messageHandlers.rootvWindow.postMessage({ action: "drag" });
              e.preventDefault();
            } catch (_) {}
            return;
          }
          if (el.closest("#pcwin .pcbox")) {
            var sx = e.clientX, sy = e.clientY, dragged = false;
            var onMove = function(me) {
              if (dragged) return;
              if (Math.abs(me.clientX - sx) + Math.abs(me.clientY - sy) < 4) return;
              dragged = true;
              pipSuppressClickUntil = Date.now() + 300;
              cleanup();
              try {
                window.webkit.messageHandlers.rootvWindow.postMessage({ action: "drag" });
              } catch (_) {}
            };
            var cleanup = function() {
              document.removeEventListener("mousemove", onMove, true);
              document.removeEventListener("mouseup", cleanup, true);
            };
            document.addEventListener("mousemove", onMove, true);
            document.addEventListener("mouseup", cleanup, true);
            return;
          }
          return;
        }
        if (!el.closest("#top, #login")) return;
        if (el.closest(interactive)) return;
        try {
          window.webkit.messageHandlers.rootvWindow.postMessage({ action: "drag" });
          e.preventDefault();
        } catch (_) {}
      }, false);
      document.addEventListener("dblclick", function(e) {
        var el = e.target instanceof Element ? e.target : (e.target && e.target.parentElement);
        if (!el) return;
        var inPip = docEl && docEl.classList.contains("rootv-macos-pip");
        if (inPip && el.closest("#pcwin .pchead") && !el.closest(pipControls)) {
          try {
            window.webkit.messageHandlers.rootvWindow.postMessage({ action: "pip", on: false });
          } catch (_) {}
          return;
        }
        if (!el.closest("#top")) return;
        if (el.closest(interactive)) return;
        try {
          window.webkit.messageHandlers.rootvWindow.postMessage({ action: "zoom" });
        } catch (_) {}
      }, false);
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
        config.allowsAirPlayForMediaPlayback = true

        let hasVaultTouchID = Self.canUseVaultBiometrics()
        let capsScript = WKUserScript(
            source: "window.__rootvNativeCaps = Object.assign(window.__rootvNativeCaps || {}, { vaultTouchID: \(hasVaultTouchID ? "true" : "false") });",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        config.userContentController.addUserScript(capsScript)

        let bridgeScript = WKUserScript(
            source: Self.macOSBridgeScript,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        config.userContentController.addUserScript(bridgeScript)

        self.webView = WKWebView(frame: NSRect(x: 0, y: 0, width: 1200, height: 800), configuration: config)
        self.webView.allowsBackForwardNavigationGestures = true
        self.webView.setValue(false, forKey: "drawsBackground")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "小鼠电视"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isMovableByWindowBackground = false
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 11.0 / 255.0, green: 11.0 / 255.0, blue: 13.0 / 255.0, alpha: 1.0)
        window.minSize = NSSize(width: 820, height: 560)
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("RooTVMainWindow")
        window.collectionBehavior.insert(.fullScreenPrimary)

        super.init(window: window)
        window.delegate = self

        config.userContentController.add(WeakScriptMessageHandler(self), name: "rootvWindow")
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.translatesAutoresizingMaskIntoConstraints = false

        if let contentView = window.contentView {
            contentView.addSubview(webView)
            NSLayoutConstraint.activate([
                webView.topAnchor.constraint(equalTo: contentView.topAnchor),
                webView.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
                webView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
                webView.bottomAnchor.constraint(equalTo: contentView.bottomAnchor)
            ])
        }

        showSplash(message: "正在启动小鼠电视…", detail: "正在连接本地电视服务")
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    deinit {
        miniSnapWorkItem?.cancel()
        appReadyFallbackWorkItem?.cancel()
        transientRetryWorkItem?.cancel()
        setPlaybackPreventSleep(false)
    }

    // MARK: - Window Lifecycle

    func showAndFocus() {
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if let cn = cnWindowController, cn.isWindowOpen {
            cn.bringToFront(makeKey: true)
        }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        keepCNPlayerAboveMain()
    }

    func windowDidBecomeMain(_ notification: Notification) {
        keepCNPlayerAboveMain()
    }

    private func keepCNPlayerAboveMain() {
        guard let mainWin = window, let cn = cnWindowController else { return }
        DispatchQueue.main.async { [weak mainWin, weak cn] in
            guard let mainWin = mainWin else { return }
            cn?.orderAboveIfVisible(mainWindow: mainWin)
        }
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if isPipActive {
            setNativePip(false, aspect: 16.0 / 9.0, animate: false)
        }
        setPlaybackPreventSleep(false)
        pauseMainPlayerIfActive()
        // Keep rootv-core running in the background when the user closes the window.
        sender.orderOut(nil)
        return false
    }

    func windowWillClose(_ notification: Notification) {
        setPlaybackPreventSleep(false)
    }

    func windowWillEnterFullScreen(_ notification: Notification) {
        if isMiniModeActive {
            setMiniFloatingMode(false, animate: false)
        }
        if isPipActive {
            setNativePip(false, aspect: 16.0 / 9.0, animate: false)
        }
        isTransitioningFullScreen = true
        updateFullScreenClass(true)
    }

    func windowDidEnterFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = false
        updateFullScreenClass(true)
    }

    func windowWillExitFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = true
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        isTransitioningFullScreen = false
        updateFullScreenClass(false)
        if let aspect = pendingPipAspect {
            pendingPipAspect = nil
            pendingMiniMode = false
            setNativePip(true, aspect: aspect)
        } else if pendingMiniMode {
            pendingMiniMode = false
            setMiniFloatingMode(true)
        }
    }

    func windowDidFailToEnterFullScreen(_ window: NSWindow) {
        isTransitioningFullScreen = false
        updateFullScreenClass(window.styleMask.contains(.fullScreen))
    }

    func windowDidFailToExitFullScreen(_ window: NSWindow) {
        isTransitioningFullScreen = false
        pendingPipAspect = nil
        pendingMiniMode = false
        updateFullScreenClass(window.styleMask.contains(.fullScreen))
    }

    func windowDidMove(_ notification: Notification) {
        guard isMiniModeActive, !isSnappingMiniWindow else { return }
        scheduleMiniCornerSnap(delay: 0.12)
    }

    func windowDidEndLiveResize(_ notification: Notification) {
        guard isMiniModeActive, !isSnappingMiniWindow else { return }
        miniSnapWorkItem?.cancel()
        miniSnapWorkItem = nil
        snapMiniWindowToNearestCorner()
    }

    private func updateFullScreenClass(_ isFullScreen: Bool) {
        let value = isFullScreen ? "true" : "false"
        webView.evaluateJavaScript(
            "if(document.documentElement){document.documentElement.classList.toggle('rootv-macos-fullscreen', \(value));window.dispatchEvent(new CustomEvent('rootv-fullscreen',{detail:{on:\(value)}}));}",
            completionHandler: nil
        )
    }

    private func updatePipClass(_ isPip: Bool) {
        let value = isPip ? "true" : "false"
        webView.evaluateJavaScript(
            "if(document.documentElement){document.documentElement.classList.toggle('rootv-macos-pip', \(value));window.dispatchEvent(new CustomEvent('rootv-pip',{detail:{on:\(value)}}));}",
            completionHandler: nil
        )
    }

    private func updateMiniModeClass(_ enabled: Bool) {
        let value = enabled ? "true" : "false"
        webView.evaluateJavaScript(
            "if(document.documentElement){document.documentElement.classList.toggle('rootv-macos-mini', \(value));}window.dispatchEvent(new CustomEvent('rootv-mini-mode',{detail:{enabled:\(value)}}));",
            completionHandler: nil
        )
    }

    func toggleMiniFloatingMode() {
        setMiniFloatingMode(!isMiniModeActive)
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

    private func setMiniFloatingMode(_ enabled: Bool, animate: Bool = true) {
        guard let win = window else { return }
        if animate && isTransitioningFullScreen { return }
        if enabled {
            if isMiniModeActive { return }
            if isPipActive {
                setNativePip(false, aspect: 16.0 / 9.0, animate: false)
            }
            if win.styleMask.contains(.fullScreen) {
                pendingMiniMode = true
                isTransitioningFullScreen = true
                win.toggleFullScreen(nil)
                return
            }
            savedMiniState = MiniModeSavedState(
                frame: win.frame,
                level: win.level,
                collectionBehavior: win.collectionBehavior,
                contentAspectRatio: win.contentAspectRatio,
                resizeIncrements: win.resizeIncrements,
                minSize: win.minSize
            )
            let screenFrame = (win.screen ?? NSScreen.main)?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            let miniW: CGFloat = 420.0
            let miniH: CGFloat = 236.0
            let margin: CGFloat = 16.0
            let targetFrame = NSRect(
                x: screenFrame.maxX - miniW - margin,
                y: screenFrame.minY + margin,
                width: miniW,
                height: miniH
            )
            win.minSize = NSSize(width: 280, height: 158)
            win.level = .floating
            win.collectionBehavior.insert(.canJoinAllSpaces)
            win.contentAspectRatio = NSSize(width: 16, height: 9)
            isMiniModeActive = true
            isSnappingMiniWindow = true
            updateMiniModeClass(true)
            win.setFrame(targetFrame, display: true, animate: animate)
            showWindow(nil)
            win.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { [weak self] in
                self?.isSnappingMiniWindow = false
            }
        } else {
            pendingMiniMode = false
            miniSnapWorkItem?.cancel()
            miniSnapWorkItem = nil
            if !isMiniModeActive { return }
            isMiniModeActive = false
            isSnappingMiniWindow = false
            if let saved = savedMiniState {
                savedMiniState = nil
                win.level = saved.level
                win.collectionBehavior = saved.collectionBehavior
                if saved.contentAspectRatio.width > 0 && saved.contentAspectRatio.height > 0 {
                    win.contentAspectRatio = saved.contentAspectRatio
                } else {
                    win.resizeIncrements = (saved.resizeIncrements.width > 0 && saved.resizeIncrements.height > 0)
                        ? saved.resizeIncrements
                        : NSSize(width: 1, height: 1)
                }
                win.minSize = saved.minSize
                win.setFrame(clampedFrameOnVisibleScreen(saved.frame), display: true, animate: animate)
            } else {
                win.level = .normal
                win.collectionBehavior.remove(.canJoinAllSpaces)
                win.resizeIncrements = NSSize(width: 1, height: 1)
                win.minSize = NSSize(width: 820, height: 560)
            }
            updateMiniModeClass(false)
        }
    }

    private func scheduleMiniCornerSnap(delay: TimeInterval) {
        miniSnapWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self = self, self.isMiniModeActive, !self.isSnappingMiniWindow else { return }
            if NSEvent.pressedMouseButtons != 0 {
                self.scheduleMiniCornerSnap(delay: 0.08)
                return
            }
            self.miniSnapWorkItem = nil
            self.snapMiniWindowToNearestCorner()
        }
        miniSnapWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
    }

    private func snapMiniWindowToNearestCorner() {
        guard isMiniModeActive, !isSnappingMiniWindow, let win = window,
              !win.styleMask.contains(.fullScreen) else { return }
        guard let screenFrame = (win.screen ?? NSScreen.main)?.visibleFrame else { return }
        let margin: CGFloat = 16.0
        let threshold: CGFloat = 36.0
        var frame = win.frame
        let corners: [NSPoint] = [
            NSPoint(x: screenFrame.minX + margin, y: screenFrame.minY + margin),
            NSPoint(x: screenFrame.maxX - frame.width - margin, y: screenFrame.minY + margin),
            NSPoint(x: screenFrame.minX + margin, y: screenFrame.maxY - frame.height - margin),
            NSPoint(x: screenFrame.maxX - frame.width - margin, y: screenFrame.maxY - frame.height - margin),
        ]
        var bestCorner: NSPoint?
        var bestDist = threshold + 0.001
        for corner in corners {
            let dist = hypot(frame.origin.x - corner.x, frame.origin.y - corner.y)
            if dist <= threshold && dist < bestDist {
                bestDist = dist
                bestCorner = corner
            }
        }
        guard let targetOrigin = bestCorner else { return }
        if abs(frame.origin.x - targetOrigin.x) < 0.5 && abs(frame.origin.y - targetOrigin.y) < 0.5 {
            return
        }
        frame.origin = targetOrigin
        isSnappingMiniWindow = true
        win.setFrame(frame, display: true, animate: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { [weak self] in
            self?.isSnappingMiniWindow = false
        }
    }

    private func setNativePip(_ on: Bool, aspect: Double, animate: Bool = true) {
        guard let win = window else { return }
        if animate && isTransitioningFullScreen { return }
        let safeAspect = max(0.4, min(3.0, aspect))
        if on {
            if isPipActive { return }
            if isMiniModeActive {
                setMiniFloatingMode(false, animate: false)
            }
            if win.styleMask.contains(.fullScreen) {
                pendingPipAspect = safeAspect
                isTransitioningFullScreen = true
                win.toggleFullScreen(nil)
                return
            }
            savedPrePipFrame = win.frame
            savedPrePipMinSize = win.minSize

            let screenFrame = (win.screen ?? NSScreen.main)?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            let targetFrame: NSRect
            if let prevPip = savedPipFrame {
                let clampedPrev = clampedFrameOnVisibleScreen(prevPip)
                let w = max(280.0, min(screenFrame.width - 48.0, clampedPrev.width))
                let h = max(158.0, min(screenFrame.height - 48.0, (w / safeAspect).rounded()))
                let x = max(screenFrame.minX, min(clampedPrev.minX, screenFrame.maxX - w))
                let y = max(screenFrame.minY, min(clampedPrev.minY, screenFrame.maxY - h))
                targetFrame = NSRect(x: x, y: y, width: w, height: h)
            } else {
                let w: CGFloat
                let h: CGFloat
                if safeAspect >= 1.0 {
                    w = 480.0
                    h = (w / safeAspect).rounded()
                } else {
                    h = 420.0
                    w = (h * safeAspect).rounded()
                }
                let x = screenFrame.maxX - w - 24.0
                let y = screenFrame.minY + 24.0
                targetFrame = NSRect(x: x, y: y, width: w, height: h)
            }

            win.minSize = NSSize(width: 280, height: 158)
            win.level = .floating
            win.collectionBehavior.insert(.canJoinAllSpaces)
            win.contentAspectRatio = NSSize(width: safeAspect * 100.0, height: 100.0)
            win.standardWindowButton(.closeButton)?.isHidden = true
            win.standardWindowButton(.miniaturizeButton)?.isHidden = true
            win.standardWindowButton(.zoomButton)?.isHidden = true
            isPipActive = true
            updatePipClass(true)
            win.setFrame(targetFrame, display: true, animate: animate)
        } else {
            pendingPipAspect = nil
            if !isPipActive { return }
            savedPipFrame = win.frame
            win.level = .normal
            win.collectionBehavior.remove(.canJoinAllSpaces)
            win.resizeIncrements = NSSize(width: 1, height: 1)
            win.standardWindowButton(.closeButton)?.isHidden = false
            win.standardWindowButton(.miniaturizeButton)?.isHidden = false
            win.standardWindowButton(.zoomButton)?.isHidden = false
            win.minSize = savedPrePipMinSize
            isPipActive = false
            updatePipClass(false)
            if let prev = savedPrePipFrame {
                win.setFrame(clampedFrameOnVisibleScreen(prev), display: true, animate: animate)
            }
        }
    }

    // MARK: - Console & Splash Loading

    var isConsoleLoaded: Bool {
        hasLoadedConsole
    }

    var hasPendingWork: Bool {
        pendingRoute != nil || pendingCommandPalette || pendingOpenUrl != nil || !pendingLocalFiles.isEmpty
    }

    func showSplash(message: String, detail: String = "") {
        hasLoadedConsole = false
        hasFinishedConsoleLoad = false
        isAppReady = false
        consoleNavigation = nil
        appReadyFallbackWorkItem?.cancel()
        appReadyFallbackWorkItem = nil
        setPlaybackPreventSleep(false)
        let escapedMsg = escapeHTML(message)
        let escapedDetail = escapeHTML(detail)
        let html = """
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8">
        <style>
          :root { color-scheme: dark; }
          html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            background: #0b0b0d;
            color: #f5f5f7;
            font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
            display: flex;
            align-items: center;
            justify-content: center;
            user-select: none;
          }
          .card {
            text-align: center;
            padding: 32px 40px;
          }
          .spinner {
            width: 34px;
            height: 34px;
            margin: 0 auto 20px;
            border: 3px solid rgba(255, 107, 61, 0.22);
            border-top-color: #ff6b3d;
            border-radius: 50%;
            animation: spin 0.9s linear infinite;
          }
          @keyframes spin {
            to { transform: rotate(360deg); }
          }
          h1 {
            margin: 0 0 8px;
            font-size: 20px;
            font-weight: 600;
            letter-spacing: 0.5px;
          }
          p {
            margin: 0;
            font-size: 13px;
            color: rgba(235, 235, 245, 0.68);
          }
        </style>
        </head>
        <body>
          <div class="card">
            <div class="spinner"></div>
            <h1>\(escapedMsg)</h1>
            <p>\(escapedDetail)</p>
          </div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    func loadConsoleURL(_ url: URL) {
        hasLoadedConsole = true
        hasFinishedConsoleLoad = false
        isAppReady = false
        appReadyFallbackWorkItem?.cancel()
        appReadyFallbackWorkItem = nil
        transientRetryWorkItem?.cancel()
        transientRetryWorkItem = nil
        transientRetryCount = 0
        currentConsoleURL = url
        setPlaybackPreventSleep(false)
        consoleNavigation = webView.load(URLRequest(url: url))
    }

    private func scheduleTransientServerRetry(for url: URL) {
        transientRetryWorkItem?.cancel()
        transientRetryCount += 1
        showSplash(message: "正在启动小鼠电视…", detail: "电视服务正在就绪，正在自动重连…")
        if transientRetryCount > 12 {
            transientRetryCount = 0
            hasLoadedConsole = false
            consoleNavigation = nil
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                self?.onRequestReloadOrReconnect?()
            }
            return
        }
        let work = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            self.transientRetryWorkItem = nil
            self.consoleNavigation = self.webView.load(URLRequest(url: url))
        }
        transientRetryWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.0, execute: work)
    }

    func reloadContent() {
        setPlaybackPreventSleep(false)
        if hasLoadedConsole, webView.url != nil {
            hasFinishedConsoleLoad = false
            isAppReady = false
            appReadyFallbackWorkItem?.cancel()
            appReadyFallbackWorkItem = nil
            consoleNavigation = webView.reload()
        } else {
            onRequestReloadOrReconnect?()
        }
    }

    func resetZoom() {
        webView.pageZoom = 1.0
    }

    func zoomIn() {
        webView.pageZoom = min(2.5, webView.pageZoom + 0.1)
    }

    func zoomOut() {
        webView.pageZoom = max(0.5, webView.pageZoom - 0.1)
    }

    // MARK: - WKScriptMessageHandler

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "rootvWindow",
              let body = message.body as? [String: Any],
              let action = body["action"] as? String else {
            return
        }

        switch action {
        case "drag":
            if let win = window, let event = NSApp.currentEvent,
               event.type == .leftMouseDown || event.type == .leftMouseDragged {
                win.isMovable = true
                win.performDrag(with: event)
            }
        case "zoom":
            window?.performZoom(nil)
        case "show":
            showAndFocus()
        case "appReady":
            appReadyFallbackWorkItem?.cancel()
            appReadyFallbackWorkItem = nil
            isAppReady = true
            drainPendingActions()
        case "fullscreen":
            showAndFocus()
            guard let win = window, !isTransitioningFullScreen else { return }
            let isFull = win.styleMask.contains(.fullScreen)
            let want = (body["on"] as? Bool) ?? !isFull
            if want != isFull {
                if want {
                    if isMiniModeActive {
                        setMiniFloatingMode(false, animate: false)
                    }
                    if isPipActive {
                        setNativePip(false, aspect: 16.0 / 9.0, animate: false)
                    }
                }
                isTransitioningFullScreen = true
                win.toggleFullScreen(nil)
            }
        case "pip":
            let want = (body["on"] as? Bool) ?? !isPipActive
            let aspect = max(0.4, min(3.0, (body["aspect"] as? Double) ?? (16.0 / 9.0)))
            setNativePip(want, aspect: aspect)
        case "toggleMiniMode":
            if Thread.isMainThread {
                toggleMiniFloatingMode()
            } else {
                DispatchQueue.main.async { [weak self] in
                    self?.toggleMiniFloatingMode()
                }
            }
        case "pomodoroTick":
            let running = (body["running"] as? Bool) ?? false
            let label = (body["label"] as? String) ?? ""
            if Thread.isMainThread {
                onPomodoroTick?(running, label)
            } else {
                DispatchQueue.main.async { [weak self] in
                    self?.onPomodoroTick?(running, label)
                }
            }
        case "theme":
            let theme = body["theme"] as? String ?? "dark"
            if theme == "light" {
                window?.appearance = NSAppearance(named: .aqua)
                window?.backgroundColor = NSColor(srgbRed: 242.0 / 255.0, green: 242.0 / 255.0, blue: 246.0 / 255.0, alpha: 1.0)
            } else {
                window?.appearance = NSAppearance(named: .darkAqua)
                window?.backgroundColor = NSColor(srgbRed: 11.0 / 255.0, green: 11.0 / 255.0, blue: 13.0 / 255.0, alpha: 1.0)
            }
        case "sniff":
            guard let raw = body["url"] as? String,
                  let targetURL = URL(string: raw),
                  let scheme = targetURL.scheme?.lowercased(),
                  scheme == "http" || scheme == "https" else {
                return
            }
            openWebSniffWindow(url: targetURL)
        case "openBrowserApp":
            let asApp = !(body["tab"] as? Bool ?? false)
            onOpenBrowserApp?(asApp)
        case "setLaunchMode":
            if let mode = body["mode"] as? String {
                onSetLaunchMode?(mode)
            }
        case "openCNPlayer":
            guard let site = body["site"] as? String,
                  let suffix = Self.cnDomainSuffix[site],
                  let raw = body["url"] as? String,
                  let targetURL = URL(string: raw),
                  let scheme = targetURL.scheme?.lowercased(),
                  scheme == "http" || scheme == "https",
                  let host = targetURL.host?.lowercased(),
                  host == suffix || host.hasSuffix("." + suffix) else {
                return
            }
            let title = (body["title"] as? String) ?? ""
            var parsedEpisodes: [CNEpisodeItem] = []
            if let rawEpisodes = body["episodes"] as? [[String: Any]] {
                for raw in rawEpisodes.prefix(200) {
                    let epTitle = ((raw["title"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let epRawURL = ((raw["url"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !epTitle.isEmpty,
                          let epURL = URL(string: epRawURL),
                          let epScheme = epURL.scheme?.lowercased(),
                          epScheme == "http" || epScheme == "https",
                          let epHost = epURL.host?.lowercased(),
                          epHost == suffix || epHost.hasSuffix("." + suffix) else {
                        continue
                    }
                    let vip = (raw["vip"] as? Bool) ?? false
                    parsedEpisodes.append(CNEpisodeItem(
                        label: epTitle,
                        title: epTitle,
                        url: epURL.absoluteString,
                        vip: vip,
                        tag: vip ? "VIP" : "",
                        current: false,
                        domIndex: -1
                    ))
                }
            }
            openCNWindow(site: site, url: targetURL, title: title, isLogin: false, episodes: parsedEpisodes)
        case "openCNLogin":
            guard let site = body["site"] as? String,
                  let loginURLString = Self.cnLoginURL[site],
                  let loginURL = URL(string: loginURLString) else {
                return
            }
            openCNWindow(site: site, url: loginURL, title: "扫码登录", isLogin: true)
        case "clearCNCookies":
            guard let site = body["site"] as? String,
                  Self.cnDomainSuffix[site] != nil else {
                return
            }
            ensureCNWindowController().clearCookies(for: site)
        case "focusCNPlayer":
            cnWindowController?.bringToFront(makeKey: true)
        case "toggleCNPip":
            cnWindowController?.togglePipFromHost()
        case "closeCNPlayer":
            cnWindowController?.closeFromHost()
        case "controlCNPlayer":
            let cmd = (body["cmd"] as? String) ?? (body["action"] as? String) ?? ""
            let payload = (body["payload"] as? [String: Any]) ?? [:]
            if !cmd.isEmpty {
                cnWindowController?.execRemoteControl(action: cmd, payload: payload)
            }
        case "nowPlaying":
            let playing = (body["playing"] as? Bool) ?? false
            let paused = (body["paused"] as? Bool) ?? !playing
            let title = (body["title"] as? String) ?? ""
            let artist = (body["artist"] as? String) ?? ""
            let position = max(0.0, Self.doubleValue(body["position"]) ?? 0.0)
            let duration = max(0.0, Self.doubleValue(body["duration"]) ?? 0.0)
            let rate = max(0.0, Self.doubleValue(body["rate"]) ?? (paused ? 0.0 : 1.0))
            let info = NowPlayingInfo(
                active: playing,
                isCN: false,
                paused: paused,
                title: title,
                artist: artist,
                position: position,
                duration: duration,
                rate: rate
            )
            lastBuiltInNowPlaying = info
            if cnWindowController?.currentPlaybackSummary.active != true {
                onNowPlayingChanged?(info)
            }
        case "playbackSleep":
            let active = (body["active"] as? Bool) ?? false
            setPlaybackPreventSleep(active)
        case "notify":
            let id = (body["id"] as? String) ?? UUID().uuidString
            let title = (body["title"] as? String) ?? "RooTV 更新提醒"
            let notifBody = (body["body"] as? String) ?? ""
            let route = (body["route"] as? String) ?? "lib/calendar"
            onNotify?(id, title, notifBody, route)
        case "syncSpotlight":
            let items = body["items"] as? [[String: Any]] ?? []
            SpotlightIndexer.shared.indexLibraryItems(items)
        case "clearSpotlight":
            SpotlightIndexer.shared.clearAll()
        case "vaultBiometricEnroll":
            let account = Self.sanitizeVaultAccount(body["account"])
            guard let token = body["token"] as? String, !token.isEmpty else {
                dispatchVaultBioEvent(["action": "enroll", "ok": false, "account": account])
                return
            }
            let ok = Self.saveVaultToken(token, account: account)
            dispatchVaultBioEvent(["action": "enroll", "ok": ok, "account": account])
        case "vaultBiometricClear":
            let account = Self.sanitizeVaultAccount(body["account"])
            Self.deleteVaultToken(account: account)
            dispatchVaultBioEvent(["action": "clear", "ok": true, "account": account])
        case "vaultBiometricUnlock":
            let account = Self.sanitizeVaultAccount(body["account"])
            let context = LAContext()
            var authError: NSError?
            guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &authError) else {
                let msg = authError?.localizedDescription ?? "此设备暂不支持系统解锁验证"
                dispatchVaultBioEvent(["action": "unlock", "ok": false, "error": msg, "account": account])
                return
            }
            context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "解锁小鼠电视私密片库保险箱") { [weak self] success, error in
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    guard success else {
                        let msg = error?.localizedDescription ?? "验证已取消"
                        self.dispatchVaultBioEvent(["action": "unlock", "ok": false, "error": msg, "account": account])
                        return
                    }
                    let result = Self.loadVaultToken(account: account)
                    if let token = result.token, !token.isEmpty {
                        self.dispatchVaultBioEvent(["action": "unlock", "ok": true, "token": token, "account": account])
                    } else {
                        let msg = result.status == errSecItemNotFound ? "未找到已绑定的解锁凭据" : "读取解锁凭据失败"
                        self.dispatchVaultBioEvent(["action": "unlock", "ok": false, "error": msg, "account": account])
                    }
                }
            }
        default:
            break
        }
    }

    func handleNativeMediaCommand(action: String, payload: [String: Any]) {
        if let cn = cnWindowController, cn.isWindowOpen {
            cn.execRemoteControl(action: action, payload: payload)
            return
        }
        let detail: [String: Any] = [
            "action": action,
            "payload": payload,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: detail, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-media-key',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func focusActivePlayerWindow() {
        if let cn = cnWindowController, cn.isWindowOpen {
            cn.bringToFront(makeKey: true)
        } else {
            showAndFocus()
        }
    }

    func notifySystemWake() {
        webView.evaluateJavaScript(
            "window.dispatchEvent(new CustomEvent('rootv-system-wake'));",
            completionHandler: nil
        )
    }

    func setPlaybackPreventSleep(_ active: Bool) {
        if active {
            guard playbackSleepActivity == nil else { return }
            playbackSleepActivity = ProcessInfo.processInfo.beginActivity(
                options: [.idleDisplaySleepDisabled, .userInitiatedAllowingIdleSystemSleep],
                reason: "RooTV video playback"
            )
        } else if let token = playbackSleepActivity {
            ProcessInfo.processInfo.endActivity(token)
            playbackSleepActivity = nil
        }
    }

    func pauseMainPlayerIfActive() {
        webView.evaluateJavaScript(
            "(function(){var ms=document.querySelectorAll('video,audio');for(var i=0;i<ms.length;i++){try{ms[i].pause();}catch(_){}}})();",
            completionHandler: nil
        )
    }

    func pauseSniffWindowIfActive() {
        guard let sniff = sniffWindowController,
              let contentView = sniff.window?.contentView else {
            return
        }
        let pauseJS = "(function(){var ms=document.querySelectorAll('video,audio');for(var i=0;i<ms.length;i++){try{ms[i].pause();}catch(_){}}})();"
        func pauseIn(_ view: NSView) {
            if let wv = view as? WKWebView {
                wv.evaluateJavaScript(pauseJS, completionHandler: nil)
                return
            }
            for sub in view.subviews {
                pauseIn(sub)
            }
        }
        pauseIn(contentView)
    }

    func notifyBossKeyHide() {
        setPlaybackPreventSleep(false)
        pauseMainPlayerIfActive()
        webView.evaluateJavaScript(
            "window.dispatchEvent(new CustomEvent('rootv-boss-hide'));",
            completionHandler: nil
        )
        pauseCNPlayerIfActive()
        pauseSniffWindowIfActive()
    }

    func notifySystemLock() {
        setPlaybackPreventSleep(false)
        if isConsoleLoaded {
            webView.evaluateJavaScript(
                "window.dispatchEvent(new CustomEvent('rootv-system-lock')); window.dispatchEvent(new CustomEvent('rootv-boss-hide'));",
                completionHandler: nil
            )
        }
        pauseCNPlayerIfActive()
        pauseSniffWindowIfActive()
    }

    func pauseCNPlayerIfActive() {
        cnWindowController?.pauseForSystemOrBossHide()
    }

    private func drainPendingActions() {
        if let route = pendingRoute, !route.isEmpty {
            pendingRoute = nil
            dispatchNavigateRoute(route)
        }
        if pendingCommandPalette {
            pendingCommandPalette = false
            dispatchOpenCommandPalette()
        }
        if let openUrl = pendingOpenUrl, !openUrl.isEmpty {
            pendingOpenUrl = nil
            dispatchOpenExternalMediaURL(openUrl)
        }
        if !pendingLocalFiles.isEmpty {
            let lastFile = pendingLocalFiles.last
            pendingLocalFiles.removeAll()
            if let filePath = lastFile, !filePath.isEmpty {
                dispatchOpenLocalFile(filePath)
            }
        }
    }

    func openCommandPalette() {
        showAndFocus()
        if !isConsoleLoaded || !hasFinishedConsoleLoad || !isAppReady || webView.isLoading {
            pendingCommandPalette = true
            return
        }
        dispatchOpenCommandPalette()
    }

    private func dispatchOpenCommandPalette() {
        webView.evaluateJavaScript(
            "window.dispatchEvent(new CustomEvent('rootv-open-cmdk'));",
            completionHandler: nil
        )
    }

    func openExternalMediaURL(_ urlString: String) {
        showAndFocus()
        if !isConsoleLoaded || !hasFinishedConsoleLoad || !isAppReady || webView.isLoading {
            pendingOpenUrl = urlString
            return
        }
        dispatchOpenExternalMediaURL(urlString)
    }

    private func dispatchOpenExternalMediaURL(_ urlString: String) {
        let payload: [String: Any] = ["url": urlString]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-open-url',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func openLocalFile(_ url: URL) {
        guard url.isFileURL else { return }
        let path = url.path
        guard !path.isEmpty else { return }
        if !isConsoleLoaded || !hasFinishedConsoleLoad || !isAppReady || webView.isLoading {
            pendingLocalFiles.append(path)
            return
        }
        dispatchOpenLocalFile(path)
    }

    private func dispatchOpenLocalFile(_ path: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: ["path": path], options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-open-local-file',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func navigateToRoute(_ route: String) {
        let trimmed = route.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !isConsoleLoaded || !hasFinishedConsoleLoad || !isAppReady || webView.isLoading {
            pendingRoute = trimmed
            return
        }
        dispatchNavigateRoute(trimmed)
    }

    private func dispatchNavigateRoute(_ route: String) {
        let payload: [String: Any] = ["route": route]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-navigate',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private static let vaultKeychainService = "io.github.ai-passport-tv.RooTV.vault"

    private static func canUseVaultBiometrics() -> Bool {
        let context = LAContext()
        return context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
    }

    private static func sanitizeVaultAccount(_ raw: Any?) -> String {
        guard let text = raw as? String else { return "default" }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "default" }
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_@+-")
        if trimmed.count <= 64 && trimmed.unicodeScalars.allSatisfy({ allowed.contains($0) }) {
            return trimmed
        }
        let digest = SHA256.hash(data: Data(trimmed.utf8))
        let hex = digest.map { String(format: "%02x", $0) }.joined()
        return "acct_" + hex.prefix(24)
    }

    private static func saveVaultToken(_ token: String, account: String) -> Bool {
        guard let data = token.data(using: .utf8) else { return false }
        let matchQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: vaultKeychainService,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(matchQuery as CFDictionary)
        var addQuery = matchQuery
        addQuery[kSecValueData as String] = data
        addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        return SecItemAdd(addQuery as CFDictionary, nil) == errSecSuccess
    }

    private static func deleteVaultToken(account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: vaultKeychainService,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }

    private static func loadVaultToken(account: String) -> (token: String?, status: OSStatus) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: vaultKeychainService,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess,
              let data = item as? Data,
              let token = String(data: data, encoding: .utf8) else {
            return (nil, status)
        }
        return (token, status)
    }

    private func dispatchVaultBioEvent(_ detail: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: detail, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-vault-bio',{detail:\(jsonText)}));"
        if Thread.isMainThread {
            webView.evaluateJavaScript(js, completionHandler: nil)
        } else {
            DispatchQueue.main.async { [weak self] in
                self?.webView.evaluateJavaScript(js, completionHandler: nil)
            }
        }
    }

    func restoreNormalFrameBeforeQuit() {
        if isMiniModeActive {
            setMiniFloatingMode(false, animate: false)
        }
        if isPipActive {
            setNativePip(false, aspect: 16.0 / 9.0, animate: false)
        }
        restoreCNWindowFrameIfPip()
    }

    func restoreCNWindowFrameIfPip() {
        cnWindowController?.restoreNormalFrameIfPip()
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

    func syncLaunchMode(_ mode: String) {
        currentLaunchMode = mode
        guard let data = try? JSONSerialization.data(withJSONObject: ["mode": mode], options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let escapedMode = mode.replacingOccurrences(of: "\"", with: "")
        let js = "window.__rootvLaunchMode=\"\(escapedMode)\";window.dispatchEvent(new CustomEvent('rootv-launch-mode',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    @discardableResult
    static func openInBrowser(_ url: URL, asAppWindow: Bool) -> String {
        guard asAppWindow else {
            NSWorkspace.shared.open(url)
            return "默认浏览器"
        }
        let chromiumBrowsers: [(String, String)] = [
            ("com.google.Chrome", "Google Chrome"),
            ("com.microsoft.edgemac", "Microsoft Edge"),
            ("com.brave.Browser", "Brave"),
            ("org.chromium.Chromium", "Chromium"),
            ("com.vivaldi.Vivaldi", "Vivaldi"),
        ]
        for (bundleID, name) in chromiumBrowsers {
            guard let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID),
                  let execURL = Bundle(url: appURL)?.executableURL else {
                continue
            }
            let proc = Process()
            proc.executableURL = execURL
            proc.arguments = ["--app=\(url.absoluteString)", "--window-size=1360,860"]
            proc.standardOutput = FileHandle.nullDevice
            proc.standardError = FileHandle.nullDevice
            do {
                try proc.run()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                        .first?
                        .activate(options: [.activateIgnoringOtherApps])
                }
                return name
            } catch {
                continue
            }
        }
        NSWorkspace.shared.open(url)
        return "默认浏览器"
    }

    private static let cnDomainSuffix: [String: String] = [
        "qq": "qq.com",
        "youku": "youku.com",
        "iqiyi": "iqiyi.com",
        "mgtv": "mgtv.com",
    ]
    private static let cnLoginURL: [String: String] = [
        "qq": "https://v.qq.com/",
        "youku": "https://www.youku.com/",
        "iqiyi": "https://www.iqiyi.com/",
        "mgtv": "https://www.mgtv.com/",
    ]

    private func ensureCNWindowController() -> CNPlatformWindowController {
        if let existing = cnWindowController {
            return existing
        }
        let controller = CNPlatformWindowController()
        controller.onSessionSync = { [weak self] site, loggedIn, netscape in
            self?.deliverCNSession(site: site, loggedIn: loggedIn, netscape: netscape)
        }
        controller.onFavorite = { [weak self] site, url, title in
            self?.deliverCNFavorite(site: site, url: url, title: title)
        }
        controller.onWindowClosed = { [weak self] site in
            self?.deliverCNClosed(site: site)
        }
        controller.onPlaybackStateChanged = { [weak self] active, site, title, url, pip, pinned in
            guard let self = self else { return }
            self.deliverCNState(active: active, site: site, title: title, url: url, pip: pip, pinned: pinned)
            self.emitCNNowPlaying(active: active)
        }
        controller.onTelemetry = { [weak self] info in
            guard let self = self else { return }
            self.deliverCNTelemetry(info)
            self.emitCNNowPlaying(active: true)
        }
        cnWindowController = controller
        return controller
    }

    private func emitCNNowPlaying(active: Bool) {
        if active, let summary = cnWindowController?.currentPlaybackSummary, summary.active {
            onNowPlayingChanged?(NowPlayingInfo(
                active: true,
                isCN: true,
                paused: summary.paused,
                title: summary.title,
                artist: summary.siteLabel,
                position: summary.position,
                duration: summary.duration,
                rate: summary.rate
            ))
        } else if let builtIn = lastBuiltInNowPlaying, builtIn.active {
            onNowPlayingChanged?(builtIn)
        } else {
            onNowPlayingChanged?(NowPlayingInfo(
                active: false,
                isCN: false,
                paused: true,
                title: "",
                artist: "",
                position: 0.0,
                duration: 0.0,
                rate: 0.0
            ))
        }
    }

    private func openCNWindow(site: String, url: URL, title: String, isLogin: Bool, episodes: [CNEpisodeItem] = []) {
        ensureCNWindowController().open(site: site, url: url, title: title, isLogin: isLogin, episodes: episodes)
    }

    private func deliverCNSession(site: String, loggedIn: Bool, netscape: String) {
        let payload: [String: Any] = [
            "site": site,
            "logged_in": loggedIn,
            "cookies_netscape": netscape,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-cnplat-session',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func deliverCNFavorite(site: String, url: String, title: String) {
        let payload: [String: Any] = [
            "site": site,
            "url": url,
            "title": title,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-cnplat-fav',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func deliverCNClosed(site: String) {
        let payload: [String: Any] = ["site": site]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-cnplat-closed',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func deliverCNState(active: Bool, site: String, title: String, url: String, pip: Bool, pinned: Bool) {
        let payload: [String: Any] = [
            "active": active,
            "site": site,
            "title": title,
            "url": url,
            "pip": pip,
            "pinned": pinned,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-cnplat-state',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func deliverCNTelemetry(_ info: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: info, options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-cnplat-telemetry',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func openWebSniffWindow(url: URL) {
        if sniffWindowController == nil {
            let controller = WebSniffWindowController()
            controller.onCapture = { [weak self] captured in
                self?.deliverCapturedStream(captured)
            }
            sniffWindowController = controller
        }
        sniffWindowController?.open(url: url)
    }

    private func deliverCapturedStream(_ captured: CapturedWebStream) {
        showAndFocus()
        guard let data = try? JSONSerialization.data(withJSONObject: captured.toDictionary(), options: []),
              let jsonText = String(data: data, encoding: .utf8) else {
            return
        }
        let js = "window.dispatchEvent(new CustomEvent('rootv-web-sniff',{detail:\(jsonText)}));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    // MARK: - External & Flasher URL Routing

    static func openFlasherURL(_ url: URL) {
        let supportedBrowsers = ["com.google.Chrome", "com.microsoft.edgemac"]
        for bundleID in supportedBrowsers {
            if let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) {
                let config = NSWorkspace.OpenConfiguration()
                config.activates = true
                NSWorkspace.shared.open([url], withApplicationAt: appURL, configuration: config, completionHandler: nil)
                return
            }
        }

        let alert = NSAlert()
        alert.messageText = "需要使用 Chrome 或 Edge 刷固件"
        alert.informativeText = "当前电脑未检测到 Google Chrome 或 Microsoft Edge。内置窗口不支持 Web Serial 串口连接，将尝试使用系统默认浏览器打开；若无法连接设备，请安装并使用 Chrome 或 Edge。"
        alert.alertStyle = .informational
        alert.addButton(withTitle: "继续打开")
        alert.runModal()
        NSWorkspace.shared.open(url)
    }

    private func isLocalhostURL(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return host == "localhost" || host == "127.0.0.1" || host == "::1"
    }

    private func isFlasherURL(_ url: URL) -> Bool {
        let path = url.path.lowercased()
        return path == "/flash" || path.hasPrefix("/flash/")
    }

    private func isSameOriginTVURL(_ url: URL) -> Bool {
        guard isLocalhostURL(url) else { return false }
        if let base = currentConsoleURL, let basePort = base.port, let urlPort = url.port, basePort != urlPort {
            return false
        }
        let path = url.path
        return path == "/tv" || path.hasPrefix("/tv/")
    }

    // MARK: - WKNavigationDelegate

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        if #available(macOS 11.3, *), navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }

        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }

        let scheme = (url.scheme ?? "").lowercased()
        if scheme == "about" || scheme == "data" || scheme == "blob" {
            decisionHandler(.allow)
            return
        }

        if scheme != "http" && scheme != "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }

        if isLocalhostURL(url) && isFlasherURL(url) {
            Self.openFlasherURL(url)
            decisionHandler(.cancel)
            return
        }

        let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
        if !isLocalhostURL(url) && (isMainFrame || navigationAction.navigationType == .linkActivated) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }

        decisionHandler(.allow)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if navigationResponse.isForMainFrame,
           let http = navigationResponse.response as? HTTPURLResponse,
           (http.statusCode == 502 || http.statusCode == 503),
           let url = http.url,
           isSameOriginTVURL(url) {
            decisionHandler(.cancel)
            scheduleTransientServerRetry(for: url)
            return
        }
        if #available(macOS 11.3, *) {
            var isAttachment = false
            if let http = navigationResponse.response as? HTTPURLResponse {
                for (key, value) in http.allHeaderFields {
                    if String(describing: key).lowercased() == "content-disposition",
                       String(describing: value).lowercased().contains("attachment") {
                        isAttachment = true
                        break
                    }
                }
            }
            if !navigationResponse.canShowMIMEType || isAttachment {
                decisionHandler(.download)
                return
            }
        }
        decisionHandler(.allow)
    }

    @available(macOS 11.3, *)
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    @available(macOS 11.3, *)
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if let win = window {
            updateFullScreenClass(win.styleMask.contains(.fullScreen))
        }
        updateMiniModeClass(isMiniModeActive)
        syncLaunchMode(currentLaunchMode)
        guard hasLoadedConsole, let url = webView.url, isSameOriginTVURL(url) else {
            return
        }
        transientRetryWorkItem?.cancel()
        transientRetryWorkItem = nil
        transientRetryCount = 0
        hasFinishedConsoleLoad = true
        if isAppReady {
            drainPendingActions()
            return
        }
        // Fallback in case the loaded web UI does not post `appReady`.
        appReadyFallbackWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self = self,
                  self.hasLoadedConsole,
                  self.hasFinishedConsoleLoad,
                  !self.isAppReady else {
                return
            }
            self.appReadyFallbackWorkItem = nil
            self.isAppReady = true
            self.drainPendingActions()
        }
        appReadyFallbackWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.0, execute: work)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleLoadFailure(error, navigation: navigation)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleLoadFailure(error, navigation: navigation)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        setPlaybackPreventSleep(false)
        hasFinishedConsoleLoad = false
        isAppReady = false
        appReadyFallbackWorkItem?.cancel()
        appReadyFallbackWorkItem = nil
        if hasLoadedConsole, let activeURL = webView.url, isSameOriginTVURL(activeURL), activeURL.path != "/tv/local-login" {
            consoleNavigation = webView.reload()
        } else {
            hasLoadedConsole = false
            consoleNavigation = nil
            onRequestReloadOrReconnect?()
        }
    }

    private func handleLoadFailure(_ error: Error, navigation: WKNavigation?) {
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled {
            return
        }
        if nsError.domain == "WebKitErrorDomain" && nsError.code == 102 {
            return
        }
        guard navigation == nil || navigation === consoleNavigation else {
            return
        }
        showSplash(message: "正在重新连接小鼠电视…", detail: error.localizedDescription)
    }

    // MARK: - WKUIDelegate

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        let handler: (NSApplication.ModalResponse) -> Void = { response in
            if response == .OK {
                completionHandler(panel.urls)
            } else {
                completionHandler(nil)
            }
        }
        if let win = window, win.isVisible {
            panel.beginSheetModal(for: win, completionHandler: handler)
        } else {
            panel.begin(completionHandler: handler)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "小鼠电视"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.runModal()
        completionHandler()
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "小鼠电视"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        let response = alert.runModal()
        completionHandler(response == .alertFirstButtonReturn)
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "小鼠电视"
        alert.informativeText = prompt
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.window.initialFirstResponder = input

        let response = alert.runModal()
        if response == .alertFirstButtonReturn {
            completionHandler(input.stringValue)
        } else {
            completionHandler(nil)
        }
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isLocalhostURL(url) && isFlasherURL(url) {
                Self.openFlasherURL(url)
            } else if isSameOriginTVURL(url) {
                webView.load(URLRequest(url: url))
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    // MARK: - Helpers

    private func escapeHTML(_ text: String) -> String {
        text
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
    }
}

@available(macOS 11.3, *)
extension MainWindowController: WKDownloadDelegate {
    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        let panel = NSSavePanel()
        let cleanName = suggestedFilename.trimmingCharacters(in: .whitespacesAndNewlines)
        panel.nameFieldStringValue = cleanName.isEmpty ? "download" : cleanName
        let handler: (NSApplication.ModalResponse) -> Void = { modal in
            guard modal == .OK, let dest = panel.url else {
                completionHandler(nil)
                return
            }
            if FileManager.default.fileExists(atPath: dest.path) {
                do {
                    try FileManager.default.removeItem(at: dest)
                } catch {
                    completionHandler(nil)
                    return
                }
            }
            completionHandler(dest)
        }
        if let win = window, win.isVisible {
            panel.beginSheetModal(for: win, completionHandler: handler)
        } else {
            panel.begin(completionHandler: handler)
        }
    }
}
