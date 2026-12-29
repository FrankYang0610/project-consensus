import SwiftUI

struct ForgotPasswordView: View {
    let onResetSucceeded: () -> Void

    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var email = ""
    @State private var isRequesting = false
    @State private var showConfirmSection = false

    @State private var resetLinkInput = ""
    @State private var uid = ""
    @State private var token = ""
    @State private var sessionId = ""
    @State private var newPassword = ""
    @State private var confirmPassword = ""
    @State private var isConfirming = false

    @State private var errorMessage: String?
    @State private var infoMessage: String?

    var body: some View {
        Form {
            if let errorMessage {
                Section {
                    Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.red)
                }
            }
            if let infoMessage {
                Section {
                    Label(infoMessage, systemImage: "checkmark.circle.fill")
                        .foregroundStyle(.green)
                }
            }

            Section(l10n.t("auth.forgotPassword")) {
                TextField(l10n.t("auth.email"), text: $email)
                    #if os(iOS)
                    .keyboardType(.emailAddress)
                    .textInputAutocapitalization(.never)
                    #endif
                    .textContentType(.emailAddress)
                    .autocorrectionDisabled()

                Button {
                    Task { await requestReset() }
                } label: {
                    Group {
                        if isRequesting {
                            ProgressView()
                        } else {
                            Text(l10n.t("auth.sendResetEmail"))
                                .fontWeight(.semibold)
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
                .disabled(email.trimmingCharacters(in: .whitespaces).isEmpty || isRequesting)
            }

            Section {
                DisclosureGroup(l10n.t("auth.resetPassword"), isExpanded: $showConfirmSection) {
                    Text(l10n.t("auth.resetLinkHint"))
                        .font(.caption)
                        .foregroundStyle(.secondary)

                    TextField(l10n.t("auth.resetLinkPaste"), text: $resetLinkInput)
                        #if os(iOS)
                        .textInputAutocapitalization(.never)
                        #endif
                        .textContentType(.URL)
                        .autocorrectionDisabled()
                        .onChange(of: resetLinkInput) { _, urlStr in
                            parseResetURL(urlStr)
                        }

                    TextField("UID", text: $uid)
                        #if os(iOS)
                        .textInputAutocapitalization(.never)
                        #endif
                        .autocorrectionDisabled()
                    SecureField("Token", text: $token)
                        #if os(iOS)
                        .textInputAutocapitalization(.never)
                        #endif
                        .textContentType(.oneTimeCode)
                        .autocorrectionDisabled()
                    SecureField("Session ID", text: $sessionId)
                        #if os(iOS)
                        .textInputAutocapitalization(.never)
                        #endif
                        .textContentType(.oneTimeCode)
                        .autocorrectionDisabled()
                    SecureField(l10n.t("auth.newPassword"), text: $newPassword)
                        .textContentType(.newPassword)
                    SecureField(l10n.t("auth.confirmPassword"), text: $confirmPassword)
                        .textContentType(.newPassword)

                    Button {
                        Task { await confirmReset() }
                    } label: {
                        Group {
                            if isConfirming {
                                ProgressView()
                            } else {
                                Text(l10n.t("auth.resetPassword"))
                                    .fontWeight(.semibold)
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                    .disabled(
                        uid.isEmpty ||
                        token.isEmpty ||
                        sessionId.isEmpty ||
                        newPassword.isEmpty ||
                        confirmPassword.isEmpty ||
                        isConfirming
                    )
                }
            }
        }
        .formStyle(.grouped)
        .scrollEdgeEffectStyle(.soft, for: .all)
        .onDisappear { clearSensitiveFields() }
    }

    private func parseResetURL(_ raw: String) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let components = URLComponents(string: trimmed) else { return }

        var allItems: [URLQueryItem] = []
        if let queryItems = components.queryItems {
            allItems.append(contentsOf: queryItems)
        }
        // Backend generates `/reset-password#uid=...&token=...&sid=...` in the URL fragment.
        if let fragment = components.fragment, !fragment.isEmpty {
            let fragmentQuery = fragment.hasPrefix("?") ? String(fragment.dropFirst()) : fragment
            if let fragmentItems = URLComponents(string: "https://example.invalid?\(fragmentQuery)")?.queryItems {
                allItems.append(contentsOf: fragmentItems)
            }
        }

        for item in allItems {
            guard let v = item.value, !v.isEmpty else { continue }
            switch item.name {
            case "uid": uid = v
            case "token": token = v
            case "sid", "session_id", "session": sessionId = v
            default: break
            }
        }
    }

    private func requestReset() async {
        isRequesting = true
        errorMessage = nil
        infoMessage = nil
        do {
            let msg = try await auth.requestPasswordReset(email: email)
            infoMessage = l10n.localizeBackendMessage(msg ?? "passwordReset.emailSent")
            showConfirmSection = true
        } catch {
            errorMessage = error.localizedDescription
        }
        isRequesting = false
    }

    private func confirmReset() async {
        guard newPassword == confirmPassword else {
            errorMessage = l10n.t("backend.validation.password.mismatch")
            return
        }
        isConfirming = true
        errorMessage = nil
        infoMessage = nil
        do {
            let msg = try await auth.confirmPasswordReset(
                uid: uid,
                token: token,
                sessionId: sessionId,
                newPassword: newPassword,
                confirmPassword: confirmPassword
            )
            clearSensitiveFields()
            auth.showToast(l10n.localizeBackendMessage(msg ?? "passwordReset.success"))
            onResetSucceeded()
        } catch {
            errorMessage = error.localizedDescription
        }
        isConfirming = false
    }

    private func clearSensitiveFields() {
        resetLinkInput = ""
        uid = ""
        token = ""
        sessionId = ""
        newPassword = ""
        confirmPassword = ""
    }
}
