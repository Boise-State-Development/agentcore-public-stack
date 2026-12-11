import SwiftUI

/// The deployment's logo, light or dark with the appearance, where the web app
/// shows it: on sign-in and at the top of a new conversation. The images are
/// `Logo` in Assets.xcassets, generated from the web's `logo.light` /
/// `logo.dark` (frontend/ai.client/scripts/branding/generate-ios-assets.ts).
///
/// Decorative: it sits beside words that say where the user is, so VoiceOver
/// skips it.
struct BrandLogo: View {
    @ScaledMetric private var side: CGFloat

    init(side: CGFloat = 64) {
        _side = ScaledMetric(wrappedValue: side, relativeTo: .largeTitle)
    }

    var body: some View {
        Image("Logo")
            .resizable()
            .scaledToFit()
            .frame(width: side, height: side)
            .accessibilityHidden(true)
    }
}

#Preview("Brand logo") {
    HStack(spacing: 24) {
        BrandLogo()
        BrandLogo(side: 36)
    }
    .padding()
}
