import SwiftUI
import AppKit

private func polygon(_ points: [[CGFloat]], _ size: CGSize) -> Path {
    var path = Path()
    for pair in points where pair.count == 2 {
        let point = CGPoint(x: pair[0] * size.width, y: pair[1] * size.height)
        if path.isEmpty { path.move(to: point) } else { path.addLine(to: point) }
    }
    path.closeSubpath()
    return path
}

private struct BookBounds: PreferenceKey {
    static let defaultValue: [String: Anchor<CGRect>] = [:]
    static func reduce(value: inout [String: Anchor<CGRect>], nextValue: () -> [String: Anchor<CGRect>]) {
        value.merge(nextValue(), uniquingKeysWith: { _, new in new })
    }
}

extension View {
    func animateBookPages(_ book: BookSession) -> some View {
        overlayPreferenceValue(BookBounds.self) { anchors in
            GeometryReader { proxy in
                if let region = anchors["preview"] {
                    ForEach(book.flights) { flight in
                        let dest = anchors[flight.pageID].map { proxy[$0] }
                        BookFlightView(flight: flight, picture: proxy[region], target: dest)
                    }
                }
            }.allowsHitTesting(false)
        }
    }
}

struct BookOverlay: View {
    @ObservedObject var book: BookSession
    let size: CGSize
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorSchemeContrast) private var contrast
    var body: some View {
        ZStack {
            ForEach(Array(book.regions.enumerated()), id: \.offset) { _, region in
                let line = polygon(region.outline, size)
                let green = region.id != nil
                let color: Color = green ? .green : .blue
                line.fill(color.opacity(opaque ? 0 : (green ? 0.13 : 0.19)))
                line.stroke(.black.opacity(0.8), lineWidth: contrast == .increased ? 7 : 5)
                line.stroke(color, style: StrokeStyle(lineWidth: contrast == .increased ? 4 : 2.5, lineJoin: .round, dash: green ? [] : [12, 4]))
                if let key = region.id, let index = book.pages.firstIndex(where: { $0.id == key }) {
                    Label("\(index + 1)", systemImage: "checkmark")
                        .font(.headline.bold()).foregroundStyle(.white)
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(Color(red: 0.02, green: 0.40, blue: 0.25), in: Capsule())
                        .accessibilityLabel(L("第 {0} 页已收录", index + 1))
                        .position(x: line.boundingRect.midX, y: line.boundingRect.midY)
                }
            }
        }
        .frame(width: size.width, height: size.height)
        .anchorPreference(key: BookBounds.self, value: .bounds) { ["preview": $0] }
        .allowsHitTesting(false)
    }
}

private struct BookFlightView: View {
    let flight: BookFlight
    let picture: CGRect
    let target: CGRect?
    @State private var landed = false
    @Environment(\.accessibilityReduceMotion) private var reduced
    var body: some View {
        let box = polygon(flight.outline, picture.size).boundingRect
            .offsetBy(dx: picture.minX, dy: picture.minY)
        Image(nsImage: flight.image)
            .resizable().scaledToFit().shadow(radius: 6)
            .frame(width: landed ? 60 : box.width, height: landed ? 80 : box.height)
            .position(x: landed ? (target?.midX ?? picture.midX) : box.midX,
                      y: landed ? (target?.midY ?? picture.maxY + 36) : box.midY)
            .opacity(reduced ? 0 : 0.94)
            .task {
                try? await Task.sleep(for: .milliseconds(80))
                withAnimation(.easeInOut(duration: 0.50)) { landed = true }
            }
    }
}

struct BookShelf: View {
    @Environment(\.accessibilityReduceMotion) private var reduced
    @ObservedObject var book: BookSession
    var body: some View {
        HStack(spacing: 12) {
            VStack(spacing: 2) {
                Text("\(book.pages.count)").font(.title.bold()).monospacedDigit()
                Text(L("已收录")).font(.caption).foregroundStyle(.secondary)
            }.frame(minWidth: 50)
            Divider().frame(height: 60)
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    LazyHStack(spacing: 8) {
                        ForEach(Array(book.pages.enumerated()), id: \.element.id) { index, page in
                            Button { book.selection = page.id } label: {
                                ZStack(alignment: .bottom) {
                                    Image(nsImage: page.image).resizable().scaledToFit()
                                        .frame(width: 58, height: 76)
                                    Text("\(index + 1)").font(.caption2.monospacedDigit())
                                        .foregroundStyle(.white).padding(.horizontal, 6).padding(.vertical, 1)
                                        .background(.black.opacity(0.72), in: Capsule())
                                }.padding(3)
                                .background(.quaternary, in: RoundedRectangle(cornerRadius: 6))
                                .overlay(RoundedRectangle(cornerRadius: 6)
                                    .stroke(book.selection == page.id ? Color.accentColor : .clear, lineWidth: 2))
                            }.buttonStyle(.plain).id(page.id)
                            .anchorPreference(key: BookBounds.self, value: .bounds) { [page.id: $0] }
                            .help(L("第 {0} 页 · 选中后可查看、调序或重扫", index+1))
                            .accessibilityLabel(L("第 {0} 页", index+1))
                        }
                    }.padding(3)
                }
                .onChange(of: book.selection) { _, value in
                    if let value { withAnimation(reduced ? nil : .default) { proxy.scrollTo(value) } }
                }
            }
        }.frame(height: 90).padding(.horizontal, 8)
    }
}
