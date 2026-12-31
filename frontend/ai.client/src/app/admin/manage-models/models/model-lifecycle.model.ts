/** What AWS says about a model it is retiring. Mirrors `admin/model_lifecycle/routes.py`. */
export interface ModelLifecycleNotice {
  modelId: string;
  name: string;
  /** False for a model only the platform's code names, which has no row on this page. */
  inCatalog: boolean;
  state: 'legacy' | 'end_of_life';
  needsAction: boolean;
  message: string;
  legacyOn?: string | null;
  extendedAccessOn?: string | null;
  endOfLifeOn?: string | null;
}

export interface ModelLifecycleResponse {
  /** Null before the first daily check has run. */
  checkedAt: string | null;
  notices: ModelLifecycleNotice[];
  /** Models AWS publishes no lifecycle for, so nothing here can warn about them. */
  untracked: string[];
}

/** The row badge. AWS's own words, so an admin can look them up. */
export function lifecycleBadge(notice: ModelLifecycleNotice): string {
  return notice.state === 'end_of_life' ? 'Ended by AWS' : 'AWS Legacy';
}

export interface LifecycleCheckStatus {
  text: string;
  /** The daily check has missed at least one run. */
  overdue: boolean;
}

const OVERDUE_MS = 2 * 24 * 60 * 60 * 1000;

export function lifecycleCheckStatus(checkedAt: string | null, now: Date): LifecycleCheckStatus {
  if (!checkedAt) {
    return { text: 'AWS retirement dates have not been checked yet.', overdue: false };
  }
  const checked = new Date(checkedAt);
  const when = checked.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' });
  const overdue = now.getTime() - checked.getTime() > OVERDUE_MS;
  return {
    text: overdue
      ? `AWS retirement dates were last checked ${when}. The daily check may have stopped.`
      : `AWS retirement dates last checked ${when}.`,
    overdue,
  };
}
