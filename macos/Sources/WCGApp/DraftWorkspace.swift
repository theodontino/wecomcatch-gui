import Foundation
import Observation

enum DraftSafetyViolation: LocalizedError {
    case unknownSendState

    var errorDescription: String? {
        "草稿接口返回了未知发送状态，已停止后续操作"
    }
}

private struct DraftFillAttempt {
    let ok: Bool
    let systemFailure: Bool
    let needsManualSelection: Bool
    let retryable: Bool
    let errorCode: String?
    let message: String
}

/// 应用存活期间保留导入包和处理进度；正文只在内存中，不写入偏好或磁盘缓存。
@Observable
@MainActor
final class DraftWorkspace {
    var package: StudentTrackDraftPackage?
    var packageData: Data?
    var preview: DraftPackagePreview?
    var busyItemID: String?
    var batchBusy = false
    var importing = false
    var stopRequested = false
    var progressText: String?

    @ObservationIgnored var notify: (String) -> Void = { _ in }
    private let apiClient: APIClient

    init(apiClient: APIClient) {
        self.apiClient = apiClient
    }

    var isBusy: Bool { importing || batchBusy || busyItemID != nil }
    var readyItems: [DraftPackagePreviewItem] {
        preview?.items.filter { $0.status == "ready" } ?? []
    }

    func text(for itemID: String) -> String? {
        package?.items.first { $0.itemId == itemID }?.text
    }

    func requestStop() {
        guard batchBusy else { return }
        stopRequested = true
        progressText = "正在停止；完成当前一条后保留剩余草稿。"
    }

    func importPackage(_ result: Result<[URL], Error>) async {
        guard !isBusy else { return }
        importing = true
        defer { importing = false }
        do {
            let urls = try result.get()
            guard let url = urls.first else { return }
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let values = try url.resourceValues(forKeys: [.fileSizeKey])
            guard (values.fileSize ?? 0) <= 1_048_576 else {
                throw CocoaError(.fileReadTooLarge)
            }
            let data = try Data(contentsOf: url, options: [.mappedIfSafe])
            let decoded = try JSONDecoder().decode(StudentTrackDraftPackage.self, from: data)
            let validated = try await apiClient.previewDraftPackage(rawJSON: data)
            guard validated.messageSent == false else {
                throw DraftSafetyViolation.unknownSendState
            }
            await MainActor.run {
                package = decoded
                packageData = data
                preview = validated
                progressText = "已导入 \(validated.items.count) 条；切换页面后可以继续处理。"
                notify("草稿包校验通过；没有发送任何消息")
            }
        } catch {
            await MainActor.run {
                // 取消或导入失败时保留正在处理的包与结果。
                guard (error as? CocoaError)?.code != .userCancelled else { return }
                notify(error.localizedDescription)
            }
        }
    }

    /// 映射先独立保存，再用服务端重新预览当前内存包，最后进入既有 no-send 填入流程。
    func saveMappingAndRetry(
        itemID: String,
        conversationID: String,
        enabled: Bool
    ) async -> ConversationMappingActionResult {
        guard !isBusy else {
            return ConversationMappingActionResult(filled: false, message: "请等待当前草稿操作完成")
        }
        guard let originalItem = currentItem(itemID), let packageData else {
            return ConversationMappingActionResult(
                filled: false,
                message: "当前草稿包已失效，请重新导入"
            )
        }
        busyItemID = itemID

        do {
            _ = try await apiClient.saveDirectoryMapping(
                studentId: originalItem.studentId,
                conversationId: conversationID
            )
            await MainActor.run {
                guard var target = currentItem(itemID) else { return }
                target.conversationId = conversationID
                target.status = "ready"
                target.error = nil
                target.errorCode = nil
                target.retryable = true
                target.mappingSaved = true
                update(target)
            }

            var refreshWarning: String?
            do {
                let refreshed = try await apiClient.previewDraftPackage(rawJSON: packageData)
                guard refreshed.messageSent == false else {
                    throw DraftSafetyViolation.unknownSendState
                }
                await MainActor.run {
                    mergeRefreshedPreview(
                        refreshed,
                        targetItemID: itemID,
                        conversationID: conversationID
                    )
                }
            } catch let error as DraftSafetyViolation {
                throw error
            } catch {
                // 映射已经落库；保留当前窗口的目标行，仍可走后端的受控填入校验。
                refreshWarning = "草稿列表刷新失败，但映射已保存"
            }

            if !enabled {
                let message = refreshWarning.map {
                    "映射已保存；草稿填入尚未授权；\($0)"
                } ?? "映射已保存；草稿填入尚未授权"
                await MainActor.run {
                    if var target = currentItem(itemID) {
                        target.mappingSaved = nil
                        update(target)
                    }
                    busyItemID = nil
                    notify(message)
                }
                return ConversationMappingActionResult(filled: false, message: message)
            }

            guard let refreshedItem = currentItem(itemID) else {
                throw CocoaError(.coderInvalidValue)
            }
            let fillResult = await performFillWithOneAutomaticRetry(
                refreshedItem,
                forceRelocate: true
            )
            let message = fillResult.ok
                ? "映射已保存，草稿已填入；没有发送"
                : "映射已保存；\(fillResult.message)"
            let displayedMessage = refreshWarning.map { "\(message)；\($0)" } ?? message
            await MainActor.run {
                busyItemID = nil
                notify(displayedMessage)
            }
            return ConversationMappingActionResult(
                filled: fillResult.ok,
                message: displayedMessage
            )
        } catch {
            let message = error.localizedDescription
            await MainActor.run {
                busyItemID = nil
                notify(message)
            }
            return ConversationMappingActionResult(
                filled: false,
                message: message
            )
        }
    }

    func retryMappedItem(
        itemID: String,
        useCurrentSelection: Bool
    ) async -> ConversationMappingActionResult {
        guard !isBusy else {
            return ConversationMappingActionResult(filled: false, message: "请等待当前草稿操作完成")
        }
        guard let item = currentItem(itemID), item.conversationId != nil else {
            return ConversationMappingActionResult(
                filled: false,
                message: "请先选择并保存会话映射"
            )
        }
        busyItemID = itemID
        let result = await performFillWithOneAutomaticRetry(
            item,
            useCurrentSelection: useCurrentSelection,
            forceRelocate: !useCurrentSelection
        )
        let message = result.ok
            ? "草稿已填入；没有发送"
            : "映射已保留；\(result.message)"
        await MainActor.run {
            busyItemID = nil
            notify(message)
        }
        return ConversationMappingActionResult(
            filled: result.ok,
            message: message
        )
    }

    private func mergeRefreshedPreview(
        _ refreshed: DraftPackagePreview,
        targetItemID: String,
        conversationID: String
    ) {
        let previous = Dictionary(uniqueKeysWithValues: (preview?.items ?? []).map { ($0.itemId, $0) })
        var merged = refreshed
        merged.items = refreshed.items.map { fresh in
            if let old = previous[fresh.itemId], old.status == "filled" {
                return old
            }
            guard fresh.itemId == targetItemID else { return fresh }
            var target = fresh
            target.conversationId = conversationID
            target.mappingSaved = true
            return target
        }
        preview = merged
    }

    func fillSingle(
        _ item: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none"
    ) async {
        guard !isBusy else { return }
        busyItemID = item.itemId
        let result = await performFillWithOneAutomaticRetry(
            item,
            useCurrentSelection: useCurrentSelection,
            mappingDecision: mappingDecision,
            forceRelocate: !useCurrentSelection
        )
        await MainActor.run {
            busyItemID = nil
            notify(result.ok
                ? "\(item.displayName)的草稿已填入；没有发送\(result.message.isEmpty ? "" : "；\(result.message)")"
                : result.message)
        }
    }

    /// 批量操作严格串行；已知瞬态错误最多重试一次，最终系统错误停批，单条错误转人工。
    func fillReadyItems() async {
        let targets = readyItems
        guard !isBusy, !targets.isEmpty else { return }
        batchBusy = true
        stopRequested = false
        var filled = 0
        var failed = 0
        var manual = 0
        var stopped = false

        for (index, item) in targets.enumerated() {
            guard !stopRequested else { break }
            busyItemID = item.itemId
            progressText = "正在处理 \(index + 1) / \(targets.count)：\(item.displayName)"
            let result = await performFillWithOneAutomaticRetry(item)
            if result.ok { filled += 1 }
            else if result.needsManualSelection { manual += 1 }
            else { failed += 1 }
            if result.systemFailure {
                stopped = true
                break
            }
        }

        await MainActor.run {
            let userStopped = stopRequested
            busyItemID = nil
            batchBusy = false
            stopRequested = false
            progressText = "\(userStopped ? "已停止 · " : "")已填入 \(filled) · 失败 \(failed) · 转人工 \(manual) · 待填入 \(readyItems.count)"
            notify(userStopped
                ? "已停止，剩余草稿和处理结果已保留；没有发送"
                : stopped
                ? "批量因系统异常停止：已填入 \(filled)，失败 \(failed)，转人工 \(manual)；没有发送"
                : "批量完成：已填入 \(filled)，失败 \(failed)，转人工 \(manual)；没有发送")
        }
    }

    /// 自动定位失败时只再做一次完整定位；人工当前会话校验必须等待教师重新选择后再点重试。
    private func performFillWithOneAutomaticRetry(
        _ item: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none",
        forceRelocate: Bool = false
    ) async -> DraftFillAttempt {
        await OneAutomaticRetry.run(
            firstAttempt: {
                await performFill(
                    item,
                    useCurrentSelection: useCurrentSelection,
                    mappingDecision: mappingDecision,
                    forceRelocate: forceRelocate
                )
            },
            shouldRetry: { result in
                !self.stopRequested && DraftRetryPolicy.shouldRunAutomaticRetry(
                    for: result.errorCode,
                    retryable: result.retryable,
                    useCurrentSelection: useCurrentSelection
                )
            },
            retryAttempt: {
                await performFill(
                    item,
                    useCurrentSelection: false,
                    mappingDecision: mappingDecision,
                    forceRelocate: true
                )
            }
        )
    }

    private func performFill(
        _ original: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none",
        forceRelocate: Bool = false
    ) async -> DraftFillAttempt {
        var item = currentItem(original.itemId) ?? original
        if forceRelocate && !useCurrentSelection {
            // 自动重试必须丢弃旧行号；企微侧栏可能在上一次失败后已经重排。
            item.liveRowIndex = nil
            item.liveExpectedSubtitle = ""
        }
        do {
            if !useCurrentSelection && item.liveRowIndex == nil {
                item = try await locate(item)
                update(item)
                if item.status != "ready" {
                    return DraftFillAttempt(
                        ok: false,
                        systemFailure: false,
                        needsManualSelection: true,
                        retryable: item.retryable == true,
                        errorCode: item.errorCode,
                        message: item.error ?? "请先在企微手动确认目标会话"
                    )
                }
            }
            guard let conversationId = item.conversationId,
                  let text = package?.items.first(where: { $0.itemId == item.itemId })?.text
            else {
                return DraftFillAttempt(
                    ok: false,
                    systemFailure: false,
                    needsManualSelection: true,
                    retryable: false,
                    errorCode: nil,
                    message: "请先选择企微会话"
                )
            }

            let response = try await apiClient.fillDraft(
                conversationId: conversationId,
                text: text,
                useCurrentSelection: useCurrentSelection,
                liveRowIndex: item.liveRowIndex,
                liveExpectedSubtitle: item.liveExpectedSubtitle ?? "",
                studentId: item.studentId,
                mappingDecision: mappingDecision
            )
            guard response.messageSent == false else {
                throw DraftSafetyViolation.unknownSendState
            }
            item.status = "filled"
            item.error = response.mappingWarning
            item.errorCode = nil
            item.mappingSaved = response.mappingSaved ?? item.mappingSaved
            item.retryable = false
            update(item)
            return DraftFillAttempt(
                ok: true,
                systemFailure: false,
                needsManualSelection: false,
                retryable: false,
                errorCode: nil,
                message: response.mappingSaved == true ? "会话映射已记住" : (response.mappingWarning ?? "")
            )
        } catch let error as APIError {
            let needsSelection = DraftRetryPolicy.allowsManualSelection(for: error.code)
            item.status = needsSelection ? "needs_current_selection" : "failed"
            item.error = error.localizedDescription
            item.errorCode = error.code
            item.retryable = error.retryable && error.code != "existing_draft_present"
            item.mappingDecision = mappingDecision
            item.useCurrentSelection = useCurrentSelection
            if !useCurrentSelection {
                // 失败后的下一次操作必须重新读取会话列表，不能复用旧行号。
                item.liveRowIndex = nil
                item.liveExpectedSubtitle = ""
            }
            update(item)
            return DraftFillAttempt(
                ok: false,
                systemFailure: error.scope != "item",
                needsManualSelection: needsSelection,
                retryable: item.retryable == true,
                errorCode: error.code,
                message: error.localizedDescription
            )
        } catch {
            item.status = "failed"
            item.error = error.localizedDescription
            item.errorCode = "internal_error"
            item.retryable = false
            update(item)
            return DraftFillAttempt(
                ok: false,
                systemFailure: true,
                needsManualSelection: false,
                retryable: false,
                errorCode: "internal_error",
                message: error.localizedDescription
            )
        }
    }

    private func locate(_ original: DraftPackagePreviewItem) async throws -> DraftPackagePreviewItem {
        var item = original
        guard let conversationId = item.conversationId else {
            item.status = "mapping_missing"
            item.error = "请先选择企微会话"
            return item
        }

        var match = try await apiClient.matchLiveDraftConversations(
            conversationIds: [conversationId], scope: "recent"
        ).matches.first
        if match?.status == "not_found" {
            match = try await apiClient.matchLiveDraftConversations(
                conversationIds: [conversationId], scope: "extended"
            ).matches.first
        }
        if match?.status == "not_found" {
            match = try await apiClient.matchLiveDraftConversations(
                conversationIds: [conversationId], scope: "expanded"
            ).matches.first
        }

        if match?.status == "ready" {
            item.status = "ready"
            item.liveRowIndex = match?.rowIndex
            item.liveExpectedSubtitle = match?.expectedSubtitle ?? ""
            item.error = nil
            item.errorCode = nil
            item.retryable = true
        } else {
            item.status = "needs_current_selection"
            item.liveRowIndex = nil
            item.liveExpectedSubtitle = ""
            if match?.status == "ambiguous" {
                item.error = "会话匹配存在歧义，请人工确认"
                item.errorCode = "conversation_identity_ambiguous"
                item.retryable = false
            } else {
                item.error = "企微前 250 个会话均未找到，请人工确认"
                item.errorCode = "conversation_not_available"
                item.retryable = true
            }
        }
        return item
    }

    private func currentItem(_ itemID: String) -> DraftPackagePreviewItem? {
        preview?.items.first { $0.itemId == itemID }
    }

    private func update(_ item: DraftPackagePreviewItem) {
        guard var value = preview,
              let index = value.items.firstIndex(where: { $0.itemId == item.itemId })
        else { return }
        value.items[index] = item
        preview = value
    }

}
