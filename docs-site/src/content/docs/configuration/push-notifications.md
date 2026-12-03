---
title: Push notifications
description: Send inbox items to your own build of the iOS app through APNs, with every Apple value kept out of the repo.
sidebar:
  order: 9
---

:::caution[In development]
Push is being built in steps (`docs/specs/push-notifications.md`). The server
side, the iOS app's opt-in and Approve or Decline from the notification are in
place; quiet hours and Web Push follow. Leave `CDK_PUSH_NOTIFICATIONS_ENABLED`
off unless you are trying it.
:::

With push on, items that land in a user's inbox reach their iPhone: a
scheduled run waiting for an approval or an answer, a watcher that found
something new, a schedule that stopped. A notification carries only the
schedule's name and a fixed phrase, like "Inbox watcher · Waiting for you:
approve a tool call". The app fetches the rest over the signed-in API, so no
conversation text passes through Apple. For a watcher's finding, the app's
notification service extension reads the item on the phone before the alert is
shown and puts the finding's title on the lock screen in place of "Found
something new"; if it can't (signed out, offline, or no answer in 20 seconds),
the alert keeps the fixed phrase.

Every value below belongs to your organization. **None of them goes in the
repo**, so a fork does the same steps with its own.

## 1. In the Apple Developer portal

1. **An App ID** (Identifiers → +, App IDs → App) with an explicit bundle id
   you own, e.g. `edu.example.agentcore`. Turn on **Push Notifications** (skip
   the certificate step it offers: the server signs with a key, not a
   certificate) and **Time Sensitive Notifications**.
2. **An APNs key** (Keys → +, enable Apple Push Notifications service). Choose
   **Sandbox & Production** and **team scoped** if it asks. Download the `.p8`
   (Apple lets you do this once) and note its **Key ID**. Your **Team ID** is in
   the portal's top right.

## 2. The iOS app's own build settings

Copy `ios/Config/Local.xcconfig.example` to `ios/Config/Local.xcconfig`
(git-ignored) and set your team and bundle id:

```
DEVELOPMENT_TEAM = <your team id>
PRODUCT_BUNDLE_IDENTIFIER = <your bundle id>
```

The app's name, icon, logo and colors don't go here: they come from the same
config file as the web app's (see [Branding](/agentcore-public-stack/configuration/branding/)).

The app embeds a **notification service extension** whose bundle id is yours
plus `.NotificationService`. With automatic signing, Xcode registers that App ID
the first time it builds with your team (`-allowProvisioningUpdates` on the
command line); if you sign manually, register it in the portal with its own
provisioning profile. It needs no capability of its own beyond the Keychain
group it shares with the app, which is your team prefix plus
`AGENTCORE_KEYCHAIN_GROUP`: your bundle id plus `.shared` unless you set
another in `Local.xcconfig`. Keychain sharing within one team needs no portal
setup. Users updating from a build without the extension stay signed in: the
app moves its saved sign-in into the shared group the first time it opens.

The app's sign-in redirect is its bundle id, lowercased, as a URL scheme. Add
`<your bundle id, lowercased>://auth/callback` to `CDK_NATIVE_AUTH_REDIRECT_URIS`,
or the server refuses the app's sign-in.

## 3. GitHub environment variables

In each GitHub environment that should send push (for example `development`):

| Variable | Value |
|---|---|
| `CDK_PUSH_NOTIFICATIONS_ENABLED` | `true` |
| `CDK_APNS_TEAM_ID` | your team id |
| `CDK_APNS_KEY_ID` | the key's id |
| `CDK_APNS_BUNDLE_ID` | the same bundle id as `Local.xcconfig` |

Then run the platform workflow (`platform.yml`) and the backend workflow
(`backend.yml`). Any of the three ids empty means no iOS push.

## 4. The signing key

The platform deploy creates a Secrets Manager secret named
`<prefix>-apns-signing-key` holding a placeholder. Write your key over it once,
from a terminal signed in to the deployment's AWS account:

```bash
aws secretsmanager put-secret-value --secret-id <prefix>-apns-signing-key --secret-string file://AuthKey_<keyid>.p8
```

Later deploys never overwrite it. Until it's written, the sender logs that it
is not configured and sends nothing. To rotate the key, make a new one in the
portal, write it the same way, and update `CDK_APNS_KEY_ID`.

## What it adds

While on: the projects table's change stream, one Lambda (the push sender), its
log group, event source mapping and error alarm, and the secret. While off,
none of them exist. APNs is free; the rest is a Lambda run per inbox write and
a few DynamoDB reads per notification.

A phone gets notifications only while it's signed in. Signing it out, from the
app or from **Settings → Signed-in apps and terminals** on the web, stops them
at once. Development (Xcode) and TestFlight builds use different APNs
environments; each phone reports its own, so one key serves both.

## What users control

**Settings → Notifications** in the web app lets each user choose which
urgencies reach their phone (urgent, today, low priority; low priority is off
by default) and set quiet hours in their own time zone, on the days they choose.
Inside quiet hours only urgent items (a run waiting for an approval or an
answer) are sent, and the user can turn that off too. A notification held back
by quiet hours isn't sent later; it waits in the inbox and on the badge. The
same page decides whether low-priority updates count on the inbox badge, and
the app's icon badge follows the same rule.

A user can also set a **daily limit** on how many findings from scheduled
watchers reach their phone (1 to 50 a day, counted in their own time zone; no
limit unless they set one). Past it, findings wait in the inbox and on the badge
and aren't sent later. Urgent items and runs waiting for an answer always come
through and don't count. The limit needs no extra infrastructure: the sender
keeps one small count per user and day beside their device registrations.
