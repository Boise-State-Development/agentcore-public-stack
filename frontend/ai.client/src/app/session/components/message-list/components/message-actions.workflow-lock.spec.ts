import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { MarkdownService, provideMarkdown } from 'ngx-markdown';
import { MessageActionsComponent } from './message-actions.component';
import { Message } from '../../../services/models/message.model';
import { WorkflowRunStateService } from '../../../services/handoff/workflow-run-state.service';
import { RunReview } from '../../../services/handoff/workflow-run.models';

/**
 * #2863: a locked workflow's sheet open in a conversation that already has turns (started from `+`
 * mid-thread) holds every action here that sends a turn, with the reason in words, until Start.
 */

const LOCKED_SHEET = {
  draft: { agents: [], request: '' },
  phase: 'ready',
  request: 'Review it',
  steps: [],
  card: '',
  cardRemoved: false,
  fileIds: [],
  workflow: { ref: { skillId: 'SKL-1', name: 'nsf' }, document: { workflow: { requestLocked: true, request: 'Review it' } } },
} as unknown as RunReview;

const OFFER = { label: 'AWS service issue', modelName: null };
const NOTICE = { modelId: 'm', modelName: 'Claude Haiku 5.5', noticeText: 'Kept for review.', noticeDigest: 'd' };

describe('MessageActionsComponent — a locked workflow’s sheet holds the actions that send a turn (#2863)', () => {
  let fixture: ComponentFixture<MessageActionsComponent>;
  let component: MessageActionsComponent;
  let runState: WorkflowRunStateService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [MessageActionsComponent],
      // Continue records an implicit signal, a fire-and-forget POST.
      providers: [provideHttpClient(), provideHttpClientTesting(), provideMarkdown()],
    }).compileComponents();
    TestBed.inject(MarkdownService).parse = async () => '';
    runState = TestBed.inject(WorkflowRunStateService);

    fixture = TestBed.createComponent(MessageActionsComponent);
    component = fixture.componentInstance;
    // The conversation is read off the id, `msg-{sessionId}-{index}`.
    const message: Message = { id: 'msg-src-3', role: 'assistant', content: [{ type: 'text', text: 'cut' }] };
    fixture.componentRef.setInput('messages', [message]);
  });

  const el = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const button = (label: string): HTMLButtonElement => el().querySelector(`button[aria-label="${label}"]`)!;
  const reason = (): HTMLElement | null => el().querySelector('[data-testid="message-actions-locked"]');

  /** Each action: the input that shows it, its button, and the output it emits. */
  const actions = [
    {
      name: 'Continue on a truncated reply',
      show: () => fixture.componentRef.setInput('canContinue', true),
      label: 'Continue the truncated response',
      out: () => component.continueRequested,
    },
    {
      name: 'Continue on an interrupted reply',
      show: () => fixture.componentRef.setInput('interruptedReason', 'connection_lost'),
      label: 'Continue the interrupted response',
      out: () => component.continueRequested,
    },
    {
      name: 'Try again after an outage',
      show: () => fixture.componentRef.setInput('outageOffer', OFFER),
      label: 'Send your last message again',
      out: () => component.outageRetryRequested,
    },
    {
      name: 'Review notice',
      show: () => fixture.componentRef.setInput('modelNotice', NOTICE),
      label: 'Review the data-handling notice for Claude Haiku 5.5 and send your message again',
      out: () => component.modelNoticeReviewRequested,
    },
  ];

  for (const action of actions) {
    it(`${action.name} is off with the reason while locked, and sends once the sheet is cleared`, () => {
      action.show();
      runState.setReview('src', LOCKED_SHEET);
      fixture.detectChanges();
      let emitted = 0;
      action.out().subscribe(() => emitted++);

      const b = button(action.label);
      expect(b.disabled).toBe(true);
      expect(reason()?.textContent?.trim()).toBe('Start the workflow to chat.');
      b.click();
      expect(emitted).toBe(0);

      runState.clearReview('src');
      fixture.detectChanges();
      expect(b.disabled).toBe(false);
      expect(reason()).toBeNull();
      b.click();
      expect(emitted).toBe(1);
    });
  }

  it('another conversation’s locked sheet changes nothing, and with no action on screen there is no reason line', () => {
    runState.setReview('other', LOCKED_SHEET);
    fixture.componentRef.setInput('canContinue', true);
    fixture.detectChanges();
    expect(button('Continue the truncated response').disabled).toBe(false);

    runState.setReview('src', LOCKED_SHEET);
    fixture.componentRef.setInput('canContinue', false);
    fixture.detectChanges();
    expect(reason()).toBeNull();
  });
});
