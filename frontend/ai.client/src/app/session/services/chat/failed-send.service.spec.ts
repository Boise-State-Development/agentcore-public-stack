import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FailedSendService } from './failed-send.service';
import { ChatStateService } from './chat-state.service';
import { WorkflowRunStateService } from '../handoff/workflow-run-state.service';
import { RunReview } from '../handoff/workflow-run.models';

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

/** #2863: Retry on a "Not sent" message is a turn too, so a locked workflow's sheet holds it until Start. */
describe('FailedSendService — a locked workflow’s sheet holds Retry (#2863)', () => {
  let service: FailedSendService;
  let runState: WorkflowRunStateService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [{ provide: ChatStateService, useValue: { isSessionLoading: () => false } }],
    });
    service = TestBed.inject(FailedSendService);
    runState = TestBed.inject(WorkflowRunStateService);
  });

  it('is not offered and does not resend while locked, and does once the sheet is cleared', () => {
    const resend = vi.fn();
    service.register('msg-src-4', 'src', resend);
    runState.setReview('src', LOCKED_SHEET);

    expect(service.canRetry('msg-src-4')).toBe(false);
    service.retry('msg-src-4');
    expect(resend).not.toHaveBeenCalled();

    runState.clearReview('src');
    expect(service.canRetry('msg-src-4')).toBe(true);
    service.retry('msg-src-4');
    expect(resend).toHaveBeenCalledTimes(1);
  });

  it('another conversation’s locked sheet changes nothing', () => {
    service.register('msg-src-4', 'src', vi.fn());
    runState.setReview('other', LOCKED_SHEET);
    expect(service.canRetry('msg-src-4')).toBe(true);
  });
});
