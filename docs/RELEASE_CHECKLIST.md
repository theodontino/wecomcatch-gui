# WCG Release Checklist

本清单把实际日常使用转化为发布证据，不要求另造一套生产演练。实际使用者逐项完成后，在版本记录中只填写日期、构建版本、安全计数、错误码和人工动作；不得记录聊天正文、真实姓名、会话/消息 ID、密钥或模型原文。

## 自动门禁

在相邻目录准备 `student-track-wcg-protocols` 与 `student-track` checkout，并显式选择本次记录：

```bash
make release-check RELEASE_RECORD=docs/release-evidence/0.8.0-beta.1.md
# 或正式候选：
make release-check RELEASE_RECORD=docs/release-evidence/0.8.0.md
```

该目标运行 lint、Python tests、privacy、Swift tests、假企微安全烟测、`.app` 构建与签名检查、隔离 API-only backend 烟测、协议 snapshot/conformance，并在最后按版本口径验证发布记录。记录尚未完成时，最后一步应失败；这表示版本还不能发布，不表示自动测试失败。烟测使用临时 loopback 端口和 `/private/tmp` 下的临时数据库/exchange 目录，不终止或复用正在运行的 WCG。

记录必须包含实际参与验证的 Student Track 与协议仓完整提交。checker 会核对两个相邻 checkout
干净且与记录一致，并要求证据文件名、版本、tag/HEAD 和构建出的 App 指向同一候选。正式候选
须显式设置 `CODESIGN_IDENTITY`，并在记录中填写实际 `Signing Team ID`；ad-hoc App 只能用于 beta。

beta 允许把尚未完成的真实使用项目原样留空，并只能标记为 prerelease；正式版必须全部签收。
release checker 按版本号中的连字符识别 prerelease，并要求 beta 记录显式写
`Manual acceptance: pending` 或 `complete`。`pending` 只表示真实使用仍在继续，不会把空项视为
已完成；正式版仍会因任一未签收项而停止。不要为了通过 checker 提前勾选。

发布 beta 时先创建并核对已有 prerelease tag，再人工运行 `Build and create GitHub prerelease`
workflow 并输入该 tag。tag push 不会创建空 Release。workflow 在 tag 的精确提交上重跑单仓门禁、
构建和 packaged smoke，校验同名 evidence 后上传 ad-hoc ZIP；跨仓协议 conformance 只认本地
已签收记录，不依赖跨仓 PAT。正式 tag 会被该 workflow 拒绝；正式 ZIP 必须在持有连续
Developer ID 身份的可信 Mac 上构建并单独发布。

## 实际使用签收

1. 初始化：确认当前版本和数据路径，旧数据库可安全打开或空数据库可初始化。
2. 全量扫描：完成完整概览，记录观察数/总数、覆盖率和任何安全停止。
3. 增量同步：完成一次真实快速增量，确认只处理新变化或未完成目标。
4. LLM triage：完成确定性门控和模型消费，记录安全计数、隔离错误码及人工恢复。
5. handoff 导出：显式发布不可变包，确认 `.sha256` 最后出现且无覆盖冲突。
6. Student Track 消费：确认对应 receipt 和消费结果，不在 WCG 记录业务正文。
7. 反馈链路验证：在 Student Track 的 FeedbackPlan/教师复核界面确认可追溯证据与可编辑草稿；不把“生成”或“填入草稿”记录为“已发送”。

每个失败点必须记录是否可恢复、采取的人工动作和复测结果。任何 high/critical 依赖、隐私门禁、协议 conformance、数据完整性或 no-send 失败都阻止发布。
