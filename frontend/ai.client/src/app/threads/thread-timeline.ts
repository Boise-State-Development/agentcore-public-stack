import { HandoffView } from '../session/services/handoff/handoff.models';
import { ThreadPost, isTaskUpdatePost } from './thread.models';

/**
 * Where a standing thread's posts go among its turns, and the timestamps a messages layout shows
 * (chief-of-staff-thread.md §4.5, §5.5). Pure, so the rules are pinned by specs.
 */

/** A gap this long between two messages starts a new burst, with its own timestamp. */
export const BURST_GAP_MS = 15 * 60_000;
/** A quoted reply carries this much of the post's first line. */
export const QUOTE_MAX_CHARS = 140;

export interface TimelineMark {
  key: string;
  /** ISO time; an unparseable one sorts as "now", so a just-sent message stays last. */
  at: string | undefined;
}

export interface PlacedPosts {
  /** Posts from before the day's first turn. */
  before: ThreadPost[];
  /** Posts after each turn started, until the next one, keyed by the turn's key. */
  after: Map<string, ThreadPost[]>;
}

function time(at: string | undefined, fallback: number): number {
  const ms = at ? Date.parse(at) : Number.NaN;
  return Number.isNaN(ms) ? fallback : ms;
}

/**
 * Place each post by `postedAt` against the turns' start times (their user message's
 * `createdAt`). A post the model read was carried in the next user message, so it lands before
 * that message; one posted while a turn ran shows after that turn.
 */
export function placePosts(posts: readonly ThreadPost[], turns: readonly TimelineMark[], now = Date.now()): PlacedPosts {
  const placed: PlacedPosts = { before: [], after: new Map() };
  const starts = turns.map(turn => ({ key: turn.key, at: time(turn.at, now) }));
  for (const post of posts) {
    const at = time(post.postedAt, now);
    let owner: string | null = null;
    for (const turn of starts) {
      if (turn.at <= at) owner = turn.key;
      else break;
    }
    if (owner === null) {
      placed.before.push(post);
    } else {
      const list = placed.after.get(owner) ?? [];
      list.push(post);
      placed.after.set(owner, list);
    }
  }
  return placed;
}

/**
 * Task cards under their posts (§9.6): each row a post lists in `taskIds`, under the first post
 * that offers it and nowhere else. A task's own messages (`task_started`, `task_result`) name
 * their card and draw none, so a card shows once, where it was offered. A row the session
 * doesn't hold (the card is on another day's session) isn't drawn.
 */
export function placeTaskCards(posts: readonly ThreadPost[], rows: readonly HandoffView[]): Map<string, HandoffView[]> {
  const placed = new Map<string, HandoffView[]>();
  const byId = new Map(rows.map(row => [row.handoffId, row]));
  const drawn = new Set<string>();
  for (const post of posts) {
    if (isTaskUpdatePost(post)) continue;
    const cards: HandoffView[] = [];
    for (const id of post.taskIds ?? []) {
      const row = byId.get(id);
      if (!row || drawn.has(id)) continue;
      drawn.add(id);
      cards.push(row);
    }
    if (cards.length) placed.set(post.postId, cards);
  }
  return placed;
}

/**
 * One timestamp per burst, like a messages app: the first message, and any message more than
 * `gapMs` after the one before it, gets a label ("7:02 AM"); the rest get none.
 */
export function burstLabels(
  marks: readonly TimelineMark[],
  gapMs = BURST_GAP_MS,
  now = Date.now(),
  locale?: string,
): Map<string, string> {
  const labels = new Map<string, string>();
  const sorted = marks
    .map((mark, index) => ({ key: mark.key, at: time(mark.at, now), index }))
    .sort((a, b) => a.at - b.at || a.index - b.index);
  let previous: number | null = null;
  for (const mark of sorted) {
    if (previous === null || mark.at - previous > gapMs) {
      labels.set(mark.key, new Date(mark.at).toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' }));
    }
    previous = mark.at;
  }
  return labels;
}

function startOfDay(ms: number): number {
  const day = new Date(ms);
  day.setHours(0, 0, 0, 0);
  return day.getTime();
}

/** "Today", "Yesterday", a weekday within the week, else a short date. In the viewer's zone. */
export function dayLabel(at: string, now = Date.now(), locale?: string): string {
  const ms = Date.parse(at);
  if (Number.isNaN(ms)) return '';
  const days = Math.round((startOfDay(now) - startOfDay(ms)) / 86_400_000);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return new Date(ms).toLocaleDateString(locale, { weekday: 'long' });
  return new Date(ms).toLocaleDateString(locale, { weekday: 'short', month: 'short', day: 'numeric' });
}

/** The first non-empty line of a post, without list markers. */
export function firstLine(text: string): string {
  for (const raw of (text || '').split('\n')) {
    const line = raw.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, '').trim();
    if (line) return line;
  }
  return '';
}

/**
 * The one-line quote a reply to a post starts with (§5.5): part of the user's own message, so
 * the model knows which post "send it" means, and nothing new is sent.
 */
export function quoteLine(post: ThreadPost): string {
  const line = firstLine(post.parts?.[0] ?? post.text) || post.items[0]?.title || post.label;
  const cut = line.length > QUOTE_MAX_CHARS ? `${line.slice(0, QUOTE_MAX_CHARS - 1).trimEnd()}…` : line;
  return `> ${cut}`;
}

/** A post's bubbles: a brief's parts, else its whole text as one. */
export function postBubbles(post: ThreadPost): string[] {
  if (post.parts?.length) return post.parts;
  return post.text.trim() ? [post.text] : [];
}

/** A messages list's time: "7:02 AM" today, "Yesterday", a weekday this week, else "Nov 20". */
export function listTime(at: string | null | undefined, now = Date.now(), locale?: string): string {
  const ms = at ? Date.parse(at) : Number.NaN;
  if (Number.isNaN(ms)) return '';
  const days = Math.round((startOfDay(now) - startOfDay(ms)) / 86_400_000);
  if (days <= 0) return new Date(ms).toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' });
  if (days === 1) return 'Yesterday';
  if (days < 7) return new Date(ms).toLocaleDateString(locale, { weekday: 'short' });
  return new Date(ms).toLocaleDateString(locale, { month: 'short', day: 'numeric' });
}
