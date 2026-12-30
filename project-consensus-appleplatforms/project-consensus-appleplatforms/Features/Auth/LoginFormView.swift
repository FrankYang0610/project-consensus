import SwiftUI

struct LoginFormView: View {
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
                    #endif
                    .textContentType(.username)
                    .autocorrectionDisabled()

                SecureField(l10n.t("auth.password"), text: $password)
                    .textContentType(.password)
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
        .onDisappear { password = "" }
    }

    private func submit() async {
        isLoading = true
        errorMessage = nil
        do {
            try await auth.login(usernameOrEmail: usernameOrEmail, password: password)
            password = ""
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
