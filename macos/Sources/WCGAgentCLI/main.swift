import Darwin
import Foundation

// A Mach-O launcher keeps its embedded signature when the app is copied.
// All business behavior remains in the shared local Python API client.
let contents = URL(fileURLWithPath: CommandLine.arguments[0])
    .resolvingSymlinksInPath()
    .deletingLastPathComponent()
    .deletingLastPathComponent()

do {
    let data = try Data(contentsOf: contents.appendingPathComponent("Info.plist"))
    let info = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
    let port = info?["WCGPreviewPort"] as? Int ?? 3_210
    let child = Process()
    child.executableURL = contents.appendingPathComponent("Resources/Backend/WCGBackend")
    var environment = ProcessInfo.processInfo.environment
    // Use the app's ledger even when a host launches the CLI from another working directory.
    if info?["WCGPreviewMode"] as? Bool == true {
        guard let root = info?["WCGPreviewDataRoot"] as? String, root.hasPrefix("/") else {
            throw CocoaError(.fileReadInvalidFileName)
        }
        environment.removeValue(forKey: "WECOMCATCH_REDACTION_MAP_PATH")
        environment["WECOMCATCH_RUNTIME_DIR"] = URL(fileURLWithPath: root).appendingPathComponent("runtime").path
    } else if environment["WECOMCATCH_RUNTIME_DIR"] == nil {
        let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: false)
        environment["WECOMCATCH_RUNTIME_DIR"] = support.appendingPathComponent("WCG/runtime").path
    }
    environment["WECOMCATCH_NATIVE_HELPER_DIR"] = contents.appendingPathComponent("Library/Helpers").path
    environment["WCG_AGENT_PREVIEW"] = (info?["WCGPreviewMode"] as? Bool == true) ? "1" : "0"
    child.environment = environment
    child.arguments = ["-m", "wecomcatch.agent_client", "--port", String(port)] + CommandLine.arguments.dropFirst()
    child.standardInput = FileHandle.standardInput
    child.standardOutput = FileHandle.standardOutput
    child.standardError = FileHandle.standardError
    try child.run()
    child.waitUntilExit()
    exit(child.terminationStatus)
} catch {
    print(#"{"ok":false,"error":{"code":"agent_bundle_unavailable","message":"WCG app bundle is unavailable.","retryable":false}}"#)
    exit(2)
}
