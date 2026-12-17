# WCG 项目状态

## 2026-12-17 · 0.9.0 Beta 演示版封版

当前开发基线为 `0.9.0-beta.1`。保留 Agent 优先、刘海控制、双平台独立归档、资料库与系统提醒事项。开发暂告一段落。剩余工作按 [演示版交接清单](DEMO_0.9.0.md) 追踪。正式发布记录见 [RELEASES.md](RELEASES.md)。

---

## 历史快照 · 2026-09-04

以下状态仅适用于当时的开发线。

## 当前定位

WCG 是 WeComCatch 唯一继续开发的主线。当前已发布稳定版仍是 `0.6.0`；
`0.7.0-beta.1` 是一次未完成真实使用签收的实验 beta，没有晋升为稳定版，也不作为
`0.8` 的产品承诺。WCL 独立保留历史 OpenClaw 能力，不属于本仓库。

当前开发线是 **0.8 Core Recovery**：目标不是继续增加页面或实验，而是让归档、同步、
人工复核、中转、恢复和 no-send 草稿这条教师日常主链可理解、可恢复并可按证据发布。
原生 SwiftUI、API-only FastAPI、本地 SQLite 和 Accessibility helpers 仍是唯一活动架构；
旧 React/Vite WebUI 只存在于 Git 历史。

## 0.8 核心能力

- 完整概览与快速增量两档扫描，以及可恢复的归档任务和本地 SQLite/JSONL/Markdown 结果。
- 确定性花名册门控、LLM triage、人工异常处理、不可变 handoff v1 与 receipt 状态。
- WCG 本地证据谱系和 `.r2` / `.r3` 显式修订发布。
- 一次授权的 `draft-fill-v1` 与独立授权的 `restore-unread-v1`。
- 系统检查、统一任务状态和可执行的恢复指引。

摘要、日报、周报、混合检索、证据问答及后续 Communication Policy 候选均属于实验能力。
0.8 默认隐藏实验入口；它们不得影响启动、归档、同步、中转、草稿或发布判定，也不得因为
代码仍然存在就被描述为稳定产品能力。

## 固定边界

- 不破解、注入或读取企业微信内部数据库，不下载附件。
- 不自动发送消息，不点击发送，不模拟回车；草稿只填入唯一、空白的现有会话输入框。
- 默认只监听 `127.0.0.1`；SwiftUI 不直接读取 SQLite、Keychain 或运行目录。
- `wcc.student-track-file.v1` 包不可变，WCG 只写 packages，Student Track 只写 receipts。
- WCG 不写 Student Track 正式学生、课次、评分、标签或沟通记录。

## Student Track 边界

0.8 只沿用三个现有协议面：WCG → ST handoff/receipt、ST → WCG 已批准草稿包，以及
ST → WCG 认证只读目录 API。规范和兼容记录的唯一来源仍是独立的
`student-track-wcg-protocols` 仓库；本仓库 `docs/contracts/` 只是生成快照。

0.8 不依赖 Student Track 1.4，也没有 Communication Policy API。没有 ST 或 ST 暂时不可用时，
WCG 的归档和本地复核核心仍须可用；需要 ST 的目录刷新、handoff 消费和草稿包导入应明确显示为
可选集成状态。未来 Policy 权威切换必须先经过协议 Issue/RFC，不能夹带进 0.8 发布。

## 0.8 发布状态

- `0.8.0-beta.1` 用于验证 Core Recovery 候选和制品，不等于稳定版或生产就绪。
- beta 可以保留未完成的真实日常使用项目，但必须如实留空，不能伪造签收。
- `0.8.0` 只有在核心自动门禁、版本化实际使用、制品来源和适用的协议兼容证据全部完成后，
  才能作为正式版本发布。
- beta GitHub Release 只由人工选择已有 prerelease tag 的 macOS workflow 创建；tag push 本身不再
  产生空 Release。正式稳定包必须由持有连续 Developer ID 身份的可信 Mac 构建，托管 workflow
  会拒绝正式 tag。
