import AppKit
import SwiftUI

enum ScanWorkflow: String, CaseIterable, Identifiable {
    case single, timed, book
    var id: Self { self }
    var title: String {
        switch self {
        case .single: L("单拍")
        case .timed: L("定时连拍")
        case .book: L("智能连扫")
        }
    }
}

struct ScanActions: FocusedValueKey {
    typealias Value = ScanActions
    let mode: Binding<ScanWorkflow>
    let locked: Bool
    let canChangeFolder: Bool
    let folder: URL?
    let rotate: () -> Void
    let camera: () -> Void
    let choose: () -> Void
    let canPreview: Bool
    let preview: () -> Void
    let canPrimary: Bool
    let primary: () -> Void
    let canExport: Bool
    let export: () -> Void
}
extension FocusedValues {
    var scanActions: ScanActions? {
        get { self[ScanActions.self] }
        set { self[ScanActions.self] = newValue }
    }
}

struct ScanCommands: Commands {
    @ObservedObject var language: AppLanguage
    @Environment(\.openWindow) private var openWindow
    @FocusedValue(\.scanActions) private var actions
    var body: some Commands {
        CommandGroup(replacing: .appInfo) {
            Button(L("关于") + " " + L("高拍扫描助手")) { openWindow(id: "about") }
        }
        CommandMenu(L("扫描")) {
            if let a = actions {
                Picker(L("拍摄方式"), selection: a.mode) {
                    ForEach(ScanWorkflow.allCases) { Text($0.title).tag($0) }
                }.pickerStyle(.inline).disabled(a.locked)
                Divider()
                Button(L("拍摄或暂停"), action: a.primary).keyboardShortcut(.space, modifiers: []).disabled(!a.canPrimary)
                Button(L("导出可搜索 PDF"), action: a.export).keyboardShortcut("e").disabled(!a.canExport)
                Divider()
                Button(L("顺时针旋转"), action: a.rotate).keyboardShortcut("r").disabled(a.locked)
                Button(L("摄像头设置"), action: a.camera).keyboardShortcut(",", modifiers: [.command, .shift])
                    .disabled(a.locked)
                Button(L("预览效果"), action: a.preview).keyboardShortcut("p", modifiers: [.command, .shift])
                    .disabled(!a.canPreview)
                Divider()
                Button(L("选择保存文件夹…"), action: a.choose).disabled(!a.canChangeFolder)
                Button(L("在访达中打开")) { if let folder = a.folder { NSWorkspace.shared.open(folder) } }
                    .disabled(a.folder == nil)
            }
        }
    }
}
