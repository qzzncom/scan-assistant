import AppKit
import SwiftUI

/// This is the wire format of the Rust reducer, not another preference store.
struct ScanSettings: Codable, Equatable {
    let workflow: String
    let seconds: Int
    let bookLayout, bookColor, cropAlgorithm, manualCropA4Orientation: String
    let cropEnabled, lockManualCropToA4: Bool
    let enhancement, lastWhitening, whiteningTone, smartTone: String
    let whiteningStrength, smartStrength: Double
    let smartFlatten, smartPDF, copyAfterCapture, textDeskew, flatEnabled: Bool
}
struct ShellReply: Decodable, Equatable {
    let settings: ScanSettings
    let active, locked, canChoose, canPreview, canPrimary, canExport: Bool
    let remaining: Int
    var effect: String
}

@MainActor
final class NativeShell: ObservableObject {
    private let session: OpaquePointer
    @Published private(set) var state: ShellReply
    @Published private(set) var organizer: [String:Any] = [:]
    private(set) var report: URL?
    private static weak var mounted: NativeShell?
    fileprivate var onAction: ((String, Any) -> Void)?
    fileprivate var canvas: NSHostingView<AnyView>?
    fileprivate var content: AnyView = AnyView(EmptyView())

    init() {
        let defaults = UserDefaults.standard
        var values = [String: Any]()
        for (key, value) in defaults.dictionaryRepresentation() where key.hasPrefix("scan.") {
            if value is String || value is NSNumber { values[String(key.dropFirst(5))] = value }
        }
        if values["workflow"] == nil && defaults.bool(forKey: "scan.bookMode") { values["workflow"] = "book" }
        let json = (try? JSONSerialization.data(withJSONObject: values)) ?? Data("{}".utf8)
        session = String(decoding: json, as: UTF8.self).withCString { scanner_create($0) }
        guard let first = Self.read(session, name: "sync", value: false, status: [:]) else {
            fatalError(L("扫描组件的设置格式不匹配"))
        }
        state = first
        organize("init")
    }

    func organize(_ key: String, _ value: Any = true) {
        guard let data = try? JSONSerialization.data(withJSONObject: ["key": key, "value": value] as [String:Any]),
              let bytes = String(decoding:data, as:UTF8.self).withCString({ scanner_organize(session,$0) })
        else { return }
        defer { scanner_free_string(bytes) }
        guard let result = try? JSONSerialization.jsonObject(with: Data(String(cString:bytes).utf8)) as? [String:Any],
              let info = result["info"] as? [String:Any] else { return }
        report = (result["report"] as? String).map { URL(fileURLWithPath:$0) }
        organizer = info
    }
    func detach() {
        onAction = nil
        content = AnyView(EmptyView())
        canvas?.rootView = content
    }
    deinit { scanner_destroy(session) }

    fileprivate func mount() -> NSView {
        Self.mounted = self
        return Unmanaged<NSView>.fromOpaque(scanner_mount(session)).takeUnretainedValue()
    }

    fileprivate static func makeView(_ preview: Bool) -> NSView {
        guard let shell = mounted else { return NSView() }
        if preview {
            let view = NSHostingView(rootView: shell.content)
            view.sizingOptions = []
            shell.canvas = view
            return view
        }
        let control = ScannerControl()
        control.actionHandler = { [weak shell] id, value in shell?.onAction?(id, value) }
        return control
    }

    private static func read(_ session: OpaquePointer, name: String, value: Any, status: [String: Any])
        -> ShellReply?
    {
        let body: [String: Any] = [
            "name": name, "value": value, "status": status, "now": ProcessInfo.processInfo.systemUptime,
        ]
        guard let json = try? JSONSerialization.data(withJSONObject: body),
            let bytes = String(decoding: json, as: UTF8.self).withCString({ scanner_send(session, $0) })
        else { return nil }
        return try? JSONDecoder().decode(ShellReply.self, from: Data(String(cString: bytes).utf8))
    }

    func send(_ name: String, _ value: Any, status: [String: Any]) -> String {
        guard var next = Self.read(session, name: name, value: value, status: status) else { return "invalid" }
        let effect = next.effect
        next.effect = ""
        if next.settings != state.settings,
            let data = try? JSONEncoder().encode(next.settings),
            let pairs = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        {
            let defaults = UserDefaults.standard
            for (name, value) in pairs {
                let key = "scan." + name
                if let old = defaults.object(forKey: key) as? NSObject, old.isEqual(value) { continue }
                defaults.set(value, forKey: key)
            }
        }
        if state != next { state = next }
        return effect
    }
}

struct WorkspaceView: NSViewRepresentable {
    let shell: NativeShell
    let preview: AnyView
    let action: (String, Any) -> Void
    func makeNSView(context: Context) -> NSView {
        shell.content = preview
        shell.onAction = action
        return shell.mount()
    }
    func updateNSView(_ view: NSView, context: Context) {
        shell.onAction = action
        shell.content = preview
        shell.canvas?.rootView = preview
    }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: NSView, context: Context) -> CGSize? {
        proposal.replacingUnspecifiedDimensions(by: CGSize(width: 1140, height: 780))
    }
}

@MainActor @_cdecl("scanner_make_native")
func makeNative(_ preview: Bool) -> UnsafeMutableRawPointer {
    Unmanaged.passRetained(NativeShell.makeView(preview)).toOpaque()
}

@MainActor @_cdecl("scanner_apply_native")
func applyNative(_ ptr: UnsafeRawPointer, _ spec: UnsafePointer<CChar>) {
    let view = Unmanaged<NSView>.fromOpaque(ptr).takeUnretainedValue()
    guard let control = view as? ScannerControl,
        let data = try? JSONSerialization.jsonObject(with: Data(String(cString: spec).utf8)) as? [String: Any]
    else { return }
    control.apply(data)
}

// AppKit leaf widgets mounted in NSH rows. They know nothing about scanning.
@MainActor
final class ScannerControl: NSView {
    var actionHandler: ((String, Any) -> Void)?
    private var id = "", kind = ""
    private var widget: NSControl?
    private var items = [[String]]()
    private let readout = NSTextField(labelWithString: "")
    override var isFlipped: Bool { true }
    override func layout() {
        super.layout()
        guard let widget else { return }
        let h = min(bounds.height, max(20, widget.intrinsicContentSize.height))
        var w = bounds.width
        var x: CGFloat = 0
        if kind == "slider" { w = max(0, w - 52) }
        if kind == "stepper" || kind == "toggle" {
            w = min(bounds.width, widget.intrinsicContentSize.width)
            x = bounds.width - w
        }
        if kind == "disclosure" { w = min(bounds.width, widget.intrinsicContentSize.width) }
        widget.frame = NSRect(x: x, y: (bounds.height - h) / 2, width: w, height: h)
        if readout.superview != nil {
            let width = kind == "slider" ? 48 : max(0, x - 8)
            let labelH = readout.intrinsicContentSize.height
            readout.frame = NSRect(
                x: kind == "slider" ? bounds.width - width : 0, y: (bounds.height - labelH) / 2, width: width,
                height: labelH)
        }
    }
    func apply(_ spec: [String: Any]) {
        guard let key = spec["id"] as? String, let type = spec["kind"] as? String else { return }
        let title = spec["title"] as? String ?? ""
        let options = spec["items"] as? [[String]] ?? []
        let value = spec["value"]
        if widget == nil || type != kind || items != options {
            widget?.removeFromSuperview()
            readout.removeFromSuperview()
            kind = type
            items = options
            let labels = items.compactMap { $0.last }
            let control: NSControl
            switch type {
            case "toggle": control = NSSwitch()
            case "segments":
                let segments = NSSegmentedControl(
                    labels: labels, trackingMode: .selectOne, target: nil, action: nil)
                segments.segmentDistribution = .fillEqually
                control = segments
            case "choice":
                let popup = NSPopUpButton(frame: .zero, pullsDown: false)
                popup.addItems(withTitles: labels)
                control = popup
            case "stepper":
                let stepper = NSStepper()
                stepper.minValue = 2
                stepper.maxValue = 120
                stepper.valueWraps = false
                control = stepper
            case "slider":
                let slider = NSSlider(value: 0, minValue: 0, maxValue: 100, target: nil, action: nil)
                slider.isContinuous = true
                control = slider
            default:
                let button = NSButton(title: title, target: nil, action: nil)
                button.bezelStyle = .rounded
                if type == "primary" {
                    button.bezelColor = .controlAccentColor
                    button.controlSize = .large
                    button.font = .systemFont(ofSize: 13, weight: .semibold)
                }
                if type == "folder" || type == "disclosure" {
                    button.isBordered = false
                    button.alignment = .left
                    button.imagePosition = .imageLeading
                    button.imageHugsTitle = true
                    button.contentTintColor = .labelColor
                    button.lineBreakMode = .byTruncatingMiddle
                    if type == "folder" {
                        button.image = NSImage(systemSymbolName: "folder", accessibilityDescription: nil)
                        button.contentTintColor = .controlAccentColor
                    }
                }
                control = button
            }
            widget = control
            addSubview(control)
            control.target = self
            control.action = #selector(changed(_:))
            if type == "slider" || type == "stepper" {
                readout.alignment = .right
                readout.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
                addSubview(readout)
            }
        }
        id = key
        guard let widget else { return }
        widget.identifier = NSUserInterfaceItemIdentifier(key)
        widget.setAccessibilityLabel(title)
        widget.isEnabled = spec["enabled"] as? Bool ?? false
        let index = items.firstIndex { $0.first == value as? String } ?? 0
        if let popup = widget as? NSPopUpButton {
            popup.selectItem(at: index)
        } else if let segments = widget as? NSSegmentedControl {
            segments.selectedSegment = index
        } else if let toggle = widget as? NSSwitch {
            toggle.state = (value as? Bool == true) ? .on : .off
        } else if let button = widget as? NSButton {
            button.title = title
            if type == "folder" { button.toolTip = title }
            if type == "disclosure" {
                let open = value as? Bool == true
                button.image = NSImage(
                    systemSymbolName: open ? "chevron.down" : "chevron.right", accessibilityDescription: nil)
                button.setAccessibilityLabel(title + (open ? L("，已展开") : L("，已折叠")))
            }
        } else if let number = value as? NSNumber {
            widget.integerValue = number.intValue
            readout.stringValue = type == "slider" ? "\(number.intValue)%" : L("每 {0} 秒", number.intValue)
        }
        needsLayout = true
    }
    @objc private func changed(_ sender: NSControl) {
        guard sender.isEnabled else { return }
        var value: Any = true
        if let popup = sender as? NSPopUpButton {
            guard items.indices.contains(popup.indexOfSelectedItem) else { return }
            value = items[popup.indexOfSelectedItem][0]
        } else if let segments = sender as? NSSegmentedControl {
            guard items.indices.contains(segments.selectedSegment) else { return }
            value = items[segments.selectedSegment][0]
        } else if let toggle = sender as? NSSwitch {
            value = toggle.state == .on
        } else if kind == "stepper" {
            value = sender.integerValue
        } else if kind == "slider" {
            let snapped = Int((sender.doubleValue / 5).rounded()) * 5
            sender.integerValue = snapped
            value = snapped
        }
        actionHandler?(id, value)
    }
}

// Use the same language and message templates as the Rust controls and workers.
var scannerLanguage: String {
    let code = scanner_language()
    defer { scanner_free_string(code) }
    return String(cString: code)
}

func L(_ source: String, _ args: Any...) -> String {
    let template = source.withCString { key -> String in
        guard let result = scanner_translate(key) else { return source }
        defer { scanner_free_string(result) }
        return String(cString: result)
    }
    guard !args.isEmpty else { return template }
    // Substitute once, even if a filename contains another placeholder.
    return template.replacing(#/\{([0-9]+)\}/#) { match in
        guard let i = Int(match.1), args.indices.contains(i) else { return String(match.0) }
        return String(describing: args[i])
    }
}
