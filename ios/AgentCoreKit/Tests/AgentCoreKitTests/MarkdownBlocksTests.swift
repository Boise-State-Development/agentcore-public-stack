import Foundation
import Testing

@testable import AgentCoreKit

@Suite("MarkdownBlocks")
struct MarkdownBlocksTests {
    private static func text(_ string: String) -> AttributedString { AttributedString(string) }

    private static func item(
        _ string: String, number: Int? = nil, task: MarkdownListItem.Task? = nil
    )
        -> MarkdownListItem
    {
        MarkdownListItem(number: number, task: task, blocks: [.paragraph(text(string))])
    }

    @Test("splits headings, paragraphs, lists, quotes, rules and code")
    func blocks() {
        let markdown = """
            # Summary

            First line
            second line

            - one
            - two

            > quoted

            ---

            ```swift
            let x = 1
            ```
            """
        #expect(
            MarkdownBlock.parse(markdown) == [
                .heading(level: 1, Self.text("Summary")),
                .paragraph(Self.text("First line\nsecond line")),
                .list(MarkdownList(items: [Self.item("one"), Self.item("two")])),
                .quote([.paragraph(Self.text("quoted"))]),
                .rule,
                .code(language: "swift", "let x = 1"),
            ])
    }

    @Test("a nested list sits inside its item, and an ordered list keeps its numbers")
    func nestedLists() {
        let markdown = """
            3. three
               - inside
            4. four
            """
        let inner = MarkdownList(items: [Self.item("inside")])
        #expect(
            MarkdownBlock.parse(markdown) == [
                .list(
                    MarkdownList(items: [
                        MarkdownListItem(number: 3, task: nil, blocks: [.paragraph(Self.text("three")), .list(inner)]),
                        Self.item("four", number: 4),
                    ]))
            ])
    }

    @Test("task-list items carry their checkbox")
    func taskList() {
        #expect(
            MarkdownBlock.parse("- [ ] book the room\n- [x] send the agenda") == [
                .list(
                    MarkdownList(items: [
                        Self.item("book the room", task: .open),
                        Self.item("send the agenda", task: .done),
                    ]))
            ])
    }

    @Test("a table has its header, rows and each column's alignment")
    func table() throws {
        let markdown = """
            | Day | Room | Seats |
            |:----|:----:|------:|
            | Tue | **A** | 12 |
            | Wed | B |
            """
        guard case .table(let table) = try #require(MarkdownBlock.parse(markdown).first) else {
            Issue.record("expected a table")
            return
        }
        #expect(table.alignments == [.leading, .center, .trailing])
        #expect(table.header.map { String($0.characters) } == ["Day", "Room", "Seats"])
        #expect(table.rows.map { $0.map { String($0.characters) } } == [["Tue", "A", "12"], ["Wed", "B", ""]])
        let bold = table.rows[0][1].runs.first?.inlinePresentationIntent
        #expect(bold == .stronglyEmphasized)
    }

    @Test("a table still streaming in shows its header")
    func tableMidStream() throws {
        guard case .table(let table) = try #require(MarkdownBlock.parse("| Day | Room |\n|---|---|").first) else {
            Issue.record("expected a table")
            return
        }
        #expect(table.columnCount == 2)
        #expect(table.rows.isEmpty)
    }

    @Test("inline markup becomes attributes, so no asterisks or tildes show")
    func inline() throws {
        guard case .paragraph(let text) = try #require(MarkdownBlock.parse("**Two** *ways*, `code` and ~~old~~").first)
        else {
            Issue.record("expected a paragraph")
            return
        }
        #expect(String(text.characters) == "Two ways, code and old")
        let intents = text.runs.map { (String(text[$0.range].characters), $0.inlinePresentationIntent ?? []) }
        #expect(intents.first { $0.0 == "Two" }?.1 == .stronglyEmphasized)
        #expect(intents.first { $0.0 == "ways" }?.1 == .emphasized)
        #expect(intents.first { $0.0 == "code" }?.1 == .code)
        #expect(intents.first { $0.0 == "old" }?.1 == .strikethrough)
    }

    @Test("links are tappable only for web and mail addresses")
    func links() throws {
        let markdown = "[docs](https://example.com/a) [mail](mailto:a@example.com) [x](javascript:alert(1)) [rel](/s/1)"
        guard case .paragraph(let text) = try #require(MarkdownBlock.parse(markdown).first) else {
            Issue.record("expected a paragraph")
            return
        }
        let links = text.runs.compactMap { run in run.link.map { (String(text[run.range].characters), $0) } }
        #expect(links.map(\.0) == ["docs", "mail"])
        #expect(links.map(\.1.absoluteString) == ["https://example.com/a", "mailto:a@example.com"])
    }

    @Test("a bare address is a link, without the punctuation after it")
    func autolink() throws {
        guard
            case .paragraph(let text) = try #require(
                MarkdownBlock.parse("See https://example.com/a_(b). Or (https://example.com/c).").first)
        else {
            Issue.record("expected a paragraph")
            return
        }
        let links = text.runs.compactMap { $0.link?.absoluteString }
        #expect(links == ["https://example.com/a_(b)", "https://example.com/c"])
        #expect(String(text.characters) == "See https://example.com/a_(b). Or (https://example.com/c).")
    }

    @Test("an address inside inline code isn't a link")
    func noLinkInCode() throws {
        guard case .paragraph(let text) = try #require(MarkdownBlock.parse("`https://example.com`").first) else {
            Issue.record("expected a paragraph")
            return
        }
        #expect(text.runs.allSatisfy { $0.link == nil })
    }

    @Test("an image shows its alt text")
    func image() {
        #expect(
            MarkdownBlock.parse("![a chart](https://example.com/c.png)").map {
                if case .paragraph(let text) = $0 { String(text.characters) } else { "" }
            } == ["a chart"])
    }

    @Test("an unclosed fence still shows its code")
    func unclosedFence() {
        #expect(MarkdownBlock.parse("```\nprint(1)") == [.code(language: nil, "print(1)")])
    }

    @Test("a hash with no space is text, not a heading")
    func hashtag() {
        #expect(MarkdownBlock.parse("#general") == [.paragraph(Self.text("#general"))])
    }

    @Test("HTML is shown as written")
    func html() {
        #expect(MarkdownBlock.parse("<div>hi</div>") == [.paragraph(Self.text("<div>hi</div>"))])
    }

    @Test("empty text is no blocks")
    func empty() {
        #expect(MarkdownBlock.parse("  \n\n").isEmpty)
    }
}
