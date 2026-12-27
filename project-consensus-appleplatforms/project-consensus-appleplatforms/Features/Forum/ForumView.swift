import SwiftUI

struct ForumView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var posts: [ForumPost] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var currentPage = 1
    @State private var hasMore = true
    @State private var ordering = ForumOrdering.defaultOrder

    @State private var searchText = ""
    @State private var selectedTags: [String] = []
    @State private var tagInput = ""
    @State private var showTagFilterSheet = false
    @State private var showPostComposer = false
    @State private var searchTask: Task<Void, Never>?
    @Namespace private var composeNamespace

    var body: some View {
        NavigationStack {
            ZStack(alignment: .bottomTrailing) {
                Group {
                    if isLoading && posts.isEmpty {
                        ProgressView(l10n.t("forum.loading"))
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else if let errorMessage, posts.isEmpty {
                        ContentUnavailableView {
                            Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                        } description: {
                            Text(errorMessage)
                        } actions: {
                            Button(l10n.t("common.retry")) { Task { await loadPosts() } }
                                .liquidButtonStyle(prominent: true)
                        }
                    } else if posts.isEmpty {
                        ContentUnavailableView(l10n.t("forum.empty"), systemImage: "bubble.left.and.bubble.right")
                    } else {
                        postListView
                    }
                }
                .safeAreaBar(edge: .top) {
                    if !selectedTags.isEmpty {
                        activeTagsBar
                    }
                }

                // Floating Liquid Glass New Post Orb with Zoom Morph Transition
                Button {
                    auth.requireAuth {
                        showPostComposer = true
                    }
                } label: {
                    Image(systemName: "square.and.pencil")
                        .font(.title3.weight(.semibold))
                        .foregroundStyle(.white)
                        .frame(width: 56, height: 56)
                        .liquidGlassCircle(tint: .accentColor, interactive: true)
                        .shadow(color: .accentColor.opacity(0.28), radius: 12, y: 6)
                }
                .buttonStyle(.plain)
                #if os(iOS)
                .matchedTransitionSource(id: "newForumPost", in: composeNamespace)
                #endif
                .padding(.trailing, 20)
                .padding(.bottom, 20)
                .accessibilityLabel(l10n.t("forum.newPost"))
            }
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("forum.title"))
            .searchable(text: $searchText, prompt: l10n.t("forum.searchPrompt"))
            .toolbar {
                ToolbarItemGroup(placement: .secondaryAction) {
                    Button {
                        showTagFilterSheet = true
                    } label: {
                        Label(
                            l10n.t("forum.filterByTags"),
                            systemImage: selectedTags.isEmpty ? "tag" : "tag.fill"
                        )
                    }

                    Menu {
                        Picker("", selection: $ordering) {
                            ForEach(ForumOrdering.allCases) { option in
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
            .onChange(of: searchText) { _, _ in
                searchTask?.cancel()
                searchTask = Task {
                    try? await Task.sleep(for: .milliseconds(300))
                    guard !Task.isCancelled else { return }
                    await loadPosts()
                }
            }
            .onChange(of: ordering) { _, _ in
                Task { await loadPosts() }
            }
            .onChange(of: selectedTags) { _, _ in
                Task { await loadPosts() }
            }
            .sheet(isPresented: $showTagFilterSheet) {
                tagFilterSheet
            }
            .sheet(isPresented: $showPostComposer) {
                ForumPostComposerView { created in
                    posts.insert(created, at: 0)
                }
                #if os(iOS)
                .navigationTransition(.zoom(sourceID: "newForumPost", in: composeNamespace))
                #endif
            }
            .navigationDestination(for: ForumPost.self) { post in
                ForumPostView(
                    post: post,
                    onPostUpdated: { updated in
                        if let idx = posts.firstIndex(where: { $0.id == updated.id }) {
                            posts[idx] = updated
                        }
                    },
                    onPostDeleted: { deletedId in
                        posts.removeAll { $0.id == deletedId }
                    }
                )
            }
            .task {
                if posts.isEmpty {
                    await loadPosts()
                }
            }
        }
    }

    // MARK: - Active Tags Filter Strip

    private var activeTagsBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(selectedTags, id: \.self) { tag in
                    HStack(spacing: 4) {
                        Text("#\(tag)")
                            .font(.caption.weight(.semibold))
                        Button {
                            selectedTags.removeAll { $0 == tag }
                        } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.caption2)
                        }
                        .buttonStyle(.plain)
                    }
                    .foregroundStyle(.white)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .liquidGlassCapsule(tint: .accentColor, interactive: true)
                }

                Button {
                    selectedTags.removeAll()
                } label: {
                    Text(l10n.t("common.reset"))
                        .font(.caption.weight(.medium))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .liquidGlassCapsule(interactive: true)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        }
    }

    // MARK: - Tag Filter Sheet

    private var tagFilterSheet: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                LiquidCard {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(l10n.t("forum.filterByTags"))
                            .font(.subheadline.weight(.semibold))
                        HStack(spacing: 8) {
                            TextField(l10n.t("forum.addTagPlaceholder"), text: $tagInput)
                                .textFieldStyle(.roundedBorder)
                                .onSubmit { appendFilterTag() }
                            Button {
                                appendFilterTag()
                            } label: {
                                Image(systemName: "plus.circle.fill")
                                    .font(.title2)
                            }
                            .disabled(tagInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }

                        if !selectedTags.isEmpty {
                            FlowLayout(spacing: 8) {
                                ForEach(selectedTags, id: \.self) { tag in
                                    HStack(spacing: 4) {
                                        Text("#\(tag)").font(.caption.weight(.semibold))
                                        Button {
                                            selectedTags.removeAll { $0 == tag }
                                        } label: {
                                            Image(systemName: "xmark.circle.fill").font(.caption2)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .liquidGlassCapsule(tint: .accentColor.opacity(0.25), interactive: true)
                                }
                            }
                        }
                    }
                }
                Spacer()
            }
            .padding()
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("forum.filterByTags"))
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(l10n.t("common.reset")) {
                        selectedTags.removeAll()
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(l10n.t("common.done")) {
                        showTagFilterSheet = false
                    }
                    .fontWeight(.semibold)
                }
            }
        }
        .presentationDetents([.medium])
    }

    private func appendFilterTag() {
        let cleaned = tagInput
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "#", with: "")
        guard !cleaned.isEmpty, !selectedTags.contains(cleaned) else {
            tagInput = ""
            return
        }
        selectedTags.append(cleaned)
        tagInput = ""
    }

    // MARK: - Post List

    private var postListView: some View {
        ScrollView {
            LazyVStack(spacing: 14) {
                ForEach(posts) { post in
                    NavigationLink(value: post) {
                        ForumPostPreviewCard(
                            post: post,
                            onTagTapped: { tag in
                                if !selectedTags.contains(tag) {
                                    selectedTags.append(tag)
                                }
                            },
                            onToggleLike: {
                                await toggleLike(post)
                            }
                        )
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
            .padding(.top, 8)
            .padding(.bottom, 84)
        }
        .refreshable { await loadPosts() }
    }

    // MARK: - Networking

    private func buildQueryItems(page: Int) -> [URLQueryItem] {
        var items: [URLQueryItem] = [
            URLQueryItem(name: "page", value: "\(page)"),
            URLQueryItem(name: "page_size", value: "12")
        ]
        if let ord = ordering.apiValue {
            items.append(URLQueryItem(name: "ordering", value: ord))
        }
        let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            items.append(URLQueryItem(name: "search", value: trimmed))
        }
        for tag in selectedTags {
            items.append(URLQueryItem(name: "tags", value: tag))
        }
        return items
    }

    private func loadPosts() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: PaginatedResponse<ForumPost> = try await APIService.shared.get(
                "/forum/posts/",
                items: buildQueryItems(page: 1)
            )
            posts = response.results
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
            let response: PaginatedResponse<ForumPost> = try await APIService.shared.get(
                "/forum/posts/",
                items: buildQueryItems(page: nextPage)
            )
            posts.append(contentsOf: response.results)
            hasMore = response.next != nil
            currentPage = nextPage
        } catch {}
        isLoading = false
    }

    private func toggleLike(_ post: ForumPost) async {
        guard auth.isAuthenticated else {
            auth.requireAuth {}
            return
        }
        do {
            let updated: ForumPost = try await APIService.shared.post("/forum/posts/\(post.id)/toggle_like/")
            if let idx = posts.firstIndex(where: { $0.id == updated.id }) {
                posts[idx] = updated
            }
        } catch {
            auth.showToast(error.localizedDescription)
        }
    }
}

// MARK: - Sort Options

enum ForumOrdering: String, CaseIterable, Identifiable {
    case defaultOrder
    case newest
    case updated
    case likes
    case comments

    var id: String { rawValue }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .defaultOrder: return l10n.t("forum.sort.default")
        case .newest: return l10n.t("forum.sort.newest")
        case .updated: return l10n.t("forum.sort.updated")
        case .likes: return l10n.t("forum.sort.likes")
        case .comments: return l10n.t("forum.sort.comments")
        }
    }

    var apiValue: String? {
        switch self {
        case .defaultOrder: return nil
        case .newest: return "-created_at"
        case .updated: return "-updated_at"
        case .likes: return "-likes_count"
        case .comments: return "-comments_count"
        }
    }
}
