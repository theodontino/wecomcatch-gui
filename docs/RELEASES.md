# 发布与兼容性

## 0.9.0 Beta · 本地演示版 · 2026-12-17

`0.9.0-beta.1` 包含双平台归档与断点续跑、刘海控制与 Esc、Agent 研究和资料收集、只读 MCP、资料库及 Apple 提醒事项。提供 Apple 芯片 DMG 和 Agent 工具包。开发签名，未公证。演示版未创建公开 Release。参见 [演示与待办](DEMO_0.9.0.md)。

## 0.8 Core Recovery

0.8 的发布主张是恢复一条完整、可解释、可恢复的教师日常主链：归档、双档同步、人工复核、
不可变中转、状态恢复和 no-send 草稿。摘要、报告、混合检索、证据问答及未来的 Communication
Policy 候选默认隐藏，不属于 0.8 稳定能力。

0.8 沿用三个现有 Student Track 协议面，不增加跨仓契约：

- `wcc.student-track-file.v1` + `student-track.wecom-receipt.v1`；
- `student-track.wecom-draft-package.v1`；
- `GET /api/integrations/wecomcatch/v1/directory`。

这些是可选集成，不是 WCG 启动和本地归档的运行前提。0.8 不依赖 Student Track 1.4，
不实现或假定 Communication Policy API，也不退役 handoff。正式兼容组合必须在协议仓用
精确产品提交完成联合验证后登记；本仓库文档不能代替该记录。

`0.8.0-beta.1` 只证明候选代码、自动门禁和制品达到 beta 入口；真实使用项目可以继续保留
未签收，但 GitHub Release 必须标为 prerelease。`0.8.0` 则要求所有版本化人工阶段、制品来源、
no-send 和适用的协议证据完成，beta 的自动结果不能自动继承成正式验收。

## 0.7.0 Beta 未晋升

`v0.7.0-beta.1` 增加方向修复、证据摘要中心、本地混合检索和带证据问答，但没有完成
版本化真实使用与完整发布证据，因此没有晋升为稳定版。其可复用修正可以进入 0.8；实验功能
继续默认隐藏，不能因为代码存在就列为 0.8 稳定能力。0.7 没有改变 handoff、receipt、草稿或
no-send 边界。

## 0.6.2 Beta 目标配对

0.6.0 仍是已发布稳定版；`v0.6.2-beta.1` 是基于 0.6.1 稳定化工作的源代码 beta，
先交付修正和测试结果。由于本次发布时 WCG App 正在运行，本地 `.app` 不重打包；真实日常使用
与最终制品签收仍需单独完成，不把源代码 tag 误称为已签名生产发布。

| 组件                  | 版本        | 与另一端的关系                                                                                      |
| --------------------- | ----------- | --------------------------------------------------------------------------------------------------- |
| WCG（WeComCatch GUI） | 0.6.2-beta.1 | 草稿失败后的可恢复重试、50→150→250 有界会话匹配、联系人搜索、概览异常分级和侧栏覆盖修正；保持 no-send。 |
| Student Track         | 1.1.4       | 继续消费 handoff 包并写入 receipt v1，保持 FeedbackPlan 与 handoff v1 稳定。                         |

0.6.2-beta.1 不修改 `wcc.student-track-file.v1`、`student-track.wecom-receipt.v1`、SQLite schema
或真实业务数据。WCG 仍只写 `packages`，Student Track 只写 `receipts`。

## 0.6.2-beta.1 修正范围

- 概览页只把需要人工处理、可重试和系统阻塞计入“异常”；低价值垃圾桶项目继续留在异常中心，但不再制造红色概览告警。
- 草稿填入在 50、150、250 行范围内重新匹配，提供自动重试和手动当前会话路径；既有草稿仍拒绝覆盖，仍不发送。
- 联系人/会话绑定使用可搜索单选，企微 Accessibility 侧栏索引兼容 0-based 与 1-based 树。

## 0.6.1 目标配对

0.6.0 仍是已发布稳定版；下表是完成 release evidence 后要发布的 0.6.1 目标组合。

| 组件                  |  版本 | 与另一端的关系                                                                                     |
| --------------------- | ----: | -------------------------------------------------------------------------------------------------- |
| WCG（WeComCatch GUI） | 0.6.1 | 0.6.0 稳定化补丁；补齐 GUI Doctor、统一运行/错误状态和发布证据门禁，保持 handoff v1 与不发送边界。 |
| Student Track         | 1.1.4 | 消费 handoff 包并写入 receipt v1，保持 FeedbackPlan 与 handoff v1 稳定。                           |

WCG 只在用户点击“更新花名册”时访问 Student Track 的认证只读目录 API；常规页面、初筛、模型调用和包发布只读取本地快照。业务数据没有 HTTP、CLI 或手工 JSON 回退，始终通过中立交换目录交付。WCL（WeComCatch Legacy）保留历史 OpenClaw 能力，不参与此协议或 WCG 的日常开发。

## 0.6.1 候选联合验证

| 组件          |  版本 | 联合验证范围                                                                                                                         |
| ------------- | ----: | ------------------------------------------------------------------------------------------------------------------------------------ |
| WCG           | 0.6.1 | SwiftUI 正式版的双档扫描、增量状态刷新、GUI Doctor、统一错误解释与自愈、handoff 详情/批量发布 UI；保留不发送边界与 handoff v1 兼容。 |
| Student Track | 1.1.4 | 覆盖课堂与测评证据的反馈计划草稿、家长偏好复核与教师提示准则；保留教师删改和 handoff v1 兼容边界。                                   |

0.6.1 继续与已发布的 Student Track 1.1.4 配对。发布前刷新新鲜目录快照，并在协议仓库登记
WCG 0.6.1 候选提交的 snapshot/conformance 证据。真实日常使用按 release checklist 签收；
回滚 Student Track 前必须停止 WCG 修订发布。handoff v1 字段、目录、原子写顺序和 receipt v1 均不变。

## GitHub Release 自动化

推送 tag 不再自动创建空 Release。beta 发布者必须先建立并核对版本 tag，再从 Actions 人工运行
`.github/workflows/release.yml`，输入该已有 prerelease tag。workflow 在 macOS 上检出 tag 的
精确提交，核对 tag、程序版本和同名 release evidence，安装仓库依赖，运行核心门禁与 Swift
tests，构建 ad-hoc `.app`、执行 packaged smoke，最后才创建 prerelease 并上传 ZIP。

workflow 只使用当前仓库的 `GITHUB_TOKEN`，不使用跨仓 PAT；协议 snapshot/conformance 仍由
本地 `make release-check` 和已经签收的版本记录负责。workflow 拒绝正式 tag，也拒绝覆盖已有
Release。正式稳定包必须在持有连续 Developer ID 身份的可信 Mac 上重新通过相同门禁后构建，
不能把 GitHub 托管 runner 的 ad-hoc beta ZIP 改名为稳定包。

## 发布时的文档检查

每次发布至少同步检查：

- 根 `README.md` 的版本、主工作流与安全边界；
- `docs/ARCHITECTURE.md`、`docs/DATA_MODEL.md` 和 `docs/OPERATIONS.md` 的 handoff 链路；
- `docs/TESTING.md` 的隔离测试与跨应用合成契约；
- Python 包、FastAPI、SwiftUI 打包版本与版本一致性测试。
- `docs/PROJECT_STATE.md`、版本化 release evidence 与 GitHub milestone 状态。

接口、协议或数据迁移发生不兼容变化时，先更新契约和测试，再发布实现；小版本发布不改变 handoff v1 的字段、目录结构、原子写顺序或 receipt v1。
