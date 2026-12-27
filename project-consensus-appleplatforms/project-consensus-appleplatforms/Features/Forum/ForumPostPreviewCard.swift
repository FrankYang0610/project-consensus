import SwiftUI

struct ForumPostPreviewCard: View {
    let post: ForumPost
    var onTagTapped: ((String) -> Void)? = nil
    var onToggleLike: (() async -> Void)? = nil

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidCard(cornerRadius: 20, padding: 16) {
            VStack(alignment: .leading, spacing: 12) {
                authorRow
                titleAndSnippet
                if !post.tags.isEmpty {
                    tagsRow
                }
                footer
            }
        }
    }

    private var authorRow: some View {
        HStack(spacing: 10) {
            LiquidAvatarView(
                urlString: post.author.avatar,
                name: displayName,
                isAnonymous: post.safeIsAnonymous,
                size: 34
            )
            VStack(alignment: .leading, spacing: 2) {
                Text(displayName)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                HStack(spacing: 4) {
                    Text(ConsensusDateFormatter.relative(post.safeUpdatedAt))
                    if post.safeIsEdited {
                        Text("·")
                        Text(l10n.t("common.edited"))
                    }
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
            }
            Spacer()
        }
    }

    private var titleAndSnippet: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(post.title)
                .font(.headline.weight(.semibold))
                .foregroundStyle(.primary)
                .lineLimit(2)
                .multilineTextAlignment(.leading)

            let snippet = htmlToPlainText(post.content)
            if !snippet.isEmpty {
                Text(snippet)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(3)
                    .multilineTextAlignment(.leading)
            }
        }
    }

    private var tagsRow: some View {
        FlowLayout(spacing: 6) {
            ForEach(post.tags, id: \.self) { tag in
                if let onTagTapped {
                    Button {
                        onTagTapped(tag)
                    } label: {
                        LiquidPill(text: "#\(tag)", tint: .accentColor)
                    }
                    .buttonStyle(.plain)
                } else {
                    LiquidPill(text: "#\(tag)", tint: .accentColor)
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 14) {
            if let onToggleLike {
                Button {
                    Task { await onToggleLike() }
                } label: {
                    Label("\(post.likesCount)", systemImage: post.safeIsLiked ? "heart.fill" : "heart")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(post.safeIsLiked ? .red : .secondary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .liquidGlassCapsule(
                            tint: post.safeIsLiked ? .red.opacity(0.22) : nil,
                            interactive: true
                        )
                }
                .buttonStyle(.plain)
            } else {
                Label("\(post.likesCount)", systemImage: post.safeIsLiked ? "heart.fill" : "heart")
                    .font(.caption)
                    .foregroundStyle(post.safeIsLiked ? .red : .secondary)
            }

            Label("\(post.commentsCount)", systemImage: "bubble.left")
                .font(.caption)
                .foregroundStyle(.secondary)

            Spacer()
        }
    }

    private var displayName: String {
        post.safeIsAnonymous ? l10n.t("common.anonymous") : post.author.name
    }
}
