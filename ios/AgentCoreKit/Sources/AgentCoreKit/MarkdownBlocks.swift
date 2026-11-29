import Foundation

/// Message markdown as the blocks the app draws.
///
/// The blocks are found by a line parser of our own: CommonMark's headings,
/// lists, quotes, fences and rules, plus GitHub's tables and task lists, the
/// dialect the models write and the web app's `marked` reads. The inline
/// markup inside each block (bold, italics, code, strikethrough, links) is
/// parsed by Foundation's `AttributedString(markdown:)`, so no package is
/// needed.
///
/// It covers what chat answers use, not all of CommonMark: there are no
/// setext headings, indented code blocks or link reference definitions, and
/// HTML shows as written. Half-written markdown, an answer still streaming,
/// always parses: an open fence is a code block to the end, a table without
/// its body is a header. Math and diagrams aren't drawn on the phone; they
/// stay text or code.
public enum MarkdownBlock: Sendable, Equatable {
    case paragraph(AttributedString)
    case heading(level: Int, AttributedString)
    case list(MarkdownList)
    case quote([MarkdownBlock])
    /// `language` is the fence's info string (`swift` in ```` ```swift ````), if any.
    case code(language: String?, String)
    case table(MarkdownTable)
    case rule

    public static func parse(_ markdown: String) -> [MarkdownBlock] {
        let lines = markdown.replacing("\r\n", with: "\n").replacing("\r", with: "\n")
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map(expandingTabs)
        var parser = BlockParser(lines: lines)
        return parser.blocks()
    }
}

public struct MarkdownList: Sendable, Equatable {
    public var items: [MarkdownListItem]
}

public struct MarkdownListItem: Sendable, Equatable {
    public enum Task: Sendable, Equatable {
        case open
        case done
    }

    /// The item's number in an ordered list, `nil` in a bulleted one.
    public var number: Int?
    /// Set on a task-list item (`- [ ]` / `- [x]`).
    public var task: Task?
    public var blocks: [MarkdownBlock]
}

public struct MarkdownTable: Sendable, Equatable {
    public enum Alignment: Sendable, Equatable {
        case leading
        case center
        case trailing
    }

    /// One per column.
    public var alignments: [Alignment]
    public var header: [AttributedString]
    /// Every row has one cell per column.
    public var rows: [[AttributedString]]

    public var columnCount: Int { alignments.count }
}

// MARK: - Blocks

/// Reads blocks from lines, one block at a time. A list item's or a quote's
/// own lines, once their markers and indentation are taken off, are read by
/// a parser of their own, which is how blocks nest.
private struct BlockParser {
    let lines: [String]
    var index = 0

    mutating func blocks() -> [MarkdownBlock] {
        var blocks: [MarkdownBlock] = []
        var paragraph: [String] = []
        func flushParagraph() {
            guard !paragraph.isEmpty else { return }
            blocks.append(.paragraph(MarkdownBlock.inline(paragraph.joined(separator: "\n"))))
            paragraph = []
        }

        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            let indent = MarkdownBlock.indent(of: line)
            if trimmed.isEmpty {
                flushParagraph()
                index += 1
                continue
            }
            if indent < 4 {
                if let fence = MarkdownBlock.Fence(opening: trimmed) {
                    flushParagraph()
                    blocks.append(code(fence, indent: indent))
                    continue
                }
                if let heading = MarkdownBlock.heading(trimmed) {
                    flushParagraph()
                    blocks.append(heading)
                    index += 1
                    continue
                }
                if MarkdownBlock.isRule(trimmed) {
                    flushParagraph()
                    blocks.append(.rule)
                    index += 1
                    continue
                }
                if trimmed.hasPrefix(">") {
                    flushParagraph()
                    blocks.append(quote())
                    continue
                }
                if let marker = ListMarker(line), paragraph.isEmpty || marker.canInterruptParagraph {
                    flushParagraph()
                    blocks.append(.list(list(marker)))
                    continue
                }
            }
            if let table = table() {
                flushParagraph()
                blocks.append(.table(table))
                continue
            }
            paragraph.append(trimmed)
            index += 1
        }
        flushParagraph()
        return blocks
    }

    /// A fenced block, from its opening line to its closing one or the end.
    private mutating func code(_ fence: MarkdownBlock.Fence, indent: Int) -> MarkdownBlock {
        index += 1
        var body: [String] = []
        while index < lines.count {
            let line = lines[index]
            index += 1
            if fence.isClosed(by: line) { break }
            // The fence's own indentation comes off its lines, as CommonMark says.
            body.append(String(line.dropFirst(min(indent, MarkdownBlock.indent(of: line)))))
        }
        return .code(language: fence.language, body.joined(separator: "\n"))
    }

    /// Consecutive `>` lines, and the unmarked lines that carry on a quoted
    /// paragraph (CommonMark's lazy continuation).
    private mutating func quote() -> MarkdownBlock {
        var content: [String] = []
        while index < lines.count {
            let line = lines[index]
            let trimmed = line.drop(while: { $0 == " " })
            if MarkdownBlock.indent(of: line) < 4, trimmed.hasPrefix(">") {
                var rest = trimmed.dropFirst()
                if rest.first == " " { rest = rest.dropFirst() }
                content.append(String(rest))
            } else if let last = content.last, !MarkdownBlock.isBlank(last), !trimmed.isEmpty,
                !MarkdownBlock.startsBlock(line)
            {
                content.append(String(trimmed))
            } else {
                break
            }
            index += 1
        }
        var inner = BlockParser(lines: content)
        return .quote(inner.blocks())
    }

    /// Items for as long as the lines carry on the list `first` started: the
    /// same kind of marker, with only blank lines or the items' own lines between.
    private mutating func list(_ first: ListMarker) -> MarkdownList {
        var items: [MarkdownListItem] = []
        while index < lines.count, let marker = ListMarker(lines[index]), marker.continues(first) {
            items.append(item(marker, number: first.number.map { $0 + items.count }))
        }
        return MarkdownList(items: items)
    }

    private mutating func item(_ marker: ListMarker, number: Int?) -> MarkdownListItem {
        var content = [String(lines[index].dropFirst(marker.contentOffset))]
        index += 1
        var afterBlank = false
        while index < lines.count {
            let line = lines[index]
            let indent = MarkdownBlock.indent(of: line)
            if MarkdownBlock.isBlank(line) {
                content.append("")
                afterBlank = true
                index += 1
                continue
            }
            if indent >= marker.contentOffset {
                content.append(String(line.dropFirst(marker.contentOffset)))
            } else if indent > marker.indent, ListMarker(line) != nil {
                // A nested list indented less than CommonMark asks (two spaces
                // under `1.`): what a reader means, and what the web app shows.
                content.append(String(line.dropFirst(indent)))
            } else if !afterBlank, !MarkdownBlock.startsBlock(line) {
                content.append(String(line.drop(while: { $0 == " " })))
            } else {
                break
            }
            afterBlank = false
            index += 1
        }
        // The blank lines that ended the item sit between items, not in it.
        while content.last?.isEmpty == true { content.removeLast() }

        var task: MarkdownListItem.Task?
        if let head = content.first {
            for (box, state) in [("[ ]", MarkdownListItem.Task.open), ("[x]", .done), ("[X]", .done)]
            where head.hasPrefix(box + " ") {
                task = state
                content[0] = String(head.dropFirst(box.count + 1))
            }
        }
        var inner = BlockParser(lines: content)
        return MarkdownListItem(number: number, task: task, blocks: inner.blocks())
    }

    /// A GitHub table: a header row, a delimiter row with as many cells, then
    /// rows until a blank line or another block. `nil` when the lines here
    /// aren't one, with nothing read.
    private mutating func table() -> MarkdownTable? {
        guard index + 1 < lines.count, lines[index].contains("|"), lines[index + 1].contains("|") else { return nil }
        let header = MarkdownBlock.cells(lines[index])
        let delimiters = MarkdownBlock.cells(lines[index + 1])
        let alignments = delimiters.compactMap(MarkdownBlock.alignment)
        guard !header.isEmpty, header.count == delimiters.count, alignments.count == delimiters.count else {
            return nil
        }
        index += 2
        var rows: [[AttributedString]] = []
        while index < lines.count, !MarkdownBlock.isBlank(lines[index]), !MarkdownBlock.startsBlock(lines[index]) {
            let cells = MarkdownBlock.cells(lines[index])
            rows.append(header.indices.map { $0 < cells.count ? MarkdownBlock.inline(cells[$0]) : AttributedString() })
            index += 1
        }
        return MarkdownTable(alignments: alignments, header: header.map(MarkdownBlock.inline), rows: rows)
    }
}

/// A list item's marker: `-`, `*` or `+`, or a number and `.` or `)`, then a
/// space or the end of the line.
private struct ListMarker {
    var delimiter: Character
    var number: Int?
    var indent: Int
    /// Where the item's text starts; its later lines are indented this far.
    var contentOffset: Int
    var isEmpty: Bool

    init?(_ line: String) {
        indent = MarkdownBlock.indent(of: line)
        let body = line.dropFirst(indent)
        guard indent < 4, !MarkdownBlock.isRule(body.trimmingCharacters(in: .whitespaces)) else { return nil }
        let width: Int
        if let first = body.first, "-*+".contains(first) {
            delimiter = first
            width = 1
        } else {
            let digits = body.prefix(while: { $0.isASCII && $0.isNumber })
            guard (1...9).contains(digits.count), let after = body.dropFirst(digits.count).first,
                after == "." || after == ")"
            else { return nil }
            delimiter = after
            number = Int(digits)
            width = digits.count + 1
        }
        let rest = body.dropFirst(width)
        let spaces = rest.prefix(while: { $0 == " " }).count
        guard spaces > 0 || rest.isEmpty else { return nil }
        isEmpty = rest.allSatisfy { $0 == " " }
        contentOffset = indent + width + (isEmpty || spaces > 4 ? 1 : spaces)
    }

    /// CommonMark lets a list break into a paragraph only when it can't be
    /// mistaken for the paragraph's own text: an item with something in it,
    /// and numbered from 1 (so "in\n2025. we…" stays a sentence).
    var canInterruptParagraph: Bool { !isEmpty && (number == nil || number == 1) }

    func continues(_ first: ListMarker) -> Bool {
        (number == nil) == (first.number == nil) && delimiter == first.delimiter
    }
}

extension MarkdownBlock {
    /// An opening code fence: three or more backticks or tildes, then an
    /// optional language.
    struct Fence {
        var character: Character
        var length: Int
        var language: String?

        init?(opening trimmed: String) {
            guard let first = trimmed.first, first == "`" || first == "~" else { return nil }
            let run = trimmed.prefix(while: { $0 == first }).count
            guard run >= 3 else { return nil }
            let info = trimmed.dropFirst(run).trimmingCharacters(in: .whitespaces)
            // A backtick in the info string means this is inline code, not a fence.
            guard first == "~" || !info.contains("`") else { return nil }
            character = first
            length = run
            language = info.split(separator: " ").first.map(String.init)
        }

        /// The closing fence: at least as long as the opening one, nothing after it.
        func isClosed(by line: String) -> Bool {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            return MarkdownBlock.indent(of: line) < 4 && trimmed.count >= length
                && trimmed.allSatisfy { $0 == character }
        }
    }

    static func indent(of line: some StringProtocol) -> Int {
        line.prefix(while: { $0 == " " }).count
    }

    static func isBlank(_ line: some StringProtocol) -> Bool {
        line.allSatisfy(\.isWhitespace)
    }

    /// Leading tabs as spaces, to the next multiple of four, so indentation
    /// is one count.
    fileprivate static func expandingTabs(_ line: Substring) -> String {
        let leading = line.prefix(while: { $0 == " " || $0 == "\t" })
        guard leading.contains("\t") else { return String(line) }
        let width = leading.reduce(0) { $1 == "\t" ? ($0 / 4 + 1) * 4 : $0 + 1 }
        return String(repeating: " ", count: width) + line.dropFirst(leading.count)
    }

    /// Whether a line starts a block that ends a paragraph-like run of lines
    /// (a lazy continuation, a table's rows).
    fileprivate static func startsBlock(_ line: String) -> Bool {
        guard indent(of: line) < 4 else { return false }
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        return Fence(opening: trimmed) != nil || heading(trimmed) != nil || isRule(trimmed)
            || trimmed.hasPrefix(">") || ListMarker(line) != nil
    }

    fileprivate static func heading(_ trimmed: String) -> MarkdownBlock? {
        let hashes = trimmed.prefix(while: { $0 == "#" }).count
        guard (1...6).contains(hashes) else { return nil }
        let rest = trimmed.dropFirst(hashes)
        guard rest.isEmpty || rest.first == " " else { return nil }
        var text = rest.trimmingCharacters(in: .whitespaces)
        // An optional closing run of #s (`## Plan ##`) isn't part of the text.
        let closing = text.reversed().prefix(while: { $0 == "#" }).count
        if closing > 0, closing == text.count || text.dropLast(closing).last == " " {
            text = String(text.dropLast(closing)).trimmingCharacters(in: .whitespaces)
        }
        return .heading(level: hashes, inline(text))
    }

    fileprivate static func isRule(_ trimmed: String) -> Bool {
        let compact = trimmed.filter { !$0.isWhitespace }
        guard compact.count >= 3, let first = compact.first, "-*_".contains(first) else { return false }
        return compact.allSatisfy { $0 == first }
    }

    /// A table row's cells. Outer pipes are optional; `\|` is a pipe inside a
    /// cell, as GitHub reads it (inside inline code too).
    fileprivate static func cells(_ line: String) -> [String] {
        var text = Substring(line.trimmingCharacters(in: .whitespaces))
        if text.hasPrefix("|") { text = text.dropFirst() }
        if text.hasSuffix("|"), !text.hasSuffix("\\|") { text = text.dropLast() }
        var cells: [String] = []
        var cell = ""
        var escaped = false
        for character in text {
            if escaped {
                if character != "|" { cell.append("\\") }
                cell.append(character)
                escaped = false
            } else if character == "\\" {
                escaped = true
            } else if character == "|" {
                cells.append(cell.trimmingCharacters(in: .whitespaces))
                cell = ""
            } else {
                cell.append(character)
            }
        }
        if escaped { cell.append("\\") }
        cells.append(cell.trimmingCharacters(in: .whitespaces))
        return cells
    }

    /// A delimiter cell (`---`, `:--`, `:-:`, `--:`) as its column's alignment.
    fileprivate static func alignment(_ cell: String) -> MarkdownTable.Alignment? {
        let leading = cell.hasPrefix(":")
        let trailing = cell.count > 1 && cell.hasSuffix(":")
        let dashes = cell.dropFirst(leading ? 1 : 0).dropLast(trailing ? 1 : 0)
        guard !dashes.isEmpty, dashes.allSatisfy({ $0 == "-" }) else { return nil }
        return leading && trailing ? .center : trailing ? .trailing : .leading
    }
}

// MARK: - Inline

extension MarkdownBlock {
    /// Inline markdown as attributed text, or the plain text when it doesn't
    /// parse. Links are kept only when they can be opened safely, an image is
    /// its alt text, and bare addresses become links.
    static func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace,
            failurePolicy: .returnPartiallyParsedIfPossible
        )
        let parsed =
            (try? AttributedString(markdown: escapingAngleBrackets(text), options: options)) ?? AttributedString(text)
        var out = AttributedString()
        for run in parsed.runs {
            var attributes = run.attributes
            if let link = run.link {
                attributes.link = openableURL(link.absoluteString)
            }
            if run.imageURL != nil {
                // The phone loads no remote images; the alt text stands in.
                attributes.imageURL = nil
                attributes.inlinePresentationIntent = (run.inlinePresentationIntent ?? []).union(.emphasized)
            }
            let string = String(parsed[run.range].characters)
            let isCode = run.inlinePresentationIntent?.contains(.code) ?? false
            if attributes.link == nil, !isCode {
                out.append(autolinked(string, attributes: attributes))
            } else {
                out.append(AttributedString(string, attributes: attributes))
            }
        }
        return out
    }

    /// `<` escaped outside code spans. Foundation drops inline HTML and the
    /// phone renders none, so tags show as written instead of vanishing with
    /// what they say. `<https://…>` still links, as a bare address.
    static func escapingAngleBrackets(_ text: String) -> String {
        guard text.contains("<") else { return text }
        var out = ""
        var rest = text[...]
        while let next = rest.firstIndex(where: { $0 == "<" || $0 == "`" || $0 == "\\" }) {
            out += rest[..<next]
            rest = rest[next...]
            switch rest.first {
            case "\\":
                // An escape is copied whole, so `\<` isn't escaped twice.
                out += rest.prefix(2)
                rest = rest.dropFirst(2)
            case "`":
                // A code span runs to the next run of as many backticks, and
                // is copied as is: a backslash inside one is literal.
                let ticks = rest.prefix(while: { $0 == "`" })
                let after = rest[ticks.endIndex...]
                var search = after[...]
                var close: Range<Substring.Index>?
                while let found = search.firstRange(of: ticks) {
                    let run = search[found.lowerBound...].prefix(while: { $0 == "`" })
                    if run.count == ticks.count {
                        close = found
                        break
                    }
                    search = search[run.endIndex...]
                }
                if let close {
                    out += rest[..<close.upperBound]
                    rest = rest[close.upperBound...]
                } else {
                    out += ticks
                    rest = after
                }
            default:
                out += "\\<"
                rest = rest.dropFirst()
            }
        }
        out += rest
        return out
    }

    /// Only web and mail links are tappable. A `javascript:`, `file:` or
    /// relative link is shown as its text.
    static func openableURL(_ destination: String) -> URL? {
        guard let url = URL(string: destination.trimmingCharacters(in: .whitespaces)),
            let scheme = url.scheme?.lowercased(),
            ["http", "https", "mailto"].contains(scheme)
        else { return nil }
        return url
    }

    /// Plain text with its bare `http(s)://` addresses made links, as GitHub's
    /// markdown and the web app do. Trailing punctuation stays text.
    static func autolinked(_ string: String, attributes: AttributeContainer) -> AttributedString {
        var out = AttributedString()
        func plain(_ piece: Substring) {
            guard !piece.isEmpty else { return }
            out.append(AttributedString(piece, attributes: attributes))
        }
        var rest = string[...]
        while let match = rest.firstMatch(of: /https?:\/\/[^\s<>]+/.ignoresCase()) {
            plain(rest[..<match.range.lowerBound])
            var address = rest[match.range]
            while let last = address.last,
                ".,;:!?'\"*_~".contains(last)
                    || (last == ")" && address.count(where: { $0 == ")" }) > address.count(where: { $0 == "(" }))
            {
                address = address.dropLast()
            }
            if let url = openableURL(String(address)) {
                var linked = attributes
                linked.link = url
                out.append(AttributedString(address, attributes: linked))
            } else {
                plain(address)
            }
            rest = rest[address.endIndex...]
        }
        plain(rest)
        return out
    }
}
