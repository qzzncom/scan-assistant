import AppKit
import Combine
import Foundation
import ImageIO

struct BookItem: Identifiable {
    let id: String
    let file: URL
    let image: NSImage
    let side: Int
    let original: String
    let revision = UUID()
}

struct BookFlight: Identifiable {
    let id = UUID()
    let pageID: String
    let image: NSImage
    let outline: [[CGFloat]]
}

@MainActor
final class BookSession: ObservableObject {
    enum Phase { case idle, loading, scanning, draining, paused, exporting, disconnected }
    @Published private(set) var phase = Phase.idle
    @Published private(set) var pages: [BookItem] = []
    @Published private(set) var regions: [BookRegion] = []
    @Published private(set) var flights: [BookFlight] = []
    @Published private(set) var message = L("放好书本，开始后只需翻页")
    @Published private(set) var progress = 0.0
    @Published private(set) var pdf: URL?
    @Published var selection: String?
    @Published private(set) var target: String?
    @Published private(set) var pending = 0
    @Published private(set) var folder: URL?
    @Published var failure = ""
    @Published private(set) var removing = false
    var savedPage: ((URL) -> Void)?
    private var generation = UUID()
    private weak var camera: DocumentCameraController?
    private var pipe: BookPipe?
    private var scene = -1
    private var exportAfterPause = false
    private var config: BookConfig?
    private var activeRescan = false
    private var notified = ""
    private var noticeUntil = Date.distantPast

    var occupied: Bool { [.loading, .scanning, .draining, .exporting].contains(phase) || removing }
    var selectedIndex: Int? { pages.firstIndex { $0.id == selection } }
    var selected: BookItem? { selectedIndex.map { pages[$0] } }

    func start(camera: DocumentCameraController, folder base: URL, config: BookConfig) {
        guard camera.running, phase == .idle || phase == .paused else { return }
        self.camera = camera
        self.config = config
        if phase == .paused {
            resumeFeed()
            return
        }
        do {
            guard let executable = Bundle.main.resourceURL?.appendingPathComponent("WhiteningRuntime/whiten-helper")
            else { throw ScanProcessing.failure(L("缺少本地连扫组件")) }
            let formatter = DateFormatter()
            formatter.dateFormat = "yyyyMMdd-HHmmss"
            let name = "连扫-" + formatter.string(from: Date()) + "-" + UUID().uuidString.prefix(4)
            let dir = base.appendingPathComponent(String(name), isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
            folder = dir
            let token = UUID()
            generation = token
            phase = .loading
            message = L("正在加载本地识别模型…")
            pipe = try BookPipe(executable: executable, folder: dir) { [weak self] event in
                let thumb = event.type == "page" ? Self.thumbnail(dir, event.id) : nil
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.generation == token else { return }
                    self.receive(event, thumb: thumb)
                }
            }
        } catch {
            phase = .idle
            message = L("无法开始连扫")
            failure = error.localizedDescription
        }
    }

    nonisolated static func thumbnail(_ dir: URL, _ id: String?) -> CGImage? {
        guard let id, let source = CGImageSourceCreateWithURL(dir.appendingPathComponent(id+".jpg") as CFURL, nil)
        else { return nil }
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceThumbnailMaxPixelSize: 192, kCGImageSourceShouldCacheImmediately: true]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }

    private func resumeFeed() {
        guard let camera, camera.running, let pipe, let config else {
            phase = .paused
            message = L("重新连接摄像头后继续")
            return
        }
        scene = -1
        regions = []
        activeRescan = false
        if let target, let item = pages.first(where: { $0.id == target }) {
            pipe.command("rescan", id: item.id, side: item.side)
            activeRescan = true
        }
        phase = .scanning
        message = L("正在寻找书页…")
        camera.setBookFeed { [weak pipe] buffer, focus in
            pipe?.offer(buffer, focusing: focus, config: config)
        } after: {}
    }

    private func receive(_ e: BookEvent, thumb: CGImage?) {
        switch e.type {
        case "ready":
            if phase == .loading { resumeFeed() }
        case "preview":
            guard phase == .scanning else { return }
            scene = e.scene ?? -1
            regions = e.regions ?? []
            pending = e.pending ?? 0
            message = Date() < noticeUntil ? notified : (e.message ?? "")
        case "page":
            guard let id = e.id, let folder else { return }
            let file = folder.appendingPathComponent(id + ".jpg")
            let image = thumb.map { NSImage(cgImage: $0, size: .zero) } ?? NSWorkspace.shared.icon(forFile: file.path)
            let item = BookItem(id: id, file: file, image: image, side: e.side ?? 0, original: e.raw ?? "")
            if let index = pages.firstIndex(where: { $0.id == id }) {
                pages[index] = item
                notified = activeRescan ? L("第 {0} 页已重扫", index+1) : L("第 {0} 页已换成更清晰的画面", index+1)
                noticeUntil = Date().addingTimeInterval(1.8)
            } else {
                pages.append(item)
            }
            selection = id
            savedPage?(file)
            pdf = nil
            if let outline = e.outline, !outline.isEmpty, phase == .scanning {
                let flight = BookFlight(pageID: id, image: image, outline: outline)
                flights.append(flight)
                Task { [weak self] in
                    try? await Task.sleep(for: .milliseconds(640))
                    self?.flights.removeAll { $0.id == flight.id }
                }
            }
            saveOrder()
        case "complete":
            pending = max(0, pending-1)
            if e.scene == scene, let saved = e.regions, !saved.isEmpty { regions = saved }
            if e.replaced == true && activeRescan {
                target = nil
                pause()
            }
        case "paused":
            phase = .paused
            pending = 0
            regions = []
            activeRescan = false
            message = pages.isEmpty ? L("已暂停，尚未收录页面") : L("已暂停 · 已保存 {0} 页", pages.count)
            if exportAfterPause {
                exportAfterPause = false
                export()
            }
        case "removed":
            if let index = pages.firstIndex(where: { $0.id == e.id }) {
                pages.remove(at: index)
                if target == e.id { target = nil }
                selection = pages.isEmpty ? nil : pages[min(index, pages.count-1)].id
                pdf = nil
                saveOrder()
            }
            removing = false
        case "error", "exited":
            removing = false
            exportAfterPause = false
            if e.type == "exited" {
                pipe = nil
                camera?.setBookFeed(nil)
                phase = .disconnected
                message = L("连扫组件已停止，已保存的页面仍可导出")
            } else if phase == .scanning { pause() }
            failure = e.message ?? message
        default: break
        }
    }

    func pause(export: Bool = false) {
        guard phase == .scanning || phase == .loading, let pipe else { return }
        exportAfterPause = export
        phase = .draining
        message = L("正在保存已抓拍的页面…")
        camera?.setBookFeed(nil) { pipe.command("pause") }
    }

    func prepareRescan() {
        guard let selection, !activeRescan, !removing else { return }
        target = selection
        pause()
    }

    func cancelRescan() { target = nil }

    func remove() {
        guard let selection, let pipe, !removing else { return }
        removing = true
        pipe.command("remove", id: selection)
    }

    func move(_ delta: Int) {
        guard let index = selectedIndex, pages.indices.contains(index+delta) else { return }
        pages.swapAt(index, index+delta)
        pdf = nil
        saveOrder()
    }

    private func saveOrder() {
        guard let folder else { return }
        let order = pages.map { ["page": $0.file.lastPathComponent, "original": "原片/" + $0.original] }
        do {
            try JSONEncoder().encode(order).write(to: folder.appendingPathComponent("页序.json"), options: .atomic)
        } catch {
            failure = L("页序保存失败：") + error.localizedDescription
            pause()
        }
    }

    func export() {
        if phase == .scanning { pause(export: true); return }
        guard phase == .paused || phase == .disconnected, let folder, !pages.isEmpty, !removing else { return }
        let files = pages.map(\.file)
        let url = folder.appendingPathComponent("扫描-\(UUID().uuidString.prefix(6)).pdf")
        progress = 0
        phase = .exporting
        message = L("正在本机识别文字…")
        let onProgress: @Sendable (Int,Int) -> Void = { [weak self] n, total in
            DispatchQueue.main.async { [weak self] in
                guard self?.phase == .exporting else { return }
                self?.progress = Double(n)/Double(total)
                self?.message = L("正在识别文字 {0} / {1}", n, total)
            }
        }
        Task {
            do {
                let count = try await Task.detached(priority: .userInitiated) {
                    try BookPDF.export(pages: files, to: url, progress: onProgress)
                }.value
                pdf = url
                message = L("已生成 {0} 页 PDF · {1} 页识别到文字", files.count, count)
                NSWorkspace.shared.activateFileViewerSelecting([url])
            } catch {
                failure = error.localizedDescription
                message = L("导出失败，图片仍已保存")
            }
            phase = pipe == nil ? .disconnected : .paused
        }
    }

    func languageChanged() {
        pipe?.command("language", id: scannerLanguage)
        if phase == .idle { message = L("放好书本，开始后只需翻页") }
        if phase == .paused && pdf == nil {
            message = pages.isEmpty ? L("已暂停，尚未收录页面") : L("已暂停 · 已保存 {0} 页", pages.count)
        }
    }

    func close() {
        generation = UUID()
        let current = pipe
        camera?.setBookFeed(nil) { current?.command("close") }
        pipe = nil
        regions = []
        flights = []
        pages = []
        selection = nil
        target = nil
        pending = 0
        removing = false
        folder = nil
        pdf = nil
        phase = .idle
        message = L("放好书本，开始后只需翻页")
    }
}
