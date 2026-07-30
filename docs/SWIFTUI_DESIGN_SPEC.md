# WCG SwiftUI 原生界面设计规范

> 基于 GitHub issue #7（WCG SwiftUI 原生界面：分阶段本机适配 → 子进程嵌入 → 签名分发）  
> 设计稿路径：`.design/wcg-swiftui-native/`  
> 适用版本：macOS 26+ (Tahoe)，Liquid Glass 原生支持  
> 兼容降级：macOS 14+，使用 `.regularMaterial` 替代 `.glassEffect()`  
> 分阶段策略：第一版只做本机适配（SwiftUI 壳连接用户已运行的 FastAPI 后端，不嵌入 Python、不打包依赖）；子进程嵌入、依赖打包与 .app 分发为后续阶段，详见第 14 章。

---

## 1. 整体架构

### 1.1 窗口结构

```
┌──────────────────────────────────────────────────┐
│  ● ● ●  [Traffic Lights]                        │  ← 系统标题栏
├──────────┬───────────────────────────────────────┤
│          │  页面标题            [操作按钮] [主题]  │  ← 工具栏 (52px)
│  侧边栏   ├───────────────────────────────────────┤
│  (240px) │                                       │
│          │  内容区域 (可滚动)                      │
│  导航项   │                                       │
│          │                                       │
│  分组标签 │                                       │
│          │                                       │
├──────────┤                                       │
│ 状态指示器 │                                       │
└──────────┴───────────────────────────────────────┘
```

### 1.2 SwiftUI 主结构

```swift
import SwiftUI

@main
struct WCGApp: App {
    @State private var appModel = AppModel()

    var body: some Scene {
        WindowGroup {
            MainView()
                .environment(appModel)
                .frame(minWidth: 960, minHeight: 600)
        }
        .windowStyle(.titleBar)
        .windowToolbarStyle(.unified)

        // 菜单栏常驻
        MenuBarExtra("WCG", systemImage: "tray.full") {
            MenuBarView()
                .environment(appModel)
        }
        .menuBarExtraStyle(.window)
    }
}

struct MainView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(240)
        } detail: {
            DetailContainer()
        }
    }
}
```

### 1.3 后端连接策略（分阶段）

**阶段一（第一版，本机适配）**：SwiftUI app 不嵌入 Python，连接用户本机已运行的 FastAPI 后端。开发者或用户通过 `make gui` 或 `bin/wecomcatch gui` 启动后端，SwiftUI app 只负责探测后端是否在线并调用 HTTP API。

```swift
@Observable
final class AppModel {
    var apiBaseURL: URL = URL(string: "http://127.0.0.1:3210")!
    var backendStatus: BackendStatus = .unknown

    func probeBackend() async {
        do {
            let (_, response) = try await URLSession.shared.data(
                from: apiBaseURL.appendingPathComponent("api/v1/overview")
            )
            if let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) {
                backendStatus = .running
            } else {
                backendStatus = .error
            }
        } catch {
            backendStatus = .stopped  // 后端未启动，提示用户运行 make gui
        }
    }
}

enum BackendStatus {
    case unknown, running, stopped, error
}
```

后端未就绪时，UI 显示明确提示与启动命令（`make gui`），不静默失败。健康检查在 app 启动时与后端失联时触发。

**阶段二（后续规划，子进程嵌入）**：将 Python 解释器与依赖打包进 `.app`，由 SwiftUI app 通过 `Process` 启动 `bin/wecomcatch gui` 子进程并管理生命周期。此方案需先解决 Python 运行时分发、依赖打包、崩溃恢复与退出清理，属于 #7 后期阶段，不在第一版实现。参考骨架：

```swift
// 阶段二参考，第一版不实现
@Observable
final class AppModel {
    var pythonProcess: Process?
    // 启动嵌入的 python3 运行 bin/wecomcatch gui
    // 依赖通过 Bundle.main 加载打包资源
}
```

---

## 2. 设计令牌

### 2.1 颜色系统

使用 Apple System Colors，在 Asset Catalog 中定义：

| 语义令牌 | 浅色值 | 深色值 | 用途 |
|---------|--------|--------|------|
| `.accentColor` | `#007AFF` | `#0A84FF` | 主操作色、选中高亮 |
| `.success` | `#34C759` | `#30D158` | 成功状态、运行中 |
| `.warning` | `#FF9500` | `#FF9F0A` | 警告状态、高优先级 |
| `.error` | `#FF3B30` | `#FF453A` | 错误状态、异常 |
| `.info` | `#5AC8FA` | `#64D2FF` | 信息提示 |

```swift
extension Color {
    static let wcgSuccess = Color.green
    static let wcgWarning = Color.orange
    static let wcgError = Color.red
    static let wcgInfo = Color.cyan
}
```

### 2.2 排版

| 角色 | 字体 | 大小 | 字重 |
|------|------|------|------|
| 页面标题 | `.system` | 15pt | `.semibold` |
| 区段标题 | `.system` | 13pt | `.semibold` |
| 卡片标题 | `.system` | 14pt | `.semibold` |
| 正文 | `.system` | 13pt | `.regular` |
| 辅助文字 | `.system` | 12pt | `.regular` |
| 标签文字 | `.system` | 11pt | `.semibold` |
| 数据数字 | `.monospaced` | 28pt | `.bold` |
| 技术数据 | `.monospaced` | 11-12pt | `.regular` |

```swift
extension Font {
    static let wcgTitle = Font.system(size: 15, weight: .semibold)
    static let wcgSection = Font.system(size: 13, weight: .semibold)
    static let wcgBody = Font.system(size: 13, weight: .regular)
    static let wcgCaption = Font.system(size: 12, weight: .regular)
    static let wcgLabel = Font.system(size: 11, weight: .semibold)
    static let wcgMetric = Font.monospaced(size: 28).bold()
    static let wcgMono = Font.monospaced(size: 11)
}
```

### 2.3 间距与圆角

| 令牌 | 值 | 用途 |
|------|----|----|
| spacing-xs | 4pt | 图标与文字间隙 |
| spacing-sm | 8pt | 紧凑间距 |
| spacing-md | 12pt | 卡片内间距 |
| spacing-lg | 16pt | 卡片内边距 |
| spacing-xl | 24pt | 区段间距 |
| spacing-2xl | 32pt | 大区间距 |
| radius-sm | 8pt | 控件、输入框 |
| radius-md | 12pt | 卡片 |
| radius-lg | 16pt | 面板 |
| radius-pill | 999pt | 药丸按钮 |

---

## 3. Liquid Glass 实现

### 3.1 主版本（macOS 26+）

```swift
// 侧边栏 — NavigationSplitView 自动获得 Liquid Glass 材质
// 无需额外修饰符，系统自动处理

// 工具栏 — 自动获得 Liquid Glass 材质
.toolbar {
    ToolbarItem(placement: .principal) {
        Text(pageTitle).font(.wcgTitle)
    }
    ToolbarItemGroup(placement: .primaryAction) {
        Button("立即同步") { }
            .glassEffect(.regular.tint(.accentColor).interactive())
        Button {
            themeToggle()
        } label: {
            Image(systemName: "circle.lefthalf.filled")
        }
        .glassEffect(.regular)
    }
}

// 卡片组件
struct GlassCard<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        content
            .padding(16)
            .glassEffect(.regular)
            .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}

// 导航高亮项
List(selection: $selectedPage) {
    Section("工作流") {
        Label("同步与日志", systemImage: "arrow.down").tag(Page.sync)
        Label("处理流水线", systemImage: "line.3.horizontal.decrease").tag(Page.pipeline)
        Label("异常中心", systemImage: "exclamationmark.triangle").tag(Page.exceptions)
        Label("中转仓库", systemImage: "paperplane").tag(Page.handoff)
    }
}
// List selection 自动获得 Liquid Glass 高亮
```

### 3.2 兼容降级（macOS 14-15）

```swift
struct GlassCard<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        if #available(macOS 26, *) {
            content
                .padding(16)
                .glassEffect(.regular)
                .clipShape(RoundedRectangle(cornerRadius: 12))
        } else {
            content
                .padding(16)
                .background(.regularMaterial)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(.white.opacity(0.1), lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.06), radius: 2, y: 1)
        }
    }
}
```

### 3.3 按钮样式

```swift
struct WCGButtonStyle: ButtonStyle {
    enum Variant { case primary, secondary, ghost, destructive }
    let variant: Variant

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .semibold))
            .padding(.horizontal, 14)
            .frame(height: 32)
            .foregroundStyle(foregroundColor)
            .background(backgroundColor)
            .clipShape(Capsule())
            .overlay(
                Capsule()
                    .strokeBorder(.white.opacity(0.12), lineWidth: 1)
            )
            .overlay(
                Capsule()
                    .strokeBorder(.white.opacity(0.2), lineWidth: 0.5)
                    .blur(radius: 0.5)
                    .offset(y: -0.5)
            )
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
    }

    private var foregroundColor: Color {
        switch variant {
        case .primary: return .white
        case .secondary: return .primary
        case .ghost: return .secondary
        case .destructive: return .white
        }
    }

    private var backgroundColor: Color {
        switch variant {
        case .primary: return .accentColor.opacity(0.7)
        case .secondary: return Color(nsColor: .controlBackgroundColor).opacity(0.5)
        case .ghost: return .clear
        case .destructive: return .red
        }
    }
}
```

---

## 4. 侧边栏

### 4.1 导航结构

```swift
struct SidebarView: View {
    @Environment(AppModel.self) private var appModel
    @Binding var selectedPage: Page

    var body: some View {
        VStack(spacing: 0) {
            // 状态指示器（底部）
            Spacer()
            BackendStatusBadge(status: appModel.backendStatus)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
        }
        .toolbar {
            // 侧边栏顶部预留空间给交通灯按钮
        }
    }
}

enum Page: String, CaseIterable, Identifiable {
    case overview
    case sync, pipeline, exceptions, handoff
    case summaries, reports
    case settings, about

    var id: String { rawValue }
    var label: String { /* 返回中文标签 */ }
    var icon: String { /* 返回 SF Symbol 名称 */ }
    var group: NavGroup? { /* 返回分组 */ }
}

enum NavGroup: String {
    case workflow = "工作流"
    case tools = "附加工具"
    case system = "系统"
}
```

### 4.2 导航分组

| 分组 | 页面 |
|------|------|
| （无标签） | 概览 |
| 工作流 | 同步与日志、处理流水线、异常中心、中转仓库 |
| 附加工具 | 批量增量摘要、日报与周报 |
| 系统 | 设置与隐私、关于 |

### 4.3 状态指示器

```swift
struct BackendStatusBadge: View {
    let status: BackendStatus
    var body: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(statusColor)
                .frame(width: 8, height: 8)
                .shadow(color: statusColor, radius: 3)
            Text(statusLabel)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(.secondary)
            Spacer()
            Text(":3210")
                .font(.monospaced(size: 10))
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 10)
        .padding(.horizontal, 16)
    }
}
```

---

## 5. 概览页

### 5.1 布局结构

```
┌─────────────────────────────────────────────────┐
│ 指标卡片网格 (4列)                                │
│ ┌─────┐ ┌─────┐ ┌─────┐ ┌─────┐                │
│ │12,847│ │ 47  │ │1,203│ │  3  │                │
│ │归档  │ │队列  │ │中转  │ │异常  │                │
│ └─────┘ └─────┘ └─────┘ └─────┘                │
│                                                 │
│ 三层处理流水线                                    │
│ ┌──────────┐ → ┌──────────┐ → ┌──────────┐      │
│ │确定性初筛  │   │LLM 筛选   │   │人工处理   │      │
│ │运行中      │   │待命       │   │3 项待处理  │      │
│ │847/1200   │   │12/8       │   │重名2 失败1 │      │
│ └──────────┘   └──────────┘   └──────────┘      │
│                                                 │
│ 最近活动                                         │
│ 09:32 [扫描] 归档扫描完成，新增 47 条             │
│ 09:30 [LLM]  LLM 筛选批次完成，8 条发布          │
│ 09:15 [ST]   中转包已收到回执                    │
│ 08:45 [异常]  会话无法匹配花名册                  │
│ 08:30 [扫描]  自动同步启动                       │
│                                                 │
│ [开始同步] [查看流水线] [处理异常(3)]              │
└─────────────────────────────────────────────────┘
```

### 5.2 SwiftUI 实现

```swift
struct OverviewPage: View {
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                // 1. 指标卡片网格
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 16), count: 4), spacing: 16) {
                    MetricCard(icon: "bubble.left.and.bubble.right", value: "12,847", label: "归档消息总数", badge: .success("+47"), accentColor: .accentColor)
                    MetricCard(icon: "line.3.horizontal.decrease", value: "47", label: "待处理队列", badge: .warning("12 高优先级"), accentColor: .orange)
                    MetricCard(icon: "paperplane", value: "1,203", label: "ST 中转包", badge: .success("本周 +89"), accentColor: .green)
                    MetricCard(icon: "exclamationmark.triangle", value: "3", label: "异常条目", badge: .error("需处理"), accentColor: .red)
                }

                // 2. 三层处理流水线
                GlassCard {
                    VStack(alignment: .leading, spacing: 12) {
                        Text("三层处理流水线").font(.wcgSection)
                        HStack(spacing: 12) {
                            PipelineStageCard(stage: .deterministic)
                            Image(systemName: "chevron.right").foregroundStyle(.secondary)
                            PipelineStageCard(stage: .llm)
                            Image(systemName: "chevron.right").foregroundStyle(.secondary)
                            PipelineStageCard(stage: .manual)
                        }
                    }
                }

                // 3. 最近活动
                GlassCard {
                    VStack(alignment: .leading, spacing: 12) {
                        Text("最近活动").font(.wcgSection)
                        VStack(spacing: 0) {
                            ActivityRow(time: "09:32", tag: "扫描", tagColor: .secondary, text: "归档扫描完成，新增 47 条消息进入候选池")
                            ActivityRow(time: "09:30", tag: "LLM", tagColor: .green, text: "LLM 筛选批次完成，12 条片段中 8 条发布到中转")
                            ActivityRow(time: "09:15", tag: "ST", tagColor: .green, text: "中转包 pkg-20260730-003 已收到 Student Track 回执")
                            ActivityRow(time: "08:45", tag: "异常", tagColor: .red, text: "会话 C-2847 无法匹配花名册，已进入异常队列")
                            ActivityRow(time: "08:30", tag: "扫描", tagColor: .secondary, text: "自动同步启动，水位线 2026-07-28 09:00")
                        }
                    }
                }

                // 4. 快捷操作
                HStack(spacing: 10) {
                    Button { } label: {
                        Label("开始同步", systemImage: "arrow.down")
                    }.buttonStyle(WCGButtonStyle(variant: .primary))

                    Button { } label: {
                        Label("查看流水线", systemImage: "line.3.horizontal.decrease")
                    }.buttonStyle(WCGButtonStyle(variant: .secondary))

                    Button { } label: {
                        Label("处理异常 (3)", systemImage: "exclamationmark.triangle")
                    }.buttonStyle(WCGButtonStyle(variant: .ghost))
                }
            }
            .padding(24)
        }
        .navigationTitle("概览")
    }
}
```

### 5.3 组件

#### 指标卡片

```swift
struct MetricCard: View {
    let icon: String
    let value: String
    let label: String
    let badge: BadgeContent
    let accentColor: Color

    var body: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Image(systemName: icon)
                        .font(.system(size: 18))
                        .foregroundStyle(accentColor)
                        .frame(width: 32, height: 32)
                        .background(accentColor.opacity(0.15))
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    Spacer()
                    Badge(content: badge)
                }
                Text(value)
                    .font(.wcgMetric)
                    .monospacedDigit()
                Text(label)
                    .font(.wcgCaption)
                    .foregroundStyle(.secondary)
            }
        }
    }
}
```

#### 流水线阶段卡片

```swift
struct PipelineStageCard: View {
    let stage: PipelineStage

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Image(systemName: stage.icon)
                    .font(.system(size: 18))
                    .foregroundStyle(stage.color)
                    .frame(width: 36, height: 36)
                    .background(stage.color.opacity(0.18))
                    .clipShape(Circle())
                VStack(alignment: .leading, spacing: 4) {
                    Text(stage.title).font(.system(size: 14, weight: .semibold))
                    Badge(content: stage.badge)
                }
            }
            Text(stage.description)
                .font(.system(size: 12))
                .foregroundStyle(.secondary)
                .lineLimit(2)
            Text(stage.progressText)
                .font(.monospaced(size: 11))
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.4))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}
```

---

## 6. 处理流水线页

### 6.1 布局结构

```
┌──────────────────────────────────────────────────┐
│ [开始扫描] [暂停]                    [主题切换]    │
├──────────────────────────────────────────────────┤
│ 阶段卡片 (3列，带进度条)                           │
│ ┌──────────┐  ┌──────────┐  ┌──────────┐         │
│ │确定性初筛  │  │LLM 筛选  │  │人工处理   │         │
│ │▓▓▓▓▓░░░  │  │░░░░░░░░  │  │          │         │
│ │847/47    │  │12/8/94%  │  │重名2 失败1│         │
│ └──────────┘  └──────────┘  └──────────┘         │
│                                                  │
│ 队列统计 (4列)                                    │
│ [待处理 47] [处理中 0] [已完成 847] [已发布 1,203]  │
│                                                  │
│ LLM 模型状态                                      │
│ 模型: Qwen3.6-35B    上次运行: 09:30             │
│ 端点: 127.0.0.1:1234 成功率: 94.2%              │
│ 推理强度: low         总Token: 1.2M             │
│ 超时: 30s             状态: 已连接               │
│                                                  │
│ 候选队列预览 (表格)                               │
│ 编号   来源会话    摘要              状态    操作  │
│ M001   C-2847     课后反馈          待筛选   →    │
│ M002   C-3091     课程咨询          待筛选   →    │
│ M003   C-3145     作业提交          已发布   →    │
└──────────────────────────────────────────────────┘
```

### 6.2 SwiftUI 实现

```swift
struct PipelinePage: View {
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                // 阶段卡片
                HStack(spacing: 8) {
                    PipelineStageDetail(stage: .deterministic)
                    Image(systemName: "chevron.right").foregroundStyle(.secondary)
                    PipelineStageDetail(stage: .llm)
                    Image(systemName: "chevron.right").foregroundStyle(.secondary)
                    PipelineStageDetail(stage: .manual)
                }

                // 队列统计
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
                    StatCard(label: "待处理", value: "47", badge: .warning("47"))
                    StatCard(label: "处理中", value: "0", badge: .neutral("0"))
                    StatCard(label: "已完成", value: "847", badge: .success("847"))
                    StatCard(label: "已发布", value: "1,203", badge: .success("1,203"))
                }

                // LLM 模型状态
                GlassCard {
                    VStack(alignment: .leading, spacing: 12) {
                        Text("LLM 模型状态").font(.wcgSection)
                        HStack(alignment: .top, spacing: 32) {
                            VStack(spacing: 8) {
                                KVRow(label: "模型", value: "Qwen3.6-35B", mono: true)
                                KVRow(label: "端点", value: "127.0.0.1:1234/v1", mono: true)
                                KVRow(label: "推理强度", value: "low", mono: true)
                                KVRow(label: "超时", value: "30s", mono: true)
                            }
                            VStack(spacing: 8) {
                                KVRow(label: "上次运行", value: "09:30", mono: true)
                                KVRow(label: "成功率", value: "94.2%", mono: true)
                                KVRow(label: "总 Token", value: "1.2M", mono: true)
                                KVRow(label: "状态", value: "已连接", badge: .success("已连接"))
                            }
                        }
                    }
                }

                // 候选队列预览
                GlassCard {
                    VStack(alignment: .leading, spacing: 0) {
                        Text("候选队列预览").font(.wcgSection).padding(.bottom, 12)
                        CandidateQueueTable()
                    }
                }
            }
            .padding(24)
        }
        .navigationTitle("处理流水线")
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                Button("开始扫描") { }.buttonStyle(WCGButtonStyle(variant: .primary))
                Button("暂停") { }.buttonStyle(WCGButtonStyle(variant: .secondary))
            }
        }
    }
}
```

### 6.3 进度条

```swift
struct ProgressBar: View {
    let progress: Double // 0.0 - 1.0
    let color: Color

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: 3)
                    .fill(Color(nsColor: .controlBackgroundColor))
                RoundedRectangle(cornerRadius: 3)
                    .fill(color)
                    .frame(width: geo.size.width * progress)
            }
        }
        .frame(height: 6)
    }
}
```

### 6.4 候选队列表格

```swift
struct CandidateQueueTable: View {
    var body: some View {
        VStack(spacing: 0) {
            // 表头
            HStack(spacing: 12) {
                Text("编号").frame(width: 60, alignment: .leading)
                Text("来源会话").frame(width: 120, alignment: .leading)
                Text("摘要").frame(maxWidth: .infinity, alignment: .leading)
                Text("状态").frame(width: 80, alignment: .leading)
                Text("操作").frame(width: 60, alignment: .center)
            }
            .font(.wcgLabel)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 16)
            .padding(.vertical, 8)

            Divider()

            // 数据行
            ForEach(candidates) { candidate in
                HStack(spacing: 12) {
                    Text(candidate.shortId).font(.monospaced(size: 12).bold()).foregroundStyle(.accentColor)
                        .frame(width: 60, alignment: .leading)
                    Text(candidate.conversationId).font(.system(size: 12))
                        .frame(width: 120, alignment: .leading)
                    Text(candidate.summary).font(.system(size: 12))
                        .frame(maxWidth: .infinity, alignment: .leading).lineLimit(1)
                    Badge(content: candidate.statusBadge)
                        .frame(width: 80, alignment: .leading)
                    Image(systemName: "chevron.right")
                        .frame(width: 60)
                        .foregroundStyle(.secondary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                Divider()
            }
        }
    }
}
```

---

## 7. 设置与隐私页

### 7.1 布局结构

```
┌──────────────────────────────────────────────────┐
│ 设置与隐私                              [主题切换]  │
├──────────────────────────────────────────────────┤
│ 通用                                              │
│  主题模式          [跟随系统][浅色][深色]           │
│  自动同步          (●)  每 5 分钟自动扫描归档       │
│  同步间隔          [- 5 +] 分钟                    │
│  开机自启动        ( )  登录时自动启动 WCG          │
│                                                  │
│ 过滤规则                                          │
│  水位线            [2026-07-28 09:00]             │
│  花名册路径        [~/Library/.../roster.json] [📂]│
│  会话映射          [~/Library/.../conv_map.json] [📂]│
│  关键词过滤        [课后反馈, 课程咨询, ...]        │
│                                                  │
│ 模型配置                                          │
│  API 端点          [127.0.0.1:1234/v1]            │
│  模型名称          [Qwen3.6-35B]                  │
│  推理强度          [low][medium][high]            │
│  超时时间          [- 30 +] 秒                    │
│                                                  │
│ Student Track 中转                                │
│  中转根目录        [~/Library/.../Exchange] [📂]  │
│  Source ID         [wcg-default]                 │
│  协议版本          v1 (只读)                      │
│                                                  │
│ 隐私边界                                          │
│  仅监听 127.0.0.1  (●) (锁定，不可关闭)            │
│  不下载附件        (●)                            │
│  不发送消息        (●) (锁定，不可关闭)            │
│  日志脱敏          (●)                            │
└──────────────────────────────────────────────────┘
```

### 7.2 SwiftUI 实现

```swift
struct SettingsPage: View {
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingsSection("通用", icon: "house") {
                    Picker("主题模式", selection: $themeMode) {
                        Text("跟随系统").tag(ThemeMode.system)
                        Text("浅色").tag(ThemeMode.light)
                        Text("深色").tag(ThemeMode.dark)
                    }
                    .pickerStyle(.segmented)

                    Toggle("自动同步", isOn: $autoSync)
                    Stepper("同步间隔: \(syncInterval) 分钟", value: $syncInterval, in: 1...60)
                    Toggle("开机自启动", isOn: $autoLaunch)
                }

                SettingsSection("过滤规则", icon: "line.3.horizontal.decrease") {
                    TextField("水位线", text: $watermark)
                    PathPicker(label: "花名册路径", path: $rosterPath)
                    PathPicker(label: "会话映射", path: $convMapPath)
                    TextEditor(text: $keywords)
                        .frame(minHeight: 60)
                }

                SettingsSection("模型配置", icon: "play.circle") {
                    TextField("API 端点", text: $apiEndpoint)
                    TextField("模型名称", text: $modelName)
                    Picker("推理强度", selection: $reasoningEffort) {
                        Text("low").tag("low")
                        Text("medium").tag("medium")
                        Text("high").tag("high")
                    }
                    .pickerStyle(.segmented)
                    Stepper("超时: \(timeout)s", value: $timeout, in: 10...120)
                }

                SettingsSection("Student Track 中转", icon: "paperplane") {
                    PathPicker(label: "中转根目录", path: $exchangeRoot)
                    TextField("Source ID", text: $sourceId)
                    LabeledContent("协议版本") { Text("v1").foregroundStyle(.secondary) }
                }

                SettingsSection("隐私边界", icon: "lock.shield") {
                    LockedToggle("仅监听 127.0.0.1", isOn: true, locked: true)
                    LockedToggle("不下载附件", isOn: true, locked: false)
                    LockedToggle("不发送消息", isOn: true, locked: true)
                    LockedToggle("日志脱敏", isOn: true, locked: false)
                }
            }
            .padding(24)
            .frame(maxWidth: 720)
        }
        .navigationTitle("设置与隐私")
    }
}
```

### 7.3 组件

#### 设置区段容器

```swift
struct SettingsSection<Content: View>: View {
    let title: String
    let icon: String
    @ViewBuilder let content: Content

    var body: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Image(systemName: icon).foregroundStyle(.secondary)
                    Text(title).font(.wcgSection)
                }
                content
            }
        }
    }
}
```

#### 路径选择器

```swift
struct PathPicker: View {
    let label: String
    @Binding var path: String

    var body: some View {
        HStack {
            TextField(label, text: $path)
                .textFieldStyle(.roundedBorder)
            Button {
                let panel = NSOpenPanel()
                panel.canChooseDirectories = true
                panel.canChooseFiles = true
                if panel.runModal() == .OK {
                    path = panel.url?.path ?? path
                }
            } label: {
                Image(systemName: "folder")
            }
            .buttonStyle(.borderless)
        }
    }
}
```

#### 锁定开关

```swift
struct LockedToggle: View {
    let label: String
    let isOn: Bool
    let locked: Bool

    var body: some View {
        HStack {
            Toggle(label, isOn: .constant(isOn))
                .disabled(locked)
            if locked {
                Image(systemName: "lock.fill")
                    .foregroundStyle(.secondary)
                    .font(.system(size: 11))
            }
        }
    }
}
```

---

## 8. Badge 组件

```swift
enum BadgeContent {
    case success(String)
    case warning(String)
    case error(String)
    case neutral(String)

    var text: String {
        switch self {
        case .success(let t), .warning(let t), .error(let t), .neutral(let t): return t
        }
    }

    var color: Color {
        switch self {
        case .success: return .green
        case .warning: return .orange
        case .error: return .red
        case .neutral: return .secondary
        }
    }
}

struct Badge: View {
    let content: BadgeContent

    var body: some View {
        Text(content.text)
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(content.color)
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .background(content.color.opacity(0.15))
            .clipShape(Capsule())
    }
}
```

---

## 9. 深色模式

### 9.1 自动适配

```swift
@main
struct WCGApp: App {
    @AppStorage("themeMode") private var themeMode = "system"

    var body: some Scene {
        WindowGroup {
            MainView()
                .preferredColorScheme(colorScheme)
        }
    }

    private var colorScheme: ColorScheme? {
        switch themeMode {
        case "light": return .light
        case "dark": return .dark
        default: return nil
        }
    }
}
```

### 9.2 Liquid Glass 在深色模式下的行为

Liquid Glass 材质自动适配深色模式：
浅色模式：白色基底，低透明度，透出背后色彩
深色模式：黑色基底，低透明度，透出背后色彩并加暗
无需任何额外代码，系统自动处理材质转换

---

## 10. MenuBarExtra

```swift
struct MenuBarView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Circle().fill(statusColor).frame(width: 8, height: 8)
                Text("Python 后端运行中")
                Spacer()
                Text(":3210").font(.monospaced(size: 10)).foregroundStyle(.secondary)
            }

            Divider()

            VStack(alignment: .leading, spacing: 4) {
                Text("队列概览").font(.wcgLabel)
                Label("待处理 47", systemImage: "tray")
                Label("异常 3", systemImage: "exclamationmark.triangle")
                Label("今日发布 89", systemImage: "paperplane")
            }

            Divider()

            Button("打开主窗口") { NSApp.activate(ignoringOtherApps: true) }
            Button("立即同步") { }
            Divider()
            Button("退出 WCG") { NSApp.terminate(nil) }
        }
        .padding(12)
        .frame(width: 240)
    }
}
```

---

## 11. Dock 徽章

```swift
// 在 AppModel 中更新 Dock 角标
extension AppModel {
    func updateDockBadge(count: Int) {
        NSApp.dockTile.badgeLabel = count > 0 ? "\(count)" : nil
    }
}
```

---

## 12. 系统快捷键

```swift
struct MainView: View {
    var body: some View {
        DetailContainer()
            .keyboardShortcut("1", modifiers: .command) // 概览
        // .keyboardShortcut("2", modifiers: .command) // 同步
        // .keyboardShortcut("3", modifiers: .command) // 流水线
        // ...
    }
}
```

---

## 13. API 集成

```swift
@Observable
final class APIClient {
    let baseURL: URL

    func fetchOverview() async throws -> OverviewData {
        let url = baseURL.appendingPathComponent("/api/overview")
        let (data, _) = try await URLSession.shared.data(from: url)
        return try JSONDecoder().decode(OverviewData.self, from: data)
    }

    func triggerSync() async throws {
        var request = URLRequest(url: baseURL.appendingPathComponent("/api/sync"))
        request.httpMethod = "POST"
        let (_, _) = try await URLSession.shared.data(for: request)
    }

    func fetchPipelineStatus() async throws -> PipelineStatus {
        let url = baseURL.appendingPathComponent("/api/pipeline/status")
        let (data, _) = try await URLSession.shared.data(from: url)
        return try JSONDecoder().decode(PipelineStatus.self, from: data)
    }
}
```

---

## 14. 实现优先级与阶段规划

### 14.1 第一版（本机适配，不打包）

目标：在开发者本机跑通 SwiftUI 壳 + 现有 FastAPI 后端，验证原生体验与 API 对接。不嵌入 Python、不分发 .app。前置条件：用户本机已 `make gui-install` 并能 `make gui` 启动后端；SwiftUI app 作为独立 Xcode 项目开发，HTTP 调用现有 API，不修改后端代码。

| 优先级 | 模块 | 说明 |
|--------|------|------|
| P0 | 窗口骨架 + 侧边栏 | NavigationSplitView + 10 项导航 |
| P0 | 后端连接探测 | 连接 127.0.0.1:3210，健康检查与未就绪提示 |
| P0 | 概览页 | 指标卡片 + 活动列表，对接 `/api/v1/overview` |
| P1 | 处理流水线页 | 阶段卡片 + 队列表格，对接 triage/handoff 路由 |
| P1 | 设置与隐私页 | 配置表单 + 路径选择，对接 `/api/v1/settings` |
| P1 | API 全量对接 | 54 个路由的 Codable + CSRF + SSE 事件流（`/api/v1/events`） |
| P1 | 剩余 7 个页面 | 同步/会话/消息包/异常/摘要/报告/工具，参照 React 版翻译 |
| P2 | MenuBarExtra | 菜单栏常驻 |
| P2 | Dock 徽章 | 待处理数量角标 |
| P2 | 深色模式切换 | 主题偏好持久化 |
| P3 | 系统快捷键 | Cmd+1~9 页面切换 |

### 14.2 后续阶段（规划，不在第一版实现）

**阶段二：子进程嵌入**
- Python 解释器与依赖打包进 `.app`
- SwiftUI app 通过 `Process` 启动/停止/健康检查 `bin/wecomcatch gui`
- 崩溃恢复与退出清理
- 需先做技术 spike 验证 PyObjC / 嵌入 python3 方案可行性

**阶段三：签名分发**
- Developer ID 签名 + 公证
- DMG 或 .app 直接分发
- universal2（arm64 + x86_64）打包
- 对应 #7 的发布闸门

**阶段四：原生能力深化**
- 开机自启动（SMAppService）
- 合盖运行（`ProcessInfo` 阻止系统睡眠，任务完成自动释放）
- Spotlight 索引归档会话
- Quick Look 预览消息包
- 拖拽到 Finder / Shortcuts 集成

第一版完成并验证 native 体验达标后，再按阶段二~四逐步推进。每个阶段独立交付可用产物，可随时停在任一阶段。

---

## 15. 安全边界（必须遵守）

以下控件在 SwiftUI 中必须保持锁定状态，不可被用户关闭：

仅监听 `127.0.0.1` — 开关锁定为开启，显示锁图标
不发送消息 — 开关锁定为开启，显示锁图标
不下载附件 — 可由用户控制，但默认开启
日志脱敏 — 可由用户控制，但默认开启

API 客户端只连接 `127.0.0.1:3210`，不暴露到网络。
第一版不嵌入 Python，连接用户本机已运行的 FastAPI；阶段二嵌入子进程后，Python 解释器与依赖必须通过 `Bundle.main` 加载打包资源，不从外部路径加载。
