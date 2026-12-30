import Foundation

// MARK: - Course Review Models

struct CourseReviewAuthor: Decodable, Hashable {
    let id: String?
    let name: String
    let avatarUrl: String?
}

struct CourseReviewAttributes: Codable, Hashable {
    let difficulty: String?
    let workload: String?
    let grading: String?
    let gain: String?

    var hasAny: Bool {
        difficulty != nil || workload != nil || grading != nil || gain != nil
    }
}

struct CourseReviewTerm: Codable, Hashable {
    let year: Int
    let semester: String

    var displayText: String {
        let sem = LocalizationManager.shared.localizedSemester(semester)
        return "\(year) \(sem)"
    }

    var sortKey: (Int, Int) {
        let order: Int
        switch semester.lowercased() {
        case "spring": order = 1
        case "summer": order = 2
        case "fall": order = 3
        default: order = 0
        }
        return (year, order)
    }
}

struct CourseReview: Decodable, Identifiable, Hashable {
    let id: String
    let courseId: String
    let courseSubjectCode: String?
    let courseTitle: String?
    let author: CourseReviewAuthor?
    let onlyText: Bool?
    let overallRating: Double?
    let attributes: CourseReviewAttributes?
    let content: String
    let likesCount: Int
    let createdAt: String
    let updatedAt: String?
    let term: CourseReviewTerm?
    let repliesCount: Int?
    let isLiked: Bool?
    let isAnonymous: Bool?
    let isEdited: Bool?

    var isTextOnly: Bool {
        onlyText == true || (overallRating ?? 0) <= 0
    }

    var safeLikesCount: Int { likesCount }
    var safeRepliesCount: Int { repliesCount ?? 0 }
    var safeIsLiked: Bool { isLiked ?? false }
    var safeIsAnonymous: Bool { isAnonymous ?? false }
    var safeIsEdited: Bool { isEdited ?? false }
    var safeUpdatedAt: String { updatedAt ?? createdAt }
}

// MARK: - Course Review Reply Models

struct CourseReviewReply: Decodable, Identifiable, Hashable {
    let id: String
    let reviewId: String
    let author: CourseReviewAuthor?
    let content: String
    let createdAt: String
    let likes: Int
    let isLiked: Bool?
    let replyTo: String?
    let isDeleted: Bool?
    let isAnonymous: Bool?

    var safeIsLiked: Bool { isLiked ?? false }
    var safeIsDeleted: Bool { isDeleted ?? false }
    var safeIsAnonymous: Bool { isAnonymous ?? false }
}

// MARK: - Review & Reply Request DTOs

struct CreateCourseReviewRequest: Encodable {
    let onlyText: Bool
    let overallRating: Double?
    let attributes: CourseReviewAttributes?
    let content: String
    let isAnonymous: Bool
    let term: CourseReviewTerm?
}

struct UpdateCourseReviewRequest: Encodable {
    let onlyText: Bool
    let overallRating: Double?
    let attributes: CourseReviewAttributes?
    let content: String
    let isAnonymous: Bool
    let term: CourseReviewTerm?

    enum CodingKeys: String, CodingKey {
        case onlyText
        case overallRating
        case attributes
        case content
        case isAnonymous
        case term
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(onlyText, forKey: .onlyText)
        try container.encode(content, forKey: .content)
        try container.encode(isAnonymous, forKey: .isAnonymous)

        // Backend requires omitting overallRating & attributes on text-only reviews.
        if !onlyText {
            try container.encodeIfPresent(overallRating, forKey: .overallRating)
            try container.encodeIfPresent(attributes, forKey: .attributes)
        }

        // Backend preserves an omitted `term` on PATCH and clears it only on explicit `null`.
        if let term {
            try container.encode(term, forKey: .term)
        } else {
            try container.encodeNil(forKey: .term)
        }
    }
}

struct CreateReviewReplyRequest: Encodable {
    let reviewId: String
    let content: String
    let replyTo: String?
    let isAnonymous: Bool
}
