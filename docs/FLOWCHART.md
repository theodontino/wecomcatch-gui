# WeComCatch 运行流程

```mermaid
flowchart TD
    Start["sync-start"] --> Running{"已有同步任务运行?"}
    Running -->|是| Existing["返回现有任务状态，不重复启动"]
    Running -->|否| FullScan["从底部到顶部扫描可见会话行"]
    FullScan --> Guard{"窗口尺寸稳定且覆盖率 ≥ 99%?"}
    Guard -->|否| Abort["安全中止，不写入本轮扫描"]
    Guard -->|是| Observe["记录标题、预览、未读、原始时间标签"]
    Observe --> Resolve["按 Asia/Shanghai 解析 observed_message_at"]
    Resolve --> Compare{"与成功归档基线比较"}
    Compare -->|新会话| Target["加入本轮目标 ID"]
    Compare -->|绝对时间前进| Target
    Compare -->|同一时间桶但预览/未读变化| Target
    Compare -->|无变化| Skip["跳过"]
    Retry["上一轮未完成且本轮仍可见"] --> Target
    Target --> Manifest["写入目标 manifest"]
    Manifest --> Worker["后台逐会话只读归档"]
    Worker --> Merge["按消息序列合并去重"]
    Merge --> Baseline["成功后固化 last_observed_message_at"]
    Baseline --> Export["export / summarize"]
```

公开归档入口只有 `sync-start`。局部扫描、手工选行和无目标的全 pending 归档
不再作为 CLI 指令提供。
