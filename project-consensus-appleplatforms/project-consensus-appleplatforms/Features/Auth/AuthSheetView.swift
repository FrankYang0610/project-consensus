import SwiftUI

struct AuthSheetView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(LocalizationManager.self) private var l10n

    @State private var mode: AuthSheetMode

    init(initialMode: AuthSheetMode = .login) {
        _mode = State(initialValue: initialMode)
    }

    var body: some View {
        NavigationStack {
            Group {
                switch mode {
                case .login:
                    LoginFormView()
                case .register:
                    RegisterFormView()
                case .forgotPassword:
                    ForgotAndResetPasswordView(onResetSucceeded: {
                        mode = .login
                    })
                }
            }
            .safeAreaBar(edge: .top) {
                Picker("", selection: $mode.animation(.snappy)) {
                    Text(l10n.t("auth.signIn")).tag(AuthSheetMode.login)
                    Text(l10n.t("auth.register")).tag(AuthSheetMode.register)
                    Text(l10n.t("auth.forgotPassword")).tag(AuthSheetMode.forgotPassword)
                }
                .pickerStyle(.segmented)
                .padding(.horizontal)
                .padding(.vertical, 8)
            }
            .navigationTitle(titleForMode)
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(l10n.t("common.cancel")) { dismiss() }
                }
            }
        }
    }

    private var titleForMode: String {
        switch mode {
        case .login: return l10n.t("auth.signIn")
        case .register: return l10n.t("auth.register")
        case .forgotPassword: return l10n.t("auth.resetPassword")
        }
    }
}

// MARK: - Login Form

private struct LoginFormView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var usernameOrEmail = ""
    @State private var password = ""
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        Form {
            if let errorMessage {
                Section {
                    Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.red)
                }
            }

            Section {
                TextField(l10n.t("auth.usernameOrEmail"), text: $usernameOrEmail)
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .textContentType(.username)
                    #endif
                    .autocorrectionDisabled()

                SecureField(l10n.t("auth.password"), text: $password)
                    #if os(iOS)
                    .textContentType(.password)
                    #endif
                    .onSubmit { Task { await submit() } }
            } header: {
                Text(l10n.t("auth.welcomeBack"))
            }

            Section {
                Button {
                    Task { await submit() }
                } label: {
                    Group {
                        if isLoading {
                            ProgressView()
                        } else {
                            Text(l10n.t("auth.signIn"))
                                .font(.headline)
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 4)
                }
                .liquidButtonStyle(prominent: true)
                .disabled(usernameOrEmail.trimmingCharacters(in: .whitespaces).isEmpty || password.isEmpty || isLoading)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }
        }
        .formStyle(.grouped)
        .scrollEdgeEffectStyle(.soft, for: .all)
    }

    private func submit() async {
        isLoading = true
        errorMessage = nil
        do {
            try await auth.login(usernameOrEmail: usernameOrEmail, password: password)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}

// MARK: - Register Form

private struct RegisterFormView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var username = ""
    @State private var nickname = ""
    @State private var email = ""
    @State private var verificationCode = ""
    @State private var password = ""
    @State private var confirmPassword = ""

    @State private var isSendingCode = false
    @State private var resendCountdown = 0
    @State private var countdownTask: Task<Void, Never>?
    @State private var isSubmitting = false
    @State private var errorMessage: String?
    @State private var infoMessage: String?

    private var hasEmail: Bool {
        !email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var canRegister: Bool {
        !username.trimmingCharacters(in: .whitespaces).isEmpty &&
        !nickname.trimmingCharacters(in: .whitespaces).isEmpty &&
        !password.isEmpty &&
        password == confirmPassword &&
        (!hasEmail || !verificationCode.trimmingCharacters(in: .whitespaces).isEmpty) &&
        !isSubmitting
    }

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

            Section(l10n.t("auth.createAccount")) {
                TextField(l10n.t("auth.username"), text: $username)
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .textContentType(.username)
                    #endif
                    .autocorrectionDisabled()

                TextField(l10n.t("auth.nickname"), text: $nickname)
            }

            Section(l10n.t("auth.emailOptional")) {
                HStack {
                    TextField("name@connect.polyu.hk", text: $email)
                        #if os(iOS)
                        .keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never)
                        .textContentType(.emailAddress)
                        #endif
                        .autocorrectionDisabled()

                    if hasEmail {
                        Button {
                            Task { await sendCode() }
                        } label: {
                            if isSendingCode {
                                ProgressView().controlSize(.small)
                            } else if resendCountdown > 0 {
                                Text("\(resendCountdown)s")
                                    .font(.caption.monospacedDigit())
                            } else {
                                Text(l10n.t("auth.sendCode"))
                                    .font(.caption.weight(.semibold))
                            }
                        }
                        .liquidButtonStyle()
                        .disabled(isSendingCode || resendCountdown > 0)
                    }
                }

                if hasEmail {
                    TextField(l10n.t("auth.verificationCode"), text: $verificationCode)
                        #if os(iOS)
                        .keyboardType(.numberPad)
                        .textContentType(.oneTimeCode)
                        #endif
                }
            }

            Section(l10n.t("auth.password")) {
                SecureField(l10n.t("auth.password"), text: $password)
                    #if os(iOS)
                    .textContentType(.newPassword)
                    #endif

                SecureField(l10n.t("auth.confirmPassword"), text: $confirmPassword)
                    #if os(iOS)
                    .textContentType(.newPassword)
                    #endif
            }

            Section {
                Button {
                    Task { await submit() }
                } label: {
                    Group {
                        if isSubmitting {
                            ProgressView()
                        } else {
                            Text(l10n.t("auth.register"))
                                .font(.headline)
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 4)
                }
                .liquidButtonStyle(prominent: true)
                .disabled(!canRegister)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }
        }
        .formStyle(.grouped)
        .scrollEdgeEffectStyle(.soft, for: .all)
        .onDisappear { countdownTask?.cancel() }
    }

    private func sendCode() async {
        isSendingCode = true
        errorMessage = nil
        infoMessage = nil
        do {
            let res = try await auth.sendVerificationCode(email: email)
            infoMessage = "Code sent to \(res.email)"
            startCountdown(seconds: max(res.resendAfterSeconds, 60))
        } catch {
            errorMessage = error.localizedDescription
        }
        isSendingCode = false
    }

    private func startCountdown(seconds: Int) {
        countdownTask?.cancel()
        resendCountdown = seconds
        countdownTask = Task {
            while resendCountdown > 0 && !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                if !Task.isCancelled { resendCountdown -= 1 }
            }
        }
    }

    private func submit() async {
        guard password == confirmPassword else {
            errorMessage = l10n.t("backend.validation.password.mismatch")
            return
        }
        isSubmitting = true
        errorMessage = nil
        do {
            try await auth.register(
                username: username,
                nickname: nickname,
                email: email,
                verificationCode: verificationCode,
                password: password
            )
        } catch {
            errorMessage = error.localizedDescription
        }
        isSubmitting = false
    }
}

// MARK: - Forgot & Confirm Password Reset

private struct ForgotAndResetPasswordView: View {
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
                        .autocorrectionDisabled()
                        .onChange(of: resetLinkInput) { _, urlStr in
                            parseResetURL(urlStr)
                        }

                    TextField("UID", text: $uid).autocorrectionDisabled()
                    TextField("Token", text: $token).autocorrectionDisabled()
                    TextField("Session ID", text: $sessionId).autocorrectionDisabled()
                    SecureField(l10n.t("auth.newPassword"), text: $newPassword)
                    SecureField(l10n.t("auth.confirmPassword"), text: $confirmPassword)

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
                    .disabled(uid.isEmpty || token.isEmpty || sessionId.isEmpty || newPassword.isEmpty || isConfirming)
                }
            }
        }
        .formStyle(.grouped)
        .scrollEdgeEffectStyle(.soft, for: .all)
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
            auth.showToast(l10n.localizeBackendMessage(msg ?? "passwordReset.success"))
            onResetSucceeded()
        } catch {
            errorMessage = error.localizedDescription
        }
        isConfirming = false
    }
}
