import SwiftUI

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
