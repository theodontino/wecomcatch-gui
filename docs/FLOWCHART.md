# WeComCatch 程序运行流程图

```mermaid
flowchart TD
    %% ─── 入口 ───
    CLI(["bin/wecomcatch"]) --> Main["cli.py: main()"]
    Main --> Cmd{"解析命令<br>argparse"}

    %% ─── 初始化 ───
    Cmd -->|init| Init["command_init()"]
    Init --> EnsureLayout["paths.ensure_layout()<br>创建 runtime/ build/ 等目录"]
    Init --> DBInit["database.initialize()<br>创建 registry 三层模型<br>旧库存在时仅兼容导入"]

    %% ─── 诊断 ───
    Cmd -->|doctor| Doctor["command_doctor()"]
    Doctor --> EnvCheck["检查平台/Python/clang/osascript"]
    EnvCheck --> ProcCheck["pgrep 企业微信进程"]
    ProcCheck --> AXCheck["accessibility.inspect()<br>测试 Accessibility 权限"]
    AXCheck --> SaveReport["保存 doctor-*.json"]

    %% ─── 扫描侧栏 ───
    Cmd -->|scan-sessions| ScanSess["command_scan_sessions()"]
    ScanSess --> InspectConv["accessibility.inspect_conversations()<br>→ native: axnavigate --list-conversations"]
    InspectConv --> Candidates["提取侧栏行 → 生成 candidates<br>（标题/预览/time标签/未读角标）"]
    Candidates --> Filter["filtering.annotate_candidates()<br>按 include/exclude 规则过滤"]
    Filter --> RecordScan["database.record_scan()<br>新会话→registry+observations<br>已有会话→追加 observation"]
    RecordScan --> ScanCoverage["database.scan_coverage()<br>报告覆盖率"]
    ScanCoverage --> SaveScan["保存 scan-*.json"]

    %% ─── 全量侧栏扫描 ───
    Cmd -->|scan-full-sidebar| FullScan["command_scan_full_sidebar()"]
    FullScan --> ScrollLoop["滚动 + 拍照循环<br>直到底部或无新会话"]
    ScrollLoop --> SaveFullScan["每轮 record_scan()"]
    SaveFullScan --> RestorePos["恢复原始滚动位置"]

    %% ─── 增量检测（新增） ───
    Cmd -->|check-incremental| Inc["command_check_incremental()"]
    Inc --> DetectStale["database.detect_and_mark_stale()"]
    Inc --> AutoFlag{"--auto ?"}

    subgraph StaleDetection ["增量检测流程"]
        DetectStale --> ObsQuery["对比最后归档基线与最新 observation"]
        ObsQuery --> SubChange{"预览/未读/归一化时间<br>是否发生变化?"}
        SubChange -->|无变化| NoStale["跳过"]
        SubChange -->|有变化| MarkPending["_append_archive_status(id, 'pending')<br>打回重抓"]
        MarkPending --> Report["输出变化报告"]
    end

    AutoFlag -->|是| AutoScan["command_scan_sessions()"]
    AutoScan --> AutoDetect["detect_and_mark_stale()"]
    AutoDetect --> HasStale{"有本轮新增或变化<br>会话?"}
    HasStale -->|有| AutoArchive["batch.archive_pending(..., ids)<br>只归档本轮目标"]
    HasStale -->|无| Skip["跳过归档"]
    AutoFlag -->|否| JustReport["仅输出报告"]

    %% ─── 时间修复（新增） ───
    Cmd -->|repair-time-context| Repair["command_repair_time_context()"]
    Repair --> BatchFix["分批查询 sent_at IS NULL 的消息"]
    BatchFix --> ResolveLoop["time_resolver.resolve_time_context()<br>解析每条的 time_context"]
    ResolveLoop --> UpdateDB["UPDATE sent_at = ISO时间"]

    subgraph TimeResolver ["时间解析内核 time_resolver.py"]
        TC["原始 time_context<br>如'上午 11:11'"] --> LocalTZ["参考时间转 Asia/Shanghai"]
        LocalTZ --> Clean["去空格 + 全字符串匹配"]
        Clean --> P1{"Pattern 1<br>2025年10月1日 上午 8:33"}
        P1 -->|匹配| FullDate["绝对日期"]
        Clean --> P2{"Pattern 2<br>5月12日 下午 3:56"}
        P2 -->|匹配| MonthDay["月-日 + 参考年"]
        Clean --> P3{"Pattern 3<br>昨天 下午 5:47"}
        P3 -->|匹配| RelativeDay["参考时间 - offset"]
        Clean --> P4{"Pattern 4<br>星期五 上午 10:00"}
        P4 -->|匹配| Weekday["最近一次该星期"]
        Clean --> P5{"Pattern 5<br>上午 11:11"}
        P5 -->|匹配| Today["参考时间的当天"]
        Clean --> P6{"Pattern 6<br>00:03 (24h)"}
        P6 -->|匹配| TimeOnly["参考时间的当天"]
        Clean -->|均不匹配| NotTime["非时间标签<br>-> sent_at 留空"]
    end

    %% ─── 归档单行会话 ───
    Cmd -->|archive-row N| ArchiveRow["command_archive_row(N)"]
    ArchiveRow --> WF["workflow.archive_conversation_row(N)"]
    WF --> Select["navigation.select_existing_conversation()<br>→ native: axnavigate --conversation-row"]
    Select --> TitleCheck{"标题匹配?<br>expected_title"}
    TitleCheck -->|失败| ScrollRetry["侧栏滚动重试<br>scroll_probe_offsets"]
    ScrollRetry --> Select
    TitleCheck -->|成功| LoadTop["history.load_current_to_top()"]

    subgraph LoadTopSub ["加载历史到顶"]
        LoadTop --> TopLoop["快速滚动到顶<br>fast_top_max_rounds 次"]
        TopLoop --> StableCheck{"历史加载稳定?<br>(稳定轮数达标)"}
        StableCheck -->|否| TopLoop
        StableCheck -->|是| Capture["extract_current_conversation()"]
    end

    subgraph ExtractSub ["消息提取 + 时间解析"]
        Capture --> TableParse["解析消息表 AXTable"]
        TableParse --> RowLoop["逐行处理"]
        RowLoop --> SepCheck{"有 AXStaticText<br>分隔符?"}
        SepCheck -->|有| TimeCheck["is_time_label()?<br>→ 非 '新东方云教室' 等"]
        TimeCheck -->|是时间标签| Resolve["resolve_time_context()<br>→ sent_at = ISO日期"]
        TimeCheck -->|不是| SkipSep["跳过(保留上个分隔符)"]
        SepCheck -->|无| NoSep["保留当前上下文"]
        RowLoop --> Bubble["按气泡 X 坐标判方向<br>(left→incoming/right→outgoing)"]
        Bubble --> MsgBuild["组装消息对象<br>(包含 sent_at)"]
    end

    Capture --> DirClassify["directions.classify_current_directions()"]

    subgraph DirClassifySub ["方向分类"]
        DirClassify --> DirCheck{"是否有未知方向<br>文本消息?"}
        DirCheck -->|无| SkipDir["跳过（已全部标注）"]
        DirCheck -->|有| PageLoop["分页扫描方向<br>read_visible_messages()<br>→ 解析时间标签→sent_at"]
        PageLoop --> DirMerge["merge_messages()<br>更新数据库方向 + sent_at"]
        DirMerge --> DoneCheck{"还有 unknown?"}
        DoneCheck -->|有| PageLoop
        DoneCheck -->|无| DirDone
    end

    DirDone --> Save["保存 JSONL 到<br>runtime/conversations/{id}/history-*.jsonl"]
    Save --> DBUpdate["set_conversation_status(complete | client_limit)"]
    DBUpdate --> RestoreSel["finally: 恢复原始选中会话"]

    %% ─── 批量归档 ───
    Cmd -->|archive-pending| Batch["batch.archive_pending(limit)"]
    Batch --> FetchPending["database.pending_conversations()<br>获取 pending 列表"]
    FetchPending --> FilterPending["按过滤规则排除 → ignored"]
    FilterPending --> BatchLoop["逐条 archive_conversation_row()"]
    BatchLoop --> NavFail{"导航失败?"}
    NavFail -->|连续N次失败| Stop["提前停止"]
    NavFail -->|成功| NextTask["下一条"]
    NextTask -->|还有任务| BatchLoop
    Stop --> BatchRestore["恢复原始选中会话"]

    %% ─── 后台归档 ───
    Cmd -->|archive-pending-bg| BgJob["jobs.start_archive_pending_job()"]
    BgJob --> Fork["subprocess.Popen → 后台子进程"]
    Fork --> JobMeta["写入 active-archive-job.json"]

    Cmd -->|archive-job-status| JobStatus["jobs.archive_job_status()"]
    JobStatus --> CheckPID{"进程在运行?"}
    CheckPID -->|是| Running["状态: running"]
    CheckPID -->|否| Exited["状态: exited"]
    JobStatus --> ReportStatus["读取最新 batch-*.json"]
    ReportStatus --> Estimate["估算剩余时间"]
    Estimate --> Decision["决策建议: 等待/启动下一批/导出"]

    %% ─── 导出 ───
    Cmd -->|export-completed| Export["exporting.export_completed()"]
    Export --> Query["查询已完成会话"]
    Query --> ForEachConv["逐条 export_conversation()"]
    ForEachConv --> JSONL["写入 messages.jsonl"]
    ForEachConv --> MD["生成 archive.md<br>标题用 sent_at 显示绝对日期<br>如'2026-06-17 11:11'"]

    %% ─── 摘要 ───
    Cmd -->|summarize ID| Sum["openclaw.summarize_archive()"]
    Sum --> ReadMD["读取 exports/{id}/archive.md"]
    ReadMD --> CallOC["调用 openclaw agent --json<br>不含 --deliver"]
    CallOC --> SaveSum["写入 summary.md"]

    %% ─── 状态 ───
    Cmd -->|status| Status["command_status() → database.status()"]
    Cmd -->|inspect| Inspect["command_inspect()<br>全量 Accessibility 树"]
    Cmd -->|analyze-layout| Layout["command_analyze_layout()<br>识别 UI 区域"]

    %% ─── 样式 ───
    classDef cli fill:#e1f5fe,stroke:#01579b
    classDef native fill:#fff3e0,stroke:#e65100
    classDef db fill:#e8f5e9,stroke:#1b5e20
    classDef file fill:#f3e5f5,stroke:#4a148c
    classDef flow fill:#fce4ec,stroke:#880e4f
    classDef decision fill:#fff9c4,stroke:#f57f17
    classDef new fill:#e0f7fa,stroke:#006064,stroke-width:2px
    class Inc,AutoScan,AutoDetect,HasStale,AutoArchive,Skip,JustReport,Repair,BatchFix,ResolveLoop,UpdateDB,TimeResolver,TimeCheck,Resolve new
```

## 流程说明

### 0. 入口
`bin/wecomcatch` 设置 Python 路径后执行 `wecomcatch.cli.main()`，argparse 分发到 24 个子命令。

### 1. 扫描侧栏 (scan-sessions)
通过原生工具 `axnavigate --list-conversations` 读取企业微信侧栏列表。每行提取标题、预览、可见时间，生成 `candidate`。经过过滤规则注入后写入数据库的 `conversation_registry` 和 `conversation_observations` 表。

### 2. 单会话归档 (archive-row N) — 核心流程
- **选择会话**：`axnavigate --conversation-row N`，带标题校验，失败自动滚侧重试
- **加载历史**：`load_current_to_top` 反复滚动到消息区顶部，直到稳定
- **提取消息**：`extract_current_conversation`
  - 解析 Accessibility 消息表
  - **分隔符过滤**：跳过文件名/人名等非时间标签（如 "新东方云教室"、"第11讲卤代烃 笔记.pdf"）
  - **时间解析**：真正的时间标签（"上午 11:11"、"昨天 下午 5:47"）→ `resolve_time_context()` → 绝对日期 → `sent_at`
  - 按气泡 X 坐标判方向（left→incoming, right→outgoing）
- **方向补扫**：分页扫描补全 unknown 方向（同样解析时间标签）
- **保存**：消息写入 JSONL，同时入库 SQLite（含 `sent_at`）
- **恢复**：finally 块恢复原始选中会话

### 3. 增量检测 (check-incremental) — 新增
- 对比每个已归档会话最近两次观测记录的 `observed_subtitle`（侧栏预览文本）
- 对比最后一次成功归档前的基线 observation 与最新 observation。
- 预览文本、未读提示或归一化后的可见时间发生变化 → 追加 `pending` 状态。
- `--auto` 模式执行 `scan-sessions → detect → archive-pending`，但只归档本轮新增或变化的会话。

### 4. 批量归档 (archive-pending)
从数据库取 pending 列表，逐条调 `archive_conversation_row`。连续导航失败达上限则提前停止。

### 5. 时间修复 (repair-time-context) — 新增
回修所有 `sent_at IS NULL` 的已有消息：
- 分批（500/批）读取 `time_context` + `created_at`
- `resolve_time_context(time_context, created_at)` → 先转换为 `Asia/Shanghai`，再解析为带 `+08:00` 的绝对日期
- 更新 `sent_at`

### 6. 导出与摘要
- `export-completed`：生成 `messages.jsonl` + Markdown。Markdown 标题优先用 `sent_at` 显示 `2026-06-17 11:11`
- `summarize`：调用 OpenClaw 生成 AI 摘要

### 核心组件

**原生工具**（编译自 `native/*.m`，懒缓存）：
| 工具 | 来源 | 用途 |
|------|------|------|
| `axdump` | `AXDump.m` | 全量 Accessibility 树 |
| `axnavigate` | `AXNavigate.m` | 会话选择、侧栏滚动、行列表 |
| `axscrollmessages` | `AXScrollMessages.m` | 消息区滚动 |
| `axvisiblemessages` | `AXVisibleMessages.m` | 可见消息行 |

**关键模块**：
| 模块 | 路径 | 职责 |
|------|------|------|
| 时间解析 | `time_resolver.py` | 企微时间格式 → `Asia/Shanghai` 绝对 datetime |
| 过滤规则 | `filtering.py` | 按标题/预览正则排除/包含 |
| 数据库 | `database.py` | registry → observations → archive_log 三表体系 |
| 运行产物 | `runtime/runs/`、`runtime/jobs/` | 每次运行的报告 + 后台任务元信息 |
