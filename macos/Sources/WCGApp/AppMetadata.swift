// AppMetadata.swift - 从打包的 Info.plist 读取可核验的版本信息

import Foundation

struct WCGAppMetadata: Equatable {
    let version: String
    let buildNumber: String
    let buildTime: String

    init(infoDictionary: [String: Any] = Bundle.main.infoDictionary ?? [:]) {
        version = Self.value(
            in: infoDictionary,
            keys: ["WCGFullVersion", "CFBundleShortVersionString"]
        )
        buildNumber = Self.value(in: infoDictionary, keys: ["CFBundleVersion"])
        buildTime = Self.value(in: infoDictionary, keys: ["WCGBuildTime"])
    }

    var versionLabel: String {
        if buildNumber == "未记录" {
            return version
        }
        return "\(version) (\(buildNumber))"
    }

    var buildTimeLabel: String {
        buildTime == "未记录" ? buildTime : "\(buildTime) UTC"
    }

    private static func value(in infoDictionary: [String: Any], keys: [String]) -> String {
        for key in keys {
            if let value = infoDictionary[key] as? String,
               !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            {
                return value
            }
        }
        return "未记录"
    }
}
