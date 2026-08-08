// BackendProcessController.swift - 管理 .app 内置的 API-only Python 后端

import Foundation

final class BackendProcessController: @unchecked Sendable {
    static let shared = BackendProcessController()

    private let lock = NSLock()
    private var process: Process?

    private init() {}

    var bundledExecutableURL: URL? {
        Bundle.main.resourceURL?
            .appendingPathComponent("Backend", isDirectory: true)
            .appendingPathComponent("WCGBackend", isDirectory: false)
    }

    var hasBundledBackend: Bool {
        guard let url = bundledExecutableURL else { return false }
        return FileManager.default.isExecutableFile(atPath: url.path)
    }

    /// 只启动当前 .app 自带的后端，不搜索或执行用户目录中的任意程序。
    @discardableResult
    func startBundledBackend() -> Bool {
        lock.lock(); defer { lock.unlock() }
        if process?.isRunning == true { return true }
        guard let executable = bundledExecutableURL,
              FileManager.default.isExecutableFile(atPath: executable.path),
              let resources = Bundle.main.resourceURL
        else { return false }

        let fileManager = FileManager.default
        guard let applicationSupport = fileManager.urls(
            for: .applicationSupportDirectory, in: .userDomainMask
        ).first,
        let caches = fileManager.urls(for: .cachesDirectory, in: .userDomainMask).first
        else { return false }

        let dataRoot = applicationSupport.appendingPathComponent("WCG", isDirectory: true)
        let cacheRoot = caches.appendingPathComponent("WCG", isDirectory: true)
        do {
            try fileManager.createDirectory(at: dataRoot, withIntermediateDirectories: true)
            try fileManager.createDirectory(at: cacheRoot, withIntermediateDirectories: true)
        } catch {
            return false
        }

        var environment = ProcessInfo.processInfo.environment
        environment["WECOMCATCH_PROJECT_ROOT"] = resources.path
        environment["WECOMCATCH_RUNTIME_DIR"] = dataRoot.appendingPathComponent("runtime").path
        environment["WECOMCATCH_BUILD_DIR"] = cacheRoot.appendingPathComponent("build").path
        environment["WECOMCATCH_CONFIG_PATH"] = dataRoot.appendingPathComponent("config.local.json").path
        environment["PYTHONUNBUFFERED"] = "1"

        let child = Process()
        child.executableURL = executable
        child.currentDirectoryURL = resources
        child.environment = environment
        child.standardOutput = FileHandle.nullDevice
        child.standardError = FileHandle.nullDevice
        do {
            try child.run()
            process = child
            return true
        } catch {
            process = nil
            return false
        }
    }

    func stop() {
        lock.lock()
        let child = process
        process = nil
        lock.unlock()
        if child?.isRunning == true {
            child?.terminate()
        }
    }
}
