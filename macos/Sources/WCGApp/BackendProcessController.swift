// BackendProcessController.swift - 管理 .app 内置的 API-only Python 后端

import Darwin
import Foundation

struct BackendConflict: Equatable, Sendable {
    let pid: Int32
    let processName: String
    let verifiedWCG: Bool
}

enum BackendIssueCode: String, Equatable, Sendable {
    case bundledBackendMissing = "bundled_backend_missing"
    case dataDirectoryUnavailable = "data_directory_unavailable"
    case backendLaunchFailed = "backend_launch_failed"
    case backendExited = "backend_exited"
    case processDidNotExit = "process_did_not_exit"
    case incompatibleService = "incompatible_service"
    case previewConfigurationInvalid = "preview_configuration_invalid"
}

struct BackendIssue: Equatable, Sendable {
    let code: BackendIssueCode
    let message: String
}

enum BackendLaunchResult: Equatable, Sendable {
    case started
    case conflict(BackendConflict)
    case failed(BackendIssue)
}

protocol BackendProcessControlling: AnyObject, Sendable {
    var unexpectedExitHandler: (@Sendable () -> Void)? { get set }
    func adoptExistingBackend(pid: Int32) -> Bool
    func startBundledBackend() -> BackendLaunchResult
    func terminateConflictAndRestart(_ conflict: BackendConflict) -> BackendLaunchResult
    func stop()
}

struct BackendListener: Equatable {
    let pid: Int32
    let processName: String
}

protocol BackendProcessInspecting {
    func listener(on port: Int) -> BackendListener?
    func executablePath(for pid: Int32) -> String?
    func terminate(pid: Int32) -> Bool
    func isRunning(pid: Int32) -> Bool
}

struct SystemBackendProcessInspector: BackendProcessInspecting {
    func listener(on port: Int) -> BackendListener? {
        let executable = URL(fileURLWithPath: "/usr/sbin/lsof")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else { return nil }

        let output = Pipe()
        let process = Process()
        process.executableURL = executable
        process.arguments = [
            "-nP", "-iTCP:\(port)", "-sTCP:LISTEN", "-Fpc",
        ]
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { return nil }
            let data = output.fileHandleForReading.readDataToEndOfFile()
            guard let text = String(data: data, encoding: .utf8) else { return nil }
            return Self.parseListener(text)
        } catch {
            return nil
        }
    }

    func executablePath(for pid: Int32) -> String? {
        var buffer = [CChar](repeating: 0, count: 4_096)
        let length = proc_pidpath(pid, &buffer, UInt32(buffer.count))
        guard length > 0 else { return nil }
        return String(cString: buffer)
    }

    func terminate(pid: Int32) -> Bool {
        Darwin.kill(pid, SIGTERM) == 0
    }

    func isRunning(pid: Int32) -> Bool {
        if Darwin.kill(pid, 0) == 0 { return true }
        return errno == EPERM
    }

    static func parseListener(_ output: String) -> BackendListener? {
        var pid: Int32?
        var name = "未知进程"
        for line in output.split(whereSeparator: \.isNewline) {
            guard let prefix = line.first else { continue }
            let value = String(line.dropFirst())
            if prefix == "p", let parsed = Int32(value) {
                pid = parsed
            } else if prefix == "c" {
                name = safeProcessName(value)
            }
            if let pid, name != "未知进程" {
                return BackendListener(pid: pid, processName: name)
            }
        }
        guard let pid else { return nil }
        return BackendListener(pid: pid, processName: name)
    }

    private static func safeProcessName(_ value: String) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._- "))
        let filtered = value.unicodeScalars.filter { allowed.contains($0) }
        let result = String(String.UnicodeScalarView(filtered)).trimmingCharacters(in: .whitespaces)
        return result.isEmpty ? "未知进程" : String(result.prefix(48))
    }
}

/// Preview settings are supplied by the isolated app bundle, never by inherited environment.
struct BackendLaunchConfiguration: Equatable {
    let preview: Bool
    let port: Int
    let dataRoot: URL?
    let syntheticWorkflow: Bool

    static func resolve(info: [String: Any], bundleIdentifier: String?) throws -> Self {
        let previewIdentifier = bundleIdentifier?.contains(".preview.") == true
            || bundleIdentifier?.hasSuffix(".preview") == true
        let hasPreviewMetadata = ["WCGPreviewMode", "WCGPreviewDataRoot", "WCGPreviewPort", "WCGPreviewSyntheticWorkflow"]
            .contains { info[$0] != nil }
        guard previewIdentifier || hasPreviewMetadata else {
            return Self(preview: false, port: 3_210, dataRoot: nil, syntheticWorkflow: false)
        }
        guard previewIdentifier, info["WCGPreviewMode"] as? Bool == true,
              let path = info["WCGPreviewDataRoot"] as? String,
              path.hasPrefix("/"), !path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let port = info["WCGPreviewPort"] as? Int,
              (1_024...65_535).contains(port), port != 3_210 else {
            throw BackendIssue(code: .previewConfigurationInvalid, message: "预览配置无效；未连接或启动本机服务")
        }
        let root = URL(fileURLWithPath: path, isDirectory: true)
            .resolvingSymlinksInPath().standardizedFileURL
        let home = FileManager.default.homeDirectoryForCurrentUser
        let support = home.appendingPathComponent("Library/Application Support")
        let protectedRoots = [support.appendingPathComponent("WCG"),
                              support.appendingPathComponent("WCC Student Track Exchange")]
        guard root.path != "/", root != home,
              !protectedRoots.contains(where: {
                  let protected = $0.resolvingSymlinksInPath().standardizedFileURL.path
                  return root.path == protected || root.path.hasPrefix(protected + "/")
                      || protected.hasPrefix(root.path + "/")
              }) else {
            throw BackendIssue(code: .previewConfigurationInvalid, message: "预览数据目录必须与正式数据隔离")
        }
        return Self(preview: true, port: port, dataRoot: root, syntheticWorkflow: info["WCGPreviewSyntheticWorkflow"] as? Bool == true)
    }

    func isolatedEnvironment(inherited: [String: String]) -> [String: String] {
        guard preview, let dataRoot else { return inherited }
        var environment = inherited.filter { !$0.key.hasPrefix("WECOMCATCH_") && $0.key != "WCG_API_BASE_URL" }
        let runtime = dataRoot.appendingPathComponent("runtime")
        environment["WECOMCATCH_PREVIEW"] = "1"
        if syntheticWorkflow { environment["WECOMCATCH_PREVIEW_WORKFLOW"] = "1" }
        environment["WECOMCATCH_API_PORT"] = String(port)
        environment["WECOMCATCH_RUNTIME_DIR"] = runtime.path
        environment["WECOMCATCH_BUILD_DIR"] = dataRoot.appendingPathComponent("cache/build").path
        environment["WECOMCATCH_GUI_DATABASE_PATH"] = runtime.appendingPathComponent("gui.sqlite3").path
        environment["WECOMCATCH_SEMANTIC_DATABASE_PATH"] = runtime.appendingPathComponent("semantic.sqlite3").path
        environment["WECOMCATCH_CONFIG_PATH"] = dataRoot.appendingPathComponent("config.local.json").path
        environment["WECOMCATCH_ST_EXCHANGE_ROOT"] = dataRoot.appendingPathComponent("student-track-exchange").path
        return environment
    }
}

extension BackendIssue: Error {}

final class BackendProcessController: BackendProcessControlling, @unchecked Sendable {
    static let shared = BackendProcessController()
    static let reminderSession = UUID().uuidString
    static let dingSession = UUID().uuidString
    static let fetchSession = UUID().uuidString

    private let lock = NSLock()
    private let inspector: BackendProcessInspecting
    private let configuration: Result<BackendLaunchConfiguration, BackendIssue>
    private var process: Process?
    private var adoptedPID: Int32?
    private var adoptedExitSource: DispatchSourceProcess?
    private var expectedStopPIDs: Set<Int32> = []
    private var exitHandler: (@Sendable () -> Void)?

    init(
        inspector: BackendProcessInspecting = SystemBackendProcessInspector(),
        info: [String: Any] = Bundle.main.infoDictionary ?? [:],
        bundleIdentifier: String? = Bundle.main.bundleIdentifier
    ) {
        self.inspector = inspector
        do {
            configuration = .success(try BackendLaunchConfiguration.resolve(info: info, bundleIdentifier: bundleIdentifier))
        } catch let issue as BackendIssue {
            configuration = .failure(issue)
        } catch {
            configuration = .failure(BackendIssue(code: .previewConfigurationInvalid, message: "预览配置无效"))
        }
    }

    var unexpectedExitHandler: (@Sendable () -> Void)? {
        get {
            lock.lock(); defer { lock.unlock() }
            return exitHandler
        }
        set {
            lock.lock(); defer { lock.unlock() }
            exitHandler = newValue
        }
    }

    var bundledExecutableURL: URL? {
        Bundle.main.resourceURL?
            .appendingPathComponent("Backend", isDirectory: true)
            .appendingPathComponent("WCGBackend", isDirectory: false)
    }

    var hasBundledBackend: Bool {
        guard let url = bundledExecutableURL else { return false }
        return FileManager.default.isExecutableFile(atPath: url.path)
    }

    /// 启动当前 .app 自带的后端。仅自动接管可执行路径严格匹配的旧 WCG。
    func startBundledBackend() -> BackendLaunchResult {
        let settings: BackendLaunchConfiguration
        switch configuration {
        case .success(let value): settings = value
        case .failure(let issue): return .failed(issue)
        }
        lock.lock()
        if process?.isRunning == true {
            lock.unlock()
            return .started
        }
        if let adoptedPID, inspector.isRunning(pid: adoptedPID) {
            lock.unlock()
            return .started
        }
        process = nil
        adoptedPID = nil
        adoptedExitSource?.cancel()
        adoptedExitSource = nil
        lock.unlock()

        guard let executable = bundledExecutableURL,
              FileManager.default.isExecutableFile(atPath: executable.path),
              let resources = Bundle.main.resourceURL
        else {
            return .failed(
                BackendIssue(code: .bundledBackendMissing, message: "内置本机服务文件缺失")
            )
        }

        if let listener = inspector.listener(on: settings.port) {
            let conflict = BackendConflict(
                pid: listener.pid,
                processName: listener.processName,
                verifiedWCG: isBundledBackend(pid: listener.pid, executable: executable)
            )
            if conflict.verifiedWCG {
                return terminateConflictAndRestart(conflict)
            }
            return .conflict(conflict)
        }

        let fileManager = FileManager.default
        guard let applicationSupport = fileManager.urls(
            for: .applicationSupportDirectory, in: .userDomainMask
        ).first,
        let caches = fileManager.urls(for: .cachesDirectory, in: .userDomainMask).first
        else {
            return .failed(
                BackendIssue(code: .dataDirectoryUnavailable, message: "无法访问 WCG 本机数据目录")
            )
        }

        let dataRoot = settings.dataRoot ?? applicationSupport.appendingPathComponent("WCG", isDirectory: true)
        let cacheRoot = settings.preview ? dataRoot.appendingPathComponent("cache", isDirectory: true)
            : caches.appendingPathComponent("WCG", isDirectory: true)
        do {
            try fileManager.createDirectory(at: dataRoot, withIntermediateDirectories: true)
            try fileManager.createDirectory(at: cacheRoot, withIntermediateDirectories: true)
        } catch {
            return .failed(
                BackendIssue(code: .dataDirectoryUnavailable, message: "无法准备 WCG 本机数据目录")
            )
        }

        var environment = settings.isolatedEnvironment(inherited: ProcessInfo.processInfo.environment)
        environment["WECOMCATCH_PROJECT_ROOT"] = resources.path
        environment["WECOMCATCH_RUNTIME_DIR"] = dataRoot.appendingPathComponent("runtime").path
        environment["WECOMCATCH_BUILD_DIR"] = cacheRoot.appendingPathComponent("build").path
        environment["WECOMCATCH_CONFIG_PATH"] = dataRoot.appendingPathComponent("config.local.json").path
        environment["WECOMCATCH_NATIVE_HELPER_DIR"] = Bundle.main.bundleURL
            .appendingPathComponent("Contents", isDirectory: true)
            .appendingPathComponent("Library", isDirectory: true)
            .appendingPathComponent("Helpers", isDirectory: true)
            .path
        environment["PYTHONUNBUFFERED"] = "1"
        environment["WCG_REMINDER_BRIDGE"] = settings.preview ? "" : Self.reminderSession
        environment["WCG_DING_GRANT_SESSION"] = settings.preview ? "" : Self.dingSession
        environment["WCG_FETCH_SESSION"] = settings.preview ? "" : Self.fetchSession

        let child = Process()
        child.executableURL = executable
        child.currentDirectoryURL = resources
        child.environment = environment
        child.standardOutput = FileHandle.nullDevice
        child.standardError = FileHandle.nullDevice
        child.terminationHandler = { [weak self, weak child] terminated in
            guard let self, let child else { return }
            self.handleTermination(terminated, child: child)
        }
        do {
            try child.run()
            lock.lock()
            process = child
            expectedStopPIDs.remove(child.processIdentifier)
            lock.unlock()
            return .started
        } catch {
            return .failed(
                BackendIssue(code: .backendLaunchFailed, message: "无法启动 WCG 本机服务")
            )
        }
    }

    /// 健康实例若确实来自当前 App 包，则纳入退出监听和 App 生命周期管理。
    func adoptExistingBackend(pid: Int32) -> Bool {
        guard case .success = configuration,
              let executable = bundledExecutableURL,
              isBundledBackend(pid: pid, executable: executable)
        else { return false }

        lock.lock()
        if process?.processIdentifier == pid {
            lock.unlock()
            return true
        }
        adoptedExitSource?.cancel()
        let source = DispatchSource.makeProcessSource(
            identifier: pid,
            eventMask: .exit,
            queue: DispatchQueue.global(qos: .utility)
        )
        source.setEventHandler { [weak self] in
            self?.handleAdoptedTermination(pid: pid)
        }
        adoptedPID = pid
        adoptedExitSource = source
        expectedStopPIDs.remove(pid)
        source.resume()
        lock.unlock()
        return true
    }

    /// 调用前必须使用刚刚展示给用户的冲突快照；PID 变化时拒绝操作。
    func terminateConflictAndRestart(_ conflict: BackendConflict) -> BackendLaunchResult {
        let settings: BackendLaunchConfiguration
        switch configuration {
        case .success(let value): settings = value
        case .failure(let issue): return .failed(issue)
        }
        guard let current = inspector.listener(on: settings.port),
              current.pid == conflict.pid,
              current.processName == conflict.processName
        else {
            return startBundledBackend()
        }
        guard inspector.terminate(pid: conflict.pid) else {
            return .failed(
                BackendIssue(code: .processDidNotExit, message: "无法结束占用本机端口的进程")
            )
        }
        let deadline = Date().addingTimeInterval(1.5)
        while inspector.isRunning(pid: conflict.pid), Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        guard !inspector.isRunning(pid: conflict.pid) else {
            return .failed(
                BackendIssue(code: .processDidNotExit, message: "占用本机端口的进程未响应终止请求")
            )
        }
        return startBundledBackend()
    }

    func stop() {
        lock.lock()
        let child = process
        let adopted = adoptedPID
        if let child {
            expectedStopPIDs.insert(child.processIdentifier)
        } else if let adopted {
            expectedStopPIDs.insert(adopted)
        }
        process = nil
        adoptedPID = nil
        adoptedExitSource?.cancel()
        adoptedExitSource = nil
        lock.unlock()
        if child?.isRunning == true {
            child?.terminate()
        } else if let adopted, inspector.isRunning(pid: adopted) {
            _ = inspector.terminate(pid: adopted)
        }
    }

    private func isBundledBackend(pid: Int32, executable: URL) -> Bool {
        guard let path = inspector.executablePath(for: pid) else { return false }
        return Self.executablePath(path, matches: executable)
    }

    static func executablePath(_ path: String, matches expectedURL: URL) -> Bool {
        let actual = URL(fileURLWithPath: path).resolvingSymlinksInPath().standardizedFileURL
        let expected = expectedURL.resolvingSymlinksInPath().standardizedFileURL
        return actual == expected
    }

    private func handleTermination(_ terminated: Process, child: Process) {
        lock.lock()
        let pid = terminated.processIdentifier
        let expected = expectedStopPIDs.remove(pid) != nil
        if process === child { process = nil }
        let handler = exitHandler
        lock.unlock()
        if !expected {
            handler?()
        }
    }

    private func handleAdoptedTermination(pid: Int32) {
        lock.lock()
        guard adoptedPID == pid else {
            lock.unlock()
            return
        }
        let expected = expectedStopPIDs.remove(pid) != nil
        adoptedPID = nil
        adoptedExitSource?.cancel()
        adoptedExitSource = nil
        let handler = exitHandler
        lock.unlock()
        if !expected {
            handler?()
        }
    }
}
