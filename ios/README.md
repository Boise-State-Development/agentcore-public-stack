# AgentCore iOS

A native iOS companion app for the AgentCore platform. Same models, same
RBAC, same quotas and the same cost tracking as the web app, on a phone.

## What it does today

Sign-in, your conversations (to read and to write in), your tasks, your inbox
and your schedules:

- **Choose a server.** The user enters the deployment's app-api address. It
  is checked (`https` anywhere, `http` only on loopback) and must answer
  `GET /auth/providers` before it is kept.
- **Sign in** in the system sheet (`ASWebAuthenticationSession`, shared with
  Safari), straight to the organisation's identity provider when the
  deployment has one (Other sign-in options opens a private sheet, so it
  always offers a choice of account), then exchange a one-time handoff code plus a PKCE
  verifier for a session. The session goes in the Keychain (this device only,
  after first unlock) and is sent as `Authorization: BFF <sealed>`.
- **Stay signed in** across launches, checked with `GET /auth/session`. An
  expired session goes back to sign-in with a note. Being offline keeps the
  session and offers Try again.
- **Sign out**, dropping the local copy first and then telling the server.
  The phone can also be signed out from the web app (Settings → Profile →
  Signed-in apps and terminals) or by an admin; the app notices when it
  returns to the foreground and goes back to sign-in.
- **Conversations**, newest first, a page at a time (`GET /sessions`), with
  the unread dot a scheduled run leaves and a "Waiting for your answer" line
  on a conversation paused on a prompt. Pull to refresh.
- **Read a conversation** (`GET /sessions/{id}/messages`, every page): the
  text as markdown (GitHub's flavour: tables, task lists, strikethrough;
  math and diagrams stay text, the web app draws them), each tool call as
  one line saying whether it finished, images as pictures and other attachments as labelled chips, and a
  paused prompt (an approval, a question, a form, a sign-in) as a card that
  says it is waiting, with **Open in the web app** to answer it there.
  Anything newer than the app (a content type it doesn't know) shows as
  "Not shown in this app" rather than failing. Side by side on iPad, pushed
  on iPhone.
- **Chat** (`POST /chat/stream`): write in a conversation, or start a new one
  from the compose button. The answer streams in as it is written: text, one
  line per tool call that turns from Running to Done or Failed, a server error
  shown as the answer, and a paused prompt as its card. It sends what the web
  app sends: your tools and skills as you set them, and the conversation's own
  model, Agent and conversation mode, so a conversation continued on the
  phone runs, and is billed, the same as on the web. **Stop** cancels the turn
  as the web app's Stop does (`POST /sessions/{id}/interrupt`). Once a turn
  ends the transcript is read again, so what stays on screen is what the
  server kept. A dropped connection, including the app being in the
  background too long, never resends the message: the app says so and shows
  the answer when the server has it. Attach photos and files with the plus
  button, up to the server's own limits (`GET /files/limits`); a photo is sent
  without where it was taken. Not yet: connected file sources such as Google
  Drive, choosing a model or an Agent, and `@`-mentions.
- **Tasks** (`GET /tasks`): what your agents have suggested, are working on and
  have finished, across your threads. Start a suggestion, add a task of your
  own (it starts right away), mark one done or delete it. Your schedules are
  listed there too. It needs `STANDING_THREADS_ENABLED` and `HANDOFFS_ENABLED`
  on the deployment.
- **Inbox** (`GET /notifications`), behind the bell on the Tasks tab, whose
  badge counts what is unread: a
  scheduled run waiting on you, a watcher's finding, a handoff that finished,
  a project or quota update. Opening one marks it read.
- **Answer a waiting run from the phone**: approve or decline a tool (with
  what it will send), answer the agent's questions, or fill in a connected
  service's form. Every answer goes in one request
  (`POST /notifications/{id}/respond`), then the app follows the run
  (`GET /runs/{id}`) and says how it ended. A sign-in or an account
  connection still needs the web app. The server half is the deployment's
  `PROACTIVE_RUNS_ENABLED`; without it, the app opens the conversation instead.
- **Notifications** (`docs/specs/push-notifications.md`): when the server
  sends push (`GET /auth/devices/current/push` says `available`), the Inbox
  offers **Turn on notifications**, the only place the app asks. Once allowed,
  the app registers its APNs token on every launch (`PUT
  /auth/devices/current/push`, with `sandbox` from a Debug build and
  `production` from a Release one). A tap opens the item's review, or its
  conversation; the icon badge is the inbox's unread count. A notification
  carries only ids and the schedule's name, and the app reads the rest over
  the signed-in API. Signing the phone out stops them, and so does the
  **On this phone** toggle in the account sheet, which removes the phone's
  token from the server and is remembered across launches.
- **A finding's title on the lock screen.** A watcher's notification arrives
  as "*label* — Found something new"; the app's notification service extension
  reads that one row (`GET /notifications/{id}`, which marks nothing read) as
  the signed-in user and shows the finding's title instead, so the title never
  passes through Apple. It shares the app's sign-in through a Keychain access
  group; when it can't read the row (signed out, offline, a phone not unlocked
  since it restarted, or 20 seconds without an answer) the original text shows.
- **Approve or Decline from the notification** when a run waits on a single
  tool approval: long-press, unlock with Face ID or the passcode, and the app
  sends the same answer the Inbox would, in the background. It says so only
  when it didn't go through: already answered, expired, signed out, or
  scheduled runs turned off.
- **Schedules** (`GET /schedules`): your schedules and watchers, with how
  often each runs, when it runs next, why it stopped, and today's spend
  against its budget. Pause, resume or delete one (swipe, or press and hold),
  and create or edit a personal one: the prompt, when it runs, its Agent and,
  where the deployment has watchers (`PROACTIVE_RUNS_ENABLED`), watch mode,
  standing instructions, a morning brief, a daily budget and, with standing
  threads, Post to my thread. The form checks what the server checks, and an
  edit sends only what changed, so a tool list or model set on the web stays.
  A project's schedule can be paused or deleted here and changed in its
  project. The phone can't turn scheduled runs on for an account (only a
  browser session can, by design); when they are off the tab says so.

The design is `docs/specs/native-app-auth.md`. The server half
(`client=native` on `/auth/login` and `POST /auth/native/exchange`) is in
app-api, off until a deployment lists the app's redirect address in
`NATIVE_AUTH_REDIRECT_URIS`. A server that has not answers the exchange with a
404, which the app reports as "doesn't support signing in from the app yet".

Next up: answering a paused prompt in a conversation from the phone.

### Trying sign-in

The app's redirect address is its bundle id, lowercased, as a scheme:
`<bundle id>://auth/callback`. A fresh clone's placeholder bundle id gives
`org.example.agentcore://auth/callback`; a build with your own bundle id in
`Local.xcconfig` needs that address added to the deployment's
`NATIVE_AUTH_REDIRECT_URIS` (`CDK_NATIVE_AUTH_REDIRECT_URIS` in the GitHub
environment) before it can sign in.

- **Notifications on a real phone or simulator** need your own team and bundle
  id in `Local.xcconfig`, and a deployment with push set up
  (docs-site: Configuration → Push notifications). A build without a team has
  no APNs token, so it never offers notifications. To try a tap without a
  server, drop a `.apns` file with `notificationId`, `kind` and `sessionId`
  keys on the simulator, or run `xcrun simctl push booted <bundle id> file.apns`.
- **The notification service extension** (`NotificationService/`) is a second
  target with its own bundle id, the app's plus `.NotificationService`. With
  automatic signing, Xcode registers it the first time you build with your team
  (`-allowProvisioningUpdates` from the command line). The app and the extension
  share the Keychain group `$(AppIdentifierPrefix)$(AGENTCORE_KEYCHAIN_GROUP)`;
  `AGENTCORE_KEYCHAIN_GROUP` defaults to your bundle id plus `.shared`, and you
  can set your own in `Local.xcconfig`. An app updated from a build without the
  group moves its saved sign-in into it the first time it opens, so nobody is
  signed out.
- Build **with** simulator signing (the default). `CODE_SIGNING_ALLOWED=NO`
  builds an app with no entitlements, and the Keychain then refuses to store
  the session (`-34018`), which the app reports as "Couldn't save your
  sign-in".
- Against a local stack on loopback (`http://localhost:<port>/api`), iOS logs
  that `ASWebAuthenticationSession` support for `http` is deprecated. It works
  today for loopback only; a local stack behind `https` avoids it.

## Requirements

- macOS with **Xcode 26 or newer** (the package is `swift-tools-version: 6.2`).
  The repo is currently built with Xcode 27.
- No Apple developer account for the simulator or for CI.

## Build and test

```bash
cd ios
xcodebuild test \
  -workspace AgentCore.xcworkspace \
  -scheme AgentCore \
  -destination 'platform=iOS Simulator,name=iPhone 17' \
  CODE_SIGNING_ALLOWED=NO
```

Or open `AgentCore.xcworkspace` in Xcode and press ⌘U. The scheme's test action
runs the `AgentCoreKit` package tests (Swift Testing). Always the workspace,
not the project: a local package's tests are only testable when the package is
a workspace member, so `-project` reports "no test bundles available".

Format and lint with the `swift format` that ships inside Xcode; nothing to
install:

```bash
cd ios
swift format lint --strict --recursive --parallel AgentCore AgentCoreKit NotificationService
swift format --in-place --recursive AgentCore AgentCoreKit NotificationService
```

## Layout

```
ios/
├── AgentCore.xcworkspace/    Open this. Holds the project and the package.
├── AgentCore.xcodeproj/      Thin app shell. Synchronized folders, so adding a
│                             file does not touch project.pbxproj.
├── AgentCore/                App target: SwiftUI views, assets, privacy manifest.
├── NotificationService/      Notification service extension: a finding's title
│                             on the lock screen (logic in the package).
├── AgentCoreKit/             Local Swift package: everything that is not a view,
│   ├── Sources/              with its own test target. Most work lands here.
│   └── Tests/
├── Config/                   All build settings, as xcconfig (see below).
├── .swift-format             Formatter and lint rules.
└── .swift-version            Minimum toolchain.
```

The project file carries **no build settings**. Everything is in `Config/`:

| File | Holds | Tracked |
|---|---|---|
| `Base.xcconfig` | Platform, Swift 6 language mode, complete concurrency checking, warnings as errors, generated Info.plist keys | yes |
| `Debug.xcconfig` / `Release.xcconfig` | Per-configuration optimisation and debug-info settings, and the APNs environment (`APS_ENVIRONMENT`) | yes |
| `AgentCore.entitlements` | `aps-environment`, Time Sensitive Notifications and the shared Keychain group, no ids | yes |
| `AgentCore-Info.plist` | The two custom keys merged into the generated Info.plist: the app's id and the shared Keychain group | yes |
| `NotificationService.xcconfig` | The extension target's settings, layered over the project's | yes |
| `NotificationService-Info.plist` / `.entitlements` | The extension point, the same two keys, and the shared Keychain group | yes |
| `Version.xcconfig` | `MARKETING_VERSION`, generated from the repo-root `VERSION` by `scripts/common/sync-version.sh` | yes, do not edit |
| `Branding.xcconfig` | `AGENTCORE_DISPLAY_NAME`, the name under the icon, generated from the web's `brand.config.ts` (see Branding) | yes, do not edit |
| `Local.xcconfig` | `DEVELOPMENT_TEAM` and a real `PRODUCT_BUNDLE_IDENTIFIER` | **no** (copy from `Local.xcconfig.example`) |

The committed bundle id is a placeholder so an unsigned simulator build works
on a fresh clone. Building for a device or for distribution needs
`Local.xcconfig`. Never commit a team id, a real bundle id, a provisioning
profile or an App Store Connect key.

## Branding

The app takes its look from the web app's branding, so a fork rebrands both
in one place: `frontend/ai.client/src/branding/brand.config.ts`, the two logo
files and `public/favicon-source.png`. Running `npm run prebuild` (or `npm
start`) in `frontend/ai.client` writes the app's accent colour (from
`colors.primary`), its logo, its app icon (with the dark and tinted icons) and
the name under the icon (`nativeAppName`) into `AgentCore/Assets.xcassets` and
`Config/Branding.xcconfig`. Commit them: the app builds from what is in the
tree, with nothing but Xcode, and a frontend test fails in CI when they no
longer match `brand.config.ts`.

Don't edit those generated files by hand. The full guide, including what
deliberately stays iOS (SF Pro, system backgrounds and materials, Apple's
status colours), is section 8 of `frontend/ai.client/src/branding/README.md`.

In code, use `.tint` / `.accentColor` for brand-coloured text and icons,
`.accentFill` for anything filled with the brand under white text (put
`.tint(.accentFill)` on a `.borderedProminent` button), and `.statusDanger`,
`.statusWarning`, `.statusSuccess` (`AgentCore/Theme.swift`) for status, never
a literal colour.

## Conventions

- **Swift 6, strict concurrency, warnings are errors.** In the app via
  xcconfig, in the package via `.treatAllWarnings(as: .error)`.
- **Exact dependency pins**, as everywhere in this repo. A package added to
  `Package.swift` uses `exact:` and `Package.resolved` is committed. The
  scaffold has no third-party dependencies, and the bar for adding one is
  high.
- **Thin app, fat package.** Views live in the app target. Models, networking,
  parsing and anything testable without a UI live in `AgentCoreKit`.
- **Nothing deployment-specific in the tree.** The server URL is entered by
  the user (`ServerConfiguration` validates it: `https` anywhere, `http` only
  on loopback). No host is compiled in.
- **Privacy manifest grows with the code.** `PrivacyInfo.xcprivacy` is empty
  on purpose. The PR that first touches a required-reason API (UserDefaults,
  file timestamps, …) adds the entry.
- **Version comes from `VERSION`.** Do not edit `MARKETING_VERSION` by hand;
  bump the root file and run `bash scripts/common/sync-version.sh`. A
  pre-release suffix is dropped for iOS because `CFBundleShortVersionString`
  must be plain dotted numbers.

## CI

The PR gate (`.github/workflows/ci.yml`) classifies changed paths and runs the
`test-ios` job in `tests.yml` only when `ios/**` changes. It runs on GitHub's
pinned `xcode-27` image, lints with `swift format`, picks the newest iPhone
simulator on the image, and runs `xcodebuild test` unsigned. macOS minutes
cost about ten times Ubuntu minutes, which is why the job is path-gated and
why no other workflow runs it.

App Store distribution (signing, TestFlight, fastlane, metadata) is
deliberately not part of the scaffold. It belongs with the first release that
has something to ship, in its own PR, with secrets held in a GitHub
environment and never in the repo.

## License

Same as the rest of the repository: PolyForm Noncommercial 1.0.0. That is a
source-available licence, not an OSI open-source one, which matters if you
intend to publish a build under your own account.
