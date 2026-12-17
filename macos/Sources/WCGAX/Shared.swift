import AppKit
import ApplicationServices
import CryptoKit

public typealias AX = AXUIElement
public typealias Object = [String: Any]

public func attr(_ node: AX, _ key: String) -> CFTypeRef? {
  var value: CFTypeRef?
  guard AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success else { return nil }
  return value
}

public func string(_ node: AX, _ key: String) -> String {
  (attr(node, key) as? String) ?? ""
}

public func role(_ node: AX) -> String { string(node, kAXRoleAttribute) }
public func ident(_ node: AX) -> String { string(node, kAXIdentifierAttribute) }
public func value(_ node: AX) -> String { string(node, kAXValueAttribute) }
public func children(_ node: AX) -> [AX] { (attr(node, kAXChildrenAttribute) as? [AX]) ?? [] }
public func writable(_ node: AX) -> Bool {
  var settable: DarwinBoolean = false
  return AXUIElementIsAttributeSettable(node, kAXValueAttribute as CFString, &settable) == .success
    && settable.boolValue
}

public func hash(_ text: String) -> String {
  SHA256.hash(data: Data(text.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
}

public func walk(_ root: AX, depth: Int, stopAt: Set<String> = []) -> [AX] {
  guard depth > 0, !stopAt.contains(role(root)) else { return [root] }
  return [root] + children(root).prefix(1200).flatMap { walk($0, depth: depth - 1, stopAt: stopAt) }
}

public func frame(_ node: AX) -> CGRect {
  var point = CGPoint.zero
  var size = CGSize.zero
  if let p = attr(node, kAXPositionAttribute), CFGetTypeID(p) == AXValueGetTypeID() {
    AXValueGetValue(p as! AXValue, .cgPoint, &point)
  }
  if let s = attr(node, kAXSizeAttribute), CFGetTypeID(s) == AXValueGetTypeID() {
    AXValueGetValue(s as! AXValue, .cgSize, &size)
  }
  return CGRect(origin: point, size: size)
}

/// An unlabelled image is a candidate only when it occupies a message bubble
/// directly beside one avatar. Icons and account decorations are not content.
public func imageBubbleAvatar(_ image: CGRect, table: CGRect, icons: [CGRect]) -> CGRect? {
  guard image.width >= 76, image.height >= 76, image.width <= table.width - 96,
    table.contains(image) else { return nil }
  let matches = icons.filter { avatar in
    guard (24...42).contains(avatar.width), abs(avatar.height - avatar.width) < 3,
      abs(avatar.minY - image.minY) <= 36 else { return false }
    return (avatar.midX <= table.minX + 80 && (0...36).contains(image.minX - avatar.maxX))
      || (avatar.midX >= table.maxX - 80 && (0...36).contains(avatar.minX - image.maxX))
  }
  return matches.count == 1 ? matches[0] : nil
}

/// Flat chat tables can enumerate the separator after the text it labels.
/// Match by vertical position, ignoring offscreen elements with empty frames.
public func precedingTimeLabel(_ row: CGRect, separators: [(CGRect, String)]) -> String {
  guard !row.isEmpty else { return "" }
  var closest = -CGFloat.infinity
  var label = ""
  for (frame, value) in separators where !frame.isEmpty && frame.maxY <= row.minY + 2 {
    if frame.maxY > closest {
      closest = frame.maxY
      label = value
    } else if frame.maxY == closest && label != value {
      label = ""
    }
  }
  return label
}
