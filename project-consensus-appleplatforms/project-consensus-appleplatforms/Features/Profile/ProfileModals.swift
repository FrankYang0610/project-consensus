import SwiftUI
import PhotosUI

// MARK: - Edit Profile Sheet (Native iOS 26 Grouped Form + Liquid Glass Avatar Controls)

struct EditProfileSheet: View {
    let user: User

    @Environment(\.dismiss) private var dismiss
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var nickname: String
    @State private var pronouns: String
    @State private var avatarUrl: String
    @State private var pickedAvatar: PhotosPickerItem?
    @State private var isUploadingAvatar = false
    @State private var isSaving = false
    @State private var errorMessage: String?

    init(user: User) {
        self.user = user
        _nickname = State(initialValue: user.nickname)
        _pronouns = State(initialValue: user.pronouns ?? "")
        _avatarUrl = State(initialValue: user.avatar ?? "")
    }

    var body: some View {
        NavigationStack {
            Form {
                if let errorMessage {
                    Section {
                        Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.red)
                    }
                }

                Section {
                    VStack(spacing: 14) {
                        LiquidAvatarView(
                            urlString: avatarUrl.isEmpty ? nil : avatarUrl,
                            name: nickname.isEmpty ? user.nickname : nickname,
                            isAnonymous: false,
                            size: 86
                        )

                        LiquidGlassCluster(spacing: 8) {
                            HStack(spacing: 8) {
                                PhotosPicker(selection: $pickedAvatar, matching: .images) {
                                    HStack(spacing: 5) {
                                        if isUploadingAvatar {
                                            ProgressView().controlSize(.mini)
                                        } else {
                                            Image(systemName: "photo")
                                        }
                                        Text(l10n.t("profile.changeAvatar"))
                                            .lineLimit(1)
                                            .minimumScaleFactor(0.75)
                                    }
                                    .font(.footnote.weight(.semibold))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .liquidGlassCapsule(tint: .accentColor.opacity(0.2), interactive: true)
                                }
                                .disabled(isUploadingAvatar)

                                if !avatarUrl.isEmpty {
                                    Button(role: .destructive) {
                                        avatarUrl = ""
                                    } label: {
                                        Text(l10n.t("profile.removeAvatar"))
                                            .font(.footnote.weight(.semibold))
                                            .lineLimit(1)
                                            .minimumScaleFactor(0.75)
                                            .padding(.horizontal, 12)
                                            .padding(.vertical, 8)
                                            .liquidGlassCapsule(interactive: true)
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 6)
                }

                Section {
                    TextField(l10n.t("auth.nickname"), text: $nickname)
                        .disabled((user.daysUntilNextUpdate ?? 0) > 0)

                    TextField(l10n.t("profile.pronouns"), text: $pronouns)
                } footer: {
                    if let days = user.daysUntilNextUpdate, days > 0 {
                        Text(String(format: l10n.t("profile.nicknameCooldown"), days))
                            .foregroundStyle(.orange)
                    }
                }
            }
            .formStyle(.grouped)
            .scrollEdgeEffectStyle(.soft, for: .all)
            .navigationTitle(l10n.t("profile.editProfile"))
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(l10n.t("common.cancel")) { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await save() }
                    } label: {
                        if isSaving {
                            ProgressView()
                        } else {
                            Text(l10n.t("common.save")).fontWeight(.semibold)
                        }
                    }
                    .disabled(isSaving || isUploadingAvatar)
                }
            }
            .onChange(of: pickedAvatar) { _, item in
                guard let item else { return }
                Task { await uploadAvatar(item) }
            }
        }
    }

    private func uploadAvatar(_ item: PhotosPickerItem) async {
        isUploadingAvatar = true
        errorMessage = nil
        do {
            avatarUrl = try await ImageUploadHelper.uploadPickedItem(item, folder: "avatars")
        } catch {
            errorMessage = error.localizedDescription
        }
        pickedAvatar = nil
        isUploadingAvatar = false
    }

    private func save() async {
        isSaving = true
        errorMessage = nil
        var payload = UpdateProfileRequest()
        let trimmedNick = nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedNick != user.nickname && (user.daysUntilNextUpdate ?? 0) == 0 {
            payload.nickname = trimmedNick
        }
        payload.pronouns = pronouns.trimmingCharacters(in: .whitespacesAndNewlines)
        payload.avatar_url = avatarUrl

        do {
            try await auth.updateProfile(payload)
            dismiss()
        } catch {
            errorMessage = error.localizedDescription
        }
        isSaving = false
    }
}

// MARK: - Change Password Sheet

struct ChangePasswordSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var currentPassword = ""
    @State private var newPassword = ""
    @State private var confirmPassword = ""
    @State private var isSubmitting = false
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                if let errorMessage {
                    Section {
                        Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.red)
                    }
                }

                Section {
                    SecureField(l10n.t("auth.currentPassword"), text: $currentPassword)
                        .textContentType(.password)
                    SecureField(l10n.t("auth.newPassword"), text: $newPassword)
                        .textContentType(.newPassword)
                    SecureField(l10n.t("auth.confirmPassword"), text: $confirmPassword)
                        .textContentType(.newPassword)
                }
            }
            .formStyle(.grouped)
            .scrollEdgeEffectStyle(.soft, for: .all)
            .navigationTitle(l10n.t("auth.changePassword"))
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(l10n.t("common.cancel")) { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await submit() }
                    } label: {
                        if isSubmitting {
                            ProgressView()
                        } else {
                            Text(l10n.t("common.save")).fontWeight(.semibold)
                        }
                    }
                    .disabled(currentPassword.isEmpty || newPassword.isEmpty || confirmPassword.isEmpty || isSubmitting)
                }
            }
            .onDisappear { clearSensitiveFields() }
        }
    }

    private func submit() async {
        guard newPassword == confirmPassword else {
            errorMessage = l10n.t("backend.validation.password.mismatch")
            return
        }
        isSubmitting = true
        errorMessage = nil
        do {
            try await auth.changePassword(current: currentPassword, new: newPassword, confirm: confirmPassword)
            clearSensitiveFields()
            await auth.refreshCurrentUser()
            auth.showToast(l10n.t("auth.passwordChanged"))
            dismiss()
        } catch {
            errorMessage = error.localizedDescription
        }
        isSubmitting = false
    }

    private func clearSensitiveFields() {
        currentPassword = ""
        newPassword = ""
        confirmPassword = ""
    }
}
