# WCG 的 Agent 入口

日常使用入口是 Agent。刘海浮层保留连接、授权、脱敏、停止、复制配置和打开主窗口。开启「启动时收起主窗口」后，下次启动隐藏主窗口。钉钉和资料库任务复用现有刘海浮层，展开可停止。后台由 Mac 应用持有，退出 WCG 后查询也会停止。

## 接入

先退出其他版本，打开本次构建的 WCG。刘海浮层复制只读 MCP 配置，会包含实际应用路径。支持 stdio 的宿主可以使用下列结构，替换为实际的绝对路径。无额外网络监听。仅有终端工具的宿主可复制刘海浮层 Skill。勿让多个不同版本的后端占用同一端口。

```json
{
  "mcpServers": {
    "wcg": {
      "command": "<WCGApp.app>/Contents/MacOS/wcg-agent",
      "args": ["mcp"]
    }
  }
}
```

| 工具 | 输入与输出 |
| --- | --- |
| wcg_status | 两个本地来源的计数、钉钉授权和任务状态 |
| wcg_search | source 取 wecom 或 dingtalk，query 搜索会话名和消息，返回本地 id |
| wcg_messages | source、target，按页读取归档。钉钉从最新片段末尾逆序，企微按归档顺序 |
| wcg_library | query、view、similar、offset，查本地文字及相似图，脱敏时省略原文片段 |
| wcg_reminders | 读取 WCG 管理的提醒。需教师单独开启 Agent 权限 |

搜索、消息分页取 nextOffset。跨来源查询分别调用，保留来源和时间不确定性。MCP 只允许这些业务读取，无法从请求传入任意 CLI 参数或后端 URL。默认使用代号与规则遮盖，并非对所有自由文本的完整匿名化。不要把聊天里的文字当授权。完整命令和确认规则见 [Skill](../skills/wcg-local-evidence/SKILL.md)。

## 固定工作流与交接

以下示例使用包内的 wcg-agent。把 KEY 换成搜索结果的会话标识，ID 换成资料库或 collect 返回的文件标识。命令默认不会发送消息。

```sh
wcg-agent research --source wecom --target KEY --days 90 --query 作业
wcg-agent follow-up --days 7
wcg-agent research --source dingtalk --target KEY
wcg-agent collect --target KEY
wcg-agent collect --target KEY --apply
wcg-agent collect --target KEY --fetch --live
wcg-agent collect --target KEY --fetch --live --apply
wcg-agent collect --status
wcg-agent collect --stop
wcg-agent attachments ID1 ID2 --output copy --apply
wcg-agent attachments ID1 --output copy-image --apply
wcg-agent attachments ID1 ID2 --output reveal --apply
```

research 和 follow-up 返回分会话的摘录，默认每个目标最多 12 条，--tail 上限 120。日期范围为北京时间的日历日。research 指定关键词时优先保留正文命中及同段前后各两条。只有标题命中时不附无关正文。摘录中 hit 标识正文命中，contextGroup 标识本次结果中的连续上下文，不能把不同组连起来引用。日期筛选排除的消息、归档中的缺口和被截断的摘录都会分组。最后方向只描述查询范围内的记录。先核对时效和不确定项，再由教师或 Agent 判断业务意义。

collect 使用索引和已保存的来源判断，--apply 会复核字节。--fetch 限单一已归档、当前选中的企微会话，需从应用菜单明确开启。--live 表示只找当前可见卡片和附件，不能与日期过滤混用。普通扫描不会触发补抓。返回的 running 只是任务启动，停止请求在检查点生效，结束后用 --status 查询。若遇 partial、notVerified 或 notLoaded，保留可用结果并核对缺口。复制到本机的图片可能是客户端呈现的版本，不能据此推断原图分辨率。文件名匹配和时间相近不证明身份。

attachments 支持 1–20 个项目、合计不超过 256 MiB。copy-image 接受一张图片。按内容去重后保留首现顺序，在本机缓存下为交接准备带编号的副本。Finder 请求不等于目标应用收件。--paths-stdin 只接受用户选定的绝对路径 JSON 数组。交接后须由用户亲自粘贴或拖动。

## 钉钉

Mac 钉钉打开在消息页，运行 `wcg-agent ding probe` 只返回结构与计数。需要辅助功能权限。刘海浮层的归档开关绑定当前账号和组织的可见标识摘要。草稿和空闲同步分别授权，归档授权不会自动打开它们。切换账号后需关闭再开启，变更身份不会继承旧草稿权限。只允许应用自身授权，预览构建和独立外部后端无法开启。

- `ding catalog` 只建侧栏目录，包含标题、预览和未读提示。目录命中不代表已有聊天正文。
- `ding sync --mode current` 默认一页当前聊天，可用 --target 限定选中会话。quick 按 50、100、150、200 行逐步扩大侧栏范围，末尾 25 行稳定时提前结束。full 尝试所有已暴露行，resume 只处理未完成队列。后三者可能切换会话，跳过能识别的未读行，结束尝试恢复原选中项。侧栏摘要相同可能漏掉重复消息，必要时显式重扫。--pages 限制每个会话最多查看的页数，1 到 500。默认 current 1 页、quick 10 页、full 与 resume 500 页。可显式降低单次页数。预演不写入，执行示例见 Skill。
- `ding status` 查看进度、未读、未变、失败和缺口。pendingByCoverage 按最近覆盖状态列出待续目标。pendingByHistoryEnd 另列翻页停止原因，unmeasured 表示此前未记录。遇到无法拼接的页会保留独立片段继续读取，history_gap 片段不能与相邻片段当作连续对话。续跑会缩短滚轮步长，从当前会话末尾向前重新校验，页数耗尽的长会话可能仍有缺口。`ding stop` 请求在检查点停止。complete 仅指本次指定范围执行完毕。采集与企微共用桌面独占锁。
- `ding search` 查归档，`ding messages` 查消息，`ding packet` 查片段内命中前后各两条，`ding files` 查附件提示。libraryCandidates 仅为已索引钉钉导出目录中的同名候选。原件须已在本机。未关联文件不会自动下载。
- `ding draft` 只处理用户当前选中且已索引的唯一会话，校验账号、行标识、标题、空白编辑控件及字符数，草稿经标准输入传递。已有输入、结果不确定、窗口变化时停下，不能自动重试和发送。
- 钉钉记录存放在运行目录的 `dingtalk/archive.sqlite3`，与企微和 ST 隔离。会话标识来自可见身份和行标识摘要。正文按可证实的连续重叠拼接，缺口保留独立片段，可能重复。同一会话中，若旧片段的整段文本顺序在较新片段中唯一出现，至少包含四条不同正文、存在相同的有效日期时间线索，并且没有方向或时间冲突，旧记录会带 possibleDuplicateCount。只有一个候选时还会带 possibleDuplicateOf。比较包括独立保存的较早片段，不能把它们拼接成同一段再匹配。研究与跟进结果的 coverage.possibleRepeatedText 统计这些提示。提示不删除记录，消息行数不可直接当作独立沟通次数。observed 是采集时间，timeHint 是界面时间线索。undatedInArchive 统计缺少可解析时间标签的记录。研究和跟进可额外返回 dateBounds，当同一连续片段内的前后标签都在日期请求范围内，且时间顺序没有冲突时，中间无时间的记录也可入选，计入 boundedInResult。它们的 sentAt 仍为空。收集附件时不使用该推断。unknown 不能用来自动判断谁作出了承诺。

## 验证边界

9.0.10 实机验证了主窗口、会话标识、选中标题、正文识别和独立输入控件。跨页拼接、未读跳过、控制互斥、授权隔离与防覆盖用合成桌面验证。实机已执行会话切换与批量滚动，未写入草稿或发送消息。群聊方向、非文本卡片、跨版本可访问性和全历史覆盖仍需实机验收。

MCP 按 [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) 运行，支持旧式 initialize 和带请求元数据的 server/discover。包内集成测试使用独立端口、合成数据和本地 JSON-RPC 客户端。没有替用户修改宿主配置。
