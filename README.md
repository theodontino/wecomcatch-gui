# WeComCatch GUI（WCG）

WeComCatch 是一个本地优先的 macOS 企业微信文本归档与受控操作工具。它通过 Accessibility
读取企业微信客户端已经加载的会话和聊天文本，整理为 SQLite、JSONL 和 Markdown；经一次
能力授权后，也可以把草稿填入已有会话，并由教师在发送前人工核对收件会话。

当前稳定版本为 **0.4.0**；WCG 是 WeComCatch 的唯一开发主线。与 Student Track 1.0.0 的业务交付使用固定的
`wcc.student-track-file.v1` handoff 文件协议。兼容性与发布文档见
[docs/RELEASES.md](docs/RELEASES.md)。

当前开发版本为 **0.6.0-beta.1**，与 Student Track **1.1.0-beta.6** 联合验证。
0.6 正式以原生 SwiftUI 取代 WebUI；旧 React/Vite 源码冻结在 `legacy/webui/`，不再构建、打包或维护。
handoff v1 保持不变，并继续支持证据谱系和 `.r2` / `.r3` 不可变修订；只有
新鲜 Student Track 目录声明修订能力后，教师才能在中转仓库显式发布。

WCL（WeComCatch Legacy）是独立保留的历史版本，只维护其既有 OpenClaw 相关能力；WCG 不再记录或扩展该能力。

它不会破解企业微信数据库、下载附件、注入进程或自动发送消息。

## 安全边界

`safety_mode` 固定为 `no_outbound_communication`。归档主链只允许滚动现有列表、
选择已有会话和读取聊天内容。独立的 `draft-fill-v1` 操作能力在用户首次确认后，允许
WCG 每条草稿填入前先读取当前前 50 个会话并重新定位；明确未找到时才扩大到前 150 个，随后设置空白输入框的值，但禁止：

- 点击发送、模拟回车或以其他方式发送消息
- 发起新会话、语音或视频通话
- 添加联系人、回复、点赞或表情回应
- 操作任何可能通知客户或同事的控件

草稿能力不会逐次询问；授权会保存在 WCG 本机数据库中，用户可以随时停用。自动填入先
核对左侧会话行，再核对聊天顶部标题；重名时还会核对预览。两次范围都没有唯一命中的条目转为人工
打开，可选择仅本次使用，或确认后替换该学生旧的有效会话映射。教师仍须在企微发送前
确认收件会话。输入框已有内容时只检查一次并直接停止，不进入自动重试。草稿通过原生 helper 的标准输入
传递，不进入命令行参数和运行日志。未来发送能力必须使用新的授权版本，不能沿用
`draft-fill-v1`。

Student Track 可以把教师已批准的个人反馈导出为
`student-track.wecom-draft-package.v1` JSON。WCG 只在当前页面内校验该文件，
用已确认的学生—会话映射形成逐条草稿队列，再复用 `draft-fill-v1`；导入、预览和
填入均不代表消息已经发送。该动作契约独立于 WCG → Student Track 的 handoff v1。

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
cd /path/to/wecomcatch-gui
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

SwiftUI App 会启动包内 API-only FastAPI 后端；开发态的 `gui` 命令也只启动原生界面，
不会打开浏览器。后端只监听 `127.0.0.1:3210`。所有写操作都要求
精确 Origin 和 CSRF cookie/header 配对；伪造转发来源和非回环客户端会被拒绝。
GUI 任务进度由 `/api/v1/events` 的 Server-Sent Events 提供。

WCG 的主链明确分为三层。第一层“确定性初筛”沿消息水位完整扫描归档，只使用
当前 StudentTrack 花名册、已确认会话映射和确定性规则建立队列，不调用模型。
第二层“LLM 入库”只消费已经建立的队列：`/api/v1/triage/run` 使用所选轻量模型把
消息段分成学生相关、其他重要、低价值或不确定，并将可用于反馈的结果原子发布为
handoff 文件。第三层只人工处理重名、无法匹配、模型未判定和单条发布失败的例外。
三层各自保存水位或检查点，可单独停止和恢复；LLM 入库不会反向
扫描新消息。模型输入使用 `M001`、`M002` 等短引用，校验通过后才由 WCG 恢复真实
消息 ID，避免模型抄写长 ID 造成错误。单条候选错误会隔离后继续处理；认证、服务
不可用或未知协议错误会停止整批并完整保留剩余队列。

底层消息仍由 `/api/v1/message-packages` 按会话和 `Asia/Shanghai` 时间切段，只排除
撤回、空正文、无正文占位和明确噪声；有正文的系统通知会保留。只有学习进步、具体
困难、学习习惯、学习方法、学习信心、家长关切、反馈偏好、教师承诺和直接影响学习
的临时背景，才允许进入 StudentTrack 课后反馈链路；
收悉、排课、缴费、接送、普通请假和文件通知仍留在 WCG 本地归档。分流只保留支撑
该事实的最小消息 ID，并只允许按 StudentTrack 目录中的唯一精确姓名自动对齐。
重名、简称或无法对齐的信息留在 WCG 人工队列，绝不由模型猜测身份。

具有中高反馈价值的消息段由“LLM 筛选”发布为
`wcc.student-track-file.v1` 本地文件包。WCG 不在包内写 Student Track 学生 ID、
课次、评分或业务记录；Student Track 从中立中转目录独立读取、重新匹配学生、提取
沟通事实和证据，教师选择实际课次并确认后才正式入库。原
候选批次 HTTP 与手工 JSON 适配器已经移除。`source_profile` 可为每个账号或数据源
配置稳定 ID，不同运行档案的水位不可混用。

已发布证据后若同一来源会话产生变化，WCG 使用 `handoff-evidence-v1` 建立一个
待确认修订候选。首次升级只为既有包建立基线，不追溯生成修订；候选再次变化时更新
候选并要求重新确认。发布前会重新核对指纹，原包、原 marker 和所有 receipt 永不
覆盖或删除。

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

权限必须授予实际运行命令的 App，例如 Terminal 或 Codex。

## 指令

WCG 文档化的公开指令：

- `init`：初始化目录和数据库结构。
- `doctor`：检查企业微信进程、依赖和 Accessibility 权限。
- `sync-start`：执行全表扫描、绝对时间比较，并后台归档本轮目标；已有任务运行时不会重复启动。
- `sync-status`：查看当前任务、预计剩余时间和下一步决策。
- `export`：导出所有已完成会话的 JSONL 和 Markdown。
- `repair-time`：维护命令，回修缺失的消息绝对时间。
- `status`：查看会话和消息统计。
- `pipeline-log`：输出不含聊天正文和学生/会话标识的流水线运行与事件日志。
- `gui`：启动回环 API 与原生 SwiftUI 界面；兼容参数 `--no-browser` 现在表示仅启动 API。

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

WCG 的消息包契约只做通用消息整理；语义初筛层只读取本地缓存的 StudentTrack
最小目录做唯一精确姓名对齐。只有用户点击“更新花名册”时才访问认证只读 API；
快照超过 24 小时提示更新，超过 7 天只阻止建立新队列。StudentTrack 仍负责业务
提取、证据校验、教师复核，以及沟通记录、学生画像、可追溯证据和 AI 反馈。旧目录
映射和提取候选表仅作为冻结历史数据保留，继续纳入隐私导出和删除。

WCG 支持多个命名 OpenAI-compatible 配置，分别分配给语义初筛和附加摘要。每个
配置的密钥使用独立 macOS Keychain 项；本机和云端配置会明确标识。语义初筛先使用
指定主模型并进行一次针对性纠错；若仍失败且已配置启用的云端档案，最多调用一个
云端备用模型一次。工作台会提示该数据边界，安全日志记录实际模型标识。最终失败的
消息段进入不确定队列，不会静默丢弃。

结构化模型调用优先使用严格 JSON Schema，并兼容只支持旧 `json_object` 的服务。
推理强度默认关闭，适合 LM Studio 等本机初筛服务；设置页可改为自动、低、中或高。
回环地址允许无密钥运行，远端模型仍必须从 macOS Keychain 读取凭据。

设置页可配置附加摘要数据的保留天数。隐私导出不包含 Keychain 密钥。删除入口要求
输入 `DELETE`，清理摘要、报表和过渡期兼容数据，但保留原始消息归档与 WCG 设置。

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

## 能力边界

WeComCatch 是 Accessibility 自动化脚本，不是企业微信插件或注入式外挂。客户端
没有加载出来的历史会话或消息，程序无法凭空读取。它不修改企业微信内部文件，
也不绕过客户端限制。

历史偏好恢复会重建“老师明确询问反馈方式 → 家长下一条有效回复”的最小证据对，交给
语义模型归类；收悉、复制老师模板和转谈其他事项由证据门禁排除。恢复结果仍只通过
不可变 handoff 进入 Student Track 的教师待复核队列。
