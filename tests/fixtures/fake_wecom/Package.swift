// swift-tools-version: 5.9

import PackageDescription

let package = Package(
    name: "WCGFakeWeCom",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "WCGFakeWeCom", targets: ["WCGFakeWeCom"])],
    targets: [.executableTarget(name: "WCGFakeWeCom")]
)
