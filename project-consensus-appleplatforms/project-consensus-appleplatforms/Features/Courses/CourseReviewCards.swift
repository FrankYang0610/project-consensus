import SwiftUI

// MARK: - Latest Reviews Preview Card

struct CourseReviewPreviewCard: View {
    let review: CourseReview
    var onToggleLike: (() async -> Void)? = nil

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidCard(cornerRadius: 20, padding: 0) {
            VStack(alignment: .leading, spacing: 0) {
                courseHeader
                Divider().opacity(0.6)
                VStack(alignment: .leading, spacing: 12) {
                    authorAndRating
                    if let attrs = review.attributes, attrs.hasAny {
                        CourseAttributesGrid(attributes: attrs, compact: true)
                    }
                    contentSection
                }
                .padding(16)
            }
        }
    }

    private var courseHeader: some View {
        HStack(spacing: 10) {
            Image(systemName: "book.fill")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.white)
                .frame(width: 28, height: 28)
                .background(.tint, in: RoundedRectangle(cornerRadius: 8, style: .continuous))

            VStack(alignment: .leading, spacing: 1) {
                Text(review.courseSubjectCode ?? "")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(.tint)
                Text((review.courseTitle ?? "").localizedCapitalized)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer()
            if let term = review.term {
                LiquidPill(text: term.displayText, tint: .accentColor)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }

    private var authorAndRating: some View {
        HStack(alignment: .center) {
            HStack(spacing: 8) {
                LiquidAvatarView(
                    urlString: review.author?.avatarUrl,
                    name: displayName,
                    isAnonymous: review.safeIsAnonymous,
                    size: 32
                )
                VStack(alignment: .leading, spacing: 2) {
                    Text(displayName)
                        .font(.subheadline.weight(.medium))
                        .lineLimit(1)
                    Text(ConsensusDateFormatter.medium(review.safeUpdatedAt, edited: review.safeIsEdited))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            if !review.isTextOnly, let rating = review.overallRating {
                StarRatingView(rating10: rating, starSize: 10)
            }
        }
    }

    private var contentSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(htmlToPlainText(review.content))
                .font(.subheadline)
                .foregroundStyle(.primary.opacity(0.88))
                .lineLimit(3)
                .frame(maxWidth: .infinity, alignment: .leading)

            HStack(spacing: 14) {
                if let onToggleLike {
                    Button {
                        Task { await onToggleLike() }
                    } label: {
                        Label("\(review.safeLikesCount)", systemImage: review.safeIsLiked ? "hand.thumbsup.fill" : "hand.thumbsup")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(review.safeIsLiked ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .liquidGlassCapsule(
                                tint: review.safeIsLiked ? .accentColor.opacity(0.25) : nil,
                                interactive: true
                            )
                    }
                    .buttonStyle(.plain)
                } else {
                    Label("\(review.safeLikesCount)", systemImage: "hand.thumbsup")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Label("\(review.safeRepliesCount)", systemImage: "bubble.left")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Spacer()
            }
        }
    }

    private var displayName: String {
        if review.safeIsAnonymous { return l10n.t("common.anonymous") }
        return review.author?.name ?? l10n.t("common.anonymous")
    }
}

// MARK: - In-Course Review Card

struct CourseReviewCard: View {
    let review: CourseReview
    var onToggleLike: (() async -> Void)? = nil

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                authorHeader
                Spacer()
                if !review.isTextOnly, let rating = review.overallRating {
                    StarRatingView(rating10: rating, starSize: 10)
                }
            }

            if let attrs = review.attributes, attrs.hasAny {
                CourseAttributesGrid(attributes: attrs, compact: true)
            }

            Text(htmlToPlainText(review.content))
                .font(.subheadline)
                .foregroundStyle(.primary.opacity(0.88))
                .lineLimit(4)
                .frame(maxWidth: .infinity, alignment: .leading)

            HStack(spacing: 14) {
                if let onToggleLike {
                    Button {
                        Task { await onToggleLike() }
                    } label: {
                        Label("\(review.safeLikesCount)", systemImage: review.safeIsLiked ? "hand.thumbsup.fill" : "hand.thumbsup")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(review.safeIsLiked ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                            .padding(.horizontal, 9)
                            .padding(.vertical, 4)
                            .liquidGlassCapsule(
                                tint: review.safeIsLiked ? .accentColor.opacity(0.25) : nil,
                                interactive: true
                            )
                    }
                    .buttonStyle(.plain)
                } else {
                    Label("\(review.safeLikesCount)", systemImage: "hand.thumbsup")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }

                Label("\(review.safeRepliesCount)", systemImage: "bubble.left")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                Spacer()

                if let term = review.term {
                    LiquidPill(text: term.displayText, tint: .accentColor)
                }
            }
        }
        .padding(14)
        .background(.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .strokeBorder(.primary.opacity(0.06), lineWidth: 0.75)
        }
    }

    private var authorHeader: some View {
        HStack(spacing: 8) {
            LiquidAvatarView(
                urlString: review.author?.avatarUrl,
                name: displayName,
                isAnonymous: review.safeIsAnonymous,
                size: 32
            )
            VStack(alignment: .leading, spacing: 2) {
                Text(displayName)
                    .font(.subheadline.weight(.medium))
                    .lineLimit(1)
                Text(ConsensusDateFormatter.medium(review.safeUpdatedAt, edited: review.safeIsEdited))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var displayName: String {
        if review.safeIsAnonymous { return l10n.t("common.anonymous") }
        return review.author?.name ?? l10n.t("common.anonymous")
    }
}
