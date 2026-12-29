import SwiftUI

struct TeacherDetailsView: View {
    let teacherId: String

    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var teacher: Teacher?
    @State private var courses: [TeacherCourseRef] = []
    @State private var isLoading = true
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if isLoading && teacher == nil {
                ProgressView(l10n.t("common.loading"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage, teacher == nil {
                ContentUnavailableView {
                    Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage)
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await loadData() } }
                        .liquidButtonStyle(prominent: true)
                }
            } else if let teacher {
                ScrollView {
                    VStack(spacing: 18) {
                        headerCard(teacher)
                        if hasDetailedRatings(teacher.rating) {
                            ratingsBreakdownCard(teacher.rating)
                        }
                        if let tags = teacher.tags, !tags.isEmpty {
                            tagsCard(tags)
                        }
                        aboutCard(teacher)
                        contactCard(teacher)
                        coursesCard
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 12)
                }
                .refreshable { await loadData() }
            }
        }
        .liquidCanvasBackground()
        .navigationTitle(teacher?.name ?? l10n.t("teachers.title"))
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    ShareLink(item: WebLinkBuilder.teacherURL(teacherId: teacherId)) {
                        Label(l10n.t("common.share"), systemImage: "square.and.arrow.up")
                    }
                    Button {
                        ClipboardHelper.copy(WebLinkBuilder.teacherURL(teacherId: teacherId).absoluteString)
                        auth.showToast(l10n.t("common.copied"))
                    } label: {
                        Label(l10n.t("common.copyLink"), systemImage: "link")
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .task { await loadData() }
    }

    // MARK: - Header

    private func headerCard(_ teacher: Teacher) -> some View {
        LiquidCard(cornerRadius: 24, padding: 20) {
            VStack(spacing: 14) {
                LiquidAvatarView(
                    urlString: teacher.hasRealAvatar ? teacher.avatarUrl : nil,
                    name: teacher.name,
                    isAnonymous: false,
                    size: 84
                )

                VStack(spacing: 5) {
                    Text(teacher.name)
                        .font(.title2.weight(.bold))
                        .multilineTextAlignment(.center)

                    let subtitle = [teacher.title, teacher.department.map(formattedDepartmentName)]
                        .compactMap { $0 }
                        .filter { !$0.isEmpty }
                        .joined(separator: " · ")
                    if !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }

                    if teacher.rosterOnly == true {
                        LiquidPill(text: l10n.t("teachers.rosterOnly"), tint: .secondary)
                    }
                }

                Divider().opacity(0.6)

                LiquidInlineStatsStrip(items: [
                    .init(
                        value: teacher.rating.overall.map { String(format: "%.1f", $0) } ?? "—",
                        label: l10n.t("teachers.overall"),
                        accent: .orange
                    ),
                    .init(
                        value: "\(courses.count)",
                        label: l10n.t("teachers.courses")
                    ),
                    .init(
                        value: "\(teacher.rating.reviewsCount)",
                        label: l10n.t("teachers.reviews")
                    )
                ])
            }
            .frame(maxWidth: .infinity)
        }
    }

    // MARK: - Multi-Dimension Ratings Breakdown

    private func hasDetailedRatings(_ rating: TeacherRating) -> Bool {
        rating.difficulty != nil || rating.friendliness != nil || rating.clarity != nil || (rating.grading?.isEmpty == false)
    }

    private func ratingsBreakdownCard(_ rating: TeacherRating) -> some View {
        LiquidSectionCard(title: l10n.t("teachers.ratingsBreakdown"), systemImage: "chart.bar.fill") {
            VStack(spacing: 12) {
                if let difficulty = rating.difficulty {
                    ratingBarRow(label: l10n.t("attr.difficulty"), score: difficulty, color: .orange)
                }
                if let friendliness = rating.friendliness {
                    ratingBarRow(label: l10n.t("teachers.friendliness"), score: friendliness, color: .green)
                }
                if let clarity = rating.clarity {
                    ratingBarRow(label: l10n.t("teachers.clarity"), score: clarity, color: .blue)
                }
                if let grading = rating.grading, !grading.isEmpty {
                    HStack {
                        Text(l10n.t("attr.grading"))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                        Spacer()
                        LiquidPill(text: l10n.localizedAttributeValue(grading), tint: .accentColor)
                    }
                }
            }
        }
    }

    private func ratingBarRow(label: String, score: Double, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(label).font(.subheadline).foregroundStyle(.secondary)
                Spacer()
                Text(String(format: "%.1f / 10", score))
                    .font(.subheadline.weight(.semibold).monospacedDigit())
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(.primary.opacity(0.08))
                    Capsule()
                        .fill(color.gradient)
                        .frame(width: geo.size.width * min(max(score / 10.0, 0), 1))
                }
            }
            .frame(height: 7)
        }
    }

    // MARK: - Tags

    private func tagsCard(_ tags: [String]) -> some View {
        LiquidSectionCard(title: l10n.t("teachers.tags"), systemImage: "tag") {
            FlowLayout(spacing: 8) {
                ForEach(tags, id: \.self) { tag in
                    LiquidPill(text: "#\(tag)", tint: .accentColor)
                }
            }
        }
    }

    // MARK: - About

    private func aboutCard(_ teacher: Teacher) -> some View {
        let sections: [(String, String)] = [
            (l10n.t("teachers.biography"), teacher.biography),
            (l10n.t("teachers.researchInterests"), teacher.researchInterests),
            (l10n.t("teachers.experience"), teacher.academicAndProfessionalExperience),
            (l10n.t("teachers.qualifications"), teacher.professionalQualifications)
        ].compactMap { label, raw in
            guard let text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
            return (label, text)
        }

        return LiquidSectionCard(title: l10n.t("teachers.about"), systemImage: "person.text.rectangle") {
            if sections.isEmpty {
                Text(l10n.t("teachers.noBio"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(sections, id: \.0) { label, content in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(label)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.tint)
                            Text(content)
                                .font(.subheadline)
                                .foregroundStyle(.primary.opacity(0.88))
                                .textSelection(.enabled)
                        }
                    }
                }
            }
        }
    }

    // MARK: - Contact

    private func contactCard(_ teacher: Teacher) -> some View {
        let rows: [(String, String, String)] = [
            ("envelope", "Email", teacher.email ?? ""),
            ("building.2", "Office", teacher.office ?? ""),
            ("clock", "Office Hours", teacher.officeHours ?? ""),
            ("phone", "Phone", teacher.phone ?? ""),
            ("globe", "Homepage", teacher.websiteUrl ?? ""),
            ("link", "Profile", teacher.profileUrl ?? ""),
            ("graduationcap", "Scholars Hub", teacher.scholarsHubUrl ?? ""),
            ("person.3", "Languages", (teacher.languages ?? []).joined(separator: " / "))
        ]
        let nonEmpty = rows.filter { !$0.2.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

        return LiquidSectionCard(title: l10n.t("teachers.contact"), systemImage: "envelope") {
            if nonEmpty.isEmpty {
                Text(l10n.t("teachers.noContact"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                VStack(spacing: 10) {
                    ForEach(nonEmpty, id: \.1) { icon, label, value in
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: icon)
                                .font(.caption)
                                .foregroundStyle(.tint)
                                .frame(width: 20)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(label)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                if value.hasPrefix("http"), let url = URL(string: value) {
                                    Link(value, destination: url)
                                        .font(.subheadline)
                                        .lineLimit(1)
                                } else {
                                    Text(value)
                                        .font(.subheadline)
                                        .textSelection(.enabled)
                                }
                            }
                            Spacer()
                        }
                    }
                }
            }
        }
    }

    // MARK: - Courses Taught

    private var coursesCard: some View {
        LiquidSectionCard(title: l10n.t("teachers.coursesTaught"), systemImage: "book") {
            if courses.isEmpty {
                Text(l10n.t("teachers.noCourses"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                VStack(spacing: 10) {
                    ForEach(courses) { course in
                        NavigationLink {
                            CourseByIDDestinationView(courseId: course.courseId)
                        } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(course.subjectCode ?? "")
                                        .font(.subheadline.weight(.bold))
                                        .foregroundStyle(.tint)
                                    Spacer()
                                    if let latestTerm = course.terms?.max(by: { $0.sortKey < $1.sortKey }) {
                                        LiquidPill(text: latestTerm.displayText, tint: .accentColor)
                                    }
                                    Image(systemName: "chevron.right")
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                                Text((course.title ?? "").localizedCapitalized)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                if let coTeachers = course.coTeachers, !coTeachers.isEmpty {
                                    Text("\(l10n.t("teachers.coTaughtWith")) \(coTeachers.map(\.name).joined(separator: ", "))")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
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

    // MARK: - Data Loading

    private func loadData() async {
        isLoading = true
        errorMessage = nil
        do {
            let t: Teacher = try await APIService.shared.get("/teachers/\(teacherId)/")
            let c: [TeacherCourseRef] = try await APIService.shared.get("/teachers/\(teacherId)/courses/")
            teacher = t
            courses = c
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
