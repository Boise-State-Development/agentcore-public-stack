import SwiftUI

/// The web app's loading dot (`PulsatingLoaderComponent`): an 11pt core that
/// breathes, with a 21pt halo that grows out from behind it and fades. Both
/// keep the web's 1.25 s rhythm and curves, and the core runs 0.4 s ahead of
/// the halo, so the two never pulse together. The colour is the app's tint.
///
/// With Reduce Motion on, the halo goes and the core holds still: the halo is
/// motion and nothing else, so freezing it would leave a stray ring.
struct PulseOrb: View {
    var color: Color = .accentColor
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ScaledMetric(relativeTo: .callout) private var size: CGFloat = 11

    private static let period = 1.25
    /// The halo grows for the first 70% of a cycle and is gone for the rest.
    private static let ringShare = 0.7
    /// `cubic-bezier(0.215, 0.61, 0.355, 1)`, the web's ring curve.
    private static let ringCurve = UnitCurve.bezier(
        startControlPoint: UnitPoint(x: 0.215, y: 0.61), endControlPoint: UnitPoint(x: 0.355, y: 1))
    /// `cubic-bezier(0.455, 0.03, 0.515, 0.955)`, the web's breathing curve.
    private static let coreCurve = UnitCurve.bezier(
        startControlPoint: UnitPoint(x: 0.455, y: 0.03), endControlPoint: UnitPoint(x: 0.515, y: 0.955))
    private static let coreLead = 0.4

    var body: some View {
        Group {
            if reduceMotion {
                core(scale: 1).opacity(0.8)
            } else {
                TimelineView(.animation) { context in
                    let time = context.date.timeIntervalSinceReferenceDate
                    let ring = Self.ring(at: time)
                    core(scale: Self.coreScale(at: time))
                        .background {
                            // Drawn behind the core and outside its frame, as the
                            // web's `inset: -5px` halo is: it never moves the line.
                            Circle()
                                .fill(color)
                                .frame(width: size + 10, height: size + 10)
                                .scaleEffect(ring.scale)
                                .opacity(ring.opacity)
                        }
                }
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }

    private func core(scale: CGFloat) -> some View {
        Circle()
            .fill(color)
            .frame(width: size, height: size)
            .shadow(color: color.opacity(0.45), radius: 5)
            .scaleEffect(scale)
    }

    /// `loader-ring`: scale 0.35 → 1.35 and opacity 0.5 → 0, then hold.
    private static func ring(at time: TimeInterval) -> (scale: CGFloat, opacity: Double) {
        let phase = time.truncatingRemainder(dividingBy: period) / period
        let progress = ringCurve.value(at: min(phase / ringShare, 1))
        return (0.35 + progress, 0.5 * (1 - progress))
    }

    /// `loader-core`: scale 0.8 → 1 → 0.8, eased each way, started 0.4 s in.
    private static func coreScale(at time: TimeInterval) -> CGFloat {
        let phase = (time + coreLead).truncatingRemainder(dividingBy: period) / period
        let half = phase < 0.5 ? phase * 2 : (1 - phase) * 2
        return 0.8 + 0.2 * coreCurve.value(at: half)
    }
}

/// The line under an answer while its turn runs, as the web app draws it: the
/// orb, how long the turn has taken, and what it is doing. "Running" and the
/// tool's own name while a call runs, else "Thinking".
struct LoadingLine: View {
    var runningTool: String?
    var startedAt: Date?

    var body: some View {
        HStack(spacing: 8) {
            PulseOrb()
            separator
            if let startedAt {
                TimelineView(.periodic(from: startedAt, by: 1)) { context in
                    Text(Self.elapsed(from: startedAt, to: context.date))
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                .accessibilityHidden(true)
                separator
            }
            ShimmerText(text: state)
                .id(runningTool)
                .transition(.opacity.combined(with: .offset(y: 3)))
        }
        .animation(.easeOut(duration: 0.3), value: runningTool)
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(Text(state))
        .accessibilityAddTraits(.updatesFrequently)
    }

    private var state: AttributedString {
        guard let runningTool else { return AttributedString(localized: "Thinking…") }
        var name = AttributedString(runningTool.isEmpty ? String(localized: "a tool") : runningTool)
        if !runningTool.isEmpty {
            name.font = .callout.monospaced()
        }
        return AttributedString(localized: "Running \(name)…")
    }

    private var separator: some View {
        Text(verbatim: "•")
            .font(.caption2)
            .foregroundStyle(.tertiary)
            .accessibilityHidden(true)
    }

    private static func elapsed(from start: Date, to now: Date) -> String {
        let seconds = max(0, Int(now.timeIntervalSince(start)))
        return Duration.seconds(seconds).formatted(.units(allowed: [.minutes, .seconds], width: .narrow))
    }
}

/// The web app's shimmer on the loading line's words: a light band sweeping
/// across grey text every 2.2 s. Still with Reduce Motion on.
private struct ShimmerText: View {
    let text: AttributedString
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    private static let period = 2.2

    var body: some View {
        let label = Text(text).font(.callout).lineLimit(1).truncationMode(.middle)
        if reduceMotion {
            label.foregroundStyle(base)
        } else {
            TimelineView(.animation) { context in
                label.foregroundStyle(gradient(at: context.date.timeIntervalSinceReferenceDate))
            }
        }
    }

    /// The web's gray-500 on gray-300, and gray-400 on gray-100 in dark mode.
    private var base: Color {
        colorScheme == .dark
            ? Color(red: 0.612, green: 0.639, blue: 0.686) : Color(red: 0.420, green: 0.447, blue: 0.502)
    }

    private var highlight: Color {
        colorScheme == .dark
            ? Color(red: 0.953, green: 0.957, blue: 0.965) : Color(red: 0.820, green: 0.835, blue: 0.859)
    }

    /// The band's centre crosses from past the right edge to past the left,
    /// eased in and out, as `background-position: 200% → -200%` does.
    private func gradient(at time: TimeInterval) -> LinearGradient {
        let phase = time.truncatingRemainder(dividingBy: Self.period) / Self.period
        let centre = 1.5 - 2 * UnitCurve.easeInOut.value(at: phase)
        return LinearGradient(
            colors: [base, highlight, base],
            startPoint: UnitPoint(x: centre - 0.5, y: 0.5),
            endPoint: UnitPoint(x: centre + 0.5, y: 0.5))
    }
}

#Preview("Loading line") {
    VStack(alignment: .leading, spacing: 16) {
        LoadingLine(startedAt: .now.addingTimeInterval(-7))
        LoadingLine(runningTool: "calendar_list_events", startedAt: .now.addingTimeInterval(-74))
        LoadingLine()
        PulseOrb()
    }
    .padding()
}
