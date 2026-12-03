import SwiftUI

// The app's colours by what they mean, in one place.
//
// Two groups, as on the web (frontend/ai.client/src/branding/README.md, "Using
// colors in components"):
//
// - Brand: the app's tint, `AccentColor` in Assets.xcassets. It is generated
//   from the web's `colors.primary` by
//   frontend/ai.client/scripts/branding/generate-ios-assets.ts, so a fork
//   rebrands the app and the web from one file. Reach it with `.tint` or
//   `.accentColor`, never a literal colour. Don't edit the colour set by hand.
// - Status: fixed meanings that never follow the brand, the web's `state-*`
//   tokens. A red error stays red even for a deployment whose brand is red.
//   They are Apple's system colours rather than copies of the web's values, so
//   they follow dark mode and Increase Contrast the way every other iOS app's do.
//
// Neutrals (backgrounds, separators, secondary text) stay the system's own:
// `.secondary`, `Color(.secondarySystemBackground)` and the like.

extension ShapeStyle where Self == Color {
    /// An error, a failure, something that didn't go through (web: `state-danger`).
    static var statusDanger: Color { .red }

    /// Waiting on the user, or a problem they can fix (web: `state-warning`).
    static var statusWarning: Color { .orange }

    /// Finished as asked (web: `state-success`).
    static var statusSuccess: Color { .green }
}

#Preview("Theme") {
    VStack(alignment: .leading, spacing: 12) {
        Label("Brand tint", systemImage: "circle.fill").foregroundStyle(.tint)
        Label("Danger", systemImage: "xmark.octagon.fill").foregroundStyle(.statusDanger)
        Label("Warning", systemImage: "exclamationmark.bubble.fill").foregroundStyle(.statusWarning)
        Label("Success", systemImage: "checkmark.circle.fill").foregroundStyle(.statusSuccess)
        Button("Prominent") {}.buttonStyle(.borderedProminent)
    }
    .padding()
}
