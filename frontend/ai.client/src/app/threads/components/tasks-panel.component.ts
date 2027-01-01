import { ChangeDetectionStrategy, Component, DestroyRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { DatePipe, NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowLeft,
  heroArrowTopRightOnSquare,
  heroArrowUp,
  heroArrowUturnLeft,
  heroCheck,
  heroChevronRight,
  heroClock,
  heroEllipsisVertical,
  heroPause,
  heroPlay,
  heroTrash,
  heroXMark,
} from '@ng-icons/heroicons/outline';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { relativeTime } from '../../components/notification-bell/notification-bell.component';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { ScheduledPrompt } from '../../schedules/models/schedule.model';
import { cadenceSummary } from '../../schedules/schedule-wording';
import { ScheduleService } from '../../schedules/services/schedule.service';
import { FEATURES } from '../../services/features';
import { ToastService } from '../../services/toast/toast.service';
import { DockedPaneService } from '../../session/services/docked-pane/docked-pane.service';
import { HandoffStateService } from '../../session/services/handoff/handoff-state.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { matchSuggestedAgent } from '../../session/services/handoff/suggested-agent';
import { TASK_PROMPT_MAX_CHARS } from '../task-card';
import { TaskAgent, TaskCardsService } from '../task-cards.service';
import { TaskFiles } from '../task-files';
import { TaskListState, groupTasks, taskIsWorking, taskListState, taskListStateLine } from '../task-list';
import { TasksService } from '../tasks.service';
import { DEFAULT_THREAD_SCOPE, ThreadView } from '../thread.models';
import { TaskConversationComponent } from './task-conversation.component';
import { TaskFilesComponent } from './task-files.component';
import { TaskOfferComponent, TaskOfferStart } from './task-offer.component';

function windowWidth(): number {
  return typeof window === 'undefined' ? 0 : window.innerWidth;
}

type TasksTab = 'all' | 'suggested' | 'scheduled';

/** The panel's width on the rail; the rail goes back to the width it had when the panel closes. */
const PANEL_WIDTH_PX = 448;
/** Beside an open side nav on a small laptop, so the thread keeps a readable column. */
const NARROW_PANEL_WIDTH_PX = 360;
const NARROW_WINDOW_PX = 1280;
/** Below this the panel covers the page, so it never opens on its own. */
const DOCKED_WINDOW_PX = 1024;
/** How often the list is read again while a task is starting or working: nothing streams it. */
const REFRESH_MS = 5_000;

/**
 * The user's tasks beside their thread (chief-of-staff-thread.md §9.11): add one, start a
 * suggested one, mark one done, delete one. **Scheduled** lists their schedules, which stay
 * managed on `/schedules`. It is open by default from `lg` up, and stays closed once the user
 * closes it. Opening a task, from its row or from its card in the thread, shows its conversation
 * here with a composer and a way back to the list; one that hasn't started shows what
 * the user needs to decide on it (`TaskOfferComponent`).
 */
@Component({
  selector: 'app-tasks-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CdkMenu, CdkMenuItem, CdkMenuTrigger, DatePipe, NgIcon, NgTemplateOutlet, RouterLink, SpinnerComponent, TaskConversationComponent, TaskFilesComponent, TaskOfferComponent],
  viewProviders: [
    provideIcons({
      heroArrowLeft,
      heroArrowTopRightOnSquare,
      heroArrowUp,
      heroArrowUturnLeft,
      heroCheck,
      heroChevronRight,
      heroClock,
      heroEllipsisVertical,
      heroPause,
      heroPlay,
      heroTrash,
      heroXMark,
    }),
  ],
  host: {
    class: 'contents',
    '(window:focus)': 'onFocus()',
  },
  templateUrl: './tasks-panel.component.html',
})
export class TasksPanelComponent {
  readonly thread = input.required<ThreadView>();
  /** The conversation on screen, where the instructions sheet opens. */
  readonly sessionId = input<string | null>(null);

  protected readonly tasks = inject(TasksService);
  protected readonly cards = inject(TaskCardsService);
  private readonly mentions = inject(AgentMentionService);
  private readonly schedulesService = inject(ScheduleService);
  private readonly handoffs = inject(HandoffStateService);
  private readonly pane = inject(DockedPaneService);
  private readonly toast = inject(ToastService);
  private readonly features = inject(FEATURES);
  private readonly injector = inject(Injector);

  protected readonly maxChars = TASK_PROMPT_MAX_CHARS;
  protected readonly tabs: readonly { id: TasksTab; label: string }[] = [
    { id: 'all', label: 'All' },
    { id: 'suggested', label: 'Suggested' },
    { id: 'scheduled', label: 'Scheduled' },
  ];
  protected readonly tab = signal<TasksTab>('all');
  protected readonly draft = signal('');
  protected readonly resolvedOpen = signal(false);
  private readonly now = signal(Date.now());

  protected readonly groups = computed(() => groupTasks(this.tasks.tasks() ?? [], this.now()));
  protected readonly sections = computed(() => {
    const { active, suggested } = this.groups();
    const all = this.tab() === 'all';
    return [
      { id: 'active', label: 'Active', rows: all ? active : [] },
      { id: 'suggested', label: 'Suggested', rows: suggested },
    ].filter(section => section.rows.length > 0);
  });
  protected readonly isEmpty = computed(
    () => this.sections().length === 0 && (this.tab() !== 'all' || this.groups().resolved.length === 0),
  );

  /** A thread on the default agent has no Agent of its own, so the user picks one. */
  protected readonly needsAgent = computed(() => this.thread().scope === DEFAULT_THREAD_SCOPE);
  protected readonly agents = this.mentions.mentionable;
  protected readonly pickedId = signal('');
  protected readonly newFiles = new TaskFiles('task-new-');
  protected readonly canAdd = computed(
    () =>
      !!this.draft().trim() &&
      !this.tasks.isAdding() &&
      !this.newFiles.busy() && (!this.needsAgent() || !!this.pickedId()),
  );

  protected readonly schedules = computed(() =>
    [...this.schedulesService.schedules$()].sort((a, b) => a.label.localeCompare(b.label)),
  );
  protected readonly schedulesLoading = this.schedulesService.loading$;
  protected readonly schedulesError = this.schedulesService.error$;
  private readonly busySchedule = signal<string | null>(null);

  /** The open thread's cards, as one string: a card started or put away there re-reads the list. */
  private readonly threadCards = computed(() =>
    this.handoffs
      .rowsFor(this.sessionId())
      .filter(row => row.kind === 'suggested')
      .map(row => `${row.handoffId}:${row.status}:${row.runClaimedAt ?? ''}`)
      .join('|'),
  );

  protected readonly menuPositions: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
  ];

  /** The opened task's row: from the list, or from the open thread, which may hold one the list doesn't. */
  protected readonly openRow = computed<HandoffView | null>(() => {
    const id = this.tasks.opened()?.taskId;
    if (!id) return null;
    const isIt = (row: HandoffView) => row.handoffId === id;
    return this.tasks.tasks()?.find(isIt) ?? this.handoffs.rowsFor(this.sessionId()).find(isIt) ?? null;
  });
  protected readonly openTitle = computed(() => {
    const opened = this.tasks.opened();
    if (!opened) return null;
    // A task with no conversation yet has its whole title in the page under this bar.
    if (!this.openSessionId() && this.openRow()) return this.openState() === 'suggested' ? 'Suggested task' : 'Task';
    return this.openRow()?.title || opened.title || 'A task';
  });
  protected readonly openSessionId = computed(() => this.openRow()?.targetSessionId ?? this.tasks.opened()?.sessionId ?? null);
  protected readonly openState = computed(() => {
    const row = this.openRow();
    return row ? this.state(row) : null;
  });
  protected readonly openWorking = computed(() => taskIsWorking(this.openState()));
  protected readonly openRevision = computed(() => {
    const row = this.openRow();
    return row ? `${row.status}:${row.updatedAt}` : '';
  });

  constructor() {
    effect(() => {
      if (!this.tasks.opensByDefault() || windowWidth() < DOCKED_WINDOW_PX) return;
      untracked(() => this.tasks.open());
    });
    effect(onCleanup => {
      if (!this.tasks.isOpen()) return;
      const before = untracked(this.pane.width);
      this.pane.setWidth(windowWidth() < NARROW_WINDOW_PX ? NARROW_PANEL_WIDTH_PX : PANEL_WIDTH_PX);
      onCleanup(() => this.pane.setWidth(before));
    });
    effect(() => {
      if (!this.tasks.isOpen()) return;
      this.threadCards();
      untracked(() => {
        void this.mentions.load();
        void this.refresh();
      });
    });
    effect(onCleanup => {
      if (!this.tasks.isOpen()) return;
      if (!this.groups().active.some(row => taskIsWorking(taskListState(row)))) return;
      const timer = setTimeout(() => void this.refresh(), REFRESH_MS);
      onCleanup(() => clearTimeout(timer));
    });
    // Focus follows the user into a task and back to its row. The first run is the page arriving.
    let shown: string | null | undefined;
    effect(() => {
      const id = this.tasks.opened()?.taskId ?? null;
      const before = shown;
      shown = id;
      if (before === undefined || before === id) return;
      this.focusNext(id ? '#tasks-panel-back' : `[data-task-id="${before}"] [data-task-open]`);
    });
    inject(DestroyRef).onDestroy(() => {
      this.tasks.showList();
      this.tasks.hide();
    });
  }

  protected selectTab(tab: TasksTab): void {
    this.tab.set(tab);
    if (tab === 'scheduled') this.loadSchedules();
  }

  protected loadSchedules(): void {
    // The service keeps the error for the panel to show.
    this.schedulesService.loadSchedules().catch(() => undefined);
  }

  protected onTabKey(event: KeyboardEvent): void {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const index = this.tabs.findIndex(tab => tab.id === this.tab());
    const next = this.tabs[(index + step + this.tabs.length) % this.tabs.length];
    this.selectTab(next.id);
    document.getElementById(`tasks-tab-${next.id}`)?.focus();
  }

  protected setDraft(event: Event): void {
    this.draft.set((event.target as HTMLTextAreaElement).value);
    this.tasks.clearAddError();
  }

  /** Enter adds; Shift+Enter is a new line. An Enter that ends an IME composition does neither. */
  protected onDraftKey(event: KeyboardEvent): void {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    void this.add();
  }

  protected async add(): Promise<void> {
    if (!this.canAdd()) return;
    const sent = this.draft();
    const added = await this.tasks.add(
      sent,
      this.thread().scope,
      this.needsAgent() ? this.pickedId() : undefined,
      this.newFiles.fileIds(),
    );
    if (added) this.newFiles.clear();
    // What was typed meanwhile is the next task.
    if (added && this.draft() === sent) this.draft.set('');
  }

  protected pick(event: Event): void {
    this.pickedId.set((event.target as HTMLSelectElement).value);
  }

  protected state(row: HandoffView): TaskListState {
    const state = taskListState(row, this.now()) ?? 'resolved';
    return state === 'suggested' && this.cards.isStarting(row.handoffId) ? 'starting' : state;
  }

  protected working(row: HandoffView): boolean {
    return taskIsWorking(this.state(row));
  }

  protected stateLine(row: HandoffView): string | null {
    return taskListStateLine(this.state(row));
  }

  protected title(row: HandoffView): string {
    return row.title || 'A task';
  }

  protected age(row: HandoffView): string {
    return relativeTime(row.updatedAt, this.now());
  }

  protected show(row: HandoffView): void {
    this.tasks.openTask({ taskId: row.handoffId, title: row.title });
  }

  protected close(): void {
    this.tasks.close();
    this.focusNext('#tasks-panel-open');
  }

  protected async start(row: HandoffView): Promise<void> {
    await this.cards.start(row, this.agentFor(row));
    await this.refresh();
    // The reason a start was refused is shown with the task.
    if (this.cards.startError(row.handoffId)) this.show(row);
  }

  /** Start from the task's own view, with the Agent and note chosen there. */
  protected async startOffer(row: HandoffView, { agent, prompt, fileUploadIds }: TaskOfferStart): Promise<void> {
    await this.cards.start(row, agent, prompt, fileUploadIds);
    await this.refresh();
  }

  protected toggleDone(row: HandoffView): void {
    void (this.state(row) === 'resolved' ? this.tasks.reopen(row) : this.tasks.markDone(row));
  }

  protected cadence(schedule: ScheduledPrompt): string {
    return cadenceSummary(schedule);
  }

  /** A schedule's own page needs proactive runs; without them, the list. */
  protected scheduleLink(schedule: ScheduledPrompt): string[] {
    return this.features.proactiveRuns ? ['/schedules', schedule.scheduleId] : ['/schedules'];
  }

  protected scheduleBusy(schedule: ScheduledPrompt): boolean {
    return this.busySchedule() === schedule.scheduleId;
  }

  protected async toggleSchedule(schedule: ScheduledPrompt): Promise<void> {
    if (this.busySchedule()) return;
    this.busySchedule.set(schedule.scheduleId);
    const pausing = schedule.state === 'active';
    try {
      if (pausing) await this.schedulesService.pauseSchedule(schedule.scheduleId);
      else await this.schedulesService.resumeSchedule(schedule.scheduleId);
    } catch {
      this.toast.error(pausing ? "Couldn't pause it" : "Couldn't resume it", 'Try again.');
    } finally {
      this.busySchedule.set(null);
    }
  }

  protected refresh(): Promise<void> {
    this.now.set(Date.now());
    return this.tasks.refresh();
  }

  protected onFocus(): void {
    if (this.tasks.isOpen()) void this.refresh();
  }

  protected onEscape(event: Event): void {
    if (event.defaultPrevented) return;
    if (this.tasks.opened()) this.tasks.showList();
    else this.close();
  }

  private focusNext(selector: string): void {
    afterNextRender(() => document.querySelector<HTMLElement>(selector)?.focus(), { injector: this.injector });
  }

  /** The Agent the watcher named, when the user has it; else the thread's own, or the one picked. */
  private agentFor(row: HandoffView): TaskAgent {
    const agent =
      matchSuggestedAgent(row.agentHint, this.agents()) ??
      (this.needsAgent() ? this.agents().find(candidate => candidate.agentId === this.pickedId()) : undefined);
    return agent ? { agentId: agent.agentId, name: agent.name } : { name: this.thread().title || 'Your agent' };
  }
}
