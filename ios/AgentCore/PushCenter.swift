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
    /// A tapped notification, waiting for the signed-in tabs to decide where it goes.
    var pendingRoute: PushRoute?
    /// A tapped notification the tabs handed to the inbox to open.
    var inboxRoute: PushRoute?
    /// Counts pushes that arrived while the app was open, so the inbox can refresh.
    var arrivals = 0
    /// The Inbox tab is on screen: a push there refreshes it instead of showing a banner.
    var inboxOnScreen = false
    /// The Today tab is on screen: a post arrives in the thread instead of as a banner.
    var todayOnScreen = false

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
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.setNotificationCategories([LockScreenActions.approvalCategory])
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
        PushPayload.strings(from: userInfo)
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
        return push.inboxOnScreen || push.todayOnScreen ? [.list] : [.banner, .list, .sound]
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        let content = response.notification.request.content
        let payload = Self.payload(content.userInfo)
        guard let decision = LockScreenActions.decision(for: response.actionIdentifier) else {
            push.pendingRoute = PushRoute(payload: payload)
            return
        }
        guard let notificationId = payload["notificationId"] else { return }
        await LockScreenActions.answer(notificationId: notificationId, decision, title: content.title)
        // An open inbox shows the row settle.
        push.arrivals += 1
    }
}

/// Approve and Decline on a waiting run's notification (docs/specs/push-notifications.md §5.3).
@MainActor
enum LockScreenActions {
    /// The server sets this category only on a run waiting on one tool approval.
    static let categoryIdentifier = "AGENT_APPROVAL"
    static let approve = "AGENT_APPROVAL.approve"
    static let decline = "AGENT_APPROVAL.decline"

    /// Both need the phone unlocked: Face ID or the passcode before anything is sent.
    static var approvalCategory: UNNotificationCategory {
        UNNotificationCategory(
            identifier: categoryIdentifier,
            actions: [
                UNNotificationAction(
                    identifier: approve, title: String(localized: "Approve"), options: [.authenticationRequired]),
                UNNotificationAction(
                    identifier: decline, title: String(localized: "Decline"),
                    options: [.authenticationRequired, .destructive]),
            ],
            intentIdentifiers: [],
            options: []
        )
    }

    static func decision(for actionIdentifier: String) -> LockScreenAnswer.Decision? {
        switch actionIdentifier {
        case approve: .approve
        case decline: .decline
        default: nil
        }
    }

    /// Send the answer with the saved session, and say so only when it didn't go through.
    static func answer(notificationId: String, _ decision: LockScreenAnswer.Decision, title: String) async {
        let outcome: LockScreenAnswer.Outcome
        if let answer = LockScreenAnswer.saved(serverStore: AppStores.server, sessionStore: AppStores.session) {
            outcome = await answer.answer(notificationId: notificationId, decision)
        } else {
            outcome = .signedOut
        }
        guard let body = message(for: outcome) else { return }
        let content = UNMutableNotificationContent()
        content.title = title.isEmpty ? String(localized: "Scheduled run") : title
        content.body = body
        let request = UNNotificationRequest(identifier: "answer-\(notificationId)", content: content, trigger: nil)
        do {
            try await UNUserNotificationCenter.current().add(request)
        } catch {
            logger.info("Couldn't say how the answer went: \(error.localizedDescription, privacy: .public)")
        }
    }

    static func message(for outcome: LockScreenAnswer.Outcome) -> String? {
        switch outcome {
        case .sent:
            nil
        case .alreadyAnswered:
            String(localized: "Already answered")
        case .expired:
            String(localized: "This expired before it was answered.")
        case .openApp:
            String(localized: "Open the app to answer this one.")
        case .signedOut:
            String(localized: "Sign in to the app to answer.")
        case .scheduledRunsOff:
            String(localized: "Scheduled runs are off. Turn them back on in the web app's Schedules page.")
        case .failed:
            String(localized: "Your answer didn't go through. Open the app to try again.")
        }
    }
}
