import SwiftUI
import PhotosUI

struct ForumPostComposerView: View {
    let existingPost: ForumPost?
    let onSaved: (ForumPost) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(LocalizationManager.self) private var l10n

    private let initialEditableContent: String

    @State private var title: String
    @State private var contentText: String
    @State private var tags: [String]
    @State private var tagInput = ""
    @State private var isAnonymous: Bool
    @State private var isPreview = false
    @State private var isSubmitting = false
    @State private var isUploadingImage = false
    @State private var pickedPhoto: PhotosPickerItem?
    @State private var errorMessage: String?

    init(existingPost: ForumPost? = nil, onSaved: @escaping (ForumPost) -> Void) {
        self.existingPost = existingPost
        self.onSaved = onSaved
        let editableContent = existingPost.map { htmlToEditableMarkdown($0.content) } ?? ""
        self.initialEditableContent = editableContent
        _title = State(initialValue: existingPost?.title ?? "")
        _contentText = State(initialValue: editableContent)
        _tags = State(initialValue: existingPost?.tags ?? [])
        _isAnonymous = State(initialValue: existingPost?.safeIsAnonymous ?? false)
    }

    private var canSubmit: Bool {
        !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        !contentText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        !isSubmitting &&
        !isUploadingImage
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

                Section(l10n.t("forum.postTitle")) {
                    TextField(l10n.t("forum.postTitlePlaceholder"), text: $title)
                        .font(.headline)
                }

                Section {
                    if isPreview {
                        RichTextView(html: composerTextToHTML(contentText))
                            .frame(minHeight: 180, alignment: .topLeading)
                            .padding(.vertical, 4)
                    } else {
                        TextEditor(text: $contentText)
                            .font(.body)
                            .frame(minHeight: 200)
                            .overlay(alignment: .topLeading) {
                                if contentText.isEmpty {
                                    Text(l10n.t("forum.postContentPlaceholder"))
                                        .foregroundStyle(.tertiary)
                                        .padding(.top, 8)
                                        .padding(.leading, 4)
                                        .allowsHitTesting(false)
                                }
                            }
                    }
                }

                Section(l10n.t("forum.tags")) {
                    HStack(spacing: 8) {
                        TextField(l10n.t("forum.addTagPlaceholder"), text: $tagInput)
                            .onSubmit { addTag() }
                        Button {
                            addTag()
                        } label: {
                            Image(systemName: "plus.circle.fill")
                                .font(.title3)
                        }
                        .disabled(tagInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }

                    if !tags.isEmpty {
                        LiquidGlassCluster(spacing: 8) {
                            FlowLayout(spacing: 8) {
                                ForEach(tags, id: \.self) { tag in
                                    HStack(spacing: 4) {
                                        Text("#\(tag)")
                                            .font(.caption.weight(.medium))
                                        Button {
                                            tags.removeAll { $0 == tag }
                                        } label: {
                                            Image(systemName: "xmark.circle.fill")
                                                .font(.caption2)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .liquidGlassCapsule(tint: .accentColor.opacity(0.22), interactive: true)
                                }
                            }
                        }
                        .padding(.vertical, 4)
                    }
                }

                Section {
                    Toggle(isOn: $isAnonymous) {
                        Label(l10n.t("reviews.postAnonymously"), systemImage: "eye.slash")
                    }
                }
            }
            .formStyle(.grouped)
            .scrollEdgeEffectStyle(.soft, for: .all)
            .safeAreaBar(edge: .bottom) {
                floatingToolbar
            }
            .navigationTitle(existingPost == nil ? l10n.t("forum.newPost") : l10n.t("forum.editPost"))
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
                            Text(existingPost == nil ? l10n.t("common.submit") : l10n.t("common.save"))
                                .fontWeight(.semibold)
                        }
                    }
                    .disabled(!canSubmit)
                }
            }
            .onChange(of: pickedPhoto) { _, item in
                guard let item else { return }
                Task { await uploadImage(item) }
            }
        }
    }

    private var floatingToolbar: some View {
        LiquidGlassCluster(spacing: 8) {
            HStack(spacing: 8) {
                if !isPreview {
                    Button { contentText += "**bold**" } label: {
                        Image(systemName: "bold")
                            .font(.subheadline.weight(.bold))
                            .frame(width: 38, height: 38)
                            .liquidGlassCircle(interactive: true)
                    }
                    .buttonStyle(.plain)

                    Button { contentText += "*italic*" } label: {
                        Image(systemName: "italic")
                            .font(.subheadline.weight(.bold))
                            .frame(width: 38, height: 38)
                            .liquidGlassCircle(interactive: true)
                    }
                    .buttonStyle(.plain)

                    Button { contentText += "\n- " } label: {
                        Image(systemName: "list.bullet")
                            .font(.subheadline.weight(.semibold))
                            .frame(width: 38, height: 38)
                            .liquidGlassCircle(interactive: true)
                    }
                    .buttonStyle(.plain)

                    PhotosPicker(selection: $pickedPhoto, matching: .images) {
                        Group {
                            if isUploadingImage {
                                ProgressView().controlSize(.small)
                            } else {
                                Image(systemName: "photo.badge.plus")
                                    .font(.subheadline.weight(.semibold))
                            }
                        }
                        .frame(width: 38, height: 38)
                        .liquidGlassCircle(interactive: true)
                    }
                    .disabled(isUploadingImage)
                }

                Spacer()

                Button {
                    withAnimation(.snappy) { isPreview.toggle() }
                } label: {
                    Label(
                        isPreview ? l10n.t("common.write") : l10n.t("common.preview"),
                        systemImage: isPreview ? "pencil" : "eye"
                    )
                    .font(.subheadline.weight(.semibold))
                    .padding(.horizontal, 14)
                    .frame(height: 38)
                    .liquidGlassCapsule(tint: isPreview ? .accentColor.opacity(0.25) : nil, interactive: true)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
    }

    private func addTag() {
        let cleaned = tagInput
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "#", with: "")
        guard !cleaned.isEmpty, !tags.contains(cleaned), tags.count < 8 else {
            tagInput = ""
            return
        }
        tags.append(cleaned)
        tagInput = ""
    }

    private func uploadImage(_ item: PhotosPickerItem) async {
        isUploadingImage = true
        errorMessage = nil
        do {
            let url = try await ImageUploadHelper.uploadPickedItem(item, folder: "images")
            if !contentText.isEmpty && !contentText.hasSuffix("\n") {
                contentText += "\n"
            }
            contentText += "![image](\(url))\n"
        } catch {
            errorMessage = error.localizedDescription
        }
        pickedPhoto = nil
        isUploadingImage = false
    }

    private func submit() async {
        isSubmitting = true
        errorMessage = nil
        let html: String
        if let existingPost, contentText == initialEditableContent {
            html = existingPost.content
        } else {
            html = composerTextToHTML(contentText)
        }
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)

        do {
            let saved: ForumPost
            if let existingPost {
                saved = try await APIService.shared.patch(
                    "/forum/posts/\(existingPost.id)/",
                    body: UpdateForumPostRequest(
                        title: cleanTitle,
                        content: html,
                        tags: tags,
                        isAnonymous: isAnonymous
                    )
                )
            } else {
                saved = try await APIService.shared.post(
                    "/forum/posts/",
                    body: CreateForumPostRequest(
                        title: cleanTitle,
                        content: html,
                        tags: tags,
                        isAnonymous: isAnonymous
                    )
                )
            }
            onSaved(saved)
            dismiss()
        } catch {
            errorMessage = error.localizedDescription
        }
        isSubmitting = false
    }
}
