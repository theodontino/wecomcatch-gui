# WCG SwiftUI 开发者预览

本目录是连接已运行 FastAPI 的 macOS 原生界面，不嵌入 Python，也不负责启动或发送企业微信消息。

```bash
make gui
cd macos
swift test
swift run WCGApp
```

预览只使用 `127.0.0.1:3210`；测试必须使用临时数据库、假模型和假 Student Track。

同步页提供“快速增量”和“完整概览”两档。快速档只读取企微侧栏前缀并显示
`50 → 100 → 150 → 200` 的观察范围；完整档执行全表覆盖校验。首次建库必须先完成
完整档，页面会显示程序推荐的原因。顶部“立即同步”使用推荐档位，用户可在非强制建议下
手动覆盖。

隔离烟测可将后端放在其他 loopback 端口，SwiftUI 只接受本机地址：

```bash
WCG_API_BASE_URL=http://127.0.0.1:3211 swift run WCGApp
```

构建本地开发版 `.app`（默认使用 ad-hoc 签名，不会访问真实企业微信或发送消息）：

```bash
macos/scripts/build_app.sh
codesign --verify --deep --strict build/wcg-app/WCGApp.app
```

该脚本会在打包阶段编译五个原生 Accessibility helper，复制到
`WCGApp.app/Contents/Library/Helpers`，为每个 helper 设置固定签名标识，然后再签名外层
App。版本号写入 `CFBundleShortVersionString`、`CFBundleVersion` 和 `WCGFullVersion`，
编译时间以 UTC ISO-8601 写入 `WCGBuildTime`，并在“关于”页显示。发布包运行时不会在
`~/Library/Caches/WCG/build` 重新编译 helper。

需要复现同一份构建元数据时，可显式设置 `WCG_BUILD_TIME=2026-08-11T08:30:00Z`；
未设置时优先使用 `SOURCE_DATE_EPOCH`，否则记录打包开始时的 UTC 时间。

ad-hoc 签名只适合本机烟测：每次重新打包后，macOS 可能要求删除“辅助功能”中的旧
WCG 条目并重新添加当前 App。需要让授权在正式升级间稳定，必须始终使用同一个
Developer ID 身份；不能在 ad-hoc 与 Developer ID 包之间来回覆盖。

需要分发签名时显式提供本机已有的 Developer ID 身份：

```bash
CODESIGN_IDENTITY="Developer ID Application: Example (TEAMID)" macos/scripts/build_app.sh
```

脚本不会替用户申请证书、访问 Keychain 或执行公证；正式分发仍需在具备 Apple
开发者证书和公证凭据的机器上完成单独的 notarization 流程。
