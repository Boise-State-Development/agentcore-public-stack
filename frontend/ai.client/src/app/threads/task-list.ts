import { HandoffView } from '../session/services/handoff/handoff.models';
import { taskCardState } from './task-card';

/**
 * The user's task list (chief-of-staff-thread.md §9.11), read from the same rows as the cards in
 * their threads. Pure, so the grouping is pinned by specs.
 */

/** What a task shows in the list. `review` is one that finished and the user hasn't marked done. */
export type TaskListState = 'suggested' | 'starting' | 'working' | 'waiting' | 'review' | 'stopped' | 'resolved';

export interface TaskGroups {
  /** Started and not marked done: what needs the user first, then what is still working. */
  active: HandoffView[];
  suggested: HandoffView[];
  resolved: HandoffView[];
}

/** Lower sorts first within Active. */
const ACTIVE_ORDER: Partial<Record<TaskListState, number>> = { waiting: 0, review: 1, stopped: 1, starting: 2, working: 2 };

/** The row's place in the list, or `null` for one the list doesn't show (Not now, or expired). */
export function taskListState(row: HandoffView, now = Date.now()): TaskListState | null {
  if (row.resolvedAt) return 'resolved';
  const state = taskCardState(row, now);
  switch (state) {
    case 'open':
      return 'suggested';
    case 'done':
      return 'review';
    case 'expired':
    case 'dismissed':
      return null;
    default:
      return state;
  }
}

export function groupTasks(rows: readonly HandoffView[], now = Date.now()): TaskGroups {
  const groups: TaskGroups = { active: [], suggested: [], resolved: [] };
  for (const row of rows) {
    const state = taskListState(row, now);
    if (state === null) continue;
    if (state === 'suggested' || state === 'resolved') groups[state].push(row);
    else groups.active.push(row);
  }
  const rank = (row: HandoffView): number => ACTIVE_ORDER[taskListState(row, now) ?? 'working'] ?? 2;
  // Array sort is stable, so each rank keeps the server's order, newest first.
  groups.active.sort((a, b) => rank(a) - rank(b));
  return groups;
}

export function taskListStateLine(state: TaskListState): string | null {
  switch (state) {
    case 'starting':
      return 'Starting…';
    case 'working':
      return 'Working on it…';
    case 'waiting':
      return 'Waiting for you';
    case 'review':
      return 'Ready for review';
    case 'stopped':
      return 'Stopped';
    default:
      return null;
  }
}

/** Starting or running: it can't be marked done or deleted yet, and its row is worth re-reading. */
export function taskIsWorking(state: TaskListState | null): boolean {
  return state === 'starting' || state === 'working';
}
