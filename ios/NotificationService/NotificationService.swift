import AgentCoreKit
import Foundation
import Synchronization
import UserNotifications

/// Puts a watcher's finding's title on the lock screen (docs/specs/push-notifications.md §5.5).
///
/// The push carries only the schedule's label and "Found something new", so the
/// model-written title never passes through Apple. Here, on the phone, the row
/// is read as the signed-in user (`NotificationEnricher`, with the app's session
/// from the Keychain group the two share) and its title replaces the body.
/// Every other kind, and every failure, shows the push as it came. The logic is
/// in `AgentCoreKit`, where it is tested; this is only iOS's plumbing.
final class NotificationService: UNNotificationServiceExtension {
    /// This push's delivery and the read behind it, for `serviceExtensionTimeWillExpire`.
    private let current = Mutex<(delivery: Delivery, read: Task<Void, Never>)?>(nil)

    override func didReceive(
        _ request: UNNotificationRequest,
        withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void
    ) {
        let delivery = Delivery(original: request.content, handler: contentHandler)
        let payload = PushPayload.strings(from: request.content.userInfo)
        guard NotificationRewrite.notificationId(payload: payload) != nil,
            let enricher = NotificationEnricher.shared(info: Bundle.main.infoDictionary ?? [:])
        else {
            delivery.deliver(nil)
            return
        }
        let read = Task {
            delivery.deliver(await enricher.text(for: payload))
        }
        current.withLock { $0 = (delivery, read) }
    }

    /// iOS is about to give up on the extension: show the push as it came.
    override func serviceExtensionTimeWillExpire() {
        let pending = current.withLock { $0 }
        pending?.read.cancel()
        pending?.delivery.deliver(nil)
    }
}

/// iOS's content handler, called exactly once: with the finding's text, or with
/// the push as it came, whichever is ready first.
///
/// `@unchecked Sendable` because the read's task and `serviceExtensionTimeWillExpire`
/// can call `deliver` on different threads: the only mutable state, `handler`, is
/// read and cleared under `lock`, so the second call finds it gone. `original` is
/// never mutated (a rewrite works on a copy), and iOS lets an extension call its
/// content handler from any thread.
private final class Delivery: @unchecked Sendable {
    private let lock = NSLock()
    private let original: UNNotificationContent
    private var handler: ((UNNotificationContent) -> Void)?

    init(original: UNNotificationContent, handler: @escaping (UNNotificationContent) -> Void) {
        self.original = original
        self.handler = handler
    }

    func deliver(_ text: NotificationText?) {
        let handler = lock.withLock {
            let handler = self.handler
            self.handler = nil
            return handler
        }
        handler?(content(with: text))
    }

    /// The push's own content with the title and body swapped; its thread, badge,
    /// sound, category and interruption level stay as they came.
    private func content(with text: NotificationText?) -> UNNotificationContent {
        guard let text, let rewritten = original.mutableCopy() as? UNMutableNotificationContent else {
            return original
        }
        if let title = text.title {
            rewritten.title = title
        }
        rewritten.body = text.body
        return rewritten
    }
}
