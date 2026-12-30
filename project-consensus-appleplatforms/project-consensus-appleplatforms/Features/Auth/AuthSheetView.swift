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
                    ForgotPasswordView(onResetSucceeded: {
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
