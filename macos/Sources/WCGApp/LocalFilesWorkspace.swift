// LocalFilesWorkspace.swift - 本机企微收发文件索引模型与状态管理

import Foundation
import Observation

struct LocalFileRecord: Codable, Identifiable, Equatable, Hashable {
    let id: String
    let title: String
    let stem: String
    let extensionName: String
    let category: String
    let path: String
    let relativePath: String
    let sizeBytes: Int
    let modifiedAt: String

    enum CodingKeys: String, CodingKey {
        case id, title, stem, category, path, relativePath, sizeBytes, modifiedAt
        case extensionName = "extension"
    }
}

struct LocalFileChatContextMessage: Codable, Identifiable, Equatable {
    let id: String
    let sentAt: String?
    let timeContext: String?
    let sender: String?
    let direction: String?
    let content: String?

    enum CodingKeys: String, CodingKey {
        case id, sender, direction, content
        case sentAt = "sent_at"
        case timeContext = "time_context"
    }
}

struct LocalFileChatMatch: Codable, Identifiable, Equatable {
    var decision: String? = nil
    var matchConfidence: String? = nil
    let conversationId: String
    let conversationTitle: String?
    let conversationSubtitle: String?
    let messageId: String
    let sequencePosition: Int?
    let sentAt: String?
    let timeContext: String?
    let sender: String?
    let direction: String?
    let content: String?
    let timeDeltaSeconds: Int?
    let contextBefore: [LocalFileChatContextMessage]?
    let contextAfter: [LocalFileChatContextMessage]?

    var id: String { "\(conversationId):\(messageId)" }
}

struct LocalFileEntry: Codable, Identifiable, Equatable {
    let file: LocalFileRecord
    let matchStatus: String
    let chatMatches: [LocalFileChatMatch]

    var id: String { file.id }
}

struct LocalFilePage: Codable, Equatable {
    let items: [LocalFileEntry]
    let total: Int
    let offset: Int
    let hasMore: Bool
    let accessible: Bool
    let accessReason: String?
    let archiveAvailable: Bool
}

struct LocalFileDetail: Codable, Equatable {
    let file: LocalFileRecord
    let matchStatus: String
    let chatMatches: [LocalFileChatMatch]
    let archiveAvailable: Bool
}

enum LocalFileCategory: String, CaseIterable, Identifiable {
    case all = ""
    case document = "document"
    case spreadsheet = "spreadsheet"
    case presentation = "presentation"
    case image = "image"
    case archive = "archive"
    case video = "video"
    case audio = "audio"
    case other = "other"

    var id: String { rawValue }

    var label: String {
        switch self {
        case .all: "全部"
        case .document: "文档"
        case .spreadsheet: "表格"
        case .presentation: "演示"
        case .image: "图片"
        case .archive: "压缩包"
        case .video: "视频"
        case .audio: "音频"
        case .other: "其他"
        }
    }
}

protocol LocalFilesAPIClient {
    func fetchLocalFiles(
        query: String,
        category: String,
        limit: Int,
        offset: Int
    ) async throws -> LocalFilePage

    func fetchLocalFileDetail(fileID: String) async throws -> LocalFileDetail
}

@Observable
@MainActor
final class LocalFilesWorkspace {
    private let api: any LocalFilesAPIClient

    var query: String = ""
    var category: LocalFileCategory = .all
    var items: [LocalFileEntry] = []
    var totalFiles: Int = 0
    var accessible: Bool = true
    var accessReason: String?
    var hasLoaded: Bool = false
    var isLoading: Bool = false
    var errorMessage: String?

    var selectedID: String?
    var selectedDetail: LocalFileDetail?
    var isLoadingDetail: Bool = false
    var detailError: String?

    @ObservationIgnored private var listTask: Task<Void, Never>?
    @ObservationIgnored private var detailTask: Task<Void, Never>?

    init(api: any LocalFilesAPIClient) {
        self.api = api
    }

    var selectedEntry: LocalFileEntry? {
        guard let selectedID else { return nil }
        return items.first { $0.id == selectedID }
    }

    func ensureLoaded() {
        guard !hasLoaded && !isLoading else { return }
        refresh()
    }

    func refresh(limit: Int = 100) {
        listTask?.cancel()
        isLoading = true
        errorMessage = nil
        let currentQuery = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let currentCategory = category.rawValue
        listTask = Task { [weak self] in
            guard let self else { return }
            do {
                let page = try await api.fetchLocalFiles(
                    query: currentQuery,
                    category: currentCategory,
                    limit: limit,
                    offset: 0
                )
                guard !Task.isCancelled else { return }
                items = page.items
                totalFiles = page.total
                accessible = page.accessible
                accessReason = page.accessReason
                hasLoaded = true
                isLoading = false
                if let selectedID, !items.contains(where: { $0.id == selectedID }) {
                    self.selectedID = nil
                    self.selectedDetail = nil
                }
            } catch {
                guard !Task.isCancelled else { return }
                isLoading = false
                errorMessage = error.localizedDescription
            }
        }
    }

    func selectFile(_ entry: LocalFileEntry?) {
        detailTask?.cancel()
        guard let entry else {
            selectedID = nil
            selectedDetail = nil
            detailError = nil
            isLoadingDetail = false
            return
        }
        selectedID = entry.id
        selectedDetail = nil
        detailError = nil
        isLoadingDetail = true
        detailTask = Task { [weak self] in
            guard let self else { return }
            do {
                let detail = try await api.fetchLocalFileDetail(fileID: entry.id)
                guard !Task.isCancelled, self.selectedID == entry.id else { return }
                selectedDetail = detail
                isLoadingDetail = false
            } catch {
                guard !Task.isCancelled, self.selectedID == entry.id else { return }
                isLoadingDetail = false
                detailError = error.localizedDescription
            }
        }
    }
}
