import SwiftUI

// MARK: - Course Filter Criteria

struct CourseFilterCriteria: Equatable {
    var subjectCode: String = ""
    var departments: Set<String> = []
    var levels: Set<String> = []
    var categories: Set<String> = []
    var teachingTypes: Set<String> = []
    var ordering: CourseSortOption = .updated

    var isActive: Bool {
        !subjectCode.trimmingCharacters(in: .whitespaces).isEmpty ||
        !departments.isEmpty ||
        !levels.isEmpty ||
        !categories.isEmpty ||
        !teachingTypes.isEmpty ||
        ordering != .updated
    }

    var activeFilterCount: Int {
        var count = 0
        if !subjectCode.trimmingCharacters(in: .whitespaces).isEmpty { count += 1 }
        count += departments.count + levels.count + categories.count + teachingTypes.count
        if ordering != .updated { count += 1 }
        return count
    }

    func buildQueryItems(searchText: String, page: Int, pageSize: Int = 20) -> [URLQueryItem] {
        var items: [URLQueryItem] = [
            URLQueryItem(name: "page", value: "\(page)"),
            URLQueryItem(name: "page_size", value: "\(pageSize)"),
            URLQueryItem(name: "ordering", value: ordering.apiValue)
        ]
        let trimmedSearch = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedSearch.isEmpty {
            items.append(URLQueryItem(name: "search", value: trimmedSearch))
        }
        let trimmedCode = subjectCode.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedCode.isEmpty {
            items.append(URLQueryItem(name: "subjectCode", value: trimmedCode.uppercased()))
        }
        for dept in departments.sorted() {
            items.append(URLQueryItem(name: "departments", value: dept))
        }
        for lv in levels.sorted() {
            items.append(URLQueryItem(name: "level", value: lv))
        }
        for cat in categories.sorted() {
            items.append(URLQueryItem(name: "courseCategory", value: cat))
        }
        for tt in teachingTypes.sorted() {
            items.append(URLQueryItem(name: "teachingType", value: tt))
        }
        return items
    }
}

enum CourseSortOption: String, CaseIterable, Identifiable {
    case updated
    case rating
    case reviews
    case code

    var id: String { rawValue }

    var apiValue: String {
        switch self {
        case .updated: return "-last_updated"
        case .rating: return "-rating_score"
        case .reviews: return "-rating_reviews_count"
        case .code: return "subject_code"
        }
    }

    func label(_ l10n: LocalizationManager) -> String {
        switch self {
        case .updated: return l10n.t("courses.sort.updated")
        case .rating: return l10n.t("courses.sort.rating")
        case .reviews: return l10n.t("courses.sort.reviews")
        case .code: return l10n.t("courses.sort.code")
        }
    }
}

// MARK: - Advanced Filter Sheet

struct CourseAdvancedFilterSheet: View {
    @Binding var criteria: CourseFilterCriteria
    let availableDepartments: [String]
    let onApply: () -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(LocalizationManager.self) private var l10n

    @State private var draft: CourseFilterCriteria

    private let levelChoices = ["0", "1", "2", "3", "4", "5", "6", "Other"]
    private let categoryChoices = ["CAR", "GUR", "DSR", "Elective", "Compulsory"]
    private let teachingTypeChoices = ["Lecture", "Seminar", "Tutorial", "Laboratory", "Project"]

    init(criteria: Binding<CourseFilterCriteria>, availableDepartments: [String], onApply: @escaping () -> Void) {
        self._criteria = criteria
        self.availableDepartments = availableDepartments
        self.onApply = onApply
        self._draft = State(initialValue: criteria.wrappedValue)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section(l10n.t("courses.filter.sort")) {
                    LiquidGlassCluster(spacing: 8) {
                        FlowLayout(spacing: 8) {
                            ForEach(CourseSortOption.allCases) { opt in
                                LiquidInteractiveFilterChip(
                                    title: opt.label(l10n),
                                    isSelected: draft.ordering == opt
                                ) {
                                    draft.ordering = opt
                                }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                }

                Section(l10n.t("courses.filter.subjectCode")) {
                    TextField("e.g. COMP2011", text: $draft.subjectCode)
                        #if os(iOS)
                        .textInputAutocapitalization(.characters)
                        #endif
                        .autocorrectionDisabled()
                }

                Section(l10n.t("courses.filter.levels")) {
                    LiquidGlassCluster(spacing: 8) {
                        FlowLayout(spacing: 8) {
                            ForEach(levelChoices, id: \.self) { lv in
                                let title = lv == "Other" ? l10n.t("courses.otherLevel") : "\(l10n.t("courses.level")) \(lv)"
                                LiquidInteractiveFilterChip(
                                    title: title,
                                    isSelected: draft.levels.contains(lv)
                                ) {
                                    toggle(lv, in: &draft.levels)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                }

                Section(l10n.t("courses.filter.category")) {
                    LiquidGlassCluster(spacing: 8) {
                        FlowLayout(spacing: 8) {
                            ForEach(categoryChoices, id: \.self) { cat in
                                LiquidInteractiveFilterChip(
                                    title: cat,
                                    isSelected: draft.categories.contains(cat)
                                ) {
                                    toggle(cat, in: &draft.categories)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                }

                Section(l10n.t("courses.filter.teachingType")) {
                    LiquidGlassCluster(spacing: 8) {
                        FlowLayout(spacing: 8) {
                            ForEach(teachingTypeChoices, id: \.self) { tt in
                                LiquidInteractiveFilterChip(
                                    title: tt,
                                    isSelected: draft.teachingTypes.contains(tt)
                                ) {
                                    toggle(tt, in: &draft.teachingTypes)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                }

                if !availableDepartments.isEmpty {
                    Section {
                        LiquidGlassCluster(spacing: 8) {
                            FlowLayout(spacing: 8) {
                                ForEach(availableDepartments, id: \.self) { dept in
                                    LiquidInteractiveFilterChip(
                                        title: formattedDepartmentName(dept),
                                        isSelected: draft.departments.contains(dept)
                                    ) {
                                        toggle(dept, in: &draft.departments)
                                    }
                                }
                            }
                        }
                        .padding(.vertical, 4)
                    } header: {
                        HStack {
                            Text(l10n.t("courses.filter.departments"))
                            Spacer()
                            if !draft.departments.isEmpty {
                                Text("\(draft.departments.count)")
                                    .foregroundStyle(.tint)
                            }
                        }
                    }
                }
            }
            .formStyle(.grouped)
            .scrollEdgeEffectStyle(.soft, for: .all)
            .navigationTitle(l10n.t("courses.advancedSearch"))
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(l10n.t("common.reset")) {
                        draft = CourseFilterCriteria()
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(l10n.t("common.apply")) {
                        criteria = draft
                        onApply()
                        dismiss()
                    }
                    .fontWeight(.semibold)
                }
            }
        }
    }

    private func toggle(_ value: String, in set: inout Set<String>) {
        if set.contains(value) {
            set.remove(value)
        } else {
            set.insert(value)
        }
    }
}
