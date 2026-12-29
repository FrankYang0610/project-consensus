import SwiftUI

// MARK: - Course Vote Bar (Liquid Glass Cluster)

struct CourseVoteBar: View {
    let recommendCount: Int
    let notRecommendCount: Int
    let userVote: String?
    let isVoting: Bool
    let onVote: (String) -> Void

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidGlassCluster(spacing: 10) {
            HStack(spacing: 10) {
                voteButton(
                    voteType: "recommend",
                    title: l10n.t("courses.recommend"),
                    count: recommendCount,
                    icon: userVote == "recommend" ? "hand.thumbsup.fill" : "hand.thumbsup",
                    activeTint: .green
                )

                voteButton(
                    voteType: "notRecommend",
                    title: l10n.t("courses.notRecommend"),
                    count: notRecommendCount,
                    icon: userVote == "notRecommend" ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                    activeTint: .red
                )
            }
        }
    }

    private func voteButton(
        voteType: String,
        title: String,
        count: Int,
        icon: String,
        activeTint: Color
    ) -> some View {
        let isSelected = userVote == voteType
        return Button {
            onVote(voteType)
        } label: {
            HStack(spacing: 5) {
                Image(systemName: icon)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(isSelected ? .white : activeTint)

                Text(title)
                    .font(.footnote.weight(.semibold))
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)

                Text("\(count)")
                    .font(.footnote.weight(.bold).monospacedDigit())
                    .foregroundStyle(isSelected ? .white.opacity(0.9) : .secondary)
            }
            .foregroundStyle(isSelected ? .white : .primary)
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: 40)
            .liquidGlassCapsule(
                tint: isSelected ? activeTint : nil,
                interactive: true
            )
        }
        .buttonStyle(.plain)
        .disabled(isVoting)
    }
}

// MARK: - AI Summary Card

struct CourseAISummaryCard: View {
    let summary: String
    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidSectionCard(title: l10n.t("courses.aiSummary"), systemImage: "sparkles") {
            Text(summary)
                .font(.subheadline)
                .foregroundStyle(.primary.opacity(0.88))
                .textSelection(.enabled)
        }
    }
}

// MARK: - Course Links Card

struct CourseLinksCard: View {
    let homepageUrl: String?
    let syllabusUrl: String?

    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        let links: [(String, String, URL)] = [
            homepageUrl.flatMap { URL(string: $0) }.map { ("globe", l10n.t("courses.homepage"), $0) },
            syllabusUrl.flatMap { URL(string: $0) }.map { ("doc.text", l10n.t("courses.syllabus"), $0) }
        ].compactMap { $0 }

        if !links.isEmpty {
            LiquidSectionCard(title: l10n.t("courses.links"), systemImage: "link") {
                HStack(spacing: 10) {
                    ForEach(links, id: \.1) { icon, label, url in
                        Link(destination: url) {
                            Label(label, systemImage: icon)
                                .font(.subheadline.weight(.medium))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 10)
                                .liquidGlassCapsule(tint: .accentColor.opacity(0.16), interactive: true)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }
}

// MARK: - Curriculum Card

struct CourseCurriculumCard: View {
    let curriculum: [CurriculumCollege]
    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidSectionCard(title: l10n.t("courses.curriculum"), systemImage: "list.bullet.rectangle.portrait") {
            VStack(alignment: .leading, spacing: 12) {
                ForEach(curriculum) { college in
                    DisclosureGroup {
                        VStack(alignment: .leading, spacing: 10) {
                            ForEach(college.majors) { major in
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(major.name)
                                        .font(.subheadline.weight(.semibold))
                                    FlowLayout(spacing: 6) {
                                        ForEach(major.semesters) { sem in
                                            let badge = [sem.termDisplay, sem.yearLevel?.uppercased()]
                                                .compactMap { $0 }
                                                .joined(separator: " · ")
                                            if let url = URL(string: sem.url), sem.url.hasPrefix("http") {
                                                Link(destination: url) {
                                                    LiquidPill(text: badge, systemImage: "arrow.up.right", tint: .accentColor)
                                                }
                                            } else {
                                                LiquidPill(text: badge, tint: .secondary)
                                            }
                                        }
                                    }
                                }
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                            }
                        }
                        .padding(.top, 6)
                    } label: {
                        Text(college.name)
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.primary)
                    }
                }
            }
        }
    }
}

// MARK: - Other Teachers Same Course Card

struct CourseOtherTeachersCard: View {
    let otherCourses: [OtherTeacherCourse]
    @Environment(LocalizationManager.self) private var l10n
    @State private var isExpanded = false

    var body: some View {
        LiquidCard {
            VStack(alignment: .leading, spacing: isExpanded ? 14 : 0) {
                Button {
                    withAnimation(.snappy(duration: 0.28)) {
                        isExpanded.toggle()
                    }
                } label: {
                    HStack(spacing: 8) {
                        Label(l10n.t("courses.otherTeachers"), systemImage: "person.2.wave.2")
                            .font(.headline)
                            .foregroundStyle(.primary)

                        Spacer()

                        LiquidPill(text: "\(otherCourses.count)", tint: .secondary)

                        Image(systemName: "chevron.down")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.secondary)
                            .rotationEffect(.degrees(isExpanded ? 180 : 0))
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if isExpanded {
                    VStack(spacing: 10) {
                        ForEach(otherCourses) { item in
                            NavigationLink {
                                CourseByIDDestinationView(courseId: item.courseId)
                            } label: {
                                HStack(spacing: 12) {
                                    LiquidAvatarView(
                                        urlString: item.teacherAvatarUrl,
                                        name: item.teacherName,
                                        isAnonymous: false,
                                        size: 38
                                    )

                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(item.teacherName)
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(.primary)
                                        if let co = item.coTeachers, !co.isEmpty {
                                            Text("\(l10n.t("teachers.coTaughtWith")) \(co.map(\.name).joined(separator: ", "))")
                                                .font(.caption2)
                                                .foregroundStyle(.secondary)
                                                .lineLimit(1)
                                        }
                                    }

                                    Spacer()

                                    if item.rating.reviewsCount > 0 {
                                        VStack(alignment: .trailing, spacing: 2) {
                                            StarRatingView(rating10: item.rating.score, starSize: 9)
                                            Text("\(item.rating.reviewsCount) \(l10n.t("courses.reviews"))")
                                                .font(.caption2)
                                                .foregroundStyle(.secondary)
                                        }
                                    }

                                    Image(systemName: "chevron.right")
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                                .padding(12)
                                .concentricRowSurface()
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .transition(.opacity.combined(with: .move(edge: .top)))
                }
            }
            .clipped()
        }
    }
}

// MARK: - Course By ID Loader Destination

struct CourseByIDDestinationView: View {
    let courseId: String
    var initialReviewId: String? = nil

    @Environment(LocalizationManager.self) private var l10n
    @State private var course: Course?
    @State private var isLoading = true
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if let course {
                CourseDetailView(course: course, initialReviewId: initialReviewId)
            } else if isLoading {
                ProgressView(l10n.t("courses.loadingCourses"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ContentUnavailableView {
                    Label(l10n.t("error.notFound"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage ?? l10n.t("common.failedToLoad"))
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await loadCourse() } }
                        .liquidButtonStyle(prominent: true)
                }
            }
        }
        .liquidCanvasBackground()
        .task(id: courseId) { await loadCourse() }
    }

    private func loadCourse() async {
        if course != nil { return }
        isLoading = true
        errorMessage = nil
        do {
            course = try await APIService.shared.get("/courses/\(courseId)/")
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
