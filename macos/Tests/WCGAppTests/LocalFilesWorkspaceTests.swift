import XCTest
@testable import WCGApp

@MainActor
final class LocalFilesWorkspaceTests: XCTestCase {
    func testRefreshLoadsFilesAndSelectLoadsDetail() async throws {
        let api = FakeLocalFilesAPI()
        let workspace = LocalFilesWorkspace(api: api)

        workspace.refresh()
        try await waitUntil { workspace.hasLoaded && !workspace.isLoading }

        XCTAssertTrue(workspace.accessible)
        XCTAssertEqual(workspace.totalFiles, 1)
        XCTAssertEqual(workspace.items.first?.file.title, "synthetic-report.pdf")

        let entry = try XCTUnwrap(workspace.items.first)
        workspace.selectFile(entry)
        try await waitUntil { workspace.selectedDetail != nil && !workspace.isLoadingDetail }

        XCTAssertEqual(workspace.selectedDetail?.matchStatus, "matched")
        XCTAssertEqual(workspace.selectedDetail?.chatMatches.first?.conversationId, "conv-synth-1")
        XCTAssertEqual(workspace.selectedDetail?.chatMatches.first?.messageId, "msg-synth-10")
    }

    func testPermissionDeniedStateIsReflected() async throws {
        let api = FakeLocalFilesAPI()
        api.accessible = false
        api.accessReason = "permission_denied"
        let workspace = LocalFilesWorkspace(api: api)

        workspace.ensureLoaded()
        try await waitUntil { workspace.hasLoaded && !workspace.isLoading }

        XCTAssertFalse(workspace.accessible)
        XCTAssertEqual(workspace.accessReason, "permission_denied")
        XCTAssertTrue(workspace.items.isEmpty)
    }

    private func waitUntil(
        timeoutNanoseconds: UInt64 = 1_500_000_000,
        condition: @MainActor () -> Bool
    ) async throws {
        let deadline = DispatchTime.now().uptimeNanoseconds + timeoutNanoseconds
        while !condition() {
            if DispatchTime.now().uptimeNanoseconds >= deadline {
                XCTFail("Timed out waiting for LocalFilesWorkspace state")
                return
            }
            try await Task.sleep(nanoseconds: 15_000_000)
        }
    }
}

private final class FakeLocalFilesAPI: LocalFilesAPIClient {
    var accessible = true
    var accessReason: String? = nil

    private var sampleRecord: LocalFileRecord {
        LocalFileRecord(
            id: "file:synthetic001",
            title: "synthetic-report.pdf",
            stem: "synthetic-report",
            extensionName: ".pdf",
            category: "document",
            path: "/tmp/synthetic-report.pdf",
            relativePath: "profile/Caches/Files/synthetic-report.pdf",
            sizeBytes: 2048,
            modifiedAt: "2026-11-27T10:00:00+08:00"
        )
    }

    private var sampleMatch: LocalFileChatMatch {
        LocalFileChatMatch(
            conversationId: "conv-synth-1",
            conversationTitle: "测试群组",
            conversationSubtitle: nil,
            messageId: "msg-synth-10",
            sequencePosition: 10,
            sentAt: "2026-11-27T10:00:00+08:00",
            timeContext: "10:00",
            sender: "测试发送人",
            direction: "incoming",
            content: "[文件] synthetic-report.pdf",
            timeDeltaSeconds: 0,
            contextBefore: nil,
            contextAfter: nil
        )
    }

    func fetchLocalFiles(
        query: String,
        category: String,
        limit: Int,
        offset: Int
    ) async throws -> LocalFilePage {
        if !accessible {
            return LocalFilePage(
                items: [],
                total: 0,
                offset: 0,
                hasMore: false,
                accessible: false,
                accessReason: accessReason,
                archiveAvailable: true
            )
        }
        let entry = LocalFileEntry(
            file: sampleRecord,
            matchStatus: "matched",
            chatMatches: [sampleMatch]
        )
        return LocalFilePage(
            items: [entry],
            total: 1,
            offset: 0,
            hasMore: false,
            accessible: true,
            accessReason: nil,
            archiveAvailable: true
        )
    }

    func fetchLocalFileDetail(fileID: String) async throws -> LocalFileDetail {
        LocalFileDetail(
            file: sampleRecord,
            matchStatus: "matched",
            chatMatches: [sampleMatch],
            archiveAvailable: true
        )
    }
}
