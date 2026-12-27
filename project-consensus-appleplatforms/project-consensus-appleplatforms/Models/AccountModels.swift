import Foundation

// MARK: - User Models

struct UserStats: Decodable, Hashable {
    let forumPostsCount: Int
    let forumPostCommentsCount: Int
    let courseReviewsCount: Int
    let joinedDays: Int
}

struct User: Decodable, Identifiable, Hashable {
    let id: String
    let username: String
    let email: String?
    let nickname: String
    let avatar: String?
    let pronouns: String?
    let showForumPostsPublicly: Bool
    let showForumPostCommentsPublicly: Bool
    let showCourseReviewsPublicly: Bool
    let isAccountActive: Bool
    let lastProfileUpdatedAt: String?
    let daysUntilNextUpdate: Int?
    let stats: UserStats
}

struct PublicUser: Decodable, Identifiable, Hashable {
    let id: String
    let nickname: String
    let avatar: String?
    let pronouns: String?
    let showForumPostsPublicly: Bool?
    let showForumPostCommentsPublicly: Bool?
    let showCourseReviewsPublicly: Bool?
    let stats: UserStats
}

// MARK: - Account Request & Response DTOs (snake_case for Django accounts app)

struct LoginRequest: Encodable {
    let username_or_email: String
    let password: String
}

struct SendVerificationCodeRequest: Encodable {
    let email: String
}

struct SendVerificationCodeResponse: Decodable {
    let success: Bool
    let email: String
    let message: String?
    let resendAfterSeconds: Int
}

struct RegisterRequest: Encodable {
    let username: String
    let nickname: String
    let email: String
    let verification_code: String
    let password: String
}

struct AuthUserResponse: Decodable {
    let success: Bool
    let user: User
}

struct SimpleSuccessResponse: Decodable {
    let success: Bool
    let message: String?
}

struct UpdateProfileRequest: Encodable {
    var nickname: String?
    var avatar_url: String?
    var pronouns: String?
    var show_forum_posts_publicly: Bool?
    var show_forum_post_comments_publicly: Bool?
    var show_course_reviews_publicly: Bool?
}

struct ChangePasswordRequest: Encodable {
    let current_password: String
    let new_password: String
    let new_password_confirm: String
}

struct PasswordResetRequestBody: Encodable {
    let email: String
}

struct PasswordResetConfirmBody: Encodable {
    let uid: String
    let token: String
    let session_id: String
    let new_password: String
    let new_password_confirm: String
}
