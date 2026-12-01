# WCG 测试策略

## 原则

测试预算优先保护会造成真实数据损坏、错误投递或无法发布的路径。普通开发不追求视口、页面和错误组合的穷举；每新增一项测试，都必须能拦住一个明确的高风险回归。

所有自动测试必须使用临时 archive/gui SQLite、假 LLM、假 Student Track、临时中转目录和虚构姓名。不得连接真实企业微信、真实 Keychain、真实模型、真实 ST 写接口或仓库 `runtime/`。

## 五个核心闸门

### 1. Python 状态机

```bash
make test
```

重点覆盖：扫描水位、双档侧栏扫描、扫描推荐矩阵、结构化模型输出、handoff v1 原子写入与不可变性、回执/修订谱系、草稿一次授权、草稿会话匹配的 50/150/250 有界重试、未读恢复独立授权、同名会话拒绝猜测、已有草稿拒绝覆盖和 `messageSent=false`。

双档扫描的最小合成回归应断言：稳定尾部在 50 行停止；变化尾部依次扩大到
100/150/200；同数量重排或候选身份缺失时不写观察；前缀不连续时不写观察；未观察行保持原状态；
全表扫描在 90% 原始覆盖时建立基线、低于 90% 时拒绝；已成功归档且 30 天内连续 5 次未出现的
会话转为可恢复的 `archived_only`，重新出现后恢复 pending；
首次快速请求返回 `full_scan_required`；任务结果显示“本次观察行数 / 企微总行数”，达到
200 行上限后给出完整扫描建议。测试不得连接真实
企业微信或把真实归档库作为 fixture。

### 2. SwiftUI 类型与关键 API 契约

开发中优先只跑增量编译：

```bash
swift build --package-path macos
```

改动 APIClient、草稿安全逻辑、后端生命周期或导航时，再运行：

```bash
swift test --package-path macos
```

XCTest 使用 `URLProtocol` 合成响应，不连接本机真实后端。扫描模式测试必须断言：仅
`fullRequired=true` 会禁用快速扫描；`recommendedMode=full` 与任何非强制原因不得阻止用户
选择快速模式；建议暂不可用时也保留快速按钮，由后端执行首次基线校验。任务状态测试还应
覆盖 SSE 静默后的单次重连与快照校准，以及每完成 1 个归档目标、失败数变化、阶段变化或
进入终态时的事件驱动会话列表刷新；同步任务还必须持久化并展示本轮未读恢复的实际启用状态。
草稿测试至少断言请求正文不含发送字段、响应必须明确
`messageSent=false`、结构化
安全错误保留 `code/scope/retryable`，250 行 expanded 匹配和搜索单选过滤不改变 no-send 边界。

草稿工作区回归还应覆盖：切页保留导入包和逐条结果、取消或失败的导入保留原包、
停止后续填不重复已完成条目、停止后不再自动重试，以及系统错误停批与单条错误继续的区别。
后端用临时库和假企微验证：唯一会话重排行号后仍能填入；被排除的旧映射不造成预览和填写结论不一致。

### 3. API-only 边界

FastAPI 根路径必须为 404，`/api/v1/overview` 必须可用。仓库不得重新出现活动 `web/` 或 `legacy/webui/`；历史 WebUI 只存在于 Git 历史，不进入 CI 构建/测试、格式化、运行或打包链。

### 4. 打包主流程烟测

发布前只构建一次：

```bash
./macos/scripts/build_app.sh
```

对包内 `Contents/Resources/Backend/WCGBackend` 使用 `/private/tmp` 下的空运行目录启动一次，并验证：

- 只监听 `127.0.0.1:3210`；
- `/api/v1/overview` 返回 200 与 `no_outbound_communication`；
- `/` 返回 404；
- config.example、SQLite 初始化和 FastAPI 路由在 PyInstaller 环境可用；
- `Contents/Library/Helpers` 包含 `axdump`、`axnavigate`、`axscrollmessages`、
  `axvisiblemessages`、`axdraft`，均可执行且有固定签名标识；
- 包内后端设置 `WECOMCATCH_NATIVE_HELPER_DIR` 后只解析上述内置 helper，缺失时明确失败，
  不得回退到 `~/Library/Caches/WCG/build` 动态编译；
- `.app` 通过 `codesign --verify --deep --strict`。
- `Contents/Info.plist` 同时包含 `WCGFullVersion`、`CFBundleVersion` 和 UTC 的
  `WCGBuildTime`；“关于”页显示同一组版本/编译元数据。

烟测结束后停止自己启动的进程并删除临时目录。不要启动真实同步、模型、ST 刷新或草稿填入。

### 5. 假企微安全烟测

开发过程中仅在草稿/Accessibility 桥接发生变化时单独运行；`make release-check` 会在每个发布候选上再跑一次：

```bash
tests/fixtures/fake_wecom/run_smoke.sh
```

`WCGFakeWeCom` 只有虚构会话、合成未读标记和空白输入框，没有发送按钮、回车发送、网络或持久化。必须验证首次填入、已有草稿拒绝、错误会话拒绝、选中后清除未读、精确恢复未读，以及所有结果均为 `communication_action=false` / `message_sent=false`。修改 `native/*.m` 前仍须显式确认，并额外运行 `make doctor` 与全表扫描。只修改 helper 的选择或打包路径时，不读取真实企微；运行 `tests/test_native_helpers.py` 与假企微烟测即可验证桥接边界。

## 合成主流程

一条高价值 API 集成场景应覆盖：

```text
虚构消息
  → 花名册门控
  → LLM 筛选
  → ready_delivery / pending_alignment / needs_triage / archived_only
  → 人工恢复
  → 不可变 handoff 包与 receipt
```

固定断言唯一姓名、同名学生、低价值回复、模型一次失败和 handoff 写入失败。一个失败片段必须与整批隔离；认证、服务不可用或未知协议错误必须停止整批并保留队列。

## 运行档位

提交前按改动选择，不机械全跑：

- 纯 Python：定向 unittest 或 `make test`。
- 纯 SwiftUI 页面：`swift build --package-path macos`。
- API/状态机跨层：相关 Python 测试 + 相关 XCTest。
- 启动、路径、打包：一次 `.app` 打包主流程烟测。
- 原生 AX：假企微烟测；真实企微只做显式批准的专门测试会话。

CI 固定在项目声明的最低 Python 3.9 上运行 lint/tests/privacy，并运行
`swift test --package-path macos`。最低版本、Ruff `py39` 目标和 CI 解释器由版本一致性测试
共同约束。发布前再运行打包烟测；不要恢复历史 Playwright 多视口矩阵，也不要连续重复
相同重型测试。

发布候选使用 `make release-check`，在日常 `ci-local` 之外只构建一次 `.app`、运行 Swift tests、
调用协议仓库的 snapshot/conformance，并按版本口径验证版本化发布记录。该重型目标不进入
日常 CI 或 pre-commit；当前版本要求的证据未完成时它必须在最后一步失败。

`0.8.0-beta.1` 与 `0.8.0` 使用不同证据口径。beta 可以在自动门禁和候选制品通过后继续进行
真实日常使用，但未完成项目必须保持未勾选，Release 必须是 prerelease；正式版要求七个实际
使用阶段全部签收。`scripts/check_release_record.py` 按版本号中的连字符识别 prerelease；beta
记录必须显式写 `Manual acceptance: pending` 或 `complete`，其中 `pending` 只是允许诚实保留
真实使用空项，不代表验收完成。正式版仍会因任一未勾选项而停止，不能为了放行而虚假勾选。

GitHub prerelease workflow 不代替本地跨仓验证：它只接受已有 prerelease tag 的精确提交，在
macOS 上重跑核心门禁、Swift tests、ad-hoc `.app` 构建和 packaged smoke，并校验同版本
evidence 后上传 ZIP。正式 tag 会被拒绝；正式稳定包必须在持有连续 Developer ID 身份的可信
Mac 上构建。
协议 snapshot/conformance 需要相邻协议仓与 Student Track checkout，继续由本地
`make release-check` 和签收记录证明，不向 workflow 增加跨仓 PAT。
checker 还会核对证据文件名、项目版本、实际 tag/HEAD、`.app` 内版本和签名类别；本地完整
检查会把记录中的 Student Track 与协议仓完整提交绑定到相邻的干净 checkout。正式版另要求
协议仓兼容矩阵已登记三个既有协议面，以及实际 App 的 Developer ID Team ID 与记录一致。

## 真实数据核对

必须进行真实环境只读烟测时，先用 SQLite backup API 创建副本，并记录真实数据库的 SHA-256、大小、修改时间和核心行数。测试只指向副本，模型和 ST 仍使用假服务。结束后重新核对真实 archive 字节级不变；真实 `gui.sqlite3`、Keychain、企业微信草稿和中转目录不得被自动测试写入。


## 会话证据检索回归

定向运行 `test_evidence_browser.py`、Swift `EvidenceWorkspaceTests`，并结合已有 APIClient、AppModel、UIStateLogic、ModelDecoding 与 DraftWorkspace 回归。

新增合成案例覆盖：589 个会话中首批 250 个只含 36 个匹配、全库含 70 个；321 条消息中命中位于第 311 条；分页无丢失和重复；字面正文搜索；日期两端包含、带时区的日历日期、空日期与非法范围；未知方向不被改写；重复点击、取消、迟到响应、空结果、同条件刷新与改变条件后定位。

真实归档验收只能使用 SQLite backup 创建的副本，并在前后核对原库大小、修改时间和摘要。GUI 路径为搜索 → 打开命中 → 完整上下文 → 切换工作台 → 返回会话证据；另测无结果及同日起止筛选。不要为该验收开启同步、方向修复、云模型实验工具或企微会话。

## Agent 与 UI 共用证据流程

定向运行 test_evidence_browser、test_agent_client、test_gui_api，以及 Swift 的 EvidenceWorkspace、APIClient、AppModel、BackendProcessController 等相关回归。合成集成案例验证共享服务、HTTP API 与 CLI 的 packet 数据一致，且只读读取不修改归档文件。

打包验收必须在复制后的交付 app 上严格核验签名，再执行其内置 wcg-agent capabilities 与帮助；CLI 包装采用 Mach-O，避免 shell 脚本的扩展属性签名随复制丢失。真实 Mac 上验证 UI 导出的 Markdown 与 CLI packet.markdown 完全一致；退出再打开预览 app，确认预览端口身份及强制副本路径，最后核验真实数据库未变。
