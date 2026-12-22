import { TestBed } from '@angular/core/testing';
import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { firstValueFrom, of, throwError } from 'rxjs';
import {
  InstructionSuggestionDialogComponent,
  InstructionSuggestionDialogData,
  InstructionSuggestionDialogResult,
  diffLines,
} from './instruction-suggestion-dialog.component';
import { ScheduleApiService } from '../../services/schedule-api.service';
import { ScheduledPrompt, WatchFeedbackResponse } from '../../models/schedule.model';
import { expectNamedDialog, openInCdkDialog } from '../../../../testing/cdk-dialog';

/**
 * The suggestion review dialog (docs/specs/proactive-trust.md §3.3): the current and suggested
 * instructions side by side, Accept and Dismiss naming the suggestion shown, and a 409 read as a
 * newer suggestion having replaced it.
 */

function schedule(overrides: Partial<ScheduledPrompt> = {}): ScheduledPrompt {
  return {
    scheduleId: 'sched-1',
    label: 'Inbox watch',
    promptText: 'Check my notifications',
    cadence: 'interval',
    hourLocal: 0,
    intervalValue: 30,
    intervalUnit: 'minutes',
    timezone: 'UTC',
    state: 'active',
    runsToday: 0,
    maxRunsPerDay: 52,
    deliverEmail: false,
    mode: 'watch',
    standingInstructions: 'Tell me about reviews.\nTell me about Dependabot.',
    createdAt: '2026-11-25T00:00:00Z',
    updatedAt: '2026-11-25T00:00:00Z',
    ...overrides,
  };
}

function feedback(suggestionId: string | null, text = 'Tell me about reviews.\nNever tell me about Dependabot.'): WatchFeedbackResponse {
  return {
    sources: [],
    pendingSuggestion: suggestionId
      ? { suggestionId, text, reason: 'You marked 9 Dependabot items Not useful.', at: new Date().toISOString() }
      : null,
  };
}

function conflict(detail = 'This suggestion was replaced by a newer one, or already answered.'): HttpErrorResponse {
  return new HttpErrorResponse({ status: 409, error: { detail } });
}

describe('InstructionSuggestionDialogComponent', () => {
  let api: {
    get: ReturnType<typeof vi.fn>;
    feedback: ReturnType<typeof vi.fn>;
    acceptSuggestion: ReturnType<typeof vi.fn>;
    dismissSuggestion: ReturnType<typeof vi.fn>;
  };

  beforeEach(() => {
    api = {
      get: vi.fn().mockReturnValue(of(schedule())),
      feedback: vi.fn().mockReturnValue(of(feedback('sug-1'))),
      acceptSuggestion: vi.fn().mockReturnValue(of(schedule({ standingInstructions: 'new' }))),
      dismissSuggestion: vi.fn().mockReturnValue(of(undefined)),
    };
    TestBed.configureTestingModule({ providers: [{ provide: ScheduleApiService, useValue: api }] });
  });

  afterEach(() => {
    TestBed.inject(Dialog).closeAll();
    TestBed.resetTestingModule();
  });

  async function open(data: InstructionSuggestionDialogData = { scheduleId: 'sched-1', suggestionId: 'sug-1', label: 'Inbox watch' }) {
    const opened = await openInCdkDialog<
      InstructionSuggestionDialogComponent,
      InstructionSuggestionDialogData,
      InstructionSuggestionDialogResult
    >(InstructionSuggestionDialogComponent, { data });
    await new Promise((resolve) => setTimeout(resolve, 0));
    TestBed.tick();
    return opened;
  }

  function button(container: HTMLElement, text: string): HTMLButtonElement {
    return [...container.querySelectorAll('button')].find((b) => b.textContent!.trim() === text) as HTMLButtonElement;
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve, 0));
    TestBed.tick();
  }

  it('is a dialog named by its title and described by what it is about', async () => {
    const { container } = await open();
    expectNamedDialog(container, {
      name: 'Review suggested instructions',
      description: /“Inbox watch” suggests a change to what it tells you/,
    });
  });

  it('shows the current and suggested text side by side, marking what is removed and added', async () => {
    const { container } = await open();
    const current = container.querySelector('[data-testid="instructions-current"]')!;
    const suggested = container.querySelector('[data-testid="instructions-suggested"]')!;
    expect(current.querySelector('del')!.textContent).toContain('Removed: − Tell me about Dependabot.');
    expect(suggested.querySelector('ins')!.textContent).toContain('Added: + Never tell me about Dependabot.');
    expect(current.textContent).toContain('Tell me about reviews.');
    expect(container.querySelector('[data-testid="suggestion-reason"]')!.textContent).toContain('9 Dependabot items');
  });

  it('accepts the suggestion it shows, and closes with the new schedule', async () => {
    const { ref, container } = await open();
    const closed = firstValueFrom(ref.closed);
    button(container, 'Accept').click();
    const result = await closed;
    expect(api.acceptSuggestion).toHaveBeenCalledWith('sched-1', 'sug-1');
    expect(result).toEqual({ kind: 'accepted', schedule: schedule({ standingInstructions: 'new' }) });
  });

  it('dismisses it', async () => {
    const { ref, container } = await open();
    const closed = firstValueFrom(ref.closed);
    button(container, 'Dismiss').click();
    expect(await closed).toEqual({ kind: 'dismissed' });
    expect(api.dismissSuggestion).toHaveBeenCalledWith('sched-1', 'sug-1');
  });

  it('reads a 409 as a newer suggestion, and shows the newer one to answer', async () => {
    const { ref, container } = await open();
    api.acceptSuggestion.mockReturnValueOnce(throwError(() => conflict()));
    api.feedback.mockReturnValue(of(feedback('sug-2', 'Only reviews.')));
    let closed = false;
    ref.closed.subscribe(() => (closed = true));

    button(container, 'Accept').click();
    await settle();
    await settle();

    expect(closed).toBe(false);
    expect(container.querySelector('[data-testid="suggestion-notice"]')!.textContent).toContain(
      'A newer suggestion replaced the one you were reviewing',
    );
    expect(container.querySelector('[data-testid="instructions-suggested"]')!.textContent).toContain('Only reviews.');

    button(container, 'Accept').click();
    await settle();
    expect(api.acceptSuggestion).toHaveBeenLastCalledWith('sched-1', 'sug-2');
  });

  it('says so when a 409 leaves nothing pending', async () => {
    const { container } = await open();
    api.dismissSuggestion.mockReturnValueOnce(throwError(() => conflict()));
    api.feedback.mockReturnValue(of(feedback(null)));
    button(container, 'Dismiss').click();
    await settle();
    await settle();
    expect(container.querySelector('[data-testid="suggestion-none"]')!.textContent).toContain('already answered');
    expect(button(container, 'Close')).toBeTruthy();
  });

  it('says a schedule that no longer watches has nothing to change', async () => {
    const { container } = await open();
    api.acceptSuggestion.mockReturnValueOnce(
      throwError(() => conflict('Standing instructions are for a schedule in watch mode.')),
    );
    button(container, 'Accept').click();
    await settle();
    expect(container.querySelector('[data-testid="suggestion-error"]')!.textContent).toContain('no longer watches');
  });

  it('notes when the bell row named an older suggestion than the one pending', async () => {
    api.feedback.mockReturnValue(of(feedback('sug-9')));
    const { container } = await open();
    expect(container.querySelector('[data-testid="suggestion-notice"]')!.textContent).toContain('newer suggestion replaced');
  });

  it('says there is nothing waiting when nothing is', async () => {
    api.feedback.mockReturnValue(of(feedback(null)));
    const { container } = await open();
    expect(container.querySelector('[data-testid="suggestion-none"]')).not.toBeNull();
    expect(button(container, 'Accept')).toBeUndefined();
  });

  it('closes with nothing when cancelled', async () => {
    const { ref, container } = await open();
    const closed = firstValueFrom(ref.closed);
    (container.querySelector('button[aria-label="Close dialog"]') as HTMLButtonElement).click();
    expect(await closed).toBeUndefined();
  });
});

describe('diffLines', () => {
  it('keeps shared lines and marks the rest', () => {
    expect(diffLines('a\nb\nc', 'a\nx\nc')).toEqual([
      { kind: 'same', text: 'a' },
      { kind: 'removed', text: 'b' },
      { kind: 'added', text: 'x' },
      { kind: 'same', text: 'c' },
    ]);
    expect(diffLines('', 'new')).toEqual([{ kind: 'added', text: 'new' }]);
  });
});
