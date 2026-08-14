import SwiftUI

struct SearchView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var question = ""
    @State private var scope = "feedback_only"
    @State private var startDate = ""
    @State private var endDate = ""
    @State private var conversationId = ""
    @State private var response: SearchResponse?
    @State private var responseQuestion = ""
    @State private var history: [SearchHistoryItem] = []
    @State private var savedAnswers: [SavedSearchAnswer] = []
    @State private var indexStatus: SearchIndexStatus?
    @State private var searching = false
    @State private var indexing = false

    private let scopeLabels = [
        "feedback_only": "仅反馈相关",
        "important": "全部重要内容",
        "all": "全部聊天",
    ]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(
                    eyebrow: "摘要中心 · 提问",
                    title: "基于证据提问",
                    description: "检索只使用本地归档和当前过滤条件；答案必须引用原消息，证据不足时不会替教师确认。"
                )
                WCGCard {
                    VStack(alignment: .leading, spacing: 10) {
                        TextEditor(text: $question)
                            .frame(minHeight: 70)
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(.secondary.opacity(0.25)))
                        HStack {
                            Picker("范围", selection: $scope) {
                                ForEach(scopeLabels.keys.sorted(), id: \.self) { key in
                                    Text(scopeLabels[key] ?? key).tag(key)
                                }
                            }
                            .pickerStyle(.menu)
                            TextField("起始日期 YYYY-MM-DD", text: $startDate)
                                .textFieldStyle(.roundedBorder)
                            TextField("结束日期 YYYY-MM-DD", text: $endDate)
                                .textFieldStyle(.roundedBorder)
                            TextField("指定会话 ID（可选）", text: $conversationId)
                                .textFieldStyle(.roundedBorder)
                            Spacer()
                            Button(searching ? "检索中…" : "提问") {
                                Task { await ask() }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(searching || question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }
                    }
                }
                WCGCard {
                        HStack {
                            Button("新对话") {
                                history.removeAll()
                                response = nil
                                question = ""
                            }
                            .buttonStyle(.bordered)
                            VStack(alignment: .leading, spacing: 3) {
                            Text("本地索引").font(.headline)
                            if let indexStatus {
                                Text("\(indexStatus.ftsCount) 条全文 · \(indexStatus.vectorCount) 条向量 · 待处理 \(indexStatus.pending)")
                                    .font(.caption).foregroundStyle(.secondary)
                                if let model = indexStatus.embeddingModel {
                                    Text("模型：\(model) · 维度：\(indexStatus.embeddingDimension.map(String.init) ?? "未知")")
                                        .font(.caption2).foregroundStyle(.tertiary)
                                }
                                if let error = indexStatus.lastError, !error.isEmpty {
                                    Text(error).font(.caption).foregroundStyle(.orange)
                                }
                            } else {
                                Text("尚未读取索引状态").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        Spacer()
                        Button(indexing ? "更新中…" : "继续更新索引") { Task { await updateIndex() } }
                            .buttonStyle(.bordered)
                            .disabled(indexing)
                        Button("重建向量索引") { Task { await updateIndex(rebuild: true) } }
                            .buttonStyle(.bordered)
                            .disabled(indexing)
                    }
                }
                if let response {
                    answerCard(response)
                    evidenceCard(response)
                }
                if !savedAnswers.isEmpty {
                    WCGCard {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("已保存的提问").font(.headline)
                            ForEach(savedAnswers) { saved in
                                HStack(alignment: .top) {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(saved.question).font(.caption.bold())
                                        Text(saved.createdAt).font(.caption2).foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    Button("删除") { Task { await deleteSaved(saved) } }
                                        .buttonStyle(.borderless)
                                }
                            }
                        }
                    }
                }
            }
            .padding(24)
        }
        .task {
            await loadIndexStatus()
            do { savedAnswers = try await appModel.apiClient.fetchSavedSearchAnswers() }
            catch { notify(error.localizedDescription) }
        }
    }

    @ViewBuilder
    private func answerCard(_ result: SearchResponse) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(result.status == "answered" ? "回答" : "检索结果").font(.headline)
                    Spacer()
                    Pill(text: result.status == "answered" ? "已回答" : "证据不足/仅检索", tone: result.status == "answered" ? .green : .amber)
                }
                Text(result.answer ?? "现有证据不足以确认。")
                    .textSelection(.enabled)
                if let semanticError = result.semanticError, !semanticError.isEmpty {
                    Text("本轮语义检索已降级：\(semanticError)")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
                HStack {
                    Spacer()
                    Button("保存本轮") { Task { await save(result) } }
                        .buttonStyle(.bordered)
                }
            }
        }
    }

    @ViewBuilder
    private func evidenceCard(_ result: SearchResponse) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("检索片段（\(result.items.count)）").font(.headline)
                ForEach(Array(result.items.enumerated()), id: \.offset) { index, item in
                    VStack(alignment: .leading, spacing: 3) {
                        HStack {
                            Text("S\(String(format: "%03d", index + 1))")
                                .font(.caption.bold())
                            if item.isContext == true {
                                Text("相邻上下文").font(.caption2).foregroundStyle(.blue)
                            }
                            Text(messageDirectionLabel(item.direction))
                                .font(.caption).foregroundStyle(.secondary)
                            Text(item.sentAt ?? "时间未知")
                                .font(.caption2).foregroundStyle(.secondary)
                            Spacer()
                        }
                        Text(item.content).textSelection(.enabled)
                    }
                    .padding(.vertical, 5)
                    if index < result.items.count - 1 { Divider() }
                }
            }
        }
    }

    private func loadIndexStatus() async {
        do { indexStatus = try await appModel.apiClient.fetchSearchIndexStatus() }
        catch { notify(error.localizedDescription) }
    }

    private func updateIndex(rebuild: Bool = false) async {
        indexing = true
        do {
            let started = try await appModel.apiClient.updateSearchIndex(rebuild: rebuild)
            appModel.trackBackgroundTask(started)
            for _ in 0..<240 where !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(500))
                _ = await appModel.refreshBackgroundTasks()
                if let current = appModel.backgroundTasks.first(where: { $0.id == started.id }) {
                    if current.status != "running" { break }
                }
                await loadIndexStatus()
            }
            await loadIndexStatus()
            notify("已启动本地索引更新")
        } catch { notify(error.localizedDescription) }
        indexing = false
    }

    private func ask() async {
        let submittedQuestion = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !submittedQuestion.isEmpty else { return }
        searching = true
        do {
                let result = try await appModel.apiClient.search(
                question: submittedQuestion,
                    scope: scope,
                    startDate: startDate,
                    endDate: endDate,
                    conversationId: conversationId,
                    history: history
            )
            response = result
            responseQuestion = submittedQuestion
            indexStatus = result.indexStatus
            history.append(SearchHistoryItem(
                question: submittedQuestion,
                answer: result.answer ?? "现有证据不足以确认。"
            ))
            history = Array(history.suffix(4))
        } catch { notify(error.localizedDescription) }
        searching = false
    }

    private func save(_ result: SearchResponse) async {
        do {
            _ = try await appModel.apiClient.saveSearchAnswer(SavedSearchAnswerBody(
                question: responseQuestion,
                retrievalQuery: result.retrievalQuery ?? responseQuestion,
                answer: result.answer ?? "",
                status: result.status,
                filters: result.effectiveFilters,
                citations: result.citations,
                evidence: result.items
            ))
            notify("本轮问答已保存")
            savedAnswers = try await appModel.apiClient.fetchSavedSearchAnswers()
        } catch { notify(error.localizedDescription) }
    }

    private func deleteSaved(_ saved: SavedSearchAnswer) async {
        do {
            _ = try await appModel.apiClient.deleteSavedSearchAnswer(id: saved.id)
            savedAnswers.removeAll { $0.id == saved.id }
        } catch { notify(error.localizedDescription) }
    }
}
