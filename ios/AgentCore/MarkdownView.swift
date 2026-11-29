import AgentCoreKit
import SwiftUI

/// A message's markdown, drawn with SwiftUI. The package parses it
/// (`MarkdownBlock`); this only lays the blocks out. An answer still
/// streaming is drawn on every chunk, so the part that is already settled is
/// kept between draws rather than parsed again (`StreamingMarkdown`).
struct MarkdownView: View {
    let text: String
    @State private var parser = StreamingMarkdown()

    var body: some View {
        MarkdownBlocksView(blocks: parser.blocks(for: text), depth: 0)
            .textSelection(.enabled)
    }
}

/// Blocks one above the other. Lists and quotes hold blocks of their own, so
/// this view nests; `depth` counts the lists it is inside.
struct MarkdownBlocksView: View {
    let blocks: [MarkdownBlock]
    let depth: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                blockView(block)
            }
        }
    }

    @ViewBuilder
    private func blockView(_ block: MarkdownBlock) -> some View {
        switch block {
        case .paragraph(let text):
            Text(text)
        case .heading(let level, let text):
            Text(text)
                .font(level <= 1 ? .title3.bold() : level == 2 ? .headline : .subheadline.bold())
                .accessibilityAddTraits(.isHeader)
        case .list(let list):
            MarkdownListView(list: list, depth: depth)
        case .quote(let blocks):
            MarkdownBlocksView(blocks: blocks, depth: depth)
                .foregroundStyle(.secondary)
                .padding(.leading, 10)
                .overlay(alignment: .leading) {
                    Rectangle().fill(.quaternary).frame(width: 3)
                }
        case .code(let language, let code):
            MarkdownCodeView(language: language, code: code)
        case .table(let table):
            MarkdownTableView(table: table)
        case .rule:
            Divider()
        }
    }
}

struct MarkdownListView: View {
    let list: MarkdownList
    let depth: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(list.items.enumerated()), id: \.offset) { _, item in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    marker(for: item)
                        .foregroundStyle(.secondary)
                    MarkdownBlocksView(blocks: item.blocks, depth: depth + 1)
                }
            }
        }
    }

    @ViewBuilder
    private func marker(for item: MarkdownListItem) -> some View {
        if let task = item.task {
            Image(systemName: task == .done ? "checkmark.square" : "square")
                .accessibilityLabel(task == .done ? "Done" : "Not done")
        } else if let number = item.number {
            Text("\(number).")
                .monospacedDigit()
        } else {
            // A different bullet for each level, as the web app's lists have.
            Text(["•", "◦", "▪"][depth % 3])
        }
    }
}

struct MarkdownCodeView: View {
    let language: String?
    let code: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let language {
                Text(language)
                    .font(.caption.monospaced())
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 10)
                    .padding(.top, 8)
            }
            ScrollView(.horizontal) {
                Text(code)
                    .font(.callout.monospaced())
                    .padding(10)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.fill.tertiary, in: .rect(cornerRadius: 8))
    }
}

/// A table as a grid. Each column is as wide as its longest cell needs, up
/// to a cap past which its cells wrap; a table that fits the screen is
/// stretched to fill it, and a wider one scrolls sideways. Columns get a
/// definite width because `Grid` doesn't wrap text reliably at a width it
/// chooses itself.
struct MarkdownTableView: View {
    let table: MarkdownTable
    @State private var available: CGFloat = 0

    private static let padding: CGFloat = 10
    private static let spacing: CGFloat = 16

    var body: some View {
        ScrollView(.horizontal) {
            grid(widths: columnWidths())
                .padding(Self.padding)
        }
        .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
        .background(.fill.quaternary, in: .rect(cornerRadius: 8))
        .onGeometryChange(for: CGFloat.self) {
            $0.size.width
        } action: {
            available = $0
        }
    }

    /// Roughly a column's longest cell at the callout size, between a
    /// narrowest and widest column.
    private func columnWidths() -> [CGFloat] {
        let ideals = (0..<table.columnCount).map { column -> CGFloat in
            let cells = [table.header[column]] + table.rows.map { $0[column] }
            let longest = cells.map(\.characters.count).max() ?? 0
            return min(max(CGFloat(longest) * 8.5 + 4, 56), 220)
        }
        let room = available - 2 * Self.padding - Self.spacing * CGFloat(max(0, table.columnCount - 1))
        let total = ideals.reduce(0, +)
        guard available > 0, total > 0, total < room else { return ideals }
        return ideals.map { $0 * room / total }
    }

    private func grid(widths: [CGFloat]) -> some View {
        Grid(alignment: .topLeading, horizontalSpacing: Self.spacing, verticalSpacing: 8) {
            GridRow {
                ForEach(0..<table.columnCount, id: \.self) { column in
                    cell(table.header[column], column: column, width: widths[column])
                        .bold()
                }
            }
            Divider()
            ForEach(Array(table.rows.enumerated()), id: \.offset) { index, row in
                GridRow {
                    ForEach(0..<table.columnCount, id: \.self) { column in
                        cell(row[column], column: column, width: widths[column])
                    }
                }
                if index < table.rows.count - 1 {
                    Divider()
                }
            }
        }
        .font(.callout)
    }

    private func cell(_ text: AttributedString, column: Int, width: CGFloat) -> some View {
        Text(text)
            .multilineTextAlignment(textAlignment(column))
            .fixedSize(horizontal: false, vertical: true)
            .frame(width: width, alignment: alignment(column))
    }

    private func alignment(_ column: Int) -> Alignment {
        switch table.alignments[column] {
        case .leading: .leading
        case .center: .center
        case .trailing: .trailing
        }
    }

    private func textAlignment(_ column: Int) -> TextAlignment {
        switch table.alignments[column] {
        case .leading: .leading
        case .center: .center
        case .trailing: .trailing
        }
    }
}

#Preview("Markdown") {
    ScrollView {
        MarkdownView(text: PreviewData.markdownSample)
            .padding()
    }
}
