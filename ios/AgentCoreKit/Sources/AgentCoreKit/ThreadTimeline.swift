import Foundation

/// One thing in a standing thread's timeline: a message, or a watcher's post.
public enum ThreadEntry: Sendable, Equatable, Identifiable {
    case message(TranscriptMessage)
    case post(ThreadPost)

    public var id: String {
        switch self {
        case .message(let message): "m-\(message.id)"
        case .post(let post): "p-\(post.postId)"
        }
    }

    public var date: Date? {
        switch self {
        case .message(let message): message.createdAt
        case .post(let post): post.postedAt
        }
    }

    /// The user's own words, drawn on the right.
    public var isFromUser: Bool {
        if case .message(let message) = self { return message.role == .user }
        return false
    }

    public var post: ThreadPost? {
        if case .post(let post) = self { return post }
        return nil
    }
}

/// Messages that arrive together, drawn under one timestamp, as a messaging app does.
public struct ThreadBurst: Sendable, Equatable, Identifiable {
    public let entries: [ThreadEntry]
    public let isFromUser: Bool
    /// The burst's timestamp: its first dated entry.
    public let time: Date?

    public var id: String { entries.first?.id ?? "empty" }
}

/// One local day of the thread, under its "Today" / "Yesterday" / "Monday" separator.
public struct ThreadDaySection: Sendable, Equatable, Identifiable {
    /// The day's start in the calendar used to build it.
    public let day: Date
    public let name: ThreadDayName
    public let bursts: [ThreadBurst]

    public var id: Date { day }
}

/// How a day's separator reads.
public enum ThreadDayName: Sendable, Equatable {
    case today
    case yesterday
    /// Within the last week: the weekday's name.
    case weekday(Date)
    /// Older: the date.
    case date(Date)
}

/// A standing thread laid out like a text conversation (chief-of-staff-thread.md §5.5).
/// Rotation into day sessions is a storage detail: the timeline is one list,
/// split only by the days the user lives in.
public enum ThreadTimeline {
    /// Messages further apart than this start a new burst with its own time.
    public static let burstGap: TimeInterval = 5 * 60

    /// Messages and posts in time order. An undated message (the one being sent,
    /// and its answer) goes last, and ties keep the order they came in.
    public static func entries(messages: [TranscriptMessage], posts: [ThreadPost]) -> [ThreadEntry] {
        let all = messages.map(ThreadEntry.message) + posts.map(ThreadEntry.post)
        return all.enumerated()
            .sorted { lhs, rhs in
                let left = lhs.element.date ?? .distantFuture
                let right = rhs.element.date ?? .distantFuture
                return left == right ? lhs.offset < rhs.offset : left < right
            }
            .map(\.element)
    }

    /// The entries grouped into days and bursts. An undated entry joins the
    /// last day, or today when there is none.
    public static func sections(
        _ entries: [ThreadEntry],
        calendar: Calendar = .current,
        now: Date = .now
    ) -> [ThreadDaySection] {
        var days: [(day: Date, entries: [ThreadEntry])] = []
        for entry in entries {
            let day = entry.date.map { calendar.startOfDay(for: $0) } ?? days.last?.day ?? calendar.startOfDay(for: now)
            if let last = days.indices.last, days[last].day == day {
                days[last].entries.append(entry)
            } else {
                days.append((day, [entry]))
            }
        }
        return days.map { day in
            ThreadDaySection(
                day: day.day,
                name: dayName(for: day.day, calendar: calendar, now: now),
                bursts: bursts(day.entries)
            )
        }
    }

    /// A post is always a burst of its own, under its label; messages from the
    /// same side within `burstGap` of the one before share a burst.
    static func bursts(_ entries: [ThreadEntry]) -> [ThreadBurst] {
        var bursts: [[ThreadEntry]] = []
        for entry in entries {
            if let previous = bursts.last?.last,
                entry.post == nil, previous.post == nil,
                previous.isFromUser == entry.isFromUser,
                isClose(previous.date, entry.date)
            {
                bursts[bursts.count - 1].append(entry)
            } else {
                bursts.append([entry])
            }
        }
        return bursts.map { entries in
            ThreadBurst(
                entries: entries,
                isFromUser: entries.first?.isFromUser ?? false,
                time: entries.lazy.compactMap(\.date).first
            )
        }
    }

    private static func isClose(_ previous: Date?, _ next: Date?) -> Bool {
        guard let previous, let next else { return true }
        return next.timeIntervalSince(previous) <= burstGap
    }

    public static func dayName(for day: Date, calendar: Calendar = .current, now: Date = .now) -> ThreadDayName {
        let today = calendar.startOfDay(for: now)
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: day), to: today).day ?? 0
        switch days {
        case ...0: return .today
        case 1: return .yesterday
        case 2..<7: return .weekday(day)
        default: return .date(day)
        }
    }
}
