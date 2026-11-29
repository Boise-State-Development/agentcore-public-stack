import SwiftUI

/// The open-source code the app ships, with each licence in full. Their
/// licences ask that a binary carry their notices; an organisation shipping its
/// own build of this app inherits that, so the screen is part of the app, not
/// a deployment's choice. The texts are `Licenses/*.txt`, copied from each
/// package's checkout at the version `AgentCoreKit/Package.swift` pins.
struct LicensesView: View {
    struct Component: Identifiable {
        let name: String
        let licence: String
        let file: String
        var id: String { file }
    }

    static let components = [
        Component(name: "swift-markdown", licence: "Apache License 2.0", file: "swift-markdown"),
        Component(name: "swift-cmark (cmark-gfm)", licence: "BSD 2-Clause and MIT", file: "swift-cmark"),
    ]

    var body: some View {
        List(Self.components) { component in
            NavigationLink {
                LicenceText(title: component.name, file: component.file)
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(component.name)
                    Text(component.licence)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .navigationTitle("Open-source licences")
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct LicenceText: View {
    let title: String
    let file: String

    var body: some View {
        ScrollView {
            Text(text)
                .font(.footnote.monospaced())
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding()
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }

    private var text: String {
        Bundle.main.url(forResource: file, withExtension: "txt")
            .flatMap { try? String(contentsOf: $0, encoding: .utf8) }
            ?? String(localized: "This licence wasn't found in the app.")
    }
}

#Preview {
    NavigationStack {
        LicensesView()
    }
}
