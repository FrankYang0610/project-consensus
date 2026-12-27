import SwiftUI

enum GlobalSearchScope: String, CaseIterable, Identifiable {
    case all
    case course
    case teacher
    case forumPost = "forum_post"
    case forumComment = "forum_comment"
    case courseReview = "course_review"
    case user

    var id: String { rawValue }

    /// Excludes `wiki` by default when `all` is selected since Wiki is intentionally omitted.
    var apiTypesParam: String {
        switch self {
        case .all:
            return "course,teacher,forum_post,forum_comment,course_review,user"
        default:
            return rawValue
        }
    }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .all: return l10n.t("search.type.all")
        case .course: return l10n.t("search.type.course")
        case .teacher: return l10n.t("search.type.teacher")
        case .forumPost: return l10n.t("search.type.forum_post")
        case .forumComment: return l10n.t("search.type.forum_comment")
        case .courseReview: return l10n.t("search.type.course_review")
        case .user: return l10n.t("search.type.user")
        }
    }

    static func iconName(for type: String) -> String {
        switch type {
        case "course": return "book.closed.fill"
        case "teacher": return "person.fill"
        case "forum_post": return "doc.richtext.fill"
        case "forum_comment": return "bubble.left.fill"
        case "course_review": return "star.bubble.fill"
        case "user": return "person.crop.circle.fill"
        default: return "magnifyingglass"
        }
    }

    static func badgeColor(for type: String) -> Color {
        switch type {
        case "course": return .blue
        case "teacher": return .purple
        case "forum_post": return .teal
        case "forum_comment": return .cyan
        case "course_review": return .orange
        case "user": return .green
        default: return .secondary
        }
    }
}

struct GlobalSearchView: View {
    @Environment(LocalizationManager.self) private var l10n

    @State private var query = ""
    @State private var scope: GlobalSearchScope = .all
    @State private var results: [SearchResultItem] = []
    @State private var total = 0
    @State private var page = 1
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var searchTask: Task<Void, Never>?

    private var hasMore: Bool {
        results.count < total
    }

    var body: some View {
        NavigationStack {
            Group {
                if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    ContentUnavailableView {
                        Label(l10n.t("search.emptyTitle"), systemImage: "magnifyingglass")
                    } description: {
                        Text(l10n.t("search.emptyDesc"))
                    }
                } else if isLoading && results.isEmpty {
                    ProgressView(l10n.t("common.searching"))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let errorMessage, results.isEmpty {
                    ContentUnavailableView {
                        Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(errorMessage)
                    } actions: {
                        Button(l10n.t("common.retry")) { Task { await performSearch(reset: true) } }
                            .liquidButtonStyle(prominent: true)
                    }
                } else if results.isEmpty {
                    ContentUnavailableView.search(text: query)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 12) {
                            ForEach(results) { item in
                                NavigationLink {
                                    destinationView(for: item)
                                } label: {
                                    SearchResultRowCard(item: item)
                                }
                                .buttonStyle(.plain)
                            }

                            if hasMore {
                                Button {
                                    Task { await performSearch(reset: false) }
                                } label: {
                                    if isLoading {
                                        ProgressView()
                                    } else {
                                        Text(l10n.t("common.loadMore"))
                                            .font(.subheadline.weight(.medium))
                                    }
                                }
                                .frame(maxWidth: .infinity)
                                .liquidButtonStyle()
                                .disabled(isLoading)
                            }
                        }
                        .padding(.horizontal)
                        .padding(.vertical, 10)
                    }
                }
            }
            .safeAreaBar(edge: .top) {
                scopeFilterBar
            }
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("search.title"))
            .searchable(text: $query, prompt: l10n.t("search.prompt"))
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    AccountToolbarButton()
                }
            }
            .onChange(of: query) { _, newValue in
                scheduleSearch(text: newValue)
            }
            .onChange(of: scope) { _, _ in
                scheduleSearch(text: query)
            }
        }
    }

    private var scopeFilterBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            LiquidGlassCluster(spacing: 8) {
                HStack(spacing: 8) {
                    ForEach(GlobalSearchScope.allCases) { option in
                        LiquidInteractiveFilterChip(
                            title: option.label(l10n),
                            isSelected: scope == option
                        ) {
                            scope = option
                        }
                    }
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 10)
        }
    }

    @ViewBuilder
    private func destinationView(for item: SearchResultItem) -> some View {
        switch item.type {
        case "course":
            CourseByIDDestinationView(courseId: item.id)
        case "course_review":
            CourseByIDDestinationView(
                courseId: item.metadata?.parentId ?? extractCourseId(from: item.url),
                initialReviewId: item.id
            )
        case "teacher":
            TeacherDetailsView(teacherId: item.id)
        case "forum_post":
            ForumPostByIDDestinationView(postId: item.id)
        case "forum_comment":
            ForumPostByIDDestinationView(postId: item.metadata?.parentId ?? extractPostId(from: item.url))
        case "user":
            PublicUserProfileView(userId: item.id)
        default:
            ContentUnavailableView(l10n.t("error.notFound"), systemImage: "questionmark.circle")
        }
    }

    private func extractCourseId(from url: String) -> String {
        let cleaned = url.components(separatedBy: "#").first ?? url
        return cleaned.components(separatedBy: "/").filter { !$0.isEmpty }.last ?? ""
    }

    private func extractPostId(from url: String) -> String {
        let cleaned = url.components(separatedBy: "#").first ?? url
        return cleaned.components(separatedBy: "/").filter { !$0.isEmpty }.last ?? ""
    }

    private func scheduleSearch(text: String) {
        searchTask?.cancel()
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            results = []
            total = 0
            errorMessage = nil
            return
        }
        searchTask = Task {
            try? await Task.sleep(for: .milliseconds(320))
            guard !Task.isCancelled else { return }
            await performSearch(reset: true)
        }
    }

    private func performSearch(reset: Bool) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !reset && (!hasMore || isLoading) { return }

        isLoading = true
        if reset { errorMessage = nil }
        let targetPage = reset ? 1 : (page + 1)

        do {
            let response: SearchResponse = try await APIService.shared.get(
                "/search/",
                queryItems: [
                    "q": trimmed,
                    "types": scope.apiTypesParam,
                    "page": "\(targetPage)",
                    "page_size": "20"
                ]
            )
            if !Task.isCancelled {
                let filtered = response.results.filter { $0.type != "wiki" }
                if reset {
                    results = filtered
                } else {
                    results.append(contentsOf: filtered)
                }
                total = response.total
                page = targetPage
            }
        } catch {
            if !Task.isCancelled && reset {
                errorMessage = error.localizedDescription
                results = []
            }
        }
        if !Task.isCancelled {
            isLoading = false
        }
    }
}

// MARK: - Search Result Card

private struct SearchResultRowCard: View {
    let item: SearchResultItem
    @Environment(LocalizationManager.self) private var l10n

    var body: some View {
        let color = GlobalSearchScope.badgeColor(for: item.type)
        let typeLabel = l10n.t("search.type.\(item.type)")

        LiquidCard(cornerRadius: 18, padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    LiquidPill(
                        text: typeLabel,
                        systemImage: GlobalSearchScope.iconName(for: item.type),
                        tint: color
                    )

                    if let code = item.metadata?.subjectCode, !code.isEmpty {
                        Text(code)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(.tint)
                    }

                    Spacer()

                    if let rating = item.metadata?.rating, rating > 0 {
                        StarRatingView(rating10: rating, starSize: 9)
                    }

                    Image(systemName: "chevron.right")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.tertiary)
                }

                Text(item.title)
                    .font(.headline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)

                let cleanSnippet = htmlToPlainText(item.snippet)
                if !cleanSnippet.isEmpty {
                    Text(cleanSnippet)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .lineLimit(3)
                        .multilineTextAlignment(.leading)
                }

                if let metaLine = metadataSubtitle, !metaLine.isEmpty {
                    Text(metaLine)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
        }
    }

    private var metadataSubtitle: String? {
        var parts: [String] = []
        if let dept = item.metadata?.department, !dept.isEmpty {
            parts.append(formattedDepartmentName(dept))
        }
        if let teachers = item.metadata?.teacherNames, !teachers.isEmpty {
            parts.append(teachers)
        }
        if let author = item.metadata?.author, !author.isEmpty {
            parts.append(author)
        }
        if let parent = item.metadata?.parentTitle, !parent.isEmpty {
            parts.append(parent)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}
