import SwiftUI
import NukeUI

struct RichTextView: View {
    let html: String
    var font: Font = .body

    @State private var inspectedImageURL: IdentifiableURL?

    private var blocks: [RichBlock] {
        HTMLBlockParser.parse(html)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(blocks) { block in
                switch block {
                case .text(_, let attr, let style):
                    textBlockView(attr, style: style)
                case .image(_, let url, let alt):
                    imageBlockView(url: url, alt: alt)
                case .divider:
                    Divider().padding(.vertical, 4)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .sheet(item: $inspectedImageURL) { item in
            ImageLightboxView(url: item.url)
        }
    }

    @ViewBuilder
    private func textBlockView(_ attr: AttributedString, style: RichBlock.TextBlockStyle) -> some View {
        switch style {
        case .body:
            Text(attr)
                .font(font)
                .foregroundStyle(.primary.opacity(0.92))
                .textSelection(.enabled)
        case .heading(let level):
            Text(attr)
                .font(level <= 1 ? .title3.weight(.bold) : (level == 2 ? .headline : .subheadline.weight(.semibold)))
                .foregroundStyle(.primary)
                .padding(.top, 4)
        case .quote:
            HStack(alignment: .top, spacing: 10) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(Color.accentColor.opacity(0.6))
                    .frame(width: 3)
                Text(attr)
                    .font(font)
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            .padding(.vertical, 6)
            .padding(.horizontal, 10)
            .background(.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        case .code:
            ScrollView(.horizontal, showsIndicators: false) {
                Text(attr)
                    .font(.system(.footnote, design: .monospaced))
                    .textSelection(.enabled)
                    .padding(12)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        case .listItem(let prefix):
            HStack(alignment: .top, spacing: 8) {
                Text(prefix)
                    .font(font.weight(.semibold))
                    .foregroundStyle(.tint)
                    .frame(minWidth: 16, alignment: .trailing)
                Text(attr)
                    .font(font)
                    .foregroundStyle(.primary.opacity(0.92))
                    .textSelection(.enabled)
            }
        }
    }

    private func imageBlockView(url: URL, alt: String?) -> some View {
        Button {
            inspectedImageURL = IdentifiableURL(url: url)
        } label: {
            LazyImage(url: url) { state in
                if let image = state.image {
                    image
                        .resizable()
                        .scaledToFit()
                        .frame(maxWidth: .infinity, maxHeight: 360, alignment: .leading)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay {
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .strokeBorder(.white.opacity(0.2), lineWidth: 0.75)
                        }
                } else if state.error != nil {
                    HStack(spacing: 8) {
                        Image(systemName: "photo.badge.exclamationmark")
                        Text(alt ?? url.lastPathComponent)
                            .lineLimit(1)
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .padding(12)
                    .background(.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                } else {
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(.primary.opacity(0.06))
                        .frame(height: 180)
                        .overlay { ProgressView() }
                }
            }
        }
        .buttonStyle(.plain)
    }
}

private struct IdentifiableURL: Identifiable {
    let url: URL
    var id: String { url.absoluteString }
}

// MARK: - Full-Screen Image Lightbox

struct ImageLightboxView: View {
    let url: URL
    @Environment(\.dismiss) private var dismiss
    @State private var scale: CGFloat = 1.0

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                LazyImage(url: url) { state in
                    if let image = state.image {
                        image
                            .resizable()
                            .scaledToFit()
                            .scaleEffect(scale)
                            .gesture(
                                MagnifyGesture()
                                    .onChanged { value in
                                        scale = max(1.0, min(4.0, value.magnification))
                                    }
                            )
                            .onTapGesture(count: 2) {
                                withAnimation(.spring) {
                                    scale = scale > 1.0 ? 1.0 : 2.2
                                }
                            }
                    } else if state.error != nil {
                        Image(systemName: "photo.badge.exclamationmark")
                            .font(.largeTitle)
                            .foregroundStyle(.white.opacity(0.6))
                    } else {
                        ProgressView().tint(.white)
                    }
                }
            }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: { Image(systemName: "xmark") }
                }
                ToolbarItem(placement: .primaryAction) {
                    ShareLink(item: url) { Image(systemName: "square.and.arrow.up") }
                }
            }
        }
    }
}
