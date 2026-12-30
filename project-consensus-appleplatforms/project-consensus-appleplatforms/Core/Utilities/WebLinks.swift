import Foundation

extension URL {
    /// Initializes a `URL` from a compile-time constant string literal.
    init(staticString: StaticString) {
        guard let url = URL(string: "\(staticString)") else {
            preconditionFailure("Invalid static URL literal: \(staticString)")
        }
        self = url
    }
}

/// Builds safe, percent-encoded shareable web URLs without force-unwrapping runtime IDs.
enum WebLinkBuilder {
    private static let fallbackRoot = URL(staticString: "https://polyu.life")

    enum External {
        static let polyuWebsite = URL(staticString: "https://www.polyu.edu.hk/en/")
        static let polyuLibrary = URL(staticString: "https://www.lib.polyu.edu.hk/")
        static let polyuLibraryBooking = URL(staticString: "https://booking.lib.polyu.edu.hk/")
        static let githubRepository = URL(staticString: "https://github.com/FrankYang0610/project-consensus")
        static let githubIssues = URL(staticString: "https://github.com/FrankYang0610/project-consensus/issues")
        static let authorJimYang = URL(staticString: "https://github.com/FivespeedDoc")
        static let authorFrankYang = URL(staticString: "https://github.com/FrankYang0610")
    }

    static func courseURL(courseId: String) -> URL {
        build(pathComponents: ["courses", courseId])
    }

    static func reviewURL(courseId: String, reviewId: String) -> URL {
        build(pathComponents: ["courses", courseId], fragment: "review-\(reviewId)")
    }

    static func postURL(postId: String) -> URL {
        build(pathComponents: ["post", postId])
    }

    static func teacherURL(teacherId: String) -> URL {
        build(pathComponents: ["teachers", teacherId])
    }

    static func userURL(userId: String) -> URL {
        build(pathComponents: ["user", userId])
    }

    private static func build(pathComponents: [String], fragment: String? = nil) -> URL {
        guard var components = URLComponents(string: webOrigin) else {
            return fallbackRoot
        }
        let encodedPath = pathComponents
            .map { $0.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? $0 }
            .joined(separator: "/")
        components.percentEncodedPath = "/" + encodedPath
        components.fragment = fragment
        return components.url ?? fallbackRoot
    }
}
