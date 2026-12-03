import SwiftUI
import UIKit

// The app's colours by what they mean, in one place.
//
// Two groups, as on the web (frontend/ai.client/src/branding/README.md, "Using
// colors in components"):
//
// - Brand: the app's tint, `AccentColor` in Assets.xcassets, and `AccentFill`
//   for filled controls. Both are generated from the web's `colors.primary` by
//   frontend/ai.client/scripts/branding/generate-ios-assets.ts, so a fork
//   rebrands the app and the web from one file. Don't edit them by hand.
//   - The tint (`.tint`, `.accentColor`) is for brand-coloured text, icons and
//     marks on the page. In dark mode it is lighter, so it reads on black.
//   - `.accentFill` is for anything filled with the brand under white text: a
//     `.borderedProminent` button (`.tint(.accentFill)` on it), a bubble, a
//     badge. It is the light-mode shade in both modes, because the dark-mode
//     tint is too light to carry white text (no shade can do both).
// - Status: fixed meanings that never follow the brand, the web's `state-*`
//   tokens. A red error stays red even for a deployment whose brand is red.
//   In dark mode they are Apple's system colours. In light mode they are
//   Apple's own high-contrast shades of them, because the standard ones are too
//   light for text on white (orange measures 2.2:1, red 3.6:1); these clear
//   WCAG AA (4.5:1) on white, as text and on their own 10% tint.
//
// Neutrals (backgrounds, separators, secondary text) stay the system's own:
// `.secondary`, `Color(.secondarySystemBackground)` and the like.

extension ShapeStyle where Self == Color {
    /// Behind white text: filled buttons, bubbles, badges. The same in light and dark mode.
    static var accentFill: Color { Color("AccentFill") }

    /// An error, a failure, something that didn't go through (web: `state-danger`).
    static var statusDanger: Color { Color(uiColor: UIColor { $0.isDark ? .systemRed : .dangerOnLight }) }

    /// Waiting on the user, or a problem they can fix (web: `state-warning`).
    static var statusWarning: Color { Color(uiColor: UIColor { $0.isDark ? .systemOrange : .warningOnLight }) }

    /// Finished as asked (web: `state-success`). Used for icons only, which need 3:1.
    static var statusSuccess: Color { Color(uiColor: UIColor { $0.isDark ? .systemGreen : .successOnLight }) }
}

/// Apple's high-contrast shades of the system colours, for light mode.
extension UIColor {
    /// #D70015, 5.4:1 on white.
    fileprivate static var dangerOnLight: UIColor { .init(red: 215 / 255, green: 0, blue: 21 / 255, alpha: 1) }

    /// #C93400, 5.3:1 on white.
    fileprivate static var warningOnLight: UIColor { .init(red: 201 / 255, green: 52 / 255, blue: 0, alpha: 1) }

    /// #248A3D, 4.4:1 on white.
    fileprivate static var successOnLight: UIColor { .init(red: 36 / 255, green: 138 / 255, blue: 61 / 255, alpha: 1) }
}

extension UITraitCollection {
    fileprivate var isDark: Bool { userInterfaceStyle == .dark }
}

#Preview("Theme") {
    VStack(alignment: .leading, spacing: 12) {
        Label("Brand tint", systemImage: "circle.fill").foregroundStyle(.tint)
        Label("Danger", systemImage: "xmark.octagon.fill").foregroundStyle(.statusDanger)
        Label("Warning", systemImage: "exclamationmark.bubble.fill").foregroundStyle(.statusWarning)
        Label("Success", systemImage: "checkmark.circle.fill").foregroundStyle(.statusSuccess)
        Button("Filled") {}.buttonStyle(.borderedProminent).tint(.accentFill)
    }
    .padding()
}
