# 发布与兼容性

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

## 发布时的文档检查

每次发布至少同步检查：

- 根 `README.md` 的版本、主工作流与安全边界；
- `docs/ARCHITECTURE.md`、`docs/DATA_MODEL.md` 和 `docs/OPERATIONS.md` 的 handoff 链路；
- `docs/TESTING.md` 的隔离测试与跨应用合成契约；
- Python 包、FastAPI、SwiftUI 打包版本与版本一致性测试。
- `docs/PROJECT_STATE.md`、版本化 release evidence 与 GitHub milestone 状态。

接口、协议或数据迁移发生不兼容变化时，先更新契约和测试，再发布实现；小版本发布不改变 handoff v1 的字段、目录结构、原子写顺序或 receipt v1。
