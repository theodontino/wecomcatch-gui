# WeComCatch

WeComCatch 是一个本地优先的 macOS 企业微信文本归档工具。它通过 Accessibility
读取企业微信客户端已经加载的会话和聊天文本，整理为 SQLite、JSONL 和 Markdown。

当前稳定版本为 **0.4.0**；与 Student Track 0.23.0 的业务交付使用固定的
`wcc.student-track-file.v1` handoff 文件协议。兼容性与发布文档见
[docs/RELEASES.md](docs/RELEASES.md)。

它不会破解企业微信数据库、下载附件、注入进程或发送消息。

## 安全边界

`safety_mode` 固定为 `no_outbound_communication`。程序只允许滚动现有列表、
选择已有会话和读取聊天内容，禁止：

- 发送消息或在输入框中键入文本
- 发起新会话、语音或视频通话
- 添加联系人、回复、点赞或表情回应
- 操作任何可能通知客户或同事的控件

切换已有会话可能改变已读状态，这一点无法保证恢复。锁屏或休眠会使 macOS
Accessibility 暂时失效，长任务运行期间应保持电脑解锁。扫描和归档期间不要缩放、
最小化企业微信窗口或拖动侧栏宽度；扫描检测到尺寸变化会安全中止且不写入本轮结果。
程序默认在扫描和整批归档前把主窗口临时调整为 `1200×800`，任务结束后恢复原尺寸；
不会改变窗口位置。

## 唯一归档流程

首次初始化和以后每次增量同步都使用同一条命令：

```bash
./bin/wecomcatch sync-start
```

它严格执行：

1. 从企业微信侧栏底部滚到顶部，只读取每一屏真实可见的会话。新消息把会话移到
   顶部时仍会在本轮后段被扫描到。
2. 把侧栏时间立即解析为 `Asia/Shanghai` 绝对时间，写入
   `conversation_observations.observed_message_at`。
3. 新会话直接进入本轮任务集。
4. 已归档会话将最新绝对时间与上次成功归档时固化的
   `last_observed_message_at` 比较。
5. 只把绝对时间前进的会话加入任务；时间精度不足时，预览变化和未读提示作为
   防漏辅助信号。
6. 上一轮因锁屏等原因未完成的目标会续入本轮，但无关的历史 `pending` 不会混入。
7. 后台只归档这组目标 ID，成功后更新下一次比较基线。

归档会重新读取该会话当前可加载的历史，再通过消息序列合并去重。附件不下载，
只保留文本占位符。

## 快速开始

```bash
cd /path/to/wecomcatch
./bin/wecomcatch init
./bin/wecomcatch doctor
./bin/wecomcatch sync-start
./bin/wecomcatch sync-status
```

独立 GUI 首次安装与启动：

```bash
make gui-install
./bin/wecomcatch gui
```

GUI 只监听 `127.0.0.1:3210`，前端与 FastAPI 后端同源提供。所有写操作都要求
精确 Origin 和 CSRF cookie/header 配对；伪造转发来源和非回环客户端会被拒绝。
GUI 任务进度由 `/api/v1/events` 的 Server-Sent Events 提供。

WCC GUI 的主链明确分为三层。第一层“确定性初筛”沿消息水位完整扫描归档，只使用
当前 StudentTrack 花名册、已确认会话映射和确定性规则建立队列，不调用模型。
第二层“LLM 入库”只消费已经建立的队列：`/api/v1/triage/run` 使用所选轻量模型把
消息段分成学生相关、其他重要、低价值或不确定，并将可用于反馈的结果原子发布为
handoff 文件。第三层只人工处理重名、无法匹配、模型未判定和单条发布失败的例外。
三层各自保存水位或检查点，可单独停止和恢复；LLM 入库不会反向
扫描新消息。模型输入使用 `M001`、`M002` 等短引用，校验通过后才由 WCC 恢复真实
消息 ID，避免模型抄写长 ID 造成错误。单条候选错误会隔离后继续处理；认证、服务
不可用或未知协议错误会停止整批并完整保留剩余队列。

底层消息仍由 `/api/v1/message-packages` 按会话和 `Asia/Shanghai` 时间切段，只排除
撤回、空正文、无正文占位和明确噪声；有正文的系统通知会保留。只有学习进步、具体
困难、学习习惯、学习方法、学习信心、家长关切、反馈偏好、教师承诺和直接影响学习
的临时背景，才允许进入 StudentTrack 课后反馈链路；
收悉、排课、缴费、接送、普通请假和文件通知仍留在 WCC 本地归档。分流只保留支撑
该事实的最小消息 ID，并只允许按 StudentTrack 目录中的唯一精确姓名自动对齐。
重名、简称或无法对齐的信息留在 WCC 人工队列，绝不由模型猜测身份。

具有中高反馈价值的消息段由“LLM 筛选”发布为
`wcc.student-track-file.v1` 本地文件包。WCC 不在包内写 Student Track 学生 ID、
课次、评分或业务记录；Student Track 从中立中转目录独立读取、重新匹配学生、提取
沟通事实和证据，教师选择实际课次并确认后才正式入库。原
候选批次 HTTP 与手工 JSON 适配器已经移除。`source_profile` 可为每个账号或数据源
配置稳定 ID，不同运行档案的水位不可混用。

“批量增量摘要”是附加工具，不参与候选消息包筛选或交付契约。它可筛选并选择最多
50 个已归档会话。每个会话保存最后处理消息
序号、累计消息指纹、摘要版本和精确证据；没有新增消息时跳过，历史消息或摘要版本
变化时要求重建。首次建立水位可指定起始日期，影响预览会显示消息数、重建原因和
预计模型调用次数，单个会话超过 20 次调用时必须缩小时间范围。批任务按会话隔离
失败，并可重新选择失败项。

日报和周报同样是附加工具：不再次调用模型，而是按 `Asia/Shanghai` 聚合增量摘要
片段。摘要分块不跨本地自然日，报表保留摘要版本与来源消息 ID，可同时导出
Markdown 和 JSON。

辅助功能授权位置：

```text
系统设置 > 隐私与安全性 > 辅助功能
```

权限必须授予实际运行命令的 App，例如 Terminal、Codex 或 OpenClaw。

## 项目路径配置

仓库内运行时无需配置，wrapper 会根据自身位置找到项目根目录。若 Skill 与 WeComCatch 源码分开放置，可使用以下任一方式覆盖：

```bash
export WECOMCATCH_PROJECT_ROOT="/absolute/path/to/wecomcatch"
```

或在 `$HOME/.config/wecomcatch/project-root` 写入一行绝对路径。也可以用 `WECOMCATCH_PROJECT_ROOT_FILE` 指定另一个路径文件。优先级为环境变量、路径文件、wrapper 相对目录。路径文件只是纯文本路径，不执行 shell 内容。

## 指令

公开指令只有 10 个：

- `init`：初始化目录和数据库结构。
- `doctor`：检查企业微信进程、依赖和 Accessibility 权限。
- `sync-start`：执行全表扫描、绝对时间比较，并后台归档本轮目标；已有任务运行时不会重复启动。
- `sync-status`：查看当前任务、预计剩余时间和下一步决策。
- `export`：导出所有已完成会话的 JSONL 和 Markdown。
- `summarize ID`：调用 OpenClaw 总结一个已导出的会话，不使用 `--deliver`。
- `repair-time`：维护命令，回修缺失的消息绝对时间。
- `status`：查看会话和消息统计。
- `pipeline-log`：输出不含聊天正文和学生/会话标识的流水线运行与事件日志。
- `gui`：在回环地址启动独立本机 GUI；`--no-browser` 禁止自动打开浏览器。

低层选行、滚动、局部扫描和批量归档函数仍保留为内部实现，不再暴露为公开
CLI，避免人或 agent 绕过全表差异流程。

## 任务监控

`sync-start` 返回后台任务后，每隔 `job_monitor.poll_seconds` 执行：

```bash
./bin/wecomcatch sync-status
```

- `continue_waiting_and_poll`：继续等待，不要重复启动。
- `run_export_next`：本轮完成，执行 `export`。
- `review_failures_before_restart`：检查失败；电脑已解锁后再次运行 `sync-start`，只续跑未完成目标。
- `review_incomplete_batch_before_restart`：进程异常退出，先检查报告再续跑。

## 数据模型

- `conversation_registry`：稳定的本地会话标识。
- `conversation_observations`：每次全表扫描的不可变观测，包含原始侧栏时间、
  `observed_message_at` 和时间精度。
- `conversation_archive_log`：归档状态变化，以及成功归档时固化的绝对时间基线。
- `messages`：归一化消息，`sent_at` 使用带 `+08:00` 偏移的 ISO 8601 时间。

全新数据库不会创建旧 `conversations` 表。无法可靠识别的时间保持为空，不会猜测。

运行文件位于 `runtime/`，编译缓存位于 `build/`，隔离备份位于
`local-backups/`。

WCC 的消息包契约只做通用消息整理；语义初筛层只读取本地缓存的 StudentTrack
最小目录做唯一精确姓名对齐。只有用户点击“更新花名册”时才访问认证只读 API；
快照超过 24 小时提示更新，超过 7 天只阻止建立新队列。StudentTrack 仍负责业务
提取、证据校验、教师复核，以及沟通记录、学生画像、可追溯证据和 AI 反馈。旧目录
映射和提取候选表仅作为冻结历史数据保留，继续纳入隐私导出和删除。

WCC 支持多个命名 OpenAI-compatible 配置，分别分配给语义初筛和附加摘要。每个
配置的密钥使用独立 macOS Keychain 项；本机和云端配置会明确标识。语义初筛先使用
指定主模型并进行一次针对性纠错；若仍失败且已配置启用的云端档案，最多调用一个
云端备用模型一次。工作台会提示该数据边界，安全日志记录实际模型标识。最终失败的
消息段进入不确定队列，不会静默丢弃。

结构化模型调用优先使用严格 JSON Schema，并兼容只支持旧 `json_object` 的服务。
推理强度默认关闭，适合 LM Studio 等本机初筛服务；设置页可改为自动、低、中或高。
回环地址允许无密钥运行，远端模型仍必须从 macOS Keychain 读取凭据。

设置页可配置附加摘要数据的保留天数。隐私导出不包含 Keychain 密钥。删除入口要求
输入 `DELETE`，清理摘要、报表和过渡期兼容数据，但保留原始消息归档与 WCC 设置。

GUI 主流水线会在独立 `gui.sqlite3` 中记录隐私安全的批次和事件日志。日志只保留
门控、初筛、重试、人工对齐和 ST 投递的数量、结果、耗时、模型标识及安全错误码，
不保存聊天正文、学生姓名、会话 ID、消息 ID、密钥或模型原始输出。Agent 可运行：

```bash
./bin/wecomcatch pipeline-log --runs 20 --events 100
```

已完成或失败的日志默认保留 180 天；设置页明确执行 `DELETE` 清理复核数据时也会
删除这些日志。

## 会话过滤

过滤规则可在 GUI 设置页调整，也保存在 `config.local.json`。稳定会话 ID 优先，标题
正则作为辅助；黑名单优先于白名单：

```json
{
  "conversation_filter": {
    "enabled": true,
    "mode": "all_except_denylist",
    "allow_conversation_ids": [],
    "deny_conversation_ids": [],
    "include_title_patterns": [],
    "exclude_title_patterns": ["^(每日消息|每日新闻|系统消息|行业资讯|学员联系)$"],
    "exclude_subtitle_patterns": []
  }
}
```

修改规则后直接运行下一次 `sync-start`，全表扫描会重新计算过滤状态。

全表扫描会根据可见行数动态计算重叠滚动步长，聚合完成后只写库一次。原始行覆盖率
低于 50%、窗口尺寸变化或可见会话表消失时，本轮直接失败，不会把覆盖不足的扫描当作成功。
完整侧栏扫描在一个受控原生进程内完成：只定位一次窗口、会话表和滚动条，再逐屏
读取真实可见行，保留至少两行重叠并恢复原滚动位置。开发机 519 行基线从约 16 秒
降至 7.245 秒，优化前后的 516 个候选会话 ID 完全一致。

窗口标准化也通过 `config.local.json` 配置：

```json
{
  "window_normalization": {
    "enabled": true,
    "width": 1200,
    "height": 800,
    "restore_after_task": true
  }
}
```

## OpenClaw

项目 skill 位于 `skills/wecomcatch-archive/`。OpenClaw 只能通过 skill 包装脚本
调用公开命令，其中 `sync-start` 是唯一允许启动归档的入口。

摘要使用 `openclaw agent --json`，不会使用 `--deliver`，因此不会把结果发送到
任何聊天渠道。

## 能力边界

WeComCatch 是 Accessibility 自动化脚本，不是企业微信插件或注入式外挂。客户端
没有加载出来的历史会话或消息，程序无法凭空读取。它不修改企业微信内部文件，
也不绕过客户端限制。
