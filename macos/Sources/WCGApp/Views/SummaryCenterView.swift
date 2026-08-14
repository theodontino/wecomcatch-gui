import SwiftUI

struct SummaryCenterView: View {
    @Environment(AppModel.self) private var appModel
    var initialSection: String = "summary"
    var notify: (String) -> Void
    @State private var section: String

    init(initialSection: String = "summary", notify: @escaping (String) -> Void) {
        self.initialSection = initialSection
        self.notify = notify
        _section = State(initialValue: initialSection)
    }

    var body: some View {
        VStack(spacing: 0) {
            Picker("摘要中心", selection: $section) {
                Text("摘要").tag("summary")
                Text("提问").tag("search")
                Text("报告").tag("reports")
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 420)
            .padding(.top, 12)
            .padding(.horizontal, 24)
            switch section {
            case "search": SearchView(notify: notify)
            case "reports": ReportsView()
            default: SummariesView(notify: notify)
            }
        }
    }
}
