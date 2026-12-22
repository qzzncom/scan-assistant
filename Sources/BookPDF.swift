import CoreGraphics
import CoreText
import Foundation
import ImageIO
import Vision

/// Streams one full-resolution page at a time. Vision only creates a search layer.
enum BookPDF {
    private static func failure(_ message: String) -> NSError {
        NSError(domain: "BookPDF", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
    }

    @discardableResult
    static func export(pages: [URL], to url: URL,
                       progress: @escaping @Sendable (Int, Int) -> Void) throws -> Int {
        guard !pages.isEmpty else { throw failure(L("请先扫描页面")) }
        let fileManager = FileManager.default
        let temporary = url.deletingLastPathComponent()
            .appendingPathComponent(".scan-\(UUID().uuidString).pdf")
        defer { try? fileManager.removeItem(at: temporary) }
        guard let context = CGContext(temporary as CFURL, mediaBox: nil, nil) else {
            throw failure(L("无法创建 PDF，请检查保存位置"))
        }
        var searchable = 0
        do {
            defer { context.closePDF() }
            for (index, page) in pages.enumerated() {
                try Task.checkCancellation()
                let hasText = try autoreleasepool {
                    guard let image = load(page) else { throw failure(L("无法读取第 {0} 页", index + 1)) }
                    return write(image, in: context)
                }
                if hasText { searchable += 1 }
                progress(index + 1, pages.count)
            }
        }
        guard let document = CGPDFDocument(temporary as CFURL),
              document.numberOfPages == pages.count, document.page(at: pages.count) != nil else {
            throw failure(L("PDF 写入不完整，请检查可用空间"))
        }
        try Task.checkCancellation()
        if fileManager.fileExists(atPath: url.path) {
            _ = try fileManager.replaceItemAt(url, withItemAt: temporary)
        } else {
            try fileManager.moveItem(at: temporary, to: url)
        }
        return searchable
    }

    private static func load(_ url: URL) -> CGImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        else { return nil }
        let orientation = properties[kCGImagePropertyOrientation] as? Int ?? 1
        if orientation == 1 { return CGImageSourceCreateImageAtIndex(source, 0, nil) }
        // Use the full source dimensions, never an embedded EXIF preview.
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }

    private static func write(_ image: CGImage, in context: CGContext) -> Bool {
        let scale = (297 * 72 / 25.4) / CGFloat(max(image.width, image.height))
        let bounds = CGRect(x: 0, y: 0, width: CGFloat(image.width) * scale,
                            height: CGFloat(image.height) * scale)
        let box = withUnsafeBytes(of: bounds) { Data($0) }
        context.beginPDFPage([kCGPDFContextMediaBox: box] as CFDictionary)
        defer { context.endPDFPage() }
        context.draw(image, in: bounds)

        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        request.usesLanguageCorrection = false
        request.minimumTextHeight = 0.003
        do {
            try VNImageRequestHandler(cgImage: image).perform([request])
        } catch {
            // Preserve every page even on devices where OCR isn't available.
            return false
        }
        let font = CTFontCreateWithName("PingFangSC-Regular" as CFString, 16, nil)
        let attributes: [NSAttributedString.Key: Any] = [
            NSAttributedString.Key(kCTFontAttributeName as String): font,
            NSAttributedString.Key(kCTLigatureAttributeName as String): 0
        ]
        var hasText = false
        for observation in request.results ?? [] {
            guard let text = observation.topCandidates(1).first?.string,
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { continue }
            let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes))
            let natural = CTLineGetBoundsWithOptions(line, [.useGlyphPathBounds])
            // Normalized Vision coordinates and unflipped PDF coordinates both start at bottom left.
            let target = observation.boundingBox.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
                .applying(CGAffineTransform(scaleX: bounds.width, y: bounds.height))
            guard !natural.isEmpty, !target.isEmpty else { continue }
            context.saveGState()
            context.translateBy(x: target.minX, y: target.minY)
            context.scaleBy(x: target.width / natural.width, y: target.height / natural.height)
            context.textMatrix = .identity
            context.textPosition = CGPoint(x: -natural.minX, y: -natural.minY)
            context.setTextDrawingMode(.invisible)
            CTLineDraw(line, context)
            context.restoreGState()
            hasText = true
        }
        return hasText
    }
}
