import AppKit

private struct Conversation {
    let title: String
    let preview: String
    let time: String
    let messages: [(sender: String, content: String, time: String)]
}

private let conversations = [
    Conversation(
        title: "虚构学生甲家长",
        preview: "虚构学生本周完成了合成练习",
        time: "09:30",
        messages: [
            ("虚构家长甲", "虚构学生甲本周完成了合成练习。", "09:29"),
            ("虚构教师", "收到，我会继续观察。", "09:30"),
        ]
    ),
    Conversation(
        title: "虚构学生乙家长",
        preview: "仅用于失败恢复测试",
        time: "10:10",
        messages: [
            ("虚构家长乙", "SYNTHETIC_FAIL_CASE：虚构学习进展。", "10:10"),
        ]
    ),
    Conversation(
        title: "虚构通知群",
        preview: "这是没有反馈价值的虚构通知",
        time: "昨天",
        messages: [
            ("虚构联系人", "这是没有反馈价值的虚构通知。", "昨天"),
        ]
    ),
]

private final class ConversationCell: NSTableCellView {
    private let titleLabel = NSTextField(labelWithString: "")
    private let previewLabel = NSTextField(labelWithString: "")
    private let timeLabel = NSTextField(labelWithString: "")

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        titleLabel.font = .systemFont(ofSize: 14, weight: .semibold)
        previewLabel.font = .systemFont(ofSize: 12)
        previewLabel.textColor = .secondaryLabelColor
        timeLabel.font = .systemFont(ofSize: 11)
        timeLabel.textColor = .tertiaryLabelColor
        for view in [titleLabel, previewLabel, timeLabel] {
            view.translatesAutoresizingMaskIntoConstraints = false
            addSubview(view)
        }
        NSLayoutConstraint.activate([
            titleLabel.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 12),
            titleLabel.topAnchor.constraint(equalTo: topAnchor, constant: 9),
            titleLabel.trailingAnchor.constraint(lessThanOrEqualTo: timeLabel.leadingAnchor, constant: -8),
            timeLabel.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
            timeLabel.centerYAnchor.constraint(equalTo: titleLabel.centerYAnchor),
            previewLabel.leadingAnchor.constraint(equalTo: titleLabel.leadingAnchor),
            previewLabel.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
            previewLabel.topAnchor.constraint(equalTo: titleLabel.bottomAnchor, constant: 5),
        ])
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    func update(with conversation: Conversation) {
        titleLabel.stringValue = conversation.title
        previewLabel.stringValue = conversation.preview
        timeLabel.stringValue = conversation.time
    }
}

private final class MessageCell: NSTableCellView {
    private let senderLabel = NSTextField(labelWithString: "")
    private let contentLabel = NSTextField(labelWithString: "")
    private let timeLabel = NSTextField(labelWithString: "")

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        senderLabel.font = .systemFont(ofSize: 12, weight: .medium)
        contentLabel.font = .systemFont(ofSize: 14)
        timeLabel.font = .systemFont(ofSize: 11)
        timeLabel.textColor = .secondaryLabelColor
        for view in [senderLabel, contentLabel, timeLabel] {
            view.translatesAutoresizingMaskIntoConstraints = false
            addSubview(view)
        }
        NSLayoutConstraint.activate([
            senderLabel.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 16),
            senderLabel.topAnchor.constraint(equalTo: topAnchor, constant: 9),
            timeLabel.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -16),
            timeLabel.centerYAnchor.constraint(equalTo: senderLabel.centerYAnchor),
            contentLabel.leadingAnchor.constraint(equalTo: senderLabel.leadingAnchor),
            contentLabel.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -16),
            contentLabel.topAnchor.constraint(equalTo: senderLabel.bottomAnchor, constant: 7),
        ])
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    func update(sender: String, content: String, time: String) {
        senderLabel.stringValue = sender
        contentLabel.stringValue = content
        timeLabel.stringValue = time
    }
}

private final class FakeComposerTextView: NSTextView {
    override func isAccessibilityEnabled() -> Bool {
        true
    }
}

private final class FakeWeComController: NSWindowController, NSTableViewDataSource, NSTableViewDelegate {
    private let conversationTable = NSTableView()
    private let messageTable = NSTableView()
    private let heading = NSTextField(labelWithString: conversations[0].title)
    private let composer = FakeComposerTextView()
    private var selectedConversation = 0

    init() {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1100, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "WCG Fake WeCom — 合成测试"
        window.minSize = NSSize(width: 960, height: 650)
        super.init(window: window)
        buildInterface(in: window)
        conversationTable.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
        window.center()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    private func buildInterface(in window: NSWindow) {
        guard let content = window.contentView else { return }
        let split = NSSplitView()
        split.isVertical = true
        split.dividerStyle = .thin
        split.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(split)
        NSLayoutConstraint.activate([
            split.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            split.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            split.topAnchor.constraint(equalTo: content.topAnchor),
            split.bottomAnchor.constraint(equalTo: content.bottomAnchor),
        ])

        let sidebar = NSView()
        sidebar.widthAnchor.constraint(equalToConstant: 284).isActive = true
        configureTable(conversationTable, identifier: "ConversationTable")
        conversationTable.rowHeight = 64
        conversationTable.headerView = nil
        let conversationScroll = NSScrollView()
        conversationScroll.documentView = conversationTable
        conversationScroll.hasVerticalScroller = true
        conversationScroll.translatesAutoresizingMaskIntoConstraints = false
        sidebar.addSubview(conversationScroll)
        NSLayoutConstraint.activate([
            conversationScroll.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor),
            conversationScroll.trailingAnchor.constraint(equalTo: sidebar.trailingAnchor),
            conversationScroll.topAnchor.constraint(equalTo: sidebar.topAnchor),
            conversationScroll.bottomAnchor.constraint(equalTo: sidebar.bottomAnchor),
        ])

        let detail = NSView()
        heading.font = .systemFont(ofSize: 17, weight: .semibold)
        heading.translatesAutoresizingMaskIntoConstraints = false
        detail.addSubview(heading)
        configureTable(messageTable, identifier: "MessageTable")
        messageTable.rowHeight = 72
        messageTable.headerView = nil
        let messageScroll = NSScrollView()
        messageScroll.documentView = messageTable
        messageScroll.hasVerticalScroller = true
        messageScroll.translatesAutoresizingMaskIntoConstraints = false
        detail.addSubview(messageScroll)

        composer.string = ""
        composer.font = .systemFont(ofSize: 14)
        composer.isRichText = false
        composer.isAutomaticQuoteSubstitutionEnabled = false
        composer.setAccessibilityLabel("草稿输入框")
        let composerScroll = NSScrollView()
        composerScroll.documentView = composer
        composerScroll.hasVerticalScroller = true
        composerScroll.borderType = .bezelBorder
        composerScroll.translatesAutoresizingMaskIntoConstraints = false
        detail.addSubview(composerScroll)
        let boundary = NSTextField(labelWithString: "合成测试输入框 · 不含发送能力")
        boundary.font = .systemFont(ofSize: 11)
        boundary.textColor = .secondaryLabelColor
        boundary.translatesAutoresizingMaskIntoConstraints = false
        detail.addSubview(boundary)

        NSLayoutConstraint.activate([
            heading.leadingAnchor.constraint(equalTo: detail.leadingAnchor, constant: 18),
            heading.trailingAnchor.constraint(equalTo: detail.trailingAnchor, constant: -18),
            heading.topAnchor.constraint(equalTo: detail.topAnchor, constant: 14),
            messageScroll.leadingAnchor.constraint(equalTo: detail.leadingAnchor),
            messageScroll.trailingAnchor.constraint(equalTo: detail.trailingAnchor),
            messageScroll.topAnchor.constraint(equalTo: heading.bottomAnchor, constant: 12),
            composerScroll.leadingAnchor.constraint(equalTo: detail.leadingAnchor, constant: 16),
            composerScroll.trailingAnchor.constraint(equalTo: detail.trailingAnchor, constant: -16),
            composerScroll.bottomAnchor.constraint(equalTo: boundary.topAnchor, constant: -6),
            composerScroll.heightAnchor.constraint(equalToConstant: 100),
            boundary.leadingAnchor.constraint(equalTo: composerScroll.leadingAnchor),
            boundary.bottomAnchor.constraint(equalTo: detail.bottomAnchor, constant: -10),
            messageScroll.bottomAnchor.constraint(equalTo: composerScroll.topAnchor, constant: -12),
        ])

        split.addArrangedSubview(sidebar)
        split.addArrangedSubview(detail)
    }

    private func configureTable(_ table: NSTableView, identifier: String) {
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier(identifier + "Column"))
        column.resizingMask = .autoresizingMask
        table.addTableColumn(column)
        table.identifier = NSUserInterfaceItemIdentifier(identifier)
        table.delegate = self
        table.dataSource = self
        table.selectionHighlightStyle = .regular
        table.allowsMultipleSelection = false
    }

    func numberOfRows(in tableView: NSTableView) -> Int {
        tableView === conversationTable
            ? conversations.count
            : conversations[selectedConversation].messages.count
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        if tableView === conversationTable {
            let cell = ConversationCell(frame: .zero)
            cell.update(with: conversations[row])
            return cell
        }
        let cell = MessageCell(frame: .zero)
        let message = conversations[selectedConversation].messages[row]
        cell.update(sender: message.sender, content: message.content, time: message.time)
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        guard conversationTable.selectedRow >= 0 else { return }
        selectedConversation = conversationTable.selectedRow
        heading.stringValue = conversations[selectedConversation].title
        messageTable.reloadData()
        composer.string = ""
    }
}

private final class ApplicationDelegate: NSObject, NSApplicationDelegate {
    private var controller: FakeWeComController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        controller = FakeWeComController()
        controller?.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }
}

private let application = NSApplication.shared
private let delegate = ApplicationDelegate()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
