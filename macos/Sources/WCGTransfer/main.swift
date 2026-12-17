import AppKit
import CryptoKit
import WCGAX

enum Problem: String, Error {
  case invalid, unavailable, permission, changed, ambiguous, unsupported, expired, notLoaded,
    partial, pasteFailed
}

func publish(_ request: Object, mode: String) throws -> Object {
  guard let files = request["items"] as? [Object], (1...20).contains(files.count) else {
    throw Problem.invalid
  }
  var urls: [URL] = []
  var size = 0
  for item in files {
    guard let path = item["path"] as? String, path.hasPrefix("/"),
      let digest = item["digest"] as? String
    else { throw Problem.invalid }
    let url = URL(fileURLWithPath: path)
    let info = try url.resourceValues(forKeys: [
      .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey,
    ])
    guard info.isRegularFile == true, info.isSymbolicLink != true, let length = info.fileSize else {
      throw Problem.invalid
    }
    size += length
    guard size <= 256 * 1024 * 1024 else { throw Problem.invalid }
    let data = try Data(contentsOf: url, options: .mappedIfSafe)
    guard SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == digest else {
      throw Problem.changed
    }
    urls.append(url)
  }
  let isolated = ProcessInfo.processInfo.environment["WECOMCATCH_TEST_ISOLATION"] == "1"
  if mode == "reveal" {
    guard !isolated else { throw Problem.unavailable }
    NSWorkspace.shared.activateFileViewerSelecting(urls)
    return ["state": "reveal_requested", "count": urls.count]
  }
  let board = isolated ? NSPasteboard.withUniqueName() : .general
  defer { if isolated { board.releaseGlobally() } }
  let objects: [NSPasteboardWriting]
  if mode == "copy-image" {
    guard urls.count == 1, let source = CGImageSourceCreateWithURL(urls[0] as CFURL, nil),
      let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
      let w = props[kCGImagePropertyPixelWidth] as? Int,
      let h = props[kCGImagePropertyPixelHeight] as? Int,
      w > 0, h > 0, w <= 40_000_000 / h,
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
      let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    else { throw Problem.invalid }
    let item = NSPasteboardItem()
    guard item.setData(png, forType: .png) else { throw Problem.invalid }
    objects = [item]
  } else {
    objects = urls.map { $0 as NSURL }
  }
  board.clearContents()
  guard board.writeObjects(objects) else { throw Problem.pasteFailed }
  if mode == "copy" {
    guard
      let check = board.readObjects(
        forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
      check.map(\.path) == urls.map(\.path)
    else { throw Problem.pasteFailed }
  } else if board.data(forType: .png) == nil {
    throw Problem.pasteFailed
  }
  return ["state": "copied", "count": urls.count, "isolated": isolated]
}

func run() throws -> Object {
  let input = FileHandle.standardInput.readDataToEndOfFile()
  guard let request = try JSONSerialization.jsonObject(with: input) as? Object,
    let mode = request["op"] as? String
  else { throw Problem.invalid }
  if ["copy", "copy-image", "reveal"].contains(mode) { return try publish(request, mode: mode) }
  return try receive(request, mode: mode)
}

var response: Object
do { response = try run() } catch let e as Problem { response = ["error": e.rawValue] } catch {
  response = ["error": "unavailable"]
}
if let data = try? JSONSerialization.data(withJSONObject: response) {
  FileHandle.standardOutput.write(data)
}
