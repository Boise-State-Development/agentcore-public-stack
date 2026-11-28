import AgentCoreKit
import Observation
import UIKit
import UserNotifications
import os

private let logger = Logger(subsystem: "AgentCore", category: "push")

/// What iOS tells the app about push, for the signed-in screens to act on
/// (docs/specs/push-notifications.md §5). The package's `PushModel` talks to
/// the server; this is the iOS half it can't import.
@MainActor
@Observable
final class PushCenter {
    /// This launch's APNs token, once iOS hands it over.
    var deviceToken: Data?
    var authorization: PushAuthorization = .notDetermined
    /// A tapped notification, waiting for the inbox to open it.
    var pendingRoute: PushRoute?
    /// Counts pushes that arrived while the app was open, so the inbox can refresh.
    var arrivals = 0
    /// The Inbox tab is on screen: a push there refreshes it instead of showing a banner.
    var inboxOnScreen = false

    /// The device's build kind decides the APNs host its tokens belong to.
    static var environment: PushEnvironment {
        #if DEBUG
            .sandbox
        #else
            .production
        #endif
    }

    /// Read what the user decided and, once they've allowed it, ask iOS for a token.
    func refreshAuthorization() async {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .notDetermined:
            authorization = .notDetermined
        case .denied:
            authorization = .denied
        default:
            authorization = .authorized
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    /// The system prompt. Only ever called from "Turn on notifications".
    func requestAuthorization() async {
        do {
            _ = try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound])
        } catch {
            logger.error("Notification permission request failed: \(error.localizedDescription, privacy: .public)")
        }
        await refreshAuthorization()
    }

    func setBadge(_ count: Int) {
        UNUserNotificationCenter.current().setBadgeCount(max(0, count)) { error in
            if let error {
                logger.info("Couldn't set the badge: \(error.localizedDescription, privacy: .public)")
            }
        }
    }
}

/// Receives the APNs token and the notification callbacks, and hands them to `push`.
final class AppDelegate: NSObject, UIApplicationDelegate {
    let push = PushCenter()

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        push.deviceToken = deviceToken
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: any Error) {
        // Expected in a build signed without a team, which has no aps-environment.
        logger.info("No push token: \(error.localizedDescription, privacy: .public)")
    }

    /// The push's own string keys. Everything else (`aps`) is iOS's.
    nonisolated static func payload(_ userInfo: [AnyHashable: Any]) -> [String: String] {
        var payload: [String: String] = [:]
        for key in ["notificationId", "kind", "sessionId"] {
            if let value = userInfo[key] as? String {
                payload[key] = value
            }
        }
        return payload
    }
}

/// The notification callbacks run on the main actor. They are `async`, and the
/// Objective-C bridge calls iOS's completion handler wherever the method
/// returns. iOS's handler updates the app's snapshot, which UIKit requires on
/// the main thread, so a `nonisolated` version that returned on a background
/// executor aborted the app when the user tapped a notification.
extension AppDelegate: @MainActor UNUserNotificationCenterDelegate {
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        push.arrivals += 1
        return push.inboxOnScreen ? [.list] : [.banner, .list, .sound]
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        push.pendingRoute = PushRoute(payload: Self.payload(response.notification.request.content.userInfo))
    }
}
