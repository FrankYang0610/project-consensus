import SwiftUI

enum MainTab: Hashable {
    case reviews
    case forum
    case courses
    case teachers
    case search
}

struct ContentView: View {
    @Environment(AuthStore.self) private var auth
    @Environment(LocalizationManager.self) private var l10n

    @State private var selectedTab: MainTab = .reviews

    var body: some View {
        @Bindable var authBindable = auth

        ZStack(alignment: .top) {
            tabShell
                .sheet(isPresented: $authBindable.showAuthSheet) {
                    AuthSheetView(initialMode: auth.authSheetMode)
                }
                .sheet(isPresented: $authBindable.showProfileSheet) {
                    ProfileAndSettingsView()
                }

            if let toast = auth.toastMessage {
                LiquidToastBanner(message: toast)
                    .padding(.top, 12)
                    .zIndex(999)
            }
        }
        .animation(.spring(response: 0.35, dampingFraction: 0.82), value: auth.toastMessage)
    }

    @ViewBuilder
    private var tabShell: some View {
        #if os(iOS)
        TabView(selection: $selectedTab) {
            Tab(l10n.t("tab.reviews"), systemImage: "star.bubble", value: .reviews) {
                LatestCourseReviewsView()
            }
            Tab(l10n.t("tab.forum"), systemImage: "bubble.left.and.bubble.right", value: .forum) {
                ForumView()
            }
            Tab(l10n.t("tab.courses"), systemImage: "book.closed", value: .courses) {
                CoursesView()
            }
            Tab(l10n.t("tab.teachers"), systemImage: "person.2", value: .teachers) {
                TeachersView()
            }
            Tab(value: .search, role: .search) {
                GlobalSearchView()
            }
        }
        .tabBarMinimizeBehavior(.onScrollDown)
        #else
        TabView(selection: $selectedTab) {
            Tab(l10n.t("tab.reviews"), systemImage: "star.bubble", value: .reviews) {
                LatestCourseReviewsView()
            }
            Tab(l10n.t("tab.forum"), systemImage: "bubble.left.and.bubble.right", value: .forum) {
                ForumView()
            }
            Tab(l10n.t("tab.courses"), systemImage: "book.closed", value: .courses) {
                CoursesView()
            }
            Tab(l10n.t("tab.teachers"), systemImage: "person.2", value: .teachers) {
                TeachersView()
            }
            Tab(value: .search, role: .search) {
                GlobalSearchView()
            }
        }
        #endif
    }
}

#Preview {
    ContentView()
        .environment(AuthStore.shared)
        .environment(LocalizationManager.shared)
}
