import Cocoa
import MediaPlayer
import Carbon
import UserNotifications
import CoreSpotlight

final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    private enum LaunchMode: String {
        case native = "native"
        case browserApp = "browser_app"
    }

    private static let launchModeDefaultsKey = "rootv.launchMode"
    private static let globalHotKeysEnabledDefaultsKey = "globalHotKeysEnabled"
    private static let hotKeySignature: OSType = 0x5254_564B // 'RTVK'
    private static let hotKeyPlayPauseID: UInt32 = 1
    private static let hotKeyBossKeyID: UInt32 = 2
    private static let hotKeyCmdKID: UInt32 = 3

    private let client: ControlClient
    private let coreManager: CoreManager
    private let mainWindowController: MainWindowController
    private var phoneQRController: PhoneQRWindowController?

    private var statusItem: NSStatusItem?
    private let nowPlayingTitleItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let nowPlayingToggleItem = NSMenuItem(title: "暂停", action: #selector(togglePlayPause(_:)), keyEquivalent: "")
    private let nowPlayingNextItem = NSMenuItem(title: "下一集", action: #selector(playNextEpisode(_:)), keyEquivalent: "")
    private let nowPlayingFocusItem = NSMenuItem(title: "前置播放窗口", action: #selector(focusPlayerWindow(_:)), keyEquivalent: "")
    private let nowPlayingSeparator = NSMenuItem.separator()
    private let idleToggleHintItem = NSMenuItem(title: "播放 / 暂停", action: #selector(togglePlayPause(_:)), keyEquivalent: "")
    private let bossKeyItem = NSMenuItem(title: "隐藏 / 显示小鼠电视", action: #selector(toggleBossKey(_:)), keyEquivalent: "")
    private let statusHeaderItem = NSMenuItem(title: "小鼠电视 · 正在启动…", action: nil, keyEquivalent: "")
    private let statusProblemItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let menuModeNativeItem = NSMenuItem(title: "原生软件窗口", action: #selector(selectNativeLaunchMode(_:)), keyEquivalent: "")
    private let menuModeBrowserItem = NSMenuItem(title: "浏览器软件模式（独立窗口）", action: #selector(selectBrowserLaunchMode(_:)), keyEquivalent: "")
    private let trayModeNativeItem = NSMenuItem(title: "原生软件窗口", action: #selector(selectNativeLaunchMode(_:)), keyEquivalent: "")
    private let trayModeBrowserItem = NSMenuItem(title: "浏览器软件模式（独立窗口）", action: #selector(selectBrowserLaunchMode(_:)), keyEquivalent: "")
    private let menuGlobalHotKeysItem = NSMenuItem(title: "启用全局快捷键 (⌃⌥⌘K/P/H)", action: #selector(toggleGlobalHotKeys(_:)), keyEquivalent: "")
    private let trayGlobalHotKeysItem = NSMenuItem(title: "启用全局快捷键 (⌃⌥⌘K/P/H)", action: #selector(toggleGlobalHotKeys(_:)), keyEquivalent: "")
    private var globalHotKeysEnabled: Bool = false
    private var statusMenu: NSMenu?
    private var statusToolTip: String = "小鼠电视 · 正在启动…"
    private var nowPlayingToolTip: String?

    private var remoteCommandTargets: [(MPRemoteCommand, Any)] = []
    private var hotKeyHandlerRef: EventHandlerRef?
    private var playPauseHotKeyRef: EventHotKeyRef?
    private var bossKeyHotKeyRef: EventHotKeyRef?
    private var cmdKHotKeyRef: EventHotKeyRef?
    private var wakeObserver: NSObjectProtocol?
    private var sleepObserver: NSObjectProtocol?
    private var screenLockObserver: NSObjectProtocol?

    private var savedLaunchMode: LaunchMode
    private var sessionLaunchModeOverride: LaunchMode?
    private var effectiveLaunchMode: LaunchMode {
        sessionLaunchModeOverride ?? savedLaunchMode
    }
    private var didAutoOpenBrowserOnLaunch = false
    private var isOpeningBrowserApp = false

    private var pollTimer: Timer?
    private var lastStatus: CoreStatus?
    private var isQuitting = false
    private var didReplyTerminate = false
    private var isFetchingConsoleLink = false
    private var lastCoreExitCode: Int32?

    override init() {
        let args = CommandLine.arguments
        let env = ProcessInfo.processInfo.environment
        let devMode = args.contains("--dev") || !(env["ROOTV_DEV_CORE"] ?? "").isEmpty
        let resolved = CoreManager.resolveDataDir(arguments: args, environment: env)

        let rawSaved = UserDefaults.standard.string(forKey: Self.launchModeDefaultsKey) ?? ""
        self.savedLaunchMode = LaunchMode(rawValue: rawSaved) ?? .native
        self.globalHotKeysEnabled = UserDefaults.standard.bool(forKey: Self.globalHotKeysEnabledDefaultsKey)
        if args.contains("--browser") || args.contains("--browser-app") {
            self.sessionLaunchModeOverride = .browserApp
        } else if args.contains("--native") {
            self.sessionLaunchModeOverride = .native
        }

        self.client = ControlClient(dataDir: resolved.url, explicitDataDir: resolved.explicit)
        self.coreManager = CoreManager(client: self.client, devMode: devMode)
        self.mainWindowController = MainWindowController()
        super.init()

        self.mainWindowController.onOpenPhoneQR = { [weak self] in
            self?.openPhoneQR(nil)
        }
        self.mainWindowController.onRequestReloadOrReconnect = { [weak self] in
            self?.attemptLoadConsoleLink()
        }
        self.mainWindowController.onOpenBrowserApp = { [weak self] asApp in
            self?.openInBrowser(asAppWindow: asApp, userInitiated: true)
        }
        self.mainWindowController.onSetLaunchMode = { [weak self] raw in
            guard let self = self, let mode = LaunchMode(rawValue: raw) else { return }
            self.applyLaunchMode(mode, openNow: true)
        }
        self.mainWindowController.onNowPlayingChanged = { [weak self] info in
            self?.updateNowPlaying(info)
        }
        self.mainWindowController.onNotify = { [weak self] id, title, body, route in
            self?.postLocalNotification(id: id, title: title, body: body, route: route)
        }
        self.mainWindowController.onPomodoroTick = { [weak self] running, label in
            self?.updatePomodoroStatusTitle(running: running, label: label)
        }
        self.mainWindowController.syncLaunchMode(self.savedLaunchMode.rawValue)
        self.coreManager.onUnexpectedExit = { [weak self] code in
            guard let self = self, !self.isQuitting else { return }
            self.lastCoreExitCode = code
            self.updateStatusUI(status: nil)
            // Code 3 means another core already holds core.lock; otherwise retry after 2s.
            if code != 3 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { [weak self] in
                    guard let self = self, !self.isQuitting else { return }
                    Task {
                        await self.coreManager.ensureStarted()
                    }
                }
            }
        }
    }

    private var supportsUserNotifications: Bool {
        if let bid = Bundle.main.bundleIdentifier, !bid.isEmpty { return true }
        return false
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if supportsUserNotifications {
            UNUserNotificationCenter.current().delegate = self
        }
        buildMainMenu()
        buildStatusItem()
        syncLaunchModeMenus()
        syncGlobalHotKeysMenu()
        setupRemoteCommands()
        if globalHotKeysEnabled {
            registerGlobalHotKeys()
        }
        setupWakeObserver()
        setupPowerAndLockObservers()
        if effectiveLaunchMode == .native {
            mainWindowController.showAndFocus()
        }

        Task { [weak self] in
            guard let self = self else { return }
            await self.coreManager.ensureStarted()
            await MainActor.run {
                self.startPolling()
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if flag || effectiveLaunchMode == .native {
            mainWindowController.showAndFocus()
        } else {
            openInBrowser(asAppWindow: true, userInitiated: true)
        }
        return true
    }

    @MainActor
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls {
            if url.isFileURL {
                mainWindowController.showAndFocus()
                if !mainWindowController.isConsoleLoaded {
                    attemptLoadConsoleLink()
                }
                mainWindowController.openLocalFile(url)
                continue
            }
            guard url.scheme?.lowercased() == "rootv" else { continue }
            let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
            let rawHost = (components?.host ?? "").lowercased()
            let rawPath = (components?.path ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
            let combined = rawPath.isEmpty ? rawHost : (rawHost.isEmpty ? rawPath : "\(rawHost)/\(rawPath)")

            switch combined {
            case "play-clipboard":
                playClipboardURL(nil)
            case "mini-mode":
                mainWindowController.showAndFocus()
                mainWindowController.toggleMiniFloatingMode()
            case "pomodoro/toggle":
                mainWindowController.showAndFocus()
                if !mainWindowController.isConsoleLoaded {
                    attemptLoadConsoleLink()
                }
                mainWindowController.navigateToRoute("#/action/pomodoro-toggle")
            case "search":
                let q = (components?.queryItems?.first(where: { $0.name == "q" })?.value ?? "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let allowed = CharacterSet.urlQueryAllowed.subtracting(CharacterSet(charactersIn: "&=+#"))
                guard !q.isEmpty, q.count <= 200,
                      let encoded = q.addingPercentEncoding(withAllowedCharacters: allowed) else {
                    continue
                }
                mainWindowController.showAndFocus()
                if !mainWindowController.isConsoleLoaded {
                    attemptLoadConsoleLink()
                }
                mainWindowController.navigateToRoute("#/action/search?q=\(encoded)")
            default:
                guard let route = Self.parseDeepLinkRoute(url) else { continue }
                mainWindowController.showAndFocus()
                if !mainWindowController.isConsoleLoaded {
                    attemptLoadConsoleLink()
                }
                mainWindowController.navigateToRoute(route)
            }
        }
    }

    @MainActor
    func application(
        _ application: NSApplication,
        continue userActivity: NSUserActivity,
        restorationHandler: @escaping ([any NSUserActivityRestoring]) -> Void
    ) -> Bool {
        guard userActivity.activityType == CSSearchableItemActionType else {
            return false
        }
        let rawID = (userActivity.userInfo?[CSSearchableItemActivityIdentifier] as? String) ?? ""
        let route = SpotlightIndexer.routeForIdentifier(rawID)
        mainWindowController.showAndFocus()
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.navigateToRoute(route)
        return true
    }

    private static func parseDeepLinkRoute(_ url: URL) -> String? {
        guard url.scheme?.lowercased() == "rootv" else { return nil }
        let host = url.host ?? ""
        let path = url.path
        let rawCombined = (host + path).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !rawCombined.isEmpty, rawCombined.count <= 128 else { return nil }
        guard !rawCombined.contains("..") else { return nil }
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789/_-")
        guard rawCombined.unicodeScalars.allSatisfy({ allowed.contains($0) }) else { return nil }
        return "#/" + rawCombined
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if isQuitting {
            return .terminateNow
        }
        isQuitting = true
        pollTimer?.invalidate()
        pollTimer = nil
        mainWindowController.restoreNormalFrameBeforeQuit()

        // Safety deadline so Cmd+Q can never hang.
        DispatchQueue.main.asyncAfter(deadline: .now() + 4.0) { [weak self] in
            self?.finishTermination()
        }

        Task { [weak self] in
            if let self = self {
                await self.coreManager.shutdown()
            }
            await MainActor.run {
                self?.finishTermination()
            }
        }
        return .terminateLater
    }

    @MainActor
    private func finishTermination() {
        guard !didReplyTerminate else { return }
        didReplyTerminate = true
        mainWindowController.setPlaybackPreventSleep(false)
        unregisterGlobalHotKeys()
        teardownRemoteCommands()
        if let obs = wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
            wakeObserver = nil
        }
        removePowerAndLockObservers()
        NSApp.reply(toApplicationShouldTerminate: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        removePowerAndLockObservers()
    }

    // MARK: - Polling & Console Loading

    private func startPolling() {
        pollOnce()
        pollTimer?.invalidate()
        pollTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
            self?.pollOnce()
        }
    }

    private func pollOnce() {
        Task { [weak self] in
            guard let self = self, !self.isQuitting else { return }
            do {
                let status = try await self.client.fetchStatus()
                await MainActor.run {
                    self.lastCoreExitCode = nil
                    self.lastStatus = status
                    self.updateStatusUI(status: status)
                    if self.effectiveLaunchMode == .browserApp && !self.didAutoOpenBrowserOnLaunch {
                        self.didAutoOpenBrowserOnLaunch = true
                        self.openInBrowser(asAppWindow: true, userInitiated: false)
                    } else if !self.mainWindowController.isConsoleLoaded &&
                              (self.effectiveLaunchMode == .native ||
                               self.mainWindowController.window?.isVisible == true ||
                               self.mainWindowController.hasPendingWork) {
                        self.attemptLoadConsoleLink()
                    }
                }
            } catch {
                await MainActor.run {
                    self.lastStatus = nil
                    self.updateStatusUI(status: nil)
                }
            }
        }
    }

    private func attemptLoadConsoleLink() {
        guard !isFetchingConsoleLink, !isQuitting else { return }
        isFetchingConsoleLink = true
        Task { [weak self] in
            guard let self = self else { return }
            defer {
                Task { @MainActor in
                    self.isFetchingConsoleLink = false
                }
            }
            do {
                let url = try await self.client.fetchConsoleLink()
                await MainActor.run {
                    if !self.mainWindowController.isConsoleLoaded {
                        self.mainWindowController.loadConsoleURL(url)
                    }
                }
            } catch {
                // Core web front might still be starting (503 not_ready); next poll will retry.
            }
        }
    }

    // MARK: - Menu Bar

    private func buildMainMenu() {
        let mainMenu = NSMenu()

        // 1. App Menu: 小鼠电视
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于小鼠电视", action: #selector(showAbout(_:)), keyEquivalent: "")
        appMenu.addItem(withTitle: "检查更新…", action: #selector(checkForUpdates(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏小鼠电视", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = NSMenuItem(title: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(hideOthers)
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出小鼠电视", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        // 2. File Menu: 文件
        let fileMenuItem = NSMenuItem()
        mainMenu.addItem(fileMenuItem)
        let fileMenu = NSMenu(title: "文件")
        fileMenu.addItem(withTitle: "打开原生窗口", action: #selector(openMainWindow(_:)), keyEquivalent: "n")
        let browserAppItem = NSMenuItem(title: "在浏览器软件模式打开", action: #selector(openBrowserApp(_:)), keyEquivalent: "B")
        browserAppItem.keyEquivalentModifierMask = [.command, .shift]
        fileMenu.addItem(browserAppItem)
        fileMenu.addItem(withTitle: "在默认浏览器标签页打开", action: #selector(openBrowserTab(_:)), keyEquivalent: "")
        fileMenu.addItem(.separator())
        let modeMenuItem = NSMenuItem(title: "默认启动方式", action: nil, keyEquivalent: "")
        let modeSubmenu = NSMenu(title: "默认启动方式")
        modeSubmenu.addItem(menuModeNativeItem)
        modeSubmenu.addItem(menuModeBrowserItem)
        modeMenuItem.submenu = modeSubmenu
        fileMenu.addItem(modeMenuItem)
        fileMenu.addItem(.separator())
        fileMenu.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileMenuItem.submenu = fileMenu

        // 3. Edit Menu: 编辑 (wired to responder chain so Cmd+C/V/X/A/Z work in WKWebView)
        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redoItem = NSMenuItem(title: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        // 4. View Menu: 视图
        let viewMenuItem = NSMenuItem()
        mainMenu.addItem(viewMenuItem)
        let viewMenu = NSMenu(title: "视图")
        viewMenu.addItem(withTitle: "重新加载", action: #selector(reloadPage(_:)), keyEquivalent: "r")
        viewMenu.addItem(.separator())
        viewMenu.addItem(withTitle: "实际大小", action: #selector(actualSize(_:)), keyEquivalent: "0")
        viewMenu.addItem(withTitle: "放大", action: #selector(zoomIn(_:)), keyEquivalent: "=")
        viewMenu.addItem(withTitle: "缩小", action: #selector(zoomOut(_:)), keyEquivalent: "-")
        viewMenu.addItem(.separator())
        let fullScreenItem = NSMenuItem(title: "进入全屏幕", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fullScreenItem.keyEquivalentModifierMask = [.command, .control]
        viewMenu.addItem(fullScreenItem)
        viewMenuItem.submenu = viewMenu

        // 5. Remote Menu: 遥控
        let remoteMenuItem = NSMenuItem()
        mainMenu.addItem(remoteMenuItem)
        let remoteMenu = NSMenu(title: "遥控")
        remoteMenu.addItem(withTitle: "全局命令面板…", action: #selector(openCommandPalette(_:)), keyEquivalent: "k")
        remoteMenu.addItem(.separator())
        remoteMenu.addItem(withTitle: "继续观看", action: #selector(quickContinue(_:)), keyEquivalent: "")
        let playClipboardItem = NSMenuItem(title: "播放剪贴板链接", action: #selector(playClipboardURL(_:)), keyEquivalent: "V")
        playClipboardItem.keyEquivalentModifierMask = [.command, .shift]
        remoteMenu.addItem(playClipboardItem)
        remoteMenu.addItem(withTitle: "切换客厅 TV 模式", action: #selector(quickToggleTvMode(_:)), keyEquivalent: "")
        remoteMenu.addItem(withTitle: "锁定私密保险箱", action: #selector(quickLockVault(_:)), keyEquivalent: "")
        remoteMenu.addItem(withTitle: "小电视伴侣 / 番茄钟", action: #selector(quickOpenCompanion(_:)), keyEquivalent: "")
        let miniModeItem = NSMenuItem(title: "悬浮迷你置顶窗", action: #selector(toggleMiniFloatingWindow(_:)), keyEquivalent: "m")
        miniModeItem.keyEquivalentModifierMask = [.command, .shift]
        remoteMenu.addItem(miniModeItem)
        remoteMenu.addItem(menuGlobalHotKeysItem)
        remoteMenu.addItem(.separator())
        let qrItem = NSMenuItem(title: "手机遥控二维码…", action: #selector(openPhoneQR(_:)), keyEquivalent: "R")
        qrItem.keyEquivalentModifierMask = [.command, .shift]
        remoteMenu.addItem(qrItem)
        remoteMenu.addItem(withTitle: "刷新设备状态", action: #selector(refreshStatus(_:)), keyEquivalent: "")
        remoteMenuItem.submenu = remoteMenu

        // 6. Window Menu: 窗口
        let windowMenuItem = NSMenuItem()
        mainMenu.addItem(windowMenuItem)
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenu.addItem(.separator())
        windowMenu.addItem(withTitle: "前置全部窗口", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: "")
        windowMenuItem.submenu = windowMenu
        NSApp.windowsMenu = windowMenu

        // 7. Help Menu: 帮助
        let helpMenuItem = NSMenuItem()
        mainMenu.addItem(helpMenuItem)
        let helpMenu = NSMenu(title: "帮助")
        helpMenu.addItem(withTitle: "打开日志文件夹", action: #selector(openLogsFolder(_:)), keyEquivalent: "")
        helpMenu.addItem(withTitle: "导出诊断信息…", action: #selector(exportDiagnostics(_:)), keyEquivalent: "")
        helpMenuItem.submenu = helpMenu
        NSApp.helpMenu = helpMenu

        NSApp.mainMenu = mainMenu
    }

    // MARK: - Status Bar Item

    private func buildStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        self.statusItem = item
        if let button = item.button {
            button.image = statusIcon(symbolName: "tv", accessibility: "运行中")
            button.toolTip = "小鼠电视 · 正在启动…"
        }

        let menu = NSMenu()
        nowPlayingTitleItem.isEnabled = false
        nowPlayingTitleItem.isHidden = true
        menu.addItem(nowPlayingTitleItem)

        nowPlayingToggleItem.keyEquivalentModifierMask = []
        nowPlayingToggleItem.isHidden = true
        menu.addItem(nowPlayingToggleItem)

        nowPlayingNextItem.isHidden = true
        menu.addItem(nowPlayingNextItem)

        nowPlayingFocusItem.isHidden = true
        menu.addItem(nowPlayingFocusItem)

        nowPlayingSeparator.isHidden = true
        menu.addItem(nowPlayingSeparator)

        statusHeaderItem.isEnabled = false
        menu.addItem(statusHeaderItem)

        statusProblemItem.isEnabled = false
        statusProblemItem.isHidden = true
        menu.addItem(statusProblemItem)

        menu.addItem(.separator())
        menu.addItem(withTitle: "打开小鼠电视原生窗口", action: #selector(openMainWindow(_:)), keyEquivalent: "")
        let trayQuickItem = NSMenuItem(title: "快捷操作", action: nil, keyEquivalent: "")
        let trayQuickSubmenu = NSMenu(title: "快捷操作")
        trayQuickSubmenu.addItem(withTitle: "全局命令面板…", action: #selector(openCommandPalette(_:)), keyEquivalent: "")
        trayQuickSubmenu.addItem(.separator())
        trayQuickSubmenu.addItem(withTitle: "继续观看", action: #selector(quickContinue(_:)), keyEquivalent: "")
        trayQuickSubmenu.addItem(withTitle: "播放剪贴板链接", action: #selector(playClipboardURL(_:)), keyEquivalent: "")
        trayQuickSubmenu.addItem(withTitle: "切换客厅 TV 模式", action: #selector(quickToggleTvMode(_:)), keyEquivalent: "")
        trayQuickSubmenu.addItem(withTitle: "锁定私密保险箱", action: #selector(quickLockVault(_:)), keyEquivalent: "")
        trayQuickSubmenu.addItem(withTitle: "小电视伴侣 / 番茄钟", action: #selector(quickOpenCompanion(_:)), keyEquivalent: "")
        let trayMiniModeItem = NSMenuItem(title: "悬浮迷你置顶窗", action: #selector(toggleMiniFloatingWindow(_:)), keyEquivalent: "m")
        trayMiniModeItem.keyEquivalentModifierMask = [.command, .shift]
        trayQuickSubmenu.addItem(trayMiniModeItem)
        trayQuickItem.submenu = trayQuickSubmenu
        menu.addItem(trayQuickItem)
        idleToggleHintItem.keyEquivalentModifierMask = []
        menu.addItem(idleToggleHintItem)
        bossKeyItem.keyEquivalentModifierMask = []
        menu.addItem(bossKeyItem)
        menu.addItem(trayGlobalHotKeysItem)
        menu.addItem(withTitle: "在浏览器软件模式打开", action: #selector(openBrowserApp(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "在默认浏览器标签页打开", action: #selector(openBrowserTab(_:)), keyEquivalent: "")
        let trayModeItem = NSMenuItem(title: "默认启动方式", action: nil, keyEquivalent: "")
        let trayModeSubmenu = NSMenu(title: "默认启动方式")
        trayModeSubmenu.addItem(trayModeNativeItem)
        trayModeSubmenu.addItem(trayModeBrowserItem)
        trayModeItem.submenu = trayModeSubmenu
        menu.addItem(trayModeItem)
        menu.addItem(withTitle: "手机遥控二维码…", action: #selector(openPhoneQR(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "设置一台电视（刷固件）…", action: #selector(openFlasher(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "导出诊断信息…", action: #selector(exportDiagnostics(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "重启服务", action: #selector(restartService(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "退出小鼠电视", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")

        self.statusMenu = menu
        item.menu = menu
    }

    private func statusIcon(symbolName: String, accessibility: String) -> NSImage? {
        let image = NSImage(systemSymbolName: symbolName, accessibilityDescription: accessibility)
        image?.isTemplate = true
        return image
    }

    private func updateStatusUI(status: CoreStatus?) {
        guard let status = status else {
            let hasError = lastCoreExitCode != nil && lastCoreExitCode != 3
            let label = hasError ? "问题" : "运行中"
            statusHeaderItem.title = hasError ? "小鼠电视 · 问题（服务已退出）" : "小鼠电视 · 正在连接…"
            statusProblemItem.isHidden = !hasError
            if hasError, let code = lastCoreExitCode {
                statusProblemItem.title = "核心进程退出（代码 \(code)），正在尝试重启"
            }
            statusToolTip = statusHeaderItem.title
            if let button = statusItem?.button {
                button.image = statusIcon(symbolName: hasError ? "exclamationmark.triangle" : "tv", accessibility: label)
            }
            applyStatusToolTip()
            return
        }

        let problems = status.problems
        let hasProblem = status.state == "error" || !problems.isEmpty

        let statusText: String
        let symbolName: String
        let headerText: String

        if hasProblem {
            statusText = "问题"
            symbolName = "exclamationmark.triangle"
            headerText = "小鼠电视 · 问题"
        } else if status.watchingCount > 0 {
            statusText = "正在推流"
            symbolName = "tv.fill"
            headerText = "小鼠电视 · 正在推流（\(status.watchingCount) 台）"
        } else {
            statusText = "运行中"
            symbolName = "tv"
            headerText = "小鼠电视 · 运行中"
        }

        statusHeaderItem.title = headerText
        if let firstProblem = problems.first {
            statusProblemItem.title = firstProblem.message
            statusProblemItem.isHidden = false
        } else {
            statusProblemItem.isHidden = true
        }

        statusToolTip = headerText + (problems.first.map { "\n\($0.message)" } ?? "")
        if let button = statusItem?.button {
            button.image = statusIcon(symbolName: symbolName, accessibility: statusText)
        }
        applyStatusToolTip()
    }

    private func applyStatusToolTip() {
        statusItem?.button?.toolTip = nowPlayingToolTip ?? statusToolTip
    }

    private func updatePomodoroStatusTitle(running: Bool, label: String) {
        guard let button = statusItem?.button else { return }
        if running {
            let trimmed = label.trimmingCharacters(in: .whitespacesAndNewlines)
            let compact = trimmed.count > 24 ? String(trimmed.prefix(24)) : trimmed
            button.title = compact.isEmpty ? "" : " \(compact)"
        } else {
            button.title = ""
        }
        applyStatusToolTip()
    }

    // MARK: - Native Notifications

    func postLocalNotification(id: String, title: String, body: String, route: String) {
        guard supportsUserNotifications else { return }
        let notifID = id.isEmpty ? UUID().uuidString : id
        let notifTitle = title
        let notifBody = body
        let notifRoute = route
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            switch settings.authorizationStatus {
            case .authorized, .provisional:
                Self.enqueueLocalNotification(
                    center: center,
                    id: notifID,
                    title: notifTitle,
                    body: notifBody,
                    route: notifRoute
                )
            case .notDetermined:
                center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
                    guard granted else { return }
                    Self.enqueueLocalNotification(
                        center: center,
                        id: notifID,
                        title: notifTitle,
                        body: notifBody,
                        route: notifRoute
                    )
                }
            default:
                break
            }
        }
    }

    private static func enqueueLocalNotification(
        center: UNUserNotificationCenter,
        id: String,
        title: String,
        body: String,
        route: String
    ) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        content.userInfo = ["route": route]
        let request = UNNotificationRequest(identifier: id, content: content, trigger: nil)
        center.add(request, withCompletionHandler: nil)
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound])
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let route = response.notification.request.content.userInfo["route"] as? String
        if Thread.isMainThread {
            openMainWindow(nil)
            if let route = route, !route.isEmpty {
                mainWindowController.navigateToRoute(route)
            }
            completionHandler()
        } else {
            DispatchQueue.main.async { [weak self] in
                self?.openMainWindow(nil)
                if let route = route, !route.isEmpty {
                    self?.mainWindowController.navigateToRoute(route)
                }
                completionHandler()
            }
        }
    }

    // MARK: - Media Keys, Now Playing, Hotkeys & Wake

    private func dispatchMediaCommand(_ action: String, payload: [String: Any] = [:]) {
        if Thread.isMainThread {
            mainWindowController.handleNativeMediaCommand(action: action, payload: payload)
        } else {
            DispatchQueue.main.async { [weak self] in
                self?.mainWindowController.handleNativeMediaCommand(action: action, payload: payload)
            }
        }
    }

    private func setupRemoteCommands() {
        let center = MPRemoteCommandCenter.shared()

        let playTarget = center.playCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            self.dispatchMediaCommand("resume")
            return .success
        }
        center.playCommand.isEnabled = true

        let pauseTarget = center.pauseCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            self.dispatchMediaCommand("pause")
            return .success
        }
        center.pauseCommand.isEnabled = true

        let toggleTarget = center.togglePlayPauseCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            self.dispatchMediaCommand("toggle")
            return .success
        }
        center.togglePlayPauseCommand.isEnabled = true

        let nextTarget = center.nextTrackCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            self.dispatchMediaCommand("next")
            return .success
        }
        center.nextTrackCommand.isEnabled = true

        let prevTarget = center.previousTrackCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            self.dispatchMediaCommand("prev")
            return .success
        }
        center.previousTrackCommand.isEnabled = true

        let seekTarget = center.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let self = self,
                  let posEvent = event as? MPChangePlaybackPositionCommandEvent else {
                return .commandFailed
            }
            self.dispatchMediaCommand("seek", payload: ["position": max(0.0, posEvent.positionTime)])
            return .success
        }
        center.changePlaybackPositionCommand.isEnabled = true

        remoteCommandTargets = [
            (center.playCommand, playTarget),
            (center.pauseCommand, pauseTarget),
            (center.togglePlayPauseCommand, toggleTarget),
            (center.nextTrackCommand, nextTarget),
            (center.previousTrackCommand, prevTarget),
            (center.changePlaybackPositionCommand, seekTarget),
        ]
    }

    private func teardownRemoteCommands() {
        for (cmd, token) in remoteCommandTargets {
            cmd.removeTarget(token)
        }
        remoteCommandTargets.removeAll()
        let infoCenter = MPNowPlayingInfoCenter.default()
        infoCenter.nowPlayingInfo = nil
        infoCenter.playbackState = .stopped
    }

    private func updateNowPlaying(_ info: MainWindowController.NowPlayingInfo) {
        let infoCenter = MPNowPlayingInfoCenter.default()
        let cmdCenter = MPRemoteCommandCenter.shared()

        if !info.active {
            infoCenter.nowPlayingInfo = nil
            infoCenter.playbackState = .stopped
            cmdCenter.nextTrackCommand.isEnabled = false
            cmdCenter.previousTrackCommand.isEnabled = false

            nowPlayingTitleItem.isHidden = true
            nowPlayingToggleItem.isHidden = true
            nowPlayingNextItem.isHidden = true
            nowPlayingFocusItem.isHidden = true
            nowPlayingSeparator.isHidden = true
            idleToggleHintItem.isHidden = false
            nowPlayingToolTip = nil
            applyStatusToolTip()
            return
        }

        let displayTitle = info.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedTitle = displayTitle.isEmpty ? "小鼠电视" : displayTitle
        let playbackRate = info.paused ? 0.0 : (info.rate > 0 ? info.rate : 1.0)
        var dict: [String: Any] = [
            MPMediaItemPropertyTitle: resolvedTitle,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: max(0.0, info.position),
            MPNowPlayingInfoPropertyPlaybackRate: playbackRate,
            MPNowPlayingInfoPropertyDefaultPlaybackRate: info.rate > 0 ? info.rate : 1.0,
        ]
        if !info.artist.isEmpty {
            dict[MPMediaItemPropertyArtist] = info.artist
        }
        if info.duration > 0 {
            dict[MPMediaItemPropertyPlaybackDuration] = info.duration
        }
        infoCenter.nowPlayingInfo = dict
        infoCenter.playbackState = info.paused ? .paused : .playing
        cmdCenter.nextTrackCommand.isEnabled = !info.isCN
        cmdCenter.previousTrackCommand.isEnabled = !info.isCN

        let truncated: String
        if resolvedTitle.count > 26 {
            truncated = String(resolvedTitle.prefix(25)) + "…"
        } else {
            truncated = resolvedTitle
        }
        nowPlayingTitleItem.title = "正在播放：\(truncated)"
        nowPlayingTitleItem.isHidden = false
        nowPlayingToggleItem.title = info.paused ? "继续播放" : "暂停"
        nowPlayingToggleItem.isHidden = false
        nowPlayingNextItem.isHidden = info.isCN
        nowPlayingFocusItem.isHidden = false
        nowPlayingSeparator.isHidden = false
        idleToggleHintItem.isHidden = true
        if !displayTitle.isEmpty {
            let tipTitle = displayTitle.count > 60 ? String(displayTitle.prefix(59)) + "…" : displayTitle
            nowPlayingToolTip = "小鼠电视 · 正在播放：\(tipTitle)"
        } else {
            nowPlayingToolTip = nil
        }
        applyStatusToolTip()
    }

    private func registerGlobalHotKeys() {
        unregisterGlobalHotKeys()
        var eventSpec = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let userData = Unmanaged.passUnretained(self).toOpaque()
        let handler: EventHandlerUPP = { _, event, userData -> OSStatus in
            guard let event = event, let userData = userData else {
                return OSStatus(eventNotHandledErr)
            }
            var hotKeyID = EventHotKeyID()
            let status = GetEventParameter(
                event,
                EventParamName(kEventParamDirectObject),
                EventParamType(typeEventHotKeyID),
                nil,
                MemoryLayout<EventHotKeyID>.size,
                nil,
                &hotKeyID
            )
            guard status == noErr, hotKeyID.signature == AppDelegate.hotKeySignature else {
                return OSStatus(eventNotHandledErr)
            }
            let delegate = Unmanaged<AppDelegate>.fromOpaque(userData).takeUnretainedValue()
            let id = hotKeyID.id
            DispatchQueue.main.async { [weak delegate] in
                delegate?.handleGlobalHotKey(id: id)
            }
            return noErr
        }

        let installStatus = InstallEventHandler(
            GetApplicationEventTarget(),
            handler,
            1,
            &eventSpec,
            userData,
            &hotKeyHandlerRef
        )
        guard installStatus == noErr else { return }

        let modifiers = UInt32(controlKey | optionKey | cmdKey)
        let ppID = EventHotKeyID(signature: Self.hotKeySignature, id: Self.hotKeyPlayPauseID)
        RegisterEventHotKey(35, modifiers, ppID, GetApplicationEventTarget(), 0, &playPauseHotKeyRef)

        let bossID = EventHotKeyID(signature: Self.hotKeySignature, id: Self.hotKeyBossKeyID)
        RegisterEventHotKey(4, modifiers, bossID, GetApplicationEventTarget(), 0, &bossKeyHotKeyRef)

        let cmdKID = EventHotKeyID(signature: Self.hotKeySignature, id: Self.hotKeyCmdKID)
        RegisterEventHotKey(40, modifiers, cmdKID, GetApplicationEventTarget(), 0, &cmdKHotKeyRef)
    }

    private func syncGlobalHotKeysMenu() {
        let state: NSControl.StateValue = globalHotKeysEnabled ? .on : .off
        menuGlobalHotKeysItem.state = state
        trayGlobalHotKeysItem.state = state
        if globalHotKeysEnabled {
            let modifiers: NSEvent.ModifierFlags = [.control, .option, .command]
            nowPlayingToggleItem.keyEquivalent = "p"
            nowPlayingToggleItem.keyEquivalentModifierMask = modifiers
            idleToggleHintItem.keyEquivalent = "p"
            idleToggleHintItem.keyEquivalentModifierMask = modifiers
            bossKeyItem.keyEquivalent = "h"
            bossKeyItem.keyEquivalentModifierMask = modifiers
        } else {
            nowPlayingToggleItem.keyEquivalent = ""
            nowPlayingToggleItem.keyEquivalentModifierMask = []
            idleToggleHintItem.keyEquivalent = ""
            idleToggleHintItem.keyEquivalentModifierMask = []
            bossKeyItem.keyEquivalent = ""
            bossKeyItem.keyEquivalentModifierMask = []
        }
    }

    @objc private func toggleGlobalHotKeys(_ sender: Any?) {
        globalHotKeysEnabled.toggle()
        UserDefaults.standard.set(globalHotKeysEnabled, forKey: Self.globalHotKeysEnabledDefaultsKey)
        if globalHotKeysEnabled {
            registerGlobalHotKeys()
        } else {
            unregisterGlobalHotKeys()
        }
        syncGlobalHotKeysMenu()
    }

    private func unregisterGlobalHotKeys() {
        if let ref = playPauseHotKeyRef {
            UnregisterEventHotKey(ref)
            playPauseHotKeyRef = nil
        }
        if let ref = bossKeyHotKeyRef {
            UnregisterEventHotKey(ref)
            bossKeyHotKeyRef = nil
        }
        if let ref = cmdKHotKeyRef {
            UnregisterEventHotKey(ref)
            cmdKHotKeyRef = nil
        }
        if let handler = hotKeyHandlerRef {
            RemoveEventHandler(handler)
            hotKeyHandlerRef = nil
        }
    }

    private func handleGlobalHotKey(id: UInt32) {
        switch id {
        case Self.hotKeyPlayPauseID:
            togglePlayPause(nil)
        case Self.hotKeyBossKeyID:
            toggleBossKey(nil)
        case Self.hotKeyCmdKID:
            NSApp.activate(ignoringOtherApps: true)
            mainWindowController.showAndFocus()
            if !mainWindowController.isConsoleLoaded {
                attemptLoadConsoleLink()
            }
            mainWindowController.openCommandPalette()
        default:
            break
        }
    }

    private func setupWakeObserver() {
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            guard let self = self, !self.isQuitting else { return }
            self.pollOnce()
            self.mainWindowController.notifySystemWake()
        }
    }

    private func setupPowerAndLockObservers() {
        sleepObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.willSleepNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            guard let self = self, !self.isQuitting else { return }
            self.mainWindowController.notifySystemLock()
        }
        screenLockObserver = DistributedNotificationCenter.default().addObserver(
            forName: NSNotification.Name("com.apple.screenIsLocked"),
            object: nil,
            queue: .main
        ) { [weak self] _ in
            guard let self = self, !self.isQuitting else { return }
            self.mainWindowController.notifySystemLock()
        }
    }

    private func removePowerAndLockObservers() {
        if let obs = sleepObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
            sleepObserver = nil
        }
        if let obs = screenLockObserver {
            DistributedNotificationCenter.default().removeObserver(obs)
            screenLockObserver = nil
        }
    }

    @objc private func togglePlayPause(_ sender: Any?) {
        mainWindowController.handleNativeMediaCommand(action: "toggle", payload: [:])
    }

    @objc private func playNextEpisode(_ sender: Any?) {
        mainWindowController.handleNativeMediaCommand(action: "next", payload: [:])
    }

    @objc private func focusPlayerWindow(_ sender: Any?) {
        mainWindowController.focusActivePlayerWindow()
    }

    @objc private func toggleBossKey(_ sender: Any?) {
        let hasVisibleAppWindow = !NSApp.isHidden && NSApp.windows.contains { win in
            (win.isVisible || win.isMiniaturized) && win.styleMask.contains(.titled)
        }
        if NSApp.isActive || hasVisibleAppWindow {
            mainWindowController.notifyBossKeyHide()
            NSApp.hide(nil)
        } else {
            mainWindowController.showAndFocus()
        }
    }

    // MARK: - Actions

    @objc private func showAbout(_ sender: Any?) {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.5.13"
        let options: [NSApplication.AboutPanelOptionKey: Any] = [
            .applicationName: "小鼠电视 RooTV",
            .applicationVersion: version
        ]
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(options: options)
    }

    @objc private func checkForUpdates(_ sender: Any?) {
        Task { [weak self] in
            guard let self = self else { return }
            do {
                try await self.client.checkUpdate()
                await MainActor.run {
                    self.showAlert(title: "检查更新", message: "已向电视服务发送检查更新请求。", style: .informational)
                }
            } catch {
                await MainActor.run {
                    self.showAlert(title: "检查更新", message: error.localizedDescription, style: .informational)
                }
            }
        }
    }

    @objc private func openMainWindow(_ sender: Any?) {
        mainWindowController.showAndFocus()
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
    }

    @objc private func openBrowserApp(_ sender: Any?) {
        openInBrowser(asAppWindow: true, userInitiated: true)
    }

    @objc private func openBrowserTab(_ sender: Any?) {
        openInBrowser(asAppWindow: false, userInitiated: true)
    }

    @objc private func selectNativeLaunchMode(_ sender: Any?) {
        applyLaunchMode(.native, openNow: true)
    }

    @objc private func selectBrowserLaunchMode(_ sender: Any?) {
        applyLaunchMode(.browserApp, openNow: true)
    }

    private func applyLaunchMode(_ mode: LaunchMode, openNow: Bool) {
        savedLaunchMode = mode
        sessionLaunchModeOverride = nil
        UserDefaults.standard.set(mode.rawValue, forKey: Self.launchModeDefaultsKey)
        syncLaunchModeMenus()
        mainWindowController.syncLaunchMode(mode.rawValue)
        guard openNow else { return }
        if mode == .browserApp {
            openInBrowser(asAppWindow: true, userInitiated: true)
        } else {
            openMainWindow(nil)
        }
    }

    private func syncLaunchModeMenus() {
        let isNative = savedLaunchMode == .native
        menuModeNativeItem.state = isNative ? .on : .off
        menuModeBrowserItem.state = isNative ? .off : .on
        trayModeNativeItem.state = isNative ? .on : .off
        trayModeBrowserItem.state = isNative ? .off : .on
    }

    private func openInBrowser(asAppWindow: Bool, userInitiated: Bool) {
        guard !isOpeningBrowserApp, !isQuitting else { return }
        isOpeningBrowserApp = true
        Task { [weak self] in
            guard let self = self else { return }
            defer {
                Task { @MainActor in
                    self.isOpeningBrowserApp = false
                }
            }
            var linkURL: URL?
            var lastError: Error?
            for attempt in 0..<2 {
                do {
                    linkURL = try await self.client.fetchConsoleLink()
                    break
                } catch {
                    lastError = error
                    if attempt == 0 {
                        try? await Task.sleep(nanoseconds: 1_000_000_000)
                    }
                }
            }
            if let url = linkURL {
                await MainActor.run {
                    _ = MainWindowController.openInBrowser(url, asAppWindow: asAppWindow)
                }
            } else if userInitiated {
                let message = lastError?.localizedDescription ?? "电视服务尚未就绪，请稍后再试。"
                await MainActor.run {
                    self.showAlert(
                        title: "无法打开浏览器模式",
                        message: message,
                        style: .warning
                    )
                }
            }
        }
    }

    @objc private func reloadPage(_ sender: Any?) {
        mainWindowController.reloadContent()
    }

    @objc private func actualSize(_ sender: Any?) {
        mainWindowController.resetZoom()
    }

    @objc private func zoomIn(_ sender: Any?) {
        mainWindowController.zoomIn()
    }

    @objc private func zoomOut(_ sender: Any?) {
        mainWindowController.zoomOut()
    }

    @objc private func openCommandPalette(_ sender: Any?) {
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.openCommandPalette()
    }

    @objc private func quickContinue(_ sender: Any?) {
        mainWindowController.showAndFocus()
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.navigateToRoute("#/action/continue")
    }

    private static func extractMediaURL(from raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 4000 else { return nil }
        if let regex = try? NSRegularExpression(pattern: #"https?://[^\s<>"]+"#, options: [.caseInsensitive]),
           let match = regex.firstMatch(in: trimmed, range: NSRange(trimmed.startIndex..., in: trimmed)),
           let range = Range(match.range, in: trimmed) {
            var urlStr = String(trimmed[range])
            while let last = urlStr.last, ".,;!?)'\"]】），。；！？".contains(last) {
                urlStr.removeLast()
            }
            if !urlStr.isEmpty,
               urlStr.count <= 2000,
               !urlStr.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) {
                return urlStr
            }
        }
        if let bvRegex = try? NSRegularExpression(pattern: #"(?<![0-9A-Za-z])(BV[0-9A-Za-z]{10})(?![0-9A-Za-z])"#),
           let match = bvRegex.firstMatch(in: trimmed, range: NSRange(trimmed.startIndex..., in: trimmed)),
           let range = Range(match.range(at: 1), in: trimmed) {
            let bv = String(trimmed[range])
            return "https://www.bilibili.com/video/\(bv)"
        }
        return nil
    }

    @MainActor
    @objc private func playClipboardURL(_ sender: Any?) {
        let raw = NSPasteboard.general.string(forType: .string) ?? ""
        guard let extracted = Self.extractMediaURL(from: raw) else {
            showAlert(
                title: "播放剪贴板链接",
                message: "剪贴板中没有有效的视频链接（支持 http://、https:// 链接或 B 站 BV 号）。",
                style: .informational
            )
            return
        }
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.openExternalMediaURL(extracted)
    }

    @objc private func quickToggleTvMode(_ sender: Any?) {
        mainWindowController.showAndFocus()
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.navigateToRoute("#/action/tv-mode")
    }

    @objc private func quickLockVault(_ sender: Any?) {
        guard mainWindowController.isConsoleLoaded else { return }
        mainWindowController.navigateToRoute("#/action/vault-lock")
    }

    @objc private func quickOpenCompanion(_ sender: Any?) {
        mainWindowController.showAndFocus()
        if !mainWindowController.isConsoleLoaded {
            attemptLoadConsoleLink()
        }
        mainWindowController.navigateToRoute("#/devices")
    }

    @MainActor
    @objc private func toggleMiniFloatingWindow(_ sender: Any?) {
        mainWindowController.toggleMiniFloatingMode()
    }

    @objc private func openPhoneQR(_ sender: Any?) {
        if phoneQRController == nil {
            phoneQRController = PhoneQRWindowController(client: client)
        }
        phoneQRController?.showAndRefresh()
    }

    @objc private func refreshStatus(_ sender: Any?) {
        pollOnce()
    }

    @objc private func openFlasher(_ sender: Any?) {
        let base = lastStatus?.consoleBaseURL ?? URL(string: "http://localhost:8080")!
        let flashURL = base.appendingPathComponent("flash/")
        MainWindowController.openFlasherURL(flashURL)
    }

    @objc private func openLogsFolder(_ sender: Any?) {
        let logsURL: URL
        if let dir = lastStatus?.logsDir, !dir.isEmpty {
            logsURL = URL(fileURLWithPath: dir)
        } else {
            logsURL = client.defaultLogsDir
        }
        try? FileManager.default.createDirectory(at: logsURL, withIntermediateDirectories: true)
        NSWorkspace.shared.open(logsURL)
    }

    @objc private func exportDiagnostics(_ sender: Any?) {
        Task { [weak self] in
            guard let self = self else { return }
            do {
                let result = try await self.client.exportDiagnostics()
                await MainActor.run {
                    let fileURL = URL(fileURLWithPath: result.path)
                    NSWorkspace.shared.activateFileViewerSelecting([fileURL])
                    self.showAlert(
                        title: "诊断信息已导出",
                        message: "已生成诊断压缩包：\(fileURL.lastPathComponent)",
                        style: .informational
                    )
                }
            } catch {
                await MainActor.run {
                    self.showAlert(title: "导出诊断信息失败", message: error.localizedDescription, style: .warning)
                }
            }
        }
    }

    @objc private func restartService(_ sender: Any?) {
        mainWindowController.showSplash(message: "正在重启电视服务…", detail: "请稍候")
        Task { [weak self] in
            guard let self = self else { return }
            do {
                try await self.client.restartCore()
            } catch {
                await self.coreManager.shutdown()
                await self.coreManager.ensureStarted()
            }
            try? await Task.sleep(nanoseconds: 800_000_000)
            await MainActor.run {
                self.pollOnce()
            }
        }
    }

    @MainActor
    private func showAlert(title: String, message: String, style: NSAlert.Style) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = style
        alert.addButton(withTitle: "好")
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }
}
