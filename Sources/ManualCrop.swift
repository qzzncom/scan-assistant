import SwiftUI

enum A4CropOrientation: String, CaseIterable, Identifiable {
    case portrait, landscape

    var id: Self { self }
    var title: String { self == .portrait ? L("竖版") : L("横版") }
    var aspectRatio: CGFloat { self == .portrait ? 210.0 / 297.0 : 297.0 / 210.0 }
}

/// Normalized in the displayed image, with the origin at its upper left.
struct ManualCrop: RawRepresentable, Sendable {
    let rect: CGRect
    static let initial = ManualCrop(rect: CGRect(x: 0.15, y: 0.1, width: 0.7, height: 0.8))

    init(rect: CGRect) { self.rect = rect }

    init?(rawValue: String) {
        let values = rawValue.split(separator: ",").compactMap { Double($0) }
        guard values.count == 4, values.allSatisfy({ $0.isFinite }),
              values[0] >= 0, values[1] >= 0, values[2] > 0, values[3] > 0,
              values[0] + values[2] <= 1.000001, values[1] + values[3] <= 1.000001 else { return nil }
        rect = CGRect(x: values[0], y: values[1], width: values[2], height: values[3])
    }

    var rawValue: String {
        [rect.minX, rect.minY, rect.width, rect.height].map { String(Double($0)) }.joined(separator: ",")
    }

    var rotatedRight: Self { transform(in: .zero, corner: -2) }

    func transform(in size: CGSize, translation: CGSize = .zero,
                   corner: Int32, aspect: CGFloat? = nil) -> Self {
        let box = ScanRect(x: rect.minX, y: rect.minY, w: rect.width, h: rect.height)
        let next = scanner_box(box, size.width, size.height, translation.width, translation.height,
                               corner, aspect ?? 0)
        return Self(rect: CGRect(x: next.x, y: next.y, width: next.w, height: next.h))
    }

    func inSource(rotation: Int) -> Self {
        var selection = self
        for _ in 0..<((4 - rotation % 4) % 4) { selection = selection.rotatedRight }
        return selection
    }

    func crop(_ image: CGImage) -> CGImage? {
        let bounds = CGRect(x: 0, y: 0, width: image.width, height: image.height)
        let pixels = inImage(of: bounds.size).integral.intersection(bounds)
        guard !pixels.isEmpty else { return nil }
        return image.cropping(to: pixels)
    }

    func inImage(of size: CGSize) -> CGRect {
        CGRect(x: rect.minX * size.width, y: rect.minY * size.height,
               width: rect.width * size.width, height: rect.height * size.height)
    }

    func fitted(to aspectRatio: CGFloat, in size: CGSize) -> Self {
        transform(in: size, corner: -1, aspect: aspectRatio)
    }
}

struct ManualCropOverlay: View {
    @Binding var selection: ManualCrop
    let size: CGSize
    let editable: Bool
    let aspectRatio: CGFloat?
    @GestureState private var drag: ManualCrop?

    private enum Corner: CaseIterable {
        case topLeft, topRight, bottomLeft, bottomRight

        var left: Bool { self == .topLeft || self == .bottomLeft }
        var top: Bool { self == .topLeft || self == .topRight }
    }

    var body: some View {
        let rect = (drag ?? selection).inImage(of: size)
        let handleSize = min(26, min(rect.width, rect.height) * 0.8)
        ZStack(alignment: .topLeading) {
            Path { path in
                path.addRect(CGRect(origin: .zero, size: size))
                path.addRect(rect)
            }.fill(.black.opacity(0.45), style: FillStyle(eoFill: true))
                .allowsHitTesting(false)
            Rectangle()
                .fill(.clear)
                .overlay { Rectangle().strokeBorder(.black.opacity(0.65), lineWidth: 4) }
                .overlay { Rectangle().strokeBorder(.yellow, lineWidth: 2) }
                .contentShape(Rectangle())
                .frame(width: rect.width, height: rect.height)
                .position(x: rect.midX, y: rect.midY)
                .gesture(moveOrResize())
                .help(L("拖动框内移动位置"))
            if editable {
                ForEach(Corner.allCases, id: \.self) { corner in
                    ZStack {
                        Circle().fill(.yellow)
                            .overlay { Circle().strokeBorder(.black.opacity(0.65), lineWidth: 1) }
                            .frame(width: min(13, handleSize), height: min(13, handleSize))
                    }
                    .frame(width: handleSize, height: handleSize)
                    .contentShape(Rectangle())
                    .position(x: corner.left ? rect.minX : rect.maxX, y: corner.top ? rect.minY : rect.maxY)
                    .gesture(moveOrResize(corner))
                    .help(L("拖动角点调整大小"))
                }
            }
        }
        .frame(width: size.width, height: size.height)
        .coordinateSpace(name: "manual-crop-preview")
        .allowsHitTesting(editable)
    }

    private func moveOrResize(_ corner: Corner? = nil) -> some Gesture {
        DragGesture(minimumDistance: 1, coordinateSpace: .named("manual-crop-preview"))
            .updating($drag) { value, state, _ in
                state = adjusted(by: value.translation, corner: corner)
            }
            .onEnded { value in
                selection = adjusted(by: value.translation, corner: corner)
            }
    }

    private func adjusted(by translation: CGSize, corner: Corner?) -> ManualCrop {
        let code: Int32 = corner.map { ($0.top ? 1 : 3) + ($0.left ? 0 : 1) } ?? 0
        return selection.transform(in: size, translation: translation, corner: code, aspect: aspectRatio)
    }
}
