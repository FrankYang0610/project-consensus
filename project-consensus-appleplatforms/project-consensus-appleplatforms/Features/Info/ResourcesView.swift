import SwiftUI

// MARK: - PolyU Resources View

struct ResourcesView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    private struct ResourceItem: Identifiable {
        let id: String
        let title: String
        let subtitle: String
        let icon: String
        let url: URL
    }

    private let resources: [ResourceItem] = [
        ResourceItem(
            id: "polyu-main",
            title: "PolyU Official Website",
            subtitle: "The Hong Kong Polytechnic University homepage.",
            icon: "building.columns.fill",
            url: WebLinkBuilder.External.polyuWebsite
        ),
        ResourceItem(
            id: "polyu-library",
            title: "PolyU Library",
            subtitle: "Pao Yue-kong Library homepage & catalog.",
            icon: "books.vertical.fill",
            url: WebLinkBuilder.External.polyuLibrary
        ),
        ResourceItem(
            id: "polyu-library-booking",
            title: "Library Booking",
            subtitle: "Study rooms, seats, and facility reservations.",
            icon: "calendar.badge.clock",
            url: WebLinkBuilder.External.polyuLibraryBooking
        )
    ]

    var body: some View {
        List {
            Section {
                ForEach(resources) { item in
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 12) {
                            Image(systemName: item.icon)
                                .font(.title3)
                                .foregroundStyle(.tint)
                                .frame(width: 34)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.title).font(.headline)
                                Text(item.subtitle)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        LiquidGlassCluster(spacing: 8) {
                            HStack(spacing: 8) {
                                Button {
                                    ClipboardHelper.copy(item.url.absoluteString)
                                    auth.showToast(l10n.t("common.copied"))
                                } label: {
                                    Label(l10n.t("common.copyLink"), systemImage: "doc.on.doc")
                                        .font(.footnote.weight(.medium))
                                        .frame(maxWidth: .infinity)
                                }
                                .liquidButtonStyle()

                                Link(destination: item.url) {
                                    Label(l10n.t("common.open"), systemImage: "arrow.up.right.square")
                                        .font(.footnote.weight(.medium))
                                        .frame(maxWidth: .infinity)
                                }
                                .liquidButtonStyle(prominent: true)
                            }
                        }
                    }
                    .padding(.vertical, 6)
                }
            } footer: {
                Text(l10n.t("info.resourcesDesc"))
            }
        }
        #if os(iOS)
        .listStyle(.insetGrouped)
        #endif
        .scrollEdgeEffectStyle(.soft, for: .all)
        .navigationTitle(l10n.t("info.resources"))
        .toolbarTitleDisplayMode(.inline)
    }
}
