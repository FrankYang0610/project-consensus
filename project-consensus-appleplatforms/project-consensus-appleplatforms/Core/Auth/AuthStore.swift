import Foundation
import Observation

enum AuthSheetMode: String, CaseIterable, Identifiable {
    case login
    case register
    case forgotPassword

    var id: String { rawValue }
}

@Observable
final class AuthStore {
    static let shared = AuthStore()

    var currentUser: User?
    var isRestoringSession = false
    var showAuthSheet = false
    var authSheetMode: AuthSheetMode = .login
    var showProfileSheet = false
    var toastMessage: String?

    private var toastTask: Task<Void, Never>?

    var isAuthenticated: Bool {
        currentUser != nil
    }

    private init() {}

    func showToast(_ message: String) {
        toastTask?.cancel()
        toastMessage = message
        toastTask = Task {
            try? await Task.sleep(for: .seconds(2.4))
            if !Task.isCancelled {
                toastMessage = nil
            }
        }
    }

    func isOwnContent(authorId: String?) -> Bool {
        guard let currentId = currentUser?.id, let authorId, !authorId.isEmpty else { return false }
        return currentId == authorId
    }

    /// Runs `action` if authenticated; otherwise presents the Liquid Glass sign-in sheet.
    func requireAuth(_ action: () -> Void) {
        if isAuthenticated {
            action()
        } else {
            authSheetMode = .login
            showAuthSheet = true
        }
    }

    func restoreSession() async {
        isRestoringSession = true
        defer { isRestoringSession = false }
        do {
            let user: User = try await APIService.shared.get("/accounts/me/")
            currentUser = user
        } catch {
            currentUser = nil
        }
    }

    func refreshCurrentUser() async {
        guard isAuthenticated else { return }
        do {
            let user: User = try await APIService.shared.get("/accounts/me/")
            currentUser = user
        } catch {
            if case APIError.unauthorized = error {
                currentUser = nil
            }
        }
    }

    func login(usernameOrEmail: String, password: String) async throws {
        let response: AuthUserResponse = try await APIService.shared.post(
            "/accounts/login/",
            body: LoginRequest(username_or_email: usernameOrEmail.trimmingCharacters(in: .whitespacesAndNewlines), password: password)
        )
        currentUser = response.user
        showAuthSheet = false
    }

    func sendVerificationCode(email: String) async throws -> SendVerificationCodeResponse {
        try await APIService.shared.post(
            "/accounts/send_verification_code/",
            body: SendVerificationCodeRequest(email: email.trimmingCharacters(in: .whitespacesAndNewlines))
        )
    }

    func register(
        username: String,
        nickname: String,
        email: String,
        verificationCode: String,
        password: String
    ) async throws {
        let response: AuthUserResponse = try await APIService.shared.post(
            "/accounts/register/",
            body: RegisterRequest(
                username: username.trimmingCharacters(in: .whitespacesAndNewlines),
                nickname: nickname.trimmingCharacters(in: .whitespacesAndNewlines),
                email: email.trimmingCharacters(in: .whitespacesAndNewlines),
                verification_code: verificationCode.trimmingCharacters(in: .whitespacesAndNewlines),
                password: password
            )
        )
        currentUser = response.user
        showAuthSheet = false
    }

    func logout() async {
        do {
            let _: SimpleSuccessResponse = try await APIService.shared.post("/accounts/logout/")
        } catch {
            // Clear local session even if server session already expired
        }
        APIService.shared.clearCookies()
        currentUser = nil
    }

    func updateProfile(_ payload: UpdateProfileRequest) async throws {
        let response: AuthUserResponse = try await APIService.shared.patch(
            "/accounts/profile/",
            body: payload
        )
        currentUser = response.user
    }

    func changePassword(current: String, new: String, confirm: String) async throws {
        let _: SimpleSuccessResponse = try await APIService.shared.post(
            "/accounts/password-change/",
            body: ChangePasswordRequest(
                current_password: current,
                new_password: new,
                new_password_confirm: confirm
            )
        )
    }

    func requestPasswordReset(email: String) async throws -> String? {
        let response: SimpleSuccessResponse = try await APIService.shared.post(
            "/accounts/password-reset/request/",
            body: PasswordResetRequestBody(email: email.trimmingCharacters(in: .whitespacesAndNewlines))
        )
        return response.message
    }

    func confirmPasswordReset(uid: String, token: String, sessionId: String, newPassword: String, confirmPassword: String) async throws -> String? {
        let response: SimpleSuccessResponse = try await APIService.shared.post(
            "/accounts/password-reset/confirm/",
            body: PasswordResetConfirmBody(
                uid: uid.trimmingCharacters(in: .whitespacesAndNewlines),
                token: token.trimmingCharacters(in: .whitespacesAndNewlines),
                session_id: sessionId.trimmingCharacters(in: .whitespacesAndNewlines),
                new_password: newPassword,
                new_password_confirm: confirmPassword
            )
        )
        return response.message
    }
}
