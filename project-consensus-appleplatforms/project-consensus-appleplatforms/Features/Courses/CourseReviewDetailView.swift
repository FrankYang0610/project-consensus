import SwiftUI

struct CourseReviewDetailView: View {
    let course: Course
    let onReviewUpdated: (CourseReview) -> Void
    let onReviewDeleted: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var review: CourseReview
    @State private var translatedReviewHTML: String?
    @State private var isTranslatingReview = false

    @State private var replies: [CourseReviewReply] = []
    @State private var isLoadingReplies = true
    @State private var repliesError: String?
    @State private var currentPage = 1
    @State private var hasMoreReplies = false

    @State private var translatedReplies: [String: String] = [:]
    @State private var translatingReplyIds: Set<String> = []

    @State private var replyText = ""
    @State private var replyingTo: CourseReviewReply?
    @State private var replyAnonymous = false
    @State private var isSendingReply = false
    @State private var composerResetToken = 0
    @State private var scrollToReplyId: String?
    @State private var highlightedReplyId: String?

    @State private var showEditSheet = false
    @State private var showDeleteAlert = false
    @State private var replyPendingDelete: CourseReviewReply?

    init(
        review: CourseReview,
        course: Course,
        onReviewUpdated: @escaping (CourseReview) -> Void = { _ in },
        onReviewDeleted: @escaping (String) -> Void = { _ in }
    ) {
        self.course = course
        self.onReviewUpdated = onReviewUpdated
        self.onReviewDeleted = onReviewDeleted
        _review = State(initialValue: review)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    fullReviewCard
                    repliesSection
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
            }
            .scrollDismissesKeyboard(.interactively)
            .refreshable { await loadReplies() }
            .onChange(of: scrollToReplyId) { _, targetId in
                guard let targetId else { return }
                Task {
                    try? await Task.sleep(for: .milliseconds(120))
                    withAnimation(.spring(duration: 0.4)) {
                        proxy.scrollTo("reply-\(targetId)", anchor: .bottom)
                    }
                    scrollToReplyId = nil
                }
            }
        }
        .safeAreaBar(edge: .bottom) {
            LiquidFloatingComposerBar(
                text: $replyText,
                isAnonymous: $replyAnonymous,
                placeholder: l10n.t("reviews.replyPlaceholder"),
                replyingToName: replyingTo.map {
                    $0.safeIsAnonymous ? l10n.t("common.anonymous") : ($0.author?.name ?? l10n.t("common.anonymous"))
                },
                isSending: isSendingReply,
                resetToken: composerResetToken,
                onClearReplyTarget: { replyingTo = nil },
                onSend: {
                    auth.requireAuth { Task { await sendReply() } }
                }
            )
        }
        .liquidCanvasBackground()
        .navigationTitle(l10n.t("reviews.reviewTitle"))
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button(l10n.t("common.done")) { dismiss() }
            }
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    ShareLink(item: WebLinkBuilder.reviewURL(courseId: review.courseId, reviewId: review.id)) {
                        Label(l10n.t("common.share"), systemImage: "square.and.arrow.up")
                    }
                    Button {
                        ClipboardHelper.copy(WebLinkBuilder.reviewURL(courseId: review.courseId, reviewId: review.id).absoluteString)
                        auth.showToast(l10n.t("common.copied"))
                    } label: {
                        Label(l10n.t("common.copyLink"), systemImage: "link")
                    }
                    if auth.isOwnContent(authorId: review.author?.id) {
                        Divider()
                        Button { showEditSheet = true } label: {
                            Label(l10n.t("common.edit"), systemImage: "pencil")
                        }
                        Button(role: .destructive) { showDeleteAlert = true } label: {
                            Label(l10n.t("common.delete"), systemImage: "trash")
                        }
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .sheet(isPresented: $showEditSheet) {
            CourseReviewComposerView(course: course, existingReview: review) { updated in
                review = updated
                translatedReviewHTML = nil
                onReviewUpdated(updated)
            }
        }
        .alert(l10n.t("common.confirmDelete"), isPresented: $showDeleteAlert) {
            Button(l10n.t("common.cancel"), role: .cancel) {}
            Button(l10n.t("common.delete"), role: .destructive) {
                Task { await deleteReview() }
            }
        } message: {
            Text(l10n.t("common.deleteIrreversible"))
        }
        .alert(
            l10n.t("common.confirmDelete"),
            isPresented: Binding(get: { replyPendingDelete != nil }, set: { if !$0 { replyPendingDelete = nil } })
        ) {
            Button(l10n.t("common.cancel"), role: .cancel) { replyPendingDelete = nil }
            Button(l10n.t("common.delete"), role: .destructive) {
                if let target = replyPendingDelete {
                    Task { await deleteReply(target) }
                }
            }
        } message: {
            Text(l10n.t("common.deleteIrreversible"))
        }
        .task { await loadReplies() }
    }

    // MARK: - Full Review Card

    private var fullReviewCard: some View {
        LiquidCard(cornerRadius: 22, padding: 18) {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 10) {
                    if !review.safeIsAnonymous, let authorId = review.author?.id, !authorId.isEmpty {
                        NavigationLink {
                            PublicUserProfileView(userId: authorId)
                        } label: {
                            authorInfoRow
                        }
                        .buttonStyle(.plain)
                    } else {
                        authorInfoRow
                    }
                    Spacer()
                    if let term = review.term {
                        LiquidPill(text: term.displayText, tint: .accentColor)
                    }
                }

                if !review.isTextOnly, let rating = review.overallRating {
                    HStack(spacing: 6) {
                        StarRatingView(rating10: rating, starSize: 15)
                        Text("/ 10")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }

                if let attrs = review.attributes, attrs.hasAny {
                    CourseAttributesGrid(attributes: attrs)
                }

                RichTextView(html: translatedReviewHTML ?? review.content)

                LiquidGlassCluster(spacing: 8) {
                    HStack(spacing: 8) {
                        Button {
                            auth.requireAuth { Task { await toggleLikeReview() } }
                        } label: {
                            Label("\(review.safeLikesCount)", systemImage: review.safeIsLiked ? "hand.thumbsup.fill" : "hand.thumbsup")
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(review.safeIsLiked ? AnyShapeStyle(.tint) : AnyShapeStyle(.primary))
                                .padding(.horizontal, 12)
                                .padding(.vertical, 7)
                                .liquidGlassCapsule(
                                    tint: review.safeIsLiked ? .accentColor.opacity(0.25) : nil,
                                    interactive: true
                                )
                        }
                        .buttonStyle(.plain)

                        Button {
                            Task { await toggleTranslateReview() }
                        } label: {
                            HStack(spacing: 4) {
                                if isTranslatingReview {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "translate")
                                }
                                Text(translatedReviewHTML == nil ? l10n.t("common.translate") : l10n.t("common.showOriginal"))
                            }
                            .font(.subheadline.weight(.medium))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7)
                            .liquidGlassCapsule(
                                tint: translatedReviewHTML != nil ? .accentColor.opacity(0.22) : nil,
                                interactive: true
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(isTranslatingReview)

                        Spacer()
                    }
                }
            }
        }
    }

    private var authorInfoRow: some View {
        HStack(spacing: 10) {
            LiquidAvatarView(
                urlString: review.author?.avatarUrl,
                name: displayName,
                isAnonymous: review.safeIsAnonymous,
                size: 40
            )
            VStack(alignment: .leading, spacing: 2) {
                Text(displayName)
                    .font(.headline)
                    .foregroundStyle(.primary)
                Text(ConsensusDateFormatter.medium(review.safeUpdatedAt, edited: review.safeIsEdited))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var displayName: String {
        review.safeIsAnonymous ? l10n.t("common.anonymous") : (review.author?.name ?? l10n.t("common.anonymous"))
    }

    // MARK: - Replies Section

    private var repliesSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("\(l10n.t("reviews.comments")) (\(max(review.safeRepliesCount, replies.count)))", systemImage: "bubble.left.and.bubble.right")
                .font(.headline)
                .padding(.horizontal, 4)

            if isLoadingReplies && replies.isEmpty {
                ProgressView()
                    .frame(maxWidth: .infinity, minHeight: 60)
            } else if let error = repliesError, replies.isEmpty {
                VStack(spacing: 8) {
                    Text(error).font(.subheadline).foregroundStyle(.secondary)
                    Button(l10n.t("common.retry")) { Task { await loadReplies() } }
                        .liquidButtonStyle()
                }
                .frame(maxWidth: .infinity)
            } else if replies.isEmpty && !hasMoreReplies {
                Text(l10n.t("reviews.noComments"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 40)
            } else {
                VStack(spacing: 10) {
                    ForEach(replies) { reply in
                        replyRow(reply)
                            .overlay {
                                if highlightedReplyId == reply.id {
                                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                                        .strokeBorder(Color.accentColor.opacity(0.65), lineWidth: 2)
                                        .transition(.opacity)
                                }
                            }
                            .id("reply-\(reply.id)")
                    }
                    if hasMoreReplies {
                        Button {
                            Task { await loadMoreReplies() }
                        } label: {
                            if isLoadingReplies {
                                ProgressView()
                            } else {
                                Text(l10n.t("common.loadMore"))
                                    .font(.subheadline.weight(.medium))
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .liquidButtonStyle()
                        .disabled(isLoadingReplies)
                    }
                }
            }
        }
    }

    private func replyRow(_ reply: CourseReviewReply) -> some View {
        let authorName = reply.safeIsAnonymous ? l10n.t("common.anonymous") : (reply.author?.name ?? l10n.t("common.anonymous"))
        let targetName: String? = reply.replyTo.flatMap { targetId in
            replies.first(where: { $0.id == targetId }).map {
                $0.safeIsAnonymous ? l10n.t("common.anonymous") : ($0.author?.name ?? l10n.t("common.anonymous"))
            }
        }
        let translated = translatedReplies[reply.id]

        return LiquidCard(cornerRadius: 16, padding: 12) {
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
                            if let targetName {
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
                        Button {
                            replyingTo = reply
                        } label: {
                            Label(l10n.t("reviews.replyingTo"), systemImage: "arrowshape.turn.up.left")
                        }
                        Button {
                            Task { await toggleTranslateReply(reply) }
                        } label: {
                            Label(translated == nil ? l10n.t("common.translate") : l10n.t("common.showOriginal"), systemImage: "translate")
                        }
                        if auth.isOwnContent(authorId: reply.author?.id) {
                            Divider()
                            Button(role: .destructive) {
                                replyPendingDelete = reply
                            } label: {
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

                RichTextView(html: translated ?? reply.content, font: .subheadline)

                HStack(spacing: 12) {
                    Button {
                        auth.requireAuth { Task { await toggleLikeReply(reply) } }
                    } label: {
                        Label("\(reply.likes)", systemImage: reply.safeIsLiked ? "hand.thumbsup.fill" : "hand.thumbsup")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(reply.safeIsLiked ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                    }
                    .buttonStyle(.plain)

                    Button {
                        replyingTo = reply
                    } label: {
                        Label(l10n.t("reviews.replyingTo"), systemImage: "arrowshape.turn.up.left")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)

                    if translatingReplyIds.contains(reply.id) {
                        ProgressView().controlSize(.mini)
                    }
                    Spacer()
                }
            }
        }
    }

    // MARK: - Actions

    private func toggleLikeReview() async {
        do {
            let updated: CourseReview = try await APIService.shared.post("/reviews/\(review.id)/toggle_like/")
            review = updated
            onReviewUpdated(updated)
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func toggleTranslateReview() async {
        if translatedReviewHTML != nil {
            translatedReviewHTML = nil
            return
        }
        isTranslatingReview = true
        do {
            let res: TranslatedContentResponse = try await APIService.shared.post(
                "/reviews/\(review.id)/translate/",
                body: TranslateRequest(target_language: l10n.translationTargetLanguage)
            )
            translatedReviewHTML = res.content
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isTranslatingReview = false
    }

    private func deleteReview() async {
        do {
            try await APIService.shared.delete("/reviews/\(review.id)/")
            onReviewDeleted(review.id)
            dismiss()
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func loadReplies() async {
        isLoadingReplies = true
        repliesError = nil
        do {
            var page = 1
            var collected: [CourseReviewReply] = []
            var nextAvailable = false
            for _ in 0..<5 {
                let response: PaginatedResponse<CourseReviewReply> = try await APIService.shared.get(
                    "/replies/",
                    queryItems: ["review": review.id, "page": "\(page)", "page_size": "20"]
                )
                collected.append(contentsOf: response.results.filter { !$0.safeIsDeleted })
                nextAvailable = response.next != nil
                if !collected.isEmpty || !nextAvailable { break }
                page += 1
            }
            replies = collected
            hasMoreReplies = nextAvailable
            currentPage = page
        } catch {
            repliesError = error.localizedDescription
        }
        isLoadingReplies = false
    }

    private func loadMoreReplies() async {
        guard hasMoreReplies, !isLoadingReplies else { return }
        isLoadingReplies = true
        var page = currentPage + 1
        do {
            let existingIds = Set(replies.map(\.id))
            var appended: [CourseReviewReply] = []
            var nextAvailable = false
            for _ in 0..<5 {
                let response: PaginatedResponse<CourseReviewReply> = try await APIService.shared.get(
                    "/replies/",
                    queryItems: ["review": review.id, "page": "\(page)", "page_size": "20"]
                )
                let visible = response.results.filter { !$0.safeIsDeleted && !existingIds.contains($0.id) }
                appended.append(contentsOf: visible)
                nextAvailable = response.next != nil
                if !appended.isEmpty || !nextAvailable { break }
                page += 1
            }
            replies.append(contentsOf: appended)
            hasMoreReplies = nextAvailable
            currentPage = page
        } catch {}
        isLoadingReplies = false
    }

    private func sendReply() async {
        let trimmed = replyText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let replyTargetId = replyingTo?.id
        isSendingReply = true
        do {
            let created: CourseReviewReply = try await APIService.shared.post(
                "/replies/",
                body: CreateReviewReplyRequest(
                    reviewId: review.id,
                    content: composerTextToHTML(trimmed),
                    replyTo: replyTargetId,
                    isAnonymous: replyAnonymous
                )
            )
            replyText = ""
            replyingTo = nil
            composerResetToken += 1
            if !replies.contains(where: { $0.id == created.id }) {
                replies.append(created)
            }
            scrollToReplyId = created.id
            withAnimation(.easeInOut(duration: 0.25)) {
                highlightedReplyId = created.id
            }
            Task {
                try? await Task.sleep(for: .seconds(1.8))
                withAnimation(.easeOut(duration: 0.4)) {
                    if highlightedReplyId == created.id {
                        highlightedReplyId = nil
                    }
                }
            }
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isSendingReply = false
    }

    private func toggleLikeReply(_ reply: CourseReviewReply) async {
        do {
            let updated: CourseReviewReply = try await APIService.shared.post("/replies/\(reply.id)/toggle_like/")
            if let idx = replies.firstIndex(where: { $0.id == updated.id }) {
                replies[idx] = updated
            }
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func toggleTranslateReply(_ reply: CourseReviewReply) async {
        if translatedReplies[reply.id] != nil {
            translatedReplies.removeValue(forKey: reply.id)
            return
        }
        translatingReplyIds.insert(reply.id)
        do {
            let res: TranslatedContentResponse = try await APIService.shared.post(
                "/replies/\(reply.id)/translate/",
                body: TranslateRequest(target_language: l10n.translationTargetLanguage)
            )
            translatedReplies[reply.id] = res.content
        } catch {
            auth.showToast(error.localizedDescription)
        }
        translatingReplyIds.remove(reply.id)
    }

    private func deleteReply(_ reply: CourseReviewReply) async {
        do {
            try await APIService.shared.delete("/replies/\(reply.id)/")
            replies.removeAll { $0.id == reply.id }
            replyPendingDelete = nil
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }
}
