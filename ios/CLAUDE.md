# CLAUDE.md — iOS companion app

This adds to the repo-root `CLAUDE.MD` and doesn't replace it. The root file's cross-package contracts, SSE event table, auth rules and git workflow all apply here. This file covers what is specific to `ios/`. `ios/README.md` covers the same ground for people.

## Identity

- SwiftUI app for iPhone and iPad, **iOS 18.0** deployment target (`Config/Base.xcconfig`). Use only APIs available on iOS 18, or guard newer ones with `if #available`.
- **Swift 6.2 toolchain** (`.swift-version`, `swift-tools-version: 6.2`), Swift 6 language mode, `SWIFT_STRICT_CONCURRENCY = complete`, **every warning is an error** in both the app and the package. Xcode 26 or newer; CI builds with Xcode 27.
- **Thin app, fat package.** The app target holds views and app lifecycle only. Models, networking, SSE parsing, auth and anything testable without a UI go in the local `AgentCoreKit` package.
- Bundle id `org.example.agentcore` is a placeholder. A real one comes from the untracked `Config/Local.xcconfig`.
- Status: sign-in works end to end against a deployment (`docs/specs/native-app-auth.md`), and the signed-in app has two tabs: conversations, which the user can read and write in (`ChatModel`, streaming `POST /chat/stream`, Stop), and the inbox, which answers a waiting scheduled run from the phone. A session signed out from the web app's Signed-in apps and terminals card is noticed when the app returns to the foreground (`SessionModel.revalidate`). Push (`docs/specs/push-notifications.md` P.2, P.4): the Inbox offers Turn on notifications when the server sends push, the app registers its APNs token each launch, a tap opens the item, a run waiting on one approval can be approved or declined from the notification after Face ID (`LockScreenAnswer`), and a watcher's finding shows its title on the lock screen through the notification service extension (P.6, `NotificationEnricher`). A third tab, **Today**, is always shown (`docs/specs/chief-of-staff-thread.md` ST.6b): the standing thread as a text conversation across days (`TodayModel`, `ThreadTimeline`), and a tap on a finding posted there opens it at its post. The thread's name in its header opens a menu (`ThreadMenu`): Notes, Assistant settings, Connected accounts, and the other threads. Connected accounts is the access screen (`ConnectorsModel`, `docs/specs/native-app-auth.md` D9), where the user connects and disconnects connectors. **It speaks only of accounts, never tools**: the people it is for don't know a tool from a connector, so connected means their agents can use it, and which tools are on stays on the web. Connecting turns a connector's tools on when none were on (`docs/specs/connector-tool-enablement.md`), and a connector connected with none of its tools on reads as *Connected, turned off* with a **Turn on** button that applies the same rule (`UserTool`, `ToolSelection`). With no thread yet and a personal assistant offered (`GET /assistant`, a 404 read as nothing offered), Today shows **Create a personal assistant** (`docs/specs/personal-assistants.md` §8, §8.1, PA.7 and PA.7b): the onboarding sheet (a welcome with four lessons, then name, about you, Sources, the brief's hour in the phone's zone, then when the first brief arrives, the sign-ins and Turn on notifications), and Assistant settings in the Today header's menu opens the assistant's settings (edit, Add it back, this phone's notifications, How it works, Delete with the memory export first) (`PersonalAssistantModel`, `SourceSelection`). After sign-in the tabs open that onboarding once per phone while an assistant is offered, or **device setup** for an assistant made on the web that still needs something here (notifications, a sign-in, scheduled runs off); the decision is `AssistantOnboarding.prompt`, and what the phone has shown is two booleans in `UserDefaults` per server and hashed user id (`UserDefaultsAssistantOnboardingStore`), never whether the user has an assistant, which is the server's answer. A **Tasks** tab lists `GET /tasks` (`TasksModel`, `docs/specs/chief-of-staff-thread.md` §9.11) and holds the inbox behind its bell; its badge is the inbox's unread count. A **Schedules** tab lists `GET /schedules` (personal, then project), pauses, resumes and deletes, and creates or edits a personal schedule or watcher (`SchedulesModel`, `ScheduleDraft`); the list's additive `features` says whether watch mode and Post to my thread are offered, an edit PATCHes only what changed, and the phone never pins the headless grant, so it shows a banner when `GET /runs/grant` says off. Every composer and task takes photos and files (`AttachmentList`, spec §9.12): put `attachmentPickers(for:)` on a view that stays on screen, never on the composer, which goes away with the keyboard. Next: answering a paused prompt inside a conversation.

## Open source first

This is a public repository. Other organisations clone it and ship **their own** app under their own Apple account, bundle id and deployment. Weigh every design, dependency and default against that: the right answer is one another organisation can adopt by changing configuration, never code.

- **Nothing deployment-specific in the tree.** No hosts, team ids, real bundle ids, tenant or IdP names, App Store Connect keys or provisioning profiles. The server URL is entered by the user (`ServerConfiguration`), later supplied by MDM managed configuration, and never compiled in. Per-build identity lives in `Local.xcconfig`, which is untracked.
- **Branding comes from the web's `brand.config.ts`, never from code here.** `frontend/ai.client/scripts/branding/generate-ios-assets.ts` writes `AccentColor`, `AccentFill`, `Logo`, `AppIcon` (in `Assets.xcassets`) and `Config/Branding.xcconfig` from it, and they are committed so the app builds with Xcode alone. They carry the repo's default brand, as the web app does; a fork changes them by editing `brand.config.ts` and running `npm run prebuild`, and `brand-ios-golden.spec.ts` fails when they drift. Never edit them by hand, and never add a brand colour, logo or name to Swift.
- **Derive, don't hard-code.** The sign-in URL scheme is the bundle id (spec), so it follows `PRODUCT_BUNDLE_IDENTIFIER`. Never write `edu.example.agentcore://` or any literal scheme into code.
- **Example values only** in code, tests, previews and docs: `ai.example.edu`, `user@example.edu`, `ABCDE12345`. Never a real host, user, session id or screenshot of a real deployment.
- **A fresh clone must build and test unsigned in the simulator** with nothing but Xcode. No Apple account, secrets or local file required. Don't add a step that breaks this.
- **Dependencies are a decision for every fork.** Prefer Apple's frameworks. Ask before adding a package. If one is approved, pin it with `exact:`, commit `Package.resolved`, and check its licence is compatible with the repo's (PolyForm Noncommercial 1.0.0). Never add analytics, crash reporting or other SDKs that send data off the device: telemetry is each deployment's choice, and the privacy manifest has to stay truthful.
- **Anything a deployment must configure** for the app (for example `NATIVE_AUTH_REDIRECT_URIS` on app-api) is documented in `docs-site/`, not only here or in a spec.
- **Backend support for the app follows the root feature-flag rules:** a capability a deployment may not want defaults off, and an allowlist that is empty by default counts as the switch.

## Build and test

Always build with `-workspace`, never `-project`. A local package's tests only exist as a workspace member, so `-project` reports "no test bundles available".

```bash
cd ios
xcodebuild test -workspace AgentCore.xcworkspace -scheme AgentCore \
  -destination 'platform=iOS Simulator,name=iPhone 17' CODE_SIGNING_ALLOWED=NO
swift format lint --strict --recursive --parallel AgentCore AgentCoreKit NotificationService
swift format --in-place --recursive AgentCore AgentCoreKit NotificationService
```

- If the session has Xcode's MCP tools or the iOS simulator tool, prefer them for build, test, run and preview. Their output is structured and smaller. The commands above are the fallback, and they are what CI runs.
- CI (`test-ios` in `.github/workflows/tests.yml`) runs only when `ios/**` changes. It lints, then tests on the newest iPhone simulator on the pinned `xcode-27` image. macOS minutes cost about ten times Linux minutes, so don't add iOS steps to other workflows.
- Before calling a change done, run lint and tests, and launch the app in the simulator for anything a user would see.

## Layout

```
ios/
├── AgentCore.xcworkspace/      Open and build this. Holds the project and the package.
├── AgentCore.xcodeproj/        App shell. Synchronized folders, no build settings. Don't edit by hand.
├── AgentCore/                  App target: views and app lifecycle only.
│   ├── AgentCoreApp.swift      @main entry point; builds the live SessionModel.
│   ├── RootView.swift          Switches screens on SessionModel.phase.
│   ├── ServerView.swift        Enter and check the server address.
│   ├── SignInView.swift        Providers and the ASWebAuthenticationSession sheet.
│   ├── SignedInView.swift      The signed-in tabs (Today, Tasks, Schedules; icons only) and the account sheet (notifications on/off, Sign out).
│   ├── ChatView.swift          One conversation to write in: the transcript, the streaming answer, the composer with Send and Stop.
│   ├── ComposerDock.swift      On iOS 26.1+ phones, the open chat's composer in the tab bar's accessory (beside the tab bar, which minimizes while scrolling up), handed to a floating composer above the keyboard while typing; tap-to-dismiss; the account monogram.
│   ├── TodayView.swift         The Today tab: a standing thread as bubbles across days, posts with tapbacks and swipe to reply, a waiting run answered from its post.
│   ├── AssistantSetupView.swift The personal assistant's onboarding sheet (welcome, about you, Sources, brief hour, then Ready with the sign-ins) and the Sources section settings reuses.
│   ├── AssistantOnboardingView.swift The onboarding's welcome and four lessons, device setup for an assistant made elsewhere, and the assistant's notifications section.
│   ├── AssistantSettingsView.swift The assistant's settings: name, about, Sources, schedules with Add it back, notifications, How it works, the update notice, Delete with the memory export.
│   ├── ThreadNotesSheet.swift  The thread's notes, from the Today header: read-only sections, and open loops with swipe-to-done.
│   ├── ConnectorsView.swift    What the agent can reach, opened from the menu in the Today header: connectors grouped by Files and docs, Mail, Calendar, Team chat, with Connect / Disconnect, search, and Turn on for one connected but turned off. No tools.
│   ├── TaskCardView.swift      A thread's task cards under their posts (the proposal, Not now / Start, then the task's state).
│   ├── TaskOfferSheet.swift    A suggested task in full: why, the proposal, where it came from, its instructions, a note and files, Not now / Start.
│   ├── AttachmentViews.swift   The plus button, the photo and file pickers, and the chips for what is attached.
│   ├── TranscriptView.swift    The transcript's pieces (markdown, attached images, attachment chips, prompt cards; no tool calls), and the read-only view the Inbox opens.
│   ├── MarkdownView.swift      Message markdown laid out: paragraphs, lists, quotes, code, tables.
│   ├── TasksView.swift         The Tasks tab: every task (All, Suggested, Scheduled), adding one, Start, done, delete; the bell to the inbox.
│   ├── InboxView.swift         The inbox, behind the Tasks tab's bell: every row kind, Mark all read.
│   ├── InboxReviewView.swift   Answer a waiting run: approvals, questions, forms; then how the run ended.
│   ├── TaskAnswerView.swift    Answer a task card waiting on the user: what each approval would send, Approve / Decline.
│   ├── SchedulesView.swift     The Schedules tab: schedules and watchers with their state and spend; pause, resume, delete.
│   ├── ScheduleFormView.swift  New or edit schedule: prompt, timing, Agent and, where offered, the watcher's settings and budget.
│   ├── PushCenter.swift        The app delegate and what iOS says about push: permission, the token, taps.
│   ├── PreviewData.swift       Example data and a no-network transport for #Preview.
│   ├── ProblemText.swift       SessionModel.Problem in words.
│   ├── AppInfo.swift           Build-time facts (marketing version and display name from Info.plist).
│   ├── Theme.swift             Colours by meaning: the tint and .accentFill for the brand; .statusDanger/.statusWarning/.statusSuccess.
│   ├── BrandLogo.swift         The deployment's logo (Assets.xcassets/Logo), on sign-in and a new conversation.
│   ├── PrivacyInfo.xcprivacy   Privacy manifest (UserDefaults, for the saved server, the notifications switch and the assistant's onboarding record).
│   └── Assets.xcassets/        App icon, accent colour and logo. Generated from the web's brand.config.ts; don't edit.
├── NotificationService/        Notification service extension target: iOS's plumbing only (`NotificationService.swift`) and its privacy manifest. The logic is `NotificationRewrite` / `NotificationEnricher` in the package.
├── AgentCoreKit/               Local Swift package. Most work lands here.
│   ├── Package.swift           iOS 18, Swift 6 mode, warnings as errors, no third-party deps.
│   ├── Sources/AgentCoreKit/   Library code: server validation, PKCE, the client, Keychain store, SessionModel, conversation and transcript models.
│   └── Tests/AgentCoreKitTests/ Swift Testing suites, one file per source file (FooTests.swift).
├── Config/                     All build settings, as xcconfig.
│   ├── Base.xcconfig           Platform, Swift settings, generated Info.plist keys, placeholder identity.
│   ├── Debug/Release.xcconfig  Per-configuration settings (and APS_ENVIRONMENT). Both include Local.xcconfig last.
│   ├── AgentCore.entitlements  aps-environment, Time Sensitive Notifications, the shared Keychain group. No ids.
│   ├── AgentCore-Info.plist    The only custom Info.plist keys (app id, shared Keychain group), merged into the generated one.
│   ├── NotificationService.*   The extension's xcconfig (target level), Info.plist (extension point) and entitlements.
│   ├── Version.xcconfig        Generated from the repo-root VERSION. Don't edit.
│   ├── Branding.xcconfig       The display name, generated from the web's brand.config.ts. Don't edit.
│   └── Local.xcconfig.example  Template for the untracked signing file.
├── .swift-format               Formatter and lint rules (no force unwrap or force try, ordered imports).
└── .swift-version              Minimum toolchain.
```

## Rules

**Project files**
- **Never edit `project.pbxproj` by hand.** Synchronized folders mean a new file under `AgentCore/` is picked up without touching it. If a change seems to need the project file (a new target, a build phase), stop and ask.
- Build settings go in `Config/*.xcconfig`, never in the project. The project's two targets (the app and `NotificationService`) carry no settings of their own: the project level takes `Debug`/`Release.xcconfig`, and the extension's target level takes `NotificationService.xcconfig`. Info.plist keys are `INFOPLIST_KEY_*` lines in `Base.xcconfig`, because the plist is generated; the only Info.plist files hold keys those lines can't express (custom keys, `NSExtension`) and are merged into the generated one.
- Ask before changing the deployment target, entitlements, capabilities or URL types.
- To bump the version, edit the repo-root `VERSION` and run `bash scripts/common/sync-version.sh`. Never edit `MARKETING_VERSION`.

**Swift and SwiftUI**
- `@Observable` with `@State` / `@Bindable`, never `ObservableObject`, `@StateObject` or `@Published`. `NavigationStack` / `NavigationSplitView`, never `NavigationView`.
- Observable UI state is `@MainActor`. Types that cross actors are `Sendable` value types. Use `async`/`await` and actors, not completion handlers, Combine or GCD. No `@unchecked Sendable`, `nonisolated(unsafe)` or `@preconcurrency import` without a comment saying why it is safe.
- No force unwraps, force `try` or implicitly unwrapped optionals (`.swift-format` enforces this). Prefer early exits. Use typed throws for an error domain the caller handles (see `ServerConfigurationError`).
- Tests use **Swift Testing** (`@Suite`, `@Test`, `#expect`, parameterized `arguments:`), not XCTest. Test `AgentCoreKit` code in the package without a UI.
- **Colours by meaning, never literal.** The brand is `.tint` / `.accentColor` for text and icons, and `.accentFill` behind white text: every `.borderedProminent` button gets `.tint(.accentFill)`, because the dark-mode tint is too light for a white label; status is `.statusDanger`, `.statusWarning`, `.statusSuccess` (`Theme.swift`: Apple's system colours in dark mode and their high-contrast shades in light mode, so they pass as text on white; never the brand); neutrals are the system's (`.secondary`, `Color(.secondarySystemBackground)`, materials). Keep SF Pro and Dynamic Type: don't bundle the web's font.
- Every view gets a `#Preview` with example data, so it can be checked with the preview renderer.
- User-facing text goes through String Catalogs (`LOCALIZATION_PREFERS_STRING_CATALOGS`). Support Dynamic Type and give VoiceOver labels to icon-only controls.
- When code first uses a required-reason API (UserDefaults, file timestamps, disk space, …), add its entry to `PrivacyInfo.xcprivacy` in the same PR.
- No `print()`. Use `Logger` from `os` with a subsystem and category. Never log a sealed session value, token, handoff code or message content.

## Talking to the backend

- **The app is a third client of the API and SSE contract**, after the SPA and the terminal client (root `CLAUDE.MD`, Cross-Package Contracts). app-api's route handlers define the shape, and Swift models match them. A renamed or reshaped event breaks all three clients. When the app needs a different shape, change the backend and every client in one PR.
- **Decode leniently.** Ignore unknown JSON fields and skip unknown SSE event names (log each once per turn), as the TUI does, so a new backend event never breaks a shipped app. `tui/src/aps_tui/client/agent_events.py` is a working reference parser.
- **The same rule holds for stored messages.** `GET /sessions/{id}/messages` decodes only what the transcript shows (`MessageWireModels.swift`), through `LenientList` and `lenient(_:forKey:)`, so one element that doesn't decode costs that element, never the screen. An unknown content block type renders as "Not shown in this app", a message that doesn't decode stays as a placeholder, and the replay fields (`toolSummaries`, `handoffs`, …) are ignored by not being declared. Add a field by decoding it the same way, with a fixture test.
- **Answers go out exactly as the web app's cards send them.** `POST /notifications/{id}/respond` takes, per prompt, `"approved"` / `"declined"`, `{answers: {header: {selected, text?}}}` / `{skipped: true}`, or `{action: "accept", content}` / `{action: "decline"}`, never null (`inbox_answer._decision_for`). `InboxAnswers.swift` builds them and checks a form with the server's own rules (`validate_answer`), so the server never refuses what the app sends. Answers are encoded with default keys: a key strategy would rewrite the user's question headers and form field names.
- **Two key spellings.** The `/auth/*` routes answer in snake_case; the `/sessions` routes answer in their Pydantic aliases (camelCase). `AgentCoreClient.decode` takes the key strategy per call.
- **Push carries ids only.** A notification's custom keys are `notificationId`, `kind` and `sessionId`; the app reads everything else over the API (`PushRoute`), including whether a finding was posted to a standing thread (the row's `threadSessionId` / `postId`). Ask for permission only from Turn on notifications, never at launch, and register the token (`PUT /auth/devices/current/push`) only while the server says push is `available`.
- **Errors arrive as assistant messages** (`stream_error`) inside a 200 stream, not as HTTP error codes. Render them in the conversation.
- **A turn sends what the web app's send sends** (`TurnSelectionService`): `enabled_tools` from `GET /tools/` (always sent: absent means every tool the role grants), `enabled_skills` from `GET /skills/`, and the conversation's `lastModel`, `assistantId` (as `rag_assistant_id`) and `selectedPromptId` from `GET /sessions/{id}/metadata`. The tool list and model are in the prompt-cache prefix, so a phone turn that differed would re-write the conversation's cached prefix. No `client_surface` yet: the phone gets the web prompt.
- **Never resend a turn the stream lost.** The server keeps the message and may have run tools, so a dropped connection or a stream without `done` reads the transcript again; it never retries. Stop is `POST /sessions/{id}/interrupt` with `user_stopped`, sent before the stream is closed, and skipped once `done` has come.
- **SSE lines keep their blank lines.** `URLSession.AsyncBytes.lines` drops them, and a blank line ends an event, so `URLSessionTransport.lines(for:)` splits the bytes itself.
- **Auth** (`docs/specs/native-app-auth.md`):
  - The app presents its session as `Authorization: BFF <sealed>`, the same header transport the terminal client uses. Never `Bearer`, which upstream means a Cognito JWT. The app never holds Cognito tokens.
  - Sign-in is the app-bound handoff: `/auth/login?client=native` in an `ASWebAuthenticationSession` (shared with Safari for a provider's button, so SSO carries over; ephemeral for the hosted sign-in, which would otherwise reuse Cognito's session of whoever signed in last; `NativeSignIn.browserSession`), a one-time handoff code, an app-side PKCE verifier, then `POST /auth/native/exchange`. Don't use the terminal's device grant (`/auth/cli/*`): it isn't bound to the device that started it.
  - Call this path **native**, not "device". In this codebase, "device" means the terminal's device grant.
  - Store the sealed value only in the Keychain (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, no iCloud sync). Never in UserDefaults, files, URLs or logs. A `401` means signed out.
  - The item lives in the Keychain access group the app shares with its notification service extension (`SessionKeychainConfiguration`, from the Info.plist). `KeychainSessionStore` moves an older install's item into it on read, copying before it deletes, so the move never signs anyone out. The extension only reads the item; it never writes, moves or deletes it.
  - Connecting a connector finishes its consent in the app (spec D9): `initiate-consent` with `OAuth2CallbackUrl: <server>/connectors/native-callback/<app scheme>` (`ConnectorConsentCallback.uri`), the provider in an `ASWebAuthenticationSession` on Safari's cookies waiting for the app's scheme, app-api's forward to `<app scheme>://oauth-complete`, then `POST /connectors/complete-consent` with the redirect's `session_id`; its `enabled_tool_ids` are the tools connecting turned on. Never send the app's scheme itself as the callback: AgentCore Identity refuses it. Any change to which tools are on bumps `ToolChanges`, and an open conversation re-reads its tools before its next send, never mid-turn (the tool list is in the cached prompt prefix). Status reads send the same header. app-api forwards only to a scheme in `NATIVE_AUTH_REDIRECT_URIS`.
  - Don't invent a new way to present a session. If the app needs something new from the backend, it goes in app-api. Never add routes to inference-api (root file, Inference API boundary).
- **Local development:** `ServerConfiguration` allows `http://` on loopback only, so the simulator can reach a local app-api at `http://localhost:8000`.
