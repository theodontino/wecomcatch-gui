import AppKit
import WCGAX

// Do not use screenshots or read arbitrary new cache files as the original picture.
// A context action must belong to the image itself. Never fall back to a menu index.
func imagePNG(_ bytes: Data) -> Data? {
  guard bytes.count <= 32 * 1024 * 1024,
    let source = CGImageSourceCreateWithData(bytes as CFData, nil),
    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
    let w = props[kCGImagePropertyPixelWidth] as? Int,
    let h = props[kCGImagePropertyPixelHeight] as? Int,
    w >= 32, h >= 32, w <= 32_000_000 / h,
    let cg = CGImageSourceCreateImageAtIndex(source, 0, nil),
    let png = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:]),
    png.count <= 16 * 1024 * 1024
  else { return nil }
  return png
}

func imageContent(_ node: AX) -> Data? {
  if let raw = attr(node, kAXValueAttribute) as? Data, let png = imagePNG(raw) { return png }
  guard actions(node).contains("AXShowMenu") else { return nil }
  let pb = NSPasteboard.general
  let version = pb.changeCount
  // Decline to replace rich or sensitive clipboard items that cannot be safely restored.
  let previous = pb.pasteboardItems ?? []
  guard previous.isEmpty else { return nil }
  guard AXUIElementPerformAction(node, kAXShowMenuAction as CFString) == .success else {
    return nil
  }
  Thread.sleep(forTimeInterval: 0.15)
  let menus = children(node).filter { role($0) == "AXMenu" }
  guard menus.count == 1, let menu = menus.first else { return nil }
  defer {
    if actions(menu).contains("AXCancel") { AXUIElementPerformAction(menu, "AXCancel" as CFString) }
  }
  let copy = children(menu).filter {
    role($0) == "AXMenuItem" && string($0, kAXTitleAttribute) == "复制图片"
  }
  guard copy.count == 1, pb.changeCount == version,
    AXUIElementPerformAction(copy[0], kAXPressAction as CFString) == .success
  else { return nil }
  for _ in 0..<10 {
    Thread.sleep(forTimeInterval: 0.08)
    if pb.changeCount != version {
      let current = pb.changeCount
      guard let data = pb.data(forType: .png) ?? pb.data(forType: .tiff),
        current == pb.changeCount, let png = imagePNG(data), current == pb.changeCount
      else { return nil }
      pb.clearContents()
      return png
    }
  }
  return nil
}
