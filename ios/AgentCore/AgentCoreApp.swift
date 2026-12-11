import AgentCoreKit
import SwiftUI

@main
struct AgentCoreApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var session = SessionModel.live()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView(session: session, push: appDelegate.push)
                .task { await session.start() }
                // A signed-out app has no inbox to count.
                .onChange(of: session.phase) { _, phase in
                    if case .signedIn = phase { return }
                    appDelegate.push.setBadge(0)
                }
        }
        // A session signed out from another device while the app was away
        // goes back to sign-in as soon as the app is back.
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await session.revalidate() }
            }
        }
    }
}

/// Where the app keeps its server and session. One place, so a notification
/// action reads exactly what the signed-in app saved.
@MainActor
enum AppStores {
    static let bundleIdentifier = Bundle.main.bundleIdentifier ?? "org.example.agentcore"
    static var server: UserDefaultsServerStore { UserDefaultsServerStore() }
    /// In the Keychain group the app shares with its notification service extension
    /// (docs/specs/push-notifications.md §5.5), named by the Info.plist the build
    /// fills in. Without one, the app's own group, as before.
    static var session: KeychainSessionStore {
        let configuration =
            SessionKeychainConfiguration(info: Bundle.main.infoDictionary ?? [:])
            ?? SessionKeychainConfiguration(appBundleIdentifier: bundleIdentifier, accessGroup: nil)
        return configuration.store
    }
}

extension SessionModel {
    /// The model wired to the real Keychain, UserDefaults and network.
    static func live() -> SessionModel {
        SessionModel(
            serverStore: AppStores.server,
            sessionStore: AppStores.session,
            redirect: NativeRedirect(bundleIdentifier: AppStores.bundleIdentifier),
            device: DeviceDescription(model: UIDevice.current.model, appVersion: AppInfo.marketingVersion)
        )
    }
}
