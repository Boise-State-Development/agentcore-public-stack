import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { NgIcon } from '@ng-icons/core';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService, MentionableAgent } from '../../agents/services/agent-mention.service';
import { AgentHandoffService } from '../../session/services/handoff/agent-handoff.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { ThreadView } from '../thread.models';
import { TaskCardsService } from '../task-cards.service';
import { TasksService } from '../tasks.service';
import { TaskCardComponent } from './task-card.component';

const CARD: HandoffView = {
  handoffId: 'h1',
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
  title: 'Reply to Finance with the cost-center code?',
  tldr: 'They need it by noon.',
};
const AGENTS: MentionableAgent[] = [{ agentId: 'writer', name: 'Writer', group: 'own' }];
const AGENT_THREAD: ThreadView = { scope: 'ast-cos', title: 'Chief of Staff', previousSessionId: null };
const DEFAULT_THREAD: ThreadView = { scope: 'default', title: 'Assistant', previousSessionId: null };
const LONG_PROPOSAL = ['Mon 9:00 Standup: decline', 'Mon 13:00 Budget review: decline', 'Mon 15:00 1:1: move to Wed', 'Tue 9:00 Standup: decline', 'Tue 11:00 Vendor call: decline', 'Tue 14:00 Planning: decline', 'Tue 16:00 Retro: decline', 'Each gets a short note.'].join('\n');

describe('TaskCardComponent', () => {
  let fixture: ComponentFixture<TaskCardComponent>;
  const start = vi.fn().mockResolvedValue(undefined);
  const editInstructions = vi.fn().mockResolvedValue(undefined);
  const refresh = vi.fn().mockResolvedValue(null);
  const refreshThread = vi.fn().mockResolvedValue(undefined);
  const dismissSuggestion = vi.fn().mockResolvedValue(undefined);
  const sheetCardId = signal<string | null>(null);
  const startingIds = signal<ReadonlySet<string>>(new Set());
  const startErrors = signal<ReadonlyMap<string, string>>(new Map());

  beforeEach(() => {
    TestBed.resetTestingModule();
    [start, editInstructions, refresh, refreshThread, dismissSuggestion].forEach(fn => fn.mockClear());
    sheetCardId.set(null);
    startingIds.set(new Set());
    startErrors.set(new Map());
    TestBed.configureTestingModule({
      imports: [TaskCardComponent],
      providers: [
        provideRouter([]),
        {
          provide: TaskCardsService,
          useValue: {
            start,
            editInstructions,
            refresh,
            refreshThread,
            sheetCardId,
            isStarting: (id: string) => startingIds().has(id),
            startError: (id: string) => startErrors().get(id) ?? null,
          },
        },
        { provide: AgentHandoffService, useValue: { dismissSuggestion } },
        { provide: AgentMentionService, useValue: { mentionable: signal(AGENTS), load: vi.fn().mockResolvedValue(undefined) } },
      ],
    });
  });

  function render(card: HandoffView, thread = AGENT_THREAD): HTMLElement {
    fixture = TestBed.createComponent(TaskCardComponent);
    fixture.componentRef.setInput('card', card);
    fixture.componentRef.setInput('thread', thread);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  const button = (el: HTMLElement, name: string) =>
    [...el.querySelectorAll('button')].find(b => b.textContent?.trim() === name) as HTMLButtonElement | undefined;
  const iconNames = () => fixture.debugElement.queryAll(By.directive(NgIcon)).map(icon => (icon.componentInstance as NgIcon).name());
  const proposalText = (el: HTMLElement) => el.querySelector('[role=group] p[id^="task-card-proposal-"]:not([id*="label"])') as HTMLElement | null;

  it("offers the task as a full-width card with the thread's own Agent when the watcher named none", () => {
    const el = render(CARD);
    const section = el.querySelector('section')!;
    expect(section.getAttribute('aria-labelledby')).toBe(el.querySelector('h3')!.id);
    expect(section.className).toContain('w-full');
    expect(el.querySelector('h3')?.textContent).toBe('Reply to Finance with the cost-center code?');
    expect(el.textContent).toContain('They need it by noon.');
    expect(el.textContent).toContain('Chief of Staff will do it.');
    expect(el.textContent).toContain('It asks you before it sends or changes anything.');
    expect(el.textContent).not.toContain('Want me to do this?');
    // Two buttons side by side: the quiet one first, the filled one second.
    const actions = [...el.querySelectorAll('.grid.grid-cols-2 > button')].map(b => b.textContent?.trim());
    expect(actions).toEqual(['Not now', 'Start']);
  });

  it('shows an icon and a label for the kind of work, and reads an unknown kind as a suggestion', () => {
    let el = render({ ...CARD, taskKind: 'reply' });
    expect(el.querySelector('[data-task-kind]')?.textContent).toBe('Draft reply');
    expect(iconNames()).toContain('heroEnvelope');

    el = render({ ...CARD, taskKind: 'calendar' });
    expect(el.querySelector('[data-task-kind]')?.textContent).toBe('Calendar');
    expect(iconNames()).toContain('heroCalendarDays');

    el = render({ ...CARD, taskKind: 'other' });
    expect(el.querySelector('[data-task-kind]')?.textContent).toBe('Suggestion');
    expect(iconNames()).toContain('heroLightBulb');

    el = render({ ...CARD, taskKind: 'something-new' });
    expect(el.querySelector('[data-task-kind]')?.textContent).toBe('Suggestion');
    el = render(CARD);
    expect(el.querySelector('[data-task-kind]')?.textContent).toBe('Suggestion');
    expect(iconNames()).toContain('heroLightBulb');
  });

  it('shows the proposal as plain text with its line breaks, and no toggle when it is short', () => {
    const proposal = 'Hi Dana,\n\nThe code is <b>4410</b>. See [the sheet](https://example.com) or https://example.com.\n\nThanks';
    const el = render({ ...CARD, taskKind: 'reply', proposal });
    const group = el.querySelector('[role=group]') as HTMLElement;
    expect(group.textContent).toContain('The draft');
    const text = proposalText(el)!;
    expect(text.textContent).toBe(proposal);
    expect(text.className).toContain('whitespace-pre-wrap');
    expect(group.querySelector('b')).toBeNull();
    expect(group.querySelector('a')).toBeNull();
    expect(button(el, 'Show more')).toBeUndefined();
  });

  it('clamps a long proposal behind Show more and Show less', () => {
    const el = render({ ...CARD, taskKind: 'calendar', proposal: LONG_PROPOSAL });
    expect(el.querySelector('[role=group]')?.textContent).toContain('The changes');
    const text = proposalText(el)!;
    expect(text.classList.contains('line-clamp-6')).toBe(true);
    const more = button(el, 'Show more')!;
    expect(more.getAttribute('aria-expanded')).toBe('false');
    expect(more.getAttribute('aria-controls')).toBe(text.id);

    more.click();
    fixture.detectChanges();
    expect(text.classList.contains('line-clamp-6')).toBe(false);
    const less = button(el, 'Show less')!;
    expect(less.getAttribute('aria-expanded')).toBe('true');

    less.click();
    fixture.detectChanges();
    expect(text.classList.contains('line-clamp-6')).toBe(true);
  });

  it('draws no proposal block when the card has none', () => {
    const el = render(CARD);
    expect(el.querySelector('[role=group]')).toBeNull();
  });

  it("Start runs the card in one click with the thread's own Agent, and never opens the sheet", () => {
    const el = render(CARD);
    button(el, 'Start')!.click();
    expect(start).toHaveBeenCalledWith(CARD, { name: 'Chief of Staff' });
    expect(editInstructions).not.toHaveBeenCalled();
  });

  it("uses the Agent the watcher named when it's one of the user's", () => {
    const el = render({ ...CARD, agentHint: 'writer' });
    expect(el.textContent).toContain('Writer will do it.');
    button(el, 'Start')!.click();
    expect(start).toHaveBeenCalledWith(expect.anything(), { agentId: 'writer', name: 'Writer' });
  });

  it('reads as Starting the moment Start is pressed, and goes back with the reason when it is refused', () => {
    const el = render(CARD);
    startingIds.set(new Set(['h1']));
    fixture.detectChanges();
    expect(el.querySelector('section')?.getAttribute('data-task-state')).toBe('starting');
    expect(el.textContent).toContain('Starting…');
    expect(el.querySelector('app-spinner')).not.toBeNull();
    expect(button(el, 'Start')).toBeUndefined();
    expect(button(el, 'Not now')).toBeUndefined();
    expect(el.querySelector('[role=group]')).toBeNull();

    startingIds.set(new Set());
    startErrors.set(new Map([['h1', "Couldn't start the task. Try again."]]));
    fixture.detectChanges();
    expect(el.querySelector('section')?.getAttribute('data-task-state')).toBe('open');
    expect(el.querySelector('[role=alert]')?.textContent).toContain("Couldn't start the task. Try again.");
    expect(button(el, 'Start')!.disabled).toBe(false);
  });

  it('Edit instructions opens the Run sheet', () => {
    const el = render(CARD);
    button(el, 'Edit instructions')!.click();
    expect(editInstructions).toHaveBeenCalledWith(CARD, { name: 'Chief of Staff' });
    expect(start).not.toHaveBeenCalled();
  });

  it('on the default agent with no match, asks who should do it before Start', () => {
    const el = render({ ...CARD, agentHint: 'Nobody' }, DEFAULT_THREAD);
    expect(el.textContent).toContain('“Nobody” isn’t one of yours');
    expect(button(el, 'Start')!.disabled).toBe(true);
    expect(button(el, 'Edit instructions')!.disabled).toBe(true);
    const select = el.querySelector('select') as HTMLSelectElement;
    select.value = 'writer';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(button(el, 'Start')!.disabled).toBe(false);
    // The choice stays in view, so it can be changed.
    expect(el.querySelector('select')).not.toBeNull();
    button(el, 'Start')!.click();
    expect(start).toHaveBeenCalledWith(expect.anything(), { agentId: 'writer', name: 'Writer' });
  });

  it('Not now is the existing dismiss', () => {
    const el = render(CARD);
    button(el, 'Not now')!.click();
    expect(dismissSuggestion).toHaveBeenCalledWith(CARD);
  });

  it('says it is being edited while its sheet is open', () => {
    sheetCardId.set('h1');
    const el = render(CARD);
    expect(el.textContent).toContain('Editing the instructions below.');
    expect(button(el, 'Start')).toBeUndefined();
    expect(button(el, 'Edit instructions')).toBeUndefined();
  });

  it("shows a started card as a compact row with its state and its task's conversation", () => {
    let el = render({ ...CARD, status: 'needs_input', targetSessionId: 'side-1', proposal: LONG_PROPOSAL });
    expect(el.querySelector('h3')?.textContent).toBe('Reply to Finance with the cost-center code?');
    expect(el.querySelector('[role=status]')?.textContent).toContain('Waiting for you');
    expect(el.querySelectorAll('button')).toHaveLength(1);
    button(el, 'Answer it')!.click();
    expect(TestBed.inject(TasksService).opened()).toEqual({ taskId: 'h1', title: 'Reply to Finance with the cost-center code?', sessionId: 'side-1' });
    expect(el.querySelector('[role=group]')).toBeNull();

    el = render({ ...CARD, status: 'running', targetSessionId: 'side-1' });
    expect(el.textContent).toContain('Working on it…');
    expect(el.querySelector('app-spinner')).not.toBeNull();

    el = render({ ...CARD, status: 'done', targetSessionId: 'side-1' });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Done');
    expect(el.querySelector('app-spinner')).toBeNull();
    expect(button(el, 'Open task')).toBeDefined();

    el = render({ ...CARD, status: 'stopped', targetSessionId: 'side-1' });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Stopped');

    el = render({ ...CARD, status: 'dismissed', statusLine: 'Expired' });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Expired');
    expect(el.querySelector('button')).toBeNull();
  });

  it('draws nothing once the user said Not now', () => {
    const el = render({ ...CARD, status: 'dismissed' });
    expect(el.querySelector('section')).toBeNull();
  });

  it('re-reads a starting card soon, then the thread once its task has started and once it has finished', () => {
    vi.useFakeTimers();
    try {
      render({ ...CARD, runClaimedAt: '2026-12-01T15:00:00Z', targetSessionId: 'side-1' });
      expect(fixture.nativeElement.textContent).toContain('Starting');
      vi.advanceTimersByTime(3_000);
      expect(refresh).toHaveBeenCalledTimes(1);
      expect(refreshThread).not.toHaveBeenCalled();

      fixture.componentRef.setInput('card', { ...CARD, status: 'running', targetSessionId: 'side-1' });
      fixture.detectChanges();
      expect(refreshThread).toHaveBeenCalledTimes(1);
      expect(refreshThread).toHaveBeenLastCalledWith('day-1', { taskId: 'h1', kind: 'task_started' });
      // A working card re-reads at the slower pace.
      vi.advanceTimersByTime(9_000);
      expect(refresh).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1_000);
      expect(refresh).toHaveBeenCalledTimes(2);

      fixture.componentRef.setInput('card', { ...CARD, status: 'done', targetSessionId: 'side-1' });
      fixture.detectChanges();
      expect(refreshThread).toHaveBeenCalledTimes(2);
      expect(refreshThread).toHaveBeenLastCalledWith('day-1', { taskId: 'h1', kind: 'task_result' });
      vi.advanceTimersByTime(30_000);
      expect(refresh).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('re-reads the thread when a working task pauses, and never for a card that only loaded or was refused', () => {
    render({ ...CARD, status: 'running', targetSessionId: 'side-1' });
    expect(refreshThread).not.toHaveBeenCalled();
    fixture.componentRef.setInput('card', { ...CARD, status: 'needs_input', targetSessionId: 'side-1' });
    fixture.detectChanges();
    expect(refreshThread).toHaveBeenCalledWith('day-1', undefined);

    refreshThread.mockClear();
    render(CARD);
    startingIds.set(new Set(['h1']));
    fixture.detectChanges();
    startingIds.set(new Set());
    fixture.detectChanges();
    expect(refreshThread).not.toHaveBeenCalled();
  });
});
