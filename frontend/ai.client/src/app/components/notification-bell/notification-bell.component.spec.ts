import { describe, it, expect, beforeEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Router, provideRouter } from '@angular/router';
import {
  NotificationBellComponent,
  describeAgentNeeds,
  describeConnectionExpiring,
  describeNotification,
  needsUserExpired,
  relativeTime,
} from './notification-bell.component';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { AppNotification } from '../../services/notifications/notification.model';
import { SidenavService } from '../../services/sidenav/sidenav.service';
import { FEATURES } from '../../services/features';
import { QuotaRequestService } from '../../services/quota/quota-request.service';
import { QuotaStatusService } from '../../services/quota/quota-status.service';
import { environment } from '../../../environments/environment';
import { HandoffNotificationService } from '../../session/services/handoff/handoff-notification.service';
import { InboxAnswerService } from '../../schedules/services/inbox-answer.service';
import { InstructionSuggestionService } from '../../schedules/services/instruction-suggestion.service';
import { ToastService } from '../../services/toast/toast.service';

function notif(over: Partial<AppNotification> = {}): AppNotification {
  return {
    notificationId: 'n1', recipientEmail: 'me@x.edu', kind: 'project_invited', projectId: 'prj_1',
    projectName: 'Enrollment Sync', actorEmail: 'ann@x.edu', payload: { role: 'editor' },
    createdAt: '2026-09-24T00:00:00Z', readAt: null, ...over,
  };
}

describe('describeConnectionExpiring (proactive-trust §5.1)', () => {
  const now = Date.parse('2026-12-01T12:00:00Z');
  const row = (expiresAt: string) =>
    notif({ kind: 'connection_expiring', projectId: null, projectName: null, actorEmail: null, payload: { scope: 'grant', expiresAt, scheduleCount: 3 } });

  it('names the day the runs stop and where to renew', () => {
    const text = describeConnectionExpiring(row('2026-12-03T18:00:00Z'), now);
    expect(text).toMatch(/^Your scheduled runs stop .+ unless you renew them in Schedules\.$/);
  });

  it('is urgent in its last day', () => {
    expect(describeConnectionExpiring(row('2026-12-02T06:00:00Z'), now)).toMatch(/^Urgent — /);
  });

  it('reads sensibly without a date', () => {
    expect(describeConnectionExpiring(notif({ kind: 'connection_expiring', payload: {} }), now)).toBe(
      'Your scheduled runs stop soon unless you renew them in Schedules.',
    );
  });
});

describe('describeNotification', () => {
  it.each([
    [notif(), 'ann@x.edu added you to Enrollment Sync as an editor.'],
    [notif({ kind: 'project_role_changed', payload: { role: 'viewer' } }), 'ann@x.edu made you a viewer in Enrollment Sync.'],
    [notif({ kind: 'project_removed', payload: {} }), 'ann@x.edu removed you from Enrollment Sync.'],
    [notif({ kind: 'project_ownership_transferred', payload: {} }), 'ann@x.edu made you the owner of Enrollment Sync.'],
    [notif({ kind: 'project_archived', payload: {} }), 'ann@x.edu archived Enrollment Sync. It’s read-only until it’s restored.'],
    [notif({ kind: 'project_restored', payload: {} }), 'ann@x.edu restored Enrollment Sync.'],
    [notif({ kind: 'project_member_left', payload: { role: 'viewer' } }), 'ann@x.edu left Enrollment Sync.'],
    [notif({ kind: 'project_task_shared', payload: { shareId: 'sh-1', title: 'Vendor reply' } }), 'ann@x.edu shared “Vendor reply” with you in Enrollment Sync.'],
    [notif({ kind: 'project_task_shared', payload: { shareId: 'sh-1' } }), 'ann@x.edu shared “a conversation” with you in Enrollment Sync.'],
    [notif({ kind: 'project_proposal_pending', payload: { proposalId: 'p1', slug: 'sis' } }), 'ann@x.edu proposed a change to “sis” in Enrollment Sync’s memory.'],
    [notif({ kind: 'project_proposal_decided', payload: { slug: 'sis', decision: 'approved' } }), 'ann@x.edu approved your change to “sis” in Enrollment Sync.'],
    [notif({ kind: 'project_proposal_decided', payload: { slug: 'sis', decision: 'rejected' } }), 'ann@x.edu declined your change to “sis” in Enrollment Sync.'],
    [notif({ kind: 'project_memory_maintenance', payload: { runId: 'r1', fileCount: 3 } }), 'Memory maintenance that ann@x.edu ran suggests changes to 3 files in Enrollment Sync’s memory.'],
    [notif({ kind: 'project_memory_maintenance', payload: { runId: 'r1', fileCount: 1 } }), 'Memory maintenance that ann@x.edu ran suggests changes to 1 file in Enrollment Sync’s memory.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'member_removed', createdBy: 'me@x.edu' } }), 'Your schedule “Weekly status” in Enrollment Sync stopped because you’re no longer a member.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'not_editor', createdBy: 'ed@x.edu' } }), 'The schedule “Weekly status” in Enrollment Sync stopped because its creator is no longer an editor.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'reauth_required', createdBy: 'me@x.edu' } }), 'Your schedule “Weekly status” in Enrollment Sync stopped until you turn scheduled runs back on in Schedules.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'paused_by_editor', createdBy: 'me@x.edu' } }), 'ann@x.edu paused your schedule “Weekly status” in Enrollment Sync.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'deleted', createdBy: 'me@x.edu' } }), 'ann@x.edu deleted your schedule “Weekly status” in Enrollment Sync.'],
    [notif({ kind: 'project_schedule_paused', payload: { label: 'Weekly status', reason: 'max_runs_per_day_exceeded', createdBy: 'ed@x.edu' } }), 'The schedule “Weekly status” in Enrollment Sync stopped after reaching its daily run limit.'],
    [notif({ kind: 'project_schedule_paused', payload: { reason: 'something_new' } }), 'A schedule in Enrollment Sync stopped.'],
    // A personal schedule the platform stopped: always the reader's own, never in a project.
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'Morning Briefing', reason: 'repeated_failures' } }), 'Your schedule “Morning Briefing” stopped after failing several times in a row.'],
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'Inbox watcher', reason: 'budget', urgency: 'fyi', spendToday: '0.52', maxCostPerDay: '0.50', daysAtLimit: 1, resumesAt: '2026-11-28T07:00:00Z' } }), 'Your schedule “Inbox watcher” reached its daily budget of $0.50. It runs again tomorrow.'],
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'Inbox watcher', reason: 'budget', urgency: 'fyi', spendToday: '0.51', maxCostPerDay: '0.50', daysAtLimit: 3 } }), 'Your schedule “Inbox watcher” stopped after reaching its daily budget of $0.50 three days in a row. Resume it from Schedules.'],
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'Morning Briefing', reason: 'oauth_required' } }), 'Your schedule “Morning Briefing” stopped until you reconnect a tool it uses.'],
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', reason: 'reauth_required' } }), 'Your schedule stopped until you turn scheduled runs back on in Schedules.'],
    [notif({ kind: 'schedule_paused', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'Morning Briefing', reason: 'something_new' } }), 'Your schedule “Morning Briefing” stopped.'],
    // A watcher's finding: the schedule's label and the finding's title, Urgent ahead of a `now` one.
    [notif({ kind: 'agent_item', actorEmail: null, projectId: null, projectName: null, payload: { scheduleId: 's1', runId: 'r1', sessionId: 'x', label: 'GitHub watch', title: 'PR 2401 needs your review', urgency: 'today', key: 'k' } }), 'GitHub watch: PR 2401 needs your review'],
    [notif({ kind: 'agent_item', actorEmail: null, projectId: null, projectName: null, payload: { label: 'GitHub watch', title: 'Build is failing on main', urgency: 'now' } }), 'Urgent — GitHub watch: Build is failing on main'],
    [notif({ kind: 'agent_item', actorEmail: null, projectId: null, projectName: null, payload: { title: 'New reply', urgency: 'fyi' } }), 'A watcher: New reply'],
    [notif({ kind: 'agent_item', actorEmail: null, projectId: null, projectName: null, payload: { label: 'Inbox watch', title: '  ' } }), 'Inbox watch: found something new'],
    [notif({ kind: 'agent_item', actorEmail: null, projectId: null, projectName: null, payload: {} }), 'A watcher: found something new'],
    [notif({ actorEmail: null, projectName: null, payload: {} }), 'Someone added you to a project.'],
    [notif({ actorName: 'Ann Lee' }), 'Ann Lee added you to Enrollment Sync as an editor.'],
  ])('%#: reads as a sentence', (n, text) => {
    expect(describeNotification(n)).toBe(text);
  });

  it.each([
    [notif({ kind: 'quota_request_decided', projectId: null, payload: { outcome: 'approved', amount: '20.00', requestedAmount: '20.00', through: '2026-11-30' } }), 'Your quota was increased by $20 per month through Nov 30, 2026.'],
    [notif({ kind: 'quota_request_decided', projectId: null, payload: { outcome: 'approved', amount: '25.00', requestedAmount: '50.00', through: '2026-11-30' } }), 'Your quota was increased by $25 per month through Nov 30, 2026. You asked for $50; $25 was approved.'],
    [notif({ kind: 'quota_request_decided', projectId: null, payload: { outcome: 'denied', note: 'Not this month' } }), 'Your quota request was declined.'],
    [notif({ kind: 'quota_request_info_requested', projectId: null, payload: { note: 'Which fund?' } }), 'Your administrator asked for a funding source for your quota request.'],
    [notif({ kind: 'quota_extension_granted', projectId: null, payload: { standing: false, amount: '10.00', through: '2026-12-31' } }), 'Your quota was increased by $10 per month through Dec 31, 2026.'],
    [notif({ kind: 'quota_extension_granted', projectId: null, payload: { standing: true, amount: '200.00', fundingLabel: 'COAS Dean’s Office', through: '2027-06-30' } }), 'After your included quota, usage is now charged to COAS Dean’s Office, up to $200 per month through Jun 30, 2027.'],
    [notif({ kind: 'quota_extension_revoked', projectId: null, payload: { reason: 'Project ended' } }), 'An extension to your quota was ended.'],
  ])('%#: quota notifications read as a sentence', (n, text) => {
    expect(describeNotification(n)).toBe(text);
  });

  const handoff = (kind: AppNotification['kind'], payload: AppNotification['payload'] = {}) =>
    notif({
      kind, projectId: null, projectName: null, actorEmail: null,
      payload: { handoffId: 'h1', sourceSessionId: 'src', targetSessionId: 'tgt', agentId: 'rubric',
        agentName: 'Rubric Builder', sourceTitle: 'Course planning', ...payload },
    });

  it.each([
    [handoff('handoff_needs_input'), 'Rubric Builder needs your input on the handoff from “Course planning”.'],
    [handoff('handoff_done'), 'Rubric Builder finished the handoff from “Course planning”.'],
    [handoff('handoff_stopped'), 'Rubric Builder stopped before finishing the handoff from “Course planning”.'],
    [handoff('handoff_done', { agentName: '', sourceTitle: '' }), 'An agent finished your handoff.'],
  ])('%#: handoff notifications name the Agent and the source, never the request', (n, text) => {
    expect(describeNotification(n)).toBe(text);
  });

  it('words a quota amount in the tier’s period', () => {
    const n = notif({ kind: 'quota_extension_granted', payload: { amount: '5.00', through: '2026-11-30' } });
    expect(describeNotification(n, 'daily')).toBe('Your quota was increased by $5 per day through Nov 30, 2026.');
  });

  it('formats relative times', () => {
    const now = Date.parse('2026-09-24T12:00:00Z');
    expect(relativeTime('2026-09-24T11:59:40Z', now)).toBe('Just now');
    expect(relativeTime('2026-09-24T11:45:00Z', now)).toBe('15m ago');
    expect(relativeTime('2026-09-24T09:00:00Z', now)).toBe('3h ago');
    expect(relativeTime('2026-09-22T12:00:00Z', now)).toBe('2d ago');
  });
});

describe('NotificationBellComponent', () => {
  const notifications = signal<AppNotification[]>([]);
  const unreadCount = signal(0);
  const error = signal<string | null>(null);
  const ready = signal(true);
  const service = {
    notifications, unreadCount,
    loading: signal(false), error, ready,
    refresh: vi.fn().mockResolvedValue(undefined),
    markRead: vi.fn().mockResolvedValue(undefined),
    markAllRead: vi.fn().mockResolvedValue(undefined),
    setFeedback: vi.fn().mockResolvedValue(true),
  };
  const sidenav = { close: vi.fn() };
  const toast = { success: vi.fn(), info: vi.fn(), error: vi.fn() };

  beforeEach(() => {
    TestBed.resetTestingModule();
    vi.clearAllMocks();
    notifications.set([]);
    unreadCount.set(0);
    error.set(null);
    ready.set(true);
    document.querySelectorAll('.cdk-overlay-container').forEach(el => (el.innerHTML = ''));
    TestBed.configureTestingModule({
      imports: [NotificationBellComponent],
      providers: [
        provideRouter([]),
        { provide: NotificationsService, useValue: service },
        { provide: SidenavService, useValue: sidenav },
        { provide: ToastService, useValue: toast },
      ],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(NotificationBellComponent);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement, component: fixture.componentInstance as any };
  }

  it('loads the inbox and labels the bell with the unread count', () => {
    unreadCount.set(3);
    const { el } = render();
    expect(service.refresh).toHaveBeenCalledTimes(1);
    const button = el.querySelector('button')!;
    expect(button.getAttribute('aria-label')).toBe('Notifications, 3 unread');
    expect(button.textContent?.trim()).toBe('3');
  });

  it('caps the badge at 9+ and hides it at zero', () => {
    unreadCount.set(14);
    const { fixture, el } = render();
    expect(el.querySelector('button')!.textContent?.trim()).toBe('9+');
    unreadCount.set(0);
    fixture.detectChanges();
    expect(el.querySelector('button')!.getAttribute('aria-label')).toBe('Notifications');
    expect(el.querySelector('button')!.textContent?.trim()).toBe('');
  });

  /** Opens the panel and returns its menu element (it renders in the CDK overlay). */
  async function openPanel() {
    const rendered = render();
    (rendered.el.querySelector('button') as HTMLButtonElement).click();
    rendered.fixture.detectChanges();
    await rendered.fixture.whenStable();
    const menu = document.querySelector('[role="menu"]') as HTMLElement;
    expect(menu).toBeTruthy();
    return { ...rendered, menu };
  }

  /**
   * axe's `aria-required-children`, the rule the empty panel failed: a menu must
   * own at least one menu item, and nothing else with a role of its own (a `<p>`
   * is a paragraph). Walks through role-less wrappers the way axe does.
   */
  function ownedRoles(menu: HTMLElement): string[] {
    const roles: string[] = [];
    const implicit: Record<string, string> = { P: 'paragraph', BUTTON: 'button', UL: 'list', LI: 'listitem' };
    const walk = (el: Element) => {
      for (const child of Array.from(el.children)) {
        const role = child.getAttribute('role') ?? implicit[child.tagName] ?? null;
        if (role) roles.push(role);
        else walk(child);
      }
    };
    walk(menu);
    return roles;
  }

  it('an empty inbox is a disabled menu item, so the menu is never empty', async () => {
    const { menu } = await openPanel();
    const status = menu.querySelector('[data-testid="notification-status"]') as HTMLElement;
    expect(status.getAttribute('role')).toBe('menuitem');
    expect(status.getAttribute('aria-disabled')).toBe('true');
    expect(status.textContent?.trim()).toBe('You’re all caught up.');
    expect(ownedRoles(menu)).toEqual(['menuitem']);
  });

  it('loading and a failed load are disabled menu items too', async () => {
    ready.set(false);
    const { fixture, menu } = await openPanel();
    let status = menu.querySelector('[data-testid="notification-status"]') as HTMLElement;
    expect(status.getAttribute('aria-disabled')).toBe('true');
    expect(status.textContent?.trim()).toBe('Loading notifications…');
    expect(menu.querySelector('[aria-busy]')).toBeNull();
    expect(ownedRoles(menu)).toEqual(['menuitem']);

    error.set('Notifications couldn’t be loaded.');
    fixture.detectChanges();
    status = menu.querySelector('[data-testid="notification-status"]') as HTMLElement;
    expect(status.textContent?.trim()).toBe('Notifications couldn’t be loaded.');
    expect(ownedRoles(menu)).toEqual(['menuitem']);
  });

  it('with notifications the menu owns only its items, the header included', async () => {
    notifications.set([notif(), notif({ notificationId: 'n2', readAt: '2026-09-24T01:00:00Z' })]);
    unreadCount.set(1);
    const { menu } = await openPanel();
    expect(menu.querySelector('[data-testid="notification-status"]')).toBeNull();
    expect(menu.querySelector('p')).toBeNull();
    expect(ownedRoles(menu)).toEqual(['menuitem', 'menuitem', 'menuitem']); // two + "Mark all as read"
  });

  it('opening a notification marks it read and goes to the project', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = notif();
    component.open(n);
    expect(service.markRead).toHaveBeenCalledWith(n);
    expect(navigate).toHaveBeenCalledWith(['/projects', 'prj_1']);
    expect(sidenav.close).toHaveBeenCalled();
  });

  it('someone leaving opens the project on its Members tab', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'project_member_left' }));
    expect(navigate).toHaveBeenCalledWith(['/projects', 'prj_1', 'members']);
  });

  it('a proposal opens the Memory tab: the review queue, or the file a decision was about', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'project_proposal_pending', payload: { proposalId: 'p1', slug: 'sis' } }));
    expect(navigate).toHaveBeenCalledWith(['/projects', 'prj_1', 'memory'], { queryParams: { view: 'review' } });
    component.open(notif({ kind: 'project_proposal_decided', payload: { slug: 'sis', decision: 'approved' } }));
    expect(navigate).toHaveBeenLastCalledWith(['/projects', 'prj_1', 'memory'], { queryParams: { file: 'sis' } });
    component.open(notif({ kind: 'project_memory_maintenance', payload: { runId: 'r1', fileCount: 2 } }));
    expect(navigate).toHaveBeenLastCalledWith(['/projects', 'prj_1', 'memory'], { queryParams: { view: 'review' } });
  });

  it('a stopped schedule opens the project’s Schedules dialog; a deleted one, the project', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'project_schedule_paused', payload: { scheduleId: 'sc1', label: 'W', reason: 'member_removed' } }));
    expect(navigate).toHaveBeenLastCalledWith(['/projects', 'prj_1', 'schedules']);
    component.open(notif({ kind: 'project_schedule_paused', payload: { scheduleId: 'sc1', label: 'W', reason: 'deleted' } }));
    expect(navigate).toHaveBeenLastCalledWith(['/projects', 'prj_1']);
  });

  it('a stopped personal schedule opens /schedules, where it can be resumed', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'schedule_paused', projectId: null, projectName: null, payload: { scheduleId: 's1', label: 'W', reason: 'repeated_failures' } }));
    expect(navigate).toHaveBeenLastCalledWith(['/schedules']);
  });

  const finding = (payload: AppNotification['payload'] = {}) =>
    notif({
      kind: 'agent_item', projectId: null, projectName: null, actorEmail: null,
      payload: { scheduleId: 'sch-1', runId: 'run-1', sessionId: 'sess-9', label: 'GitHub watch', title: 'PR 2401 needs your review', urgency: 'today', key: 'pr-2401', ...payload },
    });

  it('a watcher’s finding marks itself read and opens the run’s conversation', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = finding();
    component.open(n);
    expect(service.markRead).toHaveBeenCalledWith(n);
    expect(navigate).toHaveBeenLastCalledWith(['/s', 'sess-9']);
    expect(sidenav.close).toHaveBeenCalled();
  });

  const pausedRun = (extra: Partial<AppNotification> = {}) =>
    notif({
      kind: 'agent_needs_approval', projectId: null, projectName: null, actorEmail: null,
      payload: {
        scheduleId: 'sch-1', runId: 'run-1', sessionId: 'headless-7', label: 'Watcher', prompts: [],
        expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
      },
      ...extra,
    });

  it('a paused run opens its conversation, where its card is answered', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = pausedRun();
    component.open(n);
    expect(navigate).toHaveBeenLastCalledWith(['/s', 'headless-7']);
    expect(sidenav.close).toHaveBeenCalled();
  });

  it('opening a wait leaves it unread with watchers on: it is read once answered or expired', () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: true } });
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(pausedRun());
    component.open(pausedRun({ resolution: { state: 'retry', at: '2026-11-26T00:00:00Z' } }));
    expect(service.markRead).not.toHaveBeenCalled();

    const settled = pausedRun({ resolution: { state: 'answered_elsewhere', at: '2026-11-26T00:00:00Z' } });
    component.open(settled);
    expect(service.markRead).toHaveBeenCalledWith(settled);
    const lapsed = pausedRun({ payload: { sessionId: 'headless-7', prompts: [], expiresAt: '2026-01-01T00:00:00Z' } });
    component.open(lapsed);
    expect(service.markRead).toHaveBeenCalledWith(lapsed);
  });

  it('an answerable wait opens the review dialog with watchers on, and stays unread', async () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: true } });
    const review = vi.fn().mockResolvedValue(undefined);
    TestBed.overrideProvider(InboxAnswerService, { useValue: { review } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = pausedRun({ payload: { ...pausedRun().payload, answerable: true } });
    component.open(n);
    await vi.waitFor(() => expect(review).toHaveBeenCalledWith(n));
    expect(navigate).not.toHaveBeenCalled();
    expect(service.markRead).not.toHaveBeenCalled();
  });

  it('a wait the dialog can’t answer, or any wait with watchers off, opens the conversation', () => {
    const review = vi.fn();
    TestBed.overrideProvider(InboxAnswerService, { useValue: { review } });
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: false } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(pausedRun({ payload: { ...pausedRun().payload, answerable: true } }));
    expect(navigate).toHaveBeenLastCalledWith(['/s', 'headless-7']);
    expect(review).not.toHaveBeenCalled();
  });

  it('a wait says when it expires under when it arrived; a settled one doesn’t', () => {
    const { component } = render();
    const expiresAt = new Date(Date.now() + 25 * 3_600_000).toISOString();
    const waiting = pausedRun({ createdAt: new Date().toISOString(), payload: { ...pausedRun().payload, expiresAt } });
    expect(component.when(waiting)).toBe('Just now · Expires in 1 day');
    const settled = pausedRun({ createdAt: new Date().toISOString(), resolution: { state: 'answered', at: 'x' } });
    expect(component.when(settled)).toBe('Just now');
  });

  it('opening a wait marks it read with watchers off, since nothing settles it', () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: false } });
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = pausedRun();
    component.open(n);
    expect(service.markRead).toHaveBeenCalledWith(n);
  });

  it('a finding with no conversation opens its schedule’s page with watchers on, else the list', () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: true } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(finding({ sessionId: '' }));
    expect(navigate).toHaveBeenLastCalledWith(['/schedules', 'sch-1']);
  });

  it('a finding with no conversation opens /schedules with watchers off', () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: false } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(finding({ sessionId: undefined }));
    expect(navigate).toHaveBeenLastCalledWith(['/schedules']);
  });

  describe('Not useful and Useful on a finding (proactive-trust §3.2)', () => {
    beforeEach(() => {
      TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: true } });
    });

    it('offers both as menu item checkboxes in a group named for the finding', async () => {
      notifications.set([finding({ }), notif({ notificationId: 'n2' })]);
      const { menu } = await openPanel();
      const groups = menu.querySelectorAll('[data-testid="item-feedback"]');
      expect(groups.length).toBe(1);
      const group = groups[0] as HTMLElement;
      expect(group.getAttribute('role')).toBe('group');
      expect(group.getAttribute('aria-label')).toBe('Feedback on GitHub watch: PR 2401 needs your review');
      const items = [...group.querySelectorAll('button')];
      expect(items.map(b => b.textContent!.trim())).toEqual(['Not useful', 'Useful']);
      expect(items.every(b => b.getAttribute('role') === 'menuitemcheckbox')).toBe(true);
      expect(items.map(b => b.getAttribute('aria-checked'))).toEqual(['false', 'false']);
      // The menu still owns only menu items and groups of them.
      expect(ownedRoles(menu)).toEqual(['menuitem', 'group', 'menuitem']);
    });

    it('shows the mark a finding already has', async () => {
      notifications.set([finding({}) as AppNotification]);
      notifications.update(list => list.map(n => ({ ...n, feedback: 'not_useful' as const })));
      const { menu } = await openPanel();
      const items = [...menu.querySelectorAll('[data-testid="item-feedback"] button')];
      expect(items.map(b => b.getAttribute('aria-checked'))).toEqual(['true', 'false']);
    });

    it('marks a finding, says so, and choosing the same mark again clears it', async () => {
      const { component } = render();
      await component.giveFeedback(finding(), 'not_useful');
      expect(service.setFeedback).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'agent_item' }), 'not_useful');
      expect(toast.success).toHaveBeenCalledWith('Marked Not useful', expect.stringContaining('Nothing changes until you accept'));

      await component.giveFeedback({ ...finding(), feedback: 'not_useful' }, 'not_useful');
      expect(service.setFeedback).toHaveBeenLastCalledWith(expect.anything(), null);
      expect(toast.info).toHaveBeenCalledWith('Mark removed');

      await component.giveFeedback({ ...finding(), feedback: 'not_useful' }, 'useful');
      expect(service.setFeedback).toHaveBeenLastCalledWith(expect.anything(), 'useful');
    });

    it('says so when the server refuses', async () => {
      service.setFeedback.mockResolvedValueOnce(false);
      const { component } = render();
      await component.giveFeedback(finding(), 'useful');
      expect(toast.error).toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    });
  });

  it('offers no feedback with watchers off', async () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: false } });
    notifications.set([finding()]);
    const { menu } = await openPanel();
    expect(menu.querySelector('[data-testid="item-feedback"]')).toBeNull();
  });

  const suggestion = () =>
    notif({
      kind: 'agent_suggestion', projectId: null, projectName: null, actorEmail: null,
      payload: { scheduleId: 'sch-1', suggestionId: 'sug-1', runId: 'run-1', label: 'GitHub watch' },
    });

  it('a suggestion reads as one, with no text of its own', () => {
    expect(describeNotification(suggestion())).toBe('“GitHub watch” suggests a change to what it tells you.');
    expect(describeNotification(notif({ kind: 'agent_suggestion', payload: {} }))).toBe(
      'A watcher suggests a change to what it tells you.',
    );
  });

  it('a suggestion opens its review dialog with watchers on, and stays unread until answered', async () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: true } });
    const review = vi.fn().mockResolvedValue(undefined);
    TestBed.overrideProvider(InstructionSuggestionService, { useValue: { review } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(suggestion());
    await vi.waitFor(() =>
      expect(review).toHaveBeenCalledWith({ scheduleId: 'sch-1', suggestionId: 'sug-1', label: 'GitHub watch' }),
    );
    expect(service.markRead).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it('a suggestion opens /schedules with watchers off', () => {
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, proactiveRuns: false } });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(suggestion());
    expect(navigate).toHaveBeenLastCalledWith(['/schedules']);
    expect(service.markRead).toHaveBeenCalled();
  });

  it('a shared task opens the shared view, revoked or not', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'project_task_shared', payload: { shareId: 'sh-1', title: 'T' } }));
    expect(navigate).toHaveBeenCalledWith(['/shared', 'sh-1']);
    expect(sidenav.close).toHaveBeenCalled();
  });

  it('shows a shared task’s note under the sentence', () => {
    const { component } = render();
    expect(component.noteOf(notif({ kind: 'project_task_shared', payload: { shareId: 's', note: 'Over to you' } }))).toBe('Over to you');
    expect(component.noteOf(notif({ payload: { note: 'ignored' } }))).toBeNull();
  });

  it('a quota notification opens Settings → Usage with its note', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    const n = notif({ kind: 'quota_request_decided', projectId: null, payload: { outcome: 'denied', note: 'Not this month' } });
    expect(component.noteOf(n)).toBe('Not this month');
    expect(component.noteOf(notif({ kind: 'quota_extension_revoked', payload: { reason: 'Project ended' } }))).toBe('Project ended');
    component.open(n);
    expect(navigate).toHaveBeenCalledWith(['/settings', 'usage']);
  });

  it('a handoff entry marks itself read and opens through the handoff service, with what it waits on', async () => {
    const openFromInbox = vi.fn();
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, handoffs: true } });
    TestBed.overrideProvider(HandoffNotificationService, { useValue: { openFromInbox } });
    const { component } = render();
    const n = notif({
      kind: 'handoff_needs_input', projectId: null,
      payload: {
        handoffId: 'h1', sourceSessionId: 'src', targetSessionId: 'tgt', agentId: 'rubric', agentName: 'Rubric Builder',
        waitingKind: 'oauth_consent',
      },
    });
    component.open(n);
    expect(service.markRead).toHaveBeenCalledWith(n);
    expect(sidenav.close).toHaveBeenCalled();
    await vi.waitFor(() =>
      expect(openFromInbox).toHaveBeenCalledWith({
        handoffId: 'h1', sourceSessionId: 'src', targetSessionId: 'tgt', agentId: 'rubric',
        kind: 'handoff_needs_input', waitingKind: 'oauth_consent',
      }),
    );
  });

  it('a removal is only marked read: there is no project to open', () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const { component } = render();
    component.open(notif({ kind: 'project_removed' }));
    expect(service.markRead).toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it('refreshes when the tab comes back, at most once a minute', () => {
    const { component } = render();
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
    component.onVisibilityChange();
    expect(service.refresh).toHaveBeenCalledTimes(1);
    component.lastRefresh = Date.now() - 61_000;
    component.onVisibilityChange();
    expect(service.refresh).toHaveBeenCalledTimes(2);
  });

  it('a new quota notification re-reads the quota state, however full the inbox and the badge', () => {
    const onQuotaNotification = vi.fn();
    TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, quotaRequests: true } });
    TestBed.overrideProvider(QuotaRequestService, { useValue: { onQuotaNotification } });
    TestBed.overrideProvider(QuotaStatusService, { useValue: { status: { value: () => undefined } } });
    // A full first page, 14 unread: what the inbox already held is the baseline.
    const page = Array.from({ length: 20 }, (_, i) =>
      notif({ notificationId: `old-${i}`, kind: i % 2 ? 'quota_request_info_requested' : 'project_invited' }),
    );
    notifications.set(page);
    unreadCount.set(14);
    const { fixture } = render();
    expect(onQuotaNotification).not.toHaveBeenCalled();

    // The decision lands on top and the oldest drops off the page; the count stays at 9+.
    notifications.set([notif({ notificationId: 'decided', kind: 'quota_request_decided', projectId: null }), ...page.slice(0, 19)]);
    unreadCount.set(15);
    fixture.detectChanges();
    expect(onQuotaNotification).toHaveBeenCalledTimes(1);
    expect(onQuotaNotification).toHaveBeenCalledWith('quota_request_decided');
  });
});

describe('describeAgentNeeds', () => {
  const now = Date.parse('2026-11-25T12:00:00Z');
  const later = '2026-12-02T12:00:00Z';
  const waiting = (over: Partial<AppNotification> = {}, payload: AppNotification['payload'] = {}) =>
    notif({
      kind: 'agent_needs_approval', actorEmail: null, projectId: null, projectName: null,
      payload: {
        label: 'Inbox watcher', sessionId: 'headless-1', expiresAt: later, answerable: true,
        prompts: [{ interruptId: 'i1', kind: 'tool_approval', toolName: 'send_message' }],
        ...payload,
      },
      ...over,
    });

  it('names the tool to approve, a headline, or how many things wait', () => {
    expect(describeAgentNeeds(waiting(), now)).toBe('Inbox watcher is waiting for you: approve send_message');
    expect(
      describeAgentNeeds(
        waiting({ kind: 'agent_needs_input' }, { prompts: [{ interruptId: 'q', kind: 'user_question', headline: 'Which calendar?' }] }),
        now,
      ),
    ).toBe('Inbox watcher is waiting for you: Which calendar?');
    expect(
      describeAgentNeeds(
        waiting({}, {
          prompts: [
            { interruptId: 'a', kind: 'tool_approval', toolName: 'x' },
            { interruptId: 'b', kind: 'tool_approval', toolName: 'y' },
          ],
        }),
        now,
      ),
    ).toBe('Inbox watcher is waiting for you: 2 things to answer');
    expect(describeAgentNeeds(waiting({}, { label: '', prompts: [] }), now)).toBe(
      'A scheduled run is waiting for you: something to answer',
    );
  });

  it('says what became of it once settled', () => {
    const settled = (resolution: AppNotification['resolution']) => describeAgentNeeds(waiting({ resolution }), now);
    expect(settled({ state: 'answered', decision: 'approved', outcome: 'finished', at: 't' })).toBe(
      'Inbox watcher is waiting for you: approve send_message · Approved · finished',
    );
    expect(settled({ state: 'answered', decision: 'declined', outcome: 'waiting_again', at: 't' })).toContain(
      '· Declined · waiting for you again',
    );
    expect(settled({ state: 'answered_elsewhere', at: 't' })).toContain('· Answered in the conversation');
    expect(settled({ state: 'expired', at: 't' })).toContain('· Expired');
    expect(settled({ state: 'retry', at: 't' })).toBe('Inbox watcher is waiting for you: approve send_message');
  });

  it('reads Expired from its own clock before the server marks it', () => {
    const lapsed = waiting({}, { expiresAt: '2026-11-25T11:59:59Z' });
    expect(needsUserExpired(lapsed, now)).toBe(true);
    expect(describeAgentNeeds(lapsed, now)).toContain('· Expired');
    expect(needsUserExpired(waiting(), now)).toBe(false);
  });

  it('is what describeNotification reads for both kinds', () => {
    expect(describeNotification(waiting())).toContain('is waiting for you: approve send_message');
    expect(describeNotification(waiting({ kind: 'agent_needs_input' }))).toContain('is waiting for you');
  });
});
