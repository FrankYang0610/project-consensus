import SwiftUI

struct ForumPostCommentCard: View {
    let comment: ForumPostComment
    let replyToDisplayName: String?
    let translatedContent: String?
    let isTranslating: Bool
    let onToggleLike: () -> Void
    let onReply: () -> Void
    let onToggleTranslate: () -> Void
    let onDelete: (() -> Void)?

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidCard(cornerRadius: 16, padding: 13) {
            VStack(alignment: .leading, spacing: 9) {
                HStack(spacing: 8) {
                    if !comment.safeIsAnonymous, let authorId = comment.author?.id, !authorId.isEmpty {
                        NavigationLink {
                            PublicUserProfileView(userId: authorId)
                        } label: {
                            authorHeader
                        }
                        .buttonStyle(.plain)
                    } else {
                        authorHeader
                    }

                    Spacer()

                    Menu {
                        Button(action: onReply) {
                            Label(l10n.t("reviews.replyingTo"), systemImage: "arrowshape.turn.up.left")
                        }
                        Button(action: onToggleTranslate) {
                            Label(
                                translatedContent == nil ? l10n.t("common.translate") : l10n.t("common.showOriginal"),
                                systemImage: "translate"
                            )
                        }
                        if let onDelete {
                            Divider()
                            Button(role: .destructive, action: onDelete) {
                                Label(l10n.t("common.delete"), systemImage: "trash")
                            }
                        }
                    } label: {
                        Image(systemName: "ellipsis")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .frame(width: 28, height: 28)
                    }
                }

                RichTextView(html: translatedContent ?? comment.content, font: .subheadline)

                HStack(spacing: 14) {
                    Button(action: onToggleLike) {
                        Label("\(comment.likesCount)", systemImage: comment.safeIsLiked ? "heart.fill" : "heart")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(comment.safeIsLiked ? .red : .secondary)
                    }
                    .buttonStyle(.plain)

                    Button(action: onReply) {
                        Label(l10n.t("reviews.replyingTo"), systemImage: "arrowshape.turn.up.left")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)

                    if isTranslating {
                        ProgressView().controlSize(.mini)
                    }
                    Spacer()
                }
            }
        }
    }

    private var authorHeader: some View {
        HStack(spacing: 8) {
            LiquidAvatarView(
                urlString: comment.author?.avatar,
                name: displayName,
                isAnonymous: comment.safeIsAnonymous,
                size: 28
            )
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    Text(displayName)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                    if let target = replyToDisplayName {
                        Image(systemName: "arrowshape.turn.up.left.fill")
                            .font(.system(size: 9))
                            .foregroundStyle(.tertiary)
                        Text(target)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Text(ConsensusDateFormatter.relative(comment.createdAt))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var displayName: String {
        comment.safeIsAnonymous ? l10n.t("common.anonymous") : (comment.author?.name ?? l10n.t("common.anonymous"))
    }
}
