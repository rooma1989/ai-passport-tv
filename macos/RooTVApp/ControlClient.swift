import Darwin
import Foundation

// MARK: - Data Models

struct ControlProblem: Equatable {
    let code: String
    let message: String
}

struct ControlDevice: Equatable {
    let id: String
    let name: String
    let model: String
    let online: Bool
    let watching: Bool
    let channel: String
    let listening: Bool
}

struct ControlFfmpeg: Equatable {
    let state: String
    let progress: Double?
    let error: String
}

struct ControlUpdate: Equatable {
    let state: String
    let version: String
    let progress: Double?
    let result: String
    let error: String
}

struct CoreStatus: Equatable {
    let version: String
    let state: String
    let lanURL: String
    let localURL: String
    let lanPort: Int
    let setupPending: Bool
    let watchingCount: Int
    let listeningCount: Int
    let logsDir: String
    let devices: [ControlDevice]
    let problems: [ControlProblem]
    let ffmpeg: ControlFfmpeg
    let update: ControlUpdate

    static func parse(_ json: [String: Any]) -> CoreStatus {
        let version = json["version"] as? String ?? ""
        let state = json["state"] as? String ?? "running"
        let lanURL = json["lan_url"] as? String ?? ""
        let localURL = json["local_url"] as? String ?? ""
        let ports = json["ports"] as? [String: Any] ?? [:]
        let lanPort = ports["lan"] as? Int ?? 0
        let setupPending = (json["setup_pending"] as? Bool) ?? false
        let logsDir = json["logs_dir"] as? String ?? ""

        let rawDevices = json["devices"] as? [[String: Any]] ?? []
        let devices: [ControlDevice] = rawDevices.map { d in
            let id = d["id"] as? String ?? ""
            let name = (d["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (id.isEmpty ? "小电视" : id)
            let model = d["model"] as? String ?? ""
            let online = (d["online"] as? Bool) ?? false
            let channel = d["channel"] as? String ?? ""
            let watching = (d["watching"] as? Bool) ?? (online && !channel.isEmpty)
            let listening = online && ((d["listening"] as? Bool) ?? false)
            return ControlDevice(id: id, name: name, model: model, online: online, watching: watching, channel: channel, listening: listening)
        }

        let watchingCount = (json["watching"] as? Int) ?? devices.filter(\.watching).count
        let listeningCount = (json["listening"] as? Int) ?? devices.filter(\.listening).count

        let rawProblems = json["problems"] as? [Any] ?? []
        var problems: [ControlProblem] = []
        for item in rawProblems {
            if let dict = item as? [String: Any] {
                let code = dict["code"] as? String ?? ""
                let msg = (dict["message"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? code
                if !msg.isEmpty {
                    problems.append(ControlProblem(code: code, message: msg))
                }
            } else if let str = item as? String, !str.isEmpty {
                problems.append(ControlProblem(code: "", message: str))
            }
        }

        let ffDict = json["ffmpeg"] as? [String: Any] ?? [:]
        let ffState = ffDict["state"] as? String ?? ""
        var ffProgress: Double? = nil
        if let p = ffDict["progress"] as? Double {
            ffProgress = max(0.0, min(1.0, p))
        } else if let done = ffDict["done"] as? Double, let total = ffDict["total"] as? Double, total > 0 {
            ffProgress = max(0.0, min(1.0, done / total))
        }
        let ffError = ffDict["error"] as? String ?? ""
        let ffmpeg = ControlFfmpeg(state: ffState, progress: ffProgress, error: ffError)

        let upDict = json["update"] as? [String: Any] ?? [:]
        let upState = upDict["state"] as? String ?? "off"
        let upVersion = upDict["version"] as? String ?? ""
        var upProgress: Double? = nil
        if let done = upDict["done"] as? Double, let total = upDict["total"] as? Double, total > 0 {
            upProgress = max(0.0, min(1.0, done / total))
        }
        let upResult = upDict["result"] as? String ?? ""
        let upError = upDict["error"] as? String ?? ""
        let update = ControlUpdate(state: upState, version: upVersion, progress: upProgress, result: upResult, error: upError)

        return CoreStatus(
            version: version,
            state: state,
            lanURL: lanURL,
            localURL: localURL,
            lanPort: lanPort,
            setupPending: setupPending,
            watchingCount: watchingCount,
            listeningCount: listeningCount,
            logsDir: logsDir,
            devices: devices,
            problems: problems,
            ffmpeg: ffmpeg,
            update: update
        )
    }

    var consoleBaseURL: URL? {
        if let url = URL(string: localURL), let scheme = url.scheme, let host = url.host {
            var comps = URLComponents()
            comps.scheme = scheme
            comps.host = host
            comps.port = url.port
            return comps.url
        }
        if lanPort > 0 && lanPort < 65536 {
            return URL(string: "http://localhost:\(lanPort)")
        }
        return nil
    }
}

struct PhoneQRInfo {
    let url: String
    let friendlyURL: String?
    let typedURL: String?
    let svg: String
    let code: String
    let expiresIn: Int
}

struct DiagnosticsResult {
    let path: String
    let size: Int
}

enum ControlAPIError: Error, LocalizedError {
    case unavailable(String)
    case serverError(status: Int, code: String, message: String)
    case invalidResponse(String)

    var errorDescription: String? {
        switch self {
        case .unavailable(let reason):
            return reason.isEmpty ? "电视服务尚未就绪" : reason
        case .serverError(_, _, let message):
            return message.isEmpty ? "电视服务返回了错误" : message
        case .invalidResponse(let detail):
            return detail
        }
    }
}

// MARK: - Control API Client

final class ControlClient {
    let dataDir: URL
    let explicitDataDir: Bool
    private let session: URLSession

    init(dataDir: URL, explicitDataDir: Bool) {
        self.dataDir = dataDir
        self.explicitDataDir = explicitDataDir
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.httpCookieAcceptPolicy = .never
        config.httpShouldSetCookies = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 5.0
        config.timeoutIntervalForResource = 125.0
        self.session = URLSession(configuration: config)
    }

    var controlFileURL: URL {
        dataDir.appendingPathComponent("run/control.json")
    }

    var defaultLogsDir: URL {
        if explicitDataDir {
            return dataDir.appendingPathComponent("logs")
        }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/RooTV")
    }

    struct ControlInfo {
        let port: Int
        let token: String
    }

    func readControlInfo() -> ControlInfo? {
        guard let data = try? Data(contentsOf: controlFileURL),
              let raw = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let port = raw["port"] as? Int, port > 0 && port < 65536,
              let token = raw["token"] as? String, token.count >= 16 else {
            return nil
        }
        return ControlInfo(port: port, token: token)
    }

    private func request(method: String, endpoint: String, body: [String: Any]? = nil, timeout: TimeInterval = 5.0) async throws -> [String: Any] {
        guard let info = readControlInfo() else {
            throw ControlAPIError.unavailable("control.json 尚未生成")
        }
        guard let url = URL(string: "http://127.0.0.1:\(info.port)\(endpoint)") else {
            throw ControlAPIError.invalidResponse("无效的控制接口地址")
        }
        var req = URLRequest(url: url, timeoutInterval: timeout)
        req.httpMethod = method
        req.setValue("Bearer \(info.token)", forHTTPHeaderField: "Authorization")
        req.setValue(nil, forHTTPHeaderField: "Origin")
        if method != "GET" {
            let payload = body ?? [:]
            req.httpBody = try JSONSerialization.data(withJSONObject: payload)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: req)
        } catch {
            throw ControlAPIError.unavailable(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw ControlAPIError.invalidResponse("非 HTTP 响应")
        }

        let jsonObject = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        if http.statusCode >= 400 {
            let code = jsonObject?["error"] as? String ?? ""
            let message = jsonObject?["message"] as? String ?? "HTTP \(http.statusCode)"
            throw ControlAPIError.serverError(status: http.statusCode, code: code, message: message)
        }
        guard let json = jsonObject else {
            if data.isEmpty { return [:] }
            throw ControlAPIError.invalidResponse("返回不是有效的 JSON")
        }
        if let ok = json["ok"] as? Bool, !ok {
            let code = json["error"] as? String ?? ""
            let message = json["message"] as? String ?? "操作失败"
            throw ControlAPIError.serverError(status: http.statusCode, code: code, message: message)
        }
        return json
    }

    func fetchStatus() async throws -> CoreStatus {
        let json = try await request(method: "GET", endpoint: "/local/v1/status")
        return CoreStatus.parse(json)
    }

    func fetchConsoleLink() async throws -> URL {
        let json = try await request(method: "POST", endpoint: "/local/v1/console-link")
        let raw = (json["url"] as? String) ?? (json["link"] as? String) ?? ""
        guard let url = URL(string: raw), let scheme = url.scheme, scheme == "http" || scheme == "https" else {
            throw ControlAPIError.invalidResponse("控制台链接无效")
        }
        return url
    }

    func fetchPhoneQR() async throws -> PhoneQRInfo {
        let json = try await request(method: "POST", endpoint: "/local/v1/phone-qr", timeout: 10.0)
        let rawURL = (json["url"] as? String) ?? (json["link"] as? String) ?? ""
        guard !rawURL.isEmpty else {
            throw ControlAPIError.invalidResponse("未返回手机遥控链接")
        }
        let friendly = (json["friendly_url"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        let typed = (json["typed"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        let svg = json["svg"] as? String ?? ""
        let code = json["code"] as? String ?? ""
        let expiresIn = json["expires_in"] as? Int ?? 300
        return PhoneQRInfo(url: rawURL, friendlyURL: friendly, typedURL: typed, svg: svg, code: code, expiresIn: expiresIn)
    }

    func exportDiagnostics() async throws -> DiagnosticsResult {
        let json = try await request(method: "POST", endpoint: "/local/v1/diagnostics", timeout: 120.0)
        let path = json["path"] as? String ?? ""
        let size = json["size"] as? Int ?? 0
        guard !path.isEmpty else {
            throw ControlAPIError.invalidResponse("未返回诊断包路径")
        }
        return DiagnosticsResult(path: path, size: size)
    }

    func checkUpdate() async throws {
        _ = try await request(method: "POST", endpoint: "/local/v1/update/check")
    }

    func restartCore() async throws {
        _ = try await request(method: "POST", endpoint: "/local/v1/restart")
    }

    func stopCore(timeout: TimeInterval = 2.0) async throws {
        _ = try await request(method: "POST", endpoint: "/local/v1/stop", timeout: timeout)
    }
}

// MARK: - Core Process Manager

final class CoreManager {
    private let client: ControlClient
    private let devMode: Bool
    private var process: Process?
    private var stdinPipe: Pipe?
    private var stopping = false
    private(set) var ownsProcess = false

    var onUnexpectedExit: ((Int32) -> Void)?

    init(client: ControlClient, devMode: Bool) {
        self.client = client
        self.devMode = devMode
    }

    static func resolveDataDir(arguments: [String], environment: [String: String]) -> (url: URL, explicit: Bool) {
        if let idx = arguments.firstIndex(of: "--data"), idx + 1 < arguments.count {
            let expanded = (arguments[idx + 1] as NSString).expandingTildeInPath
            return (URL(fileURLWithPath: expanded).standardizedFileURL, true)
        }
        if let envData = environment["ROOTV_DATA"], !envData.isEmpty {
            let expanded = (envData as NSString).expandingTildeInPath
            return (URL(fileURLWithPath: expanded).standardizedFileURL, true)
        }
        let defaultDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/RooTV")
        return (defaultDir, false)
    }

    static func packagedCoreExecutable() -> URL? {
        guard let resourcePath = Bundle.main.resourcePath else { return nil }
        let candidate = URL(fileURLWithPath: resourcePath).appendingPathComponent("core/rootv-core")
        if FileManager.default.isExecutableFile(atPath: candidate.path) {
            return candidate
        }
        return nil
    }

    static func findRepoRoot(environment: [String: String]) -> URL? {
        if let envRepo = environment["ROOTV_REPO"], !envRepo.isEmpty {
            let url = URL(fileURLWithPath: (envRepo as NSString).expandingTildeInPath)
            if FileManager.default.fileExists(atPath: url.appendingPathComponent("server/selfhost/__main__.py").path) {
                return url
            }
        }
        let searchStarts = [
            URL(fileURLWithPath: FileManager.default.currentDirectoryPath),
            Bundle.main.bundleURL,
            URL(fileURLWithPath: CommandLine.arguments.first ?? ".").deletingLastPathComponent()
        ]
        for start in searchStarts {
            var dir = start.standardizedFileURL
            for _ in 0..<8 {
                if FileManager.default.fileExists(atPath: dir.appendingPathComponent("server/selfhost/__main__.py").path) {
                    return dir
                }
                let parent = dir.deletingLastPathComponent()
                if parent.path == dir.path { break }
                dir = parent
            }
        }
        return nil
    }

    func ensureStarted() async {
        stopping = false
        if process?.isRunning == true {
            return
        }

        let packagedCore = Self.packagedCoreExecutable()
        let useDev = devMode || packagedCore == nil

        if useDev {
            // Dev mode: attach if control.json already responds to /local/v1/status.
            if (try? await client.fetchStatus()) != nil {
                ownsProcess = false
                return
            }
            launchDevCore()
        } else if let coreURL = packagedCore {
            // If another core already serves this data dir, attach to it rather than spawning a duplicate.
            if (try? await client.fetchStatus()) != nil {
                ownsProcess = false
                return
            }
            launchPackagedCore(executable: coreURL)
        }
    }

    private func launchPackagedCore(executable: URL) {
        var args = ["--desktop"]
        if client.explicitDataDir {
            args += ["--data", client.dataDir.path]
        }
        spawnProcess(executableURL: executable, arguments: args, workingDirectory: executable.deletingLastPathComponent())
    }

    private func launchDevCore() {
        guard let repoRoot = Self.findRepoRoot(environment: ProcessInfo.processInfo.environment) else {
            NSLog("RooTV: 找不到仓库根目录（可通过 ROOTV_REPO 指定）")
            return
        }
        var args = ["-u", "-m", "server.selfhost", "--desktop"]
        if client.explicitDataDir {
            args += ["--data", client.dataDir.path]
        }
        let python = resolvePythonExecutable()
        spawnProcess(executableURL: python, arguments: args, workingDirectory: repoRoot)
    }

    private func resolvePythonExecutable() -> URL {
        let env = ProcessInfo.processInfo.environment
        if let custom = env["ROOTV_PYTHON"], !custom.isEmpty, FileManager.default.isExecutableFile(atPath: custom) {
            return URL(fileURLWithPath: custom)
        }
        let candidates = [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/env"
        ]
        // Prefer python3 found via /usr/bin/env if it's >= 3.11; fall back to /usr/bin/env python3.
        return URL(fileURLWithPath: candidates.last!)
    }

    private func spawnProcess(executableURL: URL, arguments: [String], workingDirectory: URL) {
        let proc = Process()
        if executableURL.path == "/usr/bin/env" {
            proc.executableURL = executableURL
            proc.arguments = ["python3"] + arguments
        } else {
            proc.executableURL = executableURL
            proc.arguments = arguments
        }
        proc.currentDirectoryURL = workingDirectory

        var env = ProcessInfo.processInfo.environment
        env["TV_WATCH_PARENT"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if let existingPath = env["PATH"], !existingPath.contains("/opt/homebrew/bin") {
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + existingPath
        }
        proc.environment = env

        // Never-written stdin pipe so core's parentwatch detects shell exit even on SIGKILL.
        let pipe = Pipe()
        proc.standardInput = pipe
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice

        proc.terminationHandler = { [weak self] finished in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.stdinPipe = nil
                self.process = nil
                if !self.stopping {
                    self.onUnexpectedExit?(finished.terminationStatus)
                }
            }
        }

        do {
            try proc.run()
            self.stdinPipe = pipe
            self.process = proc
            self.ownsProcess = true
        } catch {
            NSLog("RooTV: 启动核心失败: \(error.localizedDescription)")
        }
    }

    func shutdown() async {
        stopping = true
        // Ask the core to stop cleanly via POST /local/v1/stop first.
        _ = try? await client.stopCore(timeout: 2.0)

        guard let proc = process else {
            try? stdinPipe?.fileHandleForWriting.close()
            stdinPipe = nil
            return
        }

        // Wait briefly for clean exit after /local/v1/stop.
        let deadline = Date().addingTimeInterval(2.5)
        while proc.isRunning && Date() < deadline {
            try? await Task.sleep(nanoseconds: 100_000_000)
        }

        if proc.isRunning {
            proc.terminate()
            let termDeadline = Date().addingTimeInterval(1.0)
            while proc.isRunning && Date() < termDeadline {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
        }
        if proc.isRunning {
            kill(proc.processIdentifier, SIGKILL)
        }

        try? stdinPipe?.fileHandleForWriting.close()
        stdinPipe = nil
        process = nil
    }
}
