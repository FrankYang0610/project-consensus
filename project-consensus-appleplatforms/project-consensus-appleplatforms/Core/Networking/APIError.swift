import Foundation

// MARK: - API Error

enum APIError: LocalizedError {
    case invalidURL
    case encodingFailed
    case decodingFailed(Error)
    case httpError(statusCode: Int, message: String?, data: Data?)
    case unauthorized
    case forbidden(message: String?)
    case notFound
    case rateLimited(message: String?, retryAfterDays: Int?)
    case serverError(statusCode: Int)
    case networkError(Error)
    case csrfTokenMissing

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return LocalizationManager.shared.t("error.invalidUrl")
        case .encodingFailed:
            return LocalizationManager.shared.t("error.encodingFailed")
        case .decodingFailed(let error):
            return "\(LocalizationManager.shared.t("error.decodingFailed")): \(error.localizedDescription)"
        case .httpError(let code, let message, _):
            if let message, !message.isEmpty {
                return LocalizationManager.shared.localizeBackendMessage(message)
            }
            return "HTTP \(code)"
        case .unauthorized:
            return LocalizationManager.shared.t("error.unauthorized")
        case .forbidden(let message):
            if let message, !message.isEmpty {
                return LocalizationManager.shared.localizeBackendMessage(message)
            }
            return LocalizationManager.shared.t("error.forbidden")
        case .notFound:
            return LocalizationManager.shared.t("error.notFound")
        case .rateLimited(let message, _):
            if let message, !message.isEmpty {
                return LocalizationManager.shared.localizeBackendMessage(message)
            }
            return LocalizationManager.shared.t("error.tooManyAttempts")
        case .serverError(let code):
            return "\(LocalizationManager.shared.t("error.server")) (\(code))"
        case .networkError(let error):
            return error.localizedDescription
        case .csrfTokenMissing:
            return LocalizationManager.shared.t("error.csrfMissing")
        }
    }
}

// MARK: - HTTP Method & Shared Transport Wrappers

enum HTTPMethod: String {
    case get = "GET"
    case post = "POST"
    case patch = "PATCH"
    case put = "PUT"
    case delete = "DELETE"
}

struct PaginatedResponse<T: Decodable>: Decodable {
    let count: Int
    let next: String?
    let previous: String?
    let results: [T]
}

struct EmptyBody: Encodable {}
struct EmptyResponse: Decodable {}
