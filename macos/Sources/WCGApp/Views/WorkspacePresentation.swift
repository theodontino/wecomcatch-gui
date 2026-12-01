import Foundation
import SwiftUI

extension Page {
    /// 0.8 的主导航只保留教师日常需要的五个入口。
    static let visibleSidebarPages: [Page] = [
        .overview,
        .pipeline,
        .conversations,
        .handoff,
        .settings,
    ]

    static let experimentalPages: [Page] = [
        .summaries,
        .search,
        .reports,
    ]

    var isExperimental: Bool {
        Self.experimentalPages.contains(self)
    }

    var sidebarRoot: Page {
        switch self {
        case .overview, .sync:
            return .overview
        case .pipeline, .packages, .exceptions:
            return .pipeline
        case .conversations:
            return .conversations
        case .handoff:
            return .handoff
        case .summaries, .search, .reports, .settings, .about:
            return .settings
        }
    }

    var sidebarTitle: String {
        switch self {
        case .overview: return "驾驶舱"
        case .pipeline: return "处理流水线"
        case .conversations: return "聊天与文件"
        case .handoff: return "中转包"
        case .settings: return "设置"
        default: return label
        }
    }

    var sidebarSystemImage: String {
        switch self {
        case .overview: return "gauge.with.dots.needle.33percent"
        case .pipeline: return "flowchart.fill"
        case .conversations: return "bubble.left.and.text.bubble.right"
        case .handoff: return "shippingbox"
        case .settings: return "gearshape"
        default: return systemImage
        }
    }
}

enum ExperimentalToolsPreference {
    static let key = "wcc-experimental-tools-enabled"

    static func isEnabled(defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: key)
    }
}

enum CoreLoadDisposition: Equatable {
    case loading
    case failure(String)
    case empty
    case content

    static func resolve(isLoading: Bool, hasContent: Bool, errorMessage: String?) -> Self {
        if isLoading && !hasContent { return .loading }
        if let errorMessage, !errorMessage.isEmpty, !hasContent {
            return .failure(errorMessage)
        }
        return hasContent ? .content : .empty
    }
}

enum PipelineTaskRecovery {
    static func latest(command: String, in tasks: [TaskInfo]) -> TaskInfo? {
        active(command: command, in: tasks) ?? tasks.first { $0.command == command }
    }

    static func active(command: String, in tasks: [TaskInfo]) -> TaskInfo? {
        tasks.first { $0.command == command && $0.isActive }
    }
}

struct CoreLoadFailureCard: View {
    let title: String
    let message: String
    let retry: () -> Void

    var body: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 10) {
                Label(title, systemImage: "exclamationmark.triangle.fill")
                    .font(.headline)
                    .foregroundStyle(.orange)
                Text(message)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Button("重试", action: retry)
                    .buttonStyle(.borderedProminent)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

struct RouteContextBar: View {
    let page: Page
    let onBack: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Button(action: onBack) {
                Label(page.sidebarRoot.sidebarTitle, systemImage: "chevron.left")
            }
            .buttonStyle(.plain)

            Image(systemName: "chevron.right")
                .font(.caption2)
                .foregroundStyle(.tertiary)
            Text(page.label)
                .font(.callout.weight(.semibold))
            Spacer()
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 9)
        .background(.bar)
        .overlay(alignment: .bottom) { Divider() }
    }
}

struct ProcessingNavigationBar: View {
    @Environment(AppModel.self) private var appModel

    private let destinations: [(Page, String)] = [
        (.pipeline, "处理队列"),
        (.exceptions, "人工例外"),
        (.packages, "候选包诊断"),
    ]

    var body: some View {
        HStack(spacing: 6) {
            ForEach(destinations, id: \.0) { page, title in
                Button {
                    appModel.currentPage = page
                } label: {
                    Text(title)
                        .font(.callout.weight(appModel.currentPage == page ? .semibold : .regular))
                        .padding(.horizontal, 11)
                        .padding(.vertical, 6)
                        .background(
                            appModel.currentPage == page ? Color.accentColor.opacity(0.14) : Color.clear,
                            in: Capsule()
                        )
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(appModel.currentPage == page ? .isSelected : [])
            }
            Spacer()
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 8)
        .background(.ultraThinMaterial)
        .overlay(alignment: .bottom) { Divider() }
    }
}
