/**
 * A user's standing thread (docs/specs/chief-of-staff-thread.md): one ongoing conversation per
 * scope that the scope's watch schedules post into. Shapes of app-api's `/threads` routes and of
 * `threadPosts` on `GET /sessions/{id}/messages`. Read leniently: every field a row might lack
 * is optional, and `normalizeThreadPosts` drops a post it can't place.
 */

/** One line of the thread: a post's title line, or the start of the user's message (§8.2). */
export interface ThreadLine {
  at: string;
  who: 'user' | 'post';
  text: string;
}

/** A row of `GET /threads` (§5.4). */
export interface ThreadSummary {
  /** An Agent's or project harness's assistant id, or `default`. */
  scope: string;
  title: string;
  /** The day session posts go to now. Opening the thread opens it. */
  currentSessionId: string;
  day: string;
  lastPostAt?: string | null;
  /** The current day session's unread dot. */
  unread?: boolean;
  /** The thread's newest line, for a messages-style list. */
  lastLine?: ThreadLine | null;
}

export const DEFAULT_THREAD_SCOPE = 'default';

/**
 * `task_started` and `task_result` are a task's own messages (§9.5): "I've started." and what it
 * ended with, each naming its card in `taskIds` and the task's conversation in `runSessionId`,
 * with the card's title as `label`. `hello` is a personal assistant's opening message, with no run
 * behind it (personal-assistants.md §8.2). A kind this build doesn't know renders as a finding.
 */
export type ThreadPostKind = 'finding' | 'brief' | 'waiting' | 'task_started' | 'task_result' | 'hello';

/**
 * First messages offered under an assistant's hello, until the user writes. One press sends one.
 * The client's own words: they name no deployment, source or provider.
 */
export const HELLO_STARTERS: readonly string[] = [
  'What needs my attention today?',
  'Help me plan my week',
  'What can you do for me?',
];

/** One item a watcher reported (`report`), as a chip under its post. */
export interface ThreadPostItem {
  key?: string;
  title: string;
  urgency?: string;
  source?: string;
  /** The item's `agent_item` inbox row, for Useful / Not useful. */
  notificationId?: string;
}

/** A `TPOST#` row (§4.3), as `GET /messages` replays it. */
export interface ThreadPost {
  postId: string;
  postedAt: string;
  scheduleId?: string;
  runId?: string;
  /** The run's own conversation: "How I found this". */
  runSessionId?: string;
  /** The schedule's label. */
  label: string;
  kind: ThreadPostKind | string;
  text: string;
  /** A brief's text in up to four bubbles, sent together. */
  parts?: string[];
  items: ThreadPostItem[];
  deliveredAt?: string;
  /**
   * Task cards this post offers (§9.3): ids of `kind: "suggested"` handoff rows on the same
   * session. A `task_started` or `task_result` post names the card it is about, and draws none.
   */
  taskIds?: string[];
}

/** A task's own message about a card, started or finished: shown as a reply to it, with no card under it. */
export function isTaskUpdatePost(post: Pick<ThreadPost, 'kind'>): boolean {
  return post.kind === 'task_started' || post.kind === 'task_result';
}

/**
 * The item an open loop is about (personal-assistants.md §6.4): where it came from (`source`, as
 * the watcher's report named it) and the item itself (`kind`, `id`), generic across providers.
 */
export interface OpenLoopRef {
  source: string;
  kind: string;
  id: string;
}

/** Who owes whom what, tied to the item it came from. `id` is derived from `ref` by the backend. */
export interface OpenLoop {
  id: string;
  text: string;
  ref: OpenLoopRef;
  waitingOn: 'user' | 'other';
  /** The day it opened, `YYYY-MM-DD`. */
  since: string;
  due?: string;
}

/**
 * The thread's notes (§7.1): five sections of dated lines, and the open loops. A save replaces the
 * whole notes, so `openLoops` is always sent back as it was read: an edit to the lines never
 * closes a loop.
 */
export interface ThreadNotes {
  forTheBrief: string[];
  talkedThrough: string[];
  whatLands: string[];
  aboutUser: string[];
  requests: string[];
  openLoops: OpenLoop[];
}

/** The line sections, which the notes panel edits as text. */
export type ThreadNotesSection = Exclude<keyof ThreadNotes, 'openLoops'>;

/** The sections in the order the notes panel shows them, with their caps (§7.1). */
export const THREAD_NOTES_SECTIONS: readonly { key: ThreadNotesSection; label: string; hint: string; max: number }[] = [
  { key: 'forTheBrief', label: 'For the brief', hint: 'Things to raise in the next morning brief.', max: 10 },
  { key: 'talkedThrough', label: 'Talked through', hint: 'Topics already discussed, not raised again unless something changes.', max: 20 },
  { key: 'whatLands', label: 'What lands', hint: 'What you acted on or waved off.', max: 20 },
  { key: 'aboutUser', label: 'About you', hint: 'Working details, like how you like the brief.', max: 15 },
  { key: 'requests', label: 'Requests', hint: 'Standing asks, like "stop telling me about bot PRs".', max: 10 },
];

export const THREAD_NOTES_MAX_CHARS = 6000;
export const THREAD_NOTE_LINE_MAX_CHARS = 300;

/** `GET` / `PUT /threads/{scope}/notes`. */
export interface ThreadNotesView {
  notes: ThreadNotes;
  notesVersion: number;
  notesUpdatedAt?: string | null;
}

/** What the conversation page knows about a thread's day session, from its metadata row. */
export interface ThreadView {
  scope: string;
  /** The thread's name: the Agent's or project's. */
  title: string;
  /** The day before's session, for scrolling back. */
  previousSessionId: string | null;
}

export function emptyThreadNotes(): ThreadNotes {
  return { forTheBrief: [], talkedThrough: [], whatLands: [], aboutUser: [], requests: [], openLoops: [] };
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function lines(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [];
}

/**
 * Open loops from a response. A loop is sent back on every save exactly as it came, so only the
 * fields the backend defines are kept, and one missing any required field is left out rather than
 * guessed at (the backend would refuse it).
 */
export function normalizeOpenLoops(value: unknown): OpenLoop[] {
  if (!Array.isArray(value)) return [];
  const loops: OpenLoop[] = [];
  for (const item of value) {
    if (!item || typeof item !== 'object') continue;
    const raw = item as Record<string, unknown>;
    const ref = raw['ref'] && typeof raw['ref'] === 'object' ? (raw['ref'] as Record<string, unknown>) : {};
    const waitingOn = raw['waitingOn'];
    const loop = {
      id: text(raw['id']),
      text: text(raw['text']),
      ref: { source: text(ref['source']), kind: text(ref['kind']), id: text(ref['id']) },
      since: text(raw['since']),
    };
    if (!loop.id || !loop.text || !loop.ref.source || !loop.ref.kind || !loop.ref.id || !loop.since) continue;
    if (waitingOn !== 'user' && waitingOn !== 'other') continue;
    loops.push({ ...loop, waitingOn, ...(text(raw['due']) ? { due: text(raw['due']) } : {}) });
  }
  return loops;
}

/** Notes from a response, with every section present. */
export function normalizeThreadNotes(value: unknown): ThreadNotes {
  const raw = value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
  return {
    forTheBrief: lines(raw['forTheBrief']),
    talkedThrough: lines(raw['talkedThrough']),
    whatLands: lines(raw['whatLands']),
    aboutUser: lines(raw['aboutUser']),
    requests: lines(raw['requests']),
    openLoops: normalizeOpenLoops(raw['openLoops']),
  };
}

/** `threadPosts` from a messages response, oldest first. A post with no id or time is dropped. */
export function normalizeThreadPosts(value: unknown): ThreadPost[] {
  if (!Array.isArray(value)) return [];
  const posts: ThreadPost[] = [];
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') continue;
    const row = raw as Record<string, unknown>;
    const postId = text(row['postId']);
    const postedAt = text(row['postedAt']);
    if (!postId || Number.isNaN(Date.parse(postedAt))) continue;
    const items: ThreadPostItem[] = [];
    for (const item of Array.isArray(row['items']) ? row['items'] : []) {
      if (!item || typeof item !== 'object') continue;
      const it = item as Record<string, unknown>;
      const title = text(it['title']);
      if (!title) continue;
      items.push({
        title,
        ...(text(it['key']) ? { key: text(it['key']) } : {}),
        ...(text(it['urgency']) ? { urgency: text(it['urgency']) } : {}),
        ...(text(it['source']) ? { source: text(it['source']) } : {}),
        ...(text(it['notificationId']) ? { notificationId: text(it['notificationId']) } : {}),
      });
    }
    const parts = lines(row['parts']).filter(p => p.trim());
    const taskIds = lines(row['taskIds']).filter(Boolean);
    posts.push({
      postId,
      postedAt,
      label: text(row['label']),
      kind: text(row['kind']) || 'finding',
      text: text(row['text']),
      items,
      ...(parts.length ? { parts } : {}),
      ...(text(row['scheduleId']) ? { scheduleId: text(row['scheduleId']) } : {}),
      ...(text(row['runId']) ? { runId: text(row['runId']) } : {}),
      ...(text(row['runSessionId']) ? { runSessionId: text(row['runSessionId']) } : {}),
      ...(text(row['deliveredAt']) ? { deliveredAt: text(row['deliveredAt']) } : {}),
      ...(taskIds.length ? { taskIds } : {}),
    });
  }
  return posts.sort((a, b) => Date.parse(a.postedAt) - Date.parse(b.postedAt));
}
