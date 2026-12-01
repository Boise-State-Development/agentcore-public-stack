import Foundation
import Testing

@testable import AgentCoreKit

@Suite("ThreadModels")
struct ThreadModelsTests {
    private static func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    @Test("GET /threads decodes every usable row, and ignores what it doesn't know")
    func threadList() throws {
        let threads = try Self.decode(ThreadList.self, ThreadFixtures.threads).threads
        #expect(threads.map(\.scope) == ["default", "ast-2"])
        #expect(threads[0].title == "Chief of staff")
        #expect(threads[0].currentSessionId == "t-today")
        #expect(threads[0].day == "2026-12-01")
        #expect(threads[0].unread)
        #expect(threads[0].lastPostAt != nil)
        // `unread` before the server sends it: no dot.
        #expect(!threads[1].unread)
        #expect(threads[1].lastPostAt == nil)
    }

    @Test("a post decodes its parts, items and kind; an unknown kind is kept by name")
    func post() throws {
        let page = try Self.decode(MessagesPage.self, ThreadFixtures.todayMessages)
        let posts = page.threadPosts
        #expect(posts.map(\.postId) == ["post-0", "post-1", "post-2", "post-3"])

        let brief = posts[0]
        #expect(brief.kind == .brief)
        #expect(brief.label == "Morning brief")
        #expect(brief.runSessionId == "headless-1")
        #expect(brief.bubbles == ["Good morning. Three meetings today.", "Your draft is due Friday."])
        #expect(brief.deliveredAt != nil)

        let finding = posts[1]
        #expect(finding.kind == .finding)
        // The item without a title is dropped; the rest stay.
        #expect(
            finding.items == [
                ThreadPost.Item(key: "k1", title: "Early-career award", urgency: "soon", notificationId: "n-1")
            ])
        #expect(finding.bubbles == ["Two new calls for proposals match your interests."])
        #expect(finding.deliveredAt == nil)

        #expect(posts[2].kind == .waiting)
        #expect(posts[3].kind == .other("a_new_kind"))
        // No text: its items speak for it.
        #expect(posts[3].bubbles == ["Something new"])
    }

    @Test("a page without threadPosts has none, and a post with no id is skipped")
    func noPosts() throws {
        let page = try Self.decode(
            MessagesPage.self,
            #"{"messages": [], "threadPosts": [{"text": "no id"}, {"postId": "p-1", "text": "kept"}]}"#)
        #expect(page.threadPosts.map(\.postId) == ["p-1"])
        #expect(try Self.decode(MessagesPage.self, #"{"messages": []}"#).threadPosts.isEmpty)
    }

    @Test("the transcript carries the posts from every page")
    func transcriptPosts() throws {
        let page = try Self.decode(MessagesPage.self, ThreadFixtures.todayMessages)
        let transcript = Transcript(pages: [page])
        #expect(transcript.threadPosts.count == 4)
    }

    @Test(
        "a reply quotes the post's first line ahead of the user's words",
        arguments: [
            ("Two new calls.\nThe first closes Friday.", "Which one?", "> Two new calls.\n\nWhich one?"),
            ("## **Budget** email\n\nMore", "Draft a reply", "> Budget email\n\nDraft a reply"),
            ("", "Just this", "Just this"),
        ])
    func reply(quote: String, message: String, expected: String) {
        #expect(ThreadReply.compose(quote: quote, message: message) == expected)
    }

    @Test("no quote sends the message as typed, and a long first line is cut")
    func replyEdges() {
        #expect(ThreadReply.compose(quote: nil, message: "  Hello  ") == "Hello")
        let long = String(repeating: "a", count: 400)
        let line = ThreadReply.firstLine(of: long)
        #expect(line.count == ThreadReply.maxQuoteLength)
        #expect(line.hasSuffix("…"))
    }

    @Test("a thread's day session names its thread and the day before, wherever the server puts them")
    func sessionLink() throws {
        let top = try Self.decode(
            ConversationSettings.self,
            #"{"sessionId": "t-today", "threadScope": "default", "previousSessionId": "t-yesterday", "preferences": {"lastModel": "m"}}"#
        )
        #expect(top.thread == ThreadSessionLink(threadScope: "default", previousSessionId: "t-yesterday"))
        #expect(top.lastModel == "m")

        let nested = try Self.decode(
            ConversationSettings.self,
            #"{"preferences": {"threadScope": "ast-2", "previousSessionId": "t-1"}}"#)
        #expect(nested.thread == ThreadSessionLink(threadScope: "ast-2", previousSessionId: "t-1"))

        let seeded = try Self.decode(
            ConversationSettings.self, #"{"threadScope": "default", "threadSeed": {"previousSessionId": "t-0"}}"#)
        #expect(seeded.thread.previousSessionId == "t-0")

        let ordinary = try Self.decode(ConversationSettings.self, #"{"preferences": {"previousSessionId": ""}}"#)
        #expect(ordinary.thread == ThreadSessionLink())
    }

    @Test("a finding posted to a thread names its post; feedback decodes; other rows have no thread")
    func inboxThreadLink() throws {
        let items = try Self.decode(InboxPage.self, ThreadFixtures.inbox).items
        #expect(items[0].thread == InboxItem.ThreadLink(sessionId: "t-today", postId: "post-1"))
        #expect(items[0].conversationId == "headless-3")
        #expect(items[0].feedback == .useful)
        // Without the thread's ids, as before the thread existed.
        #expect(items[1].thread == nil)
        #expect(items[1].feedback == nil)
        // A waiting row carries no thread, even with the fields.
        #expect(items[2].thread == nil)
    }
}

@Suite("UserText thread blocks")
struct UserTextThreadBlocksTests {
    @Test(
        "the thread's blocks never reach the user's bubble",
        arguments: [
            ("<check_ins>\nPosts\n[{\"text\": \"a \\u003c b\"}]\n</check_ins>\n\nHi there", "Hi there"),
            (
                "<thread_context>\nSeed\n{}\n</thread_context>\n\n<check_ins>\n[]\n</check_ins>\n\nWhat's next?",
                "What's next?"
            ),
            (
                "<member_note>x</member_note>\n<check_ins>\n[]\n</check_ins>\nReply",
                "<member_note>x</member_note>\nReply"
            ),
            ("No blocks here", "No blocks here"),
            ("An unclosed <check_ins> mention", "An unclosed <check_ins> mention"),
        ])
    func strips(stored: String, shown: String) {
        #expect(UserText.withoutThreadBlocks(stored) == shown)
    }

    @Test("a stored user message shows without its blocks, with or without displayText")
    func transcript() throws {
        let page = try JSONDecoder().decode(MessagesPage.self, from: Data(ThreadFixtures.todayMessages.utf8))
        let messages = Transcript(pages: [page]).messages
        #expect(messages[0].items == [.text("Which one fits my schedule?")])
        #expect(messages[1].items == [.text("Thanks")])
    }
}

enum ThreadFixtures {
    static let threads = """
        [{"scope": "default", "title": "Chief of staff", "currentSessionId": "t-today", "day": "2026-12-01",
          "lastPostAt": "2026-12-01T15:00:00+00:00", "unread": true, "somethingNew": {"a": 1}},
         {"scope": "ast-2", "title": "Research office", "currentSessionId": "t-other", "day": "2026-12-01"},
         {"scope": "broken", "title": "No session"}]
        """

    static let todayMessages = """
        {"messages": [
          {"id": "m-0", "role": "user", "createdAt": "2026-12-01T15:10:00Z",
           "content": [{"type": "text", "text": "<check_ins>\\n[]\\n</check_ins>\\n\\nWhich one fits my schedule?"}]},
          {"id": "m-1", "role": "user", "createdAt": "2026-12-01T15:20:00Z",
           "metadata": {"displayText": "<thread_context>\\n{}\\n</thread_context>\\n\\nThanks"},
           "content": [{"type": "text", "text": "ignored"}]}
        ],
         "threadPosts": [
          {"postId": "post-0", "postedAt": "2026-12-01T14:00:00+00:00", "label": "Morning brief", "kind": "brief",
           "runSessionId": "headless-1", "runId": "run-1", "scheduleId": "s-1",
           "text": "Good morning.\\n\\nThree meetings today.",
           "parts": ["Good morning. Three meetings today.", "Your draft is due Friday.", "  "],
           "items": [], "deliveredAt": "2026-12-01T15:10:00+00:00"},
          {"postId": "post-1", "postedAt": "2026-12-01T15:00:00+00:00", "label": "Grant watch", "kind": "finding",
           "runSessionId": "headless-3",
           "text": "Two new calls for proposals match your interests.",
           "items": [{"key": "k1", "title": "Early-career award", "urgency": "soon", "notificationId": "n-1"},
                     {"key": "k2"}]},
          {"postId": "post-2", "postedAt": "2026-12-01T15:30:00+00:00", "kind": "waiting", "runSessionId": "headless-9",
           "text": "Waiting for you: Allow send_email to run?"},
          {"postId": "post-3", "postedAt": "2026-12-01T15:40:00+00:00", "kind": "a_new_kind", "text": "",
           "items": [{"title": "Something new"}]}
         ]}
        """

    static let inbox = """
        {"notifications": [
          {"notificationId": "n-1", "kind": "agent_item", "feedback": "useful",
           "payload": {"sessionId": "headless-3", "label": "Grant watch", "title": "Early-career award",
             "threadSessionId": "t-today", "postId": "post-1"}},
          {"notificationId": "n-2", "kind": "agent_item",
           "payload": {"sessionId": "headless-4", "title": "Teaching grant"}},
          {"notificationId": "n-3", "kind": "agent_needs_approval",
           "payload": {"sessionId": "headless-9", "threadSessionId": "t-today", "postId": "post-2",
             "answerable": true, "prompts": [{"interruptId": "i-1", "kind": "tool_approval"}]}}
        ], "unreadCount": 2}
        """
}
