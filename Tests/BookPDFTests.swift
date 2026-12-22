// swiftc -parse-as-library Sources/BookPDF.swift Tests/BookPDFTests.swift -o .build/test-pdf
// .build/test-pdf [optional-camera-sample.jpg]
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import PDFKit

@main struct BookPDFTests {
    private static func check(_ ok: Bool, _ message: String) throws {
        guard ok else { throw NSError(domain: "BookPDFTests", code: 1,
                                     userInfo: [NSLocalizedDescriptionKey: message]) }
    }

    private static func fixture(_ file: URL, text: String, y: CGFloat, orientation: Int = 1) throws {
        let context = CGContext(data: nil, width: 1600, height: 1000, bitsPerComponent: 8,
                                bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        context.setFillColor(gray: 1, alpha: 1)
        context.fill(CGRect(x: 0, y: 0, width: 1600, height: 1000))
        let family = CTFontCreateWithName("PingFangSC-Regular" as CFString, 72, nil)
        let line = CTLineCreateWithAttributedString(NSAttributedString(
            string: text, attributes: [NSAttributedString.Key(kCTFontAttributeName as String): family]))
        context.setFillColor(gray: 0, alpha: 1)
        context.textPosition = CGPoint(x: 160, y: y)
        CTLineDraw(line, context)
        let sink = CGImageDestinationCreateWithURL(file as CFURL, "public.jpeg" as CFString, 1, nil)!
        CGImageDestinationAddImage(sink, context.makeImage()!,
                                    [kCGImagePropertyOrientation: orientation] as CFDictionary)
        try check(CGImageDestinationFinalize(sink), "Fixture creation")
    }

    private static func verify(_ query: String, _ doc: PDFDocument, page: Int, expectedY: CGFloat) throws {
        guard let match = doc.findString(query, withOptions: .caseInsensitive).first,
              let found = match.pages.first, doc.index(for: found) == page else {
            throw NSError(domain: "BookPDFTests", code: 2, userInfo: [
                NSLocalizedDescriptionKey: "Search failed for \(query) on page \(page + 1)"])
        }
        let frame = found.bounds(for: .mediaBox)
        let pos = match.bounds(for: found)
        try check(abs(pos.midY / frame.height - expectedY) < 0.06 && pos.minX / frame.width < 0.2,
                  "Text position drift for \(query)")
        try check(match.string?.lowercased().contains(query.lowercased()) == true, "Copy \(query)")
    }

    static func main() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("BookPDFTests-" + UUID().uuidString)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }

        let a = dir.appendingPathComponent("02.jpg")
        let b = dir.appendingPathComponent("01.jpg")
        let blank = dir.appendingPathComponent("03.jpg")
        let url = dir.appendingPathComponent("book.pdf")
        try fixture(a, text: "南京长江大桥", y: 730)
        try fixture(b, text: "River and Mountain", y: 160)
        try fixture(blank, text: "", y: 0, orientation: 6)
        let old = Data("keep".utf8)
        try old.write(to: url)
        for inputs in [[], [blank, dir.appendingPathComponent("missing.jpg")]] {
            var rejected = false
            do { try BookPDF.export(pages: inputs, to: url) { _, _ in } }
            catch { rejected = true }
            try check(rejected, "Invalid input accepted")
            try check(try Data(contentsOf: url) == old, "Existing file overwritten on failure")
            try check(try fm.contentsOfDirectory(atPath: dir.path).count == 4, "Temporary PDF left behind")
        }
        print("PASS failure preserves existing file")

        var files = [a, b, blank]
        if let sample = CommandLine.arguments.dropFirst().first {
            files.append(URL(fileURLWithPath: sample))
        }
        let count = try BookPDF.export(pages: files, to: url) { index, total in
            print("Progress \(index)/\(total)")
        }
        let pdf = PDFDocument(url: url)!
        try check(pdf.pageCount == files.count && count == files.count - 1, "Wrong page or OCR count. Run outside sandbox with local Vision available.")
        try verify("南京", pdf, page: 0, expectedY: 0.76)
        try verify("River", pdf, page: 1, expectedY: 0.19)
        let rotated = pdf.page(at: 2)!.bounds(for: .mediaBox)
        try check(abs(rotated.width / rotated.height - 0.625) < 0.001, "EXIF orientation")
        if files.count == 4 {
            let sample = pdf.page(at: 3)!
            try check((sample.string?.count ?? 0) > 10, "No text on camera sample")
            print("PASS camera sample \(sample.string!.count) characters")
        }
        print("PASS page order, Chinese and English search, copying, coordinates, blank page, EXIF")
    }
}
