# 发布与兼容性

## 0.7.0 Beta 目标配对

`v0.7.0-beta.1` 增加方向修复、证据摘要中心、本地混合检索和带证据问答；
Student Track handoff 与 receipt v1、草稿能力和 no-send 边界保持不变。

| 组件                  | 版本         | 与另一端的关系                                                                    |
| --------------------- | ------------ | --------------------------------------------------------------------------------- |
| WCG（WeComCatch GUI） | 0.7.0-beta.1 | 本地摘要与检索升级；不修改或重发既有 handoff 包，不增加发送能力。                 |
| Student Track         | 1.1.4        | 继续消费 handoff 包并写入 receipt v1，不需要理解 WCG 内部摘要或语义索引。         |

语义索引位于可删除重建的本地数据库；LM Studio embedding 仅允许回环地址。聊天模型
只在教师显式启动摘要或提问时调用，普通页面加载不会调用模型。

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

`.github/workflows/release.yml` 监听 `v*` 版本 tag。以后推送版本 tag 后，GitHub Actions
会自动创建同名 Release，并用 tag 判断是否标记为 prerelease；已经存在的 Release 会安全跳过。
如果 tag 先于 workflow 推送，可在 Actions 中手动运行该 workflow，输入已有 tag 补建 Release，
不需要删除或重打 tag。该流程只创建 GitHub Release 元数据，不代表 `.app` 制品、签名或真实使用
签收已经完成；这些仍以版本化 release evidence 和 release checklist 为准。

## 发布时的文档检查

每次发布至少同步检查：

- 根 `README.md` 的版本、主工作流与安全边界；
- `docs/ARCHITECTURE.md`、`docs/DATA_MODEL.md` 和 `docs/OPERATIONS.md` 的 handoff 链路；
- `docs/TESTING.md` 的隔离测试与跨应用合成契约；
- Python 包、FastAPI、SwiftUI 打包版本与版本一致性测试。
- `docs/PROJECT_STATE.md`、版本化 release evidence 与 GitHub milestone 状态。

接口、协议或数据迁移发生不兼容变化时，先更新契约和测试，再发布实现；小版本发布不改变 handoff v1 的字段、目录结构、原子写顺序或 receipt v1。
