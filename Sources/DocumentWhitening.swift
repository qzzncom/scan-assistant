import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

struct WhiteningOptions: Sendable {
    var method: String
    var strength: Double
    var tone: String
    var reference: WhiteningReference?
    var controls: [String: Int]
    var automatic = false
    var manual = false
    var manualA4: A4CropOrientation?
    var flatten = false
}

struct WhiteningReference: Codable, Sendable {
    let deviceID: String
    let width: Int
    let height: Int
    let jpeg: Data
    let coverage: [Double] // raw image, top-left origin, normalized
    let controls: [String: Int]
    let createdAt: Date
    static var file: URL {
        FlatFieldReference.file.deletingLastPathComponent().appendingPathComponent("whitening-reference.json")
    }
    static func load(deviceID: String) -> Self? {
        guard let data = try? Data(contentsOf: file), let ref = try? JSONDecoder().decode(Self.self, from: data),
              ref.deviceID == deviceID else { return nil }
        return ref
    }
    func save() throws {
        try FileManager.default.createDirectory(at: Self.file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(self).write(to: Self.file, options: .atomic)
    }
    static func make(data: Data, deviceID: String, selection: ManualCrop?, controls: [String: Int]) throws -> Self {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else { throw ScanProcessing.failure(L("无法读取白纸")) }
        let area: CGRect
        if let selection { area = selection.rect }
        else if let q = try ScanProcessing.detect(image) {
            let left = max(q.topLeft.x, q.bottomLeft.x), right = min(q.topRight.x, q.bottomRight.x)
            let top = 1 - min(q.topLeft.y, q.topRight.y), bottom = 1 - max(q.bottomLeft.y, q.bottomRight.y)
            area = CGRect(x: left, y: top, width: right-left, height: bottom-top).insetBy(dx: 0.003, dy: 0.003)
        } else { throw ScanProcessing.failure(L("未识别到白纸，请选手动框选并将选框放在白纸内部后校准")) }
        guard area.width * CGFloat(image.width) >= 6, area.height * CGFloat(image.height) >= 6 else {
            throw ScanProcessing.failure(L("白纸校准范围太小"))
        }
        return Self(deviceID: deviceID, width: image.width, height: image.height, jpeg: data,
                    coverage: [area.minX, area.minY, area.width, area.height].map(Double.init), controls: controls, createdAt: Date())
    }
}

enum DocumentWhitening {
    struct Response: Decodable { let warnings: [String] }
    static func apply(_ image: CGImage, options: WhiteningOptions, target: ManualCrop? = nil, outline: FreehandSelection? = nil) throws -> (CGImage, [String]) {
        guard let root = Bundle.main.resourceURL else { throw ScanProcessing.failure(L("找不到净白组件")) }
        let executable = root.appendingPathComponent("WhiteningRuntime/whiten-helper")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else { throw ScanProcessing.failure(L("净白组件缺失，请重新安装应用")) }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("ScanWhitening-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: dir) }
        let input = dir.appendingPathComponent("input.png"), output = dir.appendingPathComponent("output.png")
        let result = dir.appendingPathComponent("result.json"), errorURL = dir.appendingPathComponent("error.txt")
        guard let destination = CGImageDestinationCreateWithURL(input as CFURL, UTType.png.identifier as CFString, 1, nil) else { throw ScanProcessing.failure(L("无法准备净白图片")) }
        CGImageDestinationAddImage(destination, image, nil)
        guard CGImageDestinationFinalize(destination) else { throw ScanProcessing.failure(L("无法写入净白图片")) }
        var job: [String: Any] = ["input": input.path, "output": output.path, "result": result.path,
            "method": options.method, "strength": min(1, max(0, options.strength)), "tone": options.tone]
        if options.method == "smart" {
            job["automatic"] = options.automatic
            job["manual"] = options.manual
            job["manualA4"] = options.manualA4?.rawValue
            job["flatten"] = options.flatten
        }
        if let outline { job["outline"] = outline.points.map { [Double($0.x), Double($0.y)] } }
        if options.method == "reference" {
            guard let ref = options.reference, let target else { throw ScanProcessing.failure(L("请先放入白纸，完成净白白纸校准")) }
            guard image.width == ref.width, image.height == ref.height else { throw ScanProcessing.failure(L("相机分辨率已变化，请重新白纸校准")) }
            for (key, value) in ref.controls where options.controls[key] != nil && options.controls[key] != value {
                throw ScanProcessing.failure(L("摄像头画面设置已变化，请重新白纸校准"))
            }
            let reference = dir.appendingPathComponent("reference.jpg")
            try ref.jpeg.write(to: reference)
            job["reference"] = reference.path; job["coverage"] = ref.coverage
            let r = target.rect
            job["target"] = [r.minX, r.minY, r.width, r.height].map(Double.init)
        }
        let jobURL = dir.appendingPathComponent("job.json")
        try JSONSerialization.data(withJSONObject: job).write(to: jobURL)
        FileManager.default.createFile(atPath: errorURL.path, contents: nil)
        let err = try FileHandle(forWritingTo: errorURL)
        defer { try? err.close() }
        let process = Process(); process.executableURL = executable; process.arguments = [jobURL.path]
        process.environment = ProcessInfo.processInfo.environment.merging(["SCANNER_LANG": scannerLanguage]) { _, language in language }
        process.standardOutput = FileHandle.nullDevice; process.standardError = err
        let done = DispatchSemaphore(value: 0); process.terminationHandler = { _ in done.signal() }
        try process.run()
        if done.wait(timeout: .now() + 60) == .timedOut {
            process.terminate()
            if done.wait(timeout: .now() + 2) == .timedOut { kill(process.processIdentifier, SIGKILL); process.waitUntilExit() }
            throw ScanProcessing.failure(L("净白处理超时，原片仍保留"))
        }
        guard process.terminationStatus == 0 else {
            let detail = (try? String(contentsOf: errorURL, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            throw ScanProcessing.failure(detail.isEmpty ? L("净白处理失败") : String(detail.prefix(500)))
        }
        guard let source = CGImageSourceCreateWithURL(output as CFURL, nil),
              let rendered = CGImageSourceCreateImageAtIndex(source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
              (options.method == "smart" && (options.automatic || options.manual) && outline == nil) ||
              (rendered.width == image.width && rendered.height == image.height) else { throw ScanProcessing.failure(L("净白输出尺寸不正确")) }
        let response = try JSONDecoder().decode(Response.self, from: Data(contentsOf: result))
        return (rendered, response.warnings)
    }
}
