import Darwin
import Foundation

// A Mach-O launcher keeps its embedded signature when the app is copied.
// All business behavior remains in the shared read-only Python API client.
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
