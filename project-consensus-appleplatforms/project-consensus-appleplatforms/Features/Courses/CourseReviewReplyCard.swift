import SwiftUI

struct CourseReviewReplyCard: View {
    let reply: CourseReviewReply
    let replyToDisplayName: String?
    let translatedContent: String?
    let isTranslating: Bool
    let onToggleLike: () -> Void
    let onReply: () -> Void
    let onToggleTranslate: () -> Void
    let onDelete: (() -> Void)?

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidCard(cornerRadius: 16, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    if !reply.safeIsAnonymous, let authorId = reply.author?.id, !authorId.isEmpty {
                        NavigationLink {
                            PublicUserProfileView(userId: authorId)
                        } label: {
                            LiquidAvatarView(urlString: reply.author?.avatarUrl, name: authorName, isAnonymous: false, size: 28)
                        }
                        .buttonStyle(.plain)
                    } else {
                        LiquidAvatarView(urlString: reply.author?.avatarUrl, name: authorName, isAnonymous: reply.safeIsAnonymous, size: 28)
                    }

                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 4) {
                            Text(authorName).font(.subheadline.weight(.semibold))
                            if let targetName = replyToDisplayName {
                                Text(l10n.t("reviews.repliesTo"))
                                    .font(.caption2)
                                    .foregroundStyle(.tertiary)
                                Text(targetName)
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        Text(ConsensusDateFormatter.relative(reply.createdAt))
                            .font(.caption2)
                            .foregroundStyle(.secondary)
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

                RichTextView(html: translatedContent ?? reply.content, font: .subheadline)

                HStack(spacing: 12) {
                    Button(action: onToggleLike) {
                        Label("\(reply.likes)", systemImage: reply.safeIsLiked ? "hand.thumbsup.fill" : "hand.thumbsup")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(reply.safeIsLiked ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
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

    private var authorName: String {
        reply.safeIsAnonymous ? l10n.t("common.anonymous") : (reply.author?.name ?? l10n.t("common.anonymous"))
    }
}
