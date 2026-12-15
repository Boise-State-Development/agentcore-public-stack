import { ComponentFixture, TestBed } from '@angular/core/testing';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { provideMarkdown, MarkdownService } from 'ngx-markdown';
import { MessageActionsComponent } from './message-actions.component';
import { Message, MessageFeedback } from '../../../services/models/message.model';
import { MessageFeedbackService } from '../../../services/session/message-feedback.service';
import { signal } from '@angular/core';
import { ShortcutTargetsService } from '../../../../components/shortcuts/shortcut-targets.service';

function makeMessage(text: string): Message {
  return {
    id: 'msg-1',
    role: 'assistant',
    content: [{ type: 'text', text }],
  };
}

function continueButton(fixture: ComponentFixture<MessageActionsComponent>): HTMLButtonElement | null {
  return fixture.nativeElement.querySelector(
    'button[aria-label="Continue the truncated response"]',
  );
}

describe('MessageActionsComponent — Continue affordance', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let component: MessageActionsComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown()],
    }).compileComponents();

    const markdownService = TestBed.inject(MarkdownService);
    markdownService.parse = async () => '';

    fixture = TestBed.createComponent(MessageActionsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('messages', [makeMessage('partial answer')]);
  });

  it('hides the Continue button by default', () => {
    fixture.detectChanges();
    expect(continueButton(fixture)).toBeNull();
  });

  it('shows the Continue button when canContinue is true', () => {
    fixture.componentRef.setInput('canContinue', true);
    fixture.detectChanges();
    expect(continueButton(fixture)).not.toBeNull();
  });

  it('says the answer hit the output limit and that Continue resumes it', () => {
    fixture.componentRef.setInput('canContinue', true);
    fixture.detectChanges();
    const notice = fixture.nativeElement.querySelector('[data-testid="max-tokens-notice"]') as HTMLElement;
    expect(notice).not.toBeNull();
    // Names the cause (the model's output cap, not a failure) and what the
    // button does, so a user does not resend the whole request instead.
    expect(notice.textContent).toContain("Cut off at the model's output limit.");
    expect(notice.textContent).toContain('Continue picks up where it stopped.');
  });

  it('shows no output-limit notice without canContinue', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-testid="max-tokens-notice"]')).toBeNull();
  });

  it('emits continueRequested when the Continue button is clicked', () => {
    fixture.componentRef.setInput('canContinue', true);
    fixture.detectChanges();

    let emitted = 0;
    component.continueRequested.subscribe(() => emitted++);

    continueButton(fixture)!.click();
    expect(emitted).toBe(1);
  });
});

describe('MessageActionsComponent — interrupted-turn chip', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let component: MessageActionsComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown()],
    }).compileComponents();

    const markdownService = TestBed.inject(MarkdownService);
    markdownService.parse = async () => '';

    fixture = TestBed.createComponent(MessageActionsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('messages', [makeMessage('partial answer')]);
  });

  it('shows "Response interrupted" + a Continue button for connection_lost', () => {
    fixture.componentRef.setInput('interruptedReason', 'connection_lost');
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Response interrupted');
    const btn = fixture.nativeElement.querySelector(
      'button[aria-label="Continue the interrupted response"]',
    );
    expect(btn).not.toBeNull();
  });

  it('emits continueRequested when the interrupted Continue button is clicked', () => {
    fixture.componentRef.setInput('interruptedReason', 'connection_lost');
    fixture.detectChanges();

    let emitted = 0;
    component.continueRequested.subscribe(() => emitted++);
    fixture.nativeElement
      .querySelector('button[aria-label="Continue the interrupted response"]')!
      .click();
    expect(emitted).toBe(1);
  });

  it('shows "You stopped this response" with NO Continue for user_stopped', () => {
    fixture.componentRef.setInput('interruptedReason', 'user_stopped');
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('You stopped this response');
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Continue the interrupted response"]'),
    ).toBeNull();
  });

  it('max_tokens Continue takes precedence over an interrupted reason', () => {
    fixture.componentRef.setInput('canContinue', true);
    fixture.componentRef.setInput('interruptedReason', 'connection_lost');
    fixture.detectChanges();

    // The truncated-turn label wins; the interrupted chip is not also shown.
    expect(fixture.nativeElement.textContent).toContain("Cut off at the model's output limit");
    expect(fixture.nativeElement.textContent).not.toContain('Response interrupted');
  });
});

/** Duck-typed MessageFeedbackService: records calls, serves a fixed value. */
class FakeFeedbackService {
  unavailable = signal(false);
  isPending = signal(() => false);
  current: MessageFeedback | null = null;
  set: Array<{ id: string; value: 1 | -1; reason?: string }> = [];
  cleared: string[] = [];
  retried: string[] = [];
  requestRetry(message: Message): void {
    this.retried.push(message.id);
  }
  signals: Array<{ id: string; kind: string }> = [];
  recordSignal(message: Message, kind: string): void {
    this.signals.push({ id: message.id, kind });
  }
  feedbackFor(): MessageFeedback | null {
    return this.current;
  }
  async setFeedback(message: Message, value: 1 | -1, reason?: string): Promise<void> {
    this.set.push({ id: message.id, value, reason });
  }
  async clearFeedback(message: Message): Promise<void> {
    this.cleared.push(message.id);
  }
}

function serverMessage(text: string, id = 'msg-sess-1-3'): Message {
  return { id, role: 'assistant', content: [{ type: 'text', text }] };
}

describe('MessageActionsComponent — thumbs feedback', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let feedback: FakeFeedbackService;

  const up = () => fixture.nativeElement.querySelector('button[aria-label="Good response"], button[aria-label="Remove thumbs up"]') as HTMLButtonElement | null;
  const down = () => fixture.nativeElement.querySelector('button[aria-label="Bad response"], button[aria-label="Remove thumbs down"]') as HTMLButtonElement | null;

  beforeEach(async () => {
    feedback = new FakeFeedbackService();
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown(), { provide: MessageFeedbackService, useValue: feedback }],
    }).compileComponents();
    TestBed.inject(MarkdownService).parse = async () => '';
    fixture = TestBed.createComponent(MessageActionsComponent);
    fixture.componentRef.setInput('messages', [serverMessage('answer')]);
  });

  it('renders an unpressed thumbs pair with tooltips for a server-shaped message', () => {
    fixture.detectChanges();
    expect(up()).not.toBeNull();
    expect(down()).not.toBeNull();
    expect(up()!.getAttribute('aria-pressed')).toBe('false');
    expect(up()!.getAttribute('aria-label')).toBe('Good response');
    // No free-text input anywhere in the affordance.
    expect(fixture.nativeElement.querySelector('input, textarea')).toBeNull();
  });

  it('hides the pair for a message whose id carries no server index', () => {
    fixture.componentRef.setInput('messages', [serverMessage('x', 'placeholder')]);
    fixture.detectChanges();
    expect(up()).toBeNull();
  });

  it('hides the pair once the service reports the surface unavailable', () => {
    feedback.unavailable.set(true);
    fixture.detectChanges();
    expect(up()).toBeNull();
  });

  it('thumbs up sets +1 on the run\'s last message', () => {
    fixture.componentRef.setInput('messages', [serverMessage('a', 'msg-sess-1-2'), serverMessage('b', 'msg-sess-1-3')]);
    fixture.detectChanges();
    up()!.click();
    expect(feedback.set).toEqual([{ id: 'msg-sess-1-3', value: 1, reason: undefined }]);
  });

  it('clicking the pressed thumb withdraws it', () => {
    feedback.current = { value: 1, updatedAt: 't' };
    fixture.detectChanges();
    expect(up()!.getAttribute('aria-pressed')).toBe('true');
    expect(up()!.getAttribute('aria-label')).toBe('Remove thumbs up');
    up()!.click();
    expect(feedback.cleared).toEqual(['msg-sess-1-3']);
    expect(feedback.set).toEqual([]);
  });

  it('a thumbs down reveals the reason codes and a pick re-sends with the code', () => {
    feedback.current = { value: -1, updatedAt: 't' };
    fixture.detectChanges();
    const group = fixture.nativeElement.querySelector('[role="group"]');
    expect(group).not.toBeNull();
    // Reason chips are the pressable ones; the Retry button shares the group but is not a reason.
    const chips = Array.from(group.querySelectorAll('button[aria-pressed]')) as HTMLButtonElement[];
    expect(chips.map((c) => c.textContent!.trim())).toEqual([
      'Wrong or made up',
      'Ignored instructions',
      'Too long / short',
      'A tool failed',
      'Out of date',
      'Something else',
    ]);
    chips[1].click();
    expect(feedback.set).toEqual([{ id: 'msg-sess-1-3', value: -1, reason: 'instructions' }]);
  });

  it('a thumbs down offers "Retry with that in mind", which asks the service to draft a correction', () => {
    feedback.current = { value: -1, reason: 'wrong', updatedAt: 't' };
    fixture.detectChanges();
    const retry = fixture.nativeElement.querySelector('button[aria-label="Retry with that in mind"]') as HTMLButtonElement;
    expect(retry).not.toBeNull();
    retry.click();
    expect(feedback.retried).toEqual(['msg-sess-1-3']);
    expect(feedback.set).toEqual([]);
  });

  it('Continue records the implicit signal on the run\'s last message and still emits', () => {
    fixture.componentRef.setInput('canContinue', true);
    fixture.detectChanges();
    let emitted = 0;
    fixture.componentInstance.continueRequested.subscribe(() => emitted++);
    (fixture.nativeElement.querySelector('button[aria-label="Continue the truncated response"]') as HTMLButtonElement).click();
    expect(emitted).toBe(1);
    expect(feedback.signals).toEqual([{ id: 'msg-sess-1-3', kind: 'continue' }]);
  });

  it('reason codes stay hidden on a thumbs up', () => {
    feedback.current = { value: 1, updatedAt: 't' };
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="group"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('button[aria-label="Retry with that in mind"]')).toBeNull();
  });
});

describe('MessageActionsComponent — the copy shortcut', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let targets: ShortcutTargetsService;

  function copyButton(): HTMLButtonElement {
    return fixture.nativeElement.querySelector('button[aria-label="Copy message"]');
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown()],
    }).compileComponents();

    const markdownService = TestBed.inject(MarkdownService);
    markdownService.parse = async () => '';
    targets = TestBed.inject(ShortcutTargetsService);

    fixture = TestBed.createComponent(MessageActionsComponent);
    fixture.componentRef.setInput('messages', [makeMessage('the answer')]);
  });

  it('is not registered on an older response', () => {
    fixture.detectChanges();
    expect(targets.canCopyLatestResponse()).toBe(false);
    expect(copyButton().getAttribute('aria-keyshortcuts')).toBeNull();
  });

  it('registers the newest response and advertises the shortcut on its button', () => {
    fixture.componentRef.setInput('latest', true);
    fixture.detectChanges();
    expect(targets.canCopyLatestResponse()).toBe(true);
    expect(copyButton().getAttribute('aria-keyshortcuts')).toMatch(/^(Meta|Control)\+Shift\+C$/);
  });

  it('hands the shortcut on when it stops being the newest, and on destroy', () => {
    fixture.componentRef.setInput('latest', true);
    fixture.detectChanges();
    fixture.componentRef.setInput('latest', false);
    fixture.detectChanges();
    expect(targets.canCopyLatestResponse()).toBe(false);

    fixture.componentRef.setInput('latest', true);
    fixture.detectChanges();
    fixture.destroy();
    expect(targets.canCopyLatestResponse()).toBe(false);
  });

  it('copies through the same path as the button', async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true });
    fixture.componentRef.setInput('latest', true);
    fixture.detectChanges();

    expect(await targets.copyLatestResponse()).toBe(true);
    expect(write).toHaveBeenCalledWith('the answer');
  });

  it('has nothing to copy while the response has no text yet', () => {
    fixture.componentRef.setInput('messages', [{ id: 'msg-1', role: 'assistant', content: [] }]);
    fixture.componentRef.setInput('latest', true);
    fixture.detectChanges();
    expect(targets.canCopyLatestResponse()).toBe(false);
  });
});

describe('MessageActionsComponent — provider outage row', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let component: MessageActionsComponent;

  const offer = { label: 'AWS service issue', modelName: 'Claude Opus 5.5' };

  function row(): HTMLElement | null {
    return fixture.nativeElement.querySelector('[data-testid="provider-outage-row"]');
  }

  function button(label: string): HTMLButtonElement | null {
    return fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown()],
    }).compileComponents();
    TestBed.inject(MarkdownService).parse = async () => '';

    fixture = TestBed.createComponent(MessageActionsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('messages', [makeMessage('⚠️ down')]);
  });

  it('shows nothing without an outage', () => {
    fixture.detectChanges();
    expect(row()).toBeNull();
  });

  it('says whose fault it is and offers Try again, with no model switch', () => {
    fixture.componentRef.setInput('outageOffer', offer);
    fixture.detectChanges();

    expect(row()?.textContent).toContain('AWS service issue');
    expect(button('Send your last message again on Claude Opus 5.5')?.textContent).toContain('Try again');
    expect(row()?.textContent).not.toContain('Try with');
  });

  it('emits when Try again is clicked', () => {
    fixture.componentRef.setInput('outageOffer', { ...offer, modelName: null });
    fixture.detectChanges();
    let clicks = 0;
    component.outageRetryRequested.subscribe(() => clicks++);

    button('Send your last message again')!.click();

    expect(clicks).toBe(1);
  });
});

describe('MessageActionsComponent — model notice row', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let component: MessageActionsComponent;

  const notice = {
    modelId: 'us.anthropic.claude-haiku-5-5',
    modelName: 'Claude Haiku 5.5',
    noticeText: 'Kept for review.',
    noticeDigest: 'd',
  };

  function row(): HTMLElement | null {
    return fixture.nativeElement.querySelector('[data-testid="model-notice-row"]');
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      providers: [provideMarkdown()],
    }).compileComponents();
    TestBed.inject(MarkdownService).parse = async () => '';

    fixture = TestBed.createComponent(MessageActionsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('messages', [makeMessage('confirm first')]);
  });

  it('shows nothing without a refused notice', () => {
    fixture.detectChanges();
    expect(row()).toBeNull();
  });

  it('offers Review notice, named for the model, and emits on click', () => {
    fixture.componentRef.setInput('modelNotice', notice);
    fixture.detectChanges();
    let clicks = 0;
    component.modelNoticeReviewRequested.subscribe(() => clicks++);

    const button = fixture.nativeElement.querySelector(
      'button[aria-label="Review the data-handling notice for Claude Haiku 5.5 and send your message again"]',
    ) as HTMLButtonElement;
    expect(button.textContent).toContain('Review notice');
    expect(row()?.textContent).toContain('Kept for review');
    button.click();

    expect(clicks).toBe(1);
  });
});
