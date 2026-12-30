import Foundation
import Security

/// Persists authentication and CSRF cookies in the system Keychain with
/// device-only accessibility (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`)
/// instead of `HTTPCookieStorage.shared`'s on-disk `Cookies.binarycookies` file.
nonisolated enum KeychainSessionStore {
    private static let service = "life.polyu.app.session"
    private static let account = "auth-cookies"

    private struct StoredCookie: Codable {
        let name: String
        let value: String
        let domain: String
        let path: String
        let expiresDate: Date?
        let isSecure: Bool
        let isHTTPOnly: Bool
        let sameSitePolicy: String?
        let version: Int

        init(cookie: HTTPCookie) {
            self.name = cookie.name
            self.value = cookie.value
            self.domain = cookie.domain
            self.path = cookie.path
            self.expiresDate = cookie.expiresDate
            self.isSecure = cookie.isSecure
            self.isHTTPOnly = cookie.isHTTPOnly
            self.sameSitePolicy = cookie.sameSitePolicy?.rawValue
            self.version = cookie.version
        }

        func toHTTPCookie() -> HTTPCookie? {
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name,
                .value: value,
                .domain: domain,
                .path: path,
                .version: version
            ]
            if let expiresDate {
                properties[.expires] = expiresDate
            }
            if isSecure {
                properties[.secure] = "TRUE"
            }
            if isHTTPOnly {
                properties[HTTPCookiePropertyKey("HttpOnly")] = "TRUE"
            }
            if let sameSitePolicy {
                properties[.sameSitePolicy] = sameSitePolicy
            }
            return HTTPCookie(properties: properties)
        }
    }

    static func save(cookies: [HTTPCookie]) {
        let now = Date()
        let validCookies = cookies.filter { cookie in
            let host = cookie.domain.lowercased()
            let matchesDomain = host == "polyu.life" || host.hasSuffix(".polyu.life")
            let notExpired = cookie.expiresDate.map { $0 > now } ?? true
            return matchesDomain && notExpired
        }

        guard !validCookies.isEmpty else {
            clear()
            return
        }

        let payload = validCookies.map(StoredCookie.init)
        guard let data = try? JSONEncoder().encode(payload) else { return }

        let baseQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]

        let attributesToUpdate: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]

        let status = SecItemUpdate(baseQuery as CFDictionary, attributesToUpdate as CFDictionary)
        if status == errSecItemNotFound {
            var addQuery = baseQuery
            addQuery[kSecValueData as String] = data
            addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            SecItemAdd(addQuery as CFDictionary, nil)
        }
    }

    static func loadCookies() -> [HTTPCookie] {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]

        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess,
              let data = result as? Data,
              let stored = try? JSONDecoder().decode([StoredCookie].self, from: data) else {
            return []
        }

        let now = Date()
        return stored
            .filter { $0.expiresDate.map { $0 > now } ?? true }
            .compactMap { $0.toHTTPCookie() }
    }

    static func clear() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
    }
}
