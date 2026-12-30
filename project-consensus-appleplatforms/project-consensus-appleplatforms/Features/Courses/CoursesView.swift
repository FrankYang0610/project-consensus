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
            .onChange(of: searchText) { _, _ in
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
