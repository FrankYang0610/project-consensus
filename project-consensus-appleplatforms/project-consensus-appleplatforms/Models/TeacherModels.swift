import Foundation

// MARK: - Teacher Models

struct TeacherRating: Decodable, Hashable {
    let overall: Double?
    let difficulty: Double?
    let friendliness: Double?
    let clarity: Double?
    let grading: String?
    let reviewsCount: Int
}

struct CoTeacher: Decodable, Hashable {
    let id: String
    let name: String
}

struct Teacher: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let rosterOnly: Bool?
    let title: String?
    let department: String?
    let avatarUrl: String?
    let email: String?
    let phone: String?
    let office: String?
    let officeHours: String?
    let websiteName: String?
    let websiteUrl: String?
    let profileUrl: String?
    let scholarsHubUrl: String?
    let biography: String?
    let researchInterests: String?
    let academicAndProfessionalExperience: String?
    let professionalQualifications: String?
    let tags: [String]?
    let languages: [String]?
    let rating: TeacherRating

    var hasRealAvatar: Bool {
        guard let avatarUrl else { return false }
        return avatarUrl.hasPrefix("http")
    }
}

struct TeacherCourseRef: Decodable, Identifiable, Hashable {
    let courseId: String
    let subjectCode: String?
    let title: String?
    let term: CourseReviewTerm?
    let terms: [CourseReviewTerm]?
    let coTeachers: [CoTeacher]?

    var id: String { courseId }
}
