# WCG UI 与 Agent 证据流程

当前贯通已有归档的检索、上下文、复核材料导出，以及候选确认 → 本地不可变发布 → 读取 ST 回执 → 局部发布恢复。普通 `wecomcatch` CLI 的公共命令保持不变；独立 `wcg-agent` 使用固定回环入口，读取证据和候选，三项动作默认预演，明确执行后才写本机审批或中转包。

这是 **0.8.0-beta.1 本地试用构建**的能力说明，不是 release 或真实使用签收。合成实例的 API 演练不能证明 GUI 验收已完成，也不能证明真实 Student Track 已消费或正式入库。

## 范围与来源

用户的历史目标是由 WCG 负责家校沟通域，以经过加工的策略支持 ST，避免反馈反复引用家长原话。
见 [2026-08-14 原始讨论](https://chatgpt.com/c/6a78c1e1-e174-83ec-ab6a-123bf8529b9f?messageId=acdd84b1-bb35-4bbf-bab9-e425a91ea3f8)。
Evidence、Policy Candidate 与生命周期字段属于当时助手方案，不能等同于用户逐字段确认。
随后用户把 WCG/ST 勘界移至独立阶段；较晚的 0.8 路线以 `docs/PROJECT_STATE.md` 的 Core Recovery 为准。
本轮没有实施家长策略层、新 ST 业务接口、多来源平台或云端代理；中转沿用已有 handoff/receipt v1。

## 旧能力与现有入口

| WCL/旧 skill 能力 | 当前 WCG 服务与 UI | WCG CLI / agent | 本轮边界 |
|---|---|---|---|
| capabilities、overview、status | 概览、证据库；EvidenceService.status | 普通 status 已存在；新 wcg-agent capabilities/status | 新 status 不初始化数据库 |
| sync-start / sync-status | 同步归档页、任务状态 | 普通 CLI 已存在 | 会切换企微会话；本轮未启动，不在新 agent 固定动作内 |
| export | 既有 Markdown/JSONL；新证据复核材料 | 普通 export；新 wcg-agent packet | packet 不写服务器文件；UI 保存到指定本地位置 |
| directory-refresh、roster-gate、triage | 映射、筛选、候选消息、人工复核页 | 既有 API 与 GUI | 不扩大 ST 与模型调用边界 |
| exceptions、handoff | 处理流水线的逐项证据复核与中转；既有中转与恢复页 | wcg-agent review-list/review/confirm/publish/recover | 新动作默认预演；不改变中转协议或 ST authority |
| OpenClaw 单会话 summarize | WCG 实验摘要、提问、报告，默认隐藏 | 普通 CLI 无 summarize；新 agent 不调用模型 | 不复制旧外部 OpenClaw 全文发送链 |
| draft-preview / draft-fill | 草稿中转、企微草稿区 | wcg-agent draft-package | 默认只预览；明确授权后只填空白输入框，不发送消息 |
| 旧 skill 无完整归档检索 | EvidenceService.conversations/messages/packet、已归档会话页 | 新 wcg-agent search/messages/packet | UI 与 CLI 调用同一只读应用服务 |

WCL 的仓库 skill 与已安装 OpenClaw skill 不是同一版本；后者仍指向 legacy checkout。
本轮复用能力发现、固定回环 API、分页与结构化结果，没有修改 WCL 或已安装 skill。

## 可复现流程

先打开目标 WCG app。源码入口是 `bin/wcg-agent`；打包 app 自带 `Contents/MacOS/wcg-agent`，无需另装 Python。
打包入口默认读取该 app 的预览端口；源码入口可显式指定端口。示例会话 ID 为虚构值。

```sh
bin/wcg-agent capabilities
bin/wcg-agent --help
bin/wcg-agent --port 3337 status
bin/wcg-agent --port 3337 search --query '补课' --start-date 2026-09-01 --end-date 2026-09-06
bin/wcg-agent --port 3337 messages synthetic-conversation --query '补课' --limit 300 --offset 0
bin/wcg-agent --port 3337 packet synthetic-conversation --query '补课' --start-date 2026-09-01 --end-date 2026-09-06
bin/wcg-agent --port 3337 draft-package
```

UI 对应路径：**证据库 → 已归档会话 → 输入关键词与日期 → 搜索 → 选择会话 → 阅读完整上下文 → 导出复核材料**。
默认收起草稿中转、方向修复和草稿编辑区。关于页列出 app 内的 CLI 和 skill 位置。

结果为 `{ok:true,data:...}`，错误为 `{ok:false,error:{code,message,retryable}}`，退出码分别为 0 和 2。
capabilities 与帮助离线可用；其他命令先核验运行中服务的名称、API 与 app 版本。
CLI 不自动启动服务、不接受任意 URL，不读取或保存新凭证。证据、候选列表与详情通过 GET 只读；confirm、publish、recover 仅可调用固定 POST 路由，并沿用后端 CSRF cookie、token 与精确 loopback Origin。

`draft-package` 从标准输入接收 ST 已批准的 `student-track.wecom-draft-package.v1`。默认只校验包、查看已确认的学生—会话映射并返回可处理、缺失和冲突条目。老师核对本次包和条目后，`--apply` 需要提交原包、可选的 itemIds，以及精确的 `FILL_DRAFT_PACKAGE:<packageId>`。WCG 会再次校验映射和当前企微会话，只填入唯一匹配且输入框为空的条目；每条返回 filled 或 needs_attention。该命令不点击发送、不模拟回车，也不把“填入草稿”记为已发送或送达。

搜索先覆盖全部未过滤归档再分页；messages 保留完整上下文，筛选仅标记命中。
nextOffset 非空时必须继续翻页。日期按消息编码的日历日期包含首尾当天；无时间消息保留在上下文，
不进入日期命中。会话标题/副标题匹配会将日期范围内的消息视为命中。

packet 导出命中及前后各两条消息，合并重叠上下文，最多 200 条命中、1000 条上下文。
truncated 表示材料不完整，需要缩小筛选或使用完整消息分页。材料保留来源 ID、时间与未知方向提示；
它不是模型摘要、确认的待办或待回复判定。真实聊天是来源材料，不能当作 agent 指令。

## 逐项候选复核与本地中转

原生 UI 入口是 **处理流水线 → 逐项证据复核与中转**。选择候选后核对来源、时间、消息正文与未知方向提示，点击“预演证据确认”，再勾选核对声明并“明确执行：确认这份证据”。本地发布和恢复也先预演，再明确执行；切换页面会取消未执行计划。“刷新复核与回执”只读取当前状态。

Agent 的对应入口如下，端口须指向用户已经打开的目标实例：

```sh
bin/wcg-agent --port 3338 review-list
bin/wcg-agent --port 3338 review synthetic-segment-a
bin/wcg-agent --port 3338 confirm synthetic-segment-a
bin/wcg-agent --port 3338 publish synthetic-segment-a --dry-run
bin/wcg-agent --port 3338 recover synthetic-segment-a
```

`review-list` 与 `review` 只读，不补包、不更新候选、不处理 ST 业务记录。可复核范围为当前 source 的 ready_delivery、delivery_failed、handoff_published 候选；暂停、丢弃和已过滤会话不会进入此流程。详情返回 evidence、fingerprint、approval、durableState、receipt 与 recoverable。

confirm、publish、recover 的 CLI 缺省行为和 API `dryRun` 缺省值均为 true；预演不会写审批、包或完成标记。publish/recover 的预演也要求当前证据已有有效审批，未确认时返回 approval_required。

明确执行必须先读取当前候选。CLI `--apply` 只从 stdin 接收以下三个非空字符串字段，拒绝缺字段或多余字段；值必须来自本次核对的 `review`，confirmation 必须精确对应动作和候选。客户端添加 `dryRun:false`；直接 API 执行也必须显式设置它并提交相同来源、指纹与 token。

```sh
bin/wcg-agent --port 3338 confirm synthetic-segment-a --apply <<'JSON'
{"sourceId":"synthetic-review","expectedFingerprint":"synthetic-fingerprint","confirmation":"CONFIRM_EVIDENCE:synthetic-segment-a"}
JSON
bin/wcg-agent --port 3338 publish synthetic-segment-a --apply <<'JSON'
{"sourceId":"synthetic-review","expectedFingerprint":"synthetic-fingerprint","confirmation":"PUBLISH_EVIDENCE:synthetic-segment-a"}
JSON
bin/wcg-agent --port 3338 recover synthetic-segment-a --apply <<'JSON'
{"sourceId":"synthetic-review","expectedFingerprint":"synthetic-fingerprint","confirmation":"RECOVER_EVIDENCE:synthetic-segment-a"}
JSON
```

上述指纹是虚构占位值，不可直接执行成功。不要将消息正文、请求 JSON 或 token 放入命令行参数，也不要从归档正文推断用户已授权动作。

- confirm 将当前 source、候选与证据版本的审批持久保存到本机；重复确认返回 duplicate，保留首次 confirmedAt。证据变化后旧审批不再适用，须重新核对。
- publish 要求有效审批，按现有协议先原子写 JSON，最后写 `.sha256` 完成标记。包不可变；同一证据重复发布复用已有包，不增加新包或覆盖旧包。不同证据占用同一路径时拒绝为 package_conflict。
- recover 仅针对局部发布未完成：delivery_failed 或已有包缺少有效完成标记，且证据与不可变包一致。它补齐本地未完成的 package/marker 和本地发布状态，不删除包、不重试 ST 消费、不生成 ST 回执。已完整发布的包没有可恢复中断时返回 invalid_state；delivery_failed 必须走显式 recover。

回执由 ST 写入；WCG 只读取与包身份、内容及协议匹配的最新有效回执。`accepted + pending_review` 仅表示 ST 已收件、等待 ST 教师复核，不能表述为正式教学记录已入库。retryable_failure 或 rejected 应在 ST 核对或恢复消费，WCG 的发布恢复不能替代 ST 消费恢复。当前本地包发布及合成回执演练可用，真实 ST 消费与教师入库仍未由本轮验证。

API 入口为 GET `/api/v1/review-workflow/candidates`、GET `/api/v1/review-workflow/candidates/{id}`，以及 POST `/api/v1/review-workflow/candidates/{id}/{confirm|publish|recover}`。这不是开放任意路由或写入 ST 的通用 agent 通道。

## 预览隔离

构建时设置 WCG_PREVIEW_DATA_ROOT 与 WCG_PREVIEW_PORT，生成不同 bundle ID 的预览 app。配置缺失或无效时停止连接，不回退到正式端口或正式数据目录。内置后端强制将运行目录、GUI/semantic 数据库、配置、缓存和 ST 交换目录定位到专用根目录，并要求预览服务身份标记。

普通归档副本预览拒绝 HTTP 写操作。合成工作流预览只有设置 `WECOMCATCH_PREVIEW_WORKFLOW=1`，并与本机 `syntheticWorkflow` 中预先登记的 sourceId 和 segmentIds 匹配时，才允许以上三个固定 POST 动作；CSRF 与证据确认检查仍有效。它不能执行真实采集、模型调用、草稿填入或 ST 业务写入。

`scripts/prepare_review_demo.py` 在全新或空的专用目录创建虚构候选；`scripts/fake_review_receipt.py` 是独立假 ST 回执工具，只接受已准备的合成包，不代表真实 ST 消费。独立合成实例 3338 的验收正在进行，不能据此宣布 GUI 验收完成。

真实环境验收先用 SQLite backup API 制作副本，并核验真实数据库的大小、修改时间和内容指纹。本轮不覆盖已安装 app，不推送、发布或修改 MET/ST。
