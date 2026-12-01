import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService, MentionableAgent } from '../../agents/services/agent-mention.service';
import { AgentHandoffService } from '../../session/services/handoff/agent-handoff.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { ThreadView } from '../thread.models';
import { TaskCardsService } from '../task-cards.service';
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
  title: 'Draft a reply to Finance',
  tldr: 'They need the cost-center code by noon.',
};
const AGENTS: MentionableAgent[] = [{ agentId: 'writer', name: 'Writer', group: 'own' }];
const AGENT_THREAD: ThreadView = { scope: 'ast-cos', title: 'Chief of Staff', previousSessionId: null };
const DEFAULT_THREAD: ThreadView = { scope: 'default', title: 'Assistant', previousSessionId: null };

describe('TaskCardComponent', () => {
  let fixture: ComponentFixture<TaskCardComponent>;
  const approve = vi.fn().mockResolvedValue(undefined);
  const refresh = vi.fn().mockResolvedValue(null);
  const dismissSuggestion = vi.fn().mockResolvedValue(undefined);
  const sheetCardId = signal<string | null>(null);

  beforeEach(() => {
    TestBed.resetTestingModule();
    [approve, refresh, dismissSuggestion].forEach(fn => fn.mockClear());
    sheetCardId.set(null);
    TestBed.configureTestingModule({
      imports: [TaskCardComponent],
      providers: [
        provideRouter([]),
        { provide: TaskCardsService, useValue: { approve, refresh, sheetCardId } },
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

  it("offers the task with the thread's own Agent when the watcher named none", () => {
    const el = render(CARD);
    expect(el.querySelector('section')?.getAttribute('aria-labelledby')).toBeTruthy();
    expect(el.textContent).toContain('Draft a reply to Finance');
    expect(el.textContent).toContain('They need the cost-center code by noon.');
    expect(el.textContent).toContain('Chief of Staff would do it.');
    button(el, 'Approve')!.click();
    expect(approve).toHaveBeenCalledWith(CARD, { name: 'Chief of Staff' });
  });

  it("uses the Agent the watcher named when it's one of the user's", () => {
    const el = render({ ...CARD, agentHint: 'writer' });
    expect(el.textContent).toContain('Writer would do it.');
    button(el, 'Approve')!.click();
    expect(approve).toHaveBeenCalledWith(expect.anything(), { agentId: 'writer', name: 'Writer' });
  });

  it('on the default agent with no match, asks who should do it before Approve', () => {
    const el = render({ ...CARD, agentHint: 'Nobody' }, DEFAULT_THREAD);
    expect(el.textContent).toContain('“Nobody” isn’t one of yours');
    expect(button(el, 'Approve')!.disabled).toBe(true);
    const select = el.querySelector('select') as HTMLSelectElement;
    select.value = 'writer';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(button(el, 'Approve')!.disabled).toBe(false);
  });

  it('Not now is the existing dismiss', () => {
    const el = render(CARD);
    button(el, 'Not now')!.click();
    expect(dismissSuggestion).toHaveBeenCalledWith(CARD);
  });

  it('says it is under review while its sheet is open', () => {
    sheetCardId.set('h1');
    const el = render(CARD);
    expect(el.textContent).toContain('Reviewing it below.');
    expect(button(el, 'Approve')).toBeUndefined();
  });

  it("shows a run card's state and links its side thread", () => {
    let el = render({ ...CARD, status: 'needs_input', targetSessionId: 'side-1' });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Waiting for you');
    expect([...el.querySelectorAll('a')].find(a => a.textContent?.includes('Answer it'))?.getAttribute('href')).toBe('/s/side-1');
    expect(button(el, 'Approve')).toBeUndefined();

    el = render({ ...CARD, status: 'done', targetSessionId: 'side-1' });
    expect(el.textContent).toContain('Done');
    expect(el.textContent).toContain('Open the task');

    el = render({ ...CARD, status: 'dismissed', statusLine: 'Expired' });
    expect(el.textContent).toContain('Expired');
  });

  it("draws nothing once the user said Not now", () => {
    const el = render({ ...CARD, status: 'dismissed' });
    expect(el.querySelector('section')).toBeNull();
  });

  it('re-reads a starting card until it settles', () => {
    vi.useFakeTimers();
    try {
      render({ ...CARD, runClaimedAt: '2026-12-01T15:00:00Z', targetSessionId: 'side-1' });
      expect(fixture.nativeElement.textContent).toContain('Starting');
      vi.advanceTimersByTime(10_000);
      expect(refresh).toHaveBeenCalledTimes(1);
      fixture.componentRef.setInput('card', { ...CARD, status: 'done', targetSessionId: 'side-1' });
      fixture.detectChanges();
      vi.advanceTimersByTime(30_000);
      expect(refresh).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
