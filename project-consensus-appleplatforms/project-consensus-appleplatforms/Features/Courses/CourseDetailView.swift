import SwiftUI

enum ReviewSortOption: String, CaseIterable, Identifiable {
    case updated
    case newest
    case likes
    case highest
    case lowest

    var id: String { rawValue }

    var apiValue: String {
        switch self {
        case .updated: return "-updated_at"
        case .newest: return "-created_at"
        case .likes: return "-likes_count"
        case .highest: return "-overall_rating"
        case .lowest: return "overall_rating"
        }
    }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .updated: return l10n.t("reviews.sort.updated")
        case .newest: return l10n.t("reviews.sort.newest")
        case .likes: return l10n.t("reviews.sort.likes")
        case .highest: return l10n.t("reviews.sort.highest")
        case .lowest: return l10n.t("reviews.sort.lowest")
        }
    }
}

struct CourseDetailView: View {
    let initialCourse: Course
    let initialReviewId: String?

    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var course: Course
    @State private var recommendCount: Int
    @State private var notRecommendCount: Int
    @State private var userVote: String?
    @State private var isVoting = false

    @State private var reviews: [CourseReview] = []
    @State private var isLoadingReviews = true
    @State private var reviewsError: String?
    @State private var currentPage = 1
    @State private var hasMore = true
    @State private var reviewSort: ReviewSortOption = .updated
    @State private var selectedReview: CourseReview?
    @State private var showReviewComposer = false
    @State private var pendingScrollAnchorId: String?

    init(course: Course, initialReviewId: String? = nil) {
        self.initialCourse = course
        self.initialReviewId = initialReviewId
        _course = State(initialValue: course)
        _recommendCount = State(initialValue: course.rating.recommendCount ?? 0)
        _notRecommendCount = State(initialValue: course.rating.notRecommendCount ?? 0)
        _userVote = State(initialValue: course.userVote)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 18) {
                    headerCard

                    if let attrs = course.attributes, attrs.hasAny {
                        LiquidSectionCard(title: l10n.t("courses.attributes"), systemImage: "chart.bar.xaxis") {
                            CourseAttributesGrid(attributes: attrs)
                        }
                    }

                    if let aiSummary = course.aiSummary, !aiSummary.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        CourseAISummaryCard(summary: aiSummary)
                    }

                    CourseLinksCard(homepageUrl: course.courseHomepageUrl, syllabusUrl: course.syllabusUrl)

                    teachersCard

                    if let curriculum = course.curriculum, !curriculum.isEmpty {
                        CourseCurriculumCard(curriculum: curriculum)
                    }

                    if let others = course.otherTeacherCourses, !others.isEmpty {
                        CourseOtherTeachersCard(otherCourses: others)
                    }

                    reviewsSection
                }
                .padding(.horizontal)
                .padding(.vertical, 12)
            }
            .refreshable {
                await refreshCourseDetail()
                await loadReviews()
            }
            .onChange(of: pendingScrollAnchorId) { _, anchorId in
                guard let anchorId else { return }
                withAnimation {
                    proxy.scrollTo(anchorId, anchor: .center)
                }
                pendingScrollAnchorId = nil
            }
        }
        .liquidCanvasBackground()
        .navigationTitle(course.subjectCode)
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    ShareLink(item: WebLinkBuilder.courseURL(courseId: course.courseId)) {
                        Label(l10n.t("common.share"), systemImage: "square.and.arrow.up")
                    }
                    Button {
                        ClipboardHelper.copy(WebLinkBuilder.courseURL(courseId: course.courseId).absoluteString)
                        auth.showToast(l10n.t("common.copied"))
                    } label: {
                        Label(l10n.t("common.copyLink"), systemImage: "link")
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .task {
            async let detailTask: Void = refreshCourseDetail()
            async let reviewsTask: Void = loadReviews()
            _ = await (detailTask, reviewsTask)
        }
        .onChange(of: reviewSort) { _, _ in
            Task { await loadReviews() }
        }
        .sheet(item: $selectedReview) { review in
            NavigationStack {
                CourseReviewDetailView(
                    review: review,
                    course: course,
                    onReviewUpdated: { updated in
                        if let idx = reviews.firstIndex(where: { $0.id == updated.id }) {
                            reviews[idx] = updated
                        }
                        selectedReview = updated
                    },
                    onReviewDeleted: { deletedId in
                        reviews.removeAll { $0.id == deletedId }
                        selectedReview = nil
                        Task { await refreshCourseDetail() }
                    }
                )
            }
        }
        .sheet(isPresented: $showReviewComposer) {
            CourseReviewComposerView(course: course) { newReview in
                reviews.insert(newReview, at: 0)
                Task { await refreshCourseDetail() }
            }
        }
    }

    // MARK: - Hero Header Card

    private var headerCard: some View {
        LiquidCard(cornerRadius: 24, padding: 18) {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .top, spacing: 14) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(course.title.localizedCapitalized)
                            .font(.title3.weight(.bold))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)

                        if let dept = course.department, !dept.isEmpty {
                            Text(formattedDepartmentName(dept))
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }

                        if !courseMetaInfo.isEmpty {
                            Text(courseMetaInfo)
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                        }
                    }

                    Spacer(minLength: 4)

                    VStack(alignment: .trailing, spacing: 3) {
                        Text(course.rating.reviewsCount > 0 ? String(format: "%.1f", course.rating.score) : "—")
                            .font(.system(size: 30, weight: .bold, design: .rounded).monospacedDigit())
                            .foregroundStyle(course.rating.reviewsCount > 0 ? .orange : .secondary)

                        if course.rating.reviewsCount > 0 {
                            StarRatingView(rating10: course.rating.score, starSize: 9, showNumber: false)
                        }

                        Text("\(course.rating.reviewsCount) \(l10n.t("courses.reviews"))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }

                Divider().opacity(0.6)

                CourseVoteBar(
                    recommendCount: recommendCount,
                    notRecommendCount: notRecommendCount,
                    userVote: userVote,
                    isVoting: isVoting
                ) { voteType in
                    auth.requireAuth {
                        Task { await submitVote(voteType) }
                    }
                }
            }
        }
    }

    private var courseMetaInfo: String {
        var parts: [String] = []
        if let lv = course.level, !lv.isEmpty {
            parts.append("\(l10n.t("courses.level")) \(lv)")
        }
        if course.creditsText != "—" && !course.creditsText.isEmpty {
            parts.append("\(course.creditsText) \(l10n.t("courses.credits"))")
        }
        if let latestTerm = course.allTerms.sorted(by: { $0.sortKey > $1.sortKey }).first {
            parts.append(latestTerm.displayText)
        }
        return parts.joined(separator: " · ")
    }

    // MARK: - Teachers Card

    private var teachersCard: some View {
        LiquidSectionCard(title: l10n.t("courses.teachers"), systemImage: "person.2") {
            if course.teacherList.isEmpty {
                Text(l10n.t("courses.noTeachers"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                VStack(spacing: 10) {
                    ForEach(course.teacherList) { teacher in
                        NavigationLink {
                            TeacherDetailsView(teacherId: teacher.id)
                        } label: {
                            HStack(spacing: 12) {
                                LiquidAvatarView(
                                    urlString: teacher.avatarUrl,
                                    name: teacher.name,
                                    isAnonymous: false,
                                    size: 38
                                )

                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Text(teacher.name)
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(.primary)
                                        if teacher.rosterOnly == true {
                                            LiquidPill(text: l10n.t("teachers.rosterOnly"), tint: .secondary)
                                        }
                                    }
                                    if let dept = teacher.department, !dept.isEmpty {
                                        Text(formattedDepartmentName(dept))
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                }

                                Spacer()

                                Image(systemName: "chevron.right")
                                    .font(.caption)
                                    .foregroundStyle(.tertiary)
                            }
                            .padding(12)
                            .background(.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    // MARK: - Reviews Section

    private var reviewsSection: some View {
        LiquidSectionCard(
            title: "\(l10n.t("courses.reviews")) (\(course.rating.reviewsCount))",
            systemImage: "star.bubble",
            trailing: AnyView(
                HStack(spacing: 8) {
                    Menu {
                        Picker("", selection: $reviewSort) {
                            ForEach(ReviewSortOption.allCases) { opt in
                                Text(opt.label(l10n)).tag(opt)
                            }
                        }
                    } label: {
                        Image(systemName: "arrow.up.arrow.down")
                            .font(.subheadline.weight(.semibold))
                            .frame(width: 32, height: 32)
                            .liquidGlassCircle(interactive: true)
                    }

                    if course.userHasReview != true {
                        Button {
                            auth.requireAuth {
                                showReviewComposer = true
                            }
                        } label: {
                            Label(l10n.t("reviews.writeReview"), systemImage: "square.and.pencil")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 7)
                                .liquidGlassCapsule(tint: .accentColor, interactive: true)
                        }
                        .buttonStyle(.plain)
                    }
                }
            )
        ) {
            if course.userHasReview == true {
                Label(l10n.t("reviews.alreadyReviewed"), systemImage: "checkmark.circle.fill")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.green)
            }

            if isLoadingReviews && reviews.isEmpty {
                ProgressView()
                    .frame(maxWidth: .infinity, minHeight: 80)
            } else if let error = reviewsError, reviews.isEmpty {
                VStack(spacing: 8) {
                    Text(error)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                    Button(l10n.t("common.retry")) { Task { await loadReviews() } }
                        .liquidButtonStyle()
                }
                .frame(maxWidth: .infinity)
            } else if reviews.isEmpty {
                Text(l10n.t("reviews.empty"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, minHeight: 60)
            } else {
                VStack(spacing: 12) {
                    ForEach(reviews) { review in
                        Button { selectedReview = review } label: {
                            CourseReviewCard(review: review) {
                                await toggleLikeReview(review)
                            }
                        }
                        .buttonStyle(.plain)
                        .id("review-\(review.id)")
                    }

                    if hasMore {
                        Button {
                            Task { await loadMoreReviews() }
                        } label: {
                            Group {
                                if isLoadingReviews {
                                    ProgressView()
                                } else {
                                    Text(l10n.t("common.loadMore"))
                                        .font(.subheadline.weight(.medium))
                                }
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 8)
                        }
                        .liquidButtonStyle()
                        .disabled(isLoadingReviews)
                    }
                }
            }
        }
        .id("course-reviews-section")
    }

    // MARK: - Networking

    private func refreshCourseDetail() async {
        do {
            let detailed: Course = try await APIService.shared.get("/courses/\(course.courseId)/")
            course = detailed
            recommendCount = detailed.rating.recommendCount ?? recommendCount
            notRecommendCount = detailed.rating.notRecommendCount ?? notRecommendCount
            userVote = detailed.userVote
        } catch {
            // Keep existing course data if detail refresh fails
        }
    }

    private func submitVote(_ voteType: String) async {
        isVoting = true
        do {
            let res: VoteCourseResponse = try await APIService.shared.post(
                "/courses/\(course.courseId)/vote/",
                body: CourseVoteRequest(voteType: voteType)
            )
            recommendCount = res.rating.recommendCount
            notRecommendCount = res.rating.notRecommendCount
            userVote = res.userVote
        } catch {
            auth.showToast(error.localizedDescription)
        }
        isVoting = false
    }

    private func loadReviews() async {
        isLoadingReviews = true
        reviewsError = nil
        do {
            let response: PaginatedResponse<CourseReview> = try await APIService.shared.get(
                "/reviews/",
                queryItems: [
                    "courseId": course.courseId,
                    "ordering": reviewSort.apiValue,
                    "page": "1",
                    "page_size": "10"
                ]
            )
            reviews = response.results
            hasMore = response.next != nil
            currentPage = 1
            if let initialReviewId {
                pendingScrollAnchorId = reviews.contains(where: { $0.id == initialReviewId })
                    ? "review-\(initialReviewId)"
                    : "course-reviews-section"
            }
        } catch {
            reviewsError = error.localizedDescription
        }
        isLoadingReviews = false
    }

    private func loadMoreReviews() async {
        guard hasMore, !isLoadingReviews else { return }
        isLoadingReviews = true
        let nextPage = currentPage + 1
        do {
            let response: PaginatedResponse<CourseReview> = try await APIService.shared.get(
                "/reviews/",
                queryItems: [
                    "courseId": course.courseId,
                    "ordering": reviewSort.apiValue,
                    "page": "\(nextPage)",
                    "page_size": "10"
                ]
            )
            reviews.append(contentsOf: response.results)
            hasMore = response.next != nil
            currentPage = nextPage
        } catch {}
        isLoadingReviews = false
    }

    private func toggleLikeReview(_ review: CourseReview) async {
        guard auth.isAuthenticated else {
            auth.requireAuth {}
            return
        }
        do {
            let updated: CourseReview = try await APIService.shared.post("/reviews/\(review.id)/toggle_like/")
            if let idx = reviews.firstIndex(where: { $0.id == updated.id }) {
                reviews[idx] = updated
            }
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }
}
