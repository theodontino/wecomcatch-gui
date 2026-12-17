import CryptoKit
import EventKit
import SwiftUI

struct ReminderCommand: Codable {
    var action: String
    var key = ""
    var title = ""
    var due = ""
    var revision = ""
}

struct WorkReminder: Codable, Identifiable {
    let key: String
    let title: String
    let due: String?
    let completed: Bool
    let revision: String
    var id: String { key }
}

struct ReminderResult: Codable {
    var items: [WorkReminder] = []
    var state: String?
    var error: String?
}

private struct NativeRequest: Codable {
    let secret: String
    var ticket: String?
    var result: ReminderResult?
}

private struct NativeJob: Decodable {
    let ticket: String?
    let request: ReminderCommand?
}

enum ReminderFailure: Error { case unavailable, changed }

@MainActor
protocol ReminderStore {
    func list() -> [WorkReminder]
    func create(_ request: ReminderCommand) throws -> WorkReminder
    func change(_ request: ReminderCommand) throws -> WorkReminder
}

@MainActor
struct ReminderExecutor {
    let store: any ReminderStore

    func run(_ command: ReminderCommand) -> ReminderResult {
        let items = store.list()
        if command.action == "list" { return ReminderResult(items: items) }
        guard !command.key.isEmpty else { return ReminderResult(error: "invalid") }
        let current = items.first { $0.key == command.key }
        do {
            if command.action == "create" {
                if let current { return ReminderResult(items: [current], state: "duplicate") }
                return ReminderResult(items: [try store.create(command)], state: "created")
            }
            guard ["complete", "reopen", "reschedule"].contains(command.action),
                  current?.revision == command.revision else { throw ReminderFailure.changed }
            return ReminderResult(items: [try store.change(command)], state: "updated")
        } catch {
            return ReminderResult(error: "conflict")
        }
    }
}

@MainActor
final class ReminderCenter: ObservableObject, ReminderStore {
    static let shared = ReminderCenter()
    private let store = EKEventStore()
    private let defaults = UserDefaults.standard
    private let mappingKey = "workReminders.v1.owned"
    private let enabledKey = "workReminders.v1.agent"
    private let formatter = ISO8601DateFormatter()
    private var worker: Task<Void, Never>?
    @Published var authorized = false
    @Published private(set) var enabled = false
    @Published var status = ""
    @Published var items: [WorkReminder] = []
    private var api: APIClient?
    private var mapping: [String: String] {
        get { defaults.dictionary(forKey: mappingKey) as? [String: String] ?? [:] }
        set { defaults.set(newValue, forKey: mappingKey) }
    }

    var supported: Bool {
        Bundle.main.object(forInfoDictionaryKey: "NSRemindersFullAccessUsageDescription") != nil &&
        Bundle.main.object(forInfoDictionaryKey: "WCGPreviewMode") as? Bool != true &&
        ProcessInfo.processInfo.environment["WECOMCATCH_TEST_ISOLATION"] != "1"
    }

    var calendarName: String {
        authorized ? store.defaultCalendarForNewReminders()?.title ?? "未找到默认列表" : ""
    }

    func install(_ api: APIClient) {
        guard supported, self.api == nil else { return }
        self.api = api
        refresh()
        if authorized && defaults.bool(forKey: enabledKey) { setEnabled(true) }
    }

    func authorize() async {
        guard supported else { return }
        _ = try? await store.requestFullAccessToReminders()
        refresh()
        if !authorized { status = "请在系统设置的「隐私与安全性 → 提醒事项」中允许 WCG 访问。" }
    }

    func refresh() {
        authorized = supported && EKEventStore.authorizationStatus(for: .reminder) == .fullAccess
        if !authorized && enabled { setEnabled(false) }
        items = authorized ? list() : []
    }

    func setEnabled(_ value: Bool) {
        worker?.cancel()
        enabled = value && authorized
        defaults.set(enabled, forKey: enabledKey)
        guard enabled, let api else { return }
        worker = Task {
            let secret = BackendProcessController.reminderSession
            while !Task.isCancelled && enabled {
                do {
                    let job: NativeJob = try await api.post("api/v1/reminders/native",
                        body: NativeRequest(secret: secret))
                    guard !Task.isCancelled, enabled else { return }
                    guard let command = job.request, let ticket = job.ticket else { continue }
                    let result = perform(command)
                    let _: NativeJob = try await api.post("api/v1/reminders/native",
                        body: NativeRequest(secret: secret, ticket: ticket, result: result))
                } catch {
                    if Task.isCancelled { return }
                    status = "Agent 未连接，请检查 WCG 内置服务。"
                    try? await Task.sleep(for: .seconds(4))
                }
            }
        }
    }

    @discardableResult
    func perform(_ command: ReminderCommand) -> ReminderResult {
        refresh()
        guard authorized else { return ReminderResult(error: "unavailable") }
        let result = ReminderExecutor(store: self).run(command)
        items = list()
        if result.error != nil {
            status = "提醒已变化、被删除或不可写，请刷新后核对。"
        } else if result.state == "duplicate" {
            status = "已有相同来源的提醒，保留原内容。"
        } else if result.state != nil {
            status = "提醒事项已更新。"
        }
        return result
    }

    private func model(_ r: EKReminder, key: String) -> WorkReminder {
        let due = r.dueDateComponents?.date.map { formatter.string(from: $0) }
        let version = "\(r.calendarItemIdentifier)|\(r.lastModifiedDate?.timeIntervalSince1970 ?? 0)|\(r.title ?? "")|\(due ?? "")|\(r.isCompleted)"
        return WorkReminder(key: key, title: r.title ?? "", due: due, completed: r.isCompleted,
                            revision: Self.hash(version))
    }

    nonisolated static func hash(_ value: String) -> String {
        SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    func list() -> [WorkReminder] {
        mapping.compactMap { key, id in
            guard let r = store.calendarItem(withIdentifier: id) as? EKReminder else { return nil }
            return model(r, key: key)
        }.sorted { ($0.due ?? "~", $0.key) < ($1.due ?? "~", $1.key) }
    }

    private func schedule(_ r: EKReminder, due: String) throws {
        guard let date = formatter.date(from: due) else { throw ReminderFailure.changed }
        let calendar = Calendar.current
        r.dueDateComponents = calendar.dateComponents([.calendar, .timeZone, .year, .month, .day, .hour, .minute], from: date)
        r.addAlarm(EKAlarm(absoluteDate: date))
    }

    func create(_ request: ReminderCommand) throws -> WorkReminder {
        guard mapping[request.key] == nil, let calendar = store.defaultCalendarForNewReminders(),
              calendar.allowsContentModifications, !request.title.isEmpty else { throw ReminderFailure.changed }
        let r = EKReminder(eventStore: store)
        r.title = request.title
        r.calendar = calendar
        if !request.due.isEmpty { try schedule(r, due: request.due) }
        try store.save(r, commit: true)
        mapping[request.key] = r.calendarItemIdentifier
        return model(r, key: request.key)
    }

    func change(_ request: ReminderCommand) throws -> WorkReminder {
        guard let id = mapping[request.key], let r = store.calendarItem(withIdentifier: id) as? EKReminder,
              model(r, key: request.key).revision == request.revision, !r.hasRecurrenceRules,
              r.calendar.allowsContentModifications else { throw ReminderFailure.changed }
        if request.action == "reschedule" {
            let alarms = r.alarms ?? []
            guard alarms.count <= 1, alarms.allSatisfy({ $0.absoluteDate != nil }),
                  formatter.date(from: request.due) != nil else { throw ReminderFailure.changed }
            for alarm in alarms { r.removeAlarm(alarm) }
            try schedule(r, due: request.due)
        } else {
            r.isCompleted = request.action == "complete"
        }
        try store.save(r, commit: true)
        return model(r, key: request.key)
    }
}
