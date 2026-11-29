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
        // The same fence rules as the parser, so a split never lands inside one.
        var fence: MarkdownBlock.Fence?
        var previousBlank = false
        var index = markdown.startIndex

        while index < markdown.endIndex {
            let lineEnd = markdown[index...].firstIndex(of: "\n") ?? markdown.endIndex
            // Only a line that has ended is known; the last one may still grow.
            guard lineEnd < markdown.endIndex else { break }
            let line = String(markdown[index..<lineEnd])
            let indent = MarkdownBlock.indent(of: line)

            if let open = fence {
                if open.isClosed(by: line) { fence = nil }
            } else if MarkdownBlock.isBlank(line) {
                previousBlank = true
            } else {
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if previousBlank, indent == 0, !startsListItem(trimmed) {
                    split = index
                }
                previousBlank = false
                if indent < 4 { fence = MarkdownBlock.Fence(opening: trimmed) }
            }
            index = markdown.index(after: lineEnd)
        }
        return split
    }

    /// Deliberately wider than the parser's list marker (any digits, no space
    /// needed): a line that might start another item is never split before.
    private static func startsListItem(_ line: String) -> Bool {
        if let first = line.first, "-*+".contains(first), line.dropFirst().first?.isWhitespace ?? true {
            return true
        }
        let digits = line.prefix(while: \.isNumber)
        guard !digits.isEmpty, let after = line.dropFirst(digits.count).first else { return false }
        return after == "." || after == ")"
    }
}
