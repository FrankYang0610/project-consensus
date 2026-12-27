import SwiftUI

// MARK: - Level 1: Courses Browse & Filtered Search

struct CoursesView: View {
    @Environment(LocalizationManager.self) private var l10n

    @State private var departments: [DepartmentWithOfferedCoursesCount] = []
    @State private var isLoadingDepts = true
    @State private var errorMessage: String?

    @State private var searchText = ""
    @State private var filterCriteria = CourseFilterCriteria()
    @State private var showFilterSheet = false

    @State private var filteredCourses: [Course] = []
    @State private var isSearching = false
    @State private var searchPage = 1
    @State private var searchHasMore = false
    @State private var searchTask: Task<Void, Never>?

    private var isInFilteredMode: Bool {
        !searchText.trimmingCharacters(in: .whitespaces).isEmpty || filterCriteria.isActive
    }

    var body: some View {
        NavigationStack {
            Group {
                if isInFilteredMode {
                    filteredCoursesView
                } else if isLoadingDepts && departments.isEmpty {
                    ProgressView(l10n.t("courses.loadingDepts"))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let errorMessage, departments.isEmpty {
                    ContentUnavailableView {
                        Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(errorMessage)
                    } actions: {
                        Button(l10n.t("common.retry")) { Task { await loadDepartments() } }
                            .liquidButtonStyle(prominent: true)
                    }
                } else {
                    departmentListView
                }
            }
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("courses.title"))
            .searchable(text: $searchText, prompt: l10n.t("courses.searchPrompt"))
            .toolbar {
                ToolbarItem(placement: .secondaryAction) {
                    Button {
                        showFilterSheet = true
                    } label: {
                        Label(
                            l10n.t("courses.advancedSearch"),
                            systemImage: filterCriteria.isActive
                                ? "line.3.horizontal.decrease.circle.fill"
                                : "line.3.horizontal.decrease.circle"
                        )
                    }
                }
                ToolbarItem(placement: .primaryAction) {
                    AccountToolbarButton()
                }
            }
            .onChange(of: searchText) { _, newValue in
                searchTask?.cancel()
                if !isInFilteredMode {
                    filteredCourses = []
                    return
                }
                searchTask = Task {
                    try? await Task.sleep(for: .milliseconds(300))
                    guard !Task.isCancelled else { return }
                    await loadFilteredCourses(reset: true)
                }
            }
            .sheet(isPresented: $showFilterSheet) {
                CourseAdvancedFilterSheet(
                    criteria: $filterCriteria,
                    availableDepartments: departments.map(\.name)
                ) {
                    Task { await loadFilteredCourses(reset: true) }
                }
            }
            .navigationDestination(for: DepartmentWithOfferedCoursesCount.self) { dept in
                DepartmentLevelsView(department: dept)
            }
            .navigationDestination(for: Course.self) { course in
                CourseDetailView(course: course)
            }
            .task {
                if departments.isEmpty {
                    await loadDepartments()
                }
            }
        }
    }

    private var departmentListView: some View {
        ScrollView {
            LazyVStack(spacing: 10) {
                ForEach(departments) { dept in
                    NavigationLink(value: dept) {
                        LiquidCard(cornerRadius: 18, padding: 14) {
                            HStack(spacing: 12) {
                                Image(systemName: "building.columns.fill")
                                    .font(.subheadline)
                                    .foregroundStyle(.tint)
                                    .frame(width: 34, height: 34)
                                    .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 10, style: .continuous))

                                Text(dept.displayName)
                                    .font(.body.weight(.medium))
                                    .foregroundStyle(.primary)
                                    .multilineTextAlignment(.leading)

                                Spacer()

                                LiquidPill(text: "\(dept.count)", tint: .secondary)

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
        .refreshable { await loadDepartments() }
    }

    private var filteredCoursesView: some View {
        Group {
            if isSearching && filteredCourses.isEmpty {
                ProgressView(l10n.t("common.searching"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if filteredCourses.isEmpty {
                ContentUnavailableView(
                    l10n.t("courses.noCourses"),
                    systemImage: "magnifyingglass"
                )
            } else {
                ScrollView {
                    LazyVStack(spacing: 12) {
                        ForEach(filteredCourses) { course in
                            NavigationLink(value: course) {
                                CourseRowCard(course: course)
                            }
                            .buttonStyle(.plain)
                        }
                        if searchHasMore {
                            ProgressView()
                                .padding()
                                .task { await loadFilteredCourses(reset: false) }
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 8)
                }
                .refreshable { await loadFilteredCourses(reset: true) }
            }
        }
        .safeAreaBar(edge: .top) {
            if filterCriteria.isActive {
                ScrollView(.horizontal, showsIndicators: false) {
                    LiquidGlassCluster(spacing: 8) {
                        HStack(spacing: 8) {
                            Button {
                                showFilterSheet = true
                            } label: {
                                Label("\(l10n.t("courses.advancedSearch")) (\(filterCriteria.activeFilterCount))", systemImage: "slider.horizontal.3")
                                    .font(.caption.weight(.semibold))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 6)
                                    .liquidGlassCapsule(tint: .accentColor.opacity(0.25), interactive: true)
                            }
                            .buttonStyle(.plain)

                            Button {
                                filterCriteria = CourseFilterCriteria()
                                if !searchText.isEmpty {
                                    Task { await loadFilteredCourses(reset: true) }
                                } else {
                                    filteredCourses = []
                                }
                            } label: {
                                Label(l10n.t("common.reset"), systemImage: "xmark.circle.fill")
                                    .font(.caption.weight(.medium))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 6)
                                    .liquidGlassCapsule(interactive: true)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 8)
                }
            }
        }
    }

    private func loadDepartments() async {
        isLoadingDepts = true
        errorMessage = nil
        do {
            let response: DepartmentsResponse = try await APIService.shared.get("/courses/departments-with-counts/")
            departments = response.departments
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoadingDepts = false
    }

    private func loadFilteredCourses(reset: Bool) async {
        if reset {
            searchPage = 1
            isSearching = true
        } else {
            guard searchHasMore, !isSearching else { return }
            isSearching = true
        }
        let targetPage = reset ? 1 : (searchPage + 1)
        do {
            let items = filterCriteria.buildQueryItems(searchText: searchText, page: targetPage, pageSize: 20)
            let response: PaginatedResponse<Course> = try await APIService.shared.get("/courses/", items: items)
            if !Task.isCancelled {
                if reset {
                    filteredCourses = response.results
                } else {
                    filteredCourses.append(contentsOf: response.results)
                }
                searchHasMore = response.next != nil
                searchPage = targetPage
            }
        } catch {
            if !Task.isCancelled && reset {
                filteredCourses = []
            }
        }
        if !Task.isCancelled {
            isSearching = false
        }
    }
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

struct CourseLevelQuery: Hashable {
    let department: String
    let level: String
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
