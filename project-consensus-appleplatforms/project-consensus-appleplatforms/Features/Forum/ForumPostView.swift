import SwiftUI

struct ForumPostView: View {
    let onPostUpdated: (ForumPost) -> Void
    let onPostDeleted: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var post: ForumPost
    @State private var translatedPost: TranslatedPostResponse?
    @State private var isTranslatingPost = false

    @State private var comments: [ForumPostComment] = []
    @State private var isLoadingComments = true
    @State private var commentsError: String?
    @State private var currentPage = 1
    @State private var hasMoreComments = false

    @State private var translatedComments: [String: String] = [:]
    @State private var translatingCommentIds: Set<String> = []

    @State private var commentText = ""
    @State private var replyingTo: ForumPostComment?
    @State private var commentAnonymous = false
    @State private var isSendingComment = false
    @State private var composerResetToken = 0
    @State private var scrollToCommentId: String?
    @State private var highlightedCommentId: String?

    @State private var showEditSheet = false
    @State private var showDeletePostAlert = false
    @State private var commentPendingDelete: ForumPostComment?

    init(
        post: ForumPost,
        onPostUpdated: @escaping (ForumPost) -> Void = { _ in },
        onPostDeleted: @escaping (String) -> Void = { _ in }
    ) {
        self.onPostUpdated = onPostUpdated
        self.onPostDeleted = onPostDeleted
        _post = State(initialValue: post)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    postCard
                    commentsSection
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
            }
            .scrollDismissesKeyboard(.interactively)
            .refreshable {
                await refreshPost()
                await loadComments()
            }
            .onChange(of: scrollToCommentId) { _, targetId in
                guard let targetId else { return }
                Task {
                    try? await Task.sleep(for: .milliseconds(120))
                    withAnimation(.spring(duration: 0.4)) {
                        proxy.scrollTo("comment-\(targetId)", anchor: .bottom)
                    }
                    scrollToCommentId = nil
                }
            }
        }
        .safeAreaBar(edge: .bottom) {
            LiquidFloatingComposerBar(
                text: $commentText,
                isAnonymous: $commentAnonymous,
                placeholder: l10n.t("forum.commentPlaceholder"),
                replyingToName: replyingTo.map {
                    $0.safeIsAnonymous ? l10n.t("common.anonymous") : ($0.author?.name ?? l10n.t("common.anonymous"))
                },
                isSending: isSendingComment,
                resetToken: composerResetToken,
                onClearReplyTarget: { replyingTo = nil },
                onSend: {
                    auth.requireAuth { Task { await sendComment() } }
                }
            )
        }
        #if os(iOS)
        .toolbar(.hidden, for: .tabBar)
        #endif
        .liquidCanvasBackground()
        .navigationTitle(l10n.t("forum.post"))
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    ShareLink(item: WebLinkBuilder.postURL(postId: post.id)) {
                        Label(l10n.t("common.share"), systemImage: "square.and.arrow.up")
                    }
                    Button {
                        ClipboardHelper.copy(WebLinkBuilder.postURL(postId: post.id).absoluteString)
                        auth.showToast(l10n.t("common.copied"))
                    } label: {
                        Label(l10n.t("common.copyLink"), systemImage: "link")
                    }
                    if auth.isOwnContent(authorId: post.author.id) {
                        Divider()
                        Button { showEditSheet = true } label: {
                            Label(l10n.t("common.edit"), systemImage: "pencil")
                        }
                        Button(role: .destructive) { showDeletePostAlert = true } label: {
                            Label(l10n.t("common.delete"), systemImage: "trash")
                        }
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .sheet(isPresented: $showEditSheet) {
            ForumPostComposerView(existingPost: post) { updated in
                post = updated
                translatedPost = nil
                onPostUpdated(updated)
            }
        }
        .alert(l10n.t("common.confirmDelete"), isPresented: $showDeletePostAlert) {
            Button(l10n.t("common.cancel"), role: .cancel) {}
            Button(l10n.t("common.delete"), role: .destructive) {
                Task { await deletePost() }
            }
        } message: {
            Text(l10n.t("common.deleteIrreversible"))
        }
        .alert(
            l10n.t("common.confirmDelete"),
            isPresented: Binding(get: { commentPendingDelete != nil }, set: { if !$0 { commentPendingDelete = nil } })
        ) {
            Button(l10n.t("common.cancel"), role: .cancel) { commentPendingDelete = nil }
            Button(l10n.t("common.delete"), role: .destructive) {
                if let target = commentPendingDelete {
                    Task { await deleteComment(target) }
                }
            }
        } message: {
            Text(l10n.t("common.deleteIrreversible"))
        }
        .task { await loadComments() }
    }

    // MARK: - Main Post Card

    private var postCard: some View {
        LiquidCard(cornerRadius: 22, padding: 18) {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 10) {
                    if !post.safeIsAnonymous, let authorId = post.author.id, !authorId.isEmpty {
                        NavigationLink {
                            PublicUserProfileView(userId: authorId)
                        } label: {
                            authorRowContent
                        }
                        .buttonStyle(.plain)
                    } else {
                        authorRowContent
                    }

                    Spacer()

                    if post.safeIsEdited {
                        LiquidPill(text: l10n.t("common.edited"), tint: .secondary)
                    }
                }

                Text(translatedPost?.title ?? post.title)
                    .font(.title2.weight(.bold))
                    .textSelection(.enabled)

                RichTextView(html: translatedPost?.content ?? post.content)

                if !post.tags.isEmpty {
                    FlowLayout(spacing: 8) {
                        ForEach(post.tags, id: \.self) { tag in
                            LiquidPill(text: "#\(tag)", tint: .accentColor)
                        }
                    }
                }

                LiquidGlassCluster(spacing: 8) {
                    HStack(spacing: 8) {
                        Button {
                            auth.requireAuth { Task { await toggleLikePost() } }
                        } label: {
                            Label("\(post.likesCount)", systemImage: post.safeIsLiked ? "heart.fill" : "heart")
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(post.safeIsLiked ? .red : .primary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 7)
                                .liquidGlassCapsule(
                                    tint: post.safeIsLiked ? .red.opacity(0.22) : nil,
                                    interactive: true
                                )
                        }
                        .buttonStyle(.plain)

                        Button {
                            Task { await toggleTranslatePost() }
                        } label: {
                            HStack(spacing: 4) {
                                if isTranslatingPost {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "translate")
                                }
                                Text(translatedPost == nil ? l10n.t("common.translate") : l10n.t("common.showOriginal"))
                            }
                            .font(.subheadline.weight(.medium))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7)
                            .liquidGlassCapsule(
                                tint: translatedPost != nil ? .accentColor.opacity(0.22) : nil,
                                interactive: true
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(isTranslatingPost)

                        Spacer()
                    }
                }
            }
        }
    }

    private var authorRowContent: some View {
        HStack(spacing: 10) {
            LiquidAvatarView(
                urlString: post.author.avatar,
                name: displayName,
                isAnonymous: post.safeIsAnonymous,
                size: 40
            )
            VStack(alignment: .leading, spacing: 2) {
                Text(displayName)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                Text(ConsensusDateFormatter.medium(post.safeUpdatedAt, edited: post.safeIsEdited))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var displayName: String {
        post.safeIsAnonymous ? l10n.t("common.anonymous") : post.author.name
    }

    // MARK: - Comments Section

    private var commentsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("\(l10n.t("forum.comments")) (\(max(post.commentsCount, comments.count)))", systemImage: "bubble.left.and.bubble.right")
                .font(.headline)
                .padding(.horizontal, 4)

            if isLoadingComments && comments.isEmpty {
                ProgressView()
                    .frame(maxWidth: .infinity, minHeight: 60)
            } else if let error = commentsError, comments.isEmpty {
                VStack(spacing: 8) {
                    Text(error).font(.subheadline).foregroundStyle(.secondary)
                    Button(l10n.t("common.retry")) { Task { await loadComments() } }
                        .liquidButtonStyle()
                }
                .frame(maxWidth: .infinity)
            } else if comments.isEmpty && !hasMoreComments {
                Text(l10n.t("forum.noComments"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 40)
            } else {
                VStack(spacing: 10) {
                    ForEach(comments) { comment in
                        ForumPostCommentCard(
                            comment: comment,
                            replyToDisplayName: replyToName(comment),
                            translatedContent: translatedComments[comment.id],
                            isTranslating: translatingCommentIds.contains(comment.id),
                            onToggleLike: {
                                auth.requireAuth { Task { await toggleLikeComment(comment) } }
                            },
                            onReply: { replyingTo = comment },
                            onToggleTranslate: { Task { await toggleTranslateComment(comment) } },
                            onDelete: auth.isOwnContent(authorId: comment.author?.id) ? {
                                commentPendingDelete = comment
                            } : nil
                        )
                        .overlay {
                            if highlightedCommentId == comment.id {
                                RoundedRectangle(cornerRadius: 16, style: .continuous)
                                    .strokeBorder(Color.accentColor.opacity(0.65), lineWidth: 2)
                                    .transition(.opacity)
                            }
                        }
                        .id("comment-\(comment.id)")
                    }

                    if hasMoreComments {
                        Button {
                            Task { await loadMoreComments() }
                        } label: {
                            if isLoadingComments {
                                ProgressView()
                            } else {
                                Text(l10n.t("common.loadMore"))
                                    .font(.subheadline.weight(.medium))
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .liquidButtonStyle()
                        .disabled(isLoadingComments)
                    }
                }
            }
        }
    }

    // MARK: - Helpers & Actions

    private func replyToName(_ comment: ForumPostComment) -> String? {
        guard let targetId = comment.replyTo else { return nil }
        return comments.first(where: { $0.id == targetId }).map {
            $0.safeIsAnonymous ? l10n.t("common.anonymous") : ($0.author?.name ?? l10n.t("common.anonymous"))
        }
    }

    private func refreshPost() async {
        if let fresh: ForumPost = try? await APIService.shared.get("/forum/posts/\(post.id)/") {
            post = fresh
            onPostUpdated(fresh)
        }
    }

    private func toggleLikePost() async {
        do {
            let updated: ForumPost = try await APIService.shared.post("/forum/posts/\(post.id)/toggle_like/")
            post = updated
            onPostUpdated(updated)
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func toggleTranslatePost() async {
        if translatedPost != nil {
            translatedPost = nil
            return
        }
        isTranslatingPost = true
        do {
            translatedPost = try await APIService.shared.post(
                "/forum/posts/\(post.id)/translate/",
                body: TranslateRequest(target_language: l10n.translationTargetLanguage)
            )
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isTranslatingPost = false
    }

    private func deletePost() async {
        do {
            try await APIService.shared.delete("/forum/posts/\(post.id)/")
            onPostDeleted(post.id)
            dismiss()
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func loadComments() async {
        isLoadingComments = true
        commentsError = nil
        do {
            var page = 1
            var collected: [ForumPostComment] = []
            var nextAvailable = false
            // Advance past pages consisting solely of deleted placeholders so later discussion stays reachable.
            for _ in 0..<5 {
                let response: PaginatedResponse<ForumPostComment> = try await APIService.shared.get(
                    "/forum/comments/",
                    queryItems: ["postId": post.id, "page": "\(page)", "page_size": "20"]
                )
                collected.append(contentsOf: response.results.filter { !$0.safeIsDeleted })
                nextAvailable = response.next != nil
                if !collected.isEmpty || !nextAvailable { break }
                page += 1
            }
            comments = collected
            hasMoreComments = nextAvailable
            currentPage = page
        } catch {
            commentsError = error.localizedDescription
        }
        isLoadingComments = false
    }

    private func loadMoreComments() async {
        guard hasMoreComments, !isLoadingComments else { return }
        isLoadingComments = true
        var page = currentPage + 1
        do {
            let existingIds = Set(comments.map(\.id))
            var appended: [ForumPostComment] = []
            var nextAvailable = false
            for _ in 0..<5 {
                let response: PaginatedResponse<ForumPostComment> = try await APIService.shared.get(
                    "/forum/comments/",
                    queryItems: ["postId": post.id, "page": "\(page)", "page_size": "20"]
                )
                let visible = response.results.filter { !$0.safeIsDeleted && !existingIds.contains($0.id) }
                appended.append(contentsOf: visible)
                nextAvailable = response.next != nil
                if !appended.isEmpty || !nextAvailable { break }
                page += 1
            }
            comments.append(contentsOf: appended)
            hasMoreComments = nextAvailable
            currentPage = page
        } catch {}
        isLoadingComments = false
    }

    private func sendComment() async {
        let trimmed = commentText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let replyTargetId = replyingTo?.id
        isSendingComment = true
        do {
            let created: ForumPostComment = try await APIService.shared.post(
                "/forum/comments/",
                body: CreateForumCommentRequest(
                    postId: post.id,
                    content: composerTextToHTML(trimmed),
                    replyTo: replyTargetId,
                    isAnonymous: commentAnonymous
                )
            )
            commentText = ""
            replyingTo = nil
            composerResetToken += 1
            if !comments.contains(where: { $0.id == created.id }) {
                comments.append(created)
            }
            scrollToCommentId = created.id
            withAnimation(.easeInOut(duration: 0.25)) {
                highlightedCommentId = created.id
            }
            Task {
                try? await Task.sleep(for: .seconds(1.8))
                withAnimation(.easeOut(duration: 0.4)) {
                    if highlightedCommentId == created.id {
                        highlightedCommentId = nil
                    }
                }
            }
            await refreshPost()
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isSendingComment = false
    }

    private func toggleLikeComment(_ comment: ForumPostComment) async {
        do {
            let updated: ForumPostComment = try await APIService.shared.post("/forum/comments/\(comment.id)/toggle_like/")
            if let idx = comments.firstIndex(where: { $0.id == updated.id }) {
                comments[idx] = updated
            }
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }

    private func toggleTranslateComment(_ comment: ForumPostComment) async {
        if translatedComments[comment.id] != nil {
            translatedComments.removeValue(forKey: comment.id)
            return
        }
        translatingCommentIds.insert(comment.id)
        do {
            let res: TranslatedContentResponse = try await APIService.shared.post(
                "/forum/comments/\(comment.id)/translate/",
                body: TranslateRequest(target_language: l10n.translationTargetLanguage)
            )
            translatedComments[comment.id] = res.content
        } catch {
            auth.showToast(error.localizedDescription)
        }
        translatingCommentIds.remove(comment.id)
    }

    private func deleteComment(_ comment: ForumPostComment) async {
        do {
            try await APIService.shared.delete("/forum/comments/\(comment.id)/")
            comments.removeAll { $0.id == comment.id }
            commentPendingDelete = nil
            await refreshPost()
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }
}

// MARK: - Forum Post By ID Loader (for Search & Activity)

struct ForumPostByIDDestinationView: View {
    let postId: String

    @Environment(LocalizationManager.self) private var l10n
    @State private var post: ForumPost?
    @State private var isLoading = true
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if let post {
                ForumPostView(post: post)
            } else if isLoading {
                ProgressView(l10n.t("common.loading"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ContentUnavailableView {
                    Label(l10n.t("error.notFound"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage ?? l10n.t("common.failedToLoad"))
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await load() } }
                        .liquidButtonStyle(prominent: true)
                }
            }
        }
        .liquidCanvasBackground()
        .task(id: postId) { await load() }
    }

    private func load() async {
        if post != nil { return }
        isLoading = true
        errorMessage = nil
        do {
            post = try await APIService.shared.get("/forum/posts/\(postId)/")
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
