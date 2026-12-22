import AVFoundation
import Combine
import CoreImage
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct DocumentCameraDeviceInfo: Identifiable, Sendable {
    let id: String
    let name: String
    let isExternal: Bool
}

@MainActor
final class DocumentCameraController: ObservableObject {
    let session: AVCaptureSession
    @Published private(set) var devices: [DocumentCameraDeviceInfo] = []
    @Published private(set) var selectedID = ""
    @Published private var statusText: () -> String = { "" }
    var status: String { statusText() }
    @Published private(set) var error = ""
    @Published private(set) var running = false
    @Published private(set) var capturing = false
    @Published private(set) var permissionDenied = false
    @Published private(set) var frameSize: CGSize?
    var resolutionLabel: String {
        guard let frameSize else { return "" }
        return "\(Int(frameSize.width)) × \(Int(frameSize.height))"
    }
    @Published private(set) var focusSupported = false
    @Published private(set) var focusEnabled = false
    @Published private(set) var focusChanging = false

    private let worker: DocumentCameraWorker
    private let preferences: UserDefaults
    private let authorizationStatus: () -> AVAuthorizationStatus
    private let requestAccess: @MainActor () async -> Bool
    private var permissionRequest: Task<Bool, Never>?
    private let rememberedKey = "documentCamera.lastDeviceID"
    private let focusKey = "documentCamera.continuousFocus"
    private var desiredFocus: Bool { preferences.object(forKey: focusKey) as? Bool ?? true }
    private var isOpen = false
    private var authorized = false
    private var isSuspended = false
    private var revision = UUID()
    private var captureRequest: DocumentCameraRequest?
    private var selectionRequest: DocumentCameraRequest?
    private var subscriptions = Set<AnyCancellable>()
    private var sessionSubscriptions = Set<AnyCancellable>()

    init(
        preferences: UserDefaults = .standard,
        authorizationStatus: @escaping () -> AVAuthorizationStatus = { AVCaptureDevice.authorizationStatus(for: .video) },
        requestAccess: @escaping @MainActor () async -> Bool = { await AVCaptureDevice.requestAccess(for: .video) }
    ) {
        let worker = DocumentCameraWorker()
        self.worker = worker
        self.session = worker.session
        self.preferences = preferences
        self.authorizationStatus = authorizationStatus
        self.requestAccess = requestAccess

        for event in [AVCaptureDevice.wasConnectedNotification, AVCaptureDevice.wasDisconnectedNotification] {
            NotificationCenter.default.publisher(for: event).sink { [weak self] _ in
                Task { @MainActor [weak self] in self?.refresh() }
            }.store(in: &subscriptions)
        }
    }

    func open() async {
        guard !isOpen || permissionDenied else { return }
        isOpen = true
        permissionDenied = false
        error = ""
        let openingRevision = revision
        statusText = { L("正在检查摄像头权限…") }
        let granted: Bool
        switch authorizationStatus() {
        case .authorized:
            granted = true
        case .notDetermined:
            if let permissionRequest {
                granted = await permissionRequest.value
            } else {
                let requestAccess = self.requestAccess
                let request = Task { @MainActor in await requestAccess() }
                permissionRequest = request
                granted = await request.value
                permissionRequest = nil
            }
        default:
            granted = false
        }
        guard isOpen, revision == openingRevision else { return }
        guard !Task.isCancelled else {
            close()
            return
        }
        authorized = granted
        permissionDenied = !granted
        guard granted else {
            statusText = { L("未获得摄像头权限") }
            error = L("请在系统设置的「隐私与安全性」→「摄像头」中允许访问，再重新检查权限。")
            return
        }

        refresh()
        if selectedID.isEmpty,
           let preferred = DocumentCameraPolicy.preferredExternal(in: devices, rememberedID: preferences.string(forKey: rememberedKey)) {
            selectDevice(preferred.id)
        }
    }

    func refresh() {
        guard isOpen, authorized else { return }
        devices = DocumentCameraWorker.availableDevices().map { device in
            DocumentCameraDeviceInfo(id: device.uniqueID, name: device.localizedName, isExternal: device.deviceType == .external)
        }.sorted { lhs, rhs in
            if lhs.isExternal != rhs.isExternal { return lhs.isExternal }
            let order = lhs.name.localizedStandardCompare(rhs.name)
            return order == .orderedSame ? lhs.id < rhs.id : order == .orderedAscending
        }
        if !selectedID.isEmpty, !devices.contains(where: { $0.id == selectedID }) {
            stopSelection()
            statusText = { L("摄像头已断开") }
            error = L("请重新连接高拍仪，然后选择设备。")
        } else if selectedID.isEmpty && error.isEmpty {
            statusText = devices.isEmpty ? { L("未发现摄像头") } : { L("请选择摄像头") }
        }
    }

    func selectDevice(_ id: String) {
        guard isOpen, authorized, let device = devices.first(where: { $0.id == id }) else { return }
        if selectedID == id, selectionRequest != nil { return }
        stopSelection()
        selectedID = id
        error = ""
        guard !isSuspended else {
            statusText = { L("摄像头已暂停") }
            return
        }
        statusText = { L("正在启动摄像头…") }
        let selectionRevision = revision
        let request = DocumentCameraRequest()
        selectionRequest = request
        worker.start(id: id, request: request, wantsFocus: desiredFocus) { [weak self] result in
            Task { @MainActor [weak self] in
                guard let self, self.isOpen, self.revision == selectionRevision else { return }
                switch result {
                case .success(let config):
                    self.running = true
                    self.frameSize = config.frameSize
                    self.focusSupported = config.focusSupported
                    self.focusEnabled = config.focusEnabled
                    self.statusText = { L("摄像头已就绪") }
                    self.observeSessionEvents(for: selectionRevision)
                    self.preferences.set(device.id, forKey: self.rememberedKey)
                case .failure(let failure):
                    self.selectionRequest = nil
                    self.sessionSubscriptions.removeAll()
                    self.selectedID = ""
                    self.statusText = { L("无法打开摄像头") }
                    self.error = failure.message
                }
            }
        }
    }

    func suspend() {
        guard isOpen, !isSuspended else { return }
        isSuspended = true
        let id = selectedID
        if !id.isEmpty {
            stopSelection()
            selectedID = id
            statusText = { L("摄像头已暂停") }
        }
    }

    func resume() {
        guard isOpen, isSuspended else { return }
        isSuspended = false
        refresh()
        if !selectedID.isEmpty {
            selectDevice(selectedID)
        }
    }

    func close() {
        isOpen = false
        authorized = false
        isSuspended = false
        stopSelection()
        devices = []
        statusText = { "" }
        error = ""
        permissionDenied = false
    }

    func setFocus(_ enabled: Bool) {
        guard running, focusSupported, !capturing, !focusChanging else { return }
        focusChanging = true
        let focusRevision = revision
        worker.setFocus(enabled) { [weak self] result in
            Task { @MainActor [weak self] in
                guard let self, self.isOpen, self.revision == focusRevision else { return }
                self.focusChanging = false
                switch result {
                case .success:
                    self.focusEnabled = enabled
                    self.preferences.set(enabled, forKey: self.focusKey)
                    self.error = ""
                case .failure(let failure): self.error = failure.message
                }
            }
        }
    }

    func setBookFeed(_ feed: (@Sendable (CVPixelBuffer, Bool) -> Void)?, after: @escaping @Sendable () -> Void = {}) {
        worker.setBookFeed(feed, after: after)
    }

    func capture() async -> HomeworkPhoto? {
        guard isOpen, running, !capturing, !Task.isCancelled else { return nil }
        let request = DocumentCameraRequest()
        captureRequest = request
        capturing = true
        error = ""
        let worker = self.worker
        let result = await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                worker.capture(request: request) { continuation.resume(returning: $0) }
            }
        } onCancel: {
            request.cancel()
            worker.cancelCapture(id: request.id)
        }

        guard captureRequest === request else { return nil }
        captureRequest = nil
        capturing = false
        guard !Task.isCancelled, let result else { return nil }
        switch result {
        case .success(let photo):
            return photo
        case .failure(let failure):
            error = failure.message
            return nil
        }
    }

    private func stopSelection() {
        revision = UUID()
        sessionSubscriptions.removeAll()
        selectionRequest?.cancel()
        selectionRequest = nil
        captureRequest?.cancel()
        captureRequest = nil
        selectedID = ""
        running = false
        capturing = false
        frameSize = nil
        focusSupported = false
        focusEnabled = false
        focusChanging = false
        worker.stop()
    }

    private func observeSessionEvents(for selectionRevision: UUID) {
        for event in [AVCaptureSession.runtimeErrorNotification, AVCaptureSession.wasInterruptedNotification] {
            NotificationCenter.default.publisher(for: event, object: session).sink { [weak self] _ in
                Task { @MainActor [weak self] in
                    guard let self, self.isOpen, self.revision == selectionRevision else { return }
                    self.stopSelection()
                    self.statusText = { L("摄像头已停止") }
                    self.error = L("摄像头连接中断，请检查连接后重新选择设备。")
                }
            }.store(in: &sessionSubscriptions)
        }
    }
}

enum DocumentCameraPolicy {
    static func preferredExternal(in devices: [DocumentCameraDeviceInfo], rememberedID: String?) -> DocumentCameraDeviceInfo? {
        devices.first { $0.isExternal && $0.id == rememberedID } ?? devices.first { $0.isExternal }
    }

    static func acceptsDimensions(_ size: CMVideoDimensions) -> Bool {
        size.width > 0 && size.height > 0 && Int64(size.width) * Int64(size.height) <= 12_000_000
    }

    static func preferredFormatIndex(dimensions: [CMVideoDimensions]) -> Int? {
        var best: (index: Int, pixels: Int64)?
        for (index, size) in dimensions.enumerated() where acceptsDimensions(size) {
            let pixels = Int64(size.width) * Int64(size.height)
            guard pixels > (best?.pixels ?? 0) else { continue }
            best = (index, pixels)
        }
        return best?.index
    }

    static func preferredFrameDuration(ranges: [(min: CMTime, max: CMTime)]) -> CMTime? {
        let ranges = ranges.filter { $0.min.isNumeric && $0.max.isNumeric && $0.min > .zero && $0.max >= $0.min }
        let target = CMTime(value: 1, timescale: 15)
        if ranges.contains(where: { $0.min <= target && target <= $0.max }) {
            return target
        }
        let slower = ranges.map(\.min).filter { $0 > target }.min()
        return slower ?? ranges.map(\.max).max()
    }

    static func preferredPixelFormat(available: [OSType]) -> OSType? {
        [kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
         kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
         kCVPixelFormatType_422YpCbCr8,
         kCVPixelFormatType_422YpCbCr8_yuvs,
         kCVPixelFormatType_32BGRA].first { available.contains($0) }
    }
}

private final class DocumentCameraRequest: @unchecked Sendable {
    let id = UUID()
    private let lock = NSLock()
    private var cancelled = false

    var isCancelled: Bool {
        lock.withLock { cancelled }
    }

    func cancel() {
        lock.withLock { cancelled = true }
    }
}

private struct DocumentCameraFailure: Error, Sendable {
    let message: String

    init(_ message: String) {
        self.message = message
    }
}

/// All capture session configuration and pending-frame state are confined to captureQueue.
private final class DocumentCameraWorker: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate, @unchecked Sendable {
    typealias CaptureResult = Result<HomeworkPhoto, DocumentCameraFailure>
    typealias CaptureCompletion = @Sendable (CaptureResult?) -> Void

    let session = AVCaptureSession()
    private let captureQueue = DispatchQueue(label: "zhiwei.document-camera.capture", qos: .userInitiated)
    private let encodingQueue = DispatchQueue(label: "zhiwei.document-camera.encode", qos: .userInitiated)
    private var pending: PendingCapture?
    private var configuredOutput: AVCaptureVideoDataOutput?
    private var expectedDimensions: CMVideoDimensions?
    private var focusDevice: AVCaptureDevice?
    private var focusEnabled = false
    private var bookFeed: (@Sendable (CVPixelBuffer, Bool) -> Void)?
    func setBookFeed(_ feed: (@Sendable (CVPixelBuffer, Bool) -> Void)?, after: @escaping @Sendable () -> Void = {}) {
        captureQueue.async { self.bookFeed = feed; after() }
    }
    private struct PendingCapture {
        let id: UUID
        let completion: CaptureCompletion
        var frameReceived = false
        var waitForFocus = false
        var focusStableSince: TimeInterval?
    }

    // The sample buffer's image is retained only for an explicitly requested capture.
    private struct CapturedFrame: @unchecked Sendable {
        let pixels: CVPixelBuffer
    }

    static func availableDevices() -> [AVCaptureDevice] {
        AVCaptureDevice.DiscoverySession(
            deviceTypes: [.external, .builtInWideAngleCamera],
            mediaType: .video,
            position: .unspecified
        ).devices
    }

    struct StartInfo: Sendable { let frameSize: CGSize; let focusSupported: Bool; let focusEnabled: Bool }
    func start(id: String, request: DocumentCameraRequest, wantsFocus: Bool, completion: @escaping @Sendable (Result<StartInfo, DocumentCameraFailure>) -> Void) {
        captureQueue.async {
            guard !request.isCancelled else { return }
            self.stopOnQueue()
            do {
                let device = try self.configure(id: id)
                guard !request.isCancelled else {
                    self.stopOnQueue()
                    return
                }
                let configuredSize = CMVideoFormatDescriptionGetDimensions(device.activeFormat.formatDescription)
                guard DocumentCameraPolicy.acceptsDimensions(configuredSize) else {
                    throw DocumentCameraFailure(L("摄像头没有可用的 1200 万像素以内视频模式。"))
                }
                self.session.startRunning()
                guard !request.isCancelled else {
                    self.stopOnQueue()
                    return
                }
                guard self.session.isRunning else {
                    throw DocumentCameraFailure(L("无法启动摄像头，请检查连接或关闭其他正在使用摄像头的应用。"))
                }
                let size = CMVideoFormatDescriptionGetDimensions(device.activeFormat.formatDescription)
                guard DocumentCameraPolicy.acceptsDimensions(size) else {
                    throw DocumentCameraFailure(L("摄像头切换到了超出 1200 万像素的模式，请尝试其他设备。"))
                }
                if let expected=self.expectedDimensions, size.width != expected.width || size.height != expected.height {
                    throw DocumentCameraFailure(L("设备实际模式为 {0} × {1}，未保持选定的 {2} × {3}，请暂停其他相机预览后刷新重试。", size.width, size.height, expected.width, expected.height))
                }
                let supported = device.isFocusModeSupported(.continuousAutoFocus)
                self.focusDevice = device
                self.focusEnabled = false
                if supported {
                    try self.applyFocus(wantsFocus, device: device)
                    self.focusEnabled = wantsFocus
                }
                completion(.success(StartInfo(frameSize: CGSize(width: Int(size.width), height: Int(size.height)),
                                             focusSupported: supported, focusEnabled: self.focusEnabled)))
            } catch {
                self.stopOnQueue()
                let failure = error as? DocumentCameraFailure ?? DocumentCameraFailure(L("摄像头暂时无法使用，请检查连接并重试。"))
                completion(.failure(failure))
            }
        }
    }

    func stop() {
        captureQueue.async { self.stopOnQueue() }
    }

    private func stopOnQueue() {
        bookFeed = nil
        if let pending {
            finishCapture(id: pending.id, result: nil)
        }
        if session.isRunning { session.stopRunning() }
        guard !session.inputs.isEmpty || !session.outputs.isEmpty else { return }
        configuredOutput?.setSampleBufferDelegate(nil, queue: nil)
        configuredOutput = nil
        expectedDimensions = nil
        focusDevice = nil
        focusEnabled = false
        session.beginConfiguration()
        for output in session.outputs { session.removeOutput(output) }
        for input in session.inputs { session.removeInput(input) }
        session.commitConfiguration()
    }

    private func configure(id: String) throws -> AVCaptureDevice {
        guard let device = Self.availableDevices().first(where: { $0.uniqueID == id }) else {
            throw DocumentCameraFailure(L("摄像头已断开，请重新连接。"))
        }
        let modes = device.formats.compactMap { format -> (format: AVCaptureDevice.Format, duration: CMTime)? in
            let ranges = format.videoSupportedFrameRateRanges.map { (min: $0.minFrameDuration, max: $0.maxFrameDuration) }
            guard let duration = DocumentCameraPolicy.preferredFrameDuration(ranges: ranges) else { return nil }
            return (format, duration)
        }
        let dimensions = modes.map { CMVideoFormatDescriptionGetDimensions($0.format.formatDescription) }
        guard let index = DocumentCameraPolicy.preferredFormatIndex(dimensions: dimensions) else {
            throw DocumentCameraFailure(L("摄像头没有可用的 1200 万像素以内视频模式。"))
        }

        let input = try AVCaptureDeviceInput(device: device)
        let output = AVCaptureVideoDataOutput()
        output.alwaysDiscardsLateVideoFrames = true
        session.beginConfiguration()
        do {
            defer { session.commitConfiguration() }
            try configure(input: input, output: output, format: modes[index].format, duration: modes[index].duration)
        }
        session.beginConfiguration()
        defer { session.commitConfiguration() }
        let chosenSize=CMVideoFormatDescriptionGetDimensions(modes[index].format.formatDescription)
        if let pixelFormat = DocumentCameraPolicy.preferredPixelFormat(available: output.availableVideoPixelFormatTypes) {
            output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: pixelFormat,
                kCVPixelBufferWidthKey as String: Int(chosenSize.width),
                kCVPixelBufferHeightKey as String: Int(chosenSize.height)]
        } else {
            // AVFoundation supplies an uncompressed pixel format for this device.
            output.videoSettings = nil
        }
        if let connection = output.connection(with: .video), connection.isVideoMirroringSupported {
            connection.automaticallyAdjustsVideoMirroring = false
            connection.isVideoMirrored = false
        }
        output.setSampleBufferDelegate(self, queue: captureQueue)
        return device
    }

    private func configure(
        input: AVCaptureDeviceInput,
        output: AVCaptureVideoDataOutput,
        format: AVCaptureDevice.Format,
        duration: CMTime
    ) throws {
        guard session.canAddInput(input) else {
            throw DocumentCameraFailure(L("无法连接这台摄像头。"))
        }
        session.addInput(input)
        guard session.canAddOutput(output) else {
            throw DocumentCameraFailure(L("这台摄像头暂时无法提供视频画面。"))
        }
        session.addOutput(output)
        configuredOutput = output

        // macOS does not support .inputPriority. Its default .high preset can
        // renegotiate a manually selected 4K format back to 1080p at commit.
        let dimensions=CMVideoFormatDescriptionGetDimensions(format.formatDescription)
        if dimensions.width==3840 && dimensions.height==2160,
           session.canSetSessionPreset(.hd4K3840x2160) {
            session.sessionPreset = .hd4K3840x2160
        } else if session.canSetSessionPreset(.photo) {
            session.sessionPreset = .photo
        }
        expectedDimensions=dimensions

        let device = input.device
        try device.lockForConfiguration()
        defer { device.unlockForConfiguration() }
        device.activeFormat = format
        device.activeVideoMinFrameDuration = duration
        device.activeVideoMaxFrameDuration = duration
    }

    private func applyFocus(_ enabled: Bool, device: AVCaptureDevice) throws {
        let mode: AVCaptureDevice.FocusMode = enabled ? .continuousAutoFocus : .locked
        guard device.isFocusModeSupported(mode) else {
            throw DocumentCameraFailure(enabled ? L("此摄像头不支持连续自动对焦。") : L("此摄像头不支持锁定对焦，无法关闭连续自动对焦。"))
        }
        do {
            try device.lockForConfiguration()
            defer { device.unlockForConfiguration() }
            device.focusMode = mode
        } catch { throw DocumentCameraFailure(L("无法调整对焦设置，请检查摄像头连接。")) }
    }

    func setFocus(_ enabled: Bool, completion: @escaping @Sendable (Result<Void, DocumentCameraFailure>) -> Void) {
        captureQueue.async {
            guard let device = self.focusDevice, self.session.isRunning else {
                completion(.failure(DocumentCameraFailure(L("摄像头未就绪，无法调整对焦。")))); return
            }
            do {
                try self.applyFocus(enabled, device: device)
                self.focusEnabled = enabled
                completion(.success(()))
            } catch { completion(.failure(error as? DocumentCameraFailure ?? DocumentCameraFailure(L("无法调整对焦设置。")))) }
        }
    }

    func capture(request: DocumentCameraRequest, completion: @escaping CaptureCompletion) {
        captureQueue.async {
            guard !request.isCancelled else {
                completion(nil)
                return
            }
            let id = request.id
            guard self.session.isRunning, self.pending == nil else {
                completion(.failure(DocumentCameraFailure(L("摄像头还未就绪，请稍后重试。"))))
                return
            }
            self.pending = PendingCapture(id: id, completion: completion, waitForFocus: self.focusEnabled)
            let waitingForFocus = self.focusEnabled
            self.captureQueue.asyncAfter(deadline: .now() + .seconds(waitingForFocus ? 8 : 4)) { [weak self] in
                self?.finishCapture(id: id, result: .failure(DocumentCameraFailure(waitingForFocus ? L("等待对焦稳定超时，未拍照；请检查光线和摄像头后重试。") : L("拍摄超时，请重试。"))))
            }
        }
    }

    func cancelCapture(id: UUID) {
        captureQueue.async { self.finishCapture(id: id, result: nil) }
    }

    private func finishCapture(id: UUID, result: CaptureResult?) {
        guard let request = pending, request.id == id else { return }
        pending = nil
        request.completion(result)
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard output === configuredOutput, let pixels = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        if let bookFeed {
            bookFeed(pixels, focusEnabled && focusDevice?.isAdjustingFocus == true)
        }
        guard let request = pending, !request.frameReceived else { return }
        if request.waitForFocus {
            guard let device = focusDevice, focusEnabled, device.focusMode == .continuousAutoFocus else {
                finishCapture(id: request.id, result: .failure(DocumentCameraFailure(L("自动对焦已停止，未拍照；请重新开启后重试。"))))
                return
            }
            if device.isAdjustingFocus { pending?.focusStableSince = nil; return }
            let now = ProcessInfo.processInfo.systemUptime
            guard let stableSince = request.focusStableSince else { pending?.focusStableSince = now; return }
            guard now - stableSince >= 1.0 else { return }
        }
        if let expectedDimensions,
           CVPixelBufferGetWidth(pixels) != Int(expectedDimensions.width) || CVPixelBufferGetHeight(pixels) != Int(expectedDimensions.height) {
            finishCapture(id:request.id,result:.failure(DocumentCameraFailure(L("摄像头输出为 {0} × {1}，未达到选定的 {2} × {3}。请刷新设备后重试。", CVPixelBufferGetWidth(pixels), CVPixelBufferGetHeight(pixels), expectedDimensions.width, expectedDimensions.height))))
            return
        }
        pending?.frameReceived = true
        let frame = CapturedFrame(pixels: pixels)
        let id = request.id
        encodingQueue.async {
            let result = autoreleasepool { Self.encode(frame) }
            self.captureQueue.async { self.finishCapture(id: id, result: result) }
        }
    }

    private static let imageContext = CIContext(options: [.cacheIntermediates: false])

    private static func encode(_ frame: CapturedFrame) -> CaptureResult {
        let source = CIImage(cvPixelBuffer: frame.pixels)
        let longest = max(source.extent.width, source.extent.height)
        guard longest.isFinite, longest > 0 else {
            return .failure(DocumentCameraFailure(L("无法读取摄像头画面，请重新拍摄。")))
        }
        guard let image = imageContext.createCGImage(source, from: source.extent) else {
            return .failure(DocumentCameraFailure(L("照片处理失败，请重新拍摄。")))
        }
        do {
            let data = NSMutableData()
            guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { throw DocumentCameraFailure(L("无法生成照片")) }
            CGImageDestinationAddImage(dest, image, [kCGImageDestinationLossyCompressionQuality: 0.96] as CFDictionary)
            guard CGImageDestinationFinalize(dest) else { throw DocumentCameraFailure(L("无法生成照片")) }
            return .success(HomeworkPhoto(jpegData: data as Data))
        } catch {
            return .failure(DocumentCameraFailure(error.localizedDescription))
        }
    }
}

struct HomeworkPhoto: Sendable { let jpegData: Data }
