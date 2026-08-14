# WCG 项目状态

更新日期：2026-08-14

## 当前定位

WCG 0.7.0 Beta 在稳定归档与 no-send 基础上加入消息方向修复、证据摘要中心、本地语义索引和带证据问答。WCG 是 WeComCatch 唯一继续开发的主线；WCL 独立保留历史 OpenClaw 能力，不属于本仓库。

原生 SwiftUI 已替代 React/Vite WebUI。旧 WebUI 已从当前源码树移除，历史只通过 Git 提交与既有 tag 查阅，不参与构建、打包、测试、运行或故障恢复。当前 App 使用 SwiftUI 前端、API-only FastAPI 子进程、本地 SQLite 与签名的 Accessibility helpers。

## 当前能力

- 完整概览与快速增量两档会话扫描，归档结果落入本地 SQLite、JSONL 与 Markdown。
- 确定性花名册门控、LLM triage、人工异常处理、不可变 handoff v1 与 receipt 读取。
- WCG 本地证据谱系和 `.r2` / `.r3` 显式修订发布。
- 消息级范围的证据摘要、价值片段、候选待办、日报和周报。
- LM Studio embedding、FTS5 与 sqlite-vec 混合检索，以及只以本轮证据为事实来源的问答。
- 一次授权的 `draft-fill-v1` 与独立授权的 `restore-unread-v1`。
- SwiftUI 内置系统检查，统一展示企微、Accessibility、后端、数据目录与 exchange 协议状态。

## 固定边界

- 不破解、注入或读取企业微信内部数据库，不下载附件。
- 不自动发送消息，不点击发送，不模拟回车；草稿只填入唯一、空白的现有会话输入框。
- 默认只监听 `127.0.0.1`；SwiftUI 不直接读取 SQLite、Keychain 或运行目录。
- `wcc.student-track-file.v1` 包不可变，WCG 只写 packages，Student Track 只写 receipts。
- WCG 不写 Student Track 正式学生、课次、评分、标签或沟通记录。

## 0.7.0-beta.1 候选兼容组合

- WCG：0.7.0-beta.1
- Student Track：1.1.4
- 数据协议：`wcc.student-track-file.v1` + `student-track.wecom-receipt.v1`
- 草稿协议：`student-track.wecom-draft-package.v1`，保持 no-send

兼容组合和规范快照的唯一来源是独立的 `student-track-wcg-protocols` 仓库。本仓库 `docs/contracts/` 只保存生成快照。

## 0.7.0-beta.1 发布状态

- 方向、摘要和检索修正已通过 Python、Swift、lint 与隐私门禁。
- `v0.7.0-beta.1` 不改变 no-send、`draft-fill-v1` 授权边界或 `wcc.student-track-file.v1`。
- 本地 ad-hoc `.app` 已重新打包；真实业务数据验收和完整 release evidence 仍待签收。

## 下一阶段

0.7.0-beta.1 之后继续跟踪真实方向抽查、LM Studio 合成验收、打包向量烟测和经独立协议治理的新跨产品能力。下一阶段不自动继承 `draft-fill-v1` 授权；发送、回复或批量外部动作必须使用新的能力版本和独立授权。
