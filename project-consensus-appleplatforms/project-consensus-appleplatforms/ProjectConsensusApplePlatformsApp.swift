import SwiftUI

@main
struct ProjectConsensusApplePlatformsApp: App {
    @State private var authStore = AuthStore.shared
    @State private var localization = LocalizationManager.shared

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environment(authStore)
                .environment(localization)
                .environment(\.locale, localization.locale)
                .preferredColorScheme(localization.appearance.colorScheme)
                .task {
                    await authStore.restoreSession()
                }
        }
    }
}
