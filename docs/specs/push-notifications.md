# Push Notifications — Slice 3 of the Proactive Agent Gaps

**Status:** P.1 (registry and sender, #2538), P.2 (iOS opt-in and tap, #2543), P.3 (notification preferences, #2555) and P.4 (Approve and Decline from the notification, #2552) are merged and dev-validated, and the app has an off switch (§5.1). P.6 (the finding's title on the lock screen, §5.5) is in review. P.5 (Web Push) is next. The developer chose direct APNs over SNS (and approved the `h2` package for it), and APNs before Web Push (2026-11-28). §9 lists what is still open.
**Date:** 2026-11-28
**Targets branch:** `develop`
**Parent:** `docs/specs/proactive-agent-gaps.md` (slice 3: G6, reaching the user)
**Builds on:** `docs/specs/answer-from-inbox.md` (slice 2: the `agent_needs_*` rows and `POST /notifications/{id}/respond`), `docs/specs/native-app-auth.md` PR 3 (the device pointers behind Signed-in apps and terminals), `docs/specs/proactive-trust.md` §6 (`NOTIFY_PREFS`: quiet hours and channels)
**Flag:** `PUSH_NOTIFICATIONS_ENABLED` / `CDK_PUSH_NOTIFICATIONS_ENABLED`, `features.pushNotifications`. In development: off by default and in prod, only `"true"` enables. A **feature switch** once finished (§7).

---

## 1. What a user gets

A watcher drafts a reply at 2pm while the phone is locked. The lock screen shows:

> **Inbox watcher**
> Waiting for you: approve a tool call

After Face ID, a long press offers **Approve** and **Decline**. Either answers the run from the lock screen, through the same `respond` call the inbox makes. A tap opens the app on that item's review instead. A question or a form always opens the app, since it can't be answered in a notification.

A watcher that finds something new posts "*Inbox watcher* found something new". The app's icon badge is the inbox's unread count. Signing the phone out from Settings → Signed-in apps and terminals stops its notifications at once. Quiet hours hold back everything but urgent items.

Users without the app get the same notifications in the browser (Web Push, §6) in a later PR of this slice.

## 2. Decisions

| Question | Decision | Why |
|---|---|---|
| How does the server reach APNs? | **Directly**, over HTTP/2 with token-based auth (an ES256 JWT signed with the deployment's `.p8` key). `httpx` already ships the HTTP/2 client; it needs the `h2` package, added with an exact pin (approved 2026-11-28) | SNS mobile push needs no new package, but CloudFormation has no resource for an SNS platform application. That means a setup script, plus an SNS endpoint per device token created at registration and kept in step with it. Direct APNs is one Lambda, one secret and nothing to sync per device. `pyjwt` and `cryptography` are already pinned |
| What sends? | **One Lambda on the projects table's stream**, filtered to inserted `INBOX#` rows | The rows are written from four places: the scheduled-runs worker, the Runtime (handoffs), app-api (projects, quota requests) and the memory maintenance runner. A sender behind each write would be four call sites and latency on each. The stream makes every inbox write a push candidate with no change to any writer, and nothing on the turn path. Lambda doesn't bill for records its filter drops |
| Where does a phone's token live? | **On its device pointer** (`DEVICES#{userId}` / `DEVICE#{deviceId}` in the bff-sessions table, native-app-auth D9), as `apnsToken` and `apnsEnvironment` | G6 asked that revoking a device's session also drop its push token. On the pointer, that needs no extra code: a revoke deletes the pointer, and the sender sends only to a pointer whose session row still exists (§3.4). A logout leaves the pointer, but the session row is gone, so it is skipped and dropped |
| What does a push carry? | **Ids, the kind, and text built from display fields only**: the schedule's label (the user's own name for it) and a fixed phrase per kind. Never a model-written title, a tool's arguments or conversation text | G6's content rule: nothing a run read or wrote transits Apple's push service. `agent_item`'s `title` is written by the model from what it found, so it stays out of the payload. The app's service extension (§5.5) fetches it on the phone and shows it without sending it through Apple |
| APNs sandbox or production? | **Per token, reported by the app.** A Debug build registers `sandbox`, a Release build `production`, and the sender picks the host per token | One `.p8` key works for both hosts. A deployment-wide setting would break the other kind of build: a developer's Xcode build beside a TestFlight install on the same dev stack |
| When is the permission prompt shown? | **Only when the user asks**: "Turn on notifications" in the inbox, shown once the server says push is offered. Never at launch | iOS asks once. A prompt with no context gets refused, and that refusal is hard to undo |
| Web Push in the same PRs? | **No; APNs first**, with Web Push as later PRs of this slice (§6) | The iOS app is the active track, and the SPA's first service worker deserves its own note, which the gaps spec already asks for |

## 3. The server

### 3.1 Registration

App-api, under the existing devices router, all behind `get_current_user_from_session` and then the flag (a 404 after authentication while it is off):

| Route | Body | Does |
|---|---|---|
| `GET /auth/devices/current/push` | | `{available, registered}`. `available` is the flag **and** all three APNs ids configured. The app reads this before it offers "Turn on notifications" |
| `PUT /auth/devices/current/push` | `{token, environment}` | Writes `apnsToken`, `apnsEnvironment` and `apnsUpdatedAt` onto the caller's own pointer (`device_id_for(session_id)`). Idempotent; the app sends it on every launch, because APNs can change a token |
| `DELETE /auth/devices/current/push` | | Removes the three fields. The app calls it when the user turns notifications off in the app |

- **Only a native session can register.** `request.state.bff_session.client` must be `"native"` and its pointer must exist; otherwise 404. A browser session has no pointer, and the terminal has no push.
- **Validation:** the token is 64–200 hex characters, lower-cased before storage, and `environment` is `sandbox` or `production`. Nothing else is accepted.
- **The token is never logged** and never returned by `GET /auth/devices`. The list keeps its exact shape.

### 3.2 Configuration (nothing in the repo)

| Value | Where | Notes |
|---|---|---|
| `.p8` signing key | Secrets Manager `{prefix}-apns-signing-key`, created by CDK while the flag is on | CDK seeds a placeholder. The deployer writes the real key over it with `aws secretsmanager put-secret-value --secret-id {prefix}-apns-signing-key --secret-string file://AuthKey_<keyid>.p8`, the pattern of the token-exchange and OAuth client secrets. Stack updates never overwrite it. While it holds the placeholder, signing fails, the sender logs once per container and sends nothing |
| Team id, key id, bundle id | GitHub environment variables `CDK_APNS_TEAM_ID`, `CDK_APNS_KEY_ID`, `CDK_APNS_BUNDLE_ID`, forwarded by `platform.yml` to the sender and to app-api, for `available` | Not secrets, but deployment-specific, so not in the tree. **Empty means no iOS push**, as an empty `NATIVE_AUTH_REDIRECT_URIS` means no native sign-in |
| The app's team and bundle id | `ios/Config/Local.xcconfig` (git-ignored; `Local.xcconfig.example` is the template) | Already the pattern for device builds. The tree keeps `org.example.agentcore` and an empty team, so CI and simulator builds need nothing |

The docs-site gains a **Push notifications** page under Configuration listing these steps, for any fork.

### 3.3 Which rows push

The sender gives each row an urgency and sends it when the user's channels for that urgency include push (§3.5):

| Kind | Urgency |
|---|---|
| `agent_needs_approval`, `agent_needs_input` | `now`: a run is waiting, and the pause expires |
| `agent_item`, `connection_expiring`, `schedule_paused` | the payload's `urgency`; when it has none, `today` |
| `handoff_needs_input` | `today` |
| everything else (`project_*`, `quota_*`, `handoff_done`, `handoff_stopped`) | `fyi` |

The urgency is derived in one function in `apis/shared/push/` that the bell's badge rule (proactive-trust 4.5) can share, so the bell and the phone never disagree about what is urgent.

### 3.4 The sender

`backend/src/lambdas/push_sender/`, triggered by the projects table's stream (`NEW_IMAGE`). The event source mapping's filter accepts `INSERT` with `PK` beginning `INBOX#`. TTL deletes and every other row never invoke it. For each record:

1. **Recipient.** The row's email resolves to a user id through `UserRepository.get_user_by_email` (the users table's `EmailIndex`, live profile first). No profile means no push.
2. **Preferences.** Read `USER#{userId}` / `NOTIFY_PREFS` (proactive-trust §6.1; P.1 used the defaults alone, and P.3 added the read, proactive-trust §6.3). A read that fails pushes only `now` rows. No item means the defaults: `now` and `today` push, `fyi` doesn't, and there are no quiet hours. Inside quiet hours only `now` pushes, unless `nowBreaksThrough` is false. A row held back by quiet hours isn't pushed later; the badge carries it.
3. **Devices.** Query the user's pointers, keep those with an `apnsToken`, and `BatchGetItem` their session rows (keys, `session_id` and `ttl` only). A pointer whose row is gone (signed out, revoked, expired) is skipped. It isn't deleted here: a key DynamoDB left unprocessed can't be told apart from a gone row, and `GET /auth/devices` already drops stale pointers when it reads them.
4. **Badge.** `NotificationService.unread_count`, the number the inbox shows.
5. **Send** to each token (§4), concurrently, one HTTP/2 connection per APNs host per warm container. The provider JWT is cached for 50 minutes; APNs accepts a token for an hour and refuses a fresh one more often than every 20 minutes.
6. **Responses.** `410 Unregistered` and `400 BadDeviceToken` remove that pointer's token (conditional on it still being that token). A `429` or `5xx` is retried once after a short wait, then logged. Throttling or failure never fails the batch: a push is best-effort, and the inbox row is the record.

**Retries can't double-notify.** The stream retries a failed batch (`retryAttempts: 2`, `bisectBatchOnFunctionError`), and every push sets `apns-collapse-id` to the notification id, so a repeat replaces the first on the device instead of adding a second.

**Logging** holds the kind, the notification id, the device id, the APNs status and reason. Never the token, the email or the text. Every row the sender doesn't send logs one `Push skipped: … reason=…` line (`quiet_hours`, `channel`, `no_user`, `no_device`, `no_live_device`), and every invocation one `Push batch: records=… ignored=… sent=…` line, so a quiet invocation still says what it was given. The HTTP client's own loggers (`httpx`, `httpcore`, `h2`, `hpack`) are held at WARNING in the handler, because httpx logs each request URL at INFO and an APNs URL ends in the device token.

### 3.5 Quiet hours and channels

This slice is the first reader of `NOTIFY_PREFS`. Proactive-trust §6.2 decided the Settings form ships with Push, so that no setting ships that visibly does nothing. **Built** as one PR with proactive-trust 4.5 (its §6.3 records the reconciliation): the item, routes and validation as §6.1 there defines them, the sender's read, and Settings → Notifications. The form has a timezone, a do-not-disturb window (with the days it starts on), "urgent items break through", and push on or off for each urgency; its phone card shows under `features.pushNotifications`.

## 4. The payload

```json
{
  "aps": {
    "alert": { "title": "Inbox watcher", "body": "Waiting for you: approve a tool call" },
    "badge": 3,
    "sound": "default",
    "thread-id": "sched-…",
    "category": "AGENT_APPROVAL",
    "interruption-level": "time-sensitive",
    "mutable-content": 1
  },
  "notificationId": "…",
  "kind": "agent_needs_approval",
  "sessionId": "…"
}
```

- **Headers:** `apns-topic` = the bundle id, `apns-push-type: alert`, `apns-priority: 10` for `now` and `5` otherwise, `apns-collapse-id` = the notification id, and `apns-expiration` = the pause's `expiresAt` for a needs row (APNs drops it rather than deliver a prompt that can no longer be answered), otherwise 24 hours.
- **Text** comes from a table in `apis/shared/push/` keyed by kind, built from display fields only. For example, `agent_needs_input` → "Waiting for you: answer a question"; `agent_item` → "Found something new"; `schedule_paused` → "Stopped running". A row with no label falls back to "Scheduled run".
- **`category`** is `AGENT_APPROVAL` only for an `agent_needs_approval` row that is `answerable` with exactly one prompt. That is the one case the lock screen can answer (§5.3). Every other row has no category, so a tap opens the app.
- **`interruption-level: time-sensitive`** only for `now`. `thread-id` groups a schedule's notifications.
- **Size** is far under APNs' 4 KB, since there is no free text. The label is cut to 60 characters.

## 5. The iOS app

### 5.1 Opting in

- The inbox shows **Turn on notifications** when `GET /auth/devices/current/push` says `available` and the app has no authorization yet. That's the only place the system prompt is triggered (`UNUserNotificationCenter.requestAuthorization` for alert, badge and sound).
- After the user allows it, the app calls `registerForRemoteNotifications` on every launch, and sends the token with `PUT …/push` while signed in.
- Sign-out: the session ends on the server, so the sender stops sending. The app also clears its badge.
- **Off switch.** The account sheet's Notifications section has an **On this phone** toggle while iOS allows notifications (otherwise a link to iOS Settings, or Turn on notifications if the user hasn't been asked). Off calls `DELETE /auth/devices/current/push` and is remembered on the phone per server (`PushPreferenceStore`), so the next launch doesn't register the token again; a delete that didn't get through is sent again on the next status read. On sends this launch's token again. iOS Settings only hides notifications, and the phone would stay registered, so the toggle is the way to stop the sends themselves.
- `aps-environment` comes from the xcconfig (`development` for Debug, `production` for Release) into an entitlements file that holds no ids. The app reports the same value as `environment`.

### 5.2 Receiving

- In the foreground, a push refreshes the inbox and shows a banner only when the inbox isn't on screen.
- A tap opens the inbox, behind the Tasks tab's bell (`chief-of-staff-thread.md` §9.11), on the row's review (`InboxReviewView`) or, for a row with no prompt, the run's conversation, by `notificationId`. The row is fetched over the authenticated API, as G6 requires.
- A notification for a session the app no longer holds (a different server, or signed out) opens the app's normal signed-out screen and nothing else.

### 5.3 Approve and Decline from the notification

- Category `AGENT_APPROVAL` carries two actions, both `.authenticationRequired`, so neither runs without Face ID or the passcode. **Approve** is not `.destructive`; **Decline** is.
- The app handles the action in the background (`LockScreenAnswer` in `AgentCoreKit`). It loads the saved server and sealed session (the Keychain item is `AfterFirstUnlockThisDeviceOnly`, so readable once the phone has been unlocked since boot), reads the row's live prompts (`GET /notifications/{id}/prompts`), and posts the review's own answer for that one approval, `{responses: [{interruptId, response: "approved" | "declined"}]}`, to `POST /notifications/{id}/respond`, the slice 2 route. Reading the prompts costs one request and gets the interrupt id, so the push carries no more ids than §4 lists, and a pause that has changed since the push (now more than one prompt, or not an approval) opens the app instead.
- On `409 already_answered` or `410` it posts a local notification saying "Already answered" or "Expired". On success it posts nothing: the run's own follow-up arrives as a push if it pauses again.
- **The headless grant is left as it is.** `respond` renews the grant through `_resolve_grant`, which since #2534 never moves the grant onto a phone or terminal session: a native caller uses the active grant unchanged. With no active grant (scheduled runs turned off) it answers 409 with no `already_answered` code, which the app reports as "Scheduled runs are off", not as already answered.
- **Re-checked on the server, not trusted from the payload.** `respond` already checks the row, its claim and the live pause under `(session, user)`. So a stale or spoofed action fails the way a second tap in the inbox does.

### 5.4 What the package owns

`AgentCoreKit` gains `PushRegistration` (the three routes), `PushRoute` (a payload decoded into "open review for id" or "open conversation"), and the action call. All of it is tested without UIKit. The app target holds only the `UIApplicationDelegateAdaptor` and the `UNUserNotificationCenterDelegate` glue.

### 5.5 The finding's title, fetched on the phone (P.6)

`agent_item`'s alert says "Found something new" because its `title` is written by a model and §2 keeps it out of the payload. A **Notification Service Extension** (`NotificationService`, a second target in `ios/`) reads the row over the signed-in API before the alert is shown and puts the title on the lock screen, so the text reaches the phone without passing through Apple. The payload doesn't change: `mutable-content: 1` has been set since P.1 for this, and a phone without the extension (or an older app) shows today's text. §9 Q3 is settled: there is no option to send the title in the payload.

**Which pushes.** Only `kind == "agent_item"` with a `notificationId`. Every other kind is delivered untouched, with no request: the needs-user rows already say what they need, their actions are answered from the review (§5.3), and their detail (a tool's arguments) is longer than an alert can show usefully. A later kind is added here, not by reflex.

**How it authenticates.** With the session the app holds: the sealed value is read from the Keychain and presented as `Authorization: BFF <sealed>`, exactly as the app does. That needs a **Keychain access group** the app and the extension share:

- Both targets' entitlements list `$(AppIdentifierPrefix)$(AGENTCORE_KEYCHAIN_GROUP)`. `AGENTCORE_KEYCHAIN_GROUP` is set in `Config/Base.xcconfig` to the app's bundle id plus `.shared`, so the tree carries no team or bundle id, and a deployment can set its own in `Local.xcconfig`. The extension's bundle id is the app's plus `.NotificationService`, derived in its xcconfig.
- Each target's Info.plist carries the resolved group (`AgentCoreKeychainGroup`) and the app's bundle id (`AgentCoreAppBundleIdentifier`), because neither the team prefix nor the app's id is readable at run time otherwise.
- **The session item moves into the shared group without signing anyone out.** An installed app keeps its item in its default group (its application identifier). `KeychainSessionStore` reads the shared group first; when the item is only in the old place, it copies it into the shared group and deletes the old copy only after the copy succeeded. A copy that fails (a build without the entitlement, an unsigned simulator build) leaves the old item and returns it, so the move is retried on the next read and never costs the session. Every save writes to the shared group, falling back to the default group when the entitlement is missing (`errSecMissingEntitlement`), and sign-out and Change server delete the item from every group. The app reads its session on launch and on each foreground, so the move happens the first time the updated app opens; until then the extension finds nothing and the alert keeps today's text.
- **Which server.** The item's account is the server's address, as it is today. Signing out and Change server delete the item, so the shared group holds the signed-in server's session; if it ever holds more than one, the extension takes the most recently written. The address is checked by `ServerConfiguration` as the app checks it.
- The item stays `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, not synced. A phone not yet unlocked since it restarted can't read it, and the alert keeps today's text.
- **The extension only reads.** It never writes, moves or deletes a Keychain item, and a `401` does nothing but keep the original text; the app notices the signed-out session itself the next time it opens (`SessionModel.revalidate`).

**What it reads.** `GET /notifications/{id}`, a new app-api route: the caller's own row, owner-scoped by the caller's inbox like every other `/notifications/{id}` route (another user's id is a 404), behind `get_current_user_from_session`, in the list's row shape (`NotificationResponse`, with `actorName` and `countsTowardBadge`). It is one `GetItem` and **marks nothing read**, so a notification on the lock screen leaves the row unread in the bell and the inbox. Not behind a flag, as the list isn't. The list was the alternative, but the row may not be on its first page, and a second page doubles the time spent inside the extension's budget.

**What it shows.**

| | Text |
|---|---|
| Title | The schedule's label, as the push already sends it (`LABEL_MAX_CHARS`), else "Scheduled run" |
| Body | The finding's `title`, whitespace collapsed, cut to 180 characters with "…" |

The rewrite keeps the original's `thread-id`, badge, sound, category and interruption level; only the title and body change. It applies when the row decodes as an `agent_item` with a non-empty `title`. A row that is already **read** is rewritten too: iOS shows the notification whatever the extension does (dropping it needs Apple's filtering entitlement), so the useful text wins. Anything else keeps the original text:

| Case | Shown |
|---|---|
| No session in the shared group, or a phone not unlocked since restart | Original |
| `401` (signed out elsewhere), `404` (row gone, another user's, or a server without the route) | Original |
| Offline, a `5xx`, a body that doesn't decode, a row of another kind, an empty title | Original |
| No answer within the budget | Original |

**Time budget.** iOS gives a service extension about 30 seconds. The read is one request with a **10-second** timeout, and the whole rewrite is raced against a **20-second** deadline; past it the original content is delivered. `serviceExtensionTimeWillExpire` delivers the original content too, and a content handler is called exactly once, whichever comes first. The extension does nothing else: no inbox refresh, no badge change, no marking read.

**Where the code lives.** `AgentCoreKit` holds the logic, tested without UIKit: `NotificationRewrite` (which pushes are rewritten, and the text from a row), `NotificationEnricher` (the session lookup, the read, the timeout and every fallback), the client's `inboxItem(session:notificationId:)` and the shared-group `KeychainSessionStore`. The extension target holds only the `UNNotificationServiceExtension` subclass and its plumbing. It links the package and nothing else, so it adds no dependency.

**Setup for a deployment.** Nothing new on the server. The app's own build settings gain the shared group (defaulted, overridable in `Local.xcconfig`). Automatic signing registers the extension's App ID (`<bundle id>.NotificationService`) the first time it builds; a team that signs manually registers it, with a provisioning profile, in the portal. The docs-site **Push notifications** page lists both.

## 6. Web Push (later PRs of this slice)

Sketched here so the registry and sender don't need to change for it:

- **Registration** is a `PUSHSUB#{subscriptionHash}` item under `USER#{userId}` on the user-settings table, holding the subscription's endpoint and keys, from an opt-in in Settings. A browser session has no device pointer, so the session-row check of §3.4 doesn't apply: an `410 Gone` from the push service removes it, and so does signing out of that browser (the SPA unsubscribes on logout).
- **Sending** uses VAPID (a key pair in a second secret) and RFC 8291 encryption. Both can be done with the already-pinned `cryptography`, so Web Push needs no new package unless that PR's author finds a reason. The payload is §4's minus `aps`.
- **The service worker** handles push only: no fetch handler, no cache, its own scope, and it never reads the cookie. A click opens or focuses the app at the row. Its PR carries the short design note the gaps spec asks for (cookie, SSE, update and scope).

## 7. Flag and resources

`PUSH_NOTIFICATIONS_ENABLED`, a **feature switch** once finished: it adds AWS resources and is a product choice. In development: only `"true"` enables.

- **Backend:** app-api (the registration routes and `available`) and the sender. No Runtime copy, so none of the Runtime's environment budget.
- **CDK:** while on, it turns on the stream on the projects table (a property of the existing table) and synthesizes 8 resources: the sender Lambda with its role, policy, log group, event source mapping and error alarm, the function-name SSM parameter, and the signing-key secret. That is against a platform budget of 432 of 500 on dev. While off, none of them exist and the table has no stream. A CDK test pins both states.
- **SPA:** `features.pushNotifications` shows the phone half of Settings → Notifications (P.3) and, later, the Web Push opt-in. The page itself, with its inbox-badge half, shows while that or `features.proactiveRuns` is on, as the preferences routes do (proactive-trust §6.3).
- **iOS:** no flag. It asks the server (`available`).

The APNs variables are a second switch beside the flag. Flag on with empty APNs variables: the routes say `available: false` and the sender sends nothing to iOS, so Web Push can run without APNs.

**Cost.** APNs is free. The sender costs one Lambda invocation per inbox insert, plus about five DynamoDB reads per pushed row (email lookup, preferences, pointers, sessions, unread count). Add Secrets Manager's $0.40 a month and one secret read per cold container. **Nothing touches the turn path, the system prompt, `toolConfig` or history**, and no model is called.

## 8. PRs

| PR | Scope | Proves |
|---|---|---|
| **P.0: this spec** | | |
| **P.1: registry and sender** | The flag (backend, CDK, `platform.yml`, the docs-site row); the pointer fields and the three routes; `apis/shared/push/` (urgency, text, payload, the APNs client with JWT caching); the sender Lambda and its CDK; `h2` added with an exact pin; the docs-site Push notifications page | moto for the routes and pointers; a fake APNs (an `httpx.MockTransport`) for 200, 410, 400 `BadDeviceToken`, 429 and 5xx; a signed-out pointer never sent to and dropped; a quiet-hours `today` row held; a CDK test of both flag states |
| **P.2: iOS receive and open** | Opt-in, registration on launch, the entitlement via xcconfig, foreground refresh, a tap opening the review or conversation, the badge; `ios/README.md` setup with `Local.xcconfig` | Package tests for `PushRegistration` and `PushRoute`; a `.apns` file for `xcrun simctl push`. On dev with the developer's team, a forced needs-approval run reaches the simulator's lock screen |
| **P.3: notification preferences** (built with proactive-trust 4.5, its §6.3) | `NOTIFY_PREFS` and its routes; the Settings form; the sender honouring them | A `today` row inside quiet hours isn't pushed, and a `now` row is unless `nowBreaksThrough` is off |
| **P.4: Approve and Decline** | The `AGENT_APPROVAL` category and background action | On dev: approve from the lock screen, the row settles and the run finishes. A second action on the same notification gets "Already answered" |
| **P.5: Web Push** | §6, with the service worker note | A closed tab gets the notification; a click opens the row |
| **P.6: service extension** | §5.5: `GET /notifications/{id}`, the shared Keychain group and its move, the `NotificationService` target | Package tests for the text, every fallback and the timeout, and the Keychain move's order; route tests (owner-scoped, read state untouched). On dev with a signed simulator build: a `now` `agent_item` row shows its title on the lock screen, and with the read failing (signed out) the alert says "Found something new" |

**Dev check after P.2 (and again after P.4):** sign the simulator in, turn notifications on, force a needs-approval scheduled run (`force-many.sh`), and watch it arrive locked. Then sign the device out from Settings → Signed-in apps and terminals, force another run, and confirm nothing arrives and the pointer is gone.

## 9. Open questions

1. **Morning catch-up.** Quiet hours drop a `today` push instead of deferring it (§3.4 step 2). Is the badge enough, or should the end of quiet hours send one summary ("3 items while you were away")? That needs a scheduled tick per user, so it isn't proposed now.
2. **Project schedules.** G6 inherits the gaps spec's open question 4. Today a project schedule notifies by the same rule as completed runs (`notify_members`); this sender pushes whatever lands in an inbox, so it follows that rule without deciding it.
3. **Showing the finding's title.** Settled (2026-11-30): no opt-in to send it in the payload. §5.5's extension shows it without sending it through Apple, and a phone without the extension keeps today's text.
