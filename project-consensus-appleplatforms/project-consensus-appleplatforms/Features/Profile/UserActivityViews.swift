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
        ScrollView {
            UserActivityFeedSection(
                userId: nil,
                selectedTab: $selectedTab,
                showPosts: true,
                showComments: true,
                showReviews: true
            )
            .padding()
        }
        .liquidCanvasBackground()
        .navigationTitle(l10n.t("profile.activity"))
        .toolbarTitleDisplayMode(.inline)
    }
}

// MARK: - Shared Paginated Activity Feed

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
