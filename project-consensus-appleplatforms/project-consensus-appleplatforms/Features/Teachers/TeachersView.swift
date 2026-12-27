import SwiftUI

struct TeachersView: View {
    @Environment(LocalizationManager.self) private var l10n

    @State private var teachers: [Teacher] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var currentPage = 1
    @State private var hasMore = true
    @State private var ordering = TeacherOrdering.name

    @State private var searchText = ""
    @State private var searchResults: [Teacher] = []
    @State private var isSearching = false
    @State private var searchPage = 1
    @State private var searchHasMore = false
    @State private var searchTask: Task<Void, Never>?

    private var isInSearchMode: Bool { !searchText.trimmingCharacters(in: .whitespaces).isEmpty }

    var body: some View {
        NavigationStack {
            Group {
                if isInSearchMode {
                    searchResultsView
                } else if isLoading && teachers.isEmpty {
                    ProgressView(l10n.t("teachers.loading"))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let errorMessage, teachers.isEmpty {
                    ContentUnavailableView {
                        Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(errorMessage)
                    } actions: {
                        Button(l10n.t("common.retry")) { Task { await loadTeachers() } }
                            .liquidButtonStyle(prominent: true)
                    }
                } else {
                    teacherListView
                }
            }
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("teachers.title"))
            .searchable(text: $searchText, prompt: l10n.t("teachers.searchPrompt"))
            .onChange(of: searchText) { _, newValue in
                searchTask?.cancel()
                let trimmed = newValue.trimmingCharacters(in: .whitespacesAndNewlines)
                if trimmed.isEmpty {
                    searchResults = []
                    return
                }
                searchTask = Task {
                    try? await Task.sleep(for: .milliseconds(300))
                    guard !Task.isCancelled else { return }
                    await performSplinkSearch(query: trimmed, reset: true)
                }
            }
            .toolbar {
                ToolbarItem(placement: .secondaryAction) {
                    Menu {
                        Picker("", selection: $ordering) {
                            ForEach(TeacherOrdering.allCases) { option in
                                Text(option.label(l10n)).tag(option)
                            }
                        }
                    } label: {
                        Label(l10n.t("courses.filter.sort"), systemImage: "arrow.up.arrow.down")
                    }
                }
                ToolbarItem(placement: .primaryAction) {
                    AccountToolbarButton()
                }
            }
            .onChange(of: ordering) { _, _ in
                Task { await loadTeachers() }
            }
            .task {
                if teachers.isEmpty {
                    await loadTeachers()
                }
            }
        }
    }

    private var teacherListView: some View {
        ScrollView {
            LazyVStack(spacing: 10) {
                ForEach(teachers) { teacher in
                    NavigationLink {
                        TeacherDetailsView(teacherId: teacher.id)
                    } label: {
                        TeacherRowCard(teacher: teacher)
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
        .refreshable { await loadTeachers() }
    }

    private var searchResultsView: some View {
        Group {
            if isSearching && searchResults.isEmpty {
                ProgressView(l10n.t("common.searching"))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if searchResults.isEmpty {
                ContentUnavailableView.search(text: searchText)
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(searchResults) { teacher in
                            NavigationLink {
                                TeacherDetailsView(teacherId: teacher.id)
                            } label: {
                                TeacherRowCard(teacher: teacher)
                            }
                            .buttonStyle(.plain)
                        }
                        if searchHasMore {
                            ProgressView()
                                .padding()
                                .task {
                                    await performSplinkSearch(
                                        query: searchText.trimmingCharacters(in: .whitespacesAndNewlines),
                                        reset: false
                                    )
                                }
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 10)
                }
            }
        }
    }

    private func loadTeachers() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: PaginatedResponse<Teacher> = try await APIService.shared.get(
                "/teachers/",
                queryItems: [
                    "page": "1",
                    "page_size": "30",
                    "ordering": ordering.apiValue
                ]
            )
            teachers = response.results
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
            let response: PaginatedResponse<Teacher> = try await APIService.shared.get(
                "/teachers/",
                queryItems: [
                    "page": "\(nextPage)",
                    "page_size": "30",
                    "ordering": ordering.apiValue
                ]
            )
            teachers.append(contentsOf: response.results)
            hasMore = response.next != nil
            currentPage = nextPage
        } catch {}
        isLoading = false
    }

    /// Uses backend `/api/teachers/search-splink/` for intelligent fuzzy name matching.
    private func performSplinkSearch(query: String, reset: Bool) async {
        if reset {
            searchPage = 1
            isSearching = true
        } else {
            guard searchHasMore, !isSearching else { return }
            isSearching = true
        }
        let targetPage = reset ? 1 : (searchPage + 1)
        do {
            let response: PaginatedResponse<Teacher> = try await APIService.shared.get(
                "/teachers/search-splink/",
                queryItems: [
                    "q": query,
                    "page": "\(targetPage)",
                    "page_size": "25"
                ]
            )
            if !Task.isCancelled {
                if reset {
                    searchResults = response.results
                } else {
                    searchResults.append(contentsOf: response.results)
                }
                searchHasMore = response.next != nil
                searchPage = targetPage
            }
        } catch {
            if !Task.isCancelled && reset {
                searchResults = []
            }
        }
        if !Task.isCancelled {
            isSearching = false
        }
    }
}

// MARK: - Teacher Row Card

struct TeacherRowCard: View {
    let teacher: Teacher
    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        LiquidCard(cornerRadius: 18, padding: 14) {
            HStack(spacing: 12) {
                LiquidAvatarView(
                    urlString: teacher.hasRealAvatar ? teacher.avatarUrl : nil,
                    name: teacher.name,
                    isAnonymous: false,
                    size: 46
                )

                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(teacher.name)
                            .font(.body.weight(.semibold))
                            .foregroundStyle(.primary)
                            .lineLimit(1)
                        if teacher.rosterOnly == true {
                            LiquidPill(text: l10n.t("teachers.rosterOnly"), tint: .secondary)
                        }
                    }

                    if let dept = teacher.department, !dept.isEmpty {
                        Text(formattedDepartmentName(dept))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }

                Spacer()

                if let overall = teacher.rating.overall, teacher.rating.reviewsCount > 0 {
                    VStack(alignment: .trailing, spacing: 2) {
                        StarRatingView(rating10: overall, starSize: 10)
                        Text("\(teacher.rating.reviewsCount) \(l10n.t("teachers.reviews"))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }

                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.tertiary)
            }
        }
    }
}

// MARK: - Sort Options

enum TeacherOrdering: String, CaseIterable, Identifiable {
    case name
    case department
    case highestRating
    case mostReviews
    case recentlyUpdated

    var id: String { rawValue }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .name: return l10n.t("teachers.sort.name")
        case .department: return l10n.t("teachers.sort.department")
        case .highestRating: return l10n.t("teachers.sort.highestRating")
        case .mostReviews: return l10n.t("teachers.sort.mostReviews")
        case .recentlyUpdated: return l10n.t("teachers.sort.recentlyUpdated")
        }
    }

    var apiValue: String {
        switch self {
        case .name: return "name"
        case .department: return "department"
        case .highestRating: return "-rating_overall"
        case .mostReviews: return "-rating_reviews_count"
        case .recentlyUpdated: return "-updated_at"
        }
    }
}
