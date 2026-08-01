# WCG SwiftUI 开发者预览

本目录是连接已运行 FastAPI 的 macOS 原生界面，不嵌入 Python，也不负责启动或发送企业微信消息。

```bash
make gui
cd macos
swift test
swift run WCGApp
```

预览只使用 `127.0.0.1:3210`；测试必须使用临时数据库、假模型和假 Student Track。

隔离烟测可将后端放在其他 loopback 端口，SwiftUI 只接受本机地址：

```bash
WCG_API_BASE_URL=http://127.0.0.1:3211 swift run WCGApp
```

构建本地开发版 `.app`（默认使用 ad-hoc 签名，不会访问真实企业微信或发送消息）：

```bash
macos/scripts/build_app.sh
codesign --verify --deep --strict build/wcg-app/WCGApp.app
```

需要分发签名时显式提供本机已有的 Developer ID 身份：

```bash
CODESIGN_IDENTITY="Developer ID Application: Example (TEAMID)" macos/scripts/build_app.sh
```

脚本不会替用户申请证书、访问 Keychain 或执行公证；正式分发仍需在具备 Apple
开发者证书和公证凭据的机器上完成单独的 notarization 流程。
