import SwiftUI

// MARK: - Terms of Service View

struct TermsOfServiceView: View {
    @Environment(LocalizationManager.self) private var l10n

    private let sectionNumbers = 1...10

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(l10n.t("info.tosUpdated"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text(l10n.t("tos.intro"))
                        .font(.subheadline)
                }
                .padding(.vertical, 4)
            }

            ForEach(sectionNumbers, id: \.self) { num in
                Section(l10n.t("tos.s\(num).title")) {
                    Text(l10n.t("tos.s\(num).body"))
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .scrollEdgeEffectStyle(.soft, for: .all)
        .navigationTitle(l10n.t("info.tos"))
        .toolbarTitleDisplayMode(.inline)
    }
}
