import SwiftUI

// MARK: - Department Level Query

struct CourseLevelQuery: Hashable {
    let department: String
    let level: String
}

// MARK: - Level 2: Dynamic Department Levels (`/courses/department-levels/`)

struct DepartmentLevelsView: View {
    let department: DepartmentWithOfferedCoursesCount

    @Environment(LocalizationManager.self) private var l10n
    @State private var levels: [CourseLevelWithCount] = []
    @State private var isLoading = true
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if isLoading && levels.isEmpty {
                ProgressView(l10n.t("common.loading"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage, levels.isEmpty {
                ContentUnavailableView {
                    Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage)
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await loadLevels() } }
                        .liquidButtonStyle(prominent: true)
                }
            } else if levels.isEmpty {
                ContentUnavailableView(l10n.t("courses.noCourses"), systemImage: "book")
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(levels) { item in
                            NavigationLink(value: CourseLevelQuery(department: department.name, level: item.level)) {
                                LiquidCard(cornerRadius: 18, padding: 14) {
                                    HStack {
                                        let label = item.level == "Other"
                                            ? l10n.t("courses.otherLevel")
                                            : "\(l10n.t("courses.level")) \(item.level)"
                                        Text(label)
                                            .font(.headline)
                                            .foregroundStyle(.primary)
                                        Spacer()
                                        LiquidPill(text: "\(item.count)", tint: .accentColor)
                                        Image(systemName: "chevron.right")
                                            .font(.caption.weight(.semibold))
                                            .foregroundStyle(.tertiary)
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 10)
                }
                .refreshable { await loadLevels() }
            }
        }
        .liquidCanvasBackground()
        .navigationTitle(department.displayName)
        .toolbarTitleDisplayMode(.inline)
        .navigationDestination(for: CourseLevelQuery.self) { query in
            CourseLevelListView(query: query)
        }
        .task { await loadLevels() }
    }

    private func loadLevels() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: DepartmentLevelsResponse = try await APIService.shared.get(
                "/courses/department-levels/",
                queryItems: ["department": department.name]
            )
            levels = response.levels
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}

// MARK: - Level 3: Courses in Department + Level

struct CourseLevelListView: View {
    let query: CourseLevelQuery

    @Environment(LocalizationManager.self) private var l10n
    @State private var courses: [Course] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var currentPage = 1
    @State private var hasMore = true
    @State private var sortOption: CourseSortOption = .code

    var body: some View {
        Group {
            if isLoading && courses.isEmpty {
                ProgressView(l10n.t("courses.loadingCourses"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage, courses.isEmpty {
                ContentUnavailableView {
                    Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                } description: {
                    Text(errorMessage)
                } actions: {
                    Button(l10n.t("common.retry")) { Task { await loadCourses() } }
                        .liquidButtonStyle(prominent: true)
                }
            } else if courses.isEmpty {
                ContentUnavailableView(l10n.t("courses.noCourses"), systemImage: "book")
            } else {
                ScrollView {
                    LazyVStack(spacing: 12) {
                        ForEach(courses) { course in
                            NavigationLink(value: course) {
                                CourseRowCard(course: course)
                            }
                            .buttonStyle(.plain)
                        }
                        if hasMore {
                            ProgressView()
                                .padding()
                                .task { await loadMore() }
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 10)
                }
                .refreshable { await loadCourses() }
            }
        }
        .liquidCanvasBackground()
        .navigationTitle(query.level == "Other" ? l10n.t("courses.otherLevel") : "\(l10n.t("courses.level")) \(query.level)")
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .secondaryAction) {
                Menu {
                    Picker(l10n.t("courses.filter.sort"), selection: $sortOption) {
                        ForEach(CourseSortOption.allCases) { opt in
                            Text(opt.label(l10n)).tag(opt)
                        }
                    }
                } label: {
                    Label(l10n.t("courses.filter.sort"), systemImage: "arrow.up.arrow.down")
                }
            }
        }
        .onChange(of: sortOption) { _, _ in
            Task { await loadCourses() }
        }
        .task { await loadCourses() }
    }

    private func loadCourses() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: PaginatedResponse<Course> = try await APIService.shared.get(
                "/courses/",
                queryItems: [
                    "departments": query.department,
                    "level": query.level,
                    "ordering": sortOption.apiValue,
                    "page": "1",
                    "page_size": "20"
                ]
            )
            courses = response.results
            hasMore = response.next != nil
            currentPage = 1
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }

    private func loadMore() async {
        guard hasMore, !isLoading else { return }
        isLoading = true
        let nextPage = currentPage + 1
        do {
            let response: PaginatedResponse<Course> = try await APIService.shared.get(
                "/courses/",
                queryItems: [
                    "departments": query.department,
                    "level": query.level,
                    "ordering": sortOption.apiValue,
                    "page": "\(nextPage)",
                    "page_size": "20"
                ]
            )
            courses.append(contentsOf: response.results)
            hasMore = response.next != nil
            currentPage = nextPage
        } catch {}
        isLoading = false
    }
}

// MARK: - Course Row Card

struct CourseRowCard: View {
    let course: Course

    var body: some View {
        LiquidCard(cornerRadius: 18, padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline) {
                    Text(course.subjectCode)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(.tint)
                    Spacer()
                    if course.rating.reviewsCount > 0 {
                        HStack(spacing: 4) {
                            StarRatingView(rating10: course.rating.score, starSize: 10)
                            Text("(\(course.rating.reviewsCount))")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                }

                Text(course.title.localizedCapitalized)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(.primary)
                    .multilineTextAlignment(.leading)

                HStack(spacing: 10) {
                    if !course.teacherList.isEmpty {
                        Label(course.teacherList.map(\.name).joined(separator: ", "), systemImage: "person")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                    Spacer()
                    if let cat = course.courseCategory, !cat.isEmpty {
                        LiquidPill(text: cat, tint: .secondary)
                    }
                }
            }
        }
    }
}
