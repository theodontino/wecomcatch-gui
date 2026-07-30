// Models.swift - API 响应数据模型
// 第一版：只含概览页所需结构，P1 扩展到全部 54 个路由

import Foundation

/// /api/v1/overview 响应
struct OverviewData: Codable {
    let conversations: Int
    let messages: Int
    let messagePackages: Int
    let pendingTriage: Int
    let pendingHandoff: Int
    let openExceptions: Int
    let lastSyncAt: String?

    enum CodingKeys: String, CodingKey {
        case conversations
        case messages
        case messagePackages = "message_packages"
        case pendingTriage = "pending_triage"
        case pendingHandoff = "pending_handoff"
        case openExceptions = "open_exceptions"
        case lastSyncAt = "last_sync_at"
    }
}
