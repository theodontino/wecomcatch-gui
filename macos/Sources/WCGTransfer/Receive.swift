import AppKit
import WCGAX

func labels(_ node: AX) -> [String] {
  [kAXTitleAttribute, kAXValueAttribute, kAXDescriptionAttribute, kAXHelpAttribute].map {
    string(node, $0).trimmingCharacters(in: .whitespacesAndNewlines)
  }.filter { !$0.isEmpty }
}
func windows(_ app: AX) -> [AX] {
  (attr(app, kAXWindowsAttribute) as? [AX]) ?? []
}
func areas(_ window: AX) -> [(AX, AX)] {
  walk(window, depth: 14, stopAt: ["AXTable", "AXOutline", "AXList", "AXTextArea", "AXWebArea"])
    .compactMap { area in
      guard role(area) == "AXScrollArea",
        let table = children(area).first(where: {
          ["AXTable", "AXOutline", "AXList"].contains(role($0))
        })
      else { return nil }
      return (area, table)
    }
}
func visible(_ table: AX) -> [AX] {
  (attr(table, kAXVisibleRowsAttribute) as? [AX]) ?? children(table).filter { role($0) == "AXRow" }
}
func actions(_ node: AX) -> [String] {
  var names: CFArray?
  AXUIElementCopyActionNames(node, &names)
  return names as? [String] ?? []
}
func inspectLayout(_ app: AX) -> Object {
  var counts: Object = ["windowCount": windows(app).count]
  for win in windows(app) {
    for (_, side) in areas(win) {
      let selected = (attr(side, kAXSelectedRowsAttribute) as? [AX]) ?? []
      guard selected.count == 1 else { continue }
      let names = walk(selected[0], depth: 9).filter { role($0) == "AXStaticText" }.flatMap(labels)
        .map(normalize)
      if let title = names.first, let main = try? mainHistory(app, title) {
        counts["selected"] = true
        counts["tableWidth"] = Int(frame(main.area).width)
        if let rows = try? main.rows() {
          counts["rows"] = rows.count
          counts["cards"] = rows.filter { $0.title != nil }.count
          counts["images"] = rows.filter { $0.image != nil }.count
          counts["downloadControls"] = rows.flatMap { $0.nodes }.filter(exactDownload).count
          counts["scrollable"] = main.scroll != nil
        }
      }
    }
  }
  return counts
}
func receive(_ request: Object, mode: String) throws -> Object {
  guard ProcessInfo.processInfo.environment["WECOMCATCH_TEST_ISOLATION"] != "1" else {
    throw Problem.unavailable
  }
  guard AXIsProcessTrusted() else { throw Problem.permission }
  let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.WeWorkMac")
  guard apps.count == 1, let running = apps.first else { throw Problem.unavailable }
  let app = AXUIElementCreateApplication(running.processIdentifier)
  AXUIElementSetMessagingTimeout(app, 1)
  if mode == "probe" { return inspectLayout(app) }
  if mode == "fetch" {
    guard let title = request["title"] as? String else { throw Problem.invalid }
    _ = try mainHistory(app, title)
    if !running.isActive {
      guard running.activate(options: []) else { throw Problem.unavailable }
      Thread.sleep(forTimeInterval: 0.25)
    }
    return try scan(request, app: app, pid: running.processIdentifier)
  }
  if mode == "discover", let title = request["title"] as? String {
    let history = try mainHistory(app, title)
    let items: [Object] = try history.rows().compactMap { row in
      guard let hint = row.hint else { return nil }
      return ["ordinal": row.ordinal, "hint": hint]
    }
    return ["items": items]
  }
  throw Problem.invalid
}

// The role and the containing row are always checked before an action.
// Never press arbitrary buttons next to the bubble (avatars, follow, reply, etc.).
func normalize(_ label: String) -> String {
  label.split(whereSeparator: \.isWhitespace).joined(separator: " ")
}

let downloadLabels: Set<String> = ["下载", "下载文件", "查看原图", "下载原图", "重新下载"]
func exactDownload(_ node: AX) -> Bool {
  let values = labels(node)
  return role(node) == "AXButton" && !values.isEmpty
    && values.allSatisfy { downloadLabels.contains($0) } && actions(node).contains("AXPress")
}

func stableOrdinal(_ row: AX, table: AX) -> Int? {
  var value: CFTypeRef?
  if AXUIElementCopyParameterizedAttributeValue(
    table, "AXIndexForChildUIElement" as CFString, row, &value) == .success,
    let i = value as? Int, i >= 0
  {
    return i
  }
  return (attr(row, kAXIndexAttribute) as? Int).flatMap { $0 >= 0 ? $0 : nil }
}

struct Bubble {
  let row: AX
  let nodes: [AX]
  let names: [String]
  let title: String?
  let file: String?
  let ordinal: Int
  let image: AX?
  init(_ row: AX, ordinal: Int) {
    self.row = row
    self.ordinal = ordinal
    let n = walk(row, depth: 12, stopAt: ["AXTextArea"])
    nodes = n
    let texts = n.filter { role($0) == "AXStaticText" || role($0) == "AXTextArea" }.flatMap(labels)
      .map(normalize)
    names = texts
    title = texts.first { $0.hasSuffix("的聊天记录") && $0.count <= 140 }
    file = texts.first {
      $0.range(
        of:
          #"^[^/\\]{1,160}\.(pdf|docx?|xlsx?|pptx?|png|jpe?g|webp|heic|gif|txt|csv|zip|mp[34]|mov)$"#,
        options: [.regularExpression, .caseInsensitive]) != nil
    }
    image = n.first { role($0) == "AXImage" && frame($0).width >= 72 && frame($0).height >= 60 }
  }
  var hint: String? {
    if let title { return "[forward] " + title }
    if let file { return "[文件] " + file }
    if image != nil || names.contains("[图片]") { return "[attachment:image]" }
    return nil
  }

  // Only explicit local URLs. Server also checks confinement, size and content.
  func localPath() -> String? {
    let paths = Set(
      nodes.compactMap { el -> String? in
        guard let raw = attr(el, kAXURLAttribute) else { return nil }
        let url = (raw as? URL) ?? URL(string: (raw as? String) ?? "")
        guard let url, url.isFileURL, url.host == nil || url.host == "localhost" else { return nil }
        if let file { return url.lastPathComponent == file ? url.path : nil }
        return image != nil && CFEqual(el, image!) ? url.path : nil
      })
    return paths.count == 1 ? paths.first : nil
  }
}

struct History {
  let window: AX
  let area: AX
  let table: AX
  var bar: AX? {
    children(area).first {
      role($0) == "AXScrollBar" && string($0, kAXOrientationAttribute) != "AXHorizontalOrientation"
    }
  }
  var scroll: Double? { bar.flatMap { attr($0, kAXValueAttribute) as? Double } }
  func move(_ position: Double) throws {
    guard let bar,
      AXUIElementSetAttributeValue(bar, kAXValueAttribute as CFString, NSNumber(value: position))
        == .success
    else { throw Problem.partial }
    Thread.sleep(forTimeInterval: 0.32)
  }
  func rows() throws -> [Bubble] {
    let shown = visible(table)
    let fallback = attr(table, kAXRowsAttribute) as? [AX] ?? children(table)
    return try shown.map { row in
      guard
        let idx = stableOrdinal(row, table: table)
          ?? fallback.firstIndex(where: { CFEqual($0, row) })
      else { throw Problem.partial }
      return Bubble(row, ordinal: idx)
    }
  }
}

func mainHistory(_ app: AX, _ title: String) throws -> History {
  guard !title.isEmpty else { throw Problem.invalid }
  var candidates: [History] = []
  for w in windows(app) {
    let all = areas(w)
    let side = all.filter { _, table in
      let rows = attr(table, kAXSelectedRowsAttribute) as? [AX] ?? []
      guard rows.count == 1 else { return false }
      return walk(rows[0], depth: 9).filter { role($0) == "AXStaticText" }.flatMap(labels).map(
        normalize
      ).first == title
    }
    guard side.count == 1 else { continue }
    let left = frame(side[0].0)
    for (area, table) in all
    where frame(area).width >= 400 && frame(area).minX >= left.maxX - 8 && frame(area).height >= 180
    {
      candidates.append(History(window: w, area: area, table: table))
    }
  }
  guard candidates.count == 1 else { throw Problem.changed }
  return candidates[0]
}

func transcript(_ w: AX, title: String) -> History? {
  let header = walk(w, depth: 9, stopAt: ["AXTable", "AXList", "AXOutline", "AXTextArea"])
  guard header.contains(where: { labels($0).map(normalize).contains(title) }) else { return nil }
  let tables = areas(w).filter { frame($0.0).width > 250 }
  guard tables.count == 1 else { return nil }
  return History(window: w, area: tables[0].0, table: tables[0].1)
}

func openCard(_ bubble: Bubble, in history: History, app: AX, pid: pid_t) throws -> History {
  guard let title = bubble.title,
    let label = bubble.nodes.first(where: {
      role($0) == "AXStaticText" && labels($0).map(normalize).contains(title)
    })
  else { throw Problem.changed }
  let old = windows(app)
  guard !old.contains(where: { transcript($0, title: title) != nil }) else {
    throw Problem.ambiguous
  }
  if actions(label).contains("AXPress") {
    guard AXUIElementPerformAction(label, kAXPressAction as CFString) == .success else {
      throw Problem.unsupported
    }
  } else {
    // Non-actionable labels can only be clicked when the exact same AX label wins hit testing.
    let r = frame(label)
    let p = CGPoint(x: r.midX, y: r.midY)
    var hit: AX?
    guard !r.isEmpty, frame(history.area).contains(p),
      NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
      AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &hit)
        == .success,
      let hit, CFEqual(hit, label),
      let down = CGEvent(
        mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: p, mouseButton: .left
      ),
      let up = CGEvent(
        mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: p, mouseButton: .left)
    else { throw Problem.unsupported }
    down.postToPid(pid)
    up.postToPid(pid)
  }
  for _ in 0..<20 {
    Thread.sleep(forTimeInterval: 0.15)
    let new = windows(app).filter { w in !old.contains { CFEqual(w, $0) } }
    if new.count == 1, let detail = transcript(new[0], title: title) { return detail }
  }
  throw Problem.notLoaded
}

func closeDetail(_ detail: History) {
  if let button = attr(detail.window, kAXCloseButtonAttribute),
    CFGetTypeID(button) == AXUIElementGetTypeID()
  {
    AXUIElementPerformAction(button as! AX, kAXPressAction as CFString)
  }
}

func attachment(_ bubble: Bubble, allowDownload: Bool) throws -> Object {
  try ensureActive()
  var result: Object = ["ordinal": bubble.ordinal, "hint": bubble.hint ?? "", "state": "notLoaded"]
  if bubble.names.contains(where: { $0.contains("已过期") || $0.contains("已被清理") }) {
    result["state"] = "expired"
    return result
  }
  let buttons = bubble.nodes.filter(exactDownload)
  if buttons.count > 1 {
    result["state"] = "ambiguous"
    return result
  }
  if let path = bubble.localPath(), buttons.isEmpty {
    result["path"] = path
    result["state"] = "local"
  } else if allowDownload, let button = buttons.first, exactDownload(button),
    AXUIElementPerformAction(button, kAXPressAction as CFString) == .success
  {
    result["state"] = "requested"
    for _ in 0..<10 {
      Thread.sleep(forTimeInterval: 0.2)
      if let path = bubble.localPath() {
        result["path"] = path
        break
      }
    }
  }
  if allowDownload, result["path"] == nil, let image = bubble.image,
    bubble.file == nil, let png = imageContent(image)
  {
    result["imagePNG"] = png.base64EncodedString()
    result["state"] = "imageCopy"
  }
  return result
}

func scan(_ req: Object, app: AX, pid: pid_t) throws -> Object {
  guard let title = req["title"] as? String, let expected = req["hint"] as? String,
    let ordinal = req["ordinal"] as? Int, let take = req["take"] as? Bool
  else { throw Problem.invalid }
  let parent = try mainHistory(app, title)
  let original = parent.scroll
  var moved = false
  defer { if moved, let original { try? parent.move(original) } }
  var chosen: Bubble?
  for i in 0..<35 {
    try ensureActive()
    if NSWorkspace.shared.frontmostApplication?.processIdentifier != pid { throw Problem.changed }
    let now = try mainHistory(app, title)
    guard CFEqual(parent.table, now.table) else { throw Problem.changed }
    let rows = try parent.rows()
    let matches = rows.filter { $0.hint == expected && $0.ordinal == ordinal }
    if matches.count == 1 {
      chosen = matches[0]
      break
    }
    if ordinal < 0 || i == 34 || parent.scroll == nil || rows.isEmpty { break }
    let current = parent.scroll ?? 0
    let amount = max(
      0.005, min(0.25, frame(parent.area).height / max(1, frame(parent.table).height) * 0.7))
    let next =
      ordinal < (rows.first?.ordinal ?? 0) ? max(0, current - amount) : min(1, current + amount)
    if current == next { break }
    try parent.move(next)
    moved = true
  }
  guard let chosen else { throw Problem.changed }
  if chosen.title == nil {
    return ["items": [try attachment(chosen, allowDownload: take)], "complete": true]
  }
  let detail = try openCard(chosen, in: parent, app: app, pid: pid)
  defer { closeDetail(detail) }
  var parts: [Int: Object] = [:]
  var fingerprints: [Int: String] = [:]
  var complete = false
  var missing = 0
  var lastPage: [Int] = []
  if let p = detail.scroll, p > 0 { try detail.move(0) }
  for _ in 0..<45 {
    try ensureActive()
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
      transcript(detail.window, title: chosen.title!) != nil
    else { throw Problem.changed }
    var rows = try detail.rows()
    for _ in 0..<5 {
      guard
        rows.contains(where: {
          $0.hint == nil && frame($0.row).height > 75
            && !$0.nodes.contains(where: { role($0) == "AXTextArea" })
        })
      else { break }
      try ensureActive()
      Thread.sleep(forTimeInterval: 0.25)
      rows = try detail.rows()
    }
    if rows.isEmpty {
      Thread.sleep(forTimeInterval: 0.18)
      continue
    }
    let ords = rows.map(\.ordinal)
    if !lastPage.isEmpty && !ords.contains(where: lastPage.contains) { missing += 1 }
    if ords == lastPage { break }
    lastPage = ords
    for bubble in rows {
      let key = bubble.ordinal
      let fingerprint = bubble.hint ?? bubble.names.joined(separator: " ")
      if let previous = fingerprints[key] {
        guard previous == fingerprint else { throw Problem.partial }
        continue
      }
      fingerprints[key] = fingerprint
      let sender = bubble.names.first(where: { $0.contains("@微信") })
      let time = bubble.names.first(where: {
        $0.range(of: #"\d{1,2}:\d{2}"#, options: .regularExpression) != nil
      })
      if bubble.title != nil {
        missing += 1
        continue
      }
      var item: Object
      if bubble.hint != nil {
        item = try attachment(bubble, allowDownload: take)
      } else if let text = bubble.nodes.first(where: {
        role($0) == "AXTextArea" && !writable($0) && !value($0).isEmpty
      }) {
        item = ["ordinal": key, "state": "text", "content": String(value(text).prefix(4000))]
      } else {
        if frame(bubble.row).height > 75 {
          item = ["ordinal": key, "state": "notLoaded", "hint": "[attachment:image]"]
        } else {
          continue
        }
      }
      item["sender"] = sender ?? ""
      item["time"] = time ?? ""
      parts[key] = item
    }
    guard let p = detail.scroll, p < 0.999 else {
      complete = true
      break
    }
    let step = max(
      0.01, min(0.5, frame(detail.area).height / max(frame(detail.table).height, 1) * 0.75))
    do { try detail.move(min(1, p + step)) } catch { break }
  }
  let expectedImages = chosen.names.map { $0.components(separatedBy: "[图片]").count - 1 }.max() ?? 0
  let count = parts.values.filter { ($0["hint"] as? String) == "[attachment:image]" }.count
  return [
    "items": parts.keys.sorted().compactMap { parts[$0] },
    "complete": complete && missing == 0 && count >= expectedImages && !parts.isEmpty,
    "expectedImages": expectedImages,
  ]
}

func ensureActive() throws {
  guard NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.tencent.WeWorkMac",
    let flag = ProcessInfo.processInfo.environment["WCG_FETCH_LEASE"],
    FileManager.default.fileExists(atPath: flag)
  else { throw Problem.changed }
}
