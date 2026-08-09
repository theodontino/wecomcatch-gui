# 发布与兼容性

## 当前稳定版本

| 组件 | 版本 | 与另一端的关系 |
|---|---:|---|
| WCG（WeComCatch GUI） | 0.4.0 | 发布 `wcc.student-track-file.v1`，只读 receipt v1。 |
| Student Track | 1.0.0 | 消费 handoff 包并写入 receipt v1。 |

WCG 只在用户点击“更新花名册”时访问 Student Track 的认证只读目录 API；常规页面、初筛、模型调用和包发布只读取本地快照。业务数据没有 HTTP、CLI 或手工 JSON 回退，始终通过中立交换目录交付。WCL（WeComCatch Legacy）保留历史 OpenClaw 能力，不参与此协议或 WCG 的日常开发。

## 当前联合 beta

| 组件 | 版本 | 联合验证范围 |
|---|---:|---|
| WCG | 0.6.0-beta.2 | SwiftUI 迁移后的稳定性迭代：双档扫描、增量状态刷新、未读状态恢复、后端错误解释与自愈、handoff 详情/批量发布 UI；保留不发送边界与 handoff v1 兼容。 |
| Student Track | 1.1.0-beta.6 | 覆盖课堂与测评证据的反馈计划草稿、家长偏好复核与更自然的教师提示准则；保留教师删改和 handoff v1 兼容边界。 |

发布顺序固定为先 Student Track beta、刷新新鲜目录快照，再发布 WCG beta。稳定版前
需要三次真实课后反馈和一次隔离合成修订演练；回滚 Student Track 前必须停止 WCG
修订发布。handoff v1 字段、目录、原子写顺序和 receipt v1 均不变。

## 发布时的文档检查

每次发布至少同步检查：

- 根 `README.md` 的版本、主工作流与安全边界；
- `docs/ARCHITECTURE.md`、`docs/DATA_MODEL.md` 和 `docs/OPERATIONS.md` 的 handoff 链路；
- `docs/TESTING.md` 的隔离测试与跨应用合成契约；
- Python 包、FastAPI、SwiftUI 打包版本与版本一致性测试。

接口、协议或数据迁移发生不兼容变化时，先更新契约和测试，再发布实现；小版本发布不改变 handoff v1 的字段、目录结构、原子写顺序或 receipt v1。
