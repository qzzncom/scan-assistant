import AVFoundation
import AppKit
import Combine
import CoreImage
import ImageIO
import SwiftUI

@main struct ScanApp: App {
    @StateObject private var language = AppLanguage()
    var body: some Scene {
        Window(L("高拍扫描助手"), id: "scanner") { MainView(language: language) }
            .windowStyle(.titleBar)
            .defaultSize(width: 1140, height: 780)
            .commands { ScanCommands(language: language) }

        Settings {
            ScanPreferences(language: language)
                .padding(20)
                .frame(width: 390)
                .navigationTitle(L("设置"))
        }
        Window(L("关于"), id: "about") {
            AboutScanner(language: language)
        }
        .windowResizability(.contentSize)
    }
}

struct MainView: View {
    @ObservedObject var language: AppLanguage
    @StateObject private var camera = DocumentCameraController()
    @StateObject private var uvc = UVCSettings()
    @StateObject private var book = BookSession()

    @StateObject private var shell = NativeShell()
    @StateObject private var agent = AgentControl()
    @State private var agentSettingsOpen = false
    @State private var lastCapture: URL?
    @State private var confirmNew = false
    @State private var imageSettingsOpen = false
    @State private var whiteningReference: WhiteningReference?
    @State private var flatField: FlatFieldReference?
    @State private var folder: URL?
    @State private var busy = false
    @State private var message = ""
    @State private var rotation = 0
    @AppStorage("scan.manualCrop") private var manualCrop = ManualCrop.initial
    @AppStorage("scan.manualCropReset") private var manualCropReset: ManualCrop?
    @State private var freehandSelection: FreehandSelection?
    private var settings: ScanSettings { shell.state.settings }
    private var workflow: ScanWorkflow { ScanWorkflow(rawValue: settings.workflow) ?? .single }
    private var bookMode: Bool { workflow == .book }
    private var active: Bool { shell.state.active }
    private var remaining: Int { shell.state.remaining }
    private var locked: Bool { shell.state.locked || busy || book.occupied }
    private var outputFolder: URL? { bookMode ? (book.folder ?? folder) : folder }
    private var crop: Bool { settings.cropEnabled }
    private var cropAlgorithm: CropAlgorithm { CropAlgorithm(rawValue: settings.cropAlgorithm) ?? .automatic }
    private var lockManualCropToA4: Bool { settings.lockManualCropToA4 }
    private var manualCropA4Orientation: A4CropOrientation {
        A4CropOrientation(rawValue: settings.manualCropA4Orientation) ?? .portrait
    }
    private var enhancement: String { settings.enhancement }
    private var cameraReady: Bool { camera.running && !camera.focusChanging && !uvc.loading }
    private var modeBinding: Binding<ScanWorkflow> {
        Binding(get: { workflow }, set: { send("workflow", $0.rawValue) })
    }
    @State private var tonePreview: TonePreview?
    @State private var tonePreviewError = ""

    private struct TonePreview: Identifiable {
        let id = UUID()
        let image: NSImage
        let message: String
    }
    private let timer = Timer.publish(every: 0.2, on: .main, in: .common).autoconnect()
    private var smartPage: Bool { enhancement == "smartPage" }
    private var usesWhitening: Bool {
        smartPage || enhancement == "whiteReference" || enhancement == "whiteEstimated"
    }
    private var captureUVCValues: [String: Int] {
        Dictionary(
            uniqueKeysWithValues: uvc.controls.values.filter {
                $0.name != "white_balance_temperature" || !uvc.whiteBalanceAuto
            }.map { ($0.name, $0.value) })
    }
    private var usesManualCrop: Bool { crop && cropAlgorithm == .manual }
    private var usesFreehand: Bool { crop && cropAlgorithm == .freehand }
    private var selectionReady: Bool { !usesFreehand || freehandSelection != nil }
    private var displayedFrameSize: CGSize? {
        guard let size = camera.frameSize else { return nil }
        return rotation % 2 == 0 ? size : CGSize(width: size.height, height: size.width)
    }
    private var manualCropAspectRatio: CGFloat? {
        lockManualCropToA4 ? manualCropA4Orientation.aspectRatio : nil
    }
    private func fitManualCrop(_ selection: ManualCrop) -> ManualCrop {
        guard let aspectRatio = manualCropAspectRatio, let size = displayedFrameSize else { return selection }
        return selection.fitted(to: aspectRatio, in: size)
    }
    private var displayedManualCrop: Binding<ManualCrop> {
        Binding(get: { fitManualCrop(manualCrop) }, set: { manualCrop = $0 })
    }

    // Keep frame data, document paths and OCR results out of the UI channel.
    private var status: [String: Any] {
        let target =
            book.target.flatMap { id in
                book.pages.firstIndex { $0.id == id }.map {
                    L("重扫第 {0} 页 · 请放回原位置（第 {1} 个区域）", $0+1, book.pages[$0].side+1)
                }
            } ?? ""
        return [
            "organizer": shell.organizer,
            "ready": cameraReady, "busy": busy, "folder": outputFolder?.lastPathComponent ?? "",
            "hasSelection": freehandSelection != nil, "hasReference": whiteningReference != nil,
            "hasFlat": flatField != nil,
            "message": camera.running && !camera.error.isEmpty ? camera.error : message,
            "phase": String(describing: book.phase), "removing": book.removing, "bookFolder": book.folder != nil,
            "target": target, "selected": (book.selectedIndex ?? -1) + 1, "count": book.pages.count,
            "pending": book.pending,
            "hasPdf": book.pdf != nil, "bookMessage": book.message, "progress": book.progress,
        ]
    }
    private var canvas: some View {
        VStack(spacing: 8) {
            preview.frame(maxWidth: .infinity, maxHeight: .infinity)
            if bookMode && !book.pages.isEmpty { BookShelf(book: book) }
        }.animateBookPages(book)
    }
    var body: some View {
        WorkspaceView(shell: shell, preview: AnyView(canvas), action: { send($0, $1) })
            .frame(minWidth: 800, minHeight: 540)
            .navigationTitle(L("高拍扫描助手"))
            .toolbar { scannerToolbar }
            .onChange(of: language.state.selection) { _, _ in
                book.languageChanged()
                send("sync")
            }
            .focusedSceneValue(
                \.scanActions,
                ScanActions(
                    mode: modeBinding, locked: locked, canChangeFolder: shell.state.canChoose,
                    folder: outputFolder, rotate: { send("rotate") }, camera: { send("camera") },
                    choose: { send("chooseFolder") }, canPreview: shell.state.canPreview,
                    preview: { send("preview") },
                    canPrimary: shell.state.canPrimary, primary: { send("primary") },
                    canExport: shell.state.canExport, export: { send("export") })
            )
            .onChange(of: status as NSDictionary, initial: true) { _, _ in send("sync") }
            .confirmationDialog(L("结束本次连扫？"), isPresented: $confirmNew) {
                Button(L("保留图片并新建")) { book.close() }
                Button(L("取消"), role: .cancel) {}
            } message: {
                Text(L("页面和原片已保存，本次尚未导出最新 PDF。新建后将清空当前缩略图列表。"))
            }
            .task {
                rotation = UserDefaults.standard.integer(forKey: "rotation")
                if manualCropReset == nil { manualCropReset = manualCrop }
                book.savedPage = { [weak shell] url in shell?.organize("pageSaved", url.path) }
                restoreFolder()
                await camera.open()
            }
            .onDisappear {
                agent.setEnabled(false)
                lastCapture = nil
                book.close()
                stop()
                camera.close()
                shell.detach()
            }
            .alert(
                L("智能连扫"),
                isPresented: Binding(
                    get: { !book.failure.isEmpty },
                    set: {
                        if !$0 { book.failure = "" }
                    })
            ) {
                Button(L("好"), role: .cancel) {}
            } message: {
                Text(book.failure)
            }
            .onChange(of: camera.running) { _, running in
                if running {
                    uvc.load(camera.selectedID)
                    flatField = FlatFieldReference.load(deviceID: camera.selectedID)
                    whiteningReference = WhiteningReference.load(deviceID: camera.selectedID)
                } else {
                    book.pause()
                    stop()
                    uvc.reset()
                    flatField = nil
                    whiteningReference = nil
                }
            }
            .onReceive(timer) { _ in
                if active && !busy { send("tick") }
                shell.organize("poll")
                agent.poll(state: agentSnapshot, perform: send)
            }
            .sheet(item: $tonePreview) { preview in
                VStack(alignment: .leading, spacing: 12) {
                    Image(nsImage: preview.image)
                        .resizable()
                        .scaledToFit()
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.black)
                        .accessibilityLabel(L("图片处理效果预览"))
                    HStack {
                        Text(preview.message).foregroundStyle(.secondary)
                        Spacer()
                        Button(L("关闭")) { tonePreview = nil }.keyboardShortcut(.cancelAction)
                    }
                }.padding(16).frame(width: 640, height: 520)
            }
            .alert(
                L("无法预览"),
                isPresented: Binding(
                    get: { !tonePreviewError.isEmpty },
                    set: {
                        if !$0 { tonePreviewError = "" }
                    })
            ) {
                Button(L("好"), role: .cancel) {}
            } message: {
                Text(tonePreviewError)
            }
    }

    private func agentSnapshot(_ page: Int) -> [String: Any] {
        var data = status
        if let prefs = try? JSONEncoder().encode(settings) {
            data["settings"] = try? JSONSerialization.jsonObject(with: prefs)
        }
        data["active"] = active
        data["remaining"] = remaining
        data["modal"] = confirmNew || imageSettingsOpen || tonePreview != nil || !book.failure.isEmpty || !tonePreviewError.isEmpty
        data["resolution"] = camera.resolutionLabel
        data["lastCapture"] = lastCapture?.lastPathComponent
        data["pdf"] = book.pdf?.lastPathComponent
        if page == 0 { data["reviewFile"] = lastCapture?.path }
        else if book.pages.indices.contains(page - 1) { data["reviewFile"] = book.pages[page - 1].file.path }
        if !camera.running { data["message"] = camera.error.isEmpty ? camera.status : camera.error }
        return data
    }

    private var preview: some View {
        ZStack(alignment: .topTrailing) {
            GeometryReader { geo in
                CameraPreview(session: camera.session)
                    .frame(
                        width: rotation % 2 == 0 ? geo.size.width : geo.size.height,
                        height: rotation % 2 == 0 ? geo.size.height : geo.size.width
                    )
                    .rotationEffect(.degrees(Double(rotation) * 90))
                    .position(x: geo.size.width / 2, y: geo.size.height / 2)
                if bookMode, camera.running, let size = displayedFrameSize {
                    let picture = AVMakeRect(aspectRatio: size, insideRect: CGRect(origin: .zero, size: geo.size))
                    BookOverlay(book: book, size: picture.size)
                        .position(x: picture.midX, y: picture.midY)
                } else if usesManualCrop || usesFreehand, camera.running, let size = displayedFrameSize {
                    let picture = AVMakeRect(aspectRatio: size, insideRect: CGRect(origin: .zero, size: geo.size))
                    if picture.width > 0, picture.height > 0 {
                        Group {
                            if usesFreehand {
                                FreehandSelectionOverlay(
                                    selection: $freehandSelection, size: picture.size,
                                    editable: !active && !busy)
                            } else {
                                ManualCropOverlay(
                                    selection: displayedManualCrop, size: picture.size,
                                    editable: !active && !busy, aspectRatio: manualCropAspectRatio)
                            }
                        }
                        .position(x: picture.midX, y: picture.midY)
                    }
                }
                if !camera.running {
                    VStack(spacing: 14) {
                        Image(systemName: "camera.viewfinder").font(.system(size: 44, weight: .light))
                        Text(camera.status.isEmpty ? L("正在准备摄像头…") : camera.status).font(.title3.weight(.medium))
                        if !camera.error.isEmpty { Text(camera.error).multilineTextAlignment(.center) }
                        Button(camera.permissionDenied ? L("重新检查权限") : L("选择摄像头")) {
                            if camera.permissionDenied {
                                Task { await camera.open() }
                            } else {
                                imageSettingsOpen = true
                            }
                        }.controlSize(.large)
                    }.foregroundStyle(.white).padding(24)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .environment(\.colorScheme, .dark)
                }
            }
            if active && workflow == .timed && !busy {
                Text(remaining > 0 ? L("{0} 秒", remaining) : L("准备拍摄"))
                    .font(.title.bold())
                    .padding(12)
                    .background(.black, in: Capsule())
                    .foregroundStyle(.white)
                    .padding()
                    .allowsHitTesting(false)
            }
        }
        .background(Color(red: 0.09, green: 0.098, blue: 0.11))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    @ToolbarContentBuilder
    private var scannerToolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            Picker(L("拍摄方式"), selection: modeBinding) {
                ForEach(ScanWorkflow.allCases) { Text($0.title).tag($0) }
            }.labelsHidden().pickerStyle(.segmented).frame(width: scannerLanguage.hasPrefix("zh") ? 266 : 338)
                .disabled(locked).accessibilityLabel(L("拍摄方式"))
        }
        ToolbarItemGroup(placement: .primaryAction) {
            Button { agentSettingsOpen.toggle() } label: {
                HStack(spacing: 5) {
                    if agent.enabled { Circle().fill(agent.allowImages ? Color.orange : Color.green).frame(width: 7, height: 7) }
                    Text("MCP")
                }
            }
            .accessibilityLabel("MCP")
            .help(agent.enabled ? L("本机智能体控制已开启") : L("智能体控制"))
            .popover(isPresented: $agentSettingsOpen, arrowEdge: .bottom) { AgentAccessView(agent: agent) }
            Button(action: { send("rotate") }) { Label(L("顺时针旋转"), systemImage: "rotate.right") }
                .help(L("顺时针旋转 90° ⌘R")).disabled(locked)
            Button {
                imageSettingsOpen.toggle()
            } label: {
                Label(L("摄像头设置"), systemImage: "slider.horizontal.3")
            }.help(L("选择摄像头、调节对焦和画面")).disabled(locked)
                .popover(isPresented: $imageSettingsOpen, arrowEdge: .bottom) { cameraSettings }
        }
    }

    private func rotate() {
        manualCrop = manualCrop.rotatedRight
        manualCropReset = manualCropReset?.rotatedRight
        freehandSelection = freehandSelection?.rotatedRight
        rotation = (rotation + 1) % 4
        UserDefaults.standard.set(rotation, forKey: "rotation")
    }

    private var cameraSettings: some View {
        VStack(alignment: .leading, spacing: 14) {
            ScanPreferences(language: language)
            Divider()
            HStack {
                Text(L("摄像头")).font(.headline)
                Spacer()
                Text(camera.resolutionLabel).monospacedDigit().foregroundStyle(.secondary)
            }
            HStack {
                Picker(L("设备"), selection: Binding(get: { camera.selectedID }, set: { camera.selectDevice($0) })) {
                    if camera.selectedID.isEmpty { Text(L("选择摄像头")).tag("") }
                    ForEach(camera.devices) { Text($0.name).tag($0.id) }
                }.labelsHidden().accessibilityLabel(L("摄像头设备")).disabled(uvc.loading)
                Button {
                    camera.refresh()
                } label: {
                    Label(L("刷新设备"), systemImage: "arrow.clockwise").labelStyle(.iconOnly)
                }.help(L("刷新设备"))
            }
            if camera.focusSupported {
                Toggle(L("连续自动对焦"), isOn: Binding(get: { camera.focusEnabled }, set: camera.setFocus))
                    .disabled(!camera.running || camera.focusChanging)
            }
            if uvc.hasControls {
                Divider()
                uvcSlider(L("亮度"), key: "brightness")
                uvcSlider(L("对比度"), key: "contrast")
                uvcSlider(L("锐度"), key: "sharpness")
                if let auto = uvc.controls["white_balance_temperature_auto"] {
                    Toggle(
                        L("自动白平衡"),
                        isOn: Binding(
                            get: { uvc.whiteBalanceAuto },
                            set: {
                                uvc.values["white_balance_temperature_auto"] = $0 ? 1 : 0
                            })
                    ).disabled(!auto.writable || uvc.loading)
                }
                if !uvc.whiteBalanceAuto { uvcSlider(L("白平衡"), key: "white_balance_temperature", unit: " K") }
            }
            if !uvc.message.isEmpty {
                Text(uvc.message).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                if camera.running {
                    Button(L("重新读取")) { uvc.load(camera.selectedID) }.disabled(uvc.loading)
                }
                Spacer()
                if uvc.dirty {
                    Button(L("应用设置")) { uvc.apply() }.disabled(uvc.loading).buttonStyle(.borderedProminent)
                } else {
                    Button(L("完成")) { imageSettingsOpen = false }.keyboardShortcut(.defaultAction)
                }
            }
        }.padding(18).frame(width: scannerLanguage.hasPrefix("zh") ? 330 : 390)
    }

    @ViewBuilder
    func uvcSlider(_ title: String, key: String, disabled: Bool = false, unit: String = "") -> some View {
        if let control = uvc.controls[key], control.max > control.min {
            HStack {
                Text(title).frame(width: scannerLanguage.hasPrefix("zh") ? 56 : 112, alignment: .leading)
                Slider(
                    value: Binding(
                        get: { uvc.values[key] ?? Double(control.value) }, set: { uvc.values[key] = $0 }),
                    in: Double(control.min)...Double(control.max), step: Double(max(1, control.step))
                )
                .accessibilityLabel(title)
                .disabled(disabled || !control.writable || uvc.loading || busy || active)
                Text("\(Int((uvc.values[key] ?? Double(control.value)).rounded()))\(unit)")
                    .monospacedDigit().frame(width: unit.isEmpty ? 42 : 72, alignment: .trailing)
            }
        }
    }

    private func send(_ action: String, _ value: Any = true) {
        if action.hasPrefix("organize") {
            switch action {
            case "organizePick":
                guard !locked else { return }
                let panel = NSOpenPanel()
                panel.canChooseFiles = false
                panel.canChooseDirectories = true
                panel.prompt = L("整理此文件夹")
                if panel.runModal() == .OK, let url = panel.url { shell.organize("organizeFolder",url.path) }
            case "organizeReset": shell.organize("organizeFolder", NSNull())
            case "organizeOpen": if let report = shell.report { NSWorkspace.shared.open(report) }
            case "organizeShow": if let report = shell.report { NSWorkspace.shared.open(report.deletingLastPathComponent()) }
            case "organize":
                guard !locked else { return }
                var job = value as? [String:Any] ?? [:]
                job["book"] = bookMode
                job["files"] = book.pages.map { $0.file.path }
                shell.organize(action, job)
            case "organizeApply":
                guard !locked, !bookMode, let summary = shell.organizer["summary"] as? [String:Any],
                      let best = summary["best"] as? [String:Any],
                      let tone = best["tone"] as? String, let strength = best["strength"] as? Int else { return }
                send("white","whiteEstimated")
                send("tone",tone)
                send("strength",strength)
                message = L("已采用背景估计净白 {0}%", strength)
            default: shell.organize(action, value)
            }
            return
        }
        let oldFrame = action == "lock" ? fitManualCrop(manualCrop) : nil
        let effect = shell.send(action, value, status: status)
        if let oldFrame, !lockManualCropToA4 { manualCrop = oldFrame }
        switch effect {
        case "camera": imageSettingsOpen.toggle()
        case "rotate": rotate()
        case "clearMessage": message = ""
        case "restored": message = L("此算法需要纸张范围，已恢复上次的裁切方式。")
        case "openFolder": if let outputFolder { NSWorkspace.shared.open(outputFolder) }
        case "chooseFolder": chooseFolder()
        case "setDefault":
            manualCropReset = fitManualCrop(manualCrop)
            message = L("已保存默认框")
        case "reset": if let manualCropReset { manualCrop = manualCropReset }
        case "clear": freehandSelection = nil
        case "preview": take(previewOnly: true)
        case "capture": take()
        case "started": message = L("定时连拍中")
        case "stopped": message = L("已停止定时连拍")
        case "calibrateWhite": calibrateWhitening()
        case "calibrateFlat": calibrate()
        case "startBook":
            if let dir = outputFolder {
                book.start(
                    camera: camera, folder: dir,
                    config: BookConfig(rotation: rotation, layout: settings.bookLayout, mode: settings.bookColor))
            }
        case "pause": book.pause()
        case "export": book.export()
        case "previous": book.move(-1)
        case "next": book.move(1)
        case "remove": book.remove()
        case "rescan": book.prepareRescan()
        case "cancelRescan": book.cancelRescan()
        case "openPage": if let file = book.selected?.file { NSWorkspace.shared.open(file) }
        case "newBook": if book.pages.isEmpty || book.pdf != nil { book.close() } else { confirmNew = true }
        case "openPdf": if let url = book.pdf { NSWorkspace.shared.open(url) }
        case "invalid": message = L("扫描状态读取失败，请重新打开应用")
        default: break
        }
    }
    private func stop() { send("stop") }
    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let chosen = panel.url {
            do {
                try FolderPreference().remember(chosen)
                folder = chosen
                message = ""
            } catch {
                FolderPreference().clear()
                folder = chosen
                message = L("已选择文件夹，但无法记住它；下次需要重新选择")
            }
        }
    }
    func restoreFolder() {
        let preference = FolderPreference()
        switch preference.restore() {
        case .none:
            if let pictures = FileManager.default.urls(for: .picturesDirectory, in: .userDomainMask).first,
               let url = try? FolderPreference.defaultFolder(in: pictures) {
                folder = url
                try? preference.remember(url)
            } else {
                message = L("选择保存文件夹…")
            }
        case .unavailable:
            folder = nil
            message = L("上次的文件夹不可用，请重新选择")
        case .folder(let url):
            folder = url
            message = ""
        }
    }
    func calibrateWhitening() {
        guard cameraReady, !busy, !active else { return }
        let deviceID = camera.selectedID
        let selected =
            usesManualCrop ? fitManualCrop(manualCrop) : (usesFreehand ? freehandSelection?.boundingCrop : nil)
        let sourceSelection = selected?.inSource(rotation: rotation)
        let controls = captureUVCValues
        busy = true
        message = L("正在保存白纸参考，请保持白纸平整…")
        Task {
            guard let photo = await camera.capture() else {
                busy = false
                message = L("白纸拍摄失败")
                return
            }
            do {
                let reference = try await Task.detached(priority: .userInitiated) {
                    let ref = try WhiteningReference.make(
                        data: photo.jpegData, deviceID: deviceID, selection: sourceSelection, controls: controls)
                    try ref.save()
                    return ref
                }.value
                whiteningReference = reference
                message = L("白纸参考已保存，请换回文件。")
            } catch { message = L("净白校准失败：") + error.localizedDescription }
            busy = false
        }
    }
    func calibrate() {
        guard camera.running, !busy else { return }
        let deviceID = camera.selectedID
        busy = true
        message = L("正在拍摄白纸校准图…")
        Task {
            guard let photo = await camera.capture() else {
                busy = false
                message = L("校准拍摄失败，请检查摄像头")
                return
            }
            do {
                let ref = try await Task.detached(priority: .userInitiated) {
                    let ref = try FlatFieldReference.make(data: photo.jpegData, deviceID: deviceID)
                    try ref.save()
                    return ref
                }.value
                if camera.running && camera.selectedID == deviceID {
                    flatField = ref
                    busy = false
                    send("flat", true)
                    message = L("白纸校准完成；光照补偿只作用于识别出的 A4 纸张。")
                }
            } catch { message = L("校准未完成：{0}", error.localizedDescription) }
            busy = false
        }
    }
    func take(previewOnly: Bool = false) {
        guard cameraReady, selectionReady, !busy, previewOnly ? !active : folder != nil else { return }
        let target = previewOnly ? nil : folder
        busy = true
        message = camera.focusEnabled ? L("正在等待对焦稳定…") : L("正在拍摄和整理…")
        let selectedRotation = rotation
        let selectedCrop = crop
        let selectedEnhancement = enhancement
        let selectedFlat = settings.flatEnabled && !usesWhitening ? flatField : nil
        let selectedWhitening: WhiteningOptions? =
            usesWhitening
            ? WhiteningOptions(
                method: smartPage ? "smart" : (enhancement == "whiteReference" ? "reference" : "estimated"),
                strength: smartPage ? settings.smartStrength : settings.whiteningStrength,
                tone: smartPage ? settings.smartTone : settings.whiteningTone, reference: whiteningReference,
                controls: captureUVCValues) : nil
        let selectedDeskew = settings.textDeskew
        let correctLines = smartPage ? settings.smartFlatten : settings.textDeskew
        let savePDF = settings.smartPDF
        let selectedCropAlgorithm = cropAlgorithm
        let selectedManualCrop = fitManualCrop(manualCrop)
        let selectedManualA4 = lockManualCropToA4 ? manualCropA4Orientation : nil
        let selectedFreehand = freehandSelection
        let shouldCopy = !previewOnly && workflow == .single && settings.copyAfterCapture
        Task {
            guard let photo = await camera.capture() else {
                busy = false
                stop()
                message = L("拍照失败，请检查摄像头后重试")
                return
            }
            let processPhoto: @Sendable () throws -> ScanProcessing.Result = {
                try ScanProcessing.process(
                    photo.jpegData, rotation: selectedRotation,
                    crop: selectedCrop, enhancement: selectedEnhancement, flatField: selectedFlat,
                    deskew: correctLines, cropAlgorithm: selectedCropAlgorithm,
                    manualCrop: selectedManualCrop, manualA4: selectedManualA4,
                    freehandSelection: selectedFreehand, whitening: selectedWhitening)
            }
            guard let target else {
                do {
                    let result = try await Task.detached(priority: .userInitiated, operation: processPhoto).value
                    guard let image = NSImage(data: result.data) else { throw ScanProcessing.failure(L("无法读取预览图")) }
                    tonePreview = TonePreview(image: image, message: result.message)
                    message = L("预览完成")
                } catch {
                    tonePreviewError = error.localizedDescription
                    message = L("预览失败")
                }
                busy = false
                return
            }
            do {
                let raw = try await Task.detached(priority: .userInitiated) {
                    try saveOriginal(photo.jpegData, to: target, reservePDF: savePDF)
                }.value
                let lastName = raw.lastPathComponent
                do {
                    let result = try await Task.detached(priority: .userInitiated) {
                        let processed = try processPhoto()
                        try processed.data.write(
                            to: target.appendingPathComponent(raw.lastPathComponent), options: .withoutOverwriting)
                        if savePDF {
                            let pdf = target.appendingPathComponent(raw.lastPathComponent)
                                .deletingPathExtension().appendingPathExtension("pdf")
                            do {
                                try ScanPDF.encode(processed.data).write(to: pdf, options: .withoutOverwriting)
                            } catch {
                                return ScanProcessing.Result(
                                    data: processed.data,
                                    message: L("图片已保存，PDF 保存失败：") + error.localizedDescription, warning: true)
                            }
                        }
                        return processed
                    }.value
                    lastCapture = target.appendingPathComponent(lastName)
                    shell.organize("saved", target.appendingPathComponent(lastName).path)
                    var copyStatus = ""
                    if shouldCopy {
                        copyStatus = ScanClipboard.copyJPEG(result.data) ? L("已复制到剪贴板 · ") : L("复制到剪贴板失败 · ")
                    }
                    message =
                        "\(lastName) · \(copyStatus)\(result.message)"
                        + (savePDF && !result.warning ? L(" · 已存 PDF") : "")
                    if result.warning { stop() }
                } catch {
                    let processingError = error.localizedDescription
                    var copyStatus = ""
                    if shouldCopy {
                        let fallback = try? await Task.detached(priority: .userInitiated) {
                            let result = try ScanProcessing.process(
                                photo.jpegData, rotation: selectedRotation,
                                crop: selectedCrop, enhancement: "none", deskew: selectedDeskew,
                                cropAlgorithm: selectedCropAlgorithm, manualCrop: selectedManualCrop,
                                manualA4: selectedManualA4, freehandSelection: selectedFreehand)
                            guard !result.warning else { throw ScanProcessing.failure(L("未能确认裁切范围")) }
                            return result.data
                        }.value
                        if let fallback, ScanClipboard.copyJPEG(fallback) {
                            copyStatus = selectedCrop ? L("已复制未增强的裁切图 · ") : L("已复制未增强的照片 · ")
                        } else {
                            copyStatus = L("未能复制图片 · ")
                        }
                    }
                    message = L("{0}：{1}原片已保存，成片处理失败：{2}", lastName, copyStatus, processingError)
                    stop()
                }
                if active { send("finished") }
            } catch {
                stop()
                message = L("原片保存失败：{0}", error.localizedDescription)
            }
            busy = false
        }
    }

}

struct CameraPreview: NSViewRepresentable {
    let session: AVCaptureSession
    class Preview: NSView {
        let video = AVCaptureVideoPreviewLayer()
        override init(frame: NSRect) {
            super.init(frame: frame)
            wantsLayer = true
            video.videoGravity = .resizeAspect
            layer?.addSublayer(video)
        }
        required init?(coder: NSCoder) { fatalError() }
        override func layout() {
            super.layout()
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            video.frame = bounds
            CATransaction.commit()
        }
    }
    func makeNSView(context: Context) -> Preview {
        let v = Preview(frame: .zero)
        v.video.session = session
        return v
    }
    func updateNSView(_ v: Preview, context: Context) {
        if v.video.session !== session { v.video.session = session }
        if let c = v.video.connection, c.isVideoMirroringSupported {
            c.automaticallyAdjustsVideoMirroring = false
            c.isVideoMirrored = false
        }
    }
}

private func saveOriginal(_ data: Data, to folder: URL, reservePDF: Bool) throws -> URL {
    let result = folder.withUnsafeFileSystemRepresentation { path in
        data.withUnsafeBytes { buffer in
            path.flatMap {
                scanner_save_raw($0, buffer.bindMemory(to: UInt8.self).baseAddress, buffer.count, reservePDF)
            }
        }
    }
    guard let result else { throw ScanProcessing.failure(L("无法创建原片")) }
    defer { scanner_free_string(result) }
    let reply = String(cString: result)
    guard reply.first == "+" else { throw ScanProcessing.failure(String(reply.dropFirst())) }
    return folder.appendingPathComponent("原片").appendingPathComponent(String(reply.dropFirst()))
}
