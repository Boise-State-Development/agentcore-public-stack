import Foundation
internal import Markdown

/// Message markdown as the blocks the app draws.
///
/// Apple's `swift-markdown` (cmark-gfm) parses the text: CommonMark plus
/// GitHub's tables, strikethrough and task lists, the dialect the models
/// write and the web app's `marked` reads. The result is turned into
/// value types here, so views never see the parser's tree, and inline
/// markup becomes an `AttributedString` that SwiftUI's `Text` draws
/// (bold, italics, code, strikethrough, links).
///
/// Half-written markdown, an answer still streaming, always parses: an open
/// fence is a code block to the end, a table without its body is a header.
/// Math and diagrams aren't drawn on the phone; they stay text or code.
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
        blocks(Document(parsing: markdown).children)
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

extension MarkdownBlock {
    private static func blocks(_ children: MarkupChildren) -> [MarkdownBlock] {
        children.compactMap(block)
    }

    private static func block(_ markup: any Markup) -> MarkdownBlock? {
        switch markup {
        case let paragraph as Paragraph:
            let text = inline(paragraph.children)
            return text.characters.isEmpty ? nil : .paragraph(text)
        case let heading as Heading:
            return .heading(level: heading.level, inline(heading.children))
        case let list as UnorderedList:
            return .list(MarkdownList(items: list.listItems.map { item($0, number: nil) }))
        case let list as OrderedList:
            let start = Int(list.startIndex)
            return .list(
                MarkdownList(items: list.listItems.enumerated().map { item($1, number: start + $0) }))
        case let quote as BlockQuote:
            return .quote(blocks(quote.children))
        case let code as CodeBlock:
            let language = code.language?.trimmingCharacters(in: .whitespaces)
            return .code(
                language: language?.isEmpty == false ? language : nil,
                code.code.hasSuffix("\n") ? String(code.code.dropLast()) : code.code)
        case let table as Table:
            return .table(Self.table(table))
        case is ThematicBreak:
            return .rule
        case let html as HTMLBlock:
            // Shown as written: the phone renders no HTML.
            let raw = html.rawHTML.trimmingCharacters(in: .newlines)
            return raw.isEmpty ? nil : .paragraph(AttributedString(raw))
        default:
            // Nothing else is parsed with the default options; if a future
            // version adds a block, its source still shows.
            let source = markup.format().trimmingCharacters(in: .whitespacesAndNewlines)
            return source.isEmpty ? nil : .paragraph(AttributedString(source))
        }
    }

    private static func item(_ item: ListItem, number: Int?) -> MarkdownListItem {
        let task: MarkdownListItem.Task? =
            switch item.checkbox {
            case .checked: .done
            case .unchecked: .open
            case nil: nil
            }
        return MarkdownListItem(number: number, task: task, blocks: blocks(item.children))
    }

    private static func table(_ table: Table) -> MarkdownTable {
        let header: [AttributedString] = table.head.cells.map { inline($0.children) }
        let body: [[AttributedString]] = table.body.rows.map { row in row.cells.map { inline($0.children) } }
        let columns = max(table.columnAlignments.count, header.count, body.map(\.count).max() ?? 0)
        let alignments = (0..<columns).map { index -> MarkdownTable.Alignment in
            guard index < table.columnAlignments.count else { return .leading }
            switch table.columnAlignments[index] {
            case .center: return .center
            case .right: return .trailing
            case .left, nil: return .leading
            }
        }
        func padded(_ cells: [AttributedString]) -> [AttributedString] {
            Array(cells.prefix(columns)) + Array(repeating: AttributedString(), count: max(0, columns - cells.count))
        }
        return MarkdownTable(alignments: alignments, header: padded(header), rows: body.map(padded))
    }
}

// MARK: - Inline

extension MarkdownBlock {
    /// Inline markup as attributed text.
    static func inline(_ children: MarkupChildren) -> AttributedString {
        var text = AttributedString()
        for child in children {
            append(child, intent: [], link: nil, to: &text)
        }
        return text
    }

    private static func append(
        _ markup: any Markup,
        intent: InlinePresentationIntent,
        link: URL?,
        to text: inout AttributedString
    ) {
        func children(_ intent: InlinePresentationIntent, _ link: URL?) {
            for child in markup.children {
                append(child, intent: intent, link: link, to: &text)
            }
        }
        func run(_ string: String, _ extra: InlinePresentationIntent = []) {
            var piece = AttributedString(string)
            let all = intent.union(extra)
            if !all.isEmpty { piece.inlinePresentationIntent = all }
            if let link { piece.link = link }
            text.append(piece)
        }

        switch markup {
        case let plain as Markdown.Text:
            if link == nil, !intent.contains(.code) {
                text.append(autolinked(plain.string, intent: intent))
            } else {
                run(plain.string)
            }
        case let code as InlineCode:
            run(code.code, .code)
        case is SoftBreak, is LineBreak:
            // A model's single newline is a line break in chat, as before.
            run("\n")
        case let html as InlineHTML:
            run(html.rawHTML)
        case is Emphasis:
            children(intent.union(.emphasized), link)
        case is Strong:
            children(intent.union(.stronglyEmphasized), link)
        case is Strikethrough:
            children(intent.union(.strikethrough), link)
        case let anchor as Link:
            children(intent, link ?? anchor.destination.flatMap(openableURL))
        case let image as Image:
            // The phone loads no remote images; the alt text stands in.
            let alt = image.plainText
            run(alt.isEmpty ? String(localized: "Image") : alt, .emphasized)
        default:
            if markup.childCount > 0 {
                children(intent, link)
            } else {
                run(markup.format())
            }
        }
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
    static func autolinked(_ string: String, intent: InlinePresentationIntent) -> AttributedString {
        var out = AttributedString()
        func plain(_ piece: Substring) {
            guard !piece.isEmpty else { return }
            var run = AttributedString(piece)
            if !intent.isEmpty { run.inlinePresentationIntent = intent }
            out.append(run)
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
                var run = AttributedString(address)
                if !intent.isEmpty { run.inlinePresentationIntent = intent }
                run.link = url
                out.append(run)
            } else {
                plain(address)
            }
            rest = rest[address.endIndex...]
        }
        plain(rest)
        return out
    }
}
