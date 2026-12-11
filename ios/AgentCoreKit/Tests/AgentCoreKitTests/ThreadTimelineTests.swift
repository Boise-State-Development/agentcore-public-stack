import Foundation
import Testing

@testable import AgentCoreKit

@Suite("ThreadTimeline")
struct ThreadTimelineTests {
    private static var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/Denver") ?? .gmt
        return calendar
    }

    /// Tuesday 2026-12-01, 16:00 in Denver.
    private static let now = Date(timeIntervalSince1970: 1_796_166_000)

    private static func at(_ minutes: Double, daysAgo: Double = 0) -> Date {
        now.addingTimeInterval(-daysAgo * 86_400 + minutes * 60)
    }

    private static func message(_ id: String, _ role: TranscriptMessage.Role, _ date: Date?) -> TranscriptMessage {
        TranscriptMessage(id: id, role: role, createdAt: date, items: [.text(id)])
    }

    private static func post(_ id: String, _ date: Date?) -> ThreadPost {
        ThreadPost(postId: id, postedAt: date, text: id)
    }

    @Test("posts and messages in time order, with the message being sent last")
    func order() {
        let entries = ThreadTimeline.entries(
            messages: [
                Self.message("m-1", .user, Self.at(-30)),
                Self.message("pending-user", .user, nil),
                Self.message("m-0", .assistant, Self.at(-60)),
            ],
            posts: [Self.post("p-1", Self.at(-45)), Self.post("p-0", Self.at(-90))]
        )
        #expect(entries.map(\.id) == ["p-p-0", "m-m-0", "p-p-1", "m-m-1", "m-pending-user"])
    }

    @Test("a post is a burst of its own; messages from one side close together share one time")
    func bursts() {
        let entries = ThreadTimeline.entries(
            messages: [
                Self.message("u-1", .user, Self.at(-30)),
                Self.message("u-2", .user, Self.at(-29)),
                Self.message("a-1", .assistant, Self.at(-28)),
                Self.message("a-2", .assistant, Self.at(-10)),
                Self.message("live", .assistant, nil),
            ],
            posts: [Self.post("p-1", Self.at(-40)), Self.post("p-2", Self.at(-39))]
        )
        let bursts = ThreadTimeline.bursts(entries)
        #expect(
            bursts.map { $0.entries.map(\.id) } == [
                ["p-p-1"], ["p-p-2"], ["m-u-1", "m-u-2"], ["m-a-1"], ["m-a-2", "m-live"],
            ])
        #expect(bursts.map(\.isFromUser) == [false, false, true, false, false])
        #expect(bursts[2].time == Self.at(-30))
    }

    @Test("days split by the user's calendar, named Today, Yesterday, a weekday, then a date")
    func days() {
        let entries = ThreadTimeline.entries(
            messages: [Self.message("live", .user, nil)],
            posts: [
                Self.post("old", Self.at(0, daysAgo: 10)),
                Self.post("mon", Self.at(0, daysAgo: 1)),
                Self.post("sat", Self.at(0, daysAgo: 3)),
                Self.post("today", Self.at(-5)),
            ]
        )
        let sections = ThreadTimeline.sections(entries, calendar: Self.calendar, now: Self.now)
        #expect(sections.count == 4)
        #expect(sections[0].name == .date(Self.calendar.startOfDay(for: Self.at(0, daysAgo: 10))))
        #expect(sections[1].name == .weekday(Self.calendar.startOfDay(for: Self.at(0, daysAgo: 3))))
        #expect(sections[2].name == .yesterday)
        #expect(sections[3].name == .today)
        // The undated message joins today.
        #expect(sections[3].bursts.flatMap(\.entries).map(\.id) == ["p-today", "m-live"])
    }

    @Test("a thread with only the message being sent is today")
    func onlyPending() {
        let sections = ThreadTimeline.sections(
            [.message(Self.message("pending-user", .user, nil))], calendar: Self.calendar, now: Self.now)
        #expect(sections.map(\.name) == [.today])
    }
}
