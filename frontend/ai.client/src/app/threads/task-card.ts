import { HandoffView } from '../session/services/handoff/handoff.models';

/**
 * A standing thread's task card (chief-of-staff-thread.md §9.1, §9.6), read from its handoff row.
 * Pure, so the mapping is pinned by specs.
 */
export type TaskCardState =
  | 'open'
  | 'starting'
  | 'working'
  | 'waiting'
  | 'done'
  | 'stopped'
  | 'expired'
  | 'dismissed';

/** The longest prompt Run takes (`TASK_RUN_PROMPT_MAX_CHARS` on app-api). */
export const TASK_PROMPT_MAX_CHARS = 4000;

/** What kind of work a card offers. It picks the card's icon and its small label. */
export type TaskKind = 'reply' | 'calendar' | 'other';

/** The longest proposal a card shows (the row's own cap). */
export const TASK_PROPOSAL_MAX_CHARS = 1000;
/** A collapsed proposal shows this many lines. */
export const TASK_PROPOSAL_CLAMP_LINES = 6;
/** Past this many characters a proposal is taken to run over the clamp where it can't be measured. */
const TASK_PROPOSAL_LONG_CHARS = 360;

/** The worker writes this status line when it puts away the oldest of too many open cards. */
const EXPIRED_STATUS_LINE = 'Expired';

/**
 * What a card shows now:
 * - `open` and not yet run → Start / Not now; past `expiresAt` it is expired instead.
 * - `runClaimedAt` on a row still `open` → starting: Start (or the sheet's Run) was pressed, the
 *   task's first turn hasn't accepted it yet.
 * - `running` → working; `needs_input` → waiting for the user, in its side thread.
 * - `done`, `stopped` (and an `abandoned` one, which never finished) as they are.
 * - `dismissed` with the worker's "Expired" line is expired; any other dismissal is the user's Not now.
 */
export function taskCardState(row: HandoffView, now = Date.now()): TaskCardState {
  switch (row.status) {
    case 'open': {
      if (row.runClaimedAt) return 'starting';
      const expires = row.expiresAt ? Date.parse(row.expiresAt) : Number.NaN;
      return !Number.isNaN(expires) && expires <= now ? 'expired' : 'open';
    }
    case 'running':
      return 'working';
    case 'needs_input':
      return 'waiting';
    case 'done':
      return 'done';
    case 'dismissed':
      return row.statusLine === EXPIRED_STATUS_LINE ? 'expired' : 'dismissed';
    default:
      return 'stopped';
  }
}

/** The row's `taskKind`. Absent or one this build doesn't know is `other`. */
export function taskKind(row: Pick<HandoffView, 'taskKind'>): TaskKind {
  return row.taskKind === 'reply' || row.taskKind === 'calendar' ? row.taskKind : 'other';
}

/** The small label beside the card's icon. */
export function taskKindLabel(kind: TaskKind): string {
  switch (kind) {
    case 'reply':
      return 'Draft reply';
    case 'calendar':
      return 'Calendar';
    default:
      return 'Suggestion';
  }
}

/** The heading over the proposal: what the block under it is. */
export function taskProposalLabel(kind: TaskKind): string {
  switch (kind) {
    case 'reply':
      return 'The draft';
    case 'calendar':
      return 'The changes';
    default:
      return 'The plan';
  }
}

/**
 * The card's proposal as it is shown: plain text, line breaks kept, cut to the row's cap. Empty
 * when the row has none.
 */
export function taskProposal(row: Pick<HandoffView, 'proposal'>): string {
  const text = typeof row.proposal === 'string' ? row.proposal.replace(/\r\n?/g, '\n').trim() : '';
  return text.length > TASK_PROPOSAL_MAX_CHARS ? `${text.slice(0, TASK_PROPOSAL_MAX_CHARS - 1).trimEnd()}…` : text;
}

/**
 * Whether a proposal likely runs past the clamp, from its text alone. The card measures the real
 * block where it can; this is the answer before it has, and where nothing is laid out.
 */
export function taskProposalLooksLong(text: string): boolean {
  return text.split('\n').length > TASK_PROPOSAL_CLAMP_LINES || text.length > TASK_PROPOSAL_LONG_CHARS;
}

/**
 * The post a card's change of state means the thread now has, or is about to: "I've started."
 * once the task's first turn took the card, and its result once it finished. `any` is a change
 * that posts something this can't name (a waiting card). `null` is a change that posts nothing.
 * The thread's posts never stream, so the card re-reads them on these.
 */
export function taskPostExpected(before: TaskCardState, after: TaskCardState): 'task_started' | 'task_result' | 'any' | null {
  if (!taskCardInFlight(before) || before === after) return null;
  switch (after) {
    case 'working':
      return 'task_started';
    case 'done':
    case 'stopped':
      return 'task_result';
    case 'waiting':
      return 'any';
    default:
      return null;
  }
}

/** The card's state line, or `null` while it still offers Start. */
export function taskCardStateLine(state: TaskCardState): string | null {
  switch (state) {
    case 'starting':
      return 'Starting…';
    case 'working':
      return 'Working on it…';
    case 'waiting':
      return 'Waiting for you';
    case 'done':
      return 'Done';
    case 'stopped':
      return 'Stopped';
    case 'expired':
      return 'Expired';
    default:
      return null;
  }
}

/** Whether the card is still moving, so its row is worth re-reading. */
export function taskCardInFlight(state: TaskCardState): boolean {
  return state === 'starting' || state === 'working';
}
