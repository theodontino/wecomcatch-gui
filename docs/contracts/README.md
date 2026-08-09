# 跨仓库协议快照

WCG 与 Student Track 的跨仓库协议由独立的 `student-track-wcg-protocols` 仓库统一维护。
本目录中的 `student-track-wecom-draft-package-v1.schema.json` 及对应合成示例是生成快照，
不是 WCG 的独立规范来源。

## 修改边界

任何改变跨仓字段、枚举、路径、文件名、原子写顺序、SHA-256、幂等身份、receipt 错误码、
Student Track 目录 API、capability、授权、数据所有权、no-send 或联合发布顺序的 Feature，
必须先在协议仓库建立并接受 Issue/RFC。协议发布后，使用协议仓库的 snapshot sync 更新本目录，
再实现 WCG 适配代码。

不得在 WCG PR 中手工修改生成快照后要求 Student Track 追随。SwiftUI ↔ FastAPI、原生
Accessibility bridge 和其他不改变跨仓可观察行为的内部修改仍由 WCG 自己管理。

## 当前迁移基线

本次治理迁移不改变协议。迁移时草稿包 Schema 与示例和 Student Track、协议仓库 canonical 文件
逐字节一致；WCG→ST package/receipt 与目录 API 的完整规范保存在协议仓库，本仓库继续使用现有
Python 实现，不借迁移增加运行时校验。

联合检查从协议仓库运行：

```bash
python3 scripts/protocol_tool.py check --student-track ../student-track --wcg ../wecomcatch-gui
python3 scripts/protocol_tool.py conformance --student-track ../student-track --wcg ../wecomcatch-gui
```
