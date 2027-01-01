import AgentCoreKit
import SwiftUI

// The personal assistant's onboarding on the phone (docs/specs/personal-assistants.md
// §8.1): what the assistant is, in four lessons; the welcome that opens the setup;
// and device setup, for an assistant the user made somewhere else. The words are
// the app's own and name no deployment, persona or provider.

/// One thing the onboarding teaches: a symbol, a title and a sentence or two.
private struct AssistantLesson: View {
    let symbol: String
    let title: LocalizedStringKey
    let text: LocalizedStringKey

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: symbol)
                .font(.title3)
                .foregroundStyle(.tint)
                .frame(width: 30)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                    .font(.headline)
                Text(text)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// The four lessons, the same four the web app shows, then who decides what.
struct AssistantLessons: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            AssistantLesson(
                symbol: "sun.max",
                title: "A morning brief and check-ins",
                text:
                    "Each morning it reads your sources and sends a short brief. During the day it checks in only when something needs you."
            )
            AssistantLesson(
                symbol: "message",
                title: "One ongoing thread",
                text:
                    "Everything it sends lands in the Today tab, like a text conversation. Reply there and it picks up from what you said."
            )
            AssistantLesson(
                symbol: "book",
                title: "It remembers",
                text:
                    "It keeps notes on your people, priorities and open loops. You can read, change or delete them at any time."
            )
            AssistantLesson(
                symbol: "hand.raised",
                title: "It asks first",
                text:
                    "It reads on its own. Before it sends, changes or deletes anything it asks you, unless that action is already allowed on its schedule."
            )
            Text("You choose what it reads. Your admin sets how it behaves.")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }
}

/// The onboarding's first screen: the offered assistant and the four lessons.
/// Get started opens the setup form; Not now closes, and Today keeps the entry.
struct AssistantWelcomeView: View {
    let offer: AssistantOffer
    let start: () -> Void
    let notNow: () -> Void

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Create your personal assistant")
                        .font(.largeTitle.weight(.bold))
                    Text(
                        "It reads the sources you choose, sends you a morning brief, and checks in when something changes."
                    )
                    .foregroundStyle(.secondary)
                }

                HStack(alignment: .top, spacing: 12) {
                    AssistantEmoji(emoji: offer.emoji, size: 34)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(offer.name)
                            .font(.headline)
                        if !offer.description.isEmpty {
                            Text(offer.description)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.quaternary.opacity(0.5), in: .rect(cornerRadius: 16))
                .accessibilityElement(children: .combine)

                AssistantLessons()
            }
            .padding(.horizontal, 24)
            .padding(.top, 12)
            .padding(.bottom, 24)
        }
        .safeAreaInset(edge: .bottom) {
            Button(action: start) {
                Text("Get started")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .tint(.accentFill)
            .controlSize(.large)
            .padding(.horizontal, 24)
            .padding(.vertical, 12)
            .background(.bar)
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Not now", action: notNow)
            }
        }
    }
}

/// The four lessons again, from the assistant's settings.
struct AssistantHowItWorksView: View {
    var body: some View {
        ScrollView {
            AssistantLessons()
                .padding(24)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .navigationTitle("How it works")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// Turn on notifications, in the assistant's own words. The system prompt is
/// asked only from this button, never at launch.
struct AssistantNotificationsSection: View {
    let pushModel: PushModel
    let push: PushCenter
    @State private var asking = false

    var body: some View {
        if pushModel.available {
            Section {
                switch push.authorization {
                case .notDetermined:
                    VStack(alignment: .leading, spacing: 8) {
                        Label("Get your brief on this iPhone", systemImage: "bell.badge")
                            .font(.headline)
                        Text(
                            "A notification when your brief arrives or your assistant needs an answer, even when the app is closed."
                        )
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        Button("Turn on notifications") {
                            asking = true
                            Task {
                                await push.requestAuthorization()
                                asking = false
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.accentFill)
                        .disabled(asking)
                        .padding(.top, 4)
                    }
                    .padding(.vertical, 4)
                case .authorized:
                    Label {
                        Text("Notifications are on for this iPhone")
                    } icon: {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(Color.statusSuccess)
                    }
                case .denied:
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Notifications are off for this app")
                        Button("Open notification settings") {
                            if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                                UIApplication.shared.open(url)
                            }
                        }
                    }
                }
            } header: {
                Text("Notifications")
            }
        }
    }
}

/// Scheduled runs are off, which only the web app can change.
struct ScheduledRunsOffLabel: View {
    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 4) {
                Text("Scheduled runs aren't on yet")
                    .font(.headline)
                Text(
                    "Its brief and check-ins are ready, but they won't run until you turn on scheduled runs from your assistant's page in the web app."
                )
                .font(.footnote)
                .foregroundStyle(.secondary)
            }
        } icon: {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(Color.statusWarning)
        }
    }
}

/// Device setup (§8.1): the user made their assistant somewhere else, and this
/// phone still needs something from them. Notifications, the sign-ins its
/// sources need, and what is different here (a brief in another time zone,
/// scheduled runs that are off).
struct AssistantDeviceSetupView: View {
    let setup: AssistantDeviceSetup
    let connectors: ConnectorsModel
    let pushModel: PushModel
    let push: PushCenter
    let done: () -> Void

    var body: some View {
        NavigationStack {
            List {
                Section {
                    VStack(spacing: 10) {
                        AssistantEmoji(emoji: setup.emoji, size: 52)
                        Text("\(setup.name) is on this iPhone")
                            .font(.title2.weight(.semibold))
                            .multilineTextAlignment(.center)
                        Text("Its brief and check-ins post to the Today tab. Reply there, like a text conversation.")
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
                }

                if setup.offersNotifications {
                    AssistantNotificationsSection(pushModel: pushModel, push: push)
                }

                if !setup.signIns.isEmpty {
                    Section {
                        ForEach(connectors.connectors(for: setup.signIns)) { connector in
                            ConnectorRow(model: connectors, connector: connector, showsDisconnect: false)
                        }
                    } header: {
                        Text("Sign in so it can read your sources")
                    } footer: {
                        Text(
                            "You can connect these later: tap your assistant’s name on the Today tab, then Connected accounts."
                        )
                    }
                }

                if setup.scheduledRunsOff {
                    Section {
                        ScheduledRunsOffLabel()
                    }
                }

                if let zone = setup.otherTimeZone {
                    Section {
                        Label {
                            Text("Its brief runs on \(zone) time, where you set it up. Change it on the Schedules tab.")
                                .font(.footnote)
                        } icon: {
                            Image(systemName: "clock")
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .navigationTitle("Your assistant")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done", action: done)
                }
            }
            .connectedAlert(model: connectors)
            .connectorProblemAlert(model: connectors)
        }
    }
}

#Preview("Welcome") {
    NavigationStack {
        AssistantWelcomeView(offer: PreviewData.offer, start: {}, notNow: {})
    }
}

#Preview("Device setup") {
    AssistantDeviceSetupView(
        setup: PreviewData.deviceSetup, connectors: PreviewData.connectors(), pushModel: PreviewData.pushModel(),
        push: PushCenter()
    ) {}
}

#Preview("How it works") {
    NavigationStack {
        AssistantHowItWorksView()
    }
}
