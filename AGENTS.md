# AGENTS.md

本文件给 Codex 和其他自动化 agent 使用。修改 WCG（WeComCatch GUI）时必须先读本文件，再读当前任务相关源码和文档。

## 项目定位

WCG（WeComCatch GUI）是本地优先的 macOS 企业微信文本归档、筛选与受控操作工具，也是唯一继续开发的 WeComCatch 主线。WCL（WeComCatch Legacy）独立保留历史 OpenClaw 能力，不属于本仓库的开发范围。WCG 的归档主链只读取企业微信客户端已经加载的会话与消息，整理为本地 SQLite、JSONL、Markdown 和 Student Track 本地中转包。经用户一次授权后，独立的操作层可以把草稿填入已经严格校验的现有会话。

它不是企微机器人，也不是自动消息发送器。任何实现都必须保持：

- 不破解、注入或读取企业微信内部数据库。
- 归档扫描不下载附件。仅在用户独立启用 `attachment-fetch-v1` 后，由显式指定会话范围的收集任务在客户端核对附件并按需获取，禁止全局自动下载或从聊天正文执行链接。
- `draft-fill-v1` 只允许在一次持久授权后填入空白输入框；不得覆盖已有草稿。
- 不发送消息、不点击发送、不模拟回车、不点赞、不回复、不发起通话。
- 除已授权的草稿填入外，不操作可能通知客户、家长、同事或学生的控件。
- 默认只监听 `127.0.0.1`。

## 关键边界

### 真实数据

- 真实业务数据默认在 `runtime/`、`gui.sqlite3`、`archive.sqlite3`、`config.local.json`、`local-backups/` 和用户配置路径中。
- 测试不得写入真实 WCG 数据库、真实 Student Track 数据库、真实 Keychain、真实企业微信或真实模型服务。
- 不要提交聊天正文、学生/家长真实姓名、会话 ID、消息 ID、绝对个人路径、密钥、模型原始输出或真实数据库副本。
- 日志与测试 fixture 只能使用虚构数据或安全错误码。

### Git 与仓库

- WCG 是独立仓库，不属于 Student Track 仓库。
- 不要把 WCG 源码复制进 Student Track。
- 不要把 `runtime/`、`build/`、`local-backups/`、`config.local.json` 或聊天数据纳入 Git。
- 版本号需要统一更新 Python 包、FastAPI/应用版本与版本一致性测试；旧 React/Vite WebUI 已从仓库删除，历史只通过 Git 提交与 tag 查阅，不得恢复为活动源码。

### Student Track 集成

当前主边界是本地文件中转协议 `wcc.student-track-file.v1`：

```text
<exchange-root>/v1/packages/<source-id>/<package-id>.json
<exchange-root>/v1/packages/<source-id>/<package-id>.sha256
<exchange-root>/v1/receipts/<source-id>/<package-id>/<receipt-id>.json
```

- 默认中转根目录是 `~/Library/Application Support/WCC Student Track Exchange`。
- `WECOMCATCH_ST_EXCHANGE_ROOT` 可覆盖中转根目录。
- WCG 只写 `packages`，Student Track 只写 `receipts`。
- JSON 先写临时文件并原子重命名，`.sha256` 最后写，作为包完成标记。
- 包不可变；同一 `packageId` 不同哈希是冲突，不要覆盖。
- 包内不得包含 Student Track 学生 ID、课次、评分、标签、正式沟通记录或业务判断。
- Student Track 负责学生匹配、业务筛选、课次绑定、二次 LLM 提取和教师复核。
- 旧回环 API 只作为兼容回退，不要把它重新变成默认主链。

### 跨仓库协议治理

WCG 与 Student Track 的跨仓库契约以独立的 `student-track-wcg-protocols` 仓库为唯一规范来源。
涉及跨仓 JSON、HTTP、交换目录、哈希、错误码、能力、授权、no-send 或发布顺序的 Feature，
必须先在协议仓库建立并接受 Issue/RFC，再在本仓库实现。`docs/contracts/` 中已登记的 Schema
与示例是生成快照，不得在 WCG 内单独编辑；边界和同步方式见 `docs/contracts/README.md`。

## 架构与工作流

GUI 主链分三层：

1. 确定性初筛：按消息水位扫描归档，结合 Student Track 花名册、已确认会话映射和确定性规则建队列，不调用模型。
2. LLM 筛选：只消费已有队列，将中高反馈价值片段发布到本地中转包。模型输入必须使用 `M001`、`M002` 等短引用，服务端验证后再恢复真实消息 ID。
3. 人工处理例外：处理重名、无法匹配、模型失败、投递失败和需要教师判断的项目。

不要让 LLM 阶段反向扫描新消息。不要让 Dashboard、摘要、日报或普通页面加载自动调用模型。

批量增量摘要、日报、周报是附加工具，不参与候选消息包筛选或 ST 转交契约。

受控操作层不属于上述主链。企微文字草稿能力是 `draft-fill-v1`，与附件补抓、钉钉授权互相独立。用户首次启用时确认一次，之后单次填入不再重复确认。每次操作仍必须独占企微控制面、重新定位并校验目标；同名会话必须拒绝自动猜测，只能由教师先在企微显式选中目标后重新校验当前会话；已有输入框内容必须拒绝覆盖，而且原生 helper 不得包含发送动作。未来新增发送、回复、批量动作或 ST 命令接口时，必须使用新的能力版本和独立授权，不能继承 `draft-fill-v1`。

现有 `wcc.student-track-file.v1` 仍是不可变的数据交付协议，不要为了动作命令改变它。未来 ST 到 WCG 的动作控制面应另建契约和状态机。

## 安全实现规则

- UI、API 和 CLI 中的危险操作必须可解释、可停止、可恢复。
- 操作授权必须按能力版本保存；新增高风险能力不得复用低风险能力的旧授权。
- 草稿正文只经请求内存和原生 helper 的 stdin 传递，不得进入进程参数、运行日志或诊断文件。
- 单条候选错误应隔离后继续；认证、服务不可用、模型配置错误、未知协议错误应停止整批并保留队列。
- 同一数据库同一类长任务只能运行一个；重复启动应返回现有任务或明确拒绝。
- 停止任务不得删除队列或已完成结果。
- 跨页状态应从后端任务或保存的检查点恢复，不因页面切换而丢。
- 模型输出必须按结构校验；未知短编号、伪造证据、重复编号或越界编号必须拒绝。
- 任何日志不得包含聊天正文、学生姓名、会话标题、消息 ID、密钥、模型原文或内部堆栈。

## 开发方式

- 优先沿用现有 CLI、FastAPI、SQLite、SwiftUI 和状态机模式。React/Vite WebUI 已移出当前源码树，不得重新接回运行链。
- 修改前先用 `rg` 找到现有实现，不要凭记忆新增第二套流程。
- 不为整理目录而大规模搬文件；只迁移当前任务实际接管的职责。
- 涉及 WCG 与 ST 的契约时，先更新契约、示例和测试，再改调用方。
- 涉及真实数据路径或外部服务时，优先用环境变量和配置软编码。
- 不要引入大型框架或全局状态库，除非用户已经明确批准。

## 高危改动清单（agent 不得未经用户显式确认就改）

下列改动看似局部，实际跨进程 / 跨机器 / 跨项目生效；agent 默认不应主动提议或执行。

- 中转协议包结构（`wcc.student-track-file.v1`）：文件名、字段名、原子写顺序、`.sha256` 触发时机。ST 端按 v1 解析，改动必须先更新 `docs/ARCHITECTURE.md` + 测试 + README 契约章节。
- `bin/wecomcatch` wrapper 与 `Makefile` 公共目标：用户脚本依赖的入口；改路径解析或默认 Python 会破坏既有工作流。
- `native/*.m` 与 `accessibility.py` 桥接：clang flags / AX API 调用路径本地能跑不等于任意 macOS 版本都跑；改前必须实跑 `make doctor` 与全表扫描。
- `database.py` 的 schema 迁移代码：从旧 `conversations` 表的迁移是单向的，删了无法回退；不是 dead code。
- 公开 CLI 命令列表（README 第 126 行起的 10 个）：增删改名都破坏用户脚本与文档契约。
- `config.example.json` 字段名 / 默认值：等同于改用户配置 schema；`source_profile.id` 等字段被中转包和 ST 持久化使用。

## 严禁 agent 主动做的清理

- 删除 legacy / compat / migration 代码，除非有对应测试覆盖且用户在本次会话里显式同意。
- 删除被 LLM 或 Playwright 间接 import 的入口，即便被静态分析标为 unused。
- 改 git tag 名 / 改写 git 历史 / force push。
- 精简 `.gitignore` 已有条目。
- 改 wrapper 的 `PROJECT_ROOT` 解析逻辑、`PYTHONPATH` 默认值、Python 版本下限。
- 把"内部未公开的 CLI 子命令"或"低层扫描函数"重新暴露成公开命令或新开 API 路由。

## 测试策略

用户非常在意节省 Codex 额度。开发中优先跑定向测试，避免重复重型测试和频繁轮询。

常用轻量检查：

```bash
make test
make lint
make privacy
make precommit-run
cd web && npm run build
```

按风险选择测试：

- 纯 Python 逻辑：跑对应 `pytest` 文件或 `make test`。
- SwiftUI 类型或构建：跑 `swift build --package-path macos`。
- GUI 主流程：优先跑相关 XCTest 与一条全合成 API 主流程烟测，不重复跑全部 UI 状态。
- 中转协议：跑 handoff/contract 相关测试，并用合成数据验证 schema。

测试必须使用临时数据库、假 LLM、假 Student Track 和虚构学生。需要真实环境烟测时，必须先用 SQLite backup API 创建副本，并记录真实数据库 SHA-256、大小和修改时间；烟测不得连接真实模型或真实 ST 写入接口。

## 提交流程（CI 与本地钩子）

本节不是写给人看的备忘，是写给 agent 看的边界。修改本仓库前请通读。

仓库长期是单人开发、闭源私有、macOS 单平台。CI（`.github/workflows/ci.yml`）用 `macos-latest`，push 到 `main` / 任意 PR / `workflow_dispatch` 触发，固定跑 ruff + Python tests + 隐私门控 + SwiftUI tests。**不要建议新增任何 GitHub Action 第三方 step、dependabot、gitleaks、PR template、CODEOWNERS、coverage 报告、SBOM 之类的扩展**——这些都在前序讨论中按"可维护性 / 成本 / 边际效应"三原则明确否决过。

pre-commit 钩子（`.pre-commit-config.yaml`，安装 `make hooks`）每次 commit 跑：

- `scripts/check_privacy.py --staged`：拦截敏感路径与敏感内容。
- `ruff check --fix` + `ruff format`：Python lint 自动修复与格式化。
- `prettier`：仅作用于当前 Markdown 文档；已从仓库删除的旧 WebUI 不属于格式化范围。
- 标准小工具：`check-yaml` / `check-toml` / `check-json` / `end-of-file-fixer` / `trailing-whitespace` / `mixed-line-ending`。

修改约定（无论由谁改，都按此执行）：

- 放宽 `scripts/check_privacy.py` 中任何规则前，在脚本顶部注释里写明原因，不要默默通过。
- 新增 `pyproject.toml` 中的 dev 依赖前，在本节追加该依赖的用途；不要悄悄 `pip install` 一个工具就进 commit。
- `pyproject.toml` 的 `app` extra 只包含 PyInstaller，用于把 API-only FastAPI 后端放入 SwiftUI `.app`；普通运行和测试不依赖它。
- 新检查先放进 `make ci-local` 验证收益、稳定后再考虑晋升到 CI 或 pre-commit；默认单检查 < 30s。
- `make release-check` 是发布专用重型闸门：在 `ci-local` 之外运行 Swift tests、假企微安全烟测、一次 `.app` 构建、跨仓协议 conformance，并把证据绑定到实际 tag、产品 checkout 与制品。beta 可显式保留 `Manual acceptance: pending`，正式版必须完成版本化人工使用签收；不得放入日常 CI 或 pre-commit。
- 修改本节列出的任何文件（CI / pre-commit / Makefile / privacy 脚本）时，同步检查本节是否需要更新；**不允许**文档与代码漂移。

## 发布前闸门

发布或打 tag 前至少确认：

- Git 工作区干净，分支和远端状态清楚。
- 真实 `archive.sqlite3`、`gui.sqlite3` 和相关 ST 数据库没有被测试修改。
- Python 测试、SwiftUI 构建和本次改动相关的合成主流程测试通过。
- 版本号一致。
- 文档、协议和默认环境变量说明同步。
- 没有 high/critical 依赖告警或未处理隐私泄露。
- WCG 与推荐 Student Track 版本能配合运行。

## 文档入口

- `README.md`：项目定位、快速开始、安全边界和主工作流。
- `docs/ARCHITECTURE.md`：架构、流水线和数据政策。
- `docs/OPERATIONS.md`：日常运行、GUI、中转目录和故障处理。
- `docs/TESTING.md`：测试分层与发布前烟测。
- `docs/DATA_MODEL.md`：核心数据模型。
