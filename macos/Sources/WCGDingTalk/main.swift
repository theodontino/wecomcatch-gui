import AppKit
import ApplicationServices
import CryptoKit
import Foundation
import WCGAX

// Only the Mac DingTalk main chat split is supported. Avoid window titles and row indices as identities.
enum Failure: String, Error {
  case permission, notRunning, ambiguousWindow, unsupportedLayout, missingProfile
  case foregroundChanged, viewportCovered, profileChanged
  case selectionChanged, unsupportedChat, missingTarget, notScrollable, ambiguousComposer,
    existingDraft
  case draftRejected, draftUncertain, invalidRequest, unreadTarget
}

private let bundleID = "5ZSL2CJU2T.com.dingtalk.mac"

func mainPane(_ app: NSRunningApplication) throws -> (AX, AX) {
  let root = AXUIElementCreateApplication(app.processIdentifier)
  AXUIElementSetMessagingTimeout(root, 1)
  let windows = attr(root, kAXWindowsAttribute) as? [AX] ?? []
  let groups = windows.flatMap { window in
    walk(window, depth: 3, stopAt: ["AXSplitGroup", "AXScrollArea"]).map { (window, $0) }
  }
  .filter { _, group in
    role(group) == "AXSplitGroup"
      && [ident(group), string(group, kAXDescriptionAttribute), string(group, kAXTitleAttribute)]
        .contains("MainSplitView")
  }
  guard groups.count == 1, let main = groups.first else { throw Failure.ambiguousWindow }
  return main
}
func account(_ main: AX) throws -> String {
  let nodes = children(main)
  let names = nodes.filter { role($0) == "AXStaticText" }.map {
    [value($0), string($0, kAXDescriptionAttribute), string($0, kAXTitleAttribute)].first(where: {
      !$0.isEmpty
    }) ?? ""
  }.filter { !$0.isEmpty }
  guard !names.isEmpty else { throw Failure.missingProfile }
  return hash(names.joined(separator: "\u{1f}"))
}

func navigation(_ main: AX) throws -> (AX, AX) {
  let outlines = children(main).filter { role($0) == "AXScrollArea" }
    .flatMap(children).filter { role($0) == "AXOutline" }
  var matches: [(AX, AX)] = []
  for outline in outlines {
    let entries = children(outline).filter { role($0) == "AXRow" }
    func has(_ row: AX, _ label: String) -> Bool {
      walk(row, depth: 3).contains { el in
        ["AXStaticText", "AXRow"].contains(role(el))
          && [value(el), string(el, kAXTitleAttribute), string(el, kAXDescriptionAttribute)]
            .contains {
              $0.trimmingCharacters(in: .whitespacesAndNewlines) == label
            }
      }
    }
    guard entries.contains(where: { has($0, "通讯录") || has($0, "工作台") }) else { continue }
    for row in entries where has(row, "消息") { matches.append((outline, row)) }
  }
  guard matches.count == 1 else { throw Failure.unsupportedLayout }
  return matches[0]
}

func prepareChat(expected: String?, allRows: Bool) throws -> ChatWindow {
  guard AXIsProcessTrusted() else { throw Failure.permission }
  let deadline = ProcessInfo.processInfo.systemUptime + 9
  var activated = false
  var opened = false
  var selected = false
  var last = Failure.notRunning
  while ProcessInfo.processInfo.systemUptime < deadline {
    defer { Thread.sleep(forTimeInterval: 0.2) }
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
    guard apps.count <= 1 else { throw Failure.ambiguousWindow }
    if !opened && (apps.isEmpty || (apps.first.map { (try? mainPane($0)) == nil } ?? false)) {
      guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) else {
        throw Failure.notRunning
      }
      opened = true
      NSWorkspace.shared.openApplication(at: url, configuration: .init()) { _, _ in }
    }
    guard let app = apps.first else { continue }
    do {
      let (window, main) = try mainPane(app)
      let profile = try account(main)
      if let expected, expected != profile { throw Failure.profileChanged }
      if !activated {
        app.unhide()
        if (attr(window, kAXMinimizedAttribute) as? Bool) == true {
          AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
        }
        _ = app.activate(options: [])
        AXUIElementPerformAction(window, kAXRaiseAction as CFString)
        activated = true
        continue
      }
      if let chat = try? ChatWindow(allRows: allRows) {
        guard chat.profile == profile else { throw Failure.profileChanged }
        return chat
      }
      last = .unsupportedLayout
      if !selected {
        let (outline, row) = try navigation(main)
        guard app.isActive else { continue }
        if (attr(row, kAXSelectedAttribute) as? Bool) != true {
          if AXUIElementSetAttributeValue(
            outline, kAXSelectedRowsAttribute as CFString, [row] as CFArray) != .success
          {
            let buttons = walk(row, depth: 2).filter { role($0) == "AXButton" }
            guard buttons.count == 1,
              AXUIElementPerformAction(buttons[0], kAXPressAction as CFString) == .success
            else {
              throw Failure.unsupportedLayout
            }
          }
        }
        selected = true
      }
    } catch let error as Failure {
      if error == .selectionChanged || error == .profileChanged || error == .permission {
        throw error
      }
      last = error
    }
  }
  throw last
}

struct ChatWindow {
  let profile: String
  let split: AX
  let list: AX
  let rows: [AX]
  let table: AX?
  let history: AX?
  let selected: AX?
  let header: String

  init(allRows: Bool = false) throws {
    guard AXIsProcessTrusted() else { throw Failure.permission }
    let apps = NSRunningApplication.runningApplications(
      withBundleIdentifier: "5ZSL2CJU2T.com.dingtalk.mac")
    guard apps.count == 1, let app = apps.first else { throw Failure.notRunning }
    let (_, main) = try mainPane(app)
    let nodes = children(main)
    profile = try account(main)
    let splits = nodes.flatMap { role($0) == "AXGroup" ? children($0) : [$0] }.filter {
      role($0) == "AXSplitGroup"
    }
    guard splits.count == 1, let pane = splits.first else { throw Failure.unsupportedLayout }
    split = pane
    let direct = children(pane)
    let lists = direct.filter { role($0) == "AXList" }
    guard lists.count == 1, let sidebar = lists.first else { throw Failure.unsupportedLayout }
    list = sidebar
    let visible =
      allRows
      ? children(sidebar) : (attr(sidebar, kAXVisibleRowsAttribute) as? [AX] ?? children(sidebar))
    var found = visible.filter { ident($0).hasPrefix("filter/conv/") }
    if !allRows && found.isEmpty {
      found = children(sidebar).filter { ident($0).hasPrefix("filter/conv/") }
    }
    guard !found.isEmpty else { throw Failure.unsupportedLayout }
    rows = found
    var active = (attr(sidebar, kAXSelectedRowsAttribute) as? [AX] ?? []).filter {
      ident($0).hasPrefix("filter/conv/")
    }
    if active.isEmpty {
      active = children(sidebar).filter {
        (attr($0, kAXSelectedAttribute) as? Bool) == true
      }.filter { ident($0).hasPrefix("filter/conv/") }
    }
    guard active.count <= 1 else { throw Failure.selectionChanged }
    selected = active.count == 1 ? active.first : nil
    let areas = direct.filter { role($0) == "AXSplitGroup" }.flatMap { children($0) }
      .flatMap { role($0) == "AXSplitGroup" ? children($0) : [$0] }
      .filter {
        role($0) == "AXScrollArea" && children($0).contains(where: { role($0) == "AXTable" })
      }
    history = areas.count == 1 ? areas.first : nil
    table = history.flatMap { children($0).first(where: { role($0) == "AXTable" }) }
    let labels = direct.filter { role($0) == "AXStaticText" }.map {
      string($0, kAXDescriptionAttribute)
    }.filter { !$0.isEmpty }
    header = labels.count == 1 ? labels[0] : ""
  }

  func key(_ row: AX) -> String { "ding-" + hash(profile + "/" + ident(row)) }
  func title(_ row: AX) -> String { string(row, kAXDescriptionAttribute) }
  var current: String { selected.map(key) ?? "" }
  func checked(_ expected: String, strict: Bool = false) throws -> AX {
    guard !expected.isEmpty, current == expected, let row = selected else {
      throw Failure.selectionChanged
    }
    let name = title(row).trimmingCharacters(in: .whitespacesAndNewlines)
    let display = header.trimmingCharacters(in: .whitespacesAndNewlines)
    let alias = ["（" + name + "）", "(" + name + ")"].contains {
      display.hasSuffix($0) && display.count > $0.count
    }
    let group = display.replacingOccurrences(
      of: #"\s*[（(][0-9]+[）)]$"#, with: "", options: .regularExpression)
    let matches = ident(row).contains(":") ? alias : group == name
    guard !name.isEmpty, !display.isEmpty, let table,
      header == title(row) || (!strict && (name == display || matches))
    else { throw Failure.unsupportedChat }
    return table
  }
  func unread(_ row: AX) -> Bool {
    value(row).range(of: #"^\[(未读|\d+\s*条)"#, options: .regularExpression) != nil
  }
  func catalog(currentOnly: Bool) -> [Object] {
    let batch = currentOnly ? (selected.map { [$0] } ?? []) : rows
    return batch.map {
      ["id": key($0), "title": title($0), "preview": value($0), "unread": unread($0)]
    }
  }
  func scrollBar() -> AX? {
    history.flatMap {
      children($0).first(where: {
        role($0) == "AXScrollBar"
          && string($0, kAXOrientationAttribute) != "AXHorizontalOrientation"
      })
    }
  }
  func scrollPosition() -> Double? {
    scrollBar().flatMap { attr($0, kAXValueAttribute) as? Double }
  }
  func pageInfo(_ messages: [Object]) -> Object {
    var data: Object = ["messages": messages, "wheel": true]
    if let p = scrollPosition() { data["position"] = p }
    if let table, let history {
      let view = frame(history)
      let body = frame(table)
      if view.height > 0 && body.height > 0 {
        data["fits"] = body.height <= view.height + 1
        data["height"] = body.height.rounded()
        data["offset"] = (view.minY - body.minY).rounded()
      }
    }
    return data
  }

  func body(_ target: String, onMessage: ((AX) -> Void)? = nil) throws -> [Object] {
    let verifiedTable = try checked(target)
    let bounds = frame(verifiedTable)
    let nodes = children(verifiedTable)
    var icons: [CGRect] = []
    for element in nodes where role(element) == "AXImage" {
      let rect = frame(element)
      guard (24...42).contains(rect.width), abs(rect.height - rect.width) < 3 else { continue }
      if rect.midX < bounds.minX + 80 || rect.midX > bounds.maxX - 80 { icons.append(rect) }
    }
    var result: [Object] = []
    var separators: [(CGRect, String)] = []
    var messageFrames: [CGRect] = []
    var sender = ""
    var outgoing = false
    func attachGeometry(_ bubble: CGRect, _ icon: CGRect) {
      let geometry: Object = [
        "x": bubble.minX, "width": bubble.width, "left": bounds.minX,
        "span": bounds.width,
        "avatars": [["x": icon.minX, "width": icon.width, "height": icon.height]],
      ]
      result[result.count - 1]["geometry"] = geometry
    }
    func append(_ content: String, _ kind: String, _ node: AX) {
      messageFrames.append(frame(node))
      onMessage?(node)
      result.append([
        "content": content, "kind": kind, "time": "", "sender": sender,
        "direction": outgoing ? "outgoing" : "unknown",
      ])
      sender = ""
      outgoing = false
    }
    for element in nodes {
      let group = ["AXRow", "AXGroup", "AXCell"].contains(role(element))
      let parts = group ? walk(element, depth: 3, stopAt: ["AXTextArea"]) : [element]
      for part in parts {
        switch role(part) {
        case "AXTextArea":
          guard !writable(part) else { continue }
          let text = value(part)
          if !text.isEmpty {
            let file =
              text.range(
                of: #"\.(pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|heic|mp4)$"#,
                options: [.regularExpression, .caseInsensitive]) != nil
            append(text, file ? "file" : text.contains("[附带的图像]") ? "mixed" : "text", part)
            let bubble = messageFrames[result.count - 1]
            let adjacent = icons.filter { abs($0.minY - bubble.minY) < 40 }
            if adjacent.count == 1 && !bubble.isEmpty && bubble.intersects(bounds) {
              let icon = adjacent[0]
              attachGeometry(bubble, icon)
            }
          }
        case "AXStaticText":
          let text = value(part)
          if text.range(
            of: #"^(今天|昨天|星期.|周.|[0-9]{1,4}[-/年月])?.*\d{1,2}:\d{2}$"#, options: .regularExpression)
            != nil, text.count <= 30
          {
            let rect = frame(part)
            if !rect.isEmpty && rect.intersects(bounds) {
              separators.append((rect, text))
            }
            sender = ""
          } else if text.range(
            of: #"\.(pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|heic|mp4)$"#,
            options: [.regularExpression, .caseInsensitive]) != nil
          {
            append(text, "file", part)
          } else if group && text.count <= 40 {
            sender = text
          }
        case "AXButton":
          let label = string(part, kAXTitleAttribute)
          if ["已读", "未读"].contains(label) {
            outgoing = true
          } else if label.isEmpty {
            outgoing = false
          }
        case "AXImage":
          let description = string(part, kAXDescriptionAttribute)
          let image = frame(part)
          let avatar = imageBubbleAvatar(image, table: bounds, icons: icons)
          if description == "图片" || description == "[图片]" || (description.isEmpty && avatar != nil)
          {
            append("[attachment:image]", "image", part)
            if !image.isEmpty && bounds.contains(image) {
              // Position relative to the table bottom survives prepending history.
              result[result.count - 1]["imageFrame"] = [
                image.minX - bounds.minX, bounds.maxY - image.maxY, image.width, image.height,
              ].map { $0.rounded() }
            }
            if let avatar { attachGeometry(image, avatar) }
          }
        default: break
        }
      }
    }
    for i in result.indices {
      let rect = messageFrames[i]
      result[i]["time"] = precedingTimeLabel(rect, separators: separators)
      if !rect.isEmpty && bounds.contains(rect) && result[i]["kind"] as? String != "image" {
        result[i]["rowFrame"] = [
          rect.minX - bounds.minX, bounds.maxY - rect.maxY, rect.width, rect.height,
        ].map { $0.rounded() }
      }
    }
    let verified = try ChatWindow()
    guard current == target, verified.current == target, verified.profile == profile else {
      throw Failure.selectionChanged
    }
    return result
  }

  func composer(_ target: String) throws -> AX {
    _ = try checked(target, strict: true)
    let inputs = children(split).filter { role($0) == "AXSplitGroup" }.flatMap { children($0) }
      .flatMap { role($0) == "AXSplitGroup" ? children($0) : [$0] }
      .filter { role($0) == "AXScrollArea" }.flatMap { children($0) }
      .filter { role($0) == "AXTextArea" && writable($0) }
    guard inputs.count == 1, let input = inputs.first else { throw Failure.ambiguousComposer }
    return input
  }

  func draft(_ target: String, text: String?) throws -> Object {
    let input = try composer(target)
    guard let content = attr(input, kAXValueAttribute) as? String, content.isEmpty,
      children(input).isEmpty, (attr(input, kAXNumberOfCharactersAttribute) as? Int) == 0
    else { throw Failure.existingDraft }
    guard let text else { return ["empty": true] }
    guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, text.utf8.count <= 16000,
      !text.contains("\0")
    else { throw Failure.draftRejected }
    let fresh = try ChatWindow()
    let verified = try fresh.composer(target)
    guard CFEqual(input, verified), (attr(verified, kAXValueAttribute) as? String) == "",
      children(verified).isEmpty, (attr(verified, kAXNumberOfCharactersAttribute) as? Int) == 0
    else { throw Failure.existingDraft }
    guard
      AXUIElementSetAttributeValue(verified, kAXValueAttribute as CFString, text as CFString)
        == .success,
      value(verified) == text, (try? ChatWindow().current) == target
    else { throw Failure.draftUncertain }
    return ["filled": true, "messageSent": false]
  }
}

// The session retains only AX references to the last verified viewport.
// Consume once and discard on navigation, failure, account or target change.
struct Viewport {
  let profile: String
  let target: String
  let nodes: [AX]
}
var previousViewport: Viewport?

func run(_ command: Object) throws -> Object {
  let op = command["op"] as? String ?? ""
  let prior = previousViewport
  previousViewport = nil
  if op == "recover" {
    let events: [CGEventType] = [.leftMouseDown, .rightMouseDown, .keyDown, .scrollWheel]
    guard let expected = command["profile"] as? String,
      events.allSatisfy({
        CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: $0) > 3
      }),
      NSWorkspace.shared.frontmostApplication?.bundleIdentifier == bundleID
    else { throw Failure.selectionChanged }
    return ["current": try prepareChat(expected: expected, allRows: false).current]
  }
  let target = command["target"] as? String ?? ""
  let all = command["all"] as? Bool == true || op == "select"
  let chat =
    try (op == "profile" || op == "catalog")
    ? prepareChat(expected: command["profile"] as? String, allRows: all) : ChatWindow(allRows: all)
  if op == "probe" {
    var diagnostics: Object = [:]
    if let messages = try? chat.body(chat.current) {
      diagnostics["extracted"] = messages.count
      diagnostics["timeHints"] = messages.filter { ($0["time"] as? String)?.isEmpty == false }.count
      diagnostics["unknownDirection"] =
        messages.filter { $0["direction"] as? String == "unknown" }.count
    }
    diagnostics["messageRoles"] = Dictionary(grouping: chat.table.map(children) ?? [], by: role)
      .mapValues { $0.count }
    diagnostics["composer"] = (try? chat.composer(chat.current)) != nil
    if let input = try? chat.composer(chat.current) {
      diagnostics["reportsLength"] = attr(input, kAXNumberOfCharactersAttribute) != nil
    }
    diagnostics["selectable"] = chat.rows.filter { !chat.title($0).isEmpty }.count
    diagnostics["nonEditable"] =
      chat.table.map { children($0).filter { role($0) == "AXTextArea" && !writable($0) }.count }
      ?? 0
    return diagnostics.merging([
      "rows": chat.rows.count, "selected": !chat.current.isEmpty,
      "verified": (try? chat.checked(chat.current)) != nil,
      "textNodes": chat.table.map { children($0).filter { role($0) == "AXTextArea" }.count } ?? 0,
      "header": !chat.header.isEmpty, "scrollable": chat.scrollPosition() != nil,
    ]) { a, _ in a }
  }
  if let profile = command["profile"] as? String, profile != chat.profile {
    throw Failure.profileChanged
  }
  if ["select", "position", "older", "bottom"].contains(op),
    NSWorkspace.shared.frontmostApplication?.bundleIdentifier != bundleID
  {
    throw Failure.foregroundChanged
  }
  switch op {
  case "profile":
    return ["profile": chat.profile]
  case "catalog":
    let rows = chat.catalog(currentOnly: command["currentOnly"] as? Bool == true)
    let fresh = try ChatWindow()
    guard chat.profile == fresh.profile, chat.current == fresh.current else {
      throw Failure.selectionChanged
    }
    return ["profile": chat.profile, "current": chat.current, "rows": rows]
  case "read":
    var nodes: [AX] = []
    let messages = try chat.body(target) { nodes.append($0) }
    previousViewport = Viewport(profile: chat.profile, target: target, nodes: nodes)
    return chat.pageInfo(messages)
  case "inspectDraft":
    return try chat.draft(target, text: nil)
  case "fill":
    guard let text = command["text"] as? String else { throw Failure.invalidRequest }
    return try chat.draft(target, text: text)
  case "select":
    guard let old = command["expected"] as? String, old == chat.current else {
      throw Failure.selectionChanged
    }
    let rows = chat.rows.filter { chat.key($0) == target }
    guard rows.count == 1, let row = rows.first else { throw Failure.missingTarget }
    guard !chat.unread(row) else { throw Failure.unreadTarget }
    if chat.current != target {
      guard
        AXUIElementSetAttributeValue(
          chat.list, kAXSelectedRowsAttribute as CFString, [row] as CFArray) == .success
          || AXUIElementPerformAction(row, kAXPickAction as CFString) == .success
      else { throw Failure.missingTarget }
      for _ in 0..<12 {
        Thread.sleep(forTimeInterval: 0.12)
        guard let fresh = try? ChatWindow() else { continue }
        if fresh.current != old && !fresh.current.isEmpty && fresh.current != target {
          throw Failure.selectionChanged
        }
        guard fresh.profile == chat.profile else { throw Failure.profileChanged }
        if (try? fresh.checked(target)) != nil { return [:] }
      }
    }
    let final = try ChatWindow(allRows: true)
    guard final.profile == chat.profile, final.current == target else {
      throw Failure.selectionChanged
    }
    // Selection is committed even for service cards. The read must still verify the header.
    return [:]
  case "older", "bottom":
    _ = try chat.checked(target)
    guard let area = chat.history, !frame(area).isEmpty else { throw Failure.notScrollable }
    guard let app = NSWorkspace.shared.frontmostApplication, app.bundleIdentifier == bundleID
    else { throw Failure.foregroundChanged }
    let bridge = op == "older" && command["bridge"] as? Bool == true
    let fast = !bridge && op == "older" && command["fast"] as? Bool == true
    let fine = !bridge && !fast && op == "older" && command["fine"] as? Bool == true
    var beforeNodes: [AX] = []
    if op == "older", !bridge, let prior, prior.target == target, prior.profile == chat.profile {
      beforeNodes = prior.nodes
    } else if fine && !archiveSession {
      _ = try chat.body(target) { beforeNodes.append($0) }
    }
    let rect = frame(area)
    let point = CGPoint(x: rect.midX, y: rect.midY)
    let distance =
      bridge
      ? -min(400, rect.height * 0.20)
      : fast ? min(1800, rect.height * 1.8) : min(900, rect.height * (fine ? 0.28 : 0.55))
    guard
      let event = CGEvent(
        scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1,
        wheel1: op == "bottom" ? -6000 : Int32(distance),
        wheel2: 0, wheel3: 0)
    else { throw Failure.notScrollable }
    event.location = point
    var hit: AX?
    guard
      AXUIElementCopyElementAtPosition(
        AXUIElementCreateSystemWide(), Float(point.x), Float(point.y), &hit) == .success
    else { throw Failure.viewportCovered }
    var within = false
    for _ in 0..<15 {
      guard let node = hit else { break }
      if CFEqual(node, area) {
        within = true
        break
      }
      guard let parent = attr(node, kAXParentAttribute) else { break }
      hit = (parent as! AX)
    }
    guard app.isActive else { throw Failure.foregroundChanged }
    guard within else { throw Failure.viewportCovered }
    event.post(tap: .cghidEventTap)
    Thread.sleep(
      forTimeInterval: op == "bottom" ? 0.14 : (chat.scrollPosition() == 0 ? 0.32 : 0.13))
    let updated = try ChatWindow()
    guard updated.profile == chat.profile else { throw Failure.profileChanged }
    _ = try updated.checked(target)
    if op == "bottom" && command["restoreOnly"] as? Bool == true {
      if let p = updated.scrollPosition() { return ["position": p] }
      if let table = updated.table, let history = updated.history {
        let height = frame(table).height
        return ["fits": height > 0 && height <= frame(history).height + 1]
      }
      return [:]
    }
    var afterNodes: [AX] = []
    let after = try updated.body(target) { afterNodes.append($0) }
    previousViewport = Viewport(profile: updated.profile, target: target, nodes: afterNodes)
    var data = updated.pageInfo(after)
    if let first = beforeNodes.first,
      let index = afterNodes.firstIndex(where: { CFEqual(first, $0) })
    {
      let suffix = afterNodes[index...]
      if suffix.count <= beforeNodes.count
        && zip(suffix, beforeNodes).allSatisfy({ CFEqual($0, $1) })
      {
        data["sharedNodes"] = suffix.count
      }
    }
    return data
  case "position":
    _ = try chat.checked(target)
    guard let p = command["position"] as? Double, (0...1).contains(p), let bar = chat.scrollBar(),
      AXUIElementSetAttributeValue(bar, kAXValueAttribute as CFString, NSNumber(value: p))
        == .success
    else { throw Failure.notScrollable }
    Thread.sleep(forTimeInterval: 0.42)
    _ = try ChatWindow().checked(target)
    return [:]
  default: throw Failure.invalidRequest
  }
}

let archiveSession = CommandLine.arguments.dropFirst().elementsEqual(["--archive-session"])
let archiveOperations: Set<String> = [
  "catalog", "recover", "select", "position", "read", "older", "bottom",
]

func invoke(_ raw: Data) -> Object {
  do {
    guard let command = try JSONSerialization.jsonObject(with: raw) as? Object else {
      throw Failure.invalidRequest
    }
    if archiveSession {
      guard let op = command["op"] as? String, archiveOperations.contains(op),
        let profile = command["profile"] as? String, !profile.isEmpty,
        command["text"] == nil
      else { throw Failure.invalidRequest }
    }
    return try run(command)
  } catch let failure as Failure {
    previousViewport = nil
    return ["error": failure.rawValue]
  } catch {
    previousViewport = nil
    return ["error": "invalidRequest"]
  }
}

func respond(_ raw: Data) {
  guard var data = try? JSONSerialization.data(withJSONObject: invoke(raw)) else { exit(2) }
  if archiveSession { data.append(10) }
  FileHandle.standardOutput.write(data)
}

if archiveSession {
  while let line = readLine() {
    autoreleasepool { respond(Data(line.utf8)) }
  }
} else {
  respond(FileHandle.standardInput.readDataToEndOfFile())
}
