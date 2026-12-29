import SwiftUI

// MARK: - About View (Native Inset-Grouped List + Live Stats)

struct AboutView: View {
    @Environment(LocalizationManager.self) private var l10n

    @State private var forumPostsCount: Int?
    @State private var coursesCount: Int?
    @State private var reviewsCount: Int?
    @State private var teachersCount: Int?

    var body: some View {
        List {
            Section {
                VStack(spacing: 8) {
                    Image(systemName: "graduationcap.circle.fill")
                        .font(.system(size: 52))
                        .foregroundStyle(.tint)
                    Text("polyu.life")
                        .font(.title2.weight(.bold))
                    Text(l10n.t("info.aboutSubtitle"))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
            }

            Section(l10n.t("info.aboutStatsTitle")) {
                LiquidInlineStatsStrip(items: [
                    .init(value: forumPostsCount.map { $0.formatted() } ?? "—", label: l10n.t("tab.forum"), accent: .teal),
                    .init(value: coursesCount.map { $0.formatted() } ?? "—", label: l10n.t("tab.courses"), accent: .blue),
                    .init(value: reviewsCount.map { $0.formatted() } ?? "—", label: l10n.t("tab.reviews"), accent: .orange),
                    .init(value: teachersCount.map { $0.formatted() } ?? "—", label: l10n.t("tab.teachers"), accent: .purple)
                ])
                .padding(.vertical, 4)
            }

            Section(l10n.t("info.aboutWhatIsTitle")) {
                Text(l10n.t("info.aboutWhatIsBody"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }

            Section(l10n.t("info.aboutRepoTitle")) {
                Text(l10n.t("info.aboutRepoBody"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)

                Link(destination: WebLinkBuilder.External.githubRepository) {
                    Label("GitHub Repository", systemImage: "chevron.left.forwardslash.chevron.right")
                }

                Link(destination: WebLinkBuilder.External.githubIssues) {
                    Label("Issues & Feedback", systemImage: "exclamationmark.bubble")
                }
            }

            Section(l10n.t("info.aboutTeamTitle")) {
                teamLinkRow(name: "Jim Yang", destination: WebLinkBuilder.External.authorJimYang)
                teamLinkRow(name: "Frank Yang", destination: WebLinkBuilder.External.authorFrankYang)
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .scrollEdgeEffectStyle(.soft, for: .all)
        .refreshable { await loadStats() }
        .navigationTitle(l10n.t("info.about"))
        .toolbarTitleDisplayMode(.inline)
        .task { await loadStats() }
    }

    private func teamLinkRow(name: String, destination: URL) -> some View {
        Link(destination: destination) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(name).font(.headline).foregroundStyle(.primary)
                    Text(l10n.t("info.coCreator")).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.tertiary)
            }
        }
    }

    private func loadStats() async {
        forumPostsCount = (try? await APIService.shared.get("/forum/posts/stats/") as ForumStatsResponse)?.forumPosts
        coursesCount = (try? await APIService.shared.get("/courses/stats/") as CourseStatsResponse)?.courses
        reviewsCount = (try? await APIService.shared.get("/reviews/stats/") as ReviewStatsResponse)?.courseReviews
        teachersCount = (try? await APIService.shared.get("/teachers/stats/") as TeacherStatsResponse)?.teachers
    }
}
