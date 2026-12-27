import Foundation
import Observation
import SwiftUI

enum AppLanguage: String, CaseIterable, Identifiable {
    case system = "system"
    case enUS = "en-US"
    case zhCN = "zh-CN"
    case zhHK = "zh-HK"

    var id: String { rawValue }

    var nativeLabel: String {
        switch self {
        case .system: return LocalizationManager.shared.t("settings.language.system")
        case .enUS: return "English"
        case .zhCN: return "简体中文"
        case .zhHK: return "繁體中文"
        }
    }

    var lprojCode: String {
        switch self {
        case .zhCN: return "zh-Hans"
        case .zhHK: return "zh-Hant"
        default: return "en"
        }
    }
}

enum AppAppearance: String, CaseIterable, Identifiable {
    case system
    case light
    case dark

    var id: String { rawValue }

    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

@Observable
final class LocalizationManager {
    static let shared = LocalizationManager()

    private let languageKey = "polyulife.app.language"
    private let appearanceKey = "polyulife.app.appearance"

    var language: AppLanguage {
        didSet { UserDefaults.standard.set(language.rawValue, forKey: languageKey) }
    }

    var appearance: AppAppearance {
        didSet { UserDefaults.standard.set(appearance.rawValue, forKey: appearanceKey) }
    }

    private init() {
        let savedLang = UserDefaults.standard.string(forKey: languageKey) ?? AppLanguage.system.rawValue
        self.language = AppLanguage(rawValue: savedLang) ?? .system

        let savedTheme = UserDefaults.standard.string(forKey: appearanceKey) ?? AppAppearance.system.rawValue
        self.appearance = AppAppearance(rawValue: savedTheme) ?? .system
    }

    var effectiveLanguage: AppLanguage {
        if language != .system { return language }
        let preferred = Locale.preferredLanguages.first?.lowercased() ?? "en"
        if preferred.hasPrefix("zh-hant") || preferred.hasPrefix("zh-hk") || preferred.hasPrefix("zh-tw") || preferred.hasPrefix("zh-mo") {
            return .zhHK
        }
        if preferred.hasPrefix("zh") {
            return .zhCN
        }
        return .enUS
    }

    var locale: Locale {
        Locale(identifier: effectiveLanguage.rawValue)
    }

    /// Language code expected by backend `/translate/` endpoint (`"en"`, `"zh-CN"`, `"zh-HK"`).
    var translationTargetLanguage: String {
        switch effectiveLanguage {
        case .zhCN: return "zh-CN"
        case .zhHK: return "zh-HK"
        default: return "en"
        }
    }

    private var activeBundle: Bundle {
        let lproj = effectiveLanguage.lprojCode
        if let path = Bundle.main.path(forResource: lproj, ofType: "lproj"),
           let bundle = Bundle(path: path) {
            return bundle
        }
        return .main
    }

    /// Resolves localized strings from the compiled Xcode String Catalog (`Localizable.xcstrings`).
    func t(_ key: String) -> String {
        let value = activeBundle.localizedString(forKey: key, value: nil, table: nil)
        if value != key { return value }
        if let enPath = Bundle.main.path(forResource: "en", ofType: "lproj"),
           let enBundle = Bundle(path: enPath) {
            return enBundle.localizedString(forKey: key, value: key, table: nil)
        }
        return key
    }

    func localizedSemester(_ semester: String) -> String {
        switch semester.lowercased() {
        case "spring": return t("semester.spring")
        case "summer": return t("semester.summer")
        case "fall", "autumn": return t("semester.fall")
        default: return semester.capitalized
        }
    }

    func localizedAttributeValue(_ raw: String) -> String {
        let key = "attr.val.\(raw)"
        let translated = t(key)
        return translated == key ? raw.capitalized : translated
    }

    func localizeBackendMessage(_ raw: String) -> String {
        let mapped = t("backend.\(raw)")
        return mapped == "backend.\(raw)" ? raw : mapped
    }
}
