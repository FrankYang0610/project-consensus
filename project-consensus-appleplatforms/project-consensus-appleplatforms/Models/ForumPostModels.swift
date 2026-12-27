import Foundation

// MARK: - Forum Models

struct ForumPostAuthor: Decodable, Hashable {
    let id: String?
    let name: String
    let avatar: String?
}

struct ForumPost: Decodable, Identifiable, Hashable {
    let id: String
    let title: String
    let content: String
    let author: ForumPostAuthor
    let createdAt: String
    let updatedAt: String?
    let tags: [String]
    let likesCount: Int
    let commentsCount: Int
    let isLiked: Bool?
    let isAnonymous: Bool?
    let isEdited: Bool?

    var safeIsLiked: Bool { isLiked ?? false }
    var safeIsAnonymous: Bool { isAnonymous ?? false }
    var safeIsEdited: Bool { isEdited ?? false }
    var safeUpdatedAt: String { updatedAt ?? createdAt }
}

struct ForumPostComment: Decodable, Identifiable, Hashable {
    let id: String
    let postId: String
    let author: ForumPostAuthor?
    let content: String
    let createdAt: String
    let likesCount: Int
    let isLiked: Bool?
    let isDeleted: Bool?
    let replyTo: String?
    let repliesCount: Int?
    let isAnonymous: Bool?

    var safeIsLiked: Bool { isLiked ?? false }
    var safeIsDeleted: Bool { isDeleted ?? false }
    var safeIsAnonymous: Bool { isAnonymous ?? false }
    var safeRepliesCount: Int { repliesCount ?? 0 }
}

// MARK: - Forum Request DTOs

struct CreateForumPostRequest: Encodable {
    let title: String
    let content: String
    let tags: [String]
    let isAnonymous: Bool
}

struct UpdateForumPostRequest: Encodable {
    let title: String
    let content: String
    let tags: [String]
    let isAnonymous: Bool
}

struct CreateForumCommentRequest: Encodable {
    let postId: String
    let content: String
    let replyTo: String?
    let isAnonymous: Bool
}
