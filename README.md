# WeComCatch

WeComCatch 是一个本地优先的 macOS 企业微信文本归档工具。它通过 macOS Accessibility 读取企业微信桌面客户端中已经可见、可加载的聊天文本，并整理成 SQLite、JSONL、Markdown 等结构化文件。

它不会读取或解密企业微信数据库，不会下载附件，不会注入企业微信进程，也不会发送消息。

## 强制安全边界

`safety_mode` 固定为 `no_outbound_communication`。WeComCatch 可以在采集需要时检查和切换已有会话，但禁止执行任何可能打扰客户或同事的动作，包括：

- 发送消息
- 发起新会话
- 发起语音或视频通话
- 添加联系人
- 回复、点赞、表情回应
- 操作任何可能产生通知的控件

所有运行中产生的文件都保存在本项目目录内。

需要注意：切换已有会话可能改变企业微信的已读/未读状态。这个动作不会发送消息，但已读状态未必能恢复。

## 目标流程

1. 首次使用时，先扫描当前企业微信已加载出来的所有会话。
2. 对所有需要保留的会话执行一次全量归档，形成数据库基线。
3. 后续运行时，只处理最近两天内有变化的会话，并把新增消息追加进归档。
4. 附件不下载，只在文本中保留占位标记，例如 `[image]`、`[file: visible-name.pdf]`。
5. 将标准化后的 JSONL 交给 OpenClaw，生成 Markdown 文档或摘要。

当前实现已经支持全量扫描、待处理队列、单会话归档、批量归档、方向识别、附件占位、绝对时间戳、增量变化检测、JSONL/Markdown 导出和 OpenClaw 适配。增量检测以最后一次成功归档前的侧栏观测为基线，综合比较预览文本、未读提示和归一化后的可见时间。

## 快速开始

保持企业微信打开并已登录，然后执行：

```bash
cd /Users/lizhirui/Documents/engineering/wecomcatch
./bin/wecomcatch init
./bin/wecomcatch doctor
./bin/wecomcatch scan-sessions
```

macOS 可能要求授予 Accessibility 权限。请到：

```text
System Settings > Privacy & Security > Accessibility
```

给当前终端、Codex 或实际运行命令的 App 授权，然后重新执行命令。

## 目录结构

运行产物保存在 `runtime/`：

```text
runtime/
  archive.sqlite3       本地数据库、会话状态、任务队列
  diagnostics/          Accessibility 快照、会话扫描结果、诊断报告
  runs/                 每次运行的 manifest 和日志
  conversations/        单会话 JSONL 捕获文件
  exports/              导出的 JSONL、Markdown、OpenClaw 输出
```

数据库只使用 `conversation_registry`、`conversation_observations` 和
`conversation_archive_log` 三层会话模型。全新初始化不会再创建旧
`conversations` 表；消息和检查点直接归属于 `conversation_registry`。

消息时间统一按企业微信界面的 `Asia/Shanghai` 时区解析，`sent_at` 保存为带
`+08:00` 偏移的 ISO 8601 绝对时间。无法可靠识别的时间保持为空，不会猜测。

编译出来的原生辅助程序和缓存保存在 `build/`。

## 常用命令

- `init`：创建目录并初始化 SQLite 数据库。
- `doctor`：检查 macOS 环境、依赖工具、Accessibility 权限和企业微信进程。
- `inspect`：导出完整 Accessibility 树，主要用于诊断。
- `scan-sessions`：用轻量只读侧栏索引扫描会话，写入数据库任务队列；被过滤的会话会标记为 `ignored`。
- `scan-full-sidebar`：从顶部到底部扫描当前客户端已加载的全部侧栏会话，首次初始化时使用。
- `check-incremental`：比较最新侧栏观测与最后归档基线，把变化会话标为 `pending`。
- `check-incremental --auto`：先扫描，再只归档本轮新增或变化的会话。
- `repair-time-context`：分批回修缺失的绝对时间戳；新数据库通常不需要执行。
- `archive-row N`：归档当前侧栏第 `N` 行会话，并在结束后尝试恢复原选中会话。
- `archive-pending --limit N`：归档待处理会话；`--limit 0` 表示处理全部待处理项。
- `archive-pending-bg --limit N`：后台启动待处理归档；已有任务运行时不会重复启动。
- `archive-job-status`：查看后台归档任务、估算剩余时间，并给出下一步建议。
- `export-completed`：把已完成会话导出为 JSONL 和 Markdown。
- `summarize ID`：调用 OpenClaw 为指定会话生成 `summary.md`，不会使用 `--deliver`。
- `status`：查看数据库状态和最近运行记录。

## 推荐工作流

先做一次小批量验证：

```bash
make doctor
make scan
./bin/wecomcatch archive-pending --limit 1
make export
./bin/wecomcatch status
```

确认结果符合预期后，首次初始化先完整扫描侧栏，再执行全量归档：

```bash
./bin/wecomcatch scan-full-sidebar
./bin/wecomcatch archive-pending-bg --limit 0
./bin/wecomcatch archive-job-status
make export
```

当前数据库中如果存在大量 `pending`，说明还没有完成全量基线。只有全量基线完成后，后续增量模式才有明确的“已归档锚点”可依赖。

全量基线完成后，日常增量检查使用：

```bash
./bin/wecomcatch check-incremental --auto
./bin/wecomcatch export-completed
```

OpenClaw 调用时应优先使用后台命令：先启动 `archive-pending-bg --limit 0`，之后每隔 `job_monitor.poll_seconds` 查询一次 `archive-job-status`。如果状态建议是 `continue_waiting_and_poll`，继续等待；如果是 `start_next_archive_pending`，说明上一批完成但仍有待处理会话，可以继续启动下一批；如果是 `run_export_next`，进入导出；如果是 `review_failures_before_restart` 或 `review_incomplete_batch_before_restart`，先人工检查失败项或未收尾任务，不要直接重启。

## 会话过滤

过滤规则写在 `config.local.json`，不要写死到源码里。规则是大小写不敏感的正则表达式。

示例：

```json
{
  "conversation_filter": {
    "enabled": true,
    "include_title_patterns": [],
    "exclude_title_patterns": ["^(每日消息|每日新闻|系统消息|行业资讯)$"],
    "exclude_subtitle_patterns": ["自动推送"]
  }
}
```

说明：

- `include_title_patterns` 为空时，表示默认纳入所有会话。
- `exclude_title_patterns` 命中的会话会被排除。
- `exclude_subtitle_patterns` 可以按最近一条预览文本排除。

修改过滤规则后，重新运行：

```bash
./bin/wecomcatch scan-sessions
```

## OpenClaw 对接

在项目根目录创建或修改 `config.local.json`：

```json
{
  "openclaw": {
    "enabled": true,
    "command": ["openclaw"],
    "output_format": "markdown"
  }
}
```

WeComCatch 调用的是 OpenClaw 本地配置好的模型提供方。集成方式使用 `openclaw agent --json`，不会使用 `--deliver`，因此不会把结果发送到任何聊天渠道。

## 方向识别

消息方向通过可见气泡在消息表中的左右位置判断：

- 左侧气泡：`incoming`
- 右侧气泡：`outgoing`
- 无法可靠判断：`unknown`

方向补扫只针对文本消息。附件占位不参与方向补扫，因为用户当前只需要文本结构化结果。

## 当前边界

WeComCatch 是一个本地自动化归档脚本，不是企业微信插件，也不是外挂式注入程序。它的能力来自 macOS Accessibility：读取界面、选择已有会话、滚动已有聊天历史、导出本地结构化文件。

它不修改企业微信内部文件，不破解数据库，不绕过企业微信客户端限制。企业微信客户端没有加载出来的历史会话或历史消息，WeComCatch 也无法凭空读取。
