import AgentCoreKit
import SwiftUI
import UIKit

/// The conversation whose composer sits in the tab bar's accessory, beside the
/// tab bar once it minimizes on scroll (iOS 26.1 and later, on a phone-width
/// screen). A chat on screen puts its model here when it appears and takes it
/// back when it goes; the tab view shows the composer while there is one.
///
/// iOS keeps the accessory under the keyboard, so typing never happens there:
/// a tap on the docked composer starts editing, the chat shows a floating
/// composer that rides on the keyboard, and the accessory steps aside until
/// the keyboard goes.
@MainActor
@Observable
final class ComposerDock {
    private(set) var chat: ChatModel?
    /// The user is typing in the chat's floating composer.
    var isEditing = false

    /// The composer is in the tab bar's accessory right now.
    var showsAccessory: Bool {
        chat != nil && !isEditing
    }

    func show(_ chat: ChatModel) {
        self.chat = chat
    }

    /// Only the chat that is docked can undock itself: on a tab switch the new
    /// tab's chat may appear before the old one disappears.
    func hide(_ chat: ChatModel) {
        guard self.chat === chat else { return }
        self.chat = nil
        isEditing = false
    }
}

extension EnvironmentValues {
    /// Set while the tab view shows the composer, so a chat doesn't draw its own.
    @Entry var composerDock: ComposerDock?
}

extension View {
    /// Docks the composer in the tab view's accessory, and minimizes the tab bar
    /// on scroll, where the system supports both. Elsewhere (iOS 18, an iPad's
    /// regular width) nothing changes and each chat keeps its own composer.
    func dockingComposer(_ dock: ComposerDock, enabled: Bool) -> some View {
        modifier(DockingComposer(dock: dock, enabled: enabled))
    }

    /// Puts this chat's composer in the dock while the chat is on screen.
    func docksComposer(of chat: ChatModel) -> some View {
        modifier(DocksComposer(chat: chat))
    }

    /// Ends editing when the user taps the content, so the keyboard goes away
    /// without having to drag it down. Simultaneous, so links and buttons still work.
    func dismissesKeyboardOnTap() -> some View {
        simultaneousGesture(
            TapGesture().onEnded {
                UIApplication.shared.sendAction(
                    #selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
            })
    }

    /// A soft fade where content scrolls under the floating header and the tab
    /// bar, instead of a hard line, on iOS 26 and later.
    @ViewBuilder
    func softScrollEdges() -> some View {
        if #available(iOS 26.0, *) {
            scrollEdgeEffectStyle(.soft, for: .all)
        } else {
            self
        }
    }
}

private struct DockingComposer: ViewModifier {
    let dock: ComposerDock
    let enabled: Bool

    func body(content: Content) -> some View {
        if #available(iOS 26.1, *), enabled {
            content
                // Apple's choice for content anchored to the bottom, as a chat
                // is: the bar shrinks while the user scrolls up into history
                // and comes back when they reach the newest message.
                .tabBarMinimizeBehavior(.onScrollUp)
                .tabViewBottomAccessory(isEnabled: dock.showsAccessory) {
                    if let chat = dock.chat {
                        DockedComposer(model: chat, dock: dock)
                    }
                }
                .environment(\.composerDock, dock)
        } else {
            content
        }
    }
}

private struct DocksComposer: ViewModifier {
    let chat: ChatModel
    @Environment(\.composerDock) private var dock

    func body(content: Content) -> some View {
        content
            // Here rather than on the composer, which goes away when a picker takes the
            // keyboard. Picking brings it back, with the files on it.
            .attachmentPickers(for: chat.attachments) { dock?.isEditing = true }
            .onAppear { dock?.show(chat) }
            .onDisappear { dock?.hide(chat) }
    }
}

/// The composer as the tab bar's accessory, on the accessory's own glass. It
/// shows the draft and Send or Stop; a tap anywhere else starts editing in the
/// chat's floating composer, which the keyboard doesn't cover.
@available(iOS 26.1, *)
private struct DockedComposer: View {
    let model: ChatModel
    let dock: ComposerDock
    @Environment(\.tabViewBottomAccessoryPlacement) private var placement

    var body: some View {
        HStack(spacing: 4) {
            AttachButton(attachments: model.attachments)
            Button {
                dock.isEditing = true
            } label: {
                Text(model.draft.isEmpty ? placeholder : model.draft)
                    .lineLimit(1)
                    .foregroundStyle(model.draft.isEmpty ? .secondary : .primary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Message")
            .accessibilityValue(model.draft.isEmpty && !model.attachments.isEmpty ? placeholder : model.draft)
            .accessibilityHint("Opens the keyboard")
            ComposerAction(model: model)
                .font(placement == .inline ? .title2 : .title)
        }
        .padding(.leading, 8)
        .padding(.trailing, 6)
    }

    /// Files on a message with no words yet still show that something is waiting to go.
    private var placeholder: String {
        let count = model.attachments.items.count
        return count == 0 ? String(localized: "Message") : String(localized: "Files attached: \(count)")
    }
}

/// Where a chat's composer goes: the classic bar when nothing is docked, or,
/// while the user is typing into a docked chat, a floating composer that rides
/// on the keyboard. Nothing otherwise: the tab bar's accessory shows it.
struct ComposerSlot: View {
    let model: ChatModel
    @Environment(\.composerDock) private var dock

    var body: some View {
        if let dock {
            if dock.isEditing, dock.chat === model {
                FloatingComposer(model: model, dock: dock)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        } else {
            Composer(model: model)
        }
    }
}

/// The composer above the keyboard: a glass capsule, focused as it appears,
/// that hands back to the dock when the keyboard goes.
private struct FloatingComposer: View {
    @Bindable var model: ChatModel
    let dock: ComposerDock
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            AttachmentTray(attachments: model.attachments)
                .padding(.top, 6)
                .padding(.leading, 4)
            HStack(alignment: .bottom, spacing: 4) {
                AttachButton(attachments: model.attachments)
                TextField("Message", text: $model.draft, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.vertical, 8)
                ComposerAction(model: model)
                    .font(.title)
            }
        }
        .padding(.leading, 8)
        .padding(.trailing, 6)
        .padding(.vertical, 4)
        .floatingGlass()
        .padding(.horizontal, 12)
        .padding(.bottom, 8)
        .onAppear { focused = true }
        .onChange(of: focused) { _, isFocused in
            if !isFocused { dock.isEditing = false }
        }
    }
}

extension View {
    /// Liquid Glass on iOS 26 and later, the bar material before it.
    @ViewBuilder
    fileprivate func floatingGlass() -> some View {
        if #available(iOS 26.0, *) {
            glassEffect(.regular.interactive(), in: .rect(cornerRadius: 24))
        } else {
            background(.bar, in: .rect(cornerRadius: 24))
        }
    }
}

/// Send, or Stop while an answer streams.
struct ComposerAction: View {
    let model: ChatModel

    var body: some View {
        if model.isAnswering {
            Button {
                model.stop()
            } label: {
                Image(systemName: "stop.circle.fill")
            }
            .accessibilityLabel("Stop")
        } else {
            Button {
                model.send()
            } label: {
                Image(systemName: "arrow.up.circle.fill")
            }
            .disabled(!model.canSend)
            .accessibilityLabel("Send")
        }
    }
}

/// The user's initial in a circle, for the account button.
struct Monogram: View {
    let user: SessionUser

    var body: some View {
        Text(initial)
            .font(.headline)
            .frame(minWidth: 24)
    }

    private var initial: String {
        let source = user.name ?? user.email ?? user.userId
        return source.first.map { String($0).uppercased() } ?? "?"
    }
}

#Preview("Monogram") {
    Monogram(user: PreviewData.user)
        .padding()
}
