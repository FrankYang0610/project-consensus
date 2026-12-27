import Foundation
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

// MARK: - Department Name Formatting

func formattedDepartmentName(_ name: String) -> String {
    var text = name.replacingOccurrences(of: "_", with: " ").localizedCapitalized
    text = text.replacingOccurrences(of: "\\bDepartment\\b", with: "Dept.", options: .regularExpression)
    text = text.replacingOccurrences(of: "\\bOf\\b", with: "of", options: .regularExpression)
    text = text.replacingOccurrences(of: "\\bAnd\\b", with: "and", options: .regularExpression)
    return text
}

// MARK: - Date Parsing & Formatting

enum ConsensusDateFormatter {
    private static let isoWithFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoBasic: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    static func parse(_ string: String) -> Date? {
        isoWithFractional.date(from: string) ?? isoBasic.date(from: string)
    }

    static func relative(_ string: String) -> String {
        guard let date = parse(string) else { return string }
        let formatter = RelativeDateTimeFormatter()
        formatter.locale = LocalizationManager.shared.locale
        formatter.unitsStyle = .short
        return formatter.localizedString(for: date, relativeTo: .now)
    }

    static func medium(_ string: String, edited: Bool = false) -> String {
        guard let date = parse(string) else { return string }
        let formatter = DateFormatter()
        formatter.locale = LocalizationManager.shared.locale
        formatter.dateStyle = .medium
        formatter.timeStyle = .short
        let prefix = edited ? "\(LocalizationManager.shared.t("common.edited")) " : ""
        return prefix + formatter.string(from: date)
    }
}

// MARK: - Cross-Platform Clipboard

enum ClipboardHelper {
    static func copy(_ text: String) {
        #if canImport(UIKit)
        UIPasteboard.general.string = text
        #elseif canImport(AppKit)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        #endif
    }
}

// MARK: - Shareable Web Links

enum WebLinkBuilder {
    static func courseURL(courseId: String) -> URL {
        URL(string: "\(webOrigin)/courses/\(courseId)")!
    }

    static func reviewURL(courseId: String, reviewId: String) -> URL {
        URL(string: "\(webOrigin)/courses/\(courseId)#review-\(reviewId)")!
    }

    static func postURL(postId: String) -> URL {
        URL(string: "\(webOrigin)/post/\(postId)")!
    }

    static func teacherURL(teacherId: String) -> URL {
        URL(string: "\(webOrigin)/teachers/\(teacherId)")!
    }

    static func userURL(userId: String) -> URL {
        URL(string: "\(webOrigin)/user/\(userId)")!
    }
}
