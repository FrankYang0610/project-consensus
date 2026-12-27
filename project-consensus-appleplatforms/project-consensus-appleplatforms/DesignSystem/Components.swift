import SwiftUI
import NukeUI

// MARK: - Badges & Filter Chips

struct LiquidPill: View {
    let text: String
    var systemImage: String? = nil
    var tint: Color? = nil

    var body: some View {
        HStack(spacing: 4) {
            if let systemImage {
                Image(systemName: systemImage)
                    .font(.caption2.weight(.semibold))
            }
            Text(text)
                .font(.caption.weight(.medium))
                .lineLimit(1)
        }
        .foregroundStyle(tint ?? .primary)
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background((tint ?? .secondary).opacity(0.12), in: Capsule())
    }
}

struct LiquidInteractiveFilterChip: View {
    let title: String
    let isSelected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(isSelected ? .semibold : .medium))
                .foregroundStyle(isSelected ? .white : .primary)
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .liquidGlassCapsule(
                    tint: isSelected ? .accentColor : nil,
                    interactive: true
                )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Avatar & Account Toolbar Button

struct LiquidAvatarView: View {
    let urlString: String?
    let name: String
    let isAnonymous: Bool
    var size: CGFloat = 36

    var body: some View {
        Group {
            if !isAnonymous, let urlString, urlString.hasPrefix("http"), let url = URL(string: urlString) {
                LazyImage(url: url) { state in
                    if let image = state.image {
                        image.resizable().scaledToFill()
                    } else {
                        initialsView
                    }
                }
            } else {
                initialsView
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
        .overlay {
            Circle()
                .strokeBorder(.white.opacity(0.28), lineWidth: 0.75)
        }
    }

    private var initialsView: some View {
        let initial = isAnonymous ? "?" : String(name.trimmingCharacters(in: .whitespaces).prefix(1)).uppercased()
        return Circle()
            .fill(
                LinearGradient(
                    colors: [Color.accentColor.opacity(0.24), Color.secondary.opacity(0.16)],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
            )
            .overlay {
                Text(initial.isEmpty ? "?" : initial)
                    .font(.system(size: size * 0.4, weight: .semibold, design: .rounded))
                    .foregroundStyle(.primary.opacity(0.75))
            }
    }
}

struct AccountToolbarButton: View {
    @Environment(AuthStore.self) private var auth

    var body: some View {
        Button {
            auth.showProfileSheet = true
        } label: {
            if let user = auth.currentUser {
                LiquidAvatarView(
                    urlString: user.avatar,
                    name: user.nickname,
                    isAnonymous: false,
                    size: 28
                )
            } else {
                Image(systemName: "person.crop.circle")
                    .font(.title3)
            }
        }
        .accessibilityLabel(LocalizationManager.shared.t("profile.title"))
    }
}

// MARK: - Rating & Stat Tiles

struct StarRatingView: View {
    let rating10: Double
    var starSize: CGFloat = 12
    var showNumber: Bool = true

    var body: some View {
        HStack(spacing: 4) {
            HStack(spacing: 1.5) {
                let score5 = rating10 / 2.0
                ForEach(0..<5, id: \.self) { i in
                    Image(systemName: starName(index: i, score: score5))
                        .font(.system(size: starSize))
                        .foregroundStyle(.orange)
                }
            }
            if showNumber {
                Text(String(format: "%.1f", rating10))
                    .font(.subheadline.weight(.bold).monospacedDigit())
            }
        }
    }

    private func starName(index: Int, score: Double) -> String {
        let diff = score - Double(index)
        if diff >= 0.75 { return "star.fill" }
        if diff >= 0.25 { return "star.leadinghalf.filled" }
        return "star"
    }
}

struct LiquidStatTile: View {
    let value: String
    let label: String
    var accent: Color = .primary

    var body: some View {
        VStack(spacing: 2) {
            Text(value)
                .font(.title3.weight(.bold).monospacedDigit())
                .foregroundStyle(accent)
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 8)
        .padding(.horizontal, 6)
        .concentricRowSurface()
    }
}

/// Clean horizontal stat divider bar (avoids nested gray boxes inside cards).
struct LiquidInlineStatsStrip: View {
    struct Item: Identifiable {
        let id = UUID()
        let value: String
        let label: String
        var accent: Color = .primary
    }

    let items: [Item]

    var body: some View {
        HStack(spacing: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                VStack(spacing: 2) {
                    Text(item.value)
                        .font(.headline.weight(.bold).monospacedDigit())
                        .foregroundStyle(item.accent)
                    Text(item.label)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity)

                if index < items.count - 1 {
                    Divider()
                        .frame(height: 24)
                }
            }
        }
        .padding(.vertical, 4)
    }
}

// MARK: - Course Attributes Grid

struct CourseAttributesGrid: View {
    let attributes: CourseReviewAttributes
    var compact: Bool = false

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        let items: [(String, String, Color)] = [
            attributes.difficulty.map { (l10n.t("attr.difficulty"), l10n.localizedAttributeValue($0), colorForDifficulty($0)) },
            attributes.workload.map { (l10n.t("attr.workload"), l10n.localizedAttributeValue($0), colorForWorkload($0)) },
            attributes.grading.map { (l10n.t("attr.grading"), l10n.localizedAttributeValue($0), colorForGrading($0)) },
            attributes.gain.map { (l10n.t("attr.gain"), l10n.localizedAttributeValue($0), colorForGain($0)) }
        ].compactMap { $0 }

        if !items.isEmpty {
            HStack(spacing: compact ? 6 : 8) {
                ForEach(items, id: \.0) { label, value, color in
                    VStack(alignment: .center, spacing: compact ? 2 : 3) {
                        Text(label)
                            .font(.system(size: compact ? 9 : 10, weight: .medium))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        Text(value)
                            .font(.system(size: compact ? 11 : 12, weight: .semibold))
                            .foregroundStyle(color)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, compact ? 4 : 6)
                    .padding(.vertical, compact ? 6 : 8)
                    .background(
                        color.opacity(0.1),
                        in: ConcentricRectangle(corners: .concentric(minimum: 10), isUniform: true)
                    )
                }
            }
            .frame(maxWidth: .infinity)
        }
    }

    private func colorForDifficulty(_ val: String) -> Color {
        switch val {
        case "veryEasy", "easy": return .green
        case "medium": return .blue
        case "hard": return .orange
        case "veryHard": return .red
        default: return .secondary
        }
    }

    private func colorForWorkload(_ val: String) -> Color {
        switch val {
        case "light": return .green
        case "moderate": return .blue
        case "heavy": return .orange
        case "veryHeavy": return .red
        default: return .secondary
        }
    }

    private func colorForGrading(_ val: String) -> Color {
        switch val {
        case "lenient": return .green
        case "balanced": return .blue
        case "strict": return .orange
        case "killer": return .red
        default: return .secondary
        }
    }

    private func colorForGain(_ val: String) -> Color {
        switch val {
        case "high": return .green
        case "decent": return .blue
        case "low": return .orange
        default: return .secondary
        }
    }
}

// MARK: - Flow Layout

struct FlowLayout: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = computeRows(proposal: proposal, subviews: subviews)
        var height: CGFloat = 0
        var width: CGFloat = 0
        for (i, row) in rows.enumerated() {
            let rowHeight = row.map { $0.sizeThatFits(.unspecified).height }.max() ?? 0
            let rowWidth = row.reduce(CGFloat(0)) { $0 + $1.sizeThatFits(.unspecified).width } + spacing * CGFloat(max(0, row.count - 1))
            width = max(width, rowWidth)
            height += rowHeight
            if i < rows.count - 1 { height += spacing }
        }
        return CGSize(width: proposal.width ?? width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let rows = computeRows(proposal: proposal, subviews: subviews)
        var y = bounds.minY
        for row in rows {
            let rowHeight = row.map { $0.sizeThatFits(.unspecified).height }.max() ?? 0
            var x = bounds.minX
            for subview in row {
                let size = subview.sizeThatFits(.unspecified)
                subview.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
                x += size.width + spacing
            }
            y += rowHeight + spacing
        }
    }

    private func computeRows(proposal: ProposedViewSize, subviews: Subviews) -> [[LayoutSubviews.Element]] {
        let maxWidth = proposal.width ?? .infinity
        var rows: [[LayoutSubviews.Element]] = [[]]
        var currentWidth: CGFloat = 0
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if currentWidth + size.width > maxWidth, !rows[rows.count - 1].isEmpty {
                rows.append([])
                currentWidth = 0
            }
            rows[rows.count - 1].append(subview)
            currentWidth += size.width + spacing
        }
        return rows
    }
}

// MARK: - Floating Liquid Glass Toast Overlay

struct LiquidToastBanner: View {
    let message: String

    var body: some View {
        Text(message)
            .font(.subheadline.weight(.medium))
            .padding(.horizontal, 18)
            .padding(.vertical, 10)
            .liquidGlassCapsule()
            .shadow(color: .black.opacity(0.15), radius: 12, y: 6)
            .transition(.move(edge: .top).combined(with: .opacity))
    }
}
