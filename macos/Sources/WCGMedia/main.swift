import Foundation
import ImageIO
import PDFKit
import Vision

// A worker lives for one scan. Release temporary Vision objects between images.
struct Output: Encodable {
    var text = ""
    var feature: Data?
    var partial = false
}

func inspect(_ url: URL) -> Output {
    var output = Output()
    if url.pathExtension.lowercased() == "pdf" {
        guard let pdf = PDFDocument(url: url), !pdf.isLocked else {
            return Output(partial: true)
        }
        // Text layer only. Avoid rendering or OCR of whole scans.
        let count = min(pdf.pageCount, 100)
        output.partial = pdf.pageCount > count
        for page in 0..<count {
            let text = pdf.page(at: page)?.string ?? ""
            if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { output.partial = true }
            output.text += String(text.prefix(100_001)) + "\n"
            if output.text.count > 100_000 {
                output.text = String(output.text.prefix(100_000))
                output.partial = true
                break
            }
        }
        return output
    }
    let opts: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: 1600
    ]
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateThumbnailAtIndex(source, 0, opts as CFDictionary)
    else { return Output(partial: true) }
    let handler = VNImageRequestHandler(cgImage: image)
    let vision = VNGenerateImageFeaturePrintRequest()
    vision.revision = VNGenerateImageFeaturePrintRequestRevision2
    do {
        try handler.perform([vision])
        if let vector = vision.results?.first, vector.elementType == .float,
           vector.elementCount == 768 {
            output.feature = vector.data
        } else { output.partial = true }
    } catch { output.partial = true }
    let ocr = VNRecognizeTextRequest()
    ocr.recognitionLanguages = ["zh-Hans", "en-US"]
    ocr.recognitionLevel = .accurate
    ocr.usesLanguageCorrection = false
    do {
        try handler.perform([ocr])
        let lines = ocr.results?.compactMap { $0.topCandidates(1).first?.string } ?? []
        output.text = String(lines.joined(separator: "\n").prefix(100_000))
    } catch { output.partial = true }
    return output
}

while let line = readLine() {
    autoreleasepool {
        guard let request = try? JSONDecoder().decode(String.self, from: Data(line.utf8)),
              var data = try? JSONEncoder().encode(inspect(URL(fileURLWithPath: request)))
        else { exit(2) }
        data.append(10)
        FileHandle.standardOutput.write(data)
    }
}
