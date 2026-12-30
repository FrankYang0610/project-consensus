import Foundation

struct FilteredPageResult<T> {
    let items: [T]
    let lastPageLoaded: Int
    let hasMore: Bool
}

/// Fetches paginated results starting at `startPage`, automatically skipping consecutive pages
/// that become empty after `include` filtering (for example, pages of deleted comment placeholders).
func fetchVisiblePages<T: Decodable>(
    path: String,
    baseQuery: [String: String],
    startPage: Int,
    pageSize: Int = 20,
    maxAutoAdvancePages: Int = 5,
    include: (T) -> Bool
) async throws -> FilteredPageResult<T> {
    var page = startPage
    var collected: [T] = []
    var nextAvailable = false

    for _ in 0..<maxAutoAdvancePages {
        var query = baseQuery
        query["page"] = "\(page)"
        query["page_size"] = "\(pageSize)"

        let response: PaginatedResponse<T> = try await APIService.shared.get(path, queryItems: query)
        collected.append(contentsOf: response.results.filter(include))
        nextAvailable = response.next != nil
        if !collected.isEmpty || !nextAvailable {
            break
        }
        page += 1
    }

    return FilteredPageResult(items: collected, lastPageLoaded: page, hasMore: nextAvailable)
}
