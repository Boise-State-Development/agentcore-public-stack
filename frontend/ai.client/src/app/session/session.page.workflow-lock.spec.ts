import { signal } from '@angular/core';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ConversationPage } from './session.page';
import { WorkflowRunStateService } from './services/handoff/workflow-run-state.service';
import { RunReview } from './services/handoff/workflow-run.models';

/**
 * #2863: the page's message-action handlers (Continue, Try again, Review notice) are the guard behind
 * the disabled buttons. The page has some forty dependencies, so the handlers are run on a bare
 * instance carrying only the fields they read, rather than by standing the page up.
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

interface Handlers {
  onContinueRequested(): void;
  onOutageRetryRequested(): void;
  onModelNoticeReviewRequested(): Promise<void>;
}

describe('ConversationPage — message actions wait for a locked workflow’s Start (#2863)', () => {
  let runState: WorkflowRunStateService;
  let chat: { continueTruncatedTurn: ReturnType<typeof vi.fn>; submitChatRequest: ReturnType<typeof vi.fn> };
  let toast: { info: ReturnType<typeof vi.fn> };
  let notice: { confirmRequired: ReturnType<typeof vi.fn> };
  let page: Handlers;

  beforeEach(() => {
    runState = new WorkflowRunStateService();
    chat = { continueTruncatedTurn: vi.fn(async () => undefined), submitChatRequest: vi.fn(async () => undefined) };
    toast = { info: vi.fn() };
    notice = { confirmRequired: vi.fn(async () => true) };
    page = Object.assign(Object.create(ConversationPage.prototype), {
      workflowRunState: runState,
      toast,
      chatRequestService: chat,
      modelDataNotice: notice,
      chatStateService: { lastTurnModelNotice: () => ({ modelId: 'm' }), setLastTurnModelNotice: vi.fn() },
      effectiveSessionId: () => 'src',
      messages: signal([{ id: 'msg-src-0', role: 'user', content: [{ type: 'text', text: 'Summarize it' }] }]),
      binding: { boundAgentId: () => null },
      assistant: signal(null),
    }) as Handlers;
  });

  function lock(): void {
    runState.setReview('src', LOCKED_SHEET);
  }

  function clear(): void {
    runState.clearReview('src');
  }

  it('Continue sends nothing while locked, says why, and continues once the sheet is cleared', () => {
    lock();
    page.onContinueRequested();
    expect(chat.continueTruncatedTurn).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledWith('Workflow not started', 'Start the workflow to chat.');

    clear();
    page.onContinueRequested();
    expect(chat.continueTruncatedTurn).toHaveBeenCalledWith('src', undefined);
  });

  it('Try again sends nothing while locked, and resends the last message once the sheet is cleared', () => {
    lock();
    page.onOutageRetryRequested();
    expect(chat.submitChatRequest).not.toHaveBeenCalled();

    clear();
    page.onOutageRetryRequested();
    expect(chat.submitChatRequest).toHaveBeenCalledWith('Summarize it', 'src', undefined, undefined);
  });

  it('Review notice opens no notice and sends nothing while locked, and resends once the sheet is cleared', async () => {
    lock();
    await page.onModelNoticeReviewRequested();
    expect(notice.confirmRequired).not.toHaveBeenCalled();
    expect(chat.submitChatRequest).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledTimes(1);

    clear();
    await page.onModelNoticeReviewRequested();
    expect(notice.confirmRequired).toHaveBeenCalled();
    expect(chat.submitChatRequest).toHaveBeenCalledWith('Summarize it', 'src', undefined, undefined);
  });

  it('another conversation’s locked sheet changes nothing', () => {
    runState.setReview('other', LOCKED_SHEET);
    page.onOutageRetryRequested();
    expect(chat.submitChatRequest).toHaveBeenCalled();
    expect(toast.info).not.toHaveBeenCalled();
  });
});
