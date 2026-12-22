import Foundation
import CoreImage
import CoreVideo
import Darwin

struct BookConfig: Sendable {
    let rotation: Int
    let layout: String
    let mode: String
}

struct BookRegion: Decodable, Sendable {
    let id: String?
    let outline: [[CGFloat]]
}

struct BookEvent: Decodable, Sendable {
    let type: String
    var id: String?
    var scene: Int?
    var side: Int?
    var regions: [BookRegion]?
    var outline: [[CGFloat]]?
    var replaced: Bool?
    var message: String?
    var pending: Int?
    var raw: String?
}

/// One private pipe per book. Only one frame is retained until the preview
/// worker acknowledges it, so the camera delegate can always return immediately.
final class BookPipe: @unchecked Sendable {
    typealias Handler = @Sendable (BookEvent) -> Void
    private let process = Process()
    private let send = DispatchQueue(label: "scan.book.send", qos: .userInitiated)
    private let lock = NSLock()
    private var readyForFrame = true
    private var previous: TimeInterval = 0
    private let handle: Handler
    private let input: FileHandle
    private let context = CIContext(options: [.cacheIntermediates: false])
    private struct Sample: @unchecked Sendable { let buffer: CVPixelBuffer }

    init(executable: URL, folder: URL, handle: @escaping Handler) throws {
        self.handle = handle
        let incoming = Pipe(), outgoing = Pipe()
        input = incoming.fileHandleForWriting
        _ = fcntl(input.fileDescriptor, F_SETNOSIGPIPE, 1)
        process.executableURL = executable
        process.arguments = ["--book", folder.path]
        process.standardInput = incoming
        process.standardOutput = outgoing
        process.standardError = FileHandle.nullDevice
        var env = ProcessInfo.processInfo.environment
        env["SCANNER_LANG"] = scannerLanguage
        env["HF_HUB_OFFLINE"] = "1"
        env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        process.environment = env
        try process.run()
        let output = outgoing.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var bytes = Data()
            let decoder = JSONDecoder()
            while true {
                let chunk = output.availableData
                if chunk.isEmpty { break }
                bytes.append(chunk)
                while let end = bytes.firstIndex(of: 10) {
                    let line = bytes[..<end]
                    if let event = try? decoder.decode(BookEvent.self, from: line) {
                        if event.type == "preview" { self?.releaseFrame() }
                        handle(event)
                    }
                    bytes.removeSubrange(...end)
                }
            }
            handle(BookEvent(type: "exited"))
        }
    }

    private func releaseFrame() { lock.withLock { readyForFrame = true } }

    func offer(_ buffer: CVPixelBuffer, focusing: Bool, config: BookConfig) {
        let now = ProcessInfo.processInfo.systemUptime
        let allowed = lock.withLock {
            guard readyForFrame, now - previous >= 0.115 else { return false }
            readyForFrame = false
            previous = now
            return true
        }
        guard allowed else { return }
        let frame = Sample(buffer: buffer)
        send.async { [self] in
            autoreleasepool {
                let source = CIImage(cvPixelBuffer: frame.buffer)
                let edge = max(source.extent.width, source.extent.height)
                guard let data = context.jpegRepresentation(of: source, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
                    options: [CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.96]) else {
                    releaseFrame()
                    handle(BookEvent(type: "error", message: L("无法编码摄像头画面")))
                    return
                }
                write(["cmd": "frame", "time": now, "size": data.count, "focus": focusing,
                       "rotation": config.rotation, "layout": config.layout, "longest": Int(edge),
                       "mode": config.mode], data: data)
            }
        }
    }

    func command(_ cmd: String, id: String = "", side: Int = 0) {
        send.async { [self] in
            write(["cmd": cmd, "id": id, "side": side])
            if cmd == "close" { try? input.close() }
        }
    }

    private func write(_ header: [String: Any], data: Data? = nil) {
        do {
            var line = try JSONSerialization.data(withJSONObject: header)
            line.append(10)
            try input.write(contentsOf: line)
            if let data { try input.write(contentsOf: data) }
        } catch {
            releaseFrame()
            handle(BookEvent(type: "error", message: L("连扫组件连接中断")))
        }
    }
}
