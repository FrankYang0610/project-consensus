import SwiftUI

// MARK: - PolyU Resources View

struct ResourcesView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    private struct ResourceItem: Identifiable {
        let id: String
        let title: String
        let subtitle: String
        let icon: String
        let url: URL
    }

    private let resources: [ResourceItem] = [
        ResourceItem(
            id: "polyu-main",
            title: "PolyU Official Website",
            subtitle: "The Hong Kong Polytechnic University homepage.",
            icon: "building.columns.fill",
            url: URL(string: "https://www.polyu.edu.hk/en/")!
        ),
        ResourceItem(
            id: "polyu-library",
            title: "PolyU Library",
            subtitle: "Pao Yue-kong Library homepage & catalog.",
            icon: "books.vertical.fill",
            url: URL(string: "https://www.lib.polyu.edu.hk/")!
        ),
        ResourceItem(
            id: "polyu-library-booking",
            title: "Library Booking",
            subtitle: "Study rooms, seats, and facility reservations.",
            icon: "calendar.badge.clock",
            url: URL(string: "https://booking.lib.polyu.edu.hk/")!
        )
    ]

    var body: some View {
        List {
            Section {
                ForEach(resources) { item in
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 12) {
                            Image(systemName: item.icon)
                                .font(.title3)
                                .foregroundStyle(.tint)
                                .frame(width: 34)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.title).font(.headline)
                                Text(item.subtitle)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        LiquidGlassCluster(spacing: 8) {
                            HStack(spacing: 8) {
                                Button {
                                    ClipboardHelper.copy(item.url.absoluteString)
                                    auth.showToast(l10n.t("common.copied"))
                                } label: {
                                    Label(l10n.t("common.copyLink"), systemImage: "doc.on.doc")
                                        .font(.footnote.weight(.medium))
                                        .frame(maxWidth: .infinity)
                                }
                                .liquidButtonStyle()

                                Link(destination: item.url) {
                                    Label(l10n.t("common.open"), systemImage: "arrow.up.right.square")
                                        .font(.footnote.weight(.medium))
                                        .frame(maxWidth: .infinity)
                                }
                                .liquidButtonStyle(prominent: true)
                            }
                        }
                    }
                    .padding(.vertical, 6)
                }
            } footer: {
                Text(l10n.t("info.resourcesDesc"))
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .scrollEdgeEffectStyle(.soft, for: .all)
        .navigationTitle(l10n.t("info.resources"))
        .toolbarTitleDisplayMode(.inline)
    }
}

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

                Link(destination: URL(string: "https://github.com/FrankYang0610/project-consensus")!) {
                    Label("GitHub Repository", systemImage: "chevron.left.forwardslash.chevron.right")
                }

                Link(destination: URL(string: "https://github.com/FrankYang0610/project-consensus/issues")!) {
                    Label("Issues & Feedback", systemImage: "exclamationmark.bubble")
                }
            }

            Section(l10n.t("info.aboutTeamTitle")) {
                Link(destination: URL(string: "https://github.com/FivespeedDoc")!) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Jim Yang").font(.headline).foregroundStyle(.primary)
                            Text(l10n.t("info.coCreator")).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.tertiary)
                    }
                }

                Link(destination: URL(string: "https://github.com/FrankYang0610")!) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Frank Yang").font(.headline).foregroundStyle(.primary)
                            Text(l10n.t("info.coCreator")).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.tertiary)
                    }
                }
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

    private func loadStats() async {
        forumPostsCount = (try? await APIService.shared.get("/forum/posts/stats/") as ForumStatsResponse)?.forumPosts
        coursesCount = (try? await APIService.shared.get("/courses/stats/") as CourseStatsResponse)?.courses
        reviewsCount = (try? await APIService.shared.get("/reviews/stats/") as ReviewStatsResponse)?.courseReviews
        teachersCount = (try? await APIService.shared.get("/teachers/stats/") as TeacherStatsResponse)?.teachers
    }
}

// MARK: - Terms of Service View

struct TermsOfServiceView: View {
    @Environment(LocalizationManager.self) private var l10n

    private let sectionNumbers = 1...10

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(l10n.t("info.tosUpdated"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text(l10n.t("tos.intro"))
                        .font(.subheadline)
                }
                .padding(.vertical, 4)
            }

            ForEach(sectionNumbers, id: \.self) { num in
                Section(l10n.t("tos.s\(num).title")) {
                    Text(l10n.t("tos.s\(num).body"))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .scrollEdgeEffectStyle(.soft, for: .all)
        .navigationTitle(l10n.t("info.tos"))
        .toolbarTitleDisplayMode(.inline)
    }
}
