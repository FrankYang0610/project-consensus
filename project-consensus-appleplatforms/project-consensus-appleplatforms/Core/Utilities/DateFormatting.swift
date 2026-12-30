import Foundation

/// Cached ISO8601 & localized display date formatters (avoids per-cell allocations in scrolling feeds).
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

    private static var relativeFormatters: [String: RelativeDateTimeFormatter] = [:]
    private static var mediumFormatters: [String: DateFormatter] = [:]

    static func parse(_ string: String) -> Date? {
        isoWithFractional.date(from: string) ?? isoBasic.date(from: string)
    }

    static func relative(_ string: String) -> String {
        guard let date = parse(string) else { return string }
        let locale = LocalizationManager.shared.locale
        let formatter: RelativeDateTimeFormatter
        if let cached = relativeFormatters[locale.identifier] {
            formatter = cached
        } else {
            let created = RelativeDateTimeFormatter()
            created.locale = locale
            created.unitsStyle = .short
            relativeFormatters[locale.identifier] = created
            formatter = created
        }
        return formatter.localizedString(for: date, relativeTo: .now)
    }

    static func medium(_ string: String, edited: Bool = false) -> String {
        guard let date = parse(string) else { return string }
        let locale = LocalizationManager.shared.locale
        let formatter: DateFormatter
        if let cached = mediumFormatters[locale.identifier] {
            formatter = cached
        } else {
            let created = DateFormatter()
            created.locale = locale
            created.dateStyle = .medium
            created.timeStyle = .short
            mediumFormatters[locale.identifier] = created
            formatter = created
        }
        let prefix = edited ? "\(LocalizationManager.shared.t("common.edited")) " : ""
        return prefix + formatter.string(from: date)
    }
}
