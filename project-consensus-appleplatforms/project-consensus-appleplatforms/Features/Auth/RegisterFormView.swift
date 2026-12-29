import SwiftUI

struct RegisterFormView: View {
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
                    #endif
                    .textContentType(.username)
                    .autocorrectionDisabled()

                TextField(l10n.t("auth.nickname"), text: $nickname)
            }

            Section(l10n.t("auth.emailOptional")) {
                HStack {
                    TextField("name@connect.polyu.hk", text: $email)
                        #if os(iOS)
                        .keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never)
                        #endif
                        .textContentType(.emailAddress)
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
                        #endif
                        .textContentType(.oneTimeCode)
                }
            }

            Section(l10n.t("auth.password")) {
                SecureField(l10n.t("auth.password"), text: $password)
                    .textContentType(.newPassword)

                SecureField(l10n.t("auth.confirmPassword"), text: $confirmPassword)
                    .textContentType(.newPassword)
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
        .onDisappear {
            countdownTask?.cancel()
            clearSensitiveFields()
        }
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
            clearSensitiveFields()
        } catch {
            errorMessage = error.localizedDescription
        }
        isSubmitting = false
    }

    private func clearSensitiveFields() {
        password = ""
        confirmPassword = ""
        verificationCode = ""
    }
}
