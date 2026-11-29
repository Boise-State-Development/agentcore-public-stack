import { TestBed } from '@angular/core/testing';
import { describe, it, expect, afterEach, vi } from 'vitest';
import { provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';
import { ScheduleActionsComponent, actionRow, approvalPhrase, outcomeLabel } from './schedule-actions.component';
import { ScheduleApiService } from '../services/schedule-api.service';
import { ScheduleAction } from '../models/schedule.model';

/** A schedule's Actions (docs/specs/proactive-trust.md §7.4): what its unattended runs did, newest first. */

function action(overrides: Partial<ScheduleAction> = {}): ScheduleAction {
  return {
    runId: 'run-1',
    sessionId: 'headless-1',
    toolUseId: 'tu-1',
    trigger: 'schedule',
    toolName: 'send_message',
    serverName: 'Mail',
    class: 'write',
    why: 'destructive_hint',
    approval: 'approved',
    approvedVia: 'inbox',
    outcome: 'ok',
    startedAt: '2026-11-29T16:15:00Z',
    finishedAt: '2026-11-29T16:15:02Z',
    rounds: 1,
    ...overrides,
  };
}

describe('actionRow', () => {
  it('reads “Ran send_message · approved in the bell”', () => {
    const row = actionRow(action(), Date.parse('2026-11-29T18:00:00Z'));
    expect(row.headline).toBe('Ran send_message');
    expect(row.detail).toMatch(/^on Mail · approved in the bell · /);
    expect(row.outcome).toBe('Done');
  });

  it('says an unclassified call was not marked read-only', () => {
    const row = actionRow(action({ class: 'unclassified', toolName: 'list_files', approval: 'not_required', serverName: null }));
    expect(row.headline).toBe('Ran list_files (not marked read-only)');
    expect(row.detail).not.toContain('without asking');
  });

  it('words each approval and outcome', () => {
    expect(approvalPhrase(action({ approvedVia: 'conversation' }))).toBe('approved in the conversation');
    expect(approvalPhrase(action({ approval: 'not_required' }))).toBe('ran without asking');
    expect(outcomeLabel('error')).toBe('Failed');
    // A lost outcome update reads as "may have run", never as "didn't".
    expect(outcomeLabel('started')).toBe('May have run');
  });
});

describe('ScheduleActionsComponent', () => {
  afterEach(() => TestBed.resetTestingModule());

  async function mount(actions: ReturnType<typeof vi.fn>): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ScheduleApiService, useValue: { actions } }],
    });
    const fixture = TestBed.createComponent(ScheduleActionsComponent);
    fixture.componentRef.setInput('scheduleId', 'sched-1');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('lists the actions newest first, each linking to its conversation', async () => {
    const older = action({ toolUseId: 'tu-old', toolName: 'create_draft', startedAt: '2026-11-28T10:00:00Z' });
    const newer = action({ toolUseId: 'tu-new', toolName: 'send_message', startedAt: '2026-11-29T10:00:00Z' });
    const actions = vi.fn().mockReturnValue(of({ actions: [older, newer] }));
    const el = await mount(actions);

    expect(actions).toHaveBeenCalledWith('sched-1');
    const items = [...el.querySelectorAll('[data-testid="action-list"] li')];
    expect(items.map((li) => li.querySelector('p')!.textContent!.trim())).toEqual(['Ran send_message', 'Ran create_draft']);
    const link = items[0].querySelector('a')!;
    expect(link.getAttribute('href')).toBe('/s/headless-1');
    expect(link.textContent).toContain('for Ran send_message');
    expect(el.querySelector('h2')!.textContent).toBe('Actions');
    // flex-1's zero basis squeezed the headline to a letter-wide column at 375px; a basis wraps the rest instead.
    const text = items[0].querySelector('[data-testid="action-text"]')!;
    expect(text.classList).toContain('basis-56');
    expect(text.classList).not.toContain('flex-1');
  });

  it('says when its runs have only read', async () => {
    const el = await mount(vi.fn().mockReturnValue(of({ actions: [] })));
    expect(el.querySelector('[data-testid="actions-empty"]')!.textContent).toContain('only read');
  });

  it('offers Try again when the list fails to load', async () => {
    const el = await mount(vi.fn().mockReturnValue(throwError(() => new Error('boom'))));
    const alert = el.querySelector('[role="alert"]')!;
    expect(alert.textContent).toContain('couldn’t be loaded');
    expect(alert.querySelector('button')!.textContent).toContain('Try again');
  });
});
