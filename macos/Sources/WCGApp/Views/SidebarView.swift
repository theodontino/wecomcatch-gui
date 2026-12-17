// SidebarView.swift - 侧边栏导航

import SwiftUI

struct SidebarView: View {
    @Environment(AppModel.self) private var appModel
    @AppStorage("wcc-sidebar-st-expanded") private var stSectionExpanded: Bool = true

    private let corePages: [Page] = [.overview, .conversations]
    private let studentTrackPages: [Page] = [.pipeline, .handoff]
    private let systemPages: [Page] = [.settings]

    var body: some View {
        List(selection: Binding(
            get: { appModel.currentPage.sidebarRoot },
            set: { appModel.currentPage = $0 ?? .overview }
        )) {
            Section("核心 · 企微出口") {
                ForEach(corePages) { page in
                    sidebarRow(page)
                }
            }

            Section("Student Track 集成") {
                DisclosureGroup(
                    stSectionExpanded ? "教学反馈流转" : "教学反馈流转（已收起）",
                    isExpanded: $stSectionExpanded
                ) {
                    ForEach(studentTrackPages) { page in
                        sidebarRow(page)
                    }
                }
            }

            Section("系统") {
                ForEach(systemPages) { page in
                    sidebarRow(page)
                }
            }
        }
        .listStyle(.sidebar)
        .scrollContentBackground(.hidden)

        // 底部状态指示器
        VStack(spacing: 0) {
            Divider()
            HStack(spacing: 8) {
                Circle()
                    .fill(statusColor)
                    .frame(width: 8, height: 8)
                Text(appModel.backendStatus.label)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
        }
    }

    private func sidebarRow(_ page: Page) -> some View {
        Label(page.sidebarTitle, systemImage: page.sidebarSystemImage)
            .tag(page)
            .accessibilityLabel(page.sidebarTitle)
    }

    private var statusColor: Color {
        switch appModel.backendStatus {
        case .running: .green
        case .stopped: .red
        case .error: .orange
        case .unknown, .recovering: .gray
        }
    }
}
