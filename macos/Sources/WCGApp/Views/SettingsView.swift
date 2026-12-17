// SettingsView.swift - 设置与隐私页
// 常用设置优先；主链模型和筛选规则默认收进“高级配置”。

import AppKit
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var appModel

    // GET /api/v1/settings 原始响应
    @State private var data: SettingsResponse?
    @State private var loading: Bool = true
    @State private var loadError: String?

    // 卡片 1：附加工具模型
    @State private var cloudModelEnabled: Bool = false
    @State private var baseUrl: String = ""
    @State private var model: String = ""
    @State private var reasoningEffort: String = "auto"
    @State private var apiKey: String = ""
    @State private var keychainConfigured: Bool = false

    // 卡片 2：主链模型
    @State private var profiles: [ModelProfile] = []
    @State private var editingProfileId: String = ""
    @State private var profileName: String = ""
    @State private var profileBaseUrl: String = ""
    @State private var profileManagementBaseUrl: String = ""
    @State private var profileModel: String = ""
    @State private var profileLocation: String = "cloud"
    @State private var profileCapability: String = "chat"
    @State private var profileAutoLoad: Bool = false
    @State private var profileAssignSummary: Bool = false
    @State private var profileAssignSearchAnswer: Bool = false
    @State private var embeddingCheck: EmbeddingCheckResponse?
    @State private var profileReasoningEffort: String = "auto"
    @State private var profileKey: String = ""

    // 卡片 3：会话黑白名单
    @State private var policyEnabled: Bool = false
    @State private var policyMode: String = "all_except_denylist"
    @State private var allowIdsText: String = ""
    @State private var denyIdsText: String = ""
    @State private var includePatternsText: String = ""
    @State private var excludePatternsText: String = ""
    @State private var excludeSubtitlePatternsText: String = ""

    // 卡片 4：ST 只读花名册
    @State private var stEnabled: Bool = false
    @State private var stBaseUrl: String = ""
    @State private var stToken: String = ""
    @State private var tokenConfigured: Bool = false

    // 卡片 5：ST 花名册白名单
    @State private var rosterEnabled: Bool = false
    @State private var bindingMode: String = "suggest"

    // 卡片 6：受控草稿操作
    @State private var draftInsertionEnabled: Bool = false
    @State private var draftAuthorizationVersion: String = ""
    @State private var draftAuthorizedAt: String = ""
    @State private var acknowledgeNoSendBoundary: Bool = false
    @State private var restoreUnreadEnabled: Bool = false
    @State private var savedRestoreUnreadEnabled: Bool = false
    @State private var restoreUnreadAuthorizationVersion: String = ""
    @State private var restoreUnreadAuthorizedAt: String = ""
    @State private var acknowledgeRestoreUnreadBoundary: Bool = false

    // 卡片 7：隐私
    @State private var retentionDays: String = ""
    @State private var noticeRead: Bool = false
    @State private var deleteConfirmation: String = ""

    @State private var saving: Bool = false
    @State private var exporting: Bool = false
    @State private var advancedExpanded: Bool = false
    @State private var doctorReport: DoctorReport?
    @State private var doctorRunning: Bool = false

    private let effortOptions = ["auto", "none", "low", "medium", "high"]
    private let locationOptions = ["cloud", "local"]
    private let capabilityOptions = ["chat", "embedding"]
    private let modeOptions = ["all_except_denylist", "allowlist_only"]
    private let bindingOptions = ["suggest", "auto_exact"]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "本机配置",
                    title: "设置与隐私",
                    description: "所有配置仅保存在本机。模型 API Key 通过 Keychain 存储，不进入日志或归档。",
                    action: AnyView(
                        Button {
                            Task { await saveMainSettings() }
                        } label: {
                            if saving {
                                ProgressView().controlSize(.small).tint(.white)
                                Text("保存中…")
                            } else {
                                Text("保存模型与隐私")
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!SettingsLoadPolicy.canSave(
                            hasConfirmedSettings: data != nil,
                            isSaving: saving
                        ))
                    )
                )

                WCGCard {
                    VStack(alignment: .leading, spacing: 6) {
                        Toggle("允许按需展开企微记录、下载附件", isOn: appModel.fetchGrant)
                            .disabled(appModel.agentActivity == nil)
                        Text(appModel.agentActivity == nil ? "尚未连接支持附件补抓的本机服务。" : "仅对指定会话生效。切换后立即保存，无需点击「保存模型与隐私」。")
                            .font(.caption).foregroundStyle(.secondary)
                        if !appModel.agentNote.isEmpty { Text(appModel.agentNote).font(.caption) }
                    }
                }
                if let loadError {
                    CoreLoadFailureCard(
                        title: data == nil ? "设置读取失败" : "设置刷新失败，继续显示上次确认内容",
                        message: loadError
                    ) {
                        Task { await loadSettings() }
                    }
                }

                if loading && data == nil {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在加载设置…").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(40)
                } else if data != nil {
                    settingsSectionHeader(
                        title: "常用设置",
                        subtitle: "附加工具、Student Track 与受控草稿能力"
                    )
                    auxiliaryModelCard
                    studentTrackCard
                    draftOperationsCard
                    doctorCard

                    DisclosureGroup(isExpanded: $advancedExpanded) {
                        VStack(alignment: .leading, spacing: 16) {
                            mainModelCard
                            conversationPolicyCard
                            rosterPolicyCard
                        }
                        .padding(.top, 14)
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: "slider.horizontal.3")
                                .foregroundStyle(.secondary)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("高级配置")
                                    .font(.headline)
                                Text("主链模型、会话范围与自动绑定策略")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .padding(16)
                    .glassBackground(cornerRadius: 12)

                    settingsSectionHeader(
                        title: "数据管理",
                        subtitle: "保留、导出与删除本机附加数据"
                    )
                    privacyCard
                }
            }
            .padding(24)
        }
        .task {
            await loadSettings()
        }
    }

    // MARK: - 卡片 1：附加工具模型

    private var doctorCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .top, spacing: 12) {
                    cardHeader(
                        icon: "stethoscope",
                        title: "系统检查",
                        subtitle: "只检查企微、权限、本机后端、数据目录与 exchange 协议状态"
                    )
                    Spacer()
                    if let report = doctorReport {
                        Pill(text: doctorOverallLabel(report.overallStatus), tone: doctorOverallTone(report.overallStatus))
                    }
                    Button {
                        Task { await runDoctor() }
                    } label: {
                        if doctorRunning {
                            ProgressView().controlSize(.small)
                            Text("检查中…")
                        } else {
                            Label("运行检查", systemImage: "arrow.clockwise")
                        }
                    }
                    .buttonStyle(.bordered)
                    .disabled(doctorRunning)
                }

                if let report = doctorReport {
                    Divider()
                    ForEach(report.checks) { check in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 8) {
                                Image(systemName: doctorStatusIcon(check.status))
                                    .foregroundStyle(doctorStatusColor(check.status))
                                Text(check.title).font(.subheadline.weight(.semibold))
                                Spacer()
                                Text(doctorCheckLabel(check.status))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            if let error = check.error {
                                if let cause = error.cause, !cause.isEmpty {
                                    Text("原因：\(cause)").font(.caption).foregroundStyle(.secondary)
                                }
                                if let nextStep = error.nextStep, !nextStep.isEmpty {
                                    Text("下一步：\(nextStep)").font(.caption).foregroundStyle(.secondary)
                                }
                                if error.recommendedAction == "open_accessibility_settings" {
                                    Button("打开辅助功能设置") { openAccessibilitySettings() }
                                        .buttonStyle(.link)
                                        .font(.caption)
                                }
                            }
                        }
                        if check.id != report.checks.last?.id { Divider() }
                    }
                    Text("检查不会扫描聊天正文、调用模型、写入 handoff 包或触发发送。")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                } else {
                    Text("尚未运行。本机后端可用后点击“运行检查”获取可恢复问题与下一步操作。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private var auxiliaryModelCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "brain", title: "附加工具模型", subtitle: "用于摘要、报告等附加工具的模型调用")

                Toggle("启用云端模型", isOn: $cloudModelEnabled)

                HStack(spacing: 16) {
                    labeledField("Base URL") {
                        TextField("https://api.example.com/v1", text: $baseUrl)
                            .textFieldStyle(.roundedBorder)
                    }
                    labeledField("模型") {
                        TextField("gpt-4o-mini", text: $model)
                            .textFieldStyle(.roundedBorder)
                    }
                }

                HStack(spacing: 16) {
                    labeledField("推理力度") {
                        Picker("推理力度", selection: $reasoningEffort) {
                            ForEach(effortOptions, id: \.self) { Text(effortLabel($0)).tag($0) }
                        }
                        .pickerStyle(.menu)
                    }
                    labeledField("API Key") {
                        SecureField(
                            keychainConfigured ? "已存入 Keychain（留空保留）" : "粘贴 API Key",
                            text: $apiKey
                        )
                        .textFieldStyle(.roundedBorder)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Keychain").font(.caption).foregroundStyle(.secondary)
                        Pill(
                            text: keychainConfigured ? "已配置" : "未配置",
                            tone: keychainConfigured ? .green : .neutral
                        )
                    }
                }
            }
        }
    }

    // MARK: - 卡片 2：主链模型

    private var mainModelCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "link", title: "主链模型", subtitle: "用于确定性初筛与 LLM 筛选的模型配置")

                // 已有 profile 列表
                if !profiles.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("已有模型配置").font(.caption).foregroundStyle(.secondary)
                        ForEach(profiles, id: \.id) { profile in
                            Button {
                                editingProfileId = profile.id
                                profileName = profile.name ?? ""
                                profileBaseUrl = profile.baseUrl ?? ""
                                profileManagementBaseUrl = profile.managementBaseUrl ?? ""
                                profileModel = profile.model ?? ""
                                profileLocation = profile.location ?? "cloud"
                                profileCapability = profile.capability ?? "chat"
                                profileAutoLoad = profile.autoLoad ?? false
                                profileAssignSummary = data?.modelAssignments?.summaryProfileId == profile.id
                                profileAssignSearchAnswer = data?.modelAssignments?.searchAnswerProfileId == profile.id
                                profileReasoningEffort = profile.reasoningEffort ?? "auto"
                                profileKey = ""
                            } label: {
                                HStack(spacing: 8) {
                                    Image(systemName: "circle.dashed")
                                        .foregroundColor(editingProfileId == profile.id ? .accentColor : .secondary)
                                    Text(profile.name ?? profile.id).font(.body)
                                    if let model = profile.model {
                                        Text(model).font(.caption).foregroundStyle(.secondary)
                                    }
                                    Pill(
                                        text: profile.capability == "embedding" ? "Embedding" : "Chat",
                                        tone: profile.capability == "embedding" ? .blue : .neutral
                                    )
                                    if profile.keychainConfigured == true {
                                        Pill(text: "Keychain", tone: .green)
                                    }
                                    Spacer()
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }

                Divider()

                // 编辑区
                VStack(alignment: .leading, spacing: 8) {
                    Text("编辑模型配置").font(.caption).foregroundStyle(.secondary)

                    HStack(spacing: 16) {
                        labeledField("ID") {
                            TextField("profile-id", text: $editingProfileId)
                                .textFieldStyle(.roundedBorder)
                        }
                        labeledField("名称") {
                            TextField("主链模型", text: $profileName)
                                .textFieldStyle(.roundedBorder)
                        }
                    }

                    HStack(spacing: 16) {
                        labeledField("Base URL") {
                            TextField("https://api.example.com/v1", text: $profileBaseUrl)
                                .textFieldStyle(.roundedBorder)
                        }
                        labeledField("模型") {
                            TextField("gpt-4o", text: $profileModel)
                                .textFieldStyle(.roundedBorder)
                        }
                    }

                    if profileCapability == "embedding" {
                        labeledField("LM Studio 管理地址") {
                            TextField("http://127.0.0.1:1234", text: $profileManagementBaseUrl)
                                .textFieldStyle(.roundedBorder)
                        }
                    }

                    HStack(spacing: 16) {
                        labeledField("能力") {
                            Picker("能力", selection: $profileCapability) {
                                ForEach(capabilityOptions, id: \.self) { Text($0 == "embedding" ? "Embedding" : "聊天").tag($0) }
                            }
                            .pickerStyle(.menu)
                        }
                        labeledField("位置") {
                            Picker("位置", selection: $profileLocation) {
                                ForEach(locationOptions, id: \.self) { Text(locationLabel($0)).tag($0) }
                            }
                            .pickerStyle(.menu)
                        }
                        labeledField("推理力度") {
                            Picker("推理力度", selection: $profileReasoningEffort) {
                                ForEach(effortOptions, id: \.self) { Text(effortLabel($0)).tag($0) }
                            }
                            .pickerStyle(.menu)
                        }
                        labeledField("Profile Key") {
                            SecureField("粘贴 API Key", text: $profileKey)
                                .textFieldStyle(.roundedBorder)
                        }
                        if profileCapability == "embedding" {
                            Label("自动加载本地模型（固定启用）", systemImage: "arrow.down.circle")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }

                    Button {
                        Task { await saveProfile() }
                    } label: {
                        Text(profileCapability == "embedding" ? "保存并分配 Embedding" : "保存并分配模型")
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(saving || editingProfileId.isEmpty)
                    if profileCapability == "chat" {
                        Toggle("同时分配给摘要中心", isOn: $profileAssignSummary)
                            .toggleStyle(.checkbox)
                        Toggle("同时分配给检索回答", isOn: $profileAssignSearchAnswer)
                            .toggleStyle(.checkbox)
                    } else {
                        HStack {
                            Button("检测并加载") { Task { await checkEmbedding() } }
                                .buttonStyle(.bordered)
                            if let embeddingCheck {
                                Text(embeddingCheck.status == "loaded"
                                     ? "已加载 \(embeddingCheck.modelKey ?? "") · 维度 \(embeddingCheck.embeddingDimension.map(String.init) ?? "未知")"
                                     : (embeddingCheck.lastError ?? embeddingCheck.status))
                                    .font(.caption)
                                    .foregroundStyle(embeddingCheck.status == "loaded" ? Color.secondary : Color.orange)
                            }
                        }
                    }
                }
            }
        }
    }

    // MARK: - 卡片 3：会话黑白名单

    private var conversationPolicyCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "line.3.horizontal.decrease", title: "会话黑白名单", subtitle: "控制哪些会话进入候选消息包筛选")

                Toggle("启用会话过滤", isOn: $policyEnabled)

                labeledField("模式") {
                    Picker("模式", selection: $policyMode) {
                        ForEach(modeOptions, id: \.self) { Text(modeLabel($0)).tag($0) }
                    }
                    .pickerStyle(.segmented)
                }

                HStack(spacing: 16) {
                    labeledField("允许会话 ID（每行一个）") {
                        TextEditor(text: $allowIdsText)
                            .font(.system(.caption, design: .monospaced))
                            .frame(minHeight: 60, maxHeight: 80)
                            .padding(4)
                            .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                    }
                    labeledField("排除会话 ID（每行一个）") {
                        TextEditor(text: $denyIdsText)
                            .font(.system(.caption, design: .monospaced))
                            .frame(minHeight: 60, maxHeight: 80)
                            .padding(4)
                            .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                    }
                }

                HStack(spacing: 16) {
                    labeledField("包含标题模式（每行一个）") {
                        TextEditor(text: $includePatternsText)
                            .font(.system(.caption, design: .monospaced))
                            .frame(minHeight: 60, maxHeight: 80)
                            .padding(4)
                            .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                    }
                    labeledField("排除标题模式（每行一个）") {
                        TextEditor(text: $excludePatternsText)
                            .font(.system(.caption, design: .monospaced))
                            .frame(minHeight: 60, maxHeight: 80)
                            .padding(4)
                            .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                    }
                }

                labeledField("排除副标题模式（每行一个）") {
                    TextEditor(text: $excludeSubtitlePatternsText)
                        .font(.system(.caption, design: .monospaced))
                        .frame(minHeight: 60, maxHeight: 80)
                        .padding(4)
                        .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                }

                Button {
                    Task { await saveConversationPolicy() }
                } label: {
                    Text("保存范围")
                }
                .buttonStyle(.borderedProminent)
                .disabled(saving)
            }
        }
    }

    // MARK: - 卡片 4：ST 只读花名册

    private var studentTrackCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "person.2", title: "ST 只读花名册", subtitle: "Student Track 集成凭据，用于读取花名册与回执")

                Toggle("启用 Student Track 集成", isOn: $stEnabled)

                HStack(spacing: 16) {
                    labeledField("Base URL") {
                        TextField("https://student-track.local", text: $stBaseUrl)
                            .textFieldStyle(.roundedBorder)
                    }
                    labeledField("Integration Token") {
                        SecureField(
                            tokenConfigured ? "已配置（留空保留）" : "粘贴 Integration Token",
                            text: $stToken
                        )
                        .textFieldStyle(.roundedBorder)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Token").font(.caption).foregroundStyle(.secondary)
                        Pill(
                            text: tokenConfigured ? "已配置" : "未配置",
                            tone: tokenConfigured ? .green : .neutral
                        )
                    }
                }

                Button {
                    Task { await saveStudentTrack() }
                } label: {
                    Text("保存")
                }
                .buttonStyle(.borderedProminent)
                .disabled(saving)
            }
        }
    }

    // MARK: - 卡片 5：ST 花名册白名单

    private var rosterPolicyCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "checkmark.shield", title: "ST 花名册白名单", subtitle: "控制花名册绑定策略")

                Toggle("启用花名册白名单", isOn: $rosterEnabled)

                labeledField("绑定模式") {
                    Picker("绑定模式", selection: $bindingMode) {
                        ForEach(bindingOptions, id: \.self) { Text(bindingLabel($0)).tag($0) }
                    }
                    .pickerStyle(.segmented)
                }

                Button {
                    Task { await saveRosterPolicy() }
                } label: {
                    Text("保存策略")
                }
                .buttonStyle(.borderedProminent)
                .disabled(saving)
            }
        }
    }

    // MARK: - 卡片 6：受控草稿操作

    private var draftOperationsCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(
                    icon: "text.cursor",
                    title: "企微草稿填入",
                    subtitle: "draft-fill-v1 只填入空白输入框，最终发送始终由你在企微完成"
                )

                AmberBanner(
                    text: "WCG 永不发送消息",
                    description: "每次操作都会重新校验目标会话；同名会话不猜测，已有草稿不覆盖，也不会点击发送或模拟回车。",
                    slim: true
                )

                Toggle("启用受控草稿填入", isOn: $draftInsertionEnabled)

                if draftAuthorizationVersion.isEmpty && draftInsertionEnabled {
                    Toggle(
                        "我理解此授权仅允许填入空白输入框，不包含发送能力",
                        isOn: $acknowledgeNoSendBoundary
                    )
                    .toggleStyle(.checkbox)
                }

                HStack(spacing: 10) {
                    Pill(
                        text: draftInsertionEnabled ? "草稿填入已启用" : "草稿填入已关闭",
                        tone: draftInsertionEnabled ? .green : .neutral
                    )
                    if !draftAuthorizationVersion.isEmpty {
                        Text("授权版本 \(draftAuthorizationVersion)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                }

                if !draftAuthorizedAt.isEmpty {
                    Text("首次授权时间：\(draftAuthorizedAt)")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }

                Divider().padding(.vertical, 4)

                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "envelope.badge")
                        .foregroundStyle(.orange)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("扫描后恢复未读")
                            .font(.subheadline.weight(.semibold))
                        Text("仅对扫描开始时未读、且本次归档实际触碰过的会话恢复未读标记；恢复失败不会重跑整批。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                Toggle("启用扫描后未读恢复", isOn: $restoreUnreadEnabled)

                if restoreUnreadAuthorizationVersion.isEmpty && restoreUnreadEnabled {
                    Toggle(
                        "我允许 WCG 在企微中调用“标为未读”；此能力不发送消息",
                        isOn: $acknowledgeRestoreUnreadBoundary
                    )
                    .toggleStyle(.checkbox)
                }

                HStack(spacing: 10) {
                    Pill(
                        text: restoreUnreadHasUnsavedChanges
                            ? "未读恢复更改未保存"
                            : restoreUnreadEnabled ? "未读恢复已启用" : "未读恢复已关闭",
                        tone: restoreUnreadHasUnsavedChanges
                            ? .amber
                            : restoreUnreadEnabled ? .green : .neutral
                    )
                    if !restoreUnreadAuthorizationVersion.isEmpty {
                        Text("授权版本 \(restoreUnreadAuthorizationVersion)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                }

                if !restoreUnreadAuthorizedAt.isEmpty {
                    Text("首次授权时间：\(restoreUnreadAuthorizedAt)")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }

                if restoreUnreadHasUnsavedChanges {
                    Text(
                        savedRestoreUnreadEnabled
                            ? "尚未保存；下一次同步仍会执行未读恢复。"
                            : "尚未保存；下一次同步仍不会执行未读恢复。"
                    )
                    .font(.caption2)
                    .foregroundStyle(.orange)
                }

                Button {
                    Task { await saveDraftOperations() }
                } label: {
                    Text("保存企微操作授权")
                }
                .buttonStyle(.borderedProminent)
                .disabled(
                    saving
                        || (draftInsertionEnabled
                            && draftAuthorizationVersion.isEmpty
                            && !acknowledgeNoSendBoundary)
                        || (restoreUnreadEnabled
                            && restoreUnreadAuthorizationVersion.isEmpty
                            && !acknowledgeRestoreUnreadBoundary)
                )
            }
        }
    }

    private var restoreUnreadHasUnsavedChanges: Bool {
        restoreUnreadEnabled != savedRestoreUnreadEnabled
    }

    // MARK: - 卡片 7：隐私

    private var privacyCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                cardHeader(icon: "lock.shield", title: "隐私", subtitle: "数据保留与删除")

                HStack(spacing: 16) {
                    labeledField("保留天数") {
                        TextField("90", text: $retentionDays)
                            .textFieldStyle(.roundedBorder)
                    }
                    Spacer()
                }

                Toggle("已阅读隐私须知", isOn: $noticeRead)

                // 归档路径只读显示
                labeledField("归档路径") {
                    Text(data?.paths?.archiveDatabase ?? "未配置")
                        .font(.system(.caption, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(6)
                        .background(Color(nsColor: .controlBackgroundColor).opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                }

                Button {
                    Task { await exportData() }
                } label: {
                    if exporting {
                        ProgressView().controlSize(.small)
                        Text("导出中…")
                    } else {
                        Text("导出 WCG 数据")
                    }
                }
                .buttonStyle(.bordered)
                .disabled(exporting)

                Divider()

                // 删除区
                VStack(alignment: .leading, spacing: 8) {
                    Text("删除附加数据").font(.body.bold())
                    Text("输入 DELETE 确认删除本地评审数据；归档数据库与 Student Track 数据不受影响。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    HStack(spacing: 8) {
                        TextField("DELETE", text: $deleteConfirmation)
                            .textFieldStyle(.roundedBorder)
                            .frame(maxWidth: 120)
                        Button(role: .destructive) {
                            Task { await deleteData() }
                        } label: {
                            Text("删除附加数据")
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.red)
                        .disabled(deleteConfirmation != "DELETE")
                    }
                }
            }
        }
    }

    // MARK: - 通用组件

    /// 卡片头部：图标 + 标题 + 副标题
    private func cardHeader(icon: String, title: String, subtitle: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: icon)
                .foregroundColor(.accentColor)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.headline)
                Text(subtitle).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
    }

    /// 带标签的字段容器
    private func labeledField<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            content()
        }
    }

    private func settingsSectionHeader(title: String, subtitle: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.title3.bold())
            Text(subtitle)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private func doctorOverallLabel(_ value: String) -> String {
        switch value {
        case "healthy": "状态正常"
        case "attention": "需要注意"
        case "blocked": "存在阻塞"
        default: value
        }
    }

    private func doctorOverallTone(_ value: String) -> PillTone {
        switch value {
        case "healthy": .green
        case "attention": .amber
        case "blocked": .red
        default: .neutral
        }
    }

    private func doctorCheckLabel(_ value: String) -> String {
        switch value {
        case "pass": "通过"
        case "warning": "注意"
        case "fail": "阻塞"
        default: value
        }
    }

    private func doctorStatusIcon(_ value: String) -> String {
        switch value {
        case "pass": "checkmark.circle.fill"
        case "warning": "exclamationmark.triangle.fill"
        default: "xmark.octagon.fill"
        }
    }

    private func doctorStatusColor(_ value: String) -> Color {
        switch value {
        case "pass": .green
        case "warning": .orange
        default: .red
        }
    }

    private func openAccessibilitySettings() {
        guard let url = URL(
            string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        ) else { return }
        NSWorkspace.shared.open(url)
    }

    private func effortLabel(_ value: String) -> String {
        switch value {
        case "auto": "自动"
        case "none": "不指定"
        case "low": "低"
        case "medium": "中"
        case "high": "高"
        default: value
        }
    }

    private func locationLabel(_ value: String) -> String {
        switch value {
        case "cloud": "云端"
        case "local": "本机"
        default: value
        }
    }

    private func modeLabel(_ value: String) -> String {
        switch value {
        case "all_except_denylist": "除排除项外全部"
        case "allowlist_only": "仅允许列表"
        default: value
        }
    }

    private func bindingLabel(_ value: String) -> String {
        switch value {
        case "suggest": "仅建议，由教师确认"
        case "auto_exact": "仅精确匹配时自动绑定"
        default: value
        }
    }

    // MARK: - 数据加载与保存

    /// 加载设置并填充本地 @State
    private func loadSettings() async {
        await MainActor.run { loading = true }
        do {
            let response = try await appModel.apiClient.fetchSettings()
            await MainActor.run {
                data = response
                apply(response)
                loadError = nil
                loading = false
            }
        } catch {
            await MainActor.run {
                loadError = error.localizedDescription
                loading = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    private func runDoctor() async {
        await MainActor.run { doctorRunning = true }
        do {
            let report = try await appModel.apiClient.runDoctor()
            await MainActor.run {
                doctorReport = report
                doctorRunning = false
            }
        } catch {
            await MainActor.run {
                doctorRunning = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 把 SettingsResponse 同步到本地编辑字段
    private func apply(_ response: SettingsResponse) {
        // 卡片 1
        cloudModelEnabled = response.model?.cloudModelEnabled ?? false
        baseUrl = response.model?.baseUrl ?? ""
        model = response.model?.model ?? ""
        reasoningEffort = response.model?.reasoningEffort ?? "auto"
        keychainConfigured = response.keychainConfigured ?? false
        // 卡片 2
        profiles = response.modelProfiles ?? []
        let assignedId = response.modelAssignments?.triageProfileId
        if let selected = profiles.first(where: { $0.id == assignedId }) ?? profiles.first {
            editingProfileId = selected.id
            profileName = selected.name ?? ""
            profileBaseUrl = selected.baseUrl ?? ""
            profileManagementBaseUrl = selected.managementBaseUrl ?? ""
            profileModel = selected.model ?? ""
            profileLocation = selected.location ?? "cloud"
            profileCapability = selected.capability ?? "chat"
            profileAutoLoad = selected.autoLoad ?? false
            profileReasoningEffort = selected.reasoningEffort ?? "auto"
            profileAssignSummary = response.modelAssignments?.summaryProfileId == selected.id
            profileAssignSearchAnswer = response.modelAssignments?.searchAnswerProfileId == selected.id
        }
        // 卡片 3
        policyEnabled = response.conversationPolicy?.enabled ?? false
        policyMode = response.conversationPolicy?.mode ?? "all_except_denylist"
        allowIdsText = lines(response.conversationPolicy?.allowConversationIds ?? [])
        denyIdsText = lines(response.conversationPolicy?.denyConversationIds ?? [])
        includePatternsText = lines(response.conversationPolicy?.includeTitlePatterns ?? [])
        excludePatternsText = lines(response.conversationPolicy?.excludeTitlePatterns ?? [])
        excludeSubtitlePatternsText = lines(response.conversationPolicy?.excludeSubtitlePatterns ?? [])
        // 卡片 4
        stEnabled = response.studentTrack?.enabled ?? false
        stBaseUrl = response.studentTrack?.baseUrl ?? ""
        tokenConfigured = response.studentTrack?.tokenConfigured ?? false
        // 卡片 5
        rosterEnabled = response.rosterPolicy?.enabled ?? false
        bindingMode = response.rosterPolicy?.bindingMode ?? "suggest"
        // 卡片 6
        draftInsertionEnabled = response.operations?.draftInsertionEnabled ?? false
        draftAuthorizationVersion = response.operations?.draftAuthorizationVersion ?? ""
        draftAuthorizedAt = response.operations?.draftAuthorizedAt ?? ""
        acknowledgeNoSendBoundary = false
        restoreUnreadEnabled = response.operations?.restoreUnreadEnabled ?? false
        savedRestoreUnreadEnabled = restoreUnreadEnabled
        restoreUnreadAuthorizationVersion =
            response.operations?.restoreUnreadAuthorizationVersion ?? ""
        restoreUnreadAuthorizedAt = response.operations?.restoreUnreadAuthorizedAt ?? ""
        acknowledgeRestoreUnreadBoundary = false
        // 卡片 7
        retentionDays = String(response.privacy?.retentionDays ?? 90)
        noticeRead = response.privacy?.noticeRead ?? false
    }

    /// 保存主配置（卡片 1 + 隐私字段）
    private func saveMainSettings() async {
        guard data != nil else { return }
        await MainActor.run { saving = true }
        do {
            let request = SettingsSaveRequest(
                cloudModelEnabled: cloudModelEnabled,
                provider: "openai",
                baseUrl: baseUrl,
                model: model,
                reasoningEffort: reasoningEffort,
                retentionDays: Int(retentionDays) ?? 90,
                noticeRead: noticeRead
            )
            _ = try await appModel.apiClient.saveSettings(request)
            // 若填了 apiKey，单独保存到 Keychain
            if !apiKey.isEmpty {
                _ = try await appModel.apiClient.saveModelKey(apiKey: apiKey)
                await MainActor.run {
                    keychainConfigured = true
                    apiKey = ""
                }
            }
            await MainActor.run {
                saving = false
                appModel.notify("设置已保存")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 保存主链模型 profile 并设为初筛模型
    private func saveProfile() async {
        guard !editingProfileId.isEmpty else { return }
        await MainActor.run { saving = true }
        do {
            let existing = profiles.first(where: { $0.id == editingProfileId })
            let request = ModelProfileRequest(
                id: editingProfileId,
                name: profileName,
                baseUrl: profileBaseUrl,
                model: profileModel,
                location: profileLocation,
                capability: profileCapability,
                autoLoad: profileCapability == "embedding" ? true : profileAutoLoad,
                managementBaseUrl: profileManagementBaseUrl.isEmpty ? nil : profileManagementBaseUrl,
                enabled: existing?.enabled ?? true,
                timeoutSeconds: existing?.timeoutSeconds ?? 60,
                reasoningEffort: profileReasoningEffort,
                apiKey: profileKey
            )
            _ = try await appModel.apiClient.saveModelProfile(request)
            let assignments = data?.modelAssignments
            _ = try await appModel.apiClient.saveModelAssignments(
                ModelAssignmentsRequest(
                    triageProfileId: profileCapability == "chat"
                        ? editingProfileId
                        : assignments?.triageProfileId == editingProfileId ? nil : assignments?.triageProfileId,
                    summaryProfileId: profileCapability == "chat" && profileAssignSummary
                        ? editingProfileId
                        : assignments?.summaryProfileId == editingProfileId
                        ? nil
                        : assignments?.summaryProfileId,
                    embeddingProfileId: profileCapability == "embedding"
                        ? editingProfileId
                        : assignments?.embeddingProfileId == editingProfileId ? nil : assignments?.embeddingProfileId,
                    searchAnswerProfileId: profileCapability == "chat" && profileAssignSearchAnswer
                        ? editingProfileId
                        : assignments?.searchAnswerProfileId == editingProfileId
                        ? nil
                        : assignments?.searchAnswerProfileId
                )
            )
            await MainActor.run {
                saving = false
                profileKey = ""
                appModel.notify(profileCapability == "embedding" ? "Embedding 模型已保存并分配给本地索引" : "主链模型已保存并设为初筛模型")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    private func checkEmbedding() async {
        do {
            let result = try await appModel.apiClient.checkSearchEmbeddingModel()
            await MainActor.run { embeddingCheck = result }
        } catch {
            await MainActor.run { appModel.notify(error.localizedDescription) }
        }
    }

    /// 保存会话黑白名单
    private func saveConversationPolicy() async {
        await MainActor.run { saving = true }
        do {
            let request = ConversationPolicyRequest(
                enabled: policyEnabled,
                mode: policyMode,
                allowConversationIds: parseLines(allowIdsText),
                denyConversationIds: parseLines(denyIdsText),
                includeTitlePatterns: parseLines(includePatternsText),
                excludeTitlePatterns: parseLines(excludePatternsText),
                excludeSubtitlePatterns: parseLines(excludeSubtitlePatternsText)
            )
            _ = try await appModel.apiClient.saveConversationPolicy(request)
            await MainActor.run {
                saving = false
                appModel.notify("会话范围已保存")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 保存 Student Track 集成
    private func saveStudentTrack() async {
        await MainActor.run { saving = true }
        do {
            let request = StudentTrackRequest(
                enabled: stEnabled,
                baseUrl: stBaseUrl,
                token: stToken
            )
            _ = try await appModel.apiClient.saveStudentTrackIntegration(request)
            await MainActor.run {
                saving = false
                if !stToken.isEmpty { tokenConfigured = true }
                stToken = ""
                appModel.notify("Student Track 集成已保存")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 保存花名册白名单策略
    private func saveRosterPolicy() async {
        await MainActor.run { saving = true }
        do {
            let request = RosterPolicyRequest(
                enabled: rosterEnabled,
                bindingMode: bindingMode
            )
            _ = try await appModel.apiClient.saveRosterPolicy(request)
            await MainActor.run {
                saving = false
                appModel.notify("花名册策略已保存")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 保存 draft-fill-v1 一次授权；服务端负责阻止未确认的首次启用。
    private func saveDraftOperations() async {
        await MainActor.run { saving = true }
        do {
            _ = try await appModel.apiClient.saveDraftOperations(
                enabled: draftInsertionEnabled,
                acknowledgeNoSendBoundary: acknowledgeNoSendBoundary,
                restoreUnreadEnabled: restoreUnreadEnabled,
                acknowledgeRestoreUnreadBoundary: acknowledgeRestoreUnreadBoundary
            )
            await MainActor.run {
                saving = false
                acknowledgeNoSendBoundary = false
                acknowledgeRestoreUnreadBoundary = false
                appModel.notify("企微受控操作设置已保存；所有能力均不包含发送")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                saving = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 导出 WCC 数据
    private func exportData() async {
        await MainActor.run { exporting = true }
        do {
            _ = try await appModel.apiClient.exportPrivacyData()
            await MainActor.run {
                exporting = false
                appModel.notify("已导出本地评审数据")
            }
        } catch {
            await MainActor.run {
                exporting = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 删除附加数据
    private func deleteData() async {
        do {
            _ = try await appModel.apiClient.deletePrivacyData(confirmation: "DELETE")
            await MainActor.run {
                deleteConfirmation = ""
                appModel.notify("已删除本地附加数据")
            }
            await loadSettings()
        } catch {
            await MainActor.run {
                appModel.notify(error.localizedDescription)
            }
        }
    }

    // MARK: - TextEditor 与 [String] 互转

    /// [String] -> 多行文本
    private func lines(_ items: [String]) -> String {
        items.joined(separator: "\n")
    }

    /// 多行文本 -> [String]，去空行去首尾空格
    private func parseLines(_ text: String) -> [String] {
        text
            .split(separator: "\n", omittingEmptySubsequences: true)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
    }
}

enum SettingsLoadPolicy {
    static func canSave(hasConfirmedSettings: Bool, isSaving: Bool) -> Bool {
        hasConfirmedSettings && !isSaving
    }
}
