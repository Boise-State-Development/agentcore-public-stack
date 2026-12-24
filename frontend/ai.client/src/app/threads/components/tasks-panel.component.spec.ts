import { ChangeDetectionStrategy, Component, input, output, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { ScheduleService } from '../../schedules/services/schedule.service';
import { FEATURES } from '../../services/features';
import { ToastService } from '../../services/toast/toast.service';
import { DockedPaneService } from '../../session/services/docked-pane/docked-pane.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { TaskCardsService } from '../task-cards.service';
import { ThreadView } from '../thread.models';
import { OpenedTask, TasksService } from '../tasks.service';
import { TaskConversationComponent } from './task-conversation.component';
import { TaskFiles } from '../task-files';
import { TaskFilesComponent } from './task-files.component';
import { TaskOfferComponent, TaskOfferStart } from './task-offer.component';
import { TasksPanelComponent } from './tasks-panel.component';

@Component({ selector: 'app-task-conversation', changeDetection: ChangeDetectionStrategy.OnPush, template: '{{ sessionId() }}' })
class TaskConversationStub {
  readonly sessionId = input.required<string>();
  readonly rowAgentId = input('');
  readonly starting = input(false);
  readonly working = input(false);
  readonly revision = input('');
  readonly turnEnded = output<void>();
}

function task(handoffId: string, over: Partial<HandoffView> = {}): HandoffView {
  return {
    handoffId,
    sessionId: 'day-1',
    kind: 'suggested',
    status: 'open',
    agentId: '',
    agentName: '',
    request: '',
    sourceMessageIndex: -1,
    excerptTokens: 0,
    createdAt: '2026-12-01T14:00:00Z',
    updatedAt: '2026-12-01T14:00:00Z',
    expiresAt: '2999-01-01T00:00:00Z',
    title: handoffId,
    ...over,
  };
}
const SUGGESTED = task('suggested', { tldr: 'They need it by noon.' });
const REVIEW = task('review', { status: 'done', targetSessionId: 'side-1' });
const WORKING = task('working', { status: 'running', targetSessionId: 'side-2' });
const RESOLVED = task('resolved', { status: 'done', targetSessionId: 'side-3', resolvedAt: '2026-12-02T00:00:00Z' });

@Component({ selector: 'app-task-files', changeDetection: ChangeDetectionStrategy.OnPush, template: '<ng-content />' })
class TaskFilesStub {
  readonly files = input.required<TaskFiles>();
}

@Component({ selector: 'app-task-offer', changeDetection: ChangeDetectionStrategy.OnPush, template: '' })
class TaskOfferStub {
  readonly row = input.required<HandoffView>();
  readonly thread = input.required<ThreadView>();
  readonly starting = input(false);
  readonly error = input<string | null>(null);
  readonly started = output<TaskOfferStart>();
  readonly dismissed = output<void>();
}

describe('TasksPanelComponent', () => {
  let fixture: ComponentFixture<TasksPanelComponent>;
  const rows = signal<HandoffView[] | null>([]);
  const isOpen = signal(true);
  const opened = signal<OpenedTask | null>(null);
  const opensByDefault = signal(false);
  const tasks = {
    tasks: rows,
    isOpen,
    opened,
    opensByDefault,
    open: vi.fn(),
    hide: vi.fn(),
    openTask: vi.fn((task: OpenedTask) => opened.set(task)),
    showList: vi.fn(() => opened.set(null)),
    loadFailed: signal(false),
    isAdding: signal(false),
    addError: signal<string | null>(null),
    isBusy: () => false,
    clearAddError: vi.fn(),
    refresh: vi.fn().mockResolvedValue(undefined),
    close: vi.fn(),
    add: vi.fn().mockResolvedValue(true),
    markDone: vi.fn(),
    reopen: vi.fn(),
    remove: vi.fn(),
  };
  const cards = {
    start: vi.fn().mockResolvedValue(undefined),
    isStarting: () => false,
    startError: () => null,
  };
  const schedules = {
    schedules$: signal([{ scheduleId: 's1', label: 'Morning brief', cadence: 'daily', hourLocal: 8, timezone: 'UTC', state: 'active' }]),
    loading$: signal(false),
    error$: signal<string | null>(null),
    loadSchedules: vi.fn().mockResolvedValue(undefined),
    pauseSchedule: vi.fn().mockResolvedValue(undefined),
    resumeSchedule: vi.fn().mockResolvedValue(undefined),
  };

  beforeEach(() => {
    TestBed.resetTestingModule();
    vi.clearAllMocks();
    rows.set([SUGGESTED, REVIEW, WORKING, RESOLVED]);
    isOpen.set(true);
    opened.set(null);
    opensByDefault.set(false);
    vi.stubGlobal('innerWidth', 1440);
    TestBed.configureTestingModule({
      imports: [TasksPanelComponent],
      providers: [
        provideRouter([]),
        { provide: TasksService, useValue: tasks },
        { provide: TaskCardsService, useValue: cards },
        { provide: ScheduleService, useValue: schedules },
        { provide: ToastService, useValue: { error: vi.fn() } },
        { provide: FEATURES, useValue: { proactiveRuns: true } },
        { provide: AgentMentionService, useValue: { mentionable: signal([{ agentId: 'writer', name: 'Writer', group: 'own' }]), load: vi.fn().mockResolvedValue(undefined) } },
      ],
    }).overrideComponent(TasksPanelComponent, {
      remove: { imports: [TaskConversationComponent, TaskFilesComponent, TaskOfferComponent] },
      add: { imports: [TaskConversationStub, TaskFilesStub, TaskOfferStub] },
    });
  });

  afterEach(() => {
    fixture.destroy();
    vi.unstubAllGlobals();
  });

  function render(scope = 'ast-cos') {
    fixture = TestBed.createComponent(TasksPanelComponent);
    fixture.componentRef.setInput('thread', { scope, title: 'Chief of Staff', previousSessionId: null });
    fixture.componentRef.setInput('sessionId', 'today');
    fixture.detectChanges();
  }
  const el = () => fixture.nativeElement as HTMLElement;
  const row = (id: string) => el().querySelector<HTMLElement>(`[data-task-id="${id}"]`);
  const button = (label: string) =>
    [...el().querySelectorAll<HTMLButtonElement>('button')].find(b => (b.getAttribute('aria-label') ?? b.textContent ?? '').trim().startsWith(label));
  /** Open a row's options menu and return its items, which CDK draws in an overlay. */
  function menu(id: string) {
    row(id)!.querySelector<HTMLButtonElement>('[aria-label^="Options"]')!.click();
    fixture.detectChanges();
    return [...document.querySelectorAll<HTMLButtonElement>('.cdk-overlay-container [role=menuitem]')];
  }
  function show(id: string) {
    row(id)!.querySelector<HTMLButtonElement>('[data-task-open]')!.click();
    fixture.detectChanges();
  }
  function type(text: string) {
    const box = el().querySelector<HTMLTextAreaElement>('#task-draft')!;
    box.value = text;
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    return box;
  }

  it('groups the tasks, with Resolved closed until it is opened', () => {
    render();
    expect([...el().querySelectorAll('h3')].map(h => h.textContent?.replace(/\s+/g, ' ').trim())).toEqual(['Active · 2', 'Suggested · 1', 'Resolved · 1']);
    expect(row('resolved')).toBeNull();
    button('Resolved')!.click();
    fixture.detectChanges();
    expect(row('resolved')).not.toBeNull();
  });

  it("Start hands the card to the thread's own Agent and reads the list again", async () => {
    render();
    tasks.refresh.mockClear();
    button('Start: suggested')!.click();
    await fixture.whenStable();
    expect(cards.start).toHaveBeenCalledWith(SUGGESTED, { name: 'Chief of Staff' });
    expect(tasks.refresh).toHaveBeenCalled();
  });

  it("shows a task's conversation in place of the list, with a way back", async () => {
    render();
    show('review');
    expect(tasks.openTask).toHaveBeenCalledWith({ taskId: 'review', title: 'review' });
    expect(el().querySelector('app-task-conversation')!.textContent).toBe('side-1');
    expect(el().querySelector('h2')!.textContent).toContain('review');
    expect(el().querySelector('a[aria-label="Open the full conversation"]')!.getAttribute('href')).toBe('/s/side-1');
    expect(row('review')).toBeNull();
    button('Back to tasks')!.click();
    fixture.detectChanges();
    expect(el().querySelector('app-task-conversation')).toBeNull();
    expect(row('review')).not.toBeNull();
  });

  it('opens a task from the thread that the list does not hold, by its conversation', () => {
    render();
    opened.set({ taskId: 'older', title: 'An older task', sessionId: 'side-9' });
    fixture.detectChanges();
    expect(el().querySelector('app-task-conversation')!.textContent).toBe('side-9');
    expect(el().querySelector('h2')!.textContent).toContain('An older task');
  });

  it('marks done, undoes it and deletes from the menu, which a working task does not have', () => {
    render();
    let items = menu('review');
    expect(items.map(item => item.textContent?.trim())).toEqual(['Mark as done', 'Delete']);
    items[0].click();
    expect(tasks.markDone).toHaveBeenCalledWith(REVIEW);
    button('Resolved')!.click();
    fixture.detectChanges();
    items = menu('resolved');
    expect(items[0].textContent).toContain('Mark as not done');
    items[0].click();
    expect(tasks.reopen).toHaveBeenCalledWith(RESOLVED);
    menu('suggested')[1].click();
    expect(tasks.remove).toHaveBeenCalledWith(SUGGESTED);
    expect(row('working')!.querySelector('[aria-label^="Options"]')).toBeNull();
    expect(row('working')!.querySelector('[role=checkbox]')).toBeNull();
  });

  it('shows an unstarted suggestion with what it offers, and starts it with the note given there', async () => {
    render();
    show('suggested');
    expect(el().querySelector('h2')!.textContent).toContain('Suggested task');
    expect(el().querySelector('app-task-conversation')).toBeNull();
    const offer = fixture.debugElement.query(By.directive(TaskOfferStub)).componentInstance as TaskOfferStub;
    expect(offer.row()).toBe(SUGGESTED);
    offer.started.emit({ agent: { name: 'Chief of Staff' }, prompt: 'Do it, but briefly', fileUploadIds: ['up-1'] });
    await fixture.whenStable();
    expect(cards.start).toHaveBeenCalledWith(SUGGESTED, { name: 'Chief of Staff' }, 'Do it, but briefly', ['up-1']);
    offer.dismissed.emit();
    expect(tasks.remove).toHaveBeenCalledWith(SUGGESTED);
  });

  it('opens on its own beside the page, never over it', () => {
    isOpen.set(false);
    opensByDefault.set(true);
    vi.stubGlobal('innerWidth', 800);
    render();
    TestBed.tick();
    expect(tasks.open).not.toHaveBeenCalled();
    fixture.destroy();
    vi.stubGlobal('innerWidth', 1440);
    render();
    TestBed.tick();
    expect(tasks.open).toHaveBeenCalled();
  });

  it('Escape goes back from a task, then closes', () => {
    render();
    show('review');
    const escape = () => el().querySelector('aside')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    escape();
    expect(tasks.showList).toHaveBeenCalled();
    expect(tasks.close).not.toHaveBeenCalled();
    escape();
    expect(tasks.close).toHaveBeenCalled();
  });

  it('Enter adds a task and clears the box; Shift+Enter does not add', async () => {
    render();
    const box = type('Book a room');
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, cancelable: true }));
    expect(tasks.add).not.toHaveBeenCalled();
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));
    await fixture.whenStable();
    fixture.detectChanges();
    expect(tasks.add).toHaveBeenCalledWith('Book a room', 'ast-cos', undefined, []);
    expect(box.value).toBe('');
  });

  it('a thread on the default agent asks who should do the task before it can be added', () => {
    render('default');
    type('Book a room');
    expect(button('Add and start')!.disabled).toBe(true);
    const select = el().querySelector<HTMLSelectElement>('#task-agent')!;
    select.value = 'writer';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button('Add and start')!.click();
    fixture.detectChanges();
    expect(tasks.add).toHaveBeenCalledWith('Book a room', 'default', 'writer', []);
  });

  it('Suggested shows only suggestions, and Scheduled lists the schedules', () => {
    render();
    button('Suggested')!.click();
    fixture.detectChanges();
    expect(row('review')).toBeNull();
    expect(row('suggested')).not.toBeNull();
    button('Scheduled')!.click();
    fixture.detectChanges();
    expect(schedules.loadSchedules).toHaveBeenCalled();
    expect(el().textContent).toContain('Morning brief');
    button('Pause: Morning brief')!.click();
    expect(schedules.pauseSchedule).toHaveBeenCalledWith('s1');
  });

  it("gives the rail back the width it had, and is put away, not closed, when the thread leaves the page", () => {
    const pane = TestBed.inject(DockedPaneService);
    const before = pane.width();
    render();
    TestBed.tick();
    expect(pane.width()).toBe(448);
    isOpen.set(false);
    TestBed.tick();
    expect(pane.width()).toBe(before);
    fixture.destroy();
    expect(tasks.hide).toHaveBeenCalled();
    expect(tasks.close).not.toHaveBeenCalled();
  });

  it('is narrower on a small laptop, where the side nav stays open too', () => {
    vi.stubGlobal('innerWidth', 1100);
    render();
    TestBed.tick();
    expect(TestBed.inject(DockedPaneService).width()).toBe(360);
  });
});
