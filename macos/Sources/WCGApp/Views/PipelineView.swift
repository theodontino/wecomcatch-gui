// PipelineView.swift - 三层消息入库流水线页
// 确定性初筛 → LLM 筛选 → 人工处理例外，外加全部历史记录视图
// SwiftUI 原生流水线；长任务全部由 FastAPI 检查点恢复，页面只呈现与发命令

import SwiftUI

/// 模型路由推导结果：初筛主模型 + 可选云端备用
private struct ModelRouting: Equatable {
    let primary: ModelProfile?
    let cloudFallback: ModelProfile?

    static func == (lhs: ModelRouting, rhs: ModelRouting) -> Bool {
        lhs.primary?.id == rhs.primary?.id && lhs.cloudFallback?.id == rhs.cloudFallback?.id
    }
}

/// 批量重试进度
private struct RetryProgressState: Equatable {
    var done: Int
    var total: Int
    var resolved: Int
    var failed: Int
}

// MARK: - PipelineSubview

private enum PipelineSubview {
    case screen
    case triage
    case align
    case history
}

// MARK: - PipelineView

struct PipelineView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void
    var onActivityChange: (PipelineActivityInfo?) -> Void

    @State private var items: [TriageSegment] = []
    @State private var historyItems: [TriageSegment] = []
    @State private var historyHasMore = false
    @State private var historyLoading = false
    @State private var historyLoadError: String?
    @State private var directory: DirectoryResponse?
    @State private var view: PipelineSubview = .screen
    @State private var historyStatus: String = ""
    @State private var alignments: [String: String] = [:]
    @State private var remember: [String: Bool] = [:]
    @State private var pipelineStats: TriageProgress?
    @State private var hasMore = false
    @State private var retrying: String?
    @State private var selectedRetries: Set<String> = []
    @State private var retryProgress: RetryProgressState?
    @State private var archiveMonths = 6
    @State private var retiredData: RetiredEligibilityResponse?
    @State private var retiredError: String?
    @State private var archivingRetired = false
    @State private var rosterStatus: RosterRefreshStatus?
    @State private var modelRouting: ModelRouting = .init(primary: nil, cloudFallback: nil)
    @State private var scanningRoster = false
    @State private var settings: SettingsResponse?
    @State private var preferenceRecovery: PreferenceRecoveryPreview?
    @State private var preferenceRecoveryConfirmation = ""
    @State private var recoveringPreferences = false
    @State private var loadingCoreData = false
    @State private var coreLoadError: String?
    @State private var taskLoadError: String?

    // 持续筛选开关持久化到 UserDefaults
    @AppStorage("wcc-continuous-triage") private var continuousRun: Bool = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "工作台",
                    title: "三层消息入库流水线",
                    description: "先一次性建立完整队列，再让 LLM 连续入库，最后只处理少量例外；每层都可单独停止和恢复。",
                    action: AnyView(headerPill)
                )

                pipelineActions

                ReviewWorkflowView()

                if let coreLoadError {
                    CoreLoadFailureCard(title: "流水线状态读取失败", message: coreLoadError) {
                        Task { await refresh() }
                    }
                }
                if let taskLoadError {
                    CoreLoadFailureCard(title: "流水线任务读取失败", message: taskLoadError) {
                        Task { await refreshTaskState() }
                    }
                }

                WCGCard(usesGlass: false) {
                    VStack(alignment: .leading, spacing: 14) {
                        workspaceHead
                        Divider()
                        workspaceContent
                    }
                }
            }
            .padding(24)
        }
        .task {
            await refreshTaskState()
            await refresh()
            onActivityChange(nil)
        }
        .onChange(of: appModel.backgroundTasks) { oldTasks, newTasks in
            let oldRelevant = oldTasks.filter { ["roster-gate", "triage-publish"].contains($0.command) }
            let newRelevant = newTasks.filter { ["roster-gate", "triage-publish"].contains($0.command) }
            guard oldRelevant != newRelevant else { return }
            if oldRelevant.contains(where: \.isActive),
               newRelevant.contains(where: { !$0.isActive }) {
                Task { await refresh() }
            }
        }
        .onChange(of: view) { _, newValue in
            guard newValue == .history else { return }
            Task { await loadHistory(reset: true) }
        }
        .onChange(of: historyStatus) { _, _ in
            guard view == .history else { return }
            Task { await loadHistory(reset: true) }
        }
    }

    // MARK: - 派生计数

    /// 按 status 聚合的计数字典
    /// 待人工处理项：待对齐 + 模型未判定 + 转交失败
    private var attentionCount: Int {
        if let pipelineStats {
            return (pipelineStats.pendingAlignment ?? 0)
                + (pipelineStats.needsTriage ?? 0)
                + (pipelineStats.deliveryFailed ?? 0)
        }
        return items.count
    }

    /// 待发布项
    private var deliverableCount: Int { pipelineStats?.readyDelivery ?? 0 }

    /// 待 LLM 入库或发布总数
    private var ingestionCount: Int { (pipelineStats?.pendingTriage ?? 0) + deliverableCount }

    /// 建议当前应查看的子视图
    private var suggestedView: PipelineSubview {
        attentionCount > 0 ? .align : (ingestionCount > 0 ? .triage : .screen)
    }

    /// 当前子视图应显示的队列
    private var visibleItems: [TriageSegment] {
        switch view {
        case .align:
            return items
        case .history:
            return historyItems
        default:
            return []
        }
    }

    /// 花名册缓存状态；优先用 refresh-status，回退 directory，再回退 missing
    private var rosterCacheState: String {
        rosterStatus?.cache.state ?? directory?.cache.state ?? "missing"
    }

    /// 缓存缺失或过期时阻止建立新队列
    private var rosterBlocksNewQueue: Bool {
        let state = rosterCacheState
        return state == "missing" || state == "expired"
    }

    /// 待确认的花名册绑定建议（前 10 条）
    private var pendingSuggestions: [BindingSuggestion] {
        Array((rosterStatus?.suggestions ?? []).filter { $0.status == "pending" }.prefix(10))
    }

    /// 符合归档条件的过去学生
    private var eligibleRetired: [RetiredEligibilityItem] {
        (retiredData?.items ?? []).filter { $0.eligible ?? false }
    }

    private var rosterGateTask: TaskInfo? {
        PipelineTaskRecovery.latest(command: "roster-gate", in: appModel.backgroundTasks)
    }

    private var triagePublishTask: TaskInfo? {
        PipelineTaskRecovery.latest(command: "triage-publish", in: appModel.backgroundTasks)
    }

    private var scanningQueue: Bool { rosterGateTask?.isActive == true }
    private var running: Bool { triagePublishTask?.isActive == true }

    private var pipelineBusy: Bool {
        appModel.activePipelineOperation != nil || scanningQueue || running
    }

    // MARK: - 头部胶囊

    @ViewBuilder
    private var headerPill: some View {
        Pill(
            text: pipelineBusy ? "流水线正在运行：\(activePipelineTitle)"
                : (attentionCount > 0 ? "建议先处理 \(attentionCount) 个待确认项"
                : (ingestionCount > 0 ? "下一步：LLM 入库 \(ingestionCount) 项" : "下一步：确定性扫描")),
            tone: pipelineBusy ? .amber : (attentionCount > 0 ? .amber : (ingestionCount > 0 ? .green : .blue))
        )
    }

    private var activePipelineTitle: String {
        if let task = PipelineTaskRecovery.active(command: "roster-gate", in: appModel.backgroundTasks) {
            return task.displayTitle
        }
        if let task = PipelineTaskRecovery.active(command: "triage-publish", in: appModel.backgroundTasks) {
            return task.displayTitle
        }
        return appModel.activePipelineOperation ?? "处理中"
    }

    private var rosterGateCountText: String {
        if rosterGateTask?.status == "complete" {
            return "完整队列已建立"
        }
        if let pending = pipelineStats?.gatePending {
            return "\(pending) 个可能新增"
        }
        return pipelineStats == nil ? "等待检查" : "运行初筛后确认"
    }

    // MARK: - 三个步骤切换按钮

    @ViewBuilder
    private var pipelineActions: some View {
        HStack(spacing: 12) {
            PipelineActionButton(
                number: "01",
                symbol: "⌁",
                symbolColor: .blue,
                title: "确定性初筛",
                subtitle: "按花名册一次性扫描归档，不调用任何模型。",
                countText: rosterGateCountText,
                countHighlight: false,
                active: view == .screen
            ) {
                view = .screen
            }

            PipelineActionButton(
                number: "02",
                symbol: "⇥",
                symbolColor: .green,
                title: "LLM 筛选",
                subtitle: "判断反馈价值，并自动发布到本地中转仓库。",
                countText: "\(ingestionCount) 待筛选或发布",
                countHighlight: false,
                active: view == .triage
            ) {
                view = .triage
            }

            PipelineActionButton(
                number: "03",
                symbol: "◎",
                symbolColor: .orange,
                title: "人工处理例外",
                subtitle: "只处理重名、无法匹配或模型未能判定的内容。",
                countText: "\(attentionCount) 待处理",
                countHighlight: attentionCount > 0,
                active: view == .align
            ) {
                view = .align
            }
        }
    }

    // MARK: - workspace 头部与内容切换

    @ViewBuilder
    private var workspaceHead: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 4) {
                Text(view == suggestedView ? "推荐下一步" : "独立步骤")
                    .font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                Text(viewTitle).font(.title3.bold())
                Text(viewHelp)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 12)
            Button {
                view = (view == .history) ? suggestedView : .history
            } label: {
                Text(view == .history ? "返回推荐步骤" : "查看全部记录")
                    .font(.caption)
            }
            .buttonStyle(.bordered)
        }
    }

    private var viewTitle: String {
        switch view {
        case .screen: "确定性初筛"
        case .align: "需要你确认"
        case .history: "全部处理记录"
        case .triage: "LLM 入库"
        }
    }

    private var viewHelp: String {
        switch view {
        case .align: "这里只显示无法自动完成的项目。姓名、模型或单条交付失败都在这里单独处理，不会堵住自动队列。"
        case .history: "历史记录用于追溯，不要求逐项操作。"
        case .screen: "不调用 LLM，只用当前花名册、已确认映射和消息水位建立完整待处理队列。缺漏只提示，不阻塞后续。"
        case .triage: "本地 LLM 判断反馈价值后，发布 handoff 文件供 StudentTrack 显式扫描；WCC 不调用 ST 业务接口。"
        }
    }

    @ViewBuilder
    private var workspaceContent: some View {
        switch view {
        case .screen:
            screenSubview
        case .triage:
            triageSubview
        case .align:
            alignSubview
        case .history:
            historySubview
        }
    }

    // MARK: - screen 子视图

    @ViewBuilder
    private var screenSubview: some View {
        VStack(alignment: .leading, spacing: 16) {
            rosterGateSection
            Divider()
            deterministicRunnerSection
        }
    }

    /// 花名册门控区块
    @ViewBuilder
    private var rosterGateSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Student Track 白名单")
                .font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
            Text("先确认本次扫描使用哪份花名册").font(.headline)
            Text("这里只更新 StudentTrack 花名册快照，不扫描聊天消息。名单准确后，再在下方建立完整初筛队列。")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 20) {
                statCell(title: "当前花名册", value: "\(rosterStatus?.studentCount ?? directory?.students.count ?? 0)")
                statCell(title: "待确认建议", value: "\(rosterStatus?.pendingSuggestionCount ?? 0)")
                statCell(title: "最近扫描", value: formatISO(rosterStatus?.lastSuccessfulAt, fallback: "尚未扫描"))
                Spacer(minLength: 0)
            }

            if let retiredError {
                AmberBanner(
                    text: "过去学生资格暂不可用",
                    description: retiredError + "；先完成一次花名册扫描，流水线其他队列不受影响。",
                    slim: true
                )
            }

            Button {
                Task { await scanRoster() }
            } label: {
                Text(scanningRoster ? "正在读取 ST 花名册…" : "更新花名册")
            }
            .buttonStyle(.bordered)
            .disabled(scanningRoster || scanningQueue || running || pipelineBusy)

            if rosterCacheState == "stale" {
                AmberBanner(text: "花名册快照已超过 24 小时", description: "建议更新；已有队列仍可继续处理。", slim: true)
            }
            if rosterCacheState == "expired" {
                AmberBanner(text: "花名册快照已超过 7 天", description: "更新前不能建立新队列；已有队列仍可筛选和发布。", slim: true)
            }
            if rosterCacheState == "missing" {
                AmberBanner(text: "尚无有效花名册快照", description: "请先配置只读接口并更新花名册。", slim: true)
            }
            if let lastError = rosterStatus?.lastError, !lastError.isEmpty {
                AmberBanner(text: "上次手动更新失败", description: "\(lastError)；最后一份有效快照未被覆盖。", slim: true)
            }

            if !pendingSuggestions.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text("待确认绑定建议").font(.caption.bold()).foregroundStyle(.secondary)
                    ForEach(pendingSuggestions, id: \.id) { suggestion in
                        HStack(alignment: .top, spacing: 10) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(suggestion.conversationTitle ?? "未命名会话").font(.caption.bold())
                                Text("历史归档身份与新增学生「\(suggestion.studentName ?? "—") · \(suggestion.studentBusinessId ?? "—")」精确同名")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            Spacer(minLength: 8)
                            Button {
                                Task { await acceptRosterSuggestion(suggestion) }
                            } label: {
                                Text("确认绑定").font(.caption)
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                        }
                        .padding(8)
                        .background(Color.orange.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
                    }
                }
            }
        }
    }

    /// 确定性初筛运行器
    @ViewBuilder
    private var deterministicRunnerSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("零模型调用 · 完整建队列")
                .font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
            Text(scanningQueue ? "正在确定性扫描" : (rosterGateTask?.phase ?? "准备建立完整初筛队列"))
                .font(.headline)
            Text("系统沿消息水位逐页扫描，只保留当前花名册姓名或已确认会话映射命中的内容。扫描与 LLM 完全分离，队列会先完整建立，之后再决定何时启动入库。")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 12) {
                Button {
                    Task { await startRosterGateTask() }
                } label: {
                    Text(rosterGateTask?.status == "complete" ? "再次扫描新增消息" : "开始确定性初筛")
                }
                .buttonStyle(.borderedProminent)
                .disabled(scanningQueue || running || scanningRoster || pipelineBusy || rosterBlocksNewQueue)

                if scanningQueue {
                    Button {
                        Task { await stopTask(rosterGateTask) }
                    } label: {
                        Text(rosterGateTask?.stopRequested == true ? "正在安全停止…" : "完成当前页后停止")
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .disabled(rosterGateTask?.canStop != true)
                }
            }

            // 四宫格统计
            HStack(spacing: 20) {
                statCell(
                    title: "已保存检查点",
                    value: "\(rosterGateTask?.checkpointCount ?? rosterGateTask?.pageCount ?? 0)"
                )
                statCell(title: "本次入队", value: "\(rosterGateTask?.gatedCount ?? 0)")
                statCell(title: "当前待入库", value: "\(pipelineStats?.pendingTriage ?? 0)")
                statCell(title: "剩余待扫描", value: "\(rosterGateTask?.remainingCount ?? 0)")
                Spacer(minLength: 0)
            }

            ProgressBar(
                value: rosterGateTask?.progress.map { Double($0) / 100.0 },
                phase: rosterGateTask?.phase ?? "等待启动"
            )

            HStack {
                Text("每页完成后保存水位，可安全停止").font(.caption2).foregroundStyle(.tertiary)
                Spacer()
                Text(rosterGateTask?.staleArchivedCount ?? 0 > 0
                     ? "同步归档 \(rosterGateTask?.staleArchivedCount ?? 0) 个失效段"
                     : "不会调用 LLM 或写入 ST")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }

            if rosterGateTask?.status == "interrupted", rosterGateTask?.restartable == true {
                AmberBanner(
                    text: "上次任务已中断，可重新开始",
                    description: "已保存的消息水位和队列仍保留；WCG 不会自动重放任务。",
                    slim: true
                )
            }

            Divider()

            preferenceRecoverySection
        }
    }

    @ViewBuilder
    private var preferenceRecoverySection: some View {
        VStack(alignment: .leading, spacing: 9) {
            Text("历史反馈偏好恢复")
                .font(.headline)
            Text("只读预检能唯一匹配当前学生的明确提问与家长直接回复。确认后最多重筛 25 项并发布到 ST 待教师复核，不会直接改写反馈偏好。")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 10) {
                Button("只读预检历史回复") {
                    Task { await previewPreferenceRecovery() }
                }
                .buttonStyle(.bordered)
                .disabled(running || recoveringPreferences || pipelineBusy)

                if let preview = preferenceRecovery {
                    Text("归档池 \(preview.archived) · 直接回复 \(preview.directEligible) · 问答证据对 \(preview.questionAnswerEligible) · 可安全重筛 \(preview.eligible)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
            }

            if let preview = preferenceRecovery, preview.eligible > 0 {
                HStack(spacing: 8) {
                    TextField(
                        "输入 REPROCESS_EXPLICIT_PREFERENCES",
                        text: $preferenceRecoveryConfirmation
                    )
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 330)
                    Button(recoveringPreferences ? "正在重筛与发布…" : "确认重筛最多 25 项") {
                        Task { await recoverPreferenceReplies() }
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .disabled(
                        running || recoveringPreferences || pipelineBusy
                            || preferenceRecoveryConfirmation != "REPROCESS_EXPLICIT_PREFERENCES"
                    )
                }
            }
        }
        .padding(10)
        .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
    }

    // MARK: - triage 子视图

    @ViewBuilder
    private var triageSubview: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(continuousRun ? "持续入库已开启" : "单批最多处理 100 个消息段")
                .font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
            Text(running ? "正在运行 LLM 入库" : (triagePublishTask?.phase ?? "准备消费已建立的初筛队列"))
                .font(.headline)
            Text("本地 LLM 先判断内容是否对课后反馈有用；有用内容随后自动交给 ST 做证据化提取，并停在教师待复核池。这里不会扫描新消息，也不会生成正式学生记录。")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            if let cloud = modelRouting.cloudFallback {
                AmberBanner(
                    text: "本机模型失败时可能使用云端备用模型",
                    description: "\(modelRouting.primary?.name ?? "主模型") 无法完成结构化判断时，本次消息段最多交给 \(cloud.name ?? "云端备用模型") 一次；调用去向会写入安全日志。",
                    slim: true
                )
            }

            Toggle(isOn: $continuousRun) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("持续筛选与发布").font(.caption.bold())
                    Text("开启后连续消费完整队列，直到清空或你主动停止。").font(.caption2).foregroundStyle(.secondary)
                }
            }
            .disabled(running || pipelineBusy)

            HStack(spacing: 12) {
                Button {
                    Task { await startTriagePublishTask() }
                } label: {
                    Text(continuousRun ? "开始持续筛选" : (hasMore || ingestionCount > 0 ? "继续下一批" : "当前没有待处理内容"))
                }
                .buttonStyle(.borderedProminent)
                .disabled(running || scanningQueue || pipelineBusy || ingestionCount == 0)

                if running {
                    Button {
                        Task { await stopTask(triagePublishTask) }
                    } label: {
                        Text(triagePublishTask?.stopRequested == true ? "正在安全停止…" : "完成当前小批后停止")
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .disabled(triagePublishTask?.canStop != true)
                }
            }

            // 四宫格统计
            HStack(spacing: 20) {
                statCell(title: "发布到中转仓库", value: "\(triagePublishTask?.publishedCount ?? 0)")
                statCell(title: "无需长期保留", value: "\(triagePublishTask?.archivedCount ?? 0)")
                if (triagePublishTask?.revisionPendingCount ?? 0) > 0 {
                    statCell(title: "待确认修订", value: "\(triagePublishTask?.revisionPendingCount ?? 0)")
                }
                statCell(title: "剩余待处理", value: "\(triagePublishTask?.remainingCount ?? ingestionCount)")
                statCell(title: "待人工处理", value: "\(triagePublishTask?.attentionCount ?? triagePublishTask?.needsAttentionCount ?? 0)")
                Spacer(minLength: 0)
            }

            ProgressBar(
                value: triagePublishTask?.progress.map { Double($0) / 100.0 },
                phase: triagePublishTask?.phase ?? "等待启动"
            )

            HStack {
                Text("\(triagePublishTask?.continuous == true ? "本次持续筛选" : "本批完成") \(triagePublishTask?.completedCount ?? 0) / \(triagePublishTask?.targetCount ?? ingestionCount)")
                    .font(.caption2).foregroundStyle(.tertiary)
                Spacer()
                Text(triagePublishTask?.deliveryFailedCount ?? 0 > 0
                     ? "发布失败 \(triagePublishTask?.deliveryFailedCount ?? 0) 项"
                     : "进度由后端检查点恢复")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }

            if triagePublishTask?.status == "interrupted", triagePublishTask?.restartable == true {
                AmberBanner(
                    text: "上次任务已中断，可重新开始",
                    description: "已完成结果和队列检查点仍保留；WCG 不会自动重放任务。",
                    slim: true
                )
            }
        }
    }

    // MARK: - align 子视图

    @ViewBuilder
    private var alignSubview: some View {
        VStack(alignment: .leading, spacing: 14) {
            // 批量重试工具条（仅当有 needs_triage 项时显示）
            if visibleItems.contains(where: { $0.status == "needs_triage" }) {
                alignBatchToolbar
            }

            retiredPolicySection

            Divider()

            if attentionCount > items.count {
                Text("为保持页面流畅，先显示最近 \(items.count) / \(attentionCount) 项；处理后刷新会自动补入后续项目。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            queueList(showActions: true)
        }
    }

    @ViewBuilder
    private var alignBatchToolbar: some View {
        let needsTriageItems = Array(visibleItems.filter { $0.status == "needs_triage" }.prefix(50))
        let allSelected = !needsTriageItems.isEmpty && needsTriageItems.allSatisfy { selectedRetries.contains($0.id) }
        HStack(spacing: 12) {
            Toggle(isOn: Binding(
                get: { allSelected },
                set: { isOn in
                    if isOn {
                        selectedRetries = Set(needsTriageItems.map { $0.id })
                    } else {
                        selectedRetries.removeAll()
                    }
                }
            )) {
                Text("已选 \(selectedRetries.count) / 50 个待重试项").font(.caption)
            }
            .toggleStyle(.checkbox)

            Spacer()

            if let p = retryProgress {
                Text("重试 \(p.done)/\(p.total) · 已重新分类 \(p.resolved)\(p.failed > 0 ? " · 调用失败 \(p.failed)" : "")")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Button {
                Task { await retrySelected() }
            } label: {
                Text("批量重新运行入库").font(.caption)
            }
            .buttonStyle(.bordered)
            .tint(.orange)
            .disabled(selectedRetries.isEmpty || pipelineBusy || (retryProgress.map { $0.done < $0.total } ?? false))
        }
        .padding(10)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 6))
    }

    /// 过去学生清理区块
    @ViewBuilder
    private var retiredPolicySection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("过去学生清理").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
            Text("归档已停止追踪的学生").font(.headline)
            Text("只处理「最后一次相关对话早于阈值」且「姓名不在当前 Student Track 目录」的身份。历史消息保留，之后同名内容自动归档。")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 12) {
                Text("程序初筛与停止追踪阈值").font(.caption)
                Picker("阈值", selection: Binding(
                    get: { archiveMonths },
                    set: { newValue in Task { await changeArchiveMonths(newValue) } }
                )) {
                    Text("6 个月未联系").tag(6)
                    Text("3 个月未联系").tag(3)
                }
                .pickerStyle(.menu)
                .frame(width: 160)
                Spacer()
            }

            HStack(spacing: 20) {
                statCell(title: "符合条件", value: "\(eligibleRetired.count)")
                statCell(title: "已停止追踪", value: "\(retiredData?.archived.count ?? 0)")
                Spacer(minLength: 0)
            }

            Button {
                Task { await archiveEligibleRetired() }
            } label: {
                Text(archivingRetired ? "正在归档…" : "统一归档符合条件的学生")
            }
            .buttonStyle(.bordered)
            .tint(.orange)
            .disabled(archivingRetired || pipelineBusy || eligibleRetired.isEmpty)

            if !eligibleRetired.isEmpty {
                let preview = eligibleRetired.prefix(16).map { "\($0.studentName)（最后 \(formatDateOnly($0.lastMessageAt))）" }.joined(separator: "、")
                Text("将归档：\(preview)\(eligibleRetired.count > 16 ? "…" : "")")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(10)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.2), in: RoundedRectangle(cornerRadius: 8))
    }

    // MARK: - history 子视图

    @ViewBuilder
    private var historySubview: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Text("状态").font(.caption)
                Picker("状态", selection: $historyStatus) {
                    Text("全部记录").tag("")
                    ForEach(pipelineStatusLabels.sorted(by: { $0.key < $1.key }), id: \.key) { key, label in
                        Text(label).tag(key)
                    }
                }
                .pickerStyle(.menu)
                .frame(width: 200)
                Spacer()
                Text(historyHasMore ? "已加载最近 \(visibleItems.count) 项" : "\(visibleItems.count) 个消息段")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(10)
            .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 6))

            if let historyLoadError {
                AmberBanner(
                    text: "历史记录刷新失败，继续显示上次确认结果",
                    description: historyLoadError,
                    slim: true
                )
            }

            queueList(showActions: false)

            if historyLoading {
                ProgressView("正在读取记录…")
                    .controlSize(.small)
                    .frame(maxWidth: .infinity)
            } else if historyHasMore {
                Button("再加载 100 项") {
                    Task { await loadHistory(reset: false) }
                }
                .buttonStyle(.bordered)
                .frame(maxWidth: .infinity)
            }
        }
    }

    // MARK: - 队列列表（align / history 共用）

    @ViewBuilder
    private func queueList(showActions: Bool) -> some View {
        if visibleItems.isEmpty {
            EmptyState(
                title: showActions ? "没有需要人工确认的项目" : "没有符合条件的记录",
                body: showActions ? "姓名明确且模型可判定的消息会自动进入本地中转仓库。" : "尝试切换状态筛选。"
            )
        } else {
            LazyVStack(spacing: 10) {
                ForEach(visibleItems, id: \.id) { item in
                    queueRow(item, showActions: showActions)
                }
            }
        }
    }

    @ViewBuilder
    private func queueRow(_ item: TriageSegment, showActions: Bool) -> some View {
        let isSelected = selectedRetries.contains(item.id)
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 10) {
                if showActions && item.status == "needs_triage" {
                    Toggle(isOn: Binding(
                        get: { isSelected },
                        set: { isOn in
                            if isOn {
                                if selectedRetries.count < 50 { selectedRetries.insert(item.id) }
                            } else {
                                selectedRetries.remove(item.id)
                            }
                        }
                    )) {
                        EmptyView()
                    }
                    .toggleStyle(.checkbox)
                }

                VStack(alignment: .leading, spacing: 6) {
                    // 元信息行
                    HStack(spacing: 8) {
                        Pill(text: pipelineStatusLabels[item.status ?? ""] ?? item.status ?? "—",
                             tone: pillTone(for: item.status))
                        Text(item.conversationTitle ?? "未命名会话").font(.caption.bold())
                        Text("\(item.messageIds.count) 条消息").font(.caption2).foregroundStyle(.secondary)
                        Text(item.semesterId != nil ? "已建议学期" : "课次与学期由 ST 复核")
                            .font(.caption2).foregroundStyle(.secondary)
                    }

                    // 判定理由
                    Text(readableReasons(item.reasonCodes).joined(separator: " · "))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)

                    // 学生 Pill 列表
                    if !item.students.isEmpty {
                        HStack(spacing: 4) {
                            ForEach(item.students, id: \.id) { student in
                                Pill(text: "\(student.name ?? "—") · \(student.studentId ?? "—")", tone: .green)
                            }
                        }
                    }

                    // 未入库姓名
                    if !item.unmatchedStudentNames.isEmpty {
                        HStack(spacing: 4) {
                            Text("未入库姓名").font(.caption2).foregroundStyle(.secondary)
                            ForEach(item.unmatchedStudentNames, id: \.self) { name in
                                Pill(text: name, tone: .amber)
                            }
                        }
                    }

                    // 操作区
                    if showActions {
                        actionsRow(for: item)
                    }
                }
            }
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(isSelected ? Color.orange.opacity(0.08) : Color(nsColor: .controlBackgroundColor).opacity(0.2))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(isSelected ? Color.orange.opacity(0.3) : .white.opacity(0.06), lineWidth: 0.5)
        )
    }

    /// 单项操作区：按 status 渲染
    @ViewBuilder
    private func actionsRow(for item: TriageSegment) -> some View {
        switch item.status {
        case "pending_alignment":
            HStack(spacing: 10) {
                SearchableSingleChoicePicker(
                    title: "学生",
                    placeholder: "选择唯一学生…",
                    choices: directoryStudentChoices,
                    selection: alignmentBinding(item.id)
                )
                .frame(width: 240)

                Toggle(isOn: rememberBinding(item.id)) {
                    Text("记住这个私聊会话").font(.caption)
                }
                .toggleStyle(.checkbox)

                Button {
                    Task { await align(item) }
                } label: {
                    Text("确认姓名").font(.caption)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }

        case "needs_triage":
            VStack(alignment: .leading, spacing: 6) {
                Text("模型未能稳定判定，这项已安全保留且不会交付。可以只重试这一项，不影响其他结果。")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Button {
                    Task { await retryTriage(item) }
                } label: {
                    Text(retrying == item.id ? "重新判断并入库中…" : "重新运行这一项").font(.caption)
                }
                .buttonStyle(.bordered)
                .tint(.orange)
                .disabled(retrying != nil || pipelineBusy)
            }

        case "delivery_failed":
            VStack(alignment: .leading, spacing: 6) {
                Text(deliveryFailureHint("", code: item.delivery?.errorCode ?? ""))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let attempts = item.delivery?.attemptCount, attempts > 0 {
                    Text("已尝试 \(attempts) 次").font(.caption2).foregroundStyle(.tertiary)
                }
                Button {
                    Task { await retryDelivery(item) }
                } label: {
                    Text(retrying == item.id ? "重新入库中…" : "仅重试这一项").font(.caption)
                }
                .buttonStyle(.bordered)
                .tint(.orange)
                .disabled(retrying != nil || pipelineBusy)
            }

        default:
            EmptyView()
        }
    }

    private var directoryStudentChoices: [SearchableChoice] {
        (directory?.students ?? []).map { student in
            let normalizedName = student.name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let name = normalizedName.isEmpty ? "未命名学生" : normalizedName
            let normalizedIdentifier = student.studentId?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let identifier = normalizedIdentifier.isEmpty ? student.id : normalizedIdentifier
            return SearchableChoice(
                id: student.id,
                title: "\(name) · \(identifier)",
                searchText: name,
                subtitle: student.classId.map { "班级 \($0)" }
            )
        }
    }

    private func pillTone(for status: String?) -> PillTone {
        switch status {
        case "ready_delivery", "delivered", "handoff_published": .green
        case "pending_alignment", "needs_triage", "delivery_failed": .amber
        default: .blue
        }
    }

    // MARK: - Binding 辅助

    private func alignmentBinding(_ itemId: String) -> Binding<String> {
        Binding(
            get: { alignments[itemId] ?? "" },
            set: { alignments[itemId] = $0 }
        )
    }

    private func rememberBinding(_ itemId: String) -> Binding<Bool> {
        Binding(
            get: { remember[itemId] ?? false },
            set: { remember[itemId] = $0 }
        )
    }

    // MARK: - 统计单元格

    @ViewBuilder
    private func statCell(title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.caption2).foregroundStyle(.secondary)
            Text(value).font(.body.bold()).monospacedDigit()
        }
    }

    // MARK: - 日期格式化辅助

    private func formatISO(_ iso: String?, fallback: String = "—") -> String {
        guard let iso, !iso.isEmpty else { return fallback }
        return String(iso.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }

    private func formatDateOnly(_ iso: String?) -> String {
        guard let iso, !iso.isEmpty else { return "未知" }
        return String(iso.prefix(10))
    }

    // MARK: - API 错误辅助

    private func errorCode(_ error: Error) -> String {
        guard let apiError = error as? APIError else { return "" }
        if case let .httpError(_, _, code, _, _, _) = apiError { return code ?? "" }
        return ""
    }

    private func errorScope(_ error: Error) -> String {
        guard let apiError = error as? APIError else { return "" }
        if case let .httpError(_, _, _, _, scope, _) = apiError { return scope ?? "" }
        return ""
    }

    // MARK: - 刷新

    @MainActor
    private func refreshTaskState() async {
        let succeeded = await appModel.refreshBackgroundTasks()
        taskLoadError = succeeded
            ? nil
            : (appModel.coreLoadError ?? "后端没有返回流水线任务，请重试。")
    }

    @MainActor
    private func previewPreferenceRecovery() async {
        do {
            let result = try await appModel.apiClient.previewPreferenceRecovery()
            await MainActor.run {
                preferenceRecovery = result
                notify(result.eligible > 0
                    ? "发现 \(result.eligible) 个可安全重筛的历史反馈偏好证据对"
                    : "没有发现可安全自动重筛的历史反馈偏好回复")
            }
        } catch {
            await MainActor.run { notify(error.localizedDescription) }
        }
    }

    private func recoverPreferenceReplies() async {
        guard preferenceRecoveryConfirmation == "REPROCESS_EXPLICIT_PREFERENCES" else { return }
        guard appModel.beginPipelineOperation("preference-recovery") else {
            notify("已有流水线长任务在运行；请等待它到达检查点或先停止")
            return
        }
        await MainActor.run { recoveringPreferences = true }
        defer { appModel.endPipelineOperation("preference-recovery") }
        do {
            let result = try await appModel.apiClient.recoverExplicitPreferences(limit: 25)
            await MainActor.run {
                preferenceRecoveryConfirmation = ""
                recoveringPreferences = false
                notify("已重筛 \(result.attempted) 项；发布 \(result.published)，保持归档 \(result.unchanged)，失败 \(result.failed)")
            }
            await refresh()
            await previewPreferenceRecovery()
        } catch {
            await MainActor.run {
                recoveringPreferences = false
                notify(error.localizedDescription)
            }
        }
    }

    @MainActor
    private func refresh() async {
        guard !loadingCoreData else { return }
        loadingCoreData = true
        defer { loadingCoreData = false }

        async let alignmentTask = appModel.apiClient.fetchTriageSegments(
            status: "pending_alignment", limit: 200
        )
        async let needsTriageTask = appModel.apiClient.fetchTriageSegments(
            status: "needs_triage", limit: 200
        )
        async let deliveryFailedTask = appModel.apiClient.fetchTriageSegments(
            status: "delivery_failed", limit: 200
        )
        async let directoryTask = appModel.apiClient.fetchDirectory()
        async let progressTask = appModel.apiClient.fetchTriageProgress()
        async let rosterStatusTask = appModel.apiClient.fetchRosterRefreshStatus()
        async let settingsTask = appModel.apiClient.fetchSettings()

        do {
            let (
                alignmentItems,
                needsTriageItems,
                deliveryFailedItems,
                dir,
                progress,
                rosterRefresh,
                settingsResponse
            ) = try await (
                alignmentTask,
                needsTriageTask,
                deliveryFailedTask,
                directoryTask,
                progressTask,
                rosterStatusTask,
                settingsTask
            )

            items = alignmentItems + needsTriageItems + deliveryFailedItems
            directory = dir
            pipelineStats = progress
            rosterStatus = rosterRefresh
            settings = settingsResponse
            if let threshold = progress.archiveThresholdMonths { archiveMonths = threshold }
            hasMore = (progress.pendingTriage ?? 0) > 0 || (progress.gatePending ?? 0) > 0
            let profiles = settingsResponse.modelProfiles ?? []
            let primary = profiles.first { $0.id == settingsResponse.modelAssignments?.triageProfileId }
            let cloudFallback = profiles.first {
                $0.id != primary?.id && $0.enabled != false && $0.location == "cloud"
            }
            modelRouting = ModelRouting(primary: primary, cloudFallback: cloudFallback)
            coreLoadError = nil

            if view == .align && attentionCount == 0 {
                view = suggestedView
            }
        } catch {
            coreLoadError = error.localizedDescription
            notify(error.localizedDescription)
        }

        do {
            retiredData = try await appModel.apiClient.fetchRetiredEligibility(
                thresholdMonths: archiveMonths
            )
            retiredError = nil
        } catch {
            retiredError = error.localizedDescription
        }
    }

    private func loadHistory(reset: Bool) async {
        guard !historyLoading else { return }
        await MainActor.run { historyLoading = true }
        let offset = reset ? 0 : historyItems.count
        do {
            let page = try await appModel.apiClient.fetchTriageSegments(
                status: historyStatus,
                limit: 100,
                offset: offset
            )
            await MainActor.run {
                historyItems = reset ? page : historyItems + page
                historyHasMore = page.count == 100
                historyLoadError = nil
                historyLoading = false
            }
        } catch {
            await MainActor.run {
                historyLoadError = error.localizedDescription
                historyLoading = false
                notify(error.localizedDescription)
            }
        }
    }

    // MARK: - 后端长任务

    @MainActor
    private func startRosterGateTask() async {
        guard PipelineTaskRecovery.active(
            command: "roster-gate", in: appModel.backgroundTasks
        ) == nil,
        PipelineTaskRecovery.active(
            command: "triage-publish", in: appModel.backgroundTasks
        ) == nil else {
            notify("已有流水线任务在运行；可切页等待或先请求安全停止")
            return
        }
        do {
            let task = try await appModel.apiClient.startTask(command: "roster-gate")
            appModel.trackBackgroundTask(task)
            view = .screen
            notify("确定性初筛任务已启动；切换页面不会中断")
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func startTriagePublishTask() async {
        guard modelRouting.primary != nil else {
            notify("请先在设置中保存并选定初筛模型")
            return
        }
        guard PipelineTaskRecovery.active(
            command: "roster-gate", in: appModel.backgroundTasks
        ) == nil,
        PipelineTaskRecovery.active(
            command: "triage-publish", in: appModel.backgroundTasks
        ) == nil else {
            notify("已有流水线任务在运行；可切页等待或先请求安全停止")
            return
        }
        do {
            let task = try await appModel.apiClient.startTask(
                command: "triage-publish",
                continuous: continuousRun,
                limit: continuousRun ? nil : 100
            )
            appModel.trackBackgroundTask(task)
            view = .triage
            notify("LLM 筛选与中转发布任务已启动；进度由后端保存")
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func stopTask(_ task: TaskInfo?) async {
        guard let task else { return }
        _ = await appModel.stopBackgroundTask(task)
    }
    // MARK: - 单项操作

    @MainActor
    private func align(_ item: TriageSegment) async {
        guard let studentId = alignments[item.id], !studentId.isEmpty else {
            notify("请先选择学生")
            return
        }
        guard let version = directory?.version else {
            notify("花名册尚未加载，无法对齐")
            return
        }
        do {
            let aligned = try await appModel.apiClient.alignTriageSegment(
                segmentId: item.id,
                studentIds: [studentId],
                snapshotVersion: version,
                rememberSource: remember[item.id] ?? false,
                identityKind: "conversation",
                identityKey: item.conversationId ?? ""
            )
            if aligned.status == "ready_delivery" {
                let delivered = try await appModel.apiClient.publishHandoffSegment(segmentId: item.id)
                notify(delivered.status == "duplicate"
                      ? "姓名已确认；该证据包已存在于中转仓库"
                      : "姓名已确认并发布到中转仓库")
            } else {
                notify(remember[item.id] == true ? "已确认姓名并记住这个私聊会话" : "当前消息段已完成姓名对齐")
            }
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func retryTriage(_ item: TriageSegment) async {
        guard retrying == nil, !pipelineBusy else {
            notify("已有流水线任务在运行；请等待它到达检查点或先停止")
            return
        }
        guard appModel.beginPipelineOperation("pipeline-item-retry") else {
            notify("已有流水线任务在运行；请等待它到达检查点或先停止")
            return
        }
        defer { appModel.endPipelineOperation("pipeline-item-retry") }
        retrying = item.id
        defer { retrying = nil }
        do {
            let result = try await appModel.apiClient.retryTriageSegment(segmentId: item.id)
            var deliveredStatus: String?
            if result.status == "ready_delivery" {
                let delivered = try await appModel.apiClient.publishHandoffSegment(segmentId: item.id)
                deliveredStatus = delivered.status
            }
            await refresh()
            if result.status == "needs_triage" {
                notify("模型仍无法稳定判定，项目继续安全保留")
            } else if deliveredStatus == "duplicate" {
                notify("重新判断完成；中转仓库中已有相同证据包")
            } else if deliveredStatus != nil {
                notify("重新判断完成，已发布到中转仓库")
            } else {
                notify("重新判断完成：\(pipelineStatusLabels[result.status ?? ""] ?? result.status ?? "—")")
            }
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func retryDelivery(_ item: TriageSegment) async {
        guard retrying == nil, !pipelineBusy else {
            notify("已有流水线任务在运行；请等待它到达检查点或先停止")
            return
        }
        guard appModel.beginPipelineOperation("pipeline-item-retry") else {
            notify("已有流水线任务在运行；请等待它到达检查点或先停止")
            return
        }
        defer { appModel.endPipelineOperation("pipeline-item-retry") }
        retrying = item.id
        defer { retrying = nil }
        do {
            let delivered = try await appModel.apiClient.publishHandoffSegment(segmentId: item.id)
            await refresh()
            notify(delivered.status == "duplicate" ? "中转仓库已有相同证据包" : "已重新发布到中转仓库")
        } catch {
            await refresh()
            notify(deliveryFailureHint(error.localizedDescription, code: errorCode(error)))
        }
    }

    @MainActor
    private func retrySelected() async {
        guard appModel.beginPipelineOperation("triage") else {
            notify("已有流水线长任务在运行；请等待它到达检查点或先停止")
            return
        }
        defer { appModel.endPipelineOperation("triage") }
        guard !selectedRetries.isEmpty else {
            notify("请先勾选要重新运行 LLM 入库的项目")
            return
        }
        let selected = items.filter { selectedRetries.contains($0.id) }.prefix(50)
        guard !selected.isEmpty else { return }
        var resolved = 0
        var failed = 0
        retryProgress = RetryProgressState(done: 0, total: selected.count, resolved: 0, failed: 0)
        for (index, item) in selected.enumerated() {
            do {
                let result = try await appModel.apiClient.retryTriageSegment(segmentId: item.id)
                if result.status == "ready_delivery" {
                    _ = try await appModel.apiClient.publishHandoffSegment(segmentId: item.id)
                    resolved += 1
                } else if result.status != "needs_triage" {
                    resolved += 1
                }
            } catch {
                failed += 1
            }
            retryProgress = RetryProgressState(done: index + 1, total: selected.count, resolved: resolved, failed: failed)
        }
        selectedRetries.removeAll()
        retryProgress = nil
        await refresh()
        notify("批量重试完成：\(resolved) 项已完成判断或发布到中转仓库\(failed > 0 ? "，\(failed) 项调用失败" : "")")
    }

    // MARK: - 过去学生归档

    @MainActor
    private func archiveEligibleRetired() async {
        guard !eligibleRetired.isEmpty else {
            notify("当前没有同时满足时间和目录条件的过去学生")
            return
        }
        archivingRetired = true
        defer { archivingRetired = false }
        do {
            let result = try await appModel.apiClient.archiveRetired(
                studentNames: eligibleRetired.map { $0.studentName },
                thresholdMonths: archiveMonths
            )
            await refresh()
            notify("已归档 \(result.archivedNames ?? 0) 名过去学生；历史原文仍保留")
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func changeArchiveMonths(_ months: Int) async {
        do {
            _ = try await appModel.apiClient.saveTriageArchivePolicy(thresholdMonths: months)
            archiveMonths = months
            notify("旧消息程序初筛阈值已改为 \(months) 个月")
            // 重新拉取归档资格
            do {
                let retired = try await appModel.apiClient.fetchRetiredEligibility(thresholdMonths: months)
                retiredData = retired
            } catch {
                // 静默：归档资格刷新非关键
            }
        } catch {
            notify(error.localizedDescription)
        }
    }

    // MARK: - 花名册

    @MainActor
    private func scanRoster() async {
        scanningRoster = true
        defer { scanningRoster = false }
        do {
            let result = try await appModel.apiClient.refreshDirectory()
            await refresh()
            notify("花名册扫描完成：\(result.studentCount ?? 0) 名在册学生，新增 \(result.newStudentCount ?? 0) 名，生成 \(result.suggestionsCreated ?? 0) 条绑定建议\(result.automaticBindingsCreated.map { "，自动绑定 \($0) 条" } ?? "")")
        } catch {
            notify(error.localizedDescription)
        }
    }

    @MainActor
    private func acceptRosterSuggestion(_ suggestion: BindingSuggestion) async {
        do {
            _ = try await appModel.apiClient.acceptBindingSuggestion(suggestionId: suggestion.id)
            await refresh()
            notify("已将「\(suggestion.conversationTitle ?? "未命名会话")」绑定到 \(suggestion.studentName ?? "—")")
        } catch {
            notify(error.localizedDescription)
        }
    }
}

// MARK: - PipelineActionButton

/// 三个步骤切换的大按钮卡片
private struct PipelineActionButton: View {
    let number: String
    let symbol: String
    let symbolColor: Color
    let title: String
    let subtitle: String
    let countText: String
    let countHighlight: Bool
    let active: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(number)
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                    Spacer()
                    if active {
                        Pill(text: "正在查看", tone: .blue)
                    }
                }
                HStack(spacing: 10) {
                    Text(symbol)
                        .font(.title2)
                        .foregroundStyle(symbolColor)
                        .frame(width: 24)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title).font(.headline)
                        Text(subtitle)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                HStack {
                    Text(countText)
                        .font(.caption.bold())
                        .foregroundStyle(countHighlight ? .orange : .primary)
                    Spacer()
                    Text(active ? "→" : "打开 →")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 10)
                    .fill(active
                          ? Color.accentColor.opacity(0.08)
                          : Color(nsColor: .controlBackgroundColor).opacity(0.3))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(active ? Color.accentColor.opacity(0.4) : .white.opacity(0.08),
                                  lineWidth: active ? 1 : 0.5)
            )
        }
        .buttonStyle(.plain)
    }
}
