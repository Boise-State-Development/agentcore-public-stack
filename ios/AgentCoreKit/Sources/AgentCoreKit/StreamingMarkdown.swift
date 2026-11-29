import Foundation

/// Parses an answer that grows at its end, reusing the blocks of the part
/// that can no longer change.
///
/// A streaming answer is drawn again on every chunk, and parsing all of it
/// each time costs more the longer it gets (about 40 ms for a 12k-character
/// answer in a debug build). Everything before the last blank line that ends
/// a block is settled: what follows can't reach back into it. So that part is
/// parsed once, when it grows, and only the tail is parsed per chunk.
///
/// The split is only made where the next block starts fresh: never inside a
/// code fence, before an indented line (a list item's own paragraph), or
/// before a list marker (another item of the same list). Anything else could
/// be read differently with the text after it.
@MainActor
public final class StreamingMarkdown {
    private var settledSource = ""
    private var settledBlocks: [MarkdownBlock] = []

    public init() {}

    public func blocks(for markdown: String) -> [MarkdownBlock] {
        let split = Self.settledEnd(of: markdown)
        let settled = markdown[..<split]
        if settled != settledSource {
            settledSource = String(settled)
            settledBlocks = MarkdownBlock.parse(settledSource)
        }
        let tail = markdown[split...]
        return tail.isEmpty ? settledBlocks : settledBlocks + MarkdownBlock.parse(String(tail))
    }

    /// Where the settled part ends: just after the last blank line, outside a
    /// fence, that is followed by a line starting a new top-level block.
    /// `startIndex` when there is none.
    static func settledEnd(of markdown: String) -> String.Index {
        var split = markdown.startIndex
        var fence: Character?
        var previousBlank = false
        var index = markdown.startIndex

        while index < markdown.endIndex {
            let lineEnd = markdown[index...].firstIndex(of: "\n") ?? markdown.endIndex
            let line = markdown[index..<lineEnd]
            // Only a line that has ended is known; the last one may still grow.
            guard lineEnd < markdown.endIndex else { break }
            let trimmed = line.drop(while: { $0 == " " })
            let indent = line.count - trimmed.count

            if let open = fence {
                if indent < 4, trimmed.hasPrefix(String(repeating: open, count: 3)) {
                    fence = nil
                }
            } else if trimmed.allSatisfy(\.isWhitespace) {
                previousBlank = true
            } else {
                if previousBlank, indent == 0, !startsListItem(trimmed) {
                    split = index
                }
                previousBlank = false
                if indent < 4, let first = trimmed.first, first == "`" || first == "~",
                    trimmed.hasPrefix(String(repeating: first, count: 3))
                {
                    fence = first
                }
            }
            index = markdown.index(after: lineEnd)
        }
        return split
    }

    private static func startsListItem(_ line: Substring) -> Bool {
        if let first = line.first, "-*+".contains(first), line.dropFirst().first?.isWhitespace ?? true {
            return true
        }
        let digits = line.prefix(while: \.isNumber)
        guard !digits.isEmpty, let after = line.dropFirst(digits.count).first else { return false }
        return after == "." || after == ")"
    }
}
