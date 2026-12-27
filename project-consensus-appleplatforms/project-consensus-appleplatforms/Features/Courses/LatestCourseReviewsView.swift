import SwiftUI

struct LatestCourseReviewsView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var reviews: [CourseReview] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var currentPage = 1
    @State private var hasMore = true

    var body: some View {
        NavigationStack {
            Group {
                if isLoading && reviews.isEmpty {
                    ProgressView(l10n.t("reviews.loading"))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let errorMessage, reviews.isEmpty {
                    ContentUnavailableView {
                        Label(l10n.t("common.failedToLoad"), systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(errorMessage)
                    } actions: {
                        Button(l10n.t("common.retry")) { Task { await loadReviews() } }
                            .liquidButtonStyle(prominent: true)
                    }
                } else {
                    ScrollView {
                        LazyVStack(spacing: 14) {
                            ForEach(reviews) { review in
                                NavigationLink {
                                    CourseReviewDestinationView(review: review)
                                } label: {
                                    CourseReviewPreviewCard(review: review) {
                                        await toggleLike(review)
                                    }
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
                    .refreshable {
                        await loadReviews()
                    }
                }
            }
            .liquidCanvasBackground()
            .navigationTitle(l10n.t("reviews.latestTitle"))
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    AccountToolbarButton()
                }
            }
            .task {
                if reviews.isEmpty {
                    await loadReviews()
                }
            }
        }
    }

    private func loadReviews() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: PaginatedResponse<CourseReview> = try await APIService.shared.get(
                "/reviews/",
                queryItems: [
                    "ordering": "-updated_at",
                    "page": "1",
                    "page_size": "20"
                ]
            )
            reviews = response.results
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
            let response: PaginatedResponse<CourseReview> = try await APIService.shared.get(
                "/reviews/",
                queryItems: [
                    "ordering": "-updated_at",
                    "page": "\(nextPage)",
                    "page_size": "20"
                ]
            )
            reviews.append(contentsOf: response.results)
            hasMore = response.next != nil
            currentPage = nextPage
        } catch {}
        isLoading = false
    }

    private func toggleLike(_ review: CourseReview) async {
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

struct CourseReviewDestinationView: View {
    let review: CourseReview

    @Environment(LocalizationManager.self) private var l10n
    @State private var course: Course?
    @State private var isLoading = true
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if let course {
                CourseDetailView(course: course, initialReviewId: review.id)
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
        .task(id: review.id) { await loadCourse() }
    }

    private func loadCourse() async {
        if course != nil { return }
        isLoading = true
        errorMessage = nil
        do {
            course = try await APIService.shared.get("/courses/\(review.courseId)/")
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
