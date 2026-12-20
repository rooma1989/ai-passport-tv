import Cocoa
import WebKit

final class PhoneQRWindowController: NSWindowController, NSWindowDelegate {
    private let client: ControlClient

    private let subtitleLabel = NSTextField(wrappingLabelWithString: "请确保手机与电脑连接在同一个 Wi-Fi 下，使用手机相机扫码即可打开遥控器。")
    private let qrWebView: WKWebView
    private let statusLabel = NSTextField(wrappingLabelWithString: "正在生成二维码…")

    private let codeValueLabel = NSTextField(labelWithString: "--------")
    private let copyCodeButton = NSButton(title: "复制", target: nil, action: nil)

    private let friendlyRow = NSStackView()
    private let friendlyField = NSTextField(labelWithString: "")
    private let copyFriendlyButton = NSButton(title: "复制", target: nil, action: nil)

    private let urlRow = NSStackView()
    private let urlField = NSTextField(labelWithString: "")
    private let copyURLButton = NSButton(title: "复制", target: nil, action: nil)

    private let countdownLabel = NSTextField(labelWithString: "")
    private let refreshButton = NSButton(title: "刷新二维码", target: nil, action: nil)

    private var currentInfo: PhoneQRInfo?
    private var expiresAt: Date?
    private var countdownTimer: Timer?
    private var copyFeedbackTimer: Timer?

    init(client: ControlClient) {
        self.client = client

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        self.qrWebView = WKWebView(frame: NSRect(x: 0, y: 0, width: 256, height: 256), configuration: config)
        self.qrWebView.setValue(false, forKey: "drawsBackground")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 460, height: 590),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        window.title = "手机遥控二维码"
        window.isReleasedWhenClosed = false
        window.center()

        super.init(window: window)
        window.delegate = self
        setupUI()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    deinit {
        countdownTimer?.invalidate()
        copyFeedbackTimer?.invalidate()
    }

    func showAndRefresh() {
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        reloadQR()
    }

    func windowWillClose(_ notification: Notification) {
        countdownTimer?.invalidate()
        countdownTimer = nil
    }

    private func setupUI() {
        guard let contentView = window?.contentView else { return }

        subtitleLabel.font = .systemFont(ofSize: 13)
        subtitleLabel.textColor = .secondaryLabelColor
        subtitleLabel.alignment = .center
        subtitleLabel.translatesAutoresizingMaskIntoConstraints = false

        qrWebView.translatesAutoresizingMaskIntoConstraints = false
        qrWebView.wantsLayer = true
        qrWebView.layer?.cornerRadius = 12
        qrWebView.layer?.masksToBounds = true

        statusLabel.font = .systemFont(ofSize: 12)
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.alignment = .center
        statusLabel.translatesAutoresizingMaskIntoConstraints = false

        // 8-digit pairing code row
        let codeTitle = NSTextField(labelWithString: "8 位配对码")
        codeTitle.font = .systemFont(ofSize: 12, weight: .medium)
        codeTitle.textColor = .secondaryLabelColor
        codeTitle.setContentHuggingPriority(.required, for: .horizontal)

        codeValueLabel.font = .monospacedDigitSystemFont(ofSize: 22, weight: .bold)
        codeValueLabel.isSelectable = true
        codeValueLabel.alignment = .center

        copyCodeButton.bezelStyle = .rounded
        copyCodeButton.target = self
        copyCodeButton.action = #selector(copyCodeClicked)
        copyCodeButton.setContentHuggingPriority(.required, for: .horizontal)

        let codeRow = NSStackView(views: [codeTitle, codeValueLabel, copyCodeButton])
        codeRow.orientation = .horizontal
        codeRow.alignment = .centerY
        codeRow.spacing = 10

        // Friendly LAN URL row
        let friendlyTitle = NSTextField(labelWithString: "友好地址")
        friendlyTitle.font = .systemFont(ofSize: 12, weight: .medium)
        friendlyTitle.textColor = .secondaryLabelColor
        friendlyTitle.setContentHuggingPriority(.required, for: .horizontal)

        configureURLField(friendlyField)
        copyFriendlyButton.bezelStyle = .rounded
        copyFriendlyButton.target = self
        copyFriendlyButton.action = #selector(copyFriendlyClicked)
        copyFriendlyButton.setContentHuggingPriority(.required, for: .horizontal)

        friendlyRow.setViews([friendlyTitle, friendlyField, copyFriendlyButton], in: .leading)
        friendlyRow.orientation = .horizontal
        friendlyRow.alignment = .centerY
        friendlyRow.spacing = 8
        friendlyRow.isHidden = true

        // IP URL row
        let urlTitle = NSTextField(labelWithString: "局域网地址")
        urlTitle.font = .systemFont(ofSize: 12, weight: .medium)
        urlTitle.textColor = .secondaryLabelColor
        urlTitle.setContentHuggingPriority(.required, for: .horizontal)

        configureURLField(urlField)
        copyURLButton.bezelStyle = .rounded
        copyURLButton.target = self
        copyURLButton.action = #selector(copyURLClicked)
        copyURLButton.setContentHuggingPriority(.required, for: .horizontal)

        urlRow.setViews([urlTitle, urlField, copyURLButton], in: .leading)
        urlRow.orientation = .horizontal
        urlRow.alignment = .centerY
        urlRow.spacing = 8

        // Footer bar
        countdownLabel.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
        countdownLabel.textColor = .secondaryLabelColor

        refreshButton.bezelStyle = .rounded
        refreshButton.target = self
        refreshButton.action = #selector(refreshClicked)
        refreshButton.setContentHuggingPriority(.required, for: .horizontal)

        let footerRow = NSStackView(views: [countdownLabel, NSView(), refreshButton])
        footerRow.orientation = .horizontal
        footerRow.alignment = .centerY

        let infoBox = NSStackView(views: [codeRow, friendlyRow, urlRow])
        infoBox.orientation = .vertical
        infoBox.alignment = .leading
        infoBox.spacing = 10
        infoBox.translatesAutoresizingMaskIntoConstraints = false

        let mainStack = NSStackView(views: [subtitleLabel, qrWebView, statusLabel, infoBox, footerRow])
        mainStack.orientation = .vertical
        mainStack.alignment = .centerX
        mainStack.spacing = 14
        mainStack.translatesAutoresizingMaskIntoConstraints = false

        contentView.addSubview(mainStack)

        NSLayoutConstraint.activate([
            mainStack.topAnchor.constraint(equalTo: contentView.topAnchor, constant: 20),
            mainStack.leadingAnchor.constraint(equalTo: contentView.leadingAnchor, constant: 24),
            mainStack.trailingAnchor.constraint(equalTo: contentView.trailingAnchor, constant: -24),
            mainStack.bottomAnchor.constraint(lessThanOrEqualTo: contentView.bottomAnchor, constant: -20),

            subtitleLabel.widthAnchor.constraint(equalTo: mainStack.widthAnchor),
            qrWebView.widthAnchor.constraint(equalToConstant: 256),
            qrWebView.heightAnchor.constraint(equalToConstant: 256),
            statusLabel.widthAnchor.constraint(equalTo: mainStack.widthAnchor),
            infoBox.widthAnchor.constraint(equalTo: mainStack.widthAnchor),
            codeRow.widthAnchor.constraint(equalTo: infoBox.widthAnchor),
            friendlyRow.widthAnchor.constraint(equalTo: infoBox.widthAnchor),
            urlRow.widthAnchor.constraint(equalTo: infoBox.widthAnchor),
            footerRow.widthAnchor.constraint(equalTo: mainStack.widthAnchor)
        ])

        renderPlaceholderQR(message: "正在加载…")
    }

    private func configureURLField(_ field: NSTextField) {
        field.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        field.isSelectable = true
        field.lineBreakMode = .byTruncatingMiddle
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    }

    @objc private func refreshClicked() {
        reloadQR()
    }

    @objc private func copyCodeClicked() {
        guard let code = currentInfo?.code, !code.isEmpty else { return }
        copyToPasteboard(code, feedback: "已复制配对码")
    }

    @objc private func copyFriendlyClicked() {
        guard let url = currentInfo?.friendlyURL, !url.isEmpty else { return }
        copyToPasteboard(url, feedback: "已复制友好地址")
    }

    @objc private func copyURLClicked() {
        guard let info = currentInfo else { return }
        copyToPasteboard(info.url, feedback: "已复制局域网地址")
    }

    private func copyToPasteboard(_ text: String, feedback: String) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
        statusLabel.textColor = .systemGreen
        statusLabel.stringValue = feedback
        copyFeedbackTimer?.invalidate()
        copyFeedbackTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: false) { [weak self] _ in
            self?.statusLabel.textColor = .secondaryLabelColor
            self?.statusLabel.stringValue = "二维码有效期内仅可使用一次"
        }
    }

    private func reloadQR() {
        refreshButton.isEnabled = false
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.stringValue = "正在向电视服务请求二维码…"
        countdownTimer?.invalidate()
        countdownLabel.stringValue = ""

        Task { [weak self] in
            guard let self = self else { return }
            do {
                let info = try await self.client.fetchPhoneQR()
                await MainActor.run {
                    self.applyQRInfo(info)
                }
            } catch {
                await MainActor.run {
                    self.applyError(error.localizedDescription)
                }
            }
        }
    }

    @MainActor
    private func applyQRInfo(_ info: PhoneQRInfo) {
        currentInfo = info
        refreshButton.isEnabled = true

        codeValueLabel.stringValue = formatPairingCode(info.code)
        copyCodeButton.isEnabled = !info.code.isEmpty

        if let friendly = info.friendlyURL, !friendly.isEmpty {
            friendlyField.stringValue = friendly
            friendlyRow.isHidden = false
            copyFriendlyButton.isEnabled = true
        } else {
            friendlyRow.isHidden = true
        }

        urlField.stringValue = info.url
        copyURLButton.isEnabled = !info.url.isEmpty

        statusLabel.textColor = .secondaryLabelColor
        statusLabel.stringValue = "二维码有效期内仅可使用一次"

        renderQRSVG(info.svg)
        startCountdown(seconds: max(1, info.expiresIn))
    }

    @MainActor
    private func applyError(_ message: String) {
        refreshButton.isEnabled = true
        currentInfo = nil
        codeValueLabel.stringValue = "--------"
        copyCodeButton.isEnabled = false
        friendlyRow.isHidden = true
        urlField.stringValue = ""
        copyURLButton.isEnabled = false
        countdownLabel.stringValue = ""
        statusLabel.textColor = .systemOrange
        statusLabel.stringValue = message
        renderPlaceholderQR(message: message)
    }

    private func formatPairingCode(_ code: String) -> String {
        let trimmed = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count == 8 else { return trimmed.isEmpty ? "--------" : trimmed }
        let idx = trimmed.index(trimmed.startIndex, offsetBy: 4)
        return "\(trimmed[..<idx]) \(trimmed[idx...])"
    }

    private func startCountdown(seconds: Int) {
        expiresAt = Date().addingTimeInterval(TimeInterval(seconds))
        updateCountdownLabel()
        countdownTimer?.invalidate()
        countdownTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.updateCountdownLabel()
        }
    }

    private func updateCountdownLabel() {
        guard let expiresAt = expiresAt else { return }
        let remaining = Int(ceil(expiresAt.timeIntervalSinceNow))
        if remaining <= 0 {
            countdownLabel.stringValue = "二维码已过期，请点击刷新"
            countdownLabel.textColor = .systemOrange
            countdownTimer?.invalidate()
            countdownTimer = nil
        } else {
            let mins = remaining / 60
            let secs = remaining % 60
            countdownLabel.stringValue = String(format: "有效时间剩余 %d:%02d", mins, secs)
            countdownLabel.textColor = .secondaryLabelColor
        }
    }

    private func renderQRSVG(_ svg: String) {
        let content = svg.trimmingCharacters(in: .whitespacesAndNewlines)
        let html = """
        <!doctype html>
        <html>
        <head>
        <meta charset="utf-8">
        <style>
          html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            background: #1c1915;
            display: flex;
            align-items: center;
            justify-content: center;
            overflow: hidden;
          }
          .paper {
            background: #efe5d0;
            padding: 14px;
            border-radius: 10px;
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
          }
          .paper svg {
            width: 210px;
            height: 210px;
            display: block;
          }
        </style>
        </head>
        <body>
          <div class="paper">\(content)</div>
        </body>
        </html>
        """
        qrWebView.loadHTMLString(html, baseURL: nil)
    }

    private func renderPlaceholderQR(message: String) {
        let escaped = message
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let html = """
        <!doctype html>
        <html>
        <head>
        <meta charset="utf-8">
        <style>
          html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            background: #1c1915;
            color: #e6dcc8;
            font: 13px/1.6 -apple-system, "PingFang SC", sans-serif;
            display: flex;
            align-items: center;
            justify-content: center;
            text-align: center;
          }
          .msg { padding: 20px; opacity: 0.85; }
        </style>
        </head>
        <body><div class="msg">\(escaped)</div></body>
        </html>
        """
        qrWebView.loadHTMLString(html, baseURL: nil)
    }
}
