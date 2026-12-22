import Foundation
import Testing

@testable import AgentCoreKit

@Suite("ChatRequest")
struct ChatRequestTests {
    private static func json(_ request: ChatTurnRequest) throws -> [String: Any] {
        let data = try JSONEncoder().encode(request)
        return try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    @Test("the web app's field names, and unset fields left out")
    func fields() throws {
        let body = try Self.json(
            ChatTurnRequest(
                sessionId: "s-1", message: "Hi",
                selection: TurnSelection(
                    enabledTools: ["web_search"], enabledSkills: ["deck-maker"], modelId: "example.model-v1",
                    selectedPromptId: "concise")))
        #expect(body["session_id"] as? String == "s-1")
        #expect(body["message"] as? String == "Hi")
        #expect(body["model_id"] as? String == "example.model-v1")
        #expect(body["enabled_tools"] as? [String] == ["web_search"])
        #expect(body["enabled_skills"] as? [String] == ["deck-maker"])
        #expect(body["selected_prompt_id"] as? String == "concise")
        #expect(body["rag_assistant_id"] == nil)
        #expect(body["client_surface"] == nil)

        let plain = try Self.json(
            ChatTurnRequest(sessionId: "s-2", message: "Hi", selection: TurnSelection(enabledTools: [])))
        #expect(Set(plain.keys) == ["session_id", "message", "enabled_tools"])
        // An empty list means "no tools", unlike a missing one: always sent.
        #expect(plain["enabled_tools"] as? [String] == [])
    }

    @Test("an Agent's conversation sends the Agent, and never a mode")
    func agent() throws {
        let body = try Self.json(
            ChatTurnRequest(
                sessionId: "s-1", message: "Hi",
                selection: TurnSelection(enabledTools: [], assistantId: "agent-1", selectedPromptId: "concise")))
        #expect(body["rag_assistant_id"] as? String == "agent-1")
        #expect(body["assistant_id"] == nil)
        #expect(body["selected_prompt_id"] == nil)
    }

    @Test(
        "the web app's address drops a trailing /api",
        arguments: [
            ("https://ai.example.edu/api", "https://ai.example.edu/s/c-1"),
            ("https://ai.example.edu", "https://ai.example.edu/s/c-1"),
            ("https://example.edu/chat/api", "https://example.edu/chat/s/c-1"),
        ])
    func webURL(base: String, expected: String) throws {
        let server = try ServerConfiguration(validating: base)
        #expect(server.webURL(forConversation: "c-1")?.absoluteString == expected)
    }

    @Test("tools, skills and settings decode leniently")
    func wire() throws {
        let decoder = JSONDecoder()
        #expect(
            try decoder.decode(UserToolsPage.self, from: Data(ChatFixtures.tools.utf8)).enabledIds
                == ["web_search", "read_calendar"])
        #expect(
            try decoder.decode(UserSkillsPage.self, from: Data(ChatFixtures.skills.utf8)).enabledIds == ["deck-maker"])
        #expect(
            try decoder.decode(ConversationSettings.self, from: Data(ChatFixtures.metadata.utf8))
                == ConversationSettings(lastModel: "example.model-v1", selectedPromptId: "concise"))
        #expect(
            try decoder.decode(ConversationSettings.self, from: Data(#"{"sessionId": "x"}"#.utf8))
                == ConversationSettings())
    }
}
