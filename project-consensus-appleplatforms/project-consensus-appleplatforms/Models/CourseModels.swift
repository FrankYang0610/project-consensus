import Foundation

// MARK: - Department & Level Metadata

struct DepartmentWithOfferedCoursesCount: Decodable, Identifiable, Hashable {
    let name: String
    let count: Int

    var id: String { name }

    var displayName: String {
        formattedDepartmentName(name)
    }
}

struct DepartmentsResponse: Decodable {
    let departments: [DepartmentWithOfferedCoursesCount]
}

struct DepartmentNamesResponse: Decodable {
    let departments: [String]
}

struct CourseLevelWithCount: Decodable, Identifiable, Hashable {
    let level: String
    let count: Int

    var id: String { level }
}

struct DepartmentLevelsResponse: Decodable {
    let levels: [CourseLevelWithCount]
}

// MARK: - Course Models

struct CourseRating: Decodable, Hashable {
    let score: Double
    let reviewsCount: Int
    let recommendCount: Int?
    let notRecommendCount: Int?
    let deletedReviewsCount: Int?
}

struct CourseTeacher: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let avatarUrl: String?
    let department: String?
    let rosterOnly: Bool?
}

struct CurriculumSemester: Decodable, Identifiable, Hashable {
    let id: String
    let year: Int
    let semester: String
    let url: String
    let yearLevel: String?

    var termDisplay: String {
        CourseReviewTerm(year: year, semester: semester).displayText
    }
}

struct CurriculumMajor: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let semesters: [CurriculumSemester]
}

struct CurriculumCollege: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let majors: [CurriculumMajor]
}

struct OtherTeacherCourse: Decodable, Identifiable, Hashable {
    let courseId: String
    let teacherName: String
    let teacherAvatarUrl: String?
    let coTeachers: [CoTeacher]?
    let rating: CourseRating
    let attributes: CourseReviewAttributes?

    var id: String { courseId }
}

struct Course: Decodable, Identifiable, Hashable {
    let courseId: String
    let subjectCode: String
    let title: String
    let department: String?
    let level: String?
    let credits: FlexibleString?
    let teachingType: String?
    let courseCategory: String?
    let offeringDepartment: String?
    let term: CourseReviewTerm?
    let terms: [CourseReviewTerm]?
    let rating: CourseRating
    let attributes: CourseReviewAttributes?
    let teachers: [CourseTeacher]?
    let lastUpdated: String?
    let aiSummary: String?
    let courseHomepageUrl: String?
    let syllabusUrl: String?
    let curriculum: [CurriculumCollege]?
    let otherTeacherCourses: [OtherTeacherCourse]?
    let userVote: String?
    let userHasReview: Bool?

    var id: String { courseId }

    var creditsText: String {
        credits?.value ?? "—"
    }

    var teacherList: [CourseTeacher] {
        teachers ?? []
    }

    var allTerms: [CourseReviewTerm] {
        if let terms, !terms.isEmpty { return terms }
        if let term { return [term] }
        return []
    }

    static func == (lhs: Course, rhs: Course) -> Bool {
        lhs.courseId == rhs.courseId
    }

    func hash(into hasher: inout Hasher) {
        hasher.combine(courseId)
    }
}

/// Decodes either a JSON string or number into a String cleanly (e.g. `credits` can be `"3"` or `3`).
struct FlexibleString: Decodable, Hashable {
    let value: String

    init(_ value: String) {
        self.value = value
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let str = try? container.decode(String.self) {
            value = str
        } else if let intVal = try? container.decode(Int.self) {
            value = String(intVal)
        } else if let dblVal = try? container.decode(Double.self) {
            value = dblVal.truncatingRemainder(dividingBy: 1) == 0 ? String(Int(dblVal)) : String(dblVal)
        } else {
            value = ""
        }
    }
}

// MARK: - Course Voting DTOs

struct CourseVoteRequest: Encodable {
    let voteType: String // "recommend" | "notRecommend"
}

struct CourseVoteRatingPayload: Decodable {
    let recommendCount: Int
    let notRecommendCount: Int
}

struct VoteCourseResponse: Decodable {
    let courseId: String
    let rating: CourseVoteRatingPayload
    let userVote: String?
}
