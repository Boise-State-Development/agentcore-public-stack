import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';
import { CdkMenu, CdkMenuGroup, CdkMenuItem, CdkMenuItemCheckbox, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroBell } from '@ng-icons/heroicons/outline';
import { TooltipDirective } from '../tooltip/tooltip.directive';
import { NotificationsService } from '../../services/notifications/notifications.service';
import {
  AppNotification,
  ItemFeedback,
  NEEDS_USER_NOTIFICATION_KINDS,
} from '../../services/notifications/notification.model';
import { ToastService } from '../../services/toast/toast.service';
import { SidenavService } from '../../services/sidenav/sidenav.service';
import { parseIso } from '../../utils/date';
import { personLabel } from '../../shared/utils/person';
import { SCHEDULE_STOPS } from '../../schedules/schedule-wording';
import { FEATURES } from '../../services/features';
import { QuotaStatusService } from '../../services/quota/quota-status.service';
import { QUOTA_NOTIFICATION_KINDS, QuotaRequestService } from '../../services/quota/quota-request.service';
import { formatAmount, formatQuotaDate, perPeriod } from '../../services/quota/quota-format';
import {
  decisionLine,
  expiresIn,
  needsUserExpired,
  needsUserReviewable,
  needsUserWaiting,
} from '../../services/notifications/needs-user';

/** Re-read on returning to the tab at most this often. */
const REFRESH_ON_FOCUS_MS = 60_000;

const ROLE_PHRASES: Record<string, string> = { editor: 'an editor', viewer: 'a viewer', owner: 'the owner' };

function describeSchedule(n: AppNotification, who: string, project: string): string {
  const label = typeof n.payload?.label === 'string' && n.payload.label ? ` “${n.payload.label}”` : '';
  const mine = !!n.payload?.createdBy && n.payload.createdBy === n.recipientEmail?.toLowerCase();
  const subject = mine ? `Your schedule${label}` : label ? `The schedule${label}` : 'A schedule';
  switch (n.payload?.reason) {
    case 'paused_by_editor':
      return `${who} paused your schedule${label} in ${project}.`;
    case 'deleted':
      return `${who} deleted your schedule${label} in ${project}.`;
  }
  const stop = SCHEDULE_STOPS[n.payload?.reason ?? ''];
  return stop ? `${subject} in ${project} stopped ${mine ? stop.mine : stop.theirs}.` : `${subject} in ${project} stopped.`;
}

/** A personal schedule the platform stopped: always the reader's own, never in a project. */
/**
 * The user's headless grant lapses soon (proactive-trust §5.1). Urgent in its last 24 hours,
 * when the one fix (renewing on Schedules, or signing in again) is still possible but not for long.
 */
export function describeConnectionExpiring(n: AppNotification, now: number = Date.now()): string {
  const expires = typeof n.payload?.expiresAt === 'string' ? Date.parse(n.payload.expiresAt) : NaN;
  if (Number.isNaN(expires)) return 'Your scheduled runs stop soon unless you renew them in Schedules.';
  const when = new Date(expires).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const line = `Your scheduled runs stop ${when} unless you renew them in Schedules.`;
  return expires - now <= 24 * 60 * 60 * 1000 ? `Urgent — ${line}` : line;
}

function describeOwnSchedule(n: AppNotification): string {
  const label = typeof n.payload?.label === 'string' && n.payload.label ? ` “${n.payload.label}”` : '';
  if (n.payload?.reason === 'budget') return describeBudget(n, label);
  const stop = SCHEDULE_STOPS[n.payload?.reason ?? ''];
  return stop ? `Your schedule${label} stopped ${stop.mine}.` : `Your schedule${label} stopped.`;
}

/**
 * A schedule that spent its daily budget (proactive-trust §4.2). A row with `resumesAt` is the
 * day's hold: the schedule stays on and runs again after its own midnight. One without is the
 * third day in a row, which paused it until the user resumes it. Amounts arrive as decimal strings.
 */
function describeBudget(n: AppNotification, label: string): string {
  const budget = amountOf(n.payload?.['maxCostPerDay']);
  const daily = budget !== null ? ` daily budget of $${budget.toFixed(2)}` : ' daily budget';
  if (typeof n.payload?.['resumesAt'] === 'string' && n.payload['resumesAt']) {
    return `Your schedule${label} reached its${daily}. It runs again tomorrow.`;
  }
  return `Your schedule${label} stopped after reaching its${daily} three days in a row. Resume it from Schedules.`;
}

function amountOf(value: unknown): number | null {
  const amount = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN;
  return Number.isFinite(amount) ? amount : null;
}

/** The quota kinds (quota-requests spec §5.3, §11.1). Amounts arrive as decimal strings. */
function describeQuota(n: AppNotification, periodType?: string | null): string {
  const per = perPeriod(periodType);
  const amount = amountOf(n.payload?.['amount']);
  const asked = amountOf(n.payload?.['requestedAmount']);
  const through = typeof n.payload?.['through'] === 'string' ? formatQuotaDate(n.payload['through'] as string) : '';
  const until = through ? ` through ${through}` : '';
  const standing = n.payload?.['standing'] === true;
  const fund = typeof n.payload?.['fundingLabel'] === 'string' && n.payload['fundingLabel'] ? ` to ${n.payload['fundingLabel']}` : '';
  switch (n.kind) {
    case 'quota_request_decided': {
      if (n.payload?.['outcome'] !== 'approved') return 'Your quota request was declined.';
      if (standing) {
        const cap = amount !== null ? `, up to ${formatAmount(amount)} ${per}` : ' with no cap';
        return `Your ongoing quota request was approved${cap}${until}.`;
      }
      const granted = amount !== null ? `Your quota was increased by ${formatAmount(amount)} ${per}${until}.` : 'Your quota request was approved.';
      return asked !== null && amount !== null && asked !== amount
        ? `${granted} You asked for ${formatAmount(asked)}; ${formatAmount(amount)} was approved.`
        : granted;
    }
    case 'quota_request_info_requested':
      return 'Your administrator asked for a funding source for your quota request.';
    case 'quota_extension_granted':
      if (standing) {
        const cap = amount !== null ? `, up to ${formatAmount(amount)} ${per}` : '';
        return `After your included quota, usage is now charged${fund}${cap}${until}.`;
      }
      return amount !== null ? `Your quota was increased by ${formatAmount(amount)} ${per}${until}.` : 'Your quota was increased.';
    case 'quota_extension_revoked':
      return 'An extension to your quota was ended.';
    case 'quota_request_submitted': {
      const who = typeof n.payload?.['userEmail'] === 'string' && n.payload['userEmail'] ? n.payload['userEmail'] : 'Someone';
      return amount !== null ? `${who} asked for ${formatAmount(amount)} more quota${until}.` : `${who} asked for more quota.`;
    }
    default:
      return 'You have a new notification.';
  }
}

/** The handoff kinds (handoffs spec §4.3): the Agent and where the work came from, never what was asked. */
function describeHandoff(n: AppNotification): string {
  const agent = typeof n.payload?.agentName === 'string' && n.payload.agentName ? n.payload.agentName : 'An agent';
  const title = typeof n.payload?.sourceTitle === 'string' ? n.payload.sourceTitle.trim() : '';
  const from = title ? `the handoff from “${title}”` : 'your handoff';
  switch (n.kind) {
    case 'handoff_needs_input':
      return `${agent} needs your input on ${from}.`;
    case 'handoff_done':
      return `${agent} finished ${from}.`;
    default:
      return `${agent} stopped before finishing ${from}.`;
  }
}

/**
 * A watcher's finding (quiet-watcher §3.5): "{label}: {title}", the schedule's label
 * and the model's short display line for it, with "Urgent — " ahead of a `now` one.
 */
function describeAgentItem(n: AppNotification): string {
  const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
  const label = text(n.payload?.label) || 'A watcher';
  const title = text(n.payload?.title) || 'found something new';
  const line = `${label}: ${title}`;
  return n.payload?.urgency === 'now' ? `Urgent — ${line}` : line;
}

/** A watcher's suggested instructions (proactive-trust §3.3). The text is never on the row. */
function describeAgentSuggestion(n: AppNotification): string {
  const label = typeof n.payload?.label === 'string' ? n.payload.label.trim() : '';
  return label ? `“${label}” suggests a change to what it tells you.` : 'A watcher suggests a change to what it tells you.';
}

export { needsUserExpired, needsUserWaiting };

/** What became of a needs-user row, or '' while it waits. */
function needsUserSuffix(n: AppNotification, now: number): string {
  if (needsUserExpired(n, now)) return 'Expired';
  const resolution = n.resolution;
  switch (resolution?.state) {
    case 'answered_elsewhere':
      return 'Answered in the conversation';
    case 'applying':
      return 'Applying…';
    case 'answered':
      return decisionLine(resolution.decision, resolution.outcome);
    default:
      return '';
  }
}

/**
 * A paused run (answer-from-inbox §3.9): "{label} is waiting for you: approve {tool}",
 * "…: {headline}" or "…: 2 things to answer", then what became of it once settled.
 */
export function describeAgentNeeds(n: AppNotification, now = Date.now()): string {
  const label = (typeof n.payload?.label === 'string' ? n.payload.label.trim() : '') || 'A scheduled run';
  const prompts = Array.isArray(n.payload?.prompts) ? n.payload.prompts : [];
  let what = 'something to answer';
  if (prompts.length > 1) {
    what = `${prompts.length} things to answer`;
  } else if (prompts.length === 1) {
    const prompt = prompts[0];
    if (prompt.kind === 'tool_approval' && prompt.toolName) what = `approve ${prompt.toolName}`;
    else if (prompt.headline) what = prompt.headline;
    else if (prompt.kind === 'browser_login') what = 'sign in to a site';
  }
  const line = `${label} is waiting for you: ${what}`;
  const suffix = needsUserSuffix(n, now);
  return suffix ? `${line} · ${suffix}` : line;
}

/**
 * The sentence a notification reads as. Actor and project fall back to neutral words.
 * `quotaPeriodType` words a quota amount (`per month` / `per day`); unknown reads as monthly.
 */
export function describeNotification(n: AppNotification, quotaPeriodType?: string | null): string {
  if (n.kind.startsWith('quota_')) return describeQuota(n, quotaPeriodType);
  if (n.kind.startsWith('handoff_')) return describeHandoff(n);
  if (n.kind === 'schedule_paused') return describeOwnSchedule(n);
  if (n.kind === 'connection_expiring') return describeConnectionExpiring(n);
  if (n.kind === 'agent_item') return describeAgentItem(n);
  if (n.kind === 'agent_suggestion') return describeAgentSuggestion(n);
  if (NEEDS_USER_NOTIFICATION_KINDS.has(n.kind)) return describeAgentNeeds(n);
  const who = personLabel(n.actorName, n.actorEmail) || 'Someone';
  const project = n.projectName || 'a project';
  const role = ROLE_PHRASES[n.payload?.role ?? ''] ?? (n.payload?.role ? `a ${n.payload.role}` : null);
  switch (n.kind) {
    case 'project_invited':
      return role ? `${who} added you to ${project} as ${role}.` : `${who} added you to ${project}.`;
    case 'project_role_changed':
      return role ? `${who} made you ${role} in ${project}.` : `${who} changed your role in ${project}.`;
    case 'project_removed':
      return `${who} removed you from ${project}.`;
    case 'project_ownership_transferred':
      return `${who} made you the owner of ${project}.`;
    case 'project_archived':
      return `${who} archived ${project}. It’s read-only until it’s restored.`;
    case 'project_restored':
      return `${who} restored ${project}.`;
    case 'project_member_left':
      return `${who} left ${project}.`;
    case 'project_proposal_pending':
      return `${who} proposed a change to “${n.payload?.slug || 'a memory file'}” in ${project}’s memory.`;
    case 'project_proposal_decided': {
      const file = n.payload?.slug || 'a memory file';
      return n.payload?.decision === 'approved'
        ? `${who} approved your change to “${file}” in ${project}.`
        : `${who} declined your change to “${file}” in ${project}.`;
    }
    case 'project_memory_maintenance': {
      const count = typeof n.payload?.fileCount === 'number' ? n.payload.fileCount : 0;
      const files = count === 1 ? '1 file' : count > 1 ? `${count} files` : 'some files';
      return `Memory maintenance that ${who} ran suggests changes to ${files} in ${project}’s memory.`;
    }
    case 'project_schedule_paused':
      return describeSchedule(n, who, project);
    case 'project_task_shared': {
      const title = typeof n.payload?.title === 'string' && n.payload.title ? n.payload.title : 'a conversation';
      return `${who} shared “${title}” with you in ${project}.`;
    }
    default:
      return 'You have a new notification.';
  }
}

/** Short relative time: "Just now", "5m", "3h", "2d", else a date. */
export function relativeTime(iso: string, now = Date.now()): string {
  const then = parseIso(iso).getTime();
  const mins = Math.floor((now - then) / 60_000);
  if (mins < 1) return 'Just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return parseIso(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

/**
 * The notification bell beside the user menu (shared-projects §6, PR-1.8c).
 *
 * The badge reads `unreadCount` from `GET /notifications`. The list loads with
 * the sidebar, again whenever the menu opens, and when the tab comes back into
 * view (at most once a minute) — there is no push channel, so that is how an
 * invitation sent while the tab sat in the background shows up.
 *
 * Opening a notification marks it read and, unless it says you were removed,
 * takes you to what it is about: a handoff's conversation, or the project (its Members tab when someone left).
 * A scheduled run waiting on you stays unread until it is answered, and opens the review dialog
 * where it can be answered there (answer-from-inbox §3.9). The panel shows the newest 20; the inbox keeps 90
 * days, and older entries are not worth a pager in a menu.
 */
@Component({
  selector: 'app-notification-bell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CdkMenuTrigger, CdkMenu, CdkMenuGroup, CdkMenuItem, CdkMenuItemCheckbox, NgIcon, TooltipDirective],
  providers: [provideIcons({ heroBell })],
  host: {
    class: 'block',
    '(document:visibilitychange)': 'onVisibilityChange()',
  },
  template: `
    <button
      type="button"
      [cdkMenuTriggerFor]="panel"
      [cdkMenuPosition]="positions"
      (cdkMenuOpened)="onOpened()"
      [appTooltip]="'Notifications'"
      appTooltipPosition="top"
      [attr.aria-label]="buttonLabel()"
      class="relative flex size-9 items-center justify-center rounded-2xl text-gray-500 transition-colors hover:bg-gray-200/60 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-300 dark:text-gray-400 dark:hover:bg-white/5 dark:hover:text-white"
    >
      <ng-icon name="heroBell" class="size-5" aria-hidden="true" />
      @if (unreadCount() > 0) {
        <span
          class="absolute top-0.5 right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary-accessible px-1 text-[10px]/4 font-semibold text-white ring-2 ring-gray-100 dark:ring-gray-900"
          aria-hidden="true"
        >{{ badge() }}</span>
      }
    </button>

    <ng-template #panel>
      <div
        cdkMenu
        class="notification-panel w-80 max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl bg-white shadow-lg ring-1 ring-black/5 focus:outline-hidden dark:bg-gray-800 dark:ring-white/10"
        aria-label="Notifications"
      >
        <!-- A plain div, not a <p>: a menu may own only menu items, and the menu's
             aria-label already names it for assistive technology. -->
        <div class="border-b border-gray-200 px-4 py-2.5 text-sm/6 font-semibold text-gray-900 dark:border-gray-700 dark:text-white">
          Notifications
        </div>

        <div class="max-h-96 overflow-y-auto py-1">
          @if (status(); as state) {
            <!-- Loading, error and empty are a disabled menu item, never bare text: a
                 menu with no items fails axe (aria-required-children), and most inboxes
                 are empty. CDK keeps disabled items focusable, as the APG menu pattern
                 asks, so this is where keyboard focus lands and what a screen reader
                 reads on open, and it cannot be activated. -->
            <div
              cdkMenuItem
              cdkMenuItemDisabled
              data-testid="notification-status"
              class="block cursor-default px-4 text-center text-sm/6 text-gray-600 focus:bg-gray-50 focus:outline-hidden dark:text-gray-400 dark:focus:bg-gray-700 dark:focus:text-gray-300"
              [class.py-3]="state === 'loading'"
              [class.py-6]="state !== 'loading'"
            >
              @if (state === 'loading') {
                <span class="block h-10 animate-pulse rounded-xl bg-gray-100 dark:bg-gray-700" aria-hidden="true"></span>
                <span class="sr-only">Loading notifications…</span>
              } @else if (state === 'error') {
                {{ error() }}
              } @else {
                You’re all caught up.
              }
            </div>
          } @else {
            @for (n of notifications(); track n.notificationId) {
              <button
                cdkMenuItem
                type="button"
                (cdkMenuItemTriggered)="open(n)"
                class="flex w-full items-start gap-2.5 px-4 py-2.5 text-left hover:bg-gray-50 focus:bg-gray-50 focus:outline-hidden dark:hover:bg-gray-700 dark:focus:bg-gray-700"
              >
                <span
                  class="mt-2 size-2 shrink-0 rounded-full"
                  [class]="n.readAt ? 'bg-transparent' : 'bg-primary-accessible dark:bg-primary-400'"
                  aria-hidden="true"
                ></span>
                <span class="min-w-0 flex-1">
                  <span class="block text-sm/5 text-gray-900 dark:text-white" [class.font-medium]="!n.readAt">
                    {{ describe(n) }}
                    @if (!n.readAt) {
                      <span class="sr-only">(unread)</span>
                    }
                  </span>
                  @if (noteOf(n); as note) {
                    <span class="mt-0.5 line-clamp-2 block text-xs/5 text-gray-700 italic dark:text-gray-300">“{{ note }}”</span>
                  }
                  <span class="block text-xs/5 text-gray-600 dark:text-gray-300">{{ when(n) }}</span>
                </span>
              </button>
              @if (offersFeedback(n)) {
                <!-- Not useful / Useful on a watcher's finding (proactive-trust §3.2): menu item
                     checkboxes in a named group, so the menu still owns only menu items. Space marks
                     and keeps the panel open; a click marks and closes it, with a toast to say so. -->
                <div
                  cdkMenuGroup
                  [attr.aria-label]="'Feedback on ' + describe(n)"
                  class="-mt-1 flex flex-wrap gap-2 pr-4 pb-2.5 pl-[2.125rem]"
                  data-testid="item-feedback"
                >
                  @for (choice of feedbackChoices; track choice.value) {
                    <button
                      cdkMenuItemCheckbox
                      type="button"
                      [cdkMenuItemChecked]="n.feedback === choice.value"
                      (cdkMenuItemTriggered)="giveFeedback(n, choice.value)"
                      class="rounded-2xl border px-2.5 py-0.5 text-xs/5 font-medium focus:outline-hidden focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-300"
                      [class]="n.feedback === choice.value
                        ? 'border-primary-accessible bg-primary-accessible text-white'
                        : 'border-gray-300 text-gray-700 hover:bg-gray-100 focus:bg-gray-100 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700 dark:focus:bg-gray-700'"
                    >
                      {{ choice.label }}
                    </button>
                  }
                </div>
              }
            }
          }
        </div>

        <!-- Below the list, so the menu's first item (focused on keyboard open) is
             the newest notification, inside the scroll region. -->
        @if (unreadCount() > 0) {
          <div class="border-t border-gray-200 px-2 py-1.5 dark:border-gray-700">
            <button
              cdkMenuItem
              type="button"
              (cdkMenuItemTriggered)="markAllRead()"
              class="w-full rounded-2xl px-2 py-1 text-center text-xs/5 font-medium text-primary-accessible hover:bg-gray-100 focus:bg-gray-100 focus:outline-hidden dark:text-primary-50 dark:hover:bg-gray-700 dark:focus:bg-gray-700"
            >
              Mark all as read
            </button>
          </div>
        }
      </div>
    </ng-template>
  `,
  styles: `
    .notification-panel {
      animation: notification-panel-in 150ms ease-out;
    }
    @keyframes notification-panel-in {
      from { opacity: 0; transform: translateY(0.25rem); }
      to { opacity: 1; transform: translateY(0); }
    }
    @media (prefers-reduced-motion: reduce) {
      .notification-panel { animation: none; }
    }
  `,
})
export class NotificationBellComponent {
  private service = inject(NotificationsService);
  private router = inject(Router);
  private sidenav = inject(SidenavService);
  private features = inject(FEATURES);
  private injector = inject(Injector);
  private toast = inject(ToastService);

  protected readonly feedbackChoices: ReadonlyArray<{ value: ItemFeedback; label: string }> = [
    { value: 'not_useful', label: 'Not useful' },
    { value: 'useful', label: 'Useful' },
  ];

  /** Created once a quota notification is listed, for its period word; never for anyone else. */
  private readonly quotaStatus = signal<QuotaStatusService | null>(null);

  protected readonly notifications = this.service.notifications;
  protected readonly unreadCount = this.service.unreadCount;
  protected readonly error = this.service.error;
  protected readonly ready = this.service.ready;

  /** What the panel shows instead of the list, or null when it shows the list. */
  protected readonly status = computed<'error' | 'loading' | 'empty' | null>(() => {
    const empty = this.notifications().length === 0;
    if (this.error() && empty) return 'error';
    if (!this.ready()) return 'loading';
    return empty ? 'empty' : null;
  });

  private readonly menu = viewChild(CdkMenu);

  protected readonly badge = computed(() => (this.unreadCount() > 9 ? '9+' : String(this.unreadCount())));
  protected readonly buttonLabel = computed(() => {
    const n = this.unreadCount();
    return n === 0 ? 'Notifications' : `Notifications, ${n} unread`;
  });

  /** Opens upward from the sidebar footer, like the user menu beside it. */
  protected readonly positions: ConnectedPosition[] = [
    { originX: 'end', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetX: 8, offsetY: -8 },
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -8 },
  ];

  private lastRefresh = 0;

  constructor() {
    void this.refresh();
    if (this.features.quotaRequests) this.followQuotaNotifications();
  }

  /**
   * A new quota notification (a decision, a grant, a request for a funding
   * source) re-reads the quota status and the request list, so the Usage page and
   * the composer show it at once (quota-requests spec §10.3). The first load only
   * sets the baseline: what was already in the inbox changed nothing new.
   */
  private followQuotaNotifications(): void {
    let seen: Set<string> | null = null;
    effect(() => {
      const quota = this.notifications().filter(n => QUOTA_NOTIFICATION_KINDS.has(n.kind));
      untracked(() => {
        if (quota.length && !this.quotaStatus()) this.quotaStatus.set(this.injector.get(QuotaStatusService));
        const fresh = seen ? quota.filter(n => !seen!.has(n.notificationId)) : [];
        seen = new Set(quota.map(n => n.notificationId));
        if (fresh.length) {
          const requests = this.injector.get(QuotaRequestService);
          for (const n of fresh) requests.onQuotaNotification(n.kind);
        }
      });
    });
  }

  protected describe(n: AppNotification): string {
    return describeNotification(n, this.quotaStatus()?.status.value()?.periodType);
  }

  /** The note left with a share, a decision or a quota request, if there is one. */
  protected noteOf(n: AppNotification): string | null {
    if (n.kind === 'quota_extension_revoked') {
      return typeof n.payload?.reason === 'string' && n.payload.reason ? n.payload.reason : null;
    }
    const noted =
      n.kind === 'project_task_shared' ||
      n.kind === 'project_proposal_decided' ||
      (n.kind.startsWith('quota_') && n.kind !== 'quota_request_submitted');
    return noted && typeof n.payload?.note === 'string' && n.payload.note ? n.payload.note : null;
  }

  /** When it arrived, and for a run still waiting on the user, when its pause expires (§3.8). */
  protected when(n: AppNotification): string {
    const arrived = relativeTime(n.createdAt);
    if (!needsUserWaiting(n)) return arrived;
    const expiry = expiresIn(n.payload?.expiresAt);
    return expiry ? `${arrived} · ${expiry}` : arrived;
  }

  /** A watcher's finding takes Not useful and Useful while proactive runs are on. */
  protected offersFeedback(n: AppNotification): boolean {
    return this.features.proactiveRuns && n.kind === 'agent_item';
  }

  /** Mark a finding, or clear the mark by choosing it again. A refused mark goes back, with a toast. */
  protected async giveFeedback(n: AppNotification, choice: ItemFeedback): Promise<void> {
    const value = n.feedback === choice ? null : choice;
    const kept = await this.service.setFeedback(n, value);
    if (!kept) {
      this.toast.error('Couldn’t save that', 'Try again in a moment.');
      return;
    }
    if (value === null) {
      this.toast.info('Mark removed');
      return;
    }
    const word = value === 'useful' ? 'Useful' : 'Not useful';
    this.toast.success(`Marked ${word}`, 'The watcher uses your marks to suggest better instructions. Nothing changes until you accept one.');
  }

  protected onOpened(): void {
    void this.refresh().then(() => this.keepFocusInMenu());
  }

  /**
   * The status item holds focus while the panel is loading or empty. If the
   * refresh that opening starts brings notifications, it is replaced by the list
   * and focus falls to the page; put it back on the newest notification.
   */
  private keepFocusInMenu(): void {
    const active = document.activeElement;
    if (!active || active === document.body) {
      this.menu()?.focusFirstItem('keyboard');
    }
  }

  protected onVisibilityChange(): void {
    if (document.visibilityState === 'visible' && Date.now() - this.lastRefresh > REFRESH_ON_FOCUS_MS) {
      void this.refresh();
    }
  }

  private refresh(): Promise<void> {
    this.lastRefresh = Date.now();
    return this.service.refresh();
  }

  protected markAllRead(): void {
    void this.service.markAllRead();
  }

  protected open(n: AppNotification): void {
    // A wait stays unread until it is answered or expires, so the badge counts it; the server
    // settles it. Only while proactive runs are on, since nothing settles it otherwise.
    // A suggestion likewise stays unread until it is accepted or dismissed, which settles it.
    const settledByServer = needsUserWaiting(n) || n.kind === 'agent_suggestion';
    if (!(this.features.proactiveRuns && settledByServer)) void this.service.markRead(n);
    // A handoff entry opens where the answer is: the source, at the handoff row, for a prompt it
    // relays; otherwise the Agent's conversation, which marks its other entries read. The handoff
    // service loads on demand: the bell is in the initial bundle and the chat stack isn't.
    if (n.kind.startsWith('handoff_')) {
      const { handoffId, sourceSessionId, targetSessionId, agentId, waitingKind } = n.payload ?? {};
      if (this.features.handoffs && handoffId && sourceSessionId && targetSessionId && agentId) {
        this.sidenav.close();
        void import('../../session/services/handoff/handoff-notification.service').then(({ HandoffNotificationService }) =>
          this.injector.get(HandoffNotificationService).openFromInbox({
            handoffId,
            sourceSessionId,
            targetSessionId,
            agentId,
            kind: n.kind,
            waitingKind,
          }),
        );
      }
      return;
    }
    // A quota notification opens Settings → Usage, where the request and the
    // limit it changed are; a reader re-reads both on the way.
    if (n.kind.startsWith('quota_') && n.kind !== 'quota_request_submitted') {
      if (this.features.quotaRequests) this.injector.get(QuotaRequestService).onQuotaNotification(n.kind);
      void this.router.navigate(['/settings', 'usage']);
      this.sidenav.close();
      return;
    }
    // A revoked share lands on /shared's "no longer shared" state, not an error.
    if (n.kind === 'project_task_shared' && typeof n.payload?.shareId === 'string') {
      void this.router.navigate(['/shared', n.payload.shareId]);
      this.sidenav.close();
      return;
    }
    // A pending proposal (or a maintenance run's) opens the Memory tab's review
    // queue; a decision, the file it was about.
    if ((n.kind === 'project_proposal_pending' || n.kind === 'project_memory_maintenance') && n.projectId) {
      void this.router.navigate(['/projects', n.projectId, 'memory'], { queryParams: { view: 'review' } });
      this.sidenav.close();
      return;
    }
    if (n.kind === 'project_proposal_decided' && n.projectId) {
      const file = typeof n.payload?.slug === 'string' ? n.payload.slug : undefined;
      void this.router.navigate(['/projects', n.projectId, 'memory'], { queryParams: file ? { file } : {} });
      this.sidenav.close();
      return;
    }
    // A watcher's finding opens the run's conversation; without one, the schedule's
    // own page where the build has it, else the schedules list.
    if (n.kind === 'agent_item') {
      const { sessionId, scheduleId } = n.payload ?? {};
      if (typeof sessionId === 'string' && sessionId) {
        void this.router.navigate(['/s', sessionId]);
      } else if (this.features.proactiveRuns && typeof scheduleId === 'string' && scheduleId) {
        void this.router.navigate(['/schedules', scheduleId]);
      } else {
        void this.router.navigate(['/schedules']);
      }
      this.sidenav.close();
      return;
    }
    // A watcher's suggestion opens its review dialog (proactive-trust §3.3), loaded on demand.
    if (n.kind === 'agent_suggestion') {
      const { scheduleId, suggestionId, label } = n.payload ?? {};
      if (this.features.proactiveRuns && typeof scheduleId === 'string' && scheduleId) {
        void import('../../schedules/services/instruction-suggestion.service').then(({ InstructionSuggestionService }) =>
          this.injector.get(InstructionSuggestionService).review({
            scheduleId,
            suggestionId: typeof suggestionId === 'string' ? suggestionId : null,
            label: typeof label === 'string' ? label : null,
          }),
        );
      } else {
        void this.router.navigate(['/schedules']);
        this.sidenav.close();
      }
      return;
    }
    // A paused run that can be answered here opens the review dialog (answer-from-inbox §3.9).
    // Any other one (settled, expired, or waiting on a sign-in) opens its conversation. The
    // dialog loads on demand: it renders the chat's prompt cards, which the bell's bundle hasn't.
    if (NEEDS_USER_NOTIFICATION_KINDS.has(n.kind)) {
      const { sessionId, scheduleId } = n.payload ?? {};
      if (this.features.proactiveRuns && needsUserReviewable(n)) {
        void import('../../schedules/services/inbox-answer.service').then(({ InboxAnswerService }) =>
          this.injector.get(InboxAnswerService).review(n),
        );
        return;
      }
      if (typeof sessionId === 'string' && sessionId) {
        void this.router.navigate(['/s', sessionId]);
      } else if (this.features.proactiveRuns && typeof scheduleId === 'string' && scheduleId) {
        void this.router.navigate(['/schedules', scheduleId]);
      } else {
        void this.router.navigate(['/schedules']);
      }
      this.sidenav.close();
      return;
    }
    // A stopped personal schedule opens /schedules, where it can be resumed.
    if (n.kind === 'schedule_paused' || n.kind === 'connection_expiring') {
      void this.router.navigate(['/schedules']);
      this.sidenav.close();
      return;
    }
    // A stopped schedule opens the project's Schedules dialog; a deleted one has
    // nothing left to show there, so it opens the project.
    if (n.kind === 'project_schedule_paused' && n.projectId && n.payload?.reason !== 'deleted') {
      void this.router.navigate(['/projects', n.projectId, 'schedules']);
      this.sidenav.close();
      return;
    }
    if (n.kind !== 'project_removed' && n.projectId) {
      const path = n.kind === 'project_member_left' ? ['/projects', n.projectId, 'members'] : ['/projects', n.projectId];
      void this.router.navigate(path);
      this.sidenav.close();
    }
  }
}
