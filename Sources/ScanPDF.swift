import CoreGraphics
import Foundation
import ImageIO

enum ScanPDF {
    // Match the saved image, including unlocked manual crops, without stretching it.
    static func encode(_ jpeg: Data) throws -> Data {
        let data = NSMutableData()
        guard let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
              let consumer = CGDataConsumer(data: data) else {
            throw ScanProcessing.failure(L("无法读取 PDF 页面"))
        }
        let scale = (297 * 72 / 25.4) / CGFloat(max(image.width, image.height))
        var bounds = CGRect(x: 0, y: 0, width: CGFloat(image.width) * scale, height: CGFloat(image.height) * scale)
        guard let context = CGContext(consumer: consumer, mediaBox: &bounds, nil) else {
            throw ScanProcessing.failure(L("无法生成 PDF"))
        }
        context.beginPDFPage(nil)
        context.draw(image, in: bounds)
        context.endPDFPage()
        context.closePDF()
        return data as Data
    }
}
