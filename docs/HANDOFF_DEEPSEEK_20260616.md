# WeComCatch 后续开发交接

日期：2026-06-16

这份文档给后续接手开发者使用，目标是不用翻聊天记录也能理解当前状态、已知问题和下一步工作。

## 项目定位

WeComCatch 是一个本地优先的 macOS 企业微信文本归档工具。它通过 macOS Accessibility 读取企业微信客户端已经可见、可加载的会话和消息，把文本整理进 SQLite、JSONL 和 Markdown。

安全边界是最高优先级：

- 不发送消息。
- 不发起新会话。
- 不发起语音、视频、表情、点赞、联系人变更。
- 不读取或破解企业微信本地数据库。
- 不注入企业微信进程。
- 可以选择已有会话、滚动已有列表和聊天记录；这可能改变已读状态。

用户只需要文本。附件不下载，只做占位描述。

## 当前运行状态

项目路径：

```bash
/Users/lizhirui/Documents/engineering/wecomcatch
```

当前数据库状态：

```json
{
  "conversations": {
    "complete": 94,
    "ignored": 1,
    "partial": 1,
    "pending": 319
  },
  "messages": 9051
}
```

当前没有正在运行的归档任务。最后一次后台任务是：

```text
archive-pending-20260616-122355
status: complete
task_count: 17
completed: 17
failed: 0
```

因为恢复了全量 pending 队列，`archive-job-status` 当前应返回：

```text
decision: start_next_archive_pending
remaining_conversations: 319
```

这表示下一步应该继续归档 pending，而不是导出。

## 重要历史节点

1. 用户手动让企业微信加载过历史会话，随后得到一份全量会话扫描。
2. 全量扫描文件包含 415 个候选，会话列表快照为 417 行。
3. 早先后台任务 `archive-pending-20260616-093409` 失败较多，根因是直接用 `row_index` 当 AX child index，企业微信列表虚拟化后离屏行无法直接选择。
4. 已修复离屏会话选择：现在可以通过侧栏滚动定位目标会话。
5. OpenClaw 后来触发了一次归档，只跑了 17 个任务。根因不是 OpenClaw 算错，而是一次局部 `scan-sessions` 只看到约 96 个会话，旧逻辑把未出现的 pending 会话删掉了。
6. 已修复局部 scan 删除 pending 的问题，并用 09:34 的全量扫描文件恢复了 319 个 pending。

恢复前数据库备份：

```text
runtime/archive.sqlite3.before-restore-20260616-why17.bak
```

全量扫描恢复来源：

```text
runtime/diagnostics/session-candidates-20260616-093401.json
```

## 最近修复内容

### 1. 会话离屏选择

相关文件：

```text
native/AXNavigate.m
src/wecomcatch/navigation.py
src/wecomcatch/workflow.py
src/wecomcatch/batch.py
src/wecomcatch/accessibility.py
```

要点：

- AX 原生辅助程序支持读取会话列表滚动条、设置侧栏滚动位置。
- 选择会话时优先用已知 id/title/subtitle/visible_time 解析目标。
- 如果目标行不在当前可访问窗口内，会滚动侧栏后重新读取候选，再选择。
- 方向识别失败不再直接丢弃已抓到的正文，正文可以保存为 `complete` 或 `client_limit`，方向状态单独记录为 `partial`。

### 2. 后台 job 模型

相关文件：

```text
src/wecomcatch/jobs.py
src/wecomcatch/cli.py
Makefile
```

新增命令：

```bash
./bin/wecomcatch archive-pending-bg --limit 0
./bin/wecomcatch archive-job-status
```

用途：

- 避免 OpenClaw 重复启动多个归档进程。
- job 正在运行时返回 `continue_waiting_and_poll`。
- job 完成且数据库没有 pending 时返回 `run_export_next`。
- job 完成但数据库仍有 pending 时返回 `start_next_archive_pending`。
- job 失败或 partial 时返回 `review_failures_before_restart`。

### 3. 局部 scan 不再污染 pending 队列

相关文件：

```text
src/wecomcatch/database.py
tests/test_database_merge.py
```

旧问题：

```text
scan-sessions 只看到局部 96 个会话时，会删除数据库里未出现的 pending 会话。
```

当前修复：

```text
replace_discovered_conversations() 只新增或更新本次发现的会话，不再删除旧 pending。
```

新增测试：

```text
test_partial_scan_does_not_prune_pending_conversations
```

### 4. OpenClaw skill 更新

项目内 skill：

```text
skills/wecomcatch-archive/
```

已安装 OpenClaw skill：

```text
/Users/lizhirui/.openclaw/skills/wecomcatch-archive/
```

已安装版本已补充 `start_next_archive_pending` 语义：

```text
如果用户目标是全量收集，则继续运行 archive-all-start；
否则报告 pending 数量并询问是否继续。
```

## 当前文档状态

README 已经是中文，覆盖：

- 项目定位
- 安全边界
- 快速开始
- 常用命令
- 推荐工作流
- 会话过滤
- OpenClaw 对接
- 方向识别
- 当前边界

但 README 仍有一些表述需要后续更新：

- `scan-sessions` 现在不应被理解为“重建完整任务队列”，它只是刷新本次可见/已加载的会话注册信息。
- `archive-job-status` 的决策多了 `start_next_archive_pending`。
- README 里“目标流程”的两日增量仍是规划，不是已完成能力。

已有 docs：

```text
docs/ARCHITECTURE.md
docs/DATA_MODEL.md
docs/OPERATIONS.md
docs/HANDOFF_DEEPSEEK_20260616.md
```

建议后续优先更新 `DATA_MODEL.md`，因为数据库职责需要拆分。

## 当前可继续执行的命令

查看状态：

```bash
cd /Users/lizhirui/Documents/engineering/wecomcatch
./bin/wecomcatch status
./bin/wecomcatch archive-job-status
```

继续全量初始化归档：

```bash
./bin/wecomcatch archive-pending-bg --limit 0
```

轮询后台任务：

```bash
./bin/wecomcatch archive-job-status
```

等 `decision` 为 `run_export_next` 后再导出：

```bash
./bin/wecomcatch export-completed
```

验证测试：

```bash
PYTHONPATH=src PYTHONPYCACHEPREFIX=/private/tmp/wecomcatch-pycache python3 -m unittest discover -s tests
PYTHONPYCACHEPREFIX=/private/tmp/wecomcatch-pycache python3 -m compileall src native tests
```

当前测试结果：

```text
37 tests OK
```

## 配置与过滤

当前用户明确要求黑名单：

```text
行业资讯
学员联系
```

配置在：

```text
config.local.json
```

过滤器不能写死到代码里，只能放配置。

## 下一阶段建议

当前系统能完成基本归档任务，但流程仍不完美。建议先跑完剩余 319 个 pending，建立完整基线；然后再做数据库拆层和增量归档重构。

### 阶段 1：先完成全量基线

目标：

- 继续归档 319 个 pending。
- 不在归档中途大改数据库结构。
- 失败项单独记录，避免反复重启。

操作：

```bash
./bin/wecomcatch archive-pending-bg --limit 0
```

轮询：

```bash
./bin/wecomcatch archive-job-status
```

### 阶段 2：数据库职责拆分

当前问题：

`conversations` 同时承担“会话注册表”和“归档状态表”的职责，导致 scan 与归档状态容易互相污染。

建议拆成：

```text
conversation_registry
  id / stable_key
  title
  subtitle / preview
  visible_time
  row_index
  unread_count_hint
  first_seen_at
  last_seen_at
  last_scan_id
  is_filtered
  last_observed_state

conversation_archive_state
  conversation_id
  archive_status
  last_archived_at
  last_message_anchor
  message_count
  last_error
  retry_count
  needs_refresh

conversation_observations
  scan_id
  conversation_id
  row_index
  visible_time
  preview
  observed_at

messages
  保持现有消息明细表，后续可增加更稳定的 anchor 字段
```

迁移策略：

1. 保留现有 `conversations` 表，不要直接破坏。
2. 新增新表。
3. 写 migration，从现有 `conversations` 填充 registry 和 archive_state。
4. 让 `scan-sessions` 只写 registry/observations。
5. 让 `archive-pending` 从 archive_state 生成任务。
6. 保持老表兼容一段时间，等验证通过再清理。

### 阶段 3：增量归档

目标：

初始化完成后，不再每次全量拉聊天，而是根据 UI 侧栏变化判断是否需要刷新。

可用信号：

- `visible_time`
- `subtitle` / 最近消息预览
- `unread_count_hint`
- `row_index`
- 是否新发现

限制：

这些信号来自 UI，不是官方 API。它们适合作为启发式判断，但不能保证像服务端同步接口一样准确。

### 阶段 4：全量会话列表刷新模式

需要一个只刷新 registry、不抓聊天正文的模式：

```bash
./bin/wecomcatch scan-full-sidebar
```

目标：

- 从侧栏顶部滚到底部。
- 采集所有可加载会话。
- 生成覆盖度报告。
- 不删除旧 registry，只标记本轮是否观察到。

报告应包含：

```text
registry_total
observed_this_scan
missing_this_scan
new_conversations
changed_conversations
filtered_conversations
```

## 已知风险

1. 企业微信侧栏是虚拟列表，Accessibility 不保证一次暴露所有会话。
2. `row_index` 会因新消息排序而漂移。
3. 当前 id 是基于 AX 可见信息生成的，不是企业微信官方稳定 id。
4. 方向识别仍然保守，很多消息会是 `unknown`。
5. 切换会话可能改变已读状态。
6. 企业微信没有加载的会话或消息，工具无法凭空读取。

## 给 DeepSeek 的接手建议

先不要立刻重构全部。建议顺序：

1. 读 README 和本交接文档。
2. 运行 `status` 和 `archive-job-status`，确认 pending 仍为 319 左右。
3. 如果用户允许，继续跑 `archive-pending-bg --limit 0` 完成全量基线。
4. 全量完成后导出。
5. 再做数据库拆层设计和 migration。
6. 最后做增量归档和全量侧栏扫描。

如果在全量归档期间遇到失败，优先检查：

```text
runtime/runs/batch-*.json
runtime/runs/row-*.json
runtime/jobs/archive-pending-*.log
runtime/diagnostics/conversation-list-*.json
```

不要直接重置数据库，不要删除 `runtime/archive.sqlite3`。必要时先备份。

