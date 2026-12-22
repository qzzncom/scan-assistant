import AppKit
import UniformTypeIdentifiers

@MainActor
enum ScanClipboard {
    static func copyJPEG(_ data: Data, to pasteboard: NSPasteboard = .general) -> Bool {
        guard let bitmap = NSBitmapImageRep(data: data),
              let png = bitmap.representation(using: .png, properties: [:]) else { return false }
        let item = NSPasteboardItem()
        guard item.setData(png, forType: .png),
              item.setData(data, forType: NSPasteboard.PasteboardType(UTType.jpeg.identifier)) else { return false }
        if let tiff = bitmap.tiffRepresentation { item.setData(tiff, forType: .tiff) }
        pasteboard.clearContents()
        return pasteboard.writeObjects([item])
    }
}
