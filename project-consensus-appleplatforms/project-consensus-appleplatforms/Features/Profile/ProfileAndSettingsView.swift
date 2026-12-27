import SwiftUI

struct ProfileAndSettingsView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var showEditProfile = false
    @State private var showChangePassword = false
    @State private var isUpdatingPrivacy = false

    var body: some View {
        NavigationStack {
            List {
                if let user = auth.currentUser {
                    accountHeaderSection(user)
                    activitySection(user)
                    privacySection(user)
                } else {
                    guestHeaderSection
                }

                preferencesSection
                communityInfoSection

                if auth.isAuthenticated {
                    Section {
                        Button(role: .destructive) {
                            Task { await auth.logout() }
                        } label: {
                            Text(l10n.t("auth.signOut"))
                                .frame(maxWidth: .infinity, alignment: .center)
                                .fontWeight(.medium)
                        }
                    }
                }
            }
            #if os(iOS)
            .listStyle(.insetGrouped)
            #else
            .formStyle(.grouped)
            #endif
            .refreshable {
                await auth.refreshCurrentUser()
            }
            .navigationTitle(l10n.t("profile.title"))
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(l10n.t("common.done")) { dismiss() }
                }
            }
            .sheet(isPresented: $showEditProfile) {
                if let user = auth.currentUser {
                    EditProfileSheet(user: user)
                }
            }
            .sheet(isPresented: $showChangePassword) {
                ChangePasswordSheet()
            }
        }
    }

    // MARK: - Guest Header

    private var guestHeaderSection: some View {
        Section {
            VStack(spacing: 14) {
                Image(systemName: "person.crop.circle.badge.checkmark")
                    .font(.system(size: 48))
                    .foregroundStyle(.tint)

                VStack(spacing: 4) {
                    Text(l10n.t("profile.guestTitle"))
                        .font(.headline)
                    Text(l10n.t("profile.guestDesc"))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }

                LiquidGlassCluster(spacing: 10) {
                    HStack(spacing: 10) {
                        Button {
                            dismiss()
                            auth.authSheetMode = .login
                            auth.showAuthSheet = true
                        } label: {
                            Text(l10n.t("auth.signIn"))
                                .font(.subheadline.weight(.semibold))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 4)
                        }
                        .liquidButtonStyle(prominent: true)

                        Button {
                            dismiss()
                            auth.authSheetMode = .register
                            auth.showAuthSheet = true
                        } label: {
                            Text(l10n.t("auth.register"))
                                .font(.subheadline.weight(.semibold))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 4)
                        }
                        .liquidButtonStyle()
                    }
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
        }
    }

    // MARK: - Signed-In Account Section (Native Apple Account Style)

    private func accountHeaderSection(_ user: User) -> some View {
        Section {
            Button {
                showEditProfile = true
            } label: {
                HStack(spacing: 14) {
                    LiquidAvatarView(
                        urlString: user.avatar,
                        name: user.nickname,
                        isAnonymous: false,
                        size: 58
                    )

                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            Text(user.nickname)
                                .font(.title3.weight(.semibold))
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                            if let pronouns = user.pronouns, !pronouns.isEmpty {
                                Text(pronouns)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(.secondary.opacity(0.12), in: Capsule())
                            }
                        }

                        Text(accountSubtitle(for: user))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)

                        Text("\(user.stats.joinedDays) \(l10n.t("profile.joinedDays"))")
                            .font(.caption)
                            .foregroundStyle(.tertiary)
                    }

                    Spacer()

                    Image(systemName: "chevron.right")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.tertiary)
                }
                .padding(.vertical, 4)
            }
            .buttonStyle(.plain)

            Button {
                showEditProfile = true
            } label: {
                Label(l10n.t("profile.editProfile"), systemImage: "pencil")
            }

            Button {
                showChangePassword = true
            } label: {
                Label(l10n.t("auth.changePassword"), systemImage: "key")
            }
        }
    }

    /// Avoids duplicate email/username lines and double `@` for legacy email-based usernames.
    private func accountSubtitle(for user: User) -> String {
        let username = user.username.trimmingCharacters(in: .whitespacesAndNewlines)
        let email = user.email?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if email.isEmpty {
            return username.contains("@") ? username : "@\(username)"
        }
        if username.caseInsensitiveCompare(email) == .orderedSame || username.contains("@") {
            return email
        }
        return "@\(username) · \(email)"
    }

    // MARK: - Activity Section

    private func activitySection(_ user: User) -> some View {
        Section(l10n.t("profile.activity")) {
            NavigationLink {
                MyActivityView(selectedTab: .posts)
            } label: {
                HStack {
                    Label(l10n.t("profile.myPosts"), systemImage: "doc.richtext")
                    Spacer()
                    Text("\(user.stats.forumPostsCount)")
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
            }

            NavigationLink {
                MyActivityView(selectedTab: .comments)
            } label: {
                HStack {
                    Label(l10n.t("profile.myComments"), systemImage: "bubble.left.and.bubble.right")
                    Spacer()
                    Text("\(user.stats.forumPostCommentsCount)")
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
            }

            NavigationLink {
                MyActivityView(selectedTab: .reviews)
            } label: {
                HStack {
                    Label(l10n.t("profile.myReviews"), systemImage: "star.bubble")
                    Spacer()
                    Text("\(user.stats.courseReviewsCount)")
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
            }
        }
    }

    // MARK: - Privacy Section

    private func privacySection(_ user: User) -> some View {
        Section(l10n.t("profile.privacy")) {
            Toggle(
                l10n.t("profile.showPostsPublicly"),
                isOn: Binding(
                    get: { user.showForumPostsPublicly },
                    set: { val in Task { await updatePrivacy(posts: val) } }
                )
            )
            .disabled(isUpdatingPrivacy)

            Toggle(
                l10n.t("profile.showCommentsPublicly"),
                isOn: Binding(
                    get: { user.showForumPostCommentsPublicly },
                    set: { val in Task { await updatePrivacy(comments: val) } }
                )
            )
            .disabled(isUpdatingPrivacy)

            Toggle(
                l10n.t("profile.showReviewsPublicly"),
                isOn: Binding(
                    get: { user.showCourseReviewsPublicly },
                    set: { val in Task { await updatePrivacy(reviews: val) } }
                )
            )
            .disabled(isUpdatingPrivacy)
        }
    }

    private func updatePrivacy(posts: Bool? = nil, comments: Bool? = nil, reviews: Bool? = nil) async {
        isUpdatingPrivacy = true
        var payload = UpdateProfileRequest()
        payload.show_forum_posts_publicly = posts
        payload.show_forum_post_comments_publicly = comments
        payload.show_course_reviews_publicly = reviews
        do {
            try await auth.updateProfile(payload)
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isUpdatingPrivacy = false
    }

    // MARK: - Preferences Section

    private var preferencesSection: some View {
        @Bindable var l10nBindable = l10n
        return Section(l10n.t("settings.section")) {
            Picker(selection: $l10nBindable.language) {
                ForEach(AppLanguage.allCases) { lang in
                    Text(lang.nativeLabel).tag(lang)
                }
            } label: {
                Label(l10n.t("settings.language"), systemImage: "globe")
            }

            Picker(selection: $l10nBindable.appearance) {
                Text(l10n.t("settings.appearance.system")).tag(AppAppearance.system)
                Text(l10n.t("settings.appearance.light")).tag(AppAppearance.light)
                Text(l10n.t("settings.appearance.dark")).tag(AppAppearance.dark)
            } label: {
                Label(l10n.t("settings.appearance"), systemImage: "circle.lefthalf.filled")
            }
        }
    }

    // MARK: - Community & Info Section

    private var communityInfoSection: some View {
        Section(l10n.t("info.section")) {
            NavigationLink {
                ResourcesView()
            } label: {
                Label(l10n.t("info.resources"), systemImage: "link.circle")
            }

            NavigationLink {
                AboutView()
            } label: {
                Label(l10n.t("info.about"), systemImage: "sparkles")
            }

            NavigationLink {
                TermsOfServiceView()
            } label: {
                Label(l10n.t("info.tos"), systemImage: "doc.text")
            }
        }
    }
}
