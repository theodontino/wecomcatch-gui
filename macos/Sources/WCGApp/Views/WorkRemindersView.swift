import EventKit
import SwiftUI

struct WorkRemindersView: View {
    @ObservedObject private var center = ReminderCenter.shared
    @State private var creating = false
    @State private var changing: WorkReminder?
    @State private var due = Date()
    @State private var title = ""
    @State private var key = UUID().uuidString
    @State private var includeTime = true
    let source: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("Apple 提醒事项", systemImage: "checklist").font(.title2.bold())
                Spacer()
                Button("刷新") { center.refresh() }
            }
            if !center.supported {
                Text("请使用带有提醒权限说明的 WCG 正式数据模式应用。")
            } else if !center.authorized {
                Text("授权后可把工作加入系统默认提醒列表。WCG 仅管理此应用在本机创建的提醒。")
                Button("允许访问提醒事项") { Task { await center.authorize() } }
            } else {
                Text("新建到「\(center.calendarName)」。列表可能跨设备同步，仅填写必要内容。")
                if source == nil {
                    Toggle("允许本机 Agent 查看、新建、改期和完成 WCG 提醒",
                           isOn: Binding(get: { center.enabled }, set: center.setEnabled))
                    Button("新建提醒") { creating = true }
                }
                if creating || source != nil || changing != nil {
                    VStack(alignment: .leading) {
                        if let changing {
                            Text(changing.title)
                        } else {
                            TextField("填写简短标题，不自动复制聊天正文", text: $title)
                            Toggle("指定提醒时间", isOn: $includeTime)
                        }
                        if includeTime || changing != nil {
                            DatePicker("提醒我", selection: $due)
                        }
                        HStack {
                            Button(changing == nil ? "添加到提醒事项" : "保存改期") { save() }
                                .buttonStyle(.borderedProminent)
                                .disabled(changing == nil && (title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || title.count > 180))
                            if source == nil {
                                Button("取消") { changing = nil; creating = false }
                            }
                        }
                    }
                }
                if source == nil {
                    List(center.items) { item in
                        HStack {
                            Button(item.completed ? "重新打开" : "完成") {
                                center.perform(ReminderCommand(action: item.completed ? "reopen" : "complete",
                                                               key: item.key, revision: item.revision))
                            }.buttonStyle(.bordered)
                            Text(item.title).strikethrough(item.completed)
                            Spacer()
                            if let raw = item.due, let date = ISO8601DateFormatter().date(from: raw) {
                                Text(date.formatted()).foregroundStyle(.secondary)
                            }
                            Button("改期") {
                                changing = item
                                due = ISO8601DateFormatter().date(from: item.due ?? "") ?? Date()
                            }
                        }
                    }
                }
            }
            Text(center.status).font(.callout).foregroundStyle(.secondary)
            Spacer(minLength: 0)
        }
        .padding(24)
        .onAppear { center.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: .EKEventStoreChanged)) { _ in center.refresh() }
    }

    private func save() {
        let result = center.perform(ReminderCommand(
            action: changing == nil ? "create" : "reschedule",
            key: changing?.key ?? source.map(ReminderCenter.hash) ?? key,
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            due: includeTime || changing != nil ? ISO8601DateFormatter().string(from: due) : "",
            revision: changing?.revision ?? ""))
        if result.error == nil {
            changing = nil
            creating = false
            title = ""
            key = UUID().uuidString
        }
    }
}
