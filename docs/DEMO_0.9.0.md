# WCG 0.9.0 Beta 演示版

2026-12-17 封版。内部版本号为 `0.9.0-beta.1`。开发暂告一段落，后续修订另建版本，保留本次演示包。当前 GitHub 正式发布版为 v0.8.3。

## 演示流程

1. 退出旧版，打开演示版。使用预先准备的虚构会话与示例文件，确认刘海显示已连接。演示包不含个人归档。
2. 在刘海复制 Skill 或只读 MCP 配置。让 Agent 分别查询企微、钉钉已有归档，展示命中原文、出处、日期范围和未确认项。只将同一上下文组中的相邻记录作为连续对话。
3. 让 Agent 收集示例资料，核对同名版本，在 Finder 中定位已验证的文件。需要时展示创建测试提醒。消息发送始终由用户自行完成。
4. 如需展示同步，优先使用已读的示例会话。按 Esc 停止采集。完整同步会操作前台，未读、过期和无法核验的内容可能被跳过。

## 演示边界

完整同步覆盖客户端可访问的范围。翻到顶部仍可能有断点，归档行数可能包含重复片段。图片提示不能证明原件已下载。只读 MCP 不执行写操作。钉钉空闲同步默认关闭，授权与企微隔离。演示包使用 Apple Development 签名，未公证，跨机运行仍需验证。

## 恢复开发时的顺序

| 优先级 | 任务 | 验收重点 |
| --- | --- | --- |
| P0 | [#29 历史重建](https://github.com/theodontino/wecomcatch-gui/issues/29) | 对比长会话两次归档，检查断点、重复、时间与方向，保留旧 ID |
| P0 | [#30 窗口恢复与让权](https://github.com/theodontino/wecomcatch-gui/issues/30) | 复现 restore_failed，验证长会话恢复、Esc、锁屏和空闲调度 |
| P1 | [#31 演示到正式发布的验收](https://github.com/theodontino/wecomcatch-gui/issues/31) | 跨机安装、真实 Agent 宿主、合并转发补抓、提醒事项与权限 |
| P1 | [#24 资料库](https://github.com/theodontino/wecomcatch-gui/issues/24) · [#25 平台适配](https://github.com/theodontino/wecomcatch-gui/issues/25) | 版本与原件恢复、缓存治理、特殊卡片、群聊与账号隔离 |
| P2 | [#23 附件交接](https://github.com/theodontino/wecomcatch-gui/issues/23) · [#26 跨平台流转](https://github.com/theodontino/wecomcatch-gui/issues/26) | 暂缓刘海拖拽、原生附件填入、实时通知流转，继续保留不发送边界 |
| P2 | [#27 承诺与提醒](https://github.com/theodontino/wecomcatch-gui/issues/27) · [#28 Agent 与 MCP](https://github.com/theodontino/wecomcatch-gui/issues/28) | 跨设备冲突、长期跟进、工作流恢复及独立授权 |

复工先读 [桌面同步核对](DESKTOP_SYNC_REVIEW.md)。先用合成样本或隔离副本验证，避免无差别重复扫描。主窗口低频维护，日常入口保留 Agent 和刘海。
