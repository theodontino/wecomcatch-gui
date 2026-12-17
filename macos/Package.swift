// swift-tools-version: 5.10
// WCG SwiftUI 原生界面 - 第一版本机适配
// 详见 docs/SWIFTUI_DESIGN_SPEC.md 与 GitHub issue #7

import PackageDescription

let package = Package(
    name: "WCGApp",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "WCGMedia"),
        .target(name: "WCGAX"),
        .executableTarget(name: "WCGDingTalk", dependencies: ["WCGAX"]),
        .executableTarget(name: "WCGTransfer", dependencies: ["WCGAX"]),
        .executableTarget(
            name: "WCGAgentCLI",
            path: "Sources/WCGAgentCLI"
        ),
        .executableTarget(
            name: "WCGApp",
            path: "Sources/WCGApp"
        ),
        .testTarget(
            name: "WCGAppTests",
            dependencies: ["WCGApp", "WCGAX"],
            path: "Tests/WCGAppTests"
        )
    ]
)
