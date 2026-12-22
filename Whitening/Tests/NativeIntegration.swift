import Foundation
import AppKit
import ImageIO

@main struct NativeIntegration {
    static func main() throws {
        let args = CommandLine.arguments
        let data = try Data(contentsOf: URL(fileURLWithPath: args[1]))
        let white = try Data(contentsOf: URL(fileURLWithPath: args[2]))
        let controls = ["brightness": 55]
        let ref = WhiteningReference(deviceID: "test", width: 384, height: 256, jpeg: white,
            coverage: [0,0,1,1], controls: controls, createdAt: Date())
        let selection = ManualCrop(rect: CGRect(x: 0.25, y: 0.25, width: 0.5, height: 0.5))
        for method in ["estimated", "reference", "smart"] {
            let options = WhiteningOptions(method: method, strength: 0.5, tone: "soft", reference: ref, controls: controls)
            let result = try ScanProcessing.process(data, rotation: 1, crop: true, enhancement: "none",
                cropAlgorithm: .manual, manualCrop: selection, manualA4: false, whitening: options)
            let src = CGImageSourceCreateWithData(result.data as CFData, nil)!
            let image = CGImageSourceCreateImageAtIndex(src, 0, nil)!
            precondition(image.width == 128 && image.height == 192, "Crop dimensions changed")
            precondition(!result.warning)
            print("PASS native \(method): \(image.width)x\(image.height)")
        }
        let triangle = FreehandSelection(points: [.init(x: 0.25,y: 0.25), .init(x: 0.75,y: 0.25), .init(x: 0.25,y: 0.75)])!
        let options = WhiteningOptions(method: "estimated", strength: 0.5, tone: "soft", reference: nil, controls: controls)
        let result = try ScanProcessing.process(data, rotation: 0, crop: true, enhancement: "none",
            cropAlgorithm: .freehand, freehandSelection: triangle, whitening: options)
        let src = CGImageSourceCreateWithData(result.data as CFData, nil)!
        let image = CGImageSourceCreateImageAtIndex(src, 0, nil)!
        precondition(image.width == 192 && image.height == 128)
        print("PASS native freehand: \(image.width)x\(image.height)")
        if args.count == 5 {
            let photo = try Data(contentsOf: URL(fileURLWithPath: args[3]))
            let smart = WhiteningOptions(method: "smart", strength: 1, tone: "strong", reference: nil, controls: [:])
            let result = try ScanProcessing.process(photo, rotation: 0, crop: true, enhancement: "smartPage",
                deskew: true, cropAlgorithm: .automatic, whitening: smart)
            let dst = URL(fileURLWithPath: args[4])
            try result.data.write(to: dst.appendingPathExtension("jpg"))
            let pdf = try ScanPDF.encode(result.data)
            try pdf.write(to: dst.appendingPathExtension("pdf"))
            let doc = CGPDFDocument(CGDataProvider(data: pdf as CFData)!)!
            let box = doc.page(at: 1)!.getBoxRect(.mediaBox)
            precondition(doc.numberOfPages == 1 && abs(box.height - 841.89) < 1 && abs(box.width - 595.28) < 1)
            print("PASS UVC 自动定向、展平、A4 PDF", result.message)
        }
        let bad = WhiteningOptions(method: "reference", strength: 0, tone: "soft", reference: ref, controls: ["brightness": 65])
        do {
            _ = try ScanProcessing.process(data, rotation: 0, crop: true, enhancement: "none", cropAlgorithm: .manual, manualCrop: selection, whitening: bad)
            fatalError("Camera setting mismatch was accepted")
        } catch { print("PASS changed settings rejected") }
    }
}
