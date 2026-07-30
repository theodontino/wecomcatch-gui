// APIClient.swift - HTTP 客户端，对接 FastAPI 后端
// 第一版：只实现概览页所需的路由，P1 扩展到 54 个路由

import Foundation

struct APIClient {
    let baseURL: URL
    private let session: URLSession

    init(baseURL: URL) {
        self.baseURL = baseURL
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 5
        config.timeoutIntervalForResource = 10
        self.session = URLSession(configuration: config)
    }

    // MARK: - 概览

    func fetchOverview() async throws -> OverviewData {
        let url = baseURL.appendingPathComponent("api/v1/overview")
        let (data, response) = try await session.data(from: url)
        try Self.validate(response)
        return try JSONDecoder().decode(OverviewData.self, from: data)
    }

    // MARK: - 任务触发（P1 扩展）

    func triggerTask(command: String) async throws {
        let url = baseURL.appendingPathComponent("api/v1/tasks/\(command)")
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = "{}".data(using: .utf8)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let (_, response) = try await session.data(for: request)
        try Self.validate(response)
    }

    // MARK: - 辅助

    private static func validate(_ response: URLResponse) throws {
        guard let http = response as? HTTPURLResponse else {
            throw APIError.invalidResponse
        }
        guard (200..<300).contains(http.statusCode) else {
            throw APIError.httpError(http.statusCode)
        }
    }
}

enum APIError: LocalizedError {
    case invalidResponse
    case httpError(Int)

    var errorDescription: String? {
        switch self {
        case .invalidResponse: "无效响应"
        case .httpError(let code): "HTTP \(code)"
        }
    }
}
