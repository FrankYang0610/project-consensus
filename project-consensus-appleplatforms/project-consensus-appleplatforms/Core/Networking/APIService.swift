import Foundation
import Observation

// MARK: - Configuration

let apiOrigin = "https://api.polyu.life"
let webOrigin = "https://polyu.life"
private let baseURL = apiOrigin + "/api"

// MARK: - API Service

@Observable
final class APIService {
    static let shared = APIService()

    private let session: URLSession
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder

    private init() {
        // Use an ephemeral URLSession configuration so neither HTTP responses (Cache.db)
        // nor session cookies (Cookies.binarycookies) are written to plaintext disk files.
        // Session cookies are explicitly persisted in the system Keychain instead.
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = true
        config.httpCookieAcceptPolicy = .always
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData

        session = URLSession(configuration: config)

        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601

        // Use explicit keys so camelCase (courses/forum) and snake_case (accounts/translation)
        // request payloads match Django serializers verbatim.
        encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .useDefaultKeys

        restorePersistedCookies()
    }

    // MARK: - Keychain Cookie Persistence

    private func restorePersistedCookies() {
        guard let storage = session.configuration.httpCookieStorage else { return }

        var cookies = KeychainSessionStore.loadCookies()

        // One-time seamless migration from legacy HTTPCookieStorage.shared on disk.
        if cookies.isEmpty {
            let sharedStorage = HTTPCookieStorage.shared
            var migrated: [HTTPCookie] = []
            for origin in [apiOrigin, webOrigin] {
                guard let url = URL(string: origin),
                      let existing = sharedStorage.cookies(for: url) else { continue }
                migrated.append(contentsOf: existing)
                for cookie in existing {
                    sharedStorage.deleteCookie(cookie)
                }
            }
            if !migrated.isEmpty {
                KeychainSessionStore.save(cookies: migrated)
                cookies = migrated
            }
        }

        for cookie in cookies {
            storage.setCookie(cookie)
        }
    }

    private func persistCookiesIfUpdated(from response: HTTPURLResponse) {
        guard response.value(forHTTPHeaderField: "Set-Cookie") != nil,
              let cookies = session.configuration.httpCookieStorage?.cookies else { return }
        KeychainSessionStore.save(cookies: cookies)
    }

    // MARK: - CSRF

    /// Django rotates its CSRF cookie at login/logout. Always read the latest cookie value before writes.
    private func csrfToken(for url: URL) -> String? {
        session.configuration.httpCookieStorage?.cookies(for: url)?
            .first { $0.name == "csrftoken" }?.value
    }

    func fetchCSRFToken() async throws -> String {
        let url = try buildURL(path: "/accounts/csrf/")
        var request = URLRequest(url: url)
        request.httpMethod = HTTPMethod.get.rawValue
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let (data, response) = try await session.data(for: request)

        guard let httpResponse = response as? HTTPURLResponse,
              (200..<300).contains(httpResponse.statusCode) else {
            throw APIError.httpError(
                statusCode: (response as? HTTPURLResponse)?.statusCode ?? -1,
                message: nil,
                data: data
            )
        }

        persistCookiesIfUpdated(from: httpResponse)

        if let cookieToken = csrfToken(for: url), !cookieToken.isEmpty {
            return cookieToken
        }

        if let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let token = json["csrfToken"] as? String, !token.isEmpty {
            return token
        }

        throw APIError.csrfTokenMissing
    }

    func clearCookies() {
        if let storage = session.configuration.httpCookieStorage,
           let cookies = storage.cookies {
            for cookie in cookies {
                storage.deleteCookie(cookie)
            }
        }
        for origin in [apiOrigin, webOrigin] {
            guard let url = URL(string: origin),
                  let cookies = HTTPCookieStorage.shared.cookies(for: url) else { continue }
            for cookie in cookies {
                HTTPCookieStorage.shared.deleteCookie(cookie)
            }
        }
        KeychainSessionStore.clear()
    }

    // MARK: - Public Request Methods

    func get<T: Decodable>(
        _ path: String,
        queryItems: [String: String]? = nil
    ) async throws -> T {
        let items = queryItems?.map { URLQueryItem(name: $0.key, value: $0.value) }
        return try await request(path: path, method: .get, queryItems: items)
    }

    func get<T: Decodable>(
        _ path: String,
        items: [URLQueryItem]
    ) async throws -> T {
        return try await request(path: path, method: .get, queryItems: items)
    }

    func post<Body: Encodable, T: Decodable>(
        _ path: String,
        body: Body
    ) async throws -> T {
        return try await request(path: path, method: .post, body: body)
    }

    func post<T: Decodable>(_ path: String) async throws -> T {
        return try await request(path: path, method: .post, body: EmptyBody())
    }

    func patch<Body: Encodable, T: Decodable>(
        _ path: String,
        body: Body
    ) async throws -> T {
        return try await request(path: path, method: .patch, body: body)
    }

    func put<Body: Encodable, T: Decodable>(
        _ path: String,
        body: Body
    ) async throws -> T {
        return try await request(path: path, method: .put, body: body)
    }

    func delete(_ path: String) async throws {
        let _: EmptyResponse = try await request(path: path, method: .delete)
    }

    // MARK: - Multipart Image Upload

    /// Uploads an image to `/api/upload/image/` (`folder` must be `"images"` or `"avatars"`).
    func uploadImage(
        data imageData: Data,
        filename: String,
        mimeType: String,
        folder: String = "images"
    ) async throws -> String {
        let url = try buildURL(path: "/upload/image/")
        let token = try await resolveCSRFToken(for: url)

        let boundary = "Boundary-\(UUID().uuidString)"
        var body = Data()

        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"folder\"\r\n\r\n".utf8))
        body.append(Data("\(folder)\r\n".utf8))

        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"image\"; filename=\"\(filename)\"\r\n".utf8))
        body.append(Data("Content-Type: \(mimeType)\r\n\r\n".utf8))
        body.append(imageData)
        body.append(Data("\r\n".utf8))
        body.append(Data("--\(boundary)--\r\n".utf8))

        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = HTTPMethod.post.rawValue
        urlRequest.setValue("application/json", forHTTPHeaderField: "Accept")
        urlRequest.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        urlRequest.setValue(apiOrigin, forHTTPHeaderField: "Origin")
        urlRequest.setValue(token, forHTTPHeaderField: "X-CSRFToken")
        urlRequest.httpBody = body

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error)
        }

        guard let httpResponse = response as? HTTPURLResponse else {
            throw APIError.httpError(statusCode: -1, message: nil, data: data)
        }

        persistCookiesIfUpdated(from: httpResponse)
        try mapHTTPErrors(statusCode: httpResponse.statusCode, data: data)

        struct UploadResponse: Decodable { let url: String }
        do {
            return try decoder.decode(UploadResponse.self, from: data).url
        } catch {
            throw APIError.decodingFailed(error)
        }
    }

    // MARK: - Core Request Builder

    private func resolveCSRFToken(for url: URL) async throws -> String {
        if let existing = csrfToken(for: url), !existing.isEmpty {
            return existing
        }
        return try await fetchCSRFToken()
    }

    private func request<T: Decodable>(
        path: String,
        method: HTTPMethod,
        queryItems: [URLQueryItem]? = nil,
        body: (any Encodable)? = nil,
        retryingCSRF: Bool = false
    ) async throws -> T {
        let url = try buildURL(path: path, queryItems: queryItems)
        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = method.rawValue
        urlRequest.setValue("application/json", forHTTPHeaderField: "Accept")

        if let body {
            urlRequest.setValue("application/json", forHTTPHeaderField: "Content-Type")
            if body is EmptyBody {
                urlRequest.httpBody = Data("{}".utf8)
            } else {
                guard let data = try? encoder.encode(body) else {
                    throw APIError.encodingFailed
                }
                urlRequest.httpBody = data
            }
        }

        if method != .get {
            let token = try await resolveCSRFToken(for: url)
            urlRequest.setValue(apiOrigin, forHTTPHeaderField: "Origin")
            urlRequest.setValue(token, forHTTPHeaderField: "X-CSRFToken")
        }

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error)
        }

        guard let httpResponse = response as? HTTPURLResponse else {
            throw APIError.httpError(statusCode: -1, message: nil, data: nil)
        }

        persistCookiesIfUpdated(from: httpResponse)

        if httpResponse.statusCode == 403, method != .get, !retryingCSRF,
           let bodyText = String(data: data, encoding: .utf8),
           bodyText.localizedCaseInsensitiveContains("csrf") {
            _ = try await fetchCSRFToken()
            return try await request(
                path: path,
                method: method,
                queryItems: queryItems,
                body: body,
                retryingCSRF: true
            )
        }

        try mapHTTPErrors(statusCode: httpResponse.statusCode, data: data)

        if T.self == EmptyResponse.self, let empty = EmptyResponse() as? T {
            return empty
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingFailed(error)
        }
    }

    // MARK: - Helpers

    private func buildURL(path: String, queryItems: [URLQueryItem]? = nil) throws -> URL {
        let fullPath = baseURL + path
        guard var components = URLComponents(string: fullPath) else {
            throw APIError.invalidURL
        }
        if let queryItems, !queryItems.isEmpty {
            components.queryItems = queryItems
        }
        guard let url = components.url else {
            throw APIError.invalidURL
        }
        return url
    }

    private func extractErrorMessage(from data: Data) -> (message: String?, daysRemaining: Int?) {
        guard !data.isEmpty,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return (nil, nil)
        }
        let days = json["days_remaining"] as? Int
        if let msg = json["message"] as? String, !msg.isEmpty { return (msg, days) }
        if let detail = json["detail"] as? String, !detail.isEmpty { return (detail, days) }
        if let err = json["error"] as? String, !err.isEmpty { return (err, days) }

        for (_, value) in json {
            if let arr = value as? [String], let first = arr.first, !first.isEmpty { return (first, days) }
            if let str = value as? String, !str.isEmpty { return (str, days) }
            if let nested = value as? [String: Any] {
                for (_, nestedVal) in nested {
                    if let arr = nestedVal as? [String], let first = arr.first { return (first, days) }
                    if let str = nestedVal as? String { return (str, days) }
                }
            }
        }
        return (nil, days)
    }

    private func mapHTTPErrors(statusCode: Int, data: Data) throws {
        switch statusCode {
        case 200..<300:
            return
        case 401:
            throw APIError.unauthorized
        case 403:
            throw APIError.forbidden(message: extractErrorMessage(from: data).message)
        case 404:
            throw APIError.notFound
        case 429:
            let parsed = extractErrorMessage(from: data)
            throw APIError.rateLimited(message: parsed.message, retryAfterDays: parsed.daysRemaining)
        case 500...599:
            throw APIError.serverError(statusCode: statusCode)
        default:
            let parsed = extractErrorMessage(from: data)
            throw APIError.httpError(statusCode: statusCode, message: parsed.message, data: data)
        }
    }
}
