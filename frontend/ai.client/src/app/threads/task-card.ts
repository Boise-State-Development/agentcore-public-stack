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

/** The worker writes this status line when it puts away the oldest of too many open cards. */
const EXPIRED_STATUS_LINE = 'Expired';

/**
 * What a card shows now:
 * - `open` and not yet run → Approve / Not now; past `expiresAt` it is expired instead.
 * - `runClaimedAt` on a row still `open` → starting: Run was pressed, the task's first turn hasn't
 *   accepted it yet.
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

/** The card's state line, or `null` while it still offers Approve. */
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
