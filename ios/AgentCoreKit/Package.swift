// swift-tools-version: 6.2
//
// Everything that is not a view lives here, not in the app target: the app
// shell stays a thin host so contributors rarely touch the Xcode project
// file, and the package's tests run without a simulator UI.
//
// Dependency policy (CLAUDE.md): every package added here is pinned with
// `exact:` and Package.resolved is committed. No ranges.

import PackageDescription

let package = Package(
    name: "AgentCoreKit",
    platforms: [.iOS(.v18)],
    products: [
        .library(name: "AgentCoreKit", targets: ["AgentCoreKit"])
    ],
    dependencies: [
        // Message markdown (CommonMark + GitHub's tables, strikethrough and task
        // lists, via cmark-gfm). Apple's, Apache 2.0.
        .package(url: "https://github.com/swiftlang/swift-markdown.git", exact: "0.9.0"),
        // swift-markdown asks for `from: "0.9.0"`; pinned here so the parser
        // underneath can't move either. The workspace writes no Package.resolved
        // of its own (the app project names no remote package), so the manifest
        // is what holds the graph still.
        .package(url: "https://github.com/swiftlang/swift-cmark.git", exact: "0.9.0"),
    ],
    targets: [
        .target(
            name: "AgentCoreKit",
            dependencies: [
                .product(name: "Markdown", package: "swift-markdown"),
                .product(name: "cmark-gfm", package: "swift-cmark"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "AgentCoreKitTests",
            dependencies: ["AgentCoreKit"],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
    ],
    swiftLanguageModes: [.v6]
)
