---
title: Standing Threads and Today
description: One ongoing conversation per user and Agent that watchers post into, shown on the phone as a Today tab that reads like texting.
sidebar:
  order: 11
---

:::caution[In development]
Standing threads are being built in steps (`docs/specs/chief-of-staff-thread.md`).
Leave `CDK_STANDING_THREADS_ENABLED` off unless you are trying them.
:::

A **standing thread** is one ongoing conversation per user and scope (an Agent,
a project harness, or the default agent). A user's watch schedules post what
they find into it, instead of leaving a new conversation for every finding.
The user replies in the same place, and the agent answers with the day's posts
in view. The thread starts a fresh day session each morning and carries a short
set of notes forward, so it never grows without limit.

A chief of staff is one way to configure it: an Agent whose watch schedules
(a morning brief, an inbox watcher, a grant watcher) all post to its thread.
Nothing about the feature is specific to one deployment or persona.

## What a deployment configures

There is no new deployment value for the thread or for the iOS app. You need:

1. **The quiet watcher and standing threads on**: `CDK_PROACTIVE_RUNS_ENABLED`
   and `CDK_STANDING_THREADS_ENABLED` set to `true` in the GitHub environment
   (see [Feature flags](/agentcore-public-stack/configuration/feature-flags/)). Standing threads are
   true only while the quiet watcher is on.
2. **A scope with watch schedules that post to it.** A personal schedule in
   watch mode with `postToThread: true` posts into the thread of the Agent it
   runs (`assistantId`), or the `default` thread when it names none. The first
   post creates the thread. A schedule without it keeps today's behaviour: a
   conversation per finding.

Turning the flag off hides the threads again: `GET /threads` answers 404, the
apps stop showing them, and each day's session stays an ordinary conversation.

## On the iPhone: the Today tab

The iOS app shows a **Today** tab while `GET /threads` lists a thread for the
signed-in user. The server decides: the app has no build flag and nothing per
deployment, so a fork's build gets the tab as soon as its deployment posts a
thread. The tab's title comes from the app's String Catalog; the heading is the
thread's own title, the Agent's or project's display name.

Today is the thread laid out like a text conversation:

- **Bubbles.** The agent's posts and answers on the left, the user's messages
  on the right, with one timestamp per burst of messages, on the same side as
  its bubbles.
- **One endless thread.** It opens at the bottom of the current day. Scrolling
  up loads the days before, under "Today", "Yesterday" and weekday separators;
  the day sessions underneath are a storage detail.
- **Posts.** Each watcher post shows under its schedule's name. A morning
  brief's paragraphs arrive as one burst of up to four bubbles. **How I found
  this** opens the run's own conversation, read-only.
- **Tapbacks.** Long-press a post for **Useful** or **Not useful**, the same
  feedback the inbox records for a watcher's finding.
- **Reply to a post.** Swipe a post to the right (or long-press, Reply) to quote
  its first line above the composer. The quote is sent as one line ahead of the
  message, so the agent knows which post the reply means.
- **Arrivals.** A post that lands while Today is open slides in with a soft
  haptic, instead of a banner.
- **Runs waiting on the user** are answered from their post. A task's wait shows
  its task card under the post; any other wait has **Answer**, which opens the
  same answer sheet as the Inbox. A task card shows once, under the newest post
  about it.
- **Several threads.** A user with more than one (two chief-of-staff Agents,
  say) switches between them from the menu at the top left.

A tap on a watcher's notification, or on its row in the Inbox, opens Today at
that post when the finding was posted to a thread; otherwise it opens the run
as before. Posts the user scrolls past are marked read in the inbox, so the
badge agrees with what they saw.

The web app's view of the thread (its sidebar row and a messages layout of the
conversation page) is a separate step of the same spec.

In the web app, select the thread's name at the top of the page to open its
**Notes** and **Schedules** (or **Settings**, for the user's own assistant). To
rename, share or delete one day's conversation, use the menu on that day's row
in the sidebar. On the iPhone, tap the thread's name for **Notes**, **Assistant
settings**, **Connected accounts** and any other threads.

## The task list

With handoffs on as well (`CDK_HANDOFFS_ENABLED`), every task from the user's
threads is in one list: a **Tasks** panel beside the thread on the web, and a
**Tasks** tab on the iPhone. On a wide screen the panel is open by default. If
the user closes it, **Tasks** at the right of the top bar opens it again.

- **All** groups tasks as Active (waiting for you, ready for review, working),
  Suggested, and Resolved. **Suggested** shows only what the agent has offered.
  **Scheduled** lists the user's schedules.
- **Start** runs a suggestion in the background. Opening one first
  shows why it was offered, what it proposes, the message it came from and what
  the agent will be told, and takes a note to send along with it.
- **Open a task** on the web, from the panel or from its card in the thread, to
  read its conversation and reply to it in the panel. The back arrow returns to
  the list.
- **Add a task** by typing it. It starts at once, on the thread's own Agent, or
  on one the user picks when the thread is the default agent's.
- **Attach files** to a new task, to a suggestion before starting it, or to a
  reply: from the device or a connected source such as Google Drive on the web,
  from Photos or Files on the iPhone. The thread's own message box takes files
  too. The thread begins a new conversation
  each day, so a file attached there isn't in the next day's; a task keeps its
  files.
- **Mark as done** moves a task to Resolved, and unticking it brings it back.
  On the web it is the checkbox, or the menu at the end of the row, which also
  has Delete.
- **Delete** takes it off the list. A suggestion deleted before it starts isn't
  offered again, and a finished task's conversation stays.

A task still asks before it sends or changes anything. Tasks leave the list
after 90 days. Task cards offered before a deployment has the list stay under
their posts and don't appear in it.

On the iPhone the Tasks tab takes the place of the Inbox tab. The inbox is
behind the bell at the top of it, and the tab's badge still counts unread inbox
items.

## What it costs

Posting makes no model call. A post reaches the model only when the user
replies, inside that reply's user message, so a post nobody answers costs
nothing in tokens. See the spec's §10 for the per-day figures.
