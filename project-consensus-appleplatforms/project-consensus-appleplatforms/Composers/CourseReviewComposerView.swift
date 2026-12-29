import SwiftUI
import PhotosUI

struct CourseReviewComposerView: View {
    let course: Course
    let existingReview: CourseReview?
    let onSaved: (CourseReview) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(LocalizationManager.self) private var l10n

    private let initialEditableContent: String

    @State private var onlyText: Bool
    @State private var overallRating: Double
    @State private var difficulty: String
    @State private var workload: String
    @State private var grading: String
    @State private var gain: String
    @State private var useTerm: Bool
    @State private var termYear: Int
    @State private var termSemester: String
    @State private var contentText: String
    @State private var isAnonymous: Bool
    @State private var isPreview = false
    @State private var isSubmitting = false
    @State private var isUploadingImage = false
    @State private var pickedPhoto: PhotosPickerItem?
    @State private var errorMessage: String?

    private let difficultyOptions = ["veryEasy", "easy", "medium", "hard", "veryHard"]
    private let workloadOptions = ["light", "moderate", "heavy", "veryHeavy"]
    private let gradingOptions = ["lenient", "balanced", "strict", "killer"]
    private let gainOptions = ["low", "decent", "high"]
    private let semesters = ["spring", "summer", "fall"]

    init(course: Course, existingReview: CourseReview? = nil, onSaved: @escaping (CourseReview) -> Void) {
        self.course = course
        self.existingReview = existingReview
        self.onSaved = onSaved

        let defaultTerm = existingReview?.term ?? course.allTerms.sorted(by: { $0.sortKey > $1.sortKey }).first
        let editableContent = existingReview.map { htmlToEditableMarkdown($0.content) } ?? ""
        self.initialEditableContent = editableContent

        _onlyText = State(initialValue: existingReview?.onlyText ?? false)
        // Text-only reviews come back with overallRating == 0; fall back to 8.0 so the 1.0...10.0 slider stays in bounds if scoring is enabled.
        let initialRating = existingReview?.overallRating ?? 8.0
        _overallRating = State(initialValue: initialRating >= 1.0 ? min(10.0, initialRating) : 8.0)
        _difficulty = State(initialValue: existingReview?.attributes?.difficulty ?? "medium")
        _workload = State(initialValue: existingReview?.attributes?.workload ?? "moderate")
        _grading = State(initialValue: existingReview?.attributes?.grading ?? "balanced")
        _gain = State(initialValue: existingReview?.attributes?.gain ?? "decent")
        _useTerm = State(initialValue: defaultTerm != nil)
        _termYear = State(initialValue: defaultTerm?.year ?? Calendar.current.component(.year, from: .now))
        _termSemester = State(initialValue: defaultTerm?.semester ?? "fall")
        _contentText = State(initialValue: editableContent)
        _isAnonymous = State(initialValue: existingReview?.safeIsAnonymous ?? false)
    }

    private var canSubmit: Bool {
        !contentText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isSubmitting && !isUploadingImage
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
                    VStack(alignment: .leading, spacing: 2) {
                        Text(course.subjectCode)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(.tint)
                        Text(course.title.localizedCapitalized)
                            .font(.headline)
                    }
                }

                Section {
                    Toggle(l10n.t("reviews.textOnly"), isOn: $onlyText.animation(.snappy))

                    if !onlyText {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(l10n.t("reviews.overallRating"))
                                    .font(.subheadline.weight(.medium))
                                Spacer()
                                StarRatingView(rating10: overallRating, starSize: 13)
                                Text("/ 10")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Slider(value: $overallRating, in: 1.0...10.0, step: 0.5)
                                .tint(.orange)
                        }
                        .padding(.vertical, 4)

                        attributePicker(title: l10n.t("attr.difficulty"), selection: $difficulty, options: difficultyOptions)
                        attributePicker(title: l10n.t("attr.workload"), selection: $workload, options: workloadOptions)
                        attributePicker(title: l10n.t("attr.grading"), selection: $grading, options: gradingOptions)
                        attributePicker(title: l10n.t("attr.gain"), selection: $gain, options: gainOptions)
                    }
                }

                Section {
                    Toggle(isOn: $useTerm.animation(.snappy)) {
                        Label(l10n.t("reviews.term"), systemImage: "calendar")
                    }
                    if useTerm {
                        let currentYear = Calendar.current.component(.year, from: .now)
                        Picker("Year", selection: $termYear) {
                            ForEach((2018...(currentYear + 1)).reversed(), id: \.self) { yr in
                                Text(String(yr)).tag(yr)
                            }
                        }

                        Picker("Semester", selection: $termSemester) {
                            ForEach(semesters, id: \.self) { sem in
                                Text(l10n.localizedSemester(sem)).tag(sem)
                            }
                        }
                        .pickerStyle(.segmented)
                    }
                }

                Section {
                    if isPreview {
                        RichTextView(html: composerTextToHTML(contentText))
                            .frame(minHeight: 150, alignment: .topLeading)
                            .padding(.vertical, 4)
                    } else {
                        TextEditor(text: $contentText)
                            .font(.body)
                            .frame(minHeight: 170)
                            .overlay(alignment: .topLeading) {
                                if contentText.isEmpty {
                                    Text(l10n.t("reviews.contentPlaceholder"))
                                        .foregroundStyle(.tertiary)
                                        .padding(.top, 8)
                                        .padding(.leading, 4)
                                        .allowsHitTesting(false)
                                }
                            }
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
            .navigationTitle(existingReview == nil ? l10n.t("reviews.writeReview") : l10n.t("reviews.editReview"))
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
                            Text(existingReview == nil ? l10n.t("common.submit") : l10n.t("common.save"))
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
                    PhotosPicker(selection: $pickedPhoto, matching: .images) {
                        HStack(spacing: 6) {
                            if isUploadingImage {
                                ProgressView().controlSize(.small)
                            } else {
                                Image(systemName: "photo.badge.plus")
                            }
                            Text(l10n.t("common.addPhoto"))
                                .font(.subheadline.weight(.medium))
                        }
                        .padding(.horizontal, 14)
                        .frame(height: 38)
                        .liquidGlassCapsule(interactive: true)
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

    private func attributePicker(title: String, selection: Binding<String>, options: [String]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            ScrollView(.horizontal, showsIndicators: false) {
                LiquidGlassCluster(spacing: 8) {
                    HStack(spacing: 8) {
                        ForEach(options, id: \.self) { opt in
                            LiquidInteractiveFilterChip(
                                title: l10n.localizedAttributeValue(opt),
                                isSelected: selection.wrappedValue == opt
                            ) {
                                selection.wrappedValue = opt
                            }
                        }
                    }
                }
            }
        }
        .padding(.vertical, 2)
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
        if let existingReview, contentText == initialEditableContent {
            html = existingReview.content
        } else {
            html = composerTextToHTML(contentText)
        }
        let termPayload = useTerm ? CourseReviewTerm(year: termYear, semester: termSemester) : nil
        let attrsPayload = onlyText ? nil : CourseReviewAttributes(
            difficulty: difficulty,
            workload: workload,
            grading: grading,
            gain: gain
        )
        let ratingPayload: Double? = onlyText ? nil : overallRating

        do {
            let saved: CourseReview
            if let existingReview {
                saved = try await APIService.shared.patch(
                    "/reviews/\(existingReview.id)/",
                    body: UpdateCourseReviewRequest(
                        onlyText: onlyText,
                        overallRating: ratingPayload,
                        attributes: attrsPayload,
                        content: html,
                        isAnonymous: isAnonymous,
                        term: termPayload
                    )
                )
            } else {
                saved = try await APIService.shared.post(
                    "/courses/\(course.courseId)/reviews/",
                    body: CreateCourseReviewRequest(
                        onlyText: onlyText,
                        overallRating: ratingPayload,
                        attributes: attrsPayload,
                        content: html,
                        isAnonymous: isAnonymous,
                        term: termPayload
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
