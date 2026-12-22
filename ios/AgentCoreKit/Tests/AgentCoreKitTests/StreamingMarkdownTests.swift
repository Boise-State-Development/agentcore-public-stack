import Foundation
import Testing

@testable import AgentCoreKit

@Suite("StreamingMarkdown")
@MainActor
struct StreamingMarkdownTests {
    /// An answer with every block that could be misread when cut: a loose
    /// list whose items are split by blank lines, a list item with its own
    /// paragraph, a fence holding blank lines and a fake list, a table, a rule.
    static let answer = """
        ## Plan

        First, the rooms.

        - Room A

        - Room B

          It has a projector.

        1. Book it
        2. Send the invite

        ```text
        not a heading

        - not a list
        ```

        | Room | Seats |
        |---|---:|
        | A | 12 |

        ---

        > Rooms go fast.

        Done.
        """

    @Test("every point of a streaming answer reads exactly as a full parse would")
    func matchesFullParse() {
        let streaming = StreamingMarkdown()
        var text = ""
        for character in Self.answer {
            text.append(character)
            #expect(streaming.blocks(for: text) == MarkdownBlock.parse(text), "at: \(text.debugDescription)")
        }
    }

    @Test("the settled part ends at the last blank line before a fresh block")
    func settledEnd() {
        let text = "One.\n\nTwo.\n\nThr"
        #expect(String(text[..<StreamingMarkdown.settledEnd(of: text)]) == "One.\n\n")
    }

    @Test("nothing is settled inside an open fence, before a list item or before an indented line")
    func noSplit() {
        for text in ["```\na\n\nb\n\nc", "- a\n\n- b\n\nx", "- a\n\n  more\n\nx"] {
            let end = StreamingMarkdown.settledEnd(of: text)
            #expect(end == text.startIndex, "in: \(text.debugDescription)")
        }
    }
}
