import Foundation

// MARK: - Translation DTOs

struct TranslateRequest: Encodable {
    let target_language: String
}

struct TranslatedPostResponse: Decodable {
    let title: String
    let content: String
}

struct TranslatedContentResponse: Decodable {
    let content: String
}

// MARK: - Global Search Models

struct SearchResultMetadata: Decodable, Hashable {
    let subjectCode: String?
    let department: String?
    let rating: Double?
    let teacherNames: String?
    let parentId: String?
    let parentTitle: String?
    let author: String?
    let likesCount: Int?
    let title: String?
    let reviewsCount: Int?
    let nickname: String?
    let avatarUrl: String?
    let forumPostsCount: Int?
    let courseReviewsCount: Int?
    let createdAt: String?
}

struct SearchResultItem: Decodable, Identifiable, Hashable {
    let type: String
    let id: String
    let title: String
    let snippet: String
    let url: String
    let metadata: SearchResultMetadata?
}

struct SearchResponse: Decodable {
    let results: [SearchResultItem]
    let total: Int
    let page: Int
    let pageSize: Int
}

// MARK: - Site Statistics DTOs

struct ForumStatsResponse: Decodable { let forumPosts: Int }
struct CourseStatsResponse: Decodable { let courses: Int }
struct ReviewStatsResponse: Decodable { let courseReviews: Int }
struct TeacherStatsResponse: Decodable { let teachers: Int }
