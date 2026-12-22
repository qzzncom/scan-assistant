// Offline AVFoundation-frame replay through the bundled worker. No camera or uploads.
import Foundation
import CoreVideo
import CoreImage
import ImageIO
import PDFKit

private final class Events: @unchecked Sendable {
    let ready = DispatchSemaphore(value: 0)
    let preview = DispatchSemaphore(value: 0)
    let pause = DispatchSemaphore(value: 0)
    let removed = DispatchSemaphore(value: 0)
    let complete = DispatchSemaphore(value: 0)
    let exited = DispatchSemaphore(value: 0)
    var pages: [String] = []
    var outlines = 0
    func receive(_ e: BookEvent) {
        switch e.type {
        case "ready": ready.signal()
        case "preview":
            if !(e.regions ?? []).isEmpty { outlines += 1 }
            preview.signal()
        case "page": pages.append(e.id!)
        case "paused": pause.signal()
        case "complete": complete.signal()
        case "removed": removed.signal()
        case "exited": exited.signal()
        default: break
        }
        if e.type != "preview" { print(e.type, e.message ?? "", e.id ?? "") }
    }
}

@main struct BookPipeTests {
    static func main() throws {
        let args = CommandLine.arguments
        let app = URL(fileURLWithPath: args[1])
        let root = URL(fileURLWithPath: args[3])
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        let events = Events()
        let pipe = try BookPipe(executable: app.appendingPathComponent("Contents/Resources/WhiteningRuntime/whiten-helper"),
            folder: root) { events.receive($0) }
        let input = CIImage(contentsOf: URL(fileURLWithPath: args[2]))!
        var buffer: CVPixelBuffer?
        CVPixelBufferCreate(nil, Int(input.extent.width), Int(input.extent.height),
            kCVPixelFormatType_32BGRA, [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &buffer)
        let context = CIContext()
        context.render(input, to: buffer!)
        func wait(_ s: DispatchSemaphore) {
            precondition(s.wait(timeout: .now()+45) == .success, "Pipe timeout")
        }
        let config = BookConfig(rotation: 3, layout: "auto", mode: "gray")
        func feed(_ count: Int, focusing: Bool = false) {
            for _ in 0..<count {
                pipe.offer(buffer!, focusing: focusing, config: config)
                wait(events.preview)
                Thread.sleep(forTimeInterval: 0.145)
            }
        }
        func scan() {
            feed(7)
            wait(events.complete)
            pipe.command("pause")
            wait(events.pause)
        }
        wait(events.ready)
        feed(5, focusing: true)
        pipe.command("pause")
        wait(events.pause)
        precondition(events.pages.isEmpty)
        scan()
        precondition(events.pages == ["0001"] && events.outlines > 1)
        scan()
        precondition(events.pages == ["0001"])
        pipe.command("rescan", id: "0001")
        scan()
        precondition(events.pages == ["0001", "0001"])
        let url = root.appendingPathComponent("0001.jpg")
        let pdf = root.appendingPathComponent("test.pdf")
        let count = try BookPDF.export(pages: [url, url], to: pdf) { _,_ in }
        let doc = PDFDocument(url: pdf)!
        precondition(doc.pageCount == 2 && count == 2)
        let text = doc.page(at: 0)?.string ?? ""
        print("searchable:", text.count, text.contains("南京"))
        precondition(text.contains("南京"))
        pipe.command("remove", id: "0001")
        wait(events.removed)
        precondition(!FileManager.default.fileExists(atPath: url.path))
        pipe.command("close")
        wait(events.exited)
        print("PASS camera frame -> worker -> page -> PDF -> remove")
    }
}
