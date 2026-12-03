import Foundation
import Testing

@testable import AgentCoreKit

/// The tool rules the phone shares with the web app: what a turn sends, what a
/// toggle saves, and when connecting's Turn on applies.
@Suite("Tools")
struct ToolsTests {
    nonisolated static let page = """
        {"tools": [
          {"toolId": "gmail", "displayName": "Gmail", "isEnabled": true, "requiresOauthProvider": "google",
           "status": "active", "alwaysOn": false, "serverTools": [], "extra": 1},
          {"toolId": "drive", "displayName": "Drive", "isEnabled": true, "requiresOauthProvider": "google",
           "serverTools": [{"name": "search", "enabled": true}, {"name": "upload", "enabled": false},
                           {"enabled": true}]},
          {"toolId": "kb", "isEnabled": true, "alwaysOn": true, "requiresOauthProvider": ""},
          {"toolId": "old", "isEnabled": false, "status": "deprecated"},
          {"displayName": "No id, so skipped"}
        ], "categories": [], "appRolesApplied": []}
        """

    private static func tools() throws -> [UserTool] {
        try JSONDecoder().decode(UserToolsPage.self, from: Data(page.utf8)).tools
    }

    @Test("decodes leniently: unknown fields ignored, a row or sub-tool without a name skipped")
    func decodes() throws {
        let tools = try Self.tools()
        #expect(tools.map(\.toolId) == ["gmail", "drive", "kb", "old"])
        #expect(
            tools[1].serverTools == [
                ServerTool(name: "search", enabled: true),
                ServerTool(name: "upload", enabled: false),
            ])
        #expect(tools[2].displayName == "kb")
        #expect(tools[2].requiresOauthProvider == nil)
        #expect(tools[2].alwaysOn)
        #expect(tools[3].isRetiring)
    }

    @Test("a turn sends a partly-on server's tools by scoped id, as the web app does")
    func enabledIds() throws {
        #expect(ToolSelection.enabledIds(try Self.tools()) == ["gmail", "drive::search", "kb"])
        let fullyOn = UserTool(
            toolId: "drive", isEnabled: true,
            serverTools: [
                ServerTool(name: "search", enabled: true),
                ServerTool(name: "upload", enabled: true),
            ])
        #expect(ToolSelection.enabledIds([fullyOn]) == ["drive"])
    }

    @Test("a toggle writes the tool and each of its unpinned tools")
    func toggle() {
        let drive = UserTool(
            toolId: "drive",
            serverTools: [
                ServerTool(name: "search", enabled: true, alwaysOn: true),
                ServerTool(name: "upload", enabled: false),
            ])
        #expect(ToolSelection.toggle(drive, on: false) == ["drive": false, "drive::upload": false])
        #expect(ToolSelection.toggle(UserTool(toolId: "gmail"), on: true) == ["gmail": true])
    }

    @Test("Turn on: every tool but pinned and retiring ones, and nothing once the user has one on")
    func turnOn() {
        let gmail = UserTool(toolId: "gmail")
        let calendar = UserTool(toolId: "calendar")
        let pinned = UserTool(toolId: "kb", isEnabled: true, alwaysOn: true)
        let retiring = UserTool(toolId: "old", status: "deprecated")
        #expect(ToolSelection.turnOn([gmail, calendar, pinned, retiring]) == ["gmail": true, "calendar": true])

        let calendarOn = UserTool(toolId: "calendar", isEnabled: true)
        #expect(ToolSelection.turnOn([gmail, calendarOn]).isEmpty)

        let summary = ConnectorToolSummary(tools: [gmail, pinned])
        #expect(summary.onCount == 1)
        #expect(summary.canTurnOn)
        #expect(!ConnectorToolSummary(tools: [pinned, retiring]).canTurnOn)
    }

    @Test("a pinned sub-tool is not the user's choice")
    func pinnedSubTool() {
        let drive = UserTool(
            toolId: "drive", isEnabled: true,
            serverTools: [
                ServerTool(name: "search", enabled: true, alwaysOn: true),
                ServerTool(name: "upload", enabled: false),
            ])
        #expect(!drive.isOnByUser)
        #expect(ToolSelection.turnOn([drive]) == ["drive": true, "drive::upload": true])
    }
}
