import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfigService } from '../../../services/config.service';
import { FileMetadata, FileUploadService } from '../../../services/file-upload/file-upload.service';
import { FEATURES } from '../../../services/features';
import { ToastService } from '../../../services/toast/toast.service';
import { WorkflowDocument, WorkflowStepView } from '../../../services/workflows/workflow.models';
import { ChatHttpService } from '../chat/chat-http.service';
import { ChatRequestService } from '../chat/chat-request.service';
import { ChatStateService } from '../chat/chat-state.service';
import { ComposerDraftService } from '../session/composer-draft.service';
import { ConversationBindingService } from '../session/conversation-binding.service';
import { MessageMapService } from '../session/message-map.service';
import { SessionService } from '../session/session.service';
import { HandoffBriefService } from './handoff-brief.service';
import { HandoffNotificationService } from './handoff-notification.service';
import { WorkflowRunStateService } from './workflow-run-state.service';
import { CreateWorkflowRunResponse, RunDraft } from './workflow-run.models';
import { WorkflowRunQueueService } from './workflow-run-queue.service';
import { WorkflowRunService, canStart, initialFileIds } from './workflow-run.service';

/** A saved workflow's sheet in `WorkflowRunService` (workflow-designer.md §8.3, §10, §11, PR-D.2). */

const API = 'https://api.test';
const RUNS = `${API}/sessions/src/workflow-runs`;
const WORKFLOW = `${API}/workflows/skill-1/review`;

function savedStep(name: string, agentId: string, agent: Partial<WorkflowStepView['agent']> = {}, reads = ['request', 'files']): WorkflowStepView {
  return {
    name,
    kind: 'agent',
    agentId,
    agentVersion: 1,
    reads,
    effectiveRequest: 'Review this proposal',
    agent: { canRun: true, name: name.toUpperCase(), hasIcon: false, publishedVersion: 1, changed: false, runsDraft: false, ...agent },
  };
}

/** A prompt step (workflow-designer §21.3): its worker is a model, judged as the starter. */
function promptSavedStep(name: string, reads: string[], model: Partial<NonNullable<WorkflowStepView['model']>> = {}): WorkflowStepView {
  const view = { canRun: true, modelId: 'us.anthropic.claude-haiku-5-5', name: 'Haiku 5.5', inputPricePerMillionTokens: 1, ...model };
  return {
    name,
    kind: 'prompt',
    agentId: '',
    modelId: 'us.anthropic.claude-haiku-5-5',
    reads,
    request: `Read it as ${name}`,
    effectiveRequest: `Read it as ${name}`,
    agent: { canRun: view.canRun, name: view.canRun ? view.name : undefined, hasIcon: false, changed: false, runsDraft: false, modelId: view.modelId },
    model: view,
  };
}

function doc(steps: WorkflowStepView[], overrides: Partial<WorkflowDocument['workflow']> = {}, blockers: WorkflowDocument['sheet']['blockers'] = []): WorkflowDocument {
  return {
    workflow: {
      skillId: 'skill-1',
      name: 'review',
      title: 'Proposal review',
      version: 3,
      files: 'any',
      request: 'Review this proposal',
      steps,
      result: { mode: 'card', steps: steps.map((s) => s.name) },
      fingerprint: 'fp',
      isOwned: true,
      ...overrides,
    },
    sheet: { startable: blockers.length === 0, blockers },
  };
}

function draftFor(document: WorkflowDocument): RunDraft {
  return {
    agents: document.workflow.steps.map((s) => ({ agentId: s.agentId, agentName: s.agent.name ?? '' })),
    request: document.workflow.request ?? '',
    workflow: { ref: { skillId: 'skill-1', name: 'review' }, document },
  };
}

function created(steps: { name: string; agentId: string }[]): CreateWorkflowRunResponse {
  return {
    run: {
      runId: 'run1',
      sessionId: 'src',
      status: 'open',
      request: 'Review this proposal',
      steps: steps.map((s, i) => ({
        stepId: `s${i + 1}`,
        handoffId: `h${i + 1}`,
        agentId: s.agentId,
        agentName: s.name.toUpperCase(),
        request: 'Review this proposal',
        removed: false,
        stepName: s.name,
      })),
      fileIds: [],
      limits: { maxSteps: 8, concurrency: 4 },
      sourceMessageIndex: -1,
      createdAt: '2026-11-20T00:00:00Z',
      updatedAt: '2026-11-20T00:00:00Z',
    },
    excerpt: '',
    excerptHash: 'h',
    excerptTokens: 0,
    contextBlock: '',
    sourceMessageIndex: -1,
    sourceTitle: 'Proposal review',
    steps: steps.map((s, i) => ({
      stepId: `s${i + 1}`,
      handoffId: `h${i + 1}`,
      agentId: s.agentId,
      agentName: s.name.toUpperCase(),
      request: 'Review this proposal',
      prompt: 'Review this proposal',
    })),
  };
}

describe('WorkflowRunService, for a saved workflow', () => {
  let service: WorkflowRunService;
  let state: WorkflowRunStateService;
  let http: HttpTestingController;
  let files: FileMetadata[];
  const composerReady = signal<string[]>([]);
  const toastError = vi.fn();

  beforeEach(() => {
    files = [];
    composerReady.set([]);
    toastError.mockClear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: () => API } },
        { provide: FEATURES, useValue: { handoffBrief: true, handoffs: true, workflowRuns: true, workflows: true } },
        { provide: FileUploadService, useValue: { listSessionFiles: async () => files, readyUploadIds: composerReady } },
        { provide: MessageMapService, useValue: { getMessagesForSession: () => signal([]) } },
        { provide: ChatRequestService, useValue: { buildHandoffBriefRequest: vi.fn(), submitHandoffRequest: vi.fn() } },
        { provide: ChatStateService, useValue: { isSessionLoading: () => false, viewedSessionId: () => 'src' } },
        { provide: ChatHttpService, useValue: { cancelChatRequest: vi.fn() } },
        { provide: SessionService, useValue: { mergedSessionsResource: () => ({ sessions: [] }) } },
        { provide: ComposerDraftService, useValue: { request: vi.fn() } },
        { provide: ConversationBindingService, useValue: { queryParamsFor: () => ({}) } },
        { provide: Router, useValue: { navigate: vi.fn() } },
        { provide: ToastService, useValue: { info: vi.fn(), success: vi.fn(), warning: vi.fn(), error: toastError, dismiss: vi.fn() } },
        { provide: HandoffNotificationService, useValue: { onStateChange: vi.fn(), canOffer: () => false } },
        { provide: HandoffBriefService, useValue: { preempt: vi.fn().mockResolvedValue(undefined), stream: vi.fn() } },
      ],
    });
    service = TestBed.inject(WorkflowRunService);
    state = TestBed.inject(WorkflowRunStateService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('creates the run from the workflow, not from the Agents, and marks each step', async () => {
    const document = doc([savedStep('generalist', 'a1', { changed: true, publishedVersion: 6 }), savedStep('colleague', 'a2')]);
    const opened = service.open('src', draftFor(document));
    const req = http.expectOne(RUNS);
    expect(req.request.body).toEqual({
      request: 'Review this proposal',
      workflow: { skillId: 'skill-1', name: 'review', removedSteps: [] },
    });
    req.flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await opened;

    const review = state.reviewFor('src')!;
    expect(review.phase).toBe('ready');
    expect(review.steps.map((s) => s.workflowStep?.name)).toEqual(['generalist', 'colleague']);
    expect(review.steps[0].workflowStep).toMatchObject({ changed: true, publishedVersion: 6, unavailable: false });
    // An empty conversation has nothing to brief, so none is asked for.
    expect(review.brief).toBeUndefined();
  });

  it('cancel dismisses the run and leaves the composer alone: the request is the workflow’s, not a message it gave up', async () => {
    const document = doc([savedStep('generalist', 'a1'), savedStep('colleague', 'a2')]);
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await opened;
    expect(state.reviewFor('src')?.request).toBe('Review this proposal');

    service.cancel('src');
    http.expectOne(`${RUNS}/run1/dismiss`).flush(null, { status: 204, statusText: 'No Content' });
    expect(state.reviewFor('src')).toBeUndefined();
    expect(TestBed.inject(ComposerDraftService).request).not.toHaveBeenCalled();
  });

  it('a locked workflow holds the chat from open until Start’s approve answers, and a refused approve keeps it (#2863)', async () => {
    const document = doc([savedStep('generalist', 'a1'), savedStep('colleague', 'a2')], { files: 'none', requestLocked: true });
    const opened = service.open('src', draftFor(document));
    expect(state.chatLockFor('src')).toBe('Start the workflow to chat.');
    const response = created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]);
    http.expectOne(RUNS).flush(response);
    await opened;
    expect(state.chatLockFor('src')).toBe('Start the workflow to chat.');

    const refused = service.start('src');
    expect(state.chatLockFor('src')).toBe('Start the workflow to chat.');
    http.expectOne(`${RUNS}/run1/approve`).flush({}, { status: 500, statusText: 'x' });
    await refused;
    expect(state.reviewFor('src')?.phase).toBe('ready');
    expect(state.chatLockFor('src')).toBe('Start the workflow to chat.');

    vi.spyOn(TestBed.inject(WorkflowRunQueueService), 'enqueue').mockImplementation(() => undefined);
    const started = service.start('src');
    http.expectOne(`${RUNS}/run1/approve`).flush({ ...response.run, status: 'approved', card: { text: '', removed: false } });
    await started;
    expect(state.chatLockFor('src')).toBeNull();
  });

  it('a step the starter can’t run holds the sheet before the run exists, then creates it without that step and its readers', async () => {
    const document = doc(
      [
        savedStep('generalist', 'a1'),
        savedStep('colleague', 'a2'),
        savedStep('outsider', 'a3', { canRun: false, name: undefined }),
        savedStep('summary', 'a4', {}, ['outsider']),
      ],
      {},
      [{ code: 'step_unavailable', step: 'outsider', message: "You can't use this step's Agent" }],
    );
    await service.open('src', draftFor(document));
    http.expectNone(RUNS);
    let review = state.reviewFor('src')!;
    expect(review.phase).toBe('blocked');
    expect(canStart(review)).toBe(false);
    expect(review.steps.find((s) => s.workflowStep?.name === 'outsider')?.workflowStep?.unavailable).toBe(true);

    service.removeStep('src', 'workflow-step:outsider');
    review = state.reviewFor('src')!;
    expect(review.removedSteps).toEqual(['outsider', 'summary']);
    expect(review.phase).toBe('loading');
    const req = http.expectOne(RUNS);
    expect(req.request.body.workflow.removedSteps).toEqual(['outsider', 'summary']);
    req.flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await Promise.resolve();
    await Promise.resolve();
    expect(state.reviewFor('src')?.phase).toBe('ready');
  });

  it('on a ready sheet, removing a step removes every step that reads it, and approve sends them removed', async () => {
    const document = doc([
      savedStep('generalist', 'a1'),
      savedStep('colleague', 'a2'),
      savedStep('summary', 'a3', {}, ['request', 'generalist', 'colleague']),
      savedStep('editor', 'a4', {}, ['summary']),
    ]);
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(
      created([
        { name: 'generalist', agentId: 'a1' },
        { name: 'colleague', agentId: 'a2' },
        { name: 'summary', agentId: 'a3' },
        { name: 'editor', agentId: 'a4' },
      ]),
    );
    await opened;

    expect(service.removeStep('src', 's2')).toEqual(['s2', 's3', 's4']);
    expect(state.reviewFor('src')!.steps.map((s) => s.removed)).toEqual([false, true, true, true]);

    void service.start('src');
    const approve = http.expectOne(`${RUNS}/run1/approve`);
    expect(approve.request.body.steps).toEqual([
      { stepId: 's1' },
      { stepId: 's2', removed: true },
      { stepId: 's3', removed: true },
      { stepId: 's4', removed: true },
    ]);
    approve.flush({}, { status: 500, statusText: 'x' });
  });

  it('a step every other step reads stays, and a run of mentions removes one step at a time', async () => {
    const document = doc([savedStep('generalist', 'a1'), savedStep('summary', 'a2', {}, ['generalist'])]);
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'summary', agentId: 'a2' }]));
    await opened;

    expect(service.removeStep('src', 's1')).toEqual([]);
    expect(service.removeStep('src', 's2')).toEqual(['s2']);
  });

  it('anything else that blocks the workflow is the sheet’s error, and nothing is created', async () => {
    const document = doc([savedStep('generalist', 'a1')], {}, [{ code: 'too_few_steps', message: 'A workflow needs at least 2 steps to start' }]);
    await service.open('src', draftFor(document));
    http.expectNone(RUNS);
    expect(state.reviewFor('src')).toMatchObject({ phase: 'error', error: 'A workflow needs at least 2 steps to start.' });
  });

  it('shows the server’s blockers when create refuses', async () => {
    const document = doc([savedStep('generalist', 'a1'), savedStep('colleague', 'a2')]);
    const opened = service.open('src', draftFor(document));
    http
      .expectOne(RUNS)
      .flush(
        { detail: { code: 'workflow_blocked', message: "You can't use this step's Agent.", blockers: [] } },
        { status: 422, statusText: 'Unprocessable' },
      );
    await opened;
    expect(state.reviewFor('src')).toMatchObject({ phase: 'error', error: "You can't use this step's Agent." });
  });

  it('Mark as reviewed records the Agent’s published version in the file, for the owner', async () => {
    const document = doc([savedStep('generalist', 'a1', { changed: true, publishedVersion: 6 }), savedStep('colleague', 'a2')]);
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await opened;

    const marked = service.markReviewed('src', 'generalist');
    const put = http.expectOne(WORKFLOW);
    expect(put.request.method).toBe('PUT');
    expect(put.request.body.steps.map((s: { agentVersion: number }) => s.agentVersion)).toEqual([6, 1]);
    expect(put.request.body.version).toBeUndefined();
    const saved = doc([savedStep('generalist', 'a1', { publishedVersion: 6 }), savedStep('colleague', 'a2')], { version: 4 });
    put.flush({ ...saved, written: true });
    await marked;

    const review = state.reviewFor('src')!;
    expect(review.steps[0].workflowStep?.changed).toBe(false);
    expect(review.workflow?.document.workflow.version).toBe(4);
    expect(review.reviewingStep).toBeUndefined();
  });

  it('Mark as reviewed does nothing for someone the workflow is shared with', async () => {
    const document = doc([savedStep('generalist', 'a1', { changed: true, publishedVersion: 6 }), savedStep('colleague', 'a2')], { isOwned: false });
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await opened;
    await service.markReviewed('src', 'generalist');
    http.expectNone(WORKFLOW);
  });

  it('a workflow that takes one file ticks at most one, and swaps on a second tick', async () => {
    files = [
      { uploadId: 'f1', filename: 'a.pdf', mimeType: 'application/pdf', sizeBytes: 1, sessionId: 'src', status: 'ready', createdAt: '' },
      { uploadId: 'f2', filename: 'b.pdf', mimeType: 'application/pdf', sizeBytes: 1, sessionId: 'src', status: 'ready', createdAt: '' },
    ];
    const document = doc([savedStep('generalist', 'a1'), savedStep('colleague', 'a2')], { files: 'one' });
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
    await opened;
    await new Promise((resolve) => setTimeout(resolve));

    expect(canStart(state.reviewFor('src')!)).toBe(false);
    service.setFileShared('src', 'f1', true);
    service.setFileShared('src', 'f2', true);
    expect(state.reviewFor('src')?.fileIds).toEqual(['f2']);
    expect(canStart(state.reviewFor('src')!)).toBe(true);
  });

  async function openOneFileSheet(): Promise<void> {
    const document = doc([savedStep('generalist', 'a1')], { files: 'one' });
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }]));
    await opened;
    await new Promise((resolve) => setTimeout(resolve));
  }

  const pdf = (uploadId: string): FileMetadata => ({
    uploadId,
    filename: `${uploadId}.pdf`,
    mimeType: 'application/pdf',
    sizeBytes: 1,
    sessionId: 'src',
    status: 'ready',
    createdAt: '',
  });

  it('a workflow that takes one file ticks the conversation’s only file, so Start is ready', async () => {
    files = [pdf('only')];
    await openOneFileSheet();

    expect(state.reviewFor('src')?.fileIds).toEqual(['only']);
    expect(canStart(state.reviewFor('src')!)).toBe(true);
  });

  it('with two files and none recent, a one-file workflow leaves the choice to the user', async () => {
    files = [pdf('f1'), pdf('f2')];
    await openOneFileSheet();

    expect(state.reviewFor('src')?.fileIds).toEqual([]);
  });

  it('a file waiting on the composer counts as recent, and Look again ticks it', async () => {
    files = [pdf('old')];
    await openOneFileSheet();
    expect(state.reviewFor('src')?.fileIds).toEqual(['old']);

    // The user unticks the old file, then attaches the proposal while the sheet is open.
    service.setFileShared('src', 'old', false);
    files = [pdf('old'), pdf('new')];
    composerReady.set(['new']);
    service.refreshFiles('src');
    await new Promise((resolve) => setTimeout(resolve));

    expect(state.reviewFor('src')?.fileIds).toEqual(['new']);
  });

  it('Look again keeps a file the user ticked over a newer one', async () => {
    files = [pdf('f1'), pdf('f2')];
    await openOneFileSheet();
    service.setFileShared('src', 'f1', true);

    files = [pdf('f1'), pdf('f2'), pdf('f3')];
    composerReady.set(['f3']);
    service.refreshFiles('src');
    await new Promise((resolve) => setTimeout(resolve));

    expect(state.reviewFor('src')?.fileIds).toEqual(['f1']);
  });

  it('a file dropped on the sheet (#2786) replaces the ticked one for a one-file workflow', async () => {
    files = [pdf('f1'), pdf('f2')];
    await openOneFileSheet();
    service.setFileShared('src', 'f1', true);

    files = [pdf('f1'), pdf('f2'), pdf('dropped')];
    await service.attachFiles('src', ['dropped']);

    expect(state.reviewFor('src')?.files?.map((f) => f.uploadId)).toEqual(['f1', 'f2', 'dropped']);
    expect(state.reviewFor('src')?.fileIds).toEqual(['dropped']);
    expect(canStart(state.reviewFor('src')!)).toBe(true);
  });

  it('a file dropped on the sheet (#2786) joins the ticked ones for an any-files workflow', async () => {
    files = [pdf('f1')];
    const document = doc([savedStep('generalist', 'a1')], { files: 'any' });
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }]));
    await opened;
    await new Promise((resolve) => setTimeout(resolve));
    service.setFileShared('src', 'f1', true);

    files = [pdf('f1'), pdf('dropped')];
    await service.attachFiles('src', ['dropped']);

    expect(state.reviewFor('src')?.fileIds).toEqual(['f1', 'dropped']);
  });

  it('initialFileIds: what was ticked, else recent, else the only file for a one-file workflow', () => {
    const only: Parameters<typeof initialFileIds>[2] = [{ uploadId: 'x', filename: 'x.pdf', mimeType: 'application/pdf', sizeBytes: 1 }];
    expect(initialFileIds(['k'], ['r'], only, 'one')).toEqual(['k']);
    expect(initialFileIds([], ['r'], only, 'one')).toEqual(['r']);
    expect(initialFileIds([], [], only, 'one')).toEqual(['x']);
    expect(initialFileIds([], [], only, 'any')).toEqual([]);
    expect(initialFileIds([], [], only, 'none')).toEqual([]);
  });

  it('a prompt step on a model the starter can’t use holds the sheet, named by its model, until it is removed', async () => {
    const document = doc(
      [savedStep('generalist', 'a1'), savedStep('colleague', 'a2'), promptSavedStep('budget', ['request', 'files'], { canRun: false, reason: 'no_access' })],
      {},
      [{ code: 'model_unavailable', step: 'budget', message: "You can't use this step's model. Remove the step, or choose a model you can use" }],
    );
    await service.open('src', draftFor(document));
    http.expectNone(RUNS);
    const review = state.reviewFor('src')!;
    expect(review.phase).toBe('blocked');
    const budget = review.steps.find((s) => s.workflowStep?.name === 'budget')!;
    expect(budget).toMatchObject({ kind: 'prompt', agentName: 'Haiku 5.5', modelId: 'us.anthropic.claude-haiku-5-5' });
    expect(budget.workflowStep?.unavailable).toBe(true);
    expect(budget.workflowStep?.unavailableReason).toContain('You can’t use this step’s model');

    service.removeStep('src', budget.stepId);
    const req = http.expectOne(RUNS);
    expect(req.request.body.workflow.removedSteps).toEqual(['budget']);
    req.flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'colleague', agentId: 'a2' }]));
  });

  it('prompt steps while they are off are a step’s blocker, not the sheet’s error', async () => {
    const document = doc(
      [savedStep('generalist', 'a1'), savedStep('colleague', 'a2'), promptSavedStep('budget', ['request', 'files'])],
      {},
      [{ code: 'prompt_steps_off', step: 'budget', message: "Prompt steps aren't available here yet. Remove the step to start" }],
    );
    await service.open('src', draftFor(document));
    http.expectNone(RUNS);
    const review = state.reviewFor('src')!;
    expect(review.phase).toBe('blocked');
    expect(review.steps.find((s) => s.workflowStep?.name === 'budget')?.workflowStep?.unavailableReason).toBe(
      'Prompt steps aren’t available here yet. Remove the step to start.',
    );
  });

  it('a run with prompt steps: no card in their preview, the files only where they read them, and Start queues them by kind', async () => {
    const document = doc([
      promptSavedStep('lens_a', ['request', 'files']),
      promptSavedStep('lens_b', ['request', 'files']),
      promptSavedStep('summary', ['lens_a', 'lens_b'], { modelId: 'us.anthropic.claude-sonnet-5-5', name: 'Sonnet 5.5' }),
    ]);
    const opened = service.open('src', draftFor(document));
    const response = created([
      { name: 'lens_a', agentId: '' },
      { name: 'lens_b', agentId: '' },
      { name: 'summary', agentId: '' },
    ]);
    response.run.steps = response.run.steps.map((step, i) => ({
      ...step,
      kind: 'prompt',
      agentName: i === 2 ? 'Sonnet 5.5' : 'Haiku 5.5',
      modelId: i === 2 ? 'us.anthropic.claude-sonnet-5-5' : 'us.anthropic.claude-haiku-5-5',
      reads: i === 2 ? ['lens_a', 'lens_b'] : ['request', 'files'],
      handoff: null,
    }));
    // A conversation with something to brief: still no brief, since no prompt step gets the card.
    response.excerpt = 'An excerpt of the conversation';
    response.steps = response.steps.map((step, i) => ({
      ...step,
      kind: 'prompt',
      agentName: i === 2 ? 'Sonnet 5.5' : 'Haiku 5.5',
      modelId: i === 2 ? 'us.anthropic.claude-sonnet-5-5' : 'us.anthropic.claude-haiku-5-5',
      inputPricePerMillionTokens: 1,
    }));
    http.expectOne(RUNS).flush(response);
    await opened;

    const review = state.reviewFor('src')!;
    expect(review.brief).toBeUndefined();
    expect(review.steps.map((s) => [s.kind, s.workflowStep?.readsFiles])).toEqual([
      ['prompt', true],
      ['prompt', true],
      ['prompt', false],
    ]);
    service.setCard('src', 'a card the prompt steps never get');
    service.setStepRequest('src', 's3', 'Merge the two lenses');
    expect(service.previewPrompt(state.reviewFor('src')!, 's3')).toBe('Merge the two lenses');

    const queue = TestBed.inject(WorkflowRunQueueService);
    const enqueue = vi.spyOn(queue, 'enqueue').mockImplementation(() => undefined);
    const started = service.start('src');
    const approve = http.expectOne(`${RUNS}/run1/approve`);
    approve.flush({ ...response.run, status: 'approved', card: { text: '', removed: false } });
    await started;
    const launched = enqueue.mock.calls[0][1];
    expect(launched.map((step) => [step.handoffId, step.kind, step.reads])).toEqual([
      ['h1', 'prompt', []],
      ['h2', 'prompt', []],
      ['h3', 'prompt', ['h1', 'h2']],
    ]);
  });

  it('Mark as reviewed writes a prompt step back with the model its file names', async () => {
    const document = doc([
      savedStep('generalist', 'a1', { changed: true, publishedVersion: 6 }),
      promptSavedStep('budget', ['request', 'files'], { modelId: 'us.anthropic.claude-haiku-5-6', requestedModelId: 'us.anthropic.claude-haiku-5-5' }),
    ]);
    const opened = service.open('src', draftFor(document));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'budget', agentId: '' }]));
    await opened;

    void service.markReviewed('src', 'generalist');
    const put = http.expectOne(WORKFLOW);
    expect(put.request.body.steps[1]).toMatchObject({ name: 'budget', kind: 'prompt', agentId: '', modelId: 'us.anthropic.claude-haiku-5-5' });
    put.flush({ ...document, written: true });
  });
  it('a checklist step lists every blocker it carries once, and Mark as reviewed keeps its sets in order (PR-D.7c)', async () => {
    const audit = (canRun: boolean): WorkflowStepView => ({
      ...promptSavedStep('audit', ['files'], canRun ? {} : { canRun: false, reason: 'no_access' }),
      kind: 'checklist',
      request: 'Treat a gap as a fail.',
      fieldSets: [
        { name: 'compliance', canRun: true, title: 'Compliance', fieldCount: 6 },
        { name: 'budget', canRun, reason: canRun ? undefined : 'missing' },
      ],
      calls: 2,
    });
    const blocked = doc([savedStep('generalist', 'a1'), savedStep('colleague', 'a2'), audit(false)], {}, [
      { code: 'model_unavailable', step: 'audit', message: "You can't use this step's model. Remove the step, or choose a model you can use" },
      { code: 'field_set_unavailable', step: 'audit', message: "This step's field set 'budget' is no longer in the workflow's skill. Remove the step, or add the set back" },
    ]);
    await service.open('src', draftFor(blocked));
    http.expectNone(RUNS);
    const step = state.reviewFor('src')!.steps.find((s) => s.workflowStep?.name === 'audit')!;
    expect(step).toMatchObject({ kind: 'checklist', fieldSets: [{ name: 'compliance' }, { name: 'budget' }] });
    // A checklist step reads the files whatever its reads say: its sets are filled in from them.
    expect(step.workflowStep?.readsFiles).toBe(true);
    expect(step.workflowStep?.unavailableReason).toBe(
      "You can’t use this step’s model. Remove the step to start, or ask the workflow’s owner to choose a model you can use. This step's field set 'budget' is no longer in the workflow's skill. Remove the step, or add the set back.",
    );
    service.cancel('src');

    const ready = doc([savedStep('generalist', 'a1', { changed: true, publishedVersion: 6 }), audit(true)]);
    const opened = service.open('src', draftFor(ready));
    http.expectOne(RUNS).flush(created([{ name: 'generalist', agentId: 'a1' }, { name: 'audit', agentId: '' }]));
    await opened;
    void service.markReviewed('src', 'generalist');
    const put = http.expectOne(WORKFLOW);
    expect(put.request.body.steps[1]).toEqual({
      name: 'audit',
      kind: 'checklist',
      agentId: '',
      agentVersion: null,
      modelId: 'us.anthropic.claude-haiku-5-5',
      reads: ['files'],
      request: 'Treat a gap as a fail.',
      fieldSets: ['compliance', 'budget'],
    });
    put.flush({ ...ready, written: true });
  });
});
