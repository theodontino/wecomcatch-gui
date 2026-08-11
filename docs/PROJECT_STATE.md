# WCG 项目状态

更新日期：2026-08-12

## 当前定位

WCG 0.6.2 Beta 是基于 0.6.1 Stabilization 的修正版本：聚焦草稿填入的可恢复性、会话匹配边界、概览告警信号和 Accessibility 扫描可靠性。WCG 是 WeComCatch 唯一继续开发的主线；WCL 独立保留历史 OpenClaw 能力，不属于本仓库。

原生 SwiftUI 已替代 React/Vite WebUI。旧 WebUI 已从当前源码树移除，历史只通过 Git 提交与既有 tag 查阅，不参与构建、打包、测试、运行或故障恢复。当前 App 使用 SwiftUI 前端、API-only FastAPI 子进程、本地 SQLite 与签名的 Accessibility helpers。

## 当前能力

- 完整概览与快速增量两档会话扫描，归档结果落入本地 SQLite、JSONL 与 Markdown。
- 确定性花名册门控、LLM triage、人工异常处理、不可变 handoff v1 与 receipt 读取。
- WCG 本地证据谱系和 `.r2` / `.r3` 显式修订发布。
- 摘要、日报和周报等附加工具；它们不参与候选消息包筛选或 ST 交付契约。
- 一次授权的 `draft-fill-v1` 与独立授权的 `restore-unread-v1`。
- SwiftUI 内置系统检查，统一展示企微、Accessibility、后端、数据目录与 exchange 协议状态。

## 固定边界

- 不破解、注入或读取企业微信内部数据库，不下载附件。
- 不自动发送消息，不点击发送，不模拟回车；草稿只填入唯一、空白的现有会话输入框。
- 默认只监听 `127.0.0.1`；SwiftUI 不直接读取 SQLite、Keychain 或运行目录。
- `wcc.student-track-file.v1` 包不可变，WCG 只写 packages，Student Track 只写 receipts。
- WCG 不写 Student Track 正式学生、课次、评分、标签或沟通记录。

## 0.6.2-beta.1 候选兼容组合

- WCG：0.6.2-beta.1
- Student Track：1.1.4
- 数据协议：`wcc.student-track-file.v1` + `student-track.wecom-receipt.v1`
- 草稿协议：`student-track.wecom-draft-package.v1`，保持 no-send

兼容组合和规范快照的唯一来源是独立的 `student-track-wcg-protocols` 仓库。本仓库 `docs/contracts/` 只保存生成快照。

## 0.6.2-beta.1 发布状态

- 本次源代码 beta 的修正、定向测试和隐私门禁已纳入发布提交。
- `v0.6.2-beta.1` 不改变 no-send、`draft-fill-v1` 授权边界或 `wcc.student-track-file.v1`。
- 因 WCG App 正在运行，本次不重打包本地 `.app`；实际运行签收、制品校验和完整 release evidence 仍待后续完成。

## 下一阶段

0.6.2-beta.1 之后继续由 GitHub roadmap 跟踪未完成工作，包括工作流信息架构深化、有效消息池对摘要/报告的完整覆盖，以及经独立协议治理的新跨产品能力。下一阶段不自动继承 `draft-fill-v1` 授权；发送、回复或批量外部动作必须使用新的能力版本和独立授权。
