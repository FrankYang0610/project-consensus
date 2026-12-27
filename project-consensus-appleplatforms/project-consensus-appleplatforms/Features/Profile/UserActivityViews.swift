import SwiftUI

enum ActivityTab: String, CaseIterable, Identifiable {
    case posts
    case comments
    case reviews

    var id: String { rawValue }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .posts: return l10n.t("profile.myPosts")
        case .comments: return l10n.t("profile.myComments")
        case .reviews: return l10n.t("profile.myReviews")
        }
    }
}

// MARK: - Current User Activity View

struct MyActivityView: View {
    @State var selectedTab: ActivityTab = .posts
    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        UserActivityFeedView(
            userId: nil,
            selectedTab: $selectedTab,
            showPosts: true,
            showComments: true,
            showReviews: true
        )
        .liquidCanvasBackground()
        .navigationTitle(l10n.t("profile.activity"))
        .toolbarTitleDisplayMode(.inline)
    }
}

// MARK: - Public User Profile View

struct PublicUserProfileView: View {
    let userId: String

    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var profile: PublicUser?
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var selectedTab: ActivityTab = .posts

    var body: some View {
        Group {
            if isLoading && profile == nil {
                ProgressView(l10n.t("common.loading"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage, profile == nil {
                ContentUnavailableView {
                    Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage)
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await loadProfile() } }
                        .liquidButtonStyle(prominent: true)
                }
            } else if let profile {
                ScrollView {
                    VStack(spacing: 18) {
                        headerCard(profile)

                        UserActivityFeedSection(
                            userId: profile.id,
                            selectedTab: $selectedTab,
                            showPosts: profile.showForumPostsPublicly ?? true,
                            showComments: profile.showForumPostCommentsPublicly ?? true,
                            showReviews: profile.showCourseReviewsPublicly ?? true
                        )
                    }
                    .padding()
                }
                .refreshable { await loadProfile() }
            }
        }
        .liquidCanvasBackground()
        .navigationTitle(profile?.nickname ?? "")
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    ShareLink(item: WebLinkBuilder.userURL(userId: userId)) {
                        Label(l10n.t("common.share"), systemImage: "square.and.arrow.up")
                    }
                    Button {
                        ClipboardHelper.copy(WebLinkBuilder.userURL(userId: userId).absoluteString)
                        auth.showToast(l10n.t("common.copied"))
                    } label: {
                        Label(l10n.t("common.copyLink"), systemImage: "link")
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .task(id: userId) { await loadProfile() }
    }

    private func headerCard(_ user: PublicUser) -> some View {
        LiquidCard(cornerRadius: 24, padding: 20) {
            VStack(spacing: 14) {
                LiquidAvatarView(
                    urlString: user.avatar,
                    name: user.nickname,
                    isAnonymous: false,
                    size: 80
                )
                VStack(spacing: 4) {
                    Text(user.nickname)
                        .font(.title2.weight(.bold))
                    if let pronouns = user.pronouns, !pronouns.isEmpty {
                        LiquidPill(text: pronouns, tint: .secondary)
                    }
                }
                Divider().opacity(0.6)

                LiquidInlineStatsStrip(items: [
                    .init(value: "\(user.stats.forumPostsCount)", label: l10n.t("profile.myPosts")),
                    .init(value: "\(user.stats.forumPostCommentsCount)", label: l10n.t("profile.myComments")),
                    .init(value: "\(user.stats.courseReviewsCount)", label: l10n.t("profile.myReviews")),
                    .init(value: "\(user.stats.joinedDays)", label: l10n.t("profile.joinedDays"))
                ])
            }
            .frame(maxWidth: .infinity)
        }
    }

    private func loadProfile() async {
        isLoading = true
        errorMessage = nil
        do {
            profile = try await APIService.shared.get("/accounts/users/\(userId)/")
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}

// MARK: - Shared Paginated Activity Feed

private struct UserActivityFeedView: View {
    let userId: String?
    @Binding var selectedTab: ActivityTab
    let showPosts: Bool
    let showComments: Bool
    let showReviews: Bool

    var body: some View {
        ScrollView {
            UserActivityFeedSection(
                userId: userId,
                selectedTab: $selectedTab,
                showPosts: showPosts,
                showComments: showComments,
                showReviews: showReviews
            )
            .padding()
        }
    }
}

struct UserActivityFeedSection: View {
    let userId: String? // nil = current user ("my-*"), non-nil = public user ("users/:id/*")
    @Binding var selectedTab: ActivityTab
    let showPosts: Bool
    let showComments: Bool
    let showReviews: Bool

    @Environment(LocalizationManager.self) private var l10n

    @State private var posts: [ForumPost] = []
    @State private var comments: [ForumPostComment] = []
    @State private var reviews: [CourseReview] = []
    @State private var isLoading = false
    @State private var page = 1
    @State private var hasMore = false

    private var isAllowedForCurrentTab: Bool {
        switch selectedTab {
        case .posts: return showPosts
        case .comments: return showComments
        case .reviews: return showReviews
        }
    }

    var body: some View {
        VStack(spacing: 14) {
            Picker("", selection: $selectedTab) {
                ForEach(ActivityTab.allCases) { tab in
                    Text(tab.label(l10n)).tag(tab)
                }
            }
            .pickerStyle(.segmented)

            if !isAllowedForCurrentTab {
                LiquidCard {
                    Label(l10n.t("profile.privateActivity"), systemImage: "lock.fill")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .center)
                        .padding(.vertical, 16)
                }
            } else if isLoading && currentItemsEmpty {
                ProgressView().padding(.vertical, 32)
            } else if currentItemsEmpty {
                LiquidCard {
                    Text(l10n.t("profile.noActivity"))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .center)
                        .padding(.vertical, 16)
                }
            } else {
                LazyVStack(spacing: 12) {
                    switch selectedTab {
                    case .posts:
                        ForEach(posts) { post in
                            NavigationLink {
                                ForumPostView(post: post)
                            } label: {
                                ForumPostPreviewCard(post: post)
                            }
                            .buttonStyle(.plain)
                        }
                    case .comments:
                        ForEach(comments) { comment in
                            NavigationLink {
                                ForumPostByIDDestinationView(postId: comment.postId)
                            } label: {
                                LiquidCard(cornerRadius: 16, padding: 14) {
                                    VStack(alignment: .leading, spacing: 6) {
                                        Text(htmlToPlainText(comment.content))
                                            .font(.subheadline)
                                            .foregroundStyle(.primary)
                                            .lineLimit(3)
                                        HStack {
                                            Text(ConsensusDateFormatter.relative(comment.createdAt))
                                            Spacer()
                                            Label("\(comment.likesCount)", systemImage: "heart")
                                        }
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    case .reviews:
                        ForEach(reviews) { review in
                            NavigationLink {
                                CourseReviewDestinationView(review: review)
                            } label: {
                                CourseReviewPreviewCard(review: review)
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    if hasMore {
                        Button {
                            Task { await load(reset: false) }
                        } label: {
                            if isLoading {
                                ProgressView()
                            } else {
                                Text(l10n.t("common.loadMore"))
                                    .font(.subheadline.weight(.medium))
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .liquidButtonStyle()
                        .disabled(isLoading)
                    }
                }
            }
        }
        .task(id: selectedTab) {
            await load(reset: true)
        }
    }

    private var currentItemsEmpty: Bool {
        switch selectedTab {
        case .posts: return posts.isEmpty
        case .comments: return comments.isEmpty
        case .reviews: return reviews.isEmpty
        }
    }

    private func load(reset: Bool) async {
        guard isAllowedForCurrentTab else { return }
        if !reset && (!hasMore || isLoading) { return }
        isLoading = true
        let targetPage = reset ? 1 : (page + 1)
        let query = ["page": "\(targetPage)", "page_size": "15"]

        do {
            switch selectedTab {
            case .posts:
                let path = userId.map { "/accounts/users/\($0)/posts/" } ?? "/accounts/my-posts/"
                let res: PaginatedResponse<ForumPost> = try await APIService.shared.get(path, queryItems: query)
                if reset { posts = res.results } else { posts.append(contentsOf: res.results) }
                hasMore = res.next != nil
            case .comments:
                let path = userId.map { "/accounts/users/\($0)/comments/" } ?? "/accounts/my-comments/"
                let res: PaginatedResponse<ForumPostComment> = try await APIService.shared.get(path, queryItems: query)
                if reset { comments = res.results } else { comments.append(contentsOf: res.results) }
                hasMore = res.next != nil
            case .reviews:
                let path = userId.map { "/accounts/users/\($0)/reviews/" } ?? "/accounts/my-reviews/"
                let res: PaginatedResponse<CourseReview> = try await APIService.shared.get(path, queryItems: query)
                if reset { reviews = res.results } else { reviews.append(contentsOf: res.results) }
                hasMore = res.next != nil
            }
            page = targetPage
        } catch {}
        isLoading = false
    }
}
