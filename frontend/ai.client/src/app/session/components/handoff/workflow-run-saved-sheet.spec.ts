import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkflowDocument, WorkflowFilesRule } from '../../../services/workflows/workflow.models';
import { FileTooLargeError, FileUploadService, InvalidFileTypeError } from '../../../services/file-upload/file-upload.service';
import { ModelService } from '../../services/model/model.service';
import { WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import { RunReview, RunReviewStep } from '../../services/handoff/workflow-run.models';
import { WorkflowRunService } from '../../services/handoff/workflow-run.service';
import { WorkflowRunSheetComponent, changedLine } from './workflow-run-sheet.component';

/**
 * The run sheet for a saved workflow (workflow-designer.md §8.3, §10, §11, PR-D.2): titled with
 * the workflow, a step the starter can't run blocks Start until removed, and a step whose Agent
 * has moved on says so, with Mark as reviewed for the workflow's owner only.
 */

type DocOptions = { isOwned?: boolean; files?: WorkflowFilesRule; description?: string; requestLocked?: boolean };

function document(options: DocOptions = {}): WorkflowDocument {
  return {
    workflow: {
      skillId: 'skill-1',
      name: 'review',
      title: 'Proposal review',
      ...(options.description !== undefined ? { description: options.description } : {}),
      version: 3,
      files: options.files ?? 'any',
      request: 'Review this proposal',
      ...(options.requestLocked ? { requestLocked: true } : {}),
      steps: [
        {
          name: 'generalist',
          kind: 'agent',
          agentId: 'a1',
          agentVersion: 5,
          reads: ['request', 'files'],
          effectiveRequest: 'Review this proposal',
          agent: { canRun: true, name: 'Generalist', hasIcon: false, publishedVersion: 6, changed: true, runsDraft: false },
        },
        {
          name: 'colleague',
          kind: 'agent',
          agentId: 'a2',
          agentVersion: 2,
          reads: ['request', 'files'],
          effectiveRequest: 'Review this proposal',
          agent: { canRun: true, name: 'Colleague', hasIcon: false, publishedVersion: 2, changed: false, runsDraft: false },
        },
      ],
      result: { mode: 'card', steps: ['generalist', 'colleague'] },
      fingerprint: 'fp',
      isOwned: options.isOwned ?? true,
    },
    sheet: { startable: true, blockers: [] },
  };
}

function step(index: number, name: string, agentName: string, extra: Partial<RunReviewStep['workflowStep']> = {}): RunReviewStep {
  return {
    stepId: `s${index}`,
    handoffId: `h${index}`,
    agentId: `a${index}`,
    agentName,
    ownRequest: null,
    removed: false,
    workflowStep: { name, readsSteps: [], readsFiles: true, unavailable: false, changed: false, runsDraft: false, ...extra },
  };
}

function review(overrides: Partial<RunReview> = {}, docOptions: DocOptions = {}): RunReview {
  const doc = document(docOptions);
  return {
    draft: {
      agents: [
        { agentId: 'a1', agentName: 'Generalist' },
        { agentId: 'a2', agentName: 'Colleague' },
      ],
      request: 'Review this proposal',
      workflow: { ref: { skillId: 'skill-1', name: 'review' }, document: doc },
    },
    workflow: { ref: { skillId: 'skill-1', name: 'review' }, document: doc },
    phase: 'ready',
    request: 'Review this proposal',
    steps: [step(1, 'generalist', 'Generalist', { changed: true, publishedVersion: 6 }), step(2, 'colleague', 'Colleague')],
    card: '',
    cardRemoved: false,
    fileIds: [],
    ...overrides,
  };
}

class ModelServiceStub {
  readonly availableModels = signal([]);
  readonly selectedModel = signal({ modelId: 'm', modelName: 'Haiku 5.5', inputPricePerMillionTokens: 1 });
}

describe('WorkflowRunSheetComponent, for a saved workflow', () => {
  let fixture: ComponentFixture<WorkflowRunSheetComponent>;
  let state: WorkflowRunStateService;
  const runs = {
    setRequest: vi.fn(),
    setStepRequest: vi.fn(),
    removeStep: vi.fn(),
    setCard: vi.fn(),
    setCardRemoved: vi.fn(),
    setFileShared: vi.fn(),
    useExcerpt: vi.fn(),
    previewPrompt: vi.fn().mockReturnValue('PROMPT'),
    cancel: vi.fn(),
    start: vi.fn(),
    markReviewed: vi.fn(),
    refreshFiles: vi.fn(),
    attachFiles: vi.fn(),
  };
  const composerReady = signal<string[]>([]);
  let upload: Record<string, unknown> = {};

  async function render(r: RunReview): Promise<void> {
    await TestBed.configureTestingModule({
      imports: [WorkflowRunSheetComponent],
      providers: [
        { provide: WorkflowRunService, useValue: runs },
        { provide: ModelService, useClass: ModelServiceStub },
        { provide: FileUploadService, useValue: upload },
      ],
    }).compileComponents();
    state = TestBed.inject(WorkflowRunStateService);
    state.setReview('src', r);
    fixture = TestBed.createComponent(WorkflowRunSheetComponent);
    fixture.componentRef.setInput('sessionId', 'src');
    fixture.detectChanges();
  }

  beforeEach(() => {
    Object.values(runs).forEach((fn) => fn.mockClear());
    runs.attachFiles.mockReset();
    composerReady.set([]);
    upload = { readyUploadIds: composerReady };
  });
  afterEach(() => TestBed.resetTestingModule());

  const el = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const buttons = (): HTMLButtonElement[] => [...el().querySelectorAll('button')];
  const start = (): HTMLButtonElement => buttons().find((b) => b.textContent?.includes('Start '))!;

  it('scrolls its body between a fixed header and footer, so Start stays on screen', async () => {
    await render(review({}, { files: 'none' }));
    const body = el().querySelector('[data-testid="run-sheet-body"]')!;
    const footer = el().querySelector('[data-testid="run-sheet-footer"]')!;
    expect(body.className).toContain('overflow-y-auto');
    expect(body.contains(el().querySelector('h2'))).toBe(false);
    expect(footer.contains(start())).toBe(true);
    expect(body.contains(start())).toBe(false);
    expect(body.querySelector('textarea')).not.toBeNull();
  });

  it('sizes itself to its column only where the host asks (fitAbove)', async () => {
    await render(review());
    const section = (): HTMLElement => el().querySelector('section')!;
    expect(section().style.maxHeight).toBe('');

    fixture.componentRef.setInput('fitAbove', true);
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve, 20));
    fixture.detectChanges();
    // jsdom lays nothing out, so the room measures as nothing and the floor applies.
    expect(section().style.maxHeight).toBe('240px');
  });

  it('shows the description first in the body, as plain text, before the file, steps and Start (#2787)', async () => {
    const text = 'Reviews a draft against the solicitation. <b>Not</b> an official review.';
    await render(review({}, { files: 'one', description: text }));
    const shown = el().querySelector('[data-testid="run-description"]')!;
    const body = el().querySelector('[data-testid="run-sheet-body"]')!;

    expect(shown.textContent!.trim()).toBe(text);
    expect(shown.querySelector('b')).toBeNull();
    // A long link wraps instead of scrolling the sheet sideways.
    expect(shown.classList.contains('break-words')).toBe(true);
    expect(body.contains(shown)).toBe(true);
    const before = (other: Element) => !!(shown.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(before(el().querySelector('[data-testid="run-file-drop"]')!)).toBe(true);
    expect(before(el().querySelector('ol, ul')!)).toBe(true);
    expect(before(start())).toBe(true);
  });

  it('shows no description when the workflow has none', async () => {
    for (const description of [undefined, '', '   ']) {
      await render(review({}, { files: 'none', description }));
      expect(el().querySelector('[data-testid="run-description"]')).toBeNull();
      TestBed.resetTestingModule();
    }
  });

  it('is titled with the workflow’s name', async () => {
    await render(review());
    expect(el().querySelector('h2')?.textContent?.trim()).toBe('Proposal review');
    expect(el().querySelector('[role="region"]')?.getAttribute('aria-label')).toBe('Proposal review');
  });

  it('says a step’s Agent has changed, following §10', async () => {
    await render(review());
    expect(el().textContent).toContain(
      'This Agent has changed since it was added. A run uses its published version, now version 6.',
    );
    expect(el().textContent).not.toContain('See what changed');
    expect(changedLine(4, true)).toBe(
      'This Agent has changed since it was added. A run uses its published version, now version 4. You own it, so your run uses its draft.',
    );
  });

  it('offers Mark as reviewed to the workflow’s owner', async () => {
    await render(review());
    const mark = buttons().find((b) => b.getAttribute('aria-label') === 'Mark Generalist as reviewed');
    expect(mark).toBeDefined();
    // Only on the step that changed.
    expect(buttons().filter((b) => b.textContent?.trim() === 'Mark as reviewed')).toHaveLength(1);
    mark!.click();
    expect(runs.markReviewed).toHaveBeenCalledWith('src', 'generalist');
  });

  it('never offers Mark as reviewed to someone the workflow is shared with', async () => {
    await render(review({}, { isOwned: false }));
    expect(el().textContent).toContain('This Agent has changed since it was added.');
    expect(buttons().some((b) => b.textContent?.includes('Mark as reviewed'))).toBe(false);
  });

  it('shows a step the starter can’t run, with why, and Start stays off until it is removed', async () => {
    await render(
      review({
        phase: 'blocked',
        steps: [
          step(1, 'generalist', 'Generalist'),
          { ...step(2, 'colleague', ''), handoffId: '', workflowStep: { name: 'colleague', readsSteps: [], readsFiles: true, unavailable: true, changed: false, runsDraft: false } },
        ],
      }),
    );
    expect(el().textContent).toContain('Unavailable Agent (colleague)');
    expect(el().textContent).toContain("You can't use this step's Agent. Remove the step, or ask its owner to share it.");
    expect(el().textContent).toContain("Remove the steps you can't use to continue.");
    expect(start().disabled).toBe(true);
    // No Edit on a step that can't run; Remove is the way forward.
    expect(buttons().some((b) => b.getAttribute('aria-label') === 'Edit the request for Unavailable Agent (colleague)')).toBe(false);
    buttons().find((b) => b.getAttribute('aria-label') === 'Remove Unavailable Agent (colleague)')!.click();
    expect(runs.removeStep).toHaveBeenCalledWith('src', 's2');
  });

  it('names a prompt step by its step, then its model, and prices it with no card and only the files it reads (PR-D.6c)', async () => {
    const files = [
      { uploadId: 'f1', filename: 'proposal.pdf', mimeType: 'application/pdf', sizeBytes: 1, estimatedTokens: 10_000 },
    ];
    const prompt = (index: number, name: string, readsFiles: boolean): RunReviewStep => ({
      ...step(index, name, index === 3 ? 'Sonnet 5.5' : 'Haiku 5.5', { readsFiles, readsSteps: index === 3 ? ['lens_a'] : [] }),
      kind: 'prompt',
      agentId: '',
      modelId: index === 3 ? 'us.sonnet' : 'us.haiku',
      inputPricePerMillionTokens: 1,
    });
    await render(
      review({
        steps: [prompt(1, 'lens_a', true), prompt(3, 'summary', false)],
        card: 'c'.repeat(40_000),
        files,
        fileIds: ['f1'],
      }),
    );
    const text = el().textContent ?? '';
    const titles = Array.from(el().querySelectorAll('li p.font-medium')).map((p) => p.textContent?.trim());
    expect(titles).toEqual(['Lens a', 'Summary']);
    expect(text).toContain('Prompt · Haiku 5.5 · reads the files');
    expect(text).toContain('Prompt · Sonnet 5.5 · reads 1 result');
    // Two steps on one model are told apart: each button is named for its step.
    const labels = buttons().map((b) => b.getAttribute('aria-label'));
    expect(labels).toContain('Edit the request for Lens a');
    expect(labels).toContain('Remove Lens a and the step that reads it');
    expect(labels).toContain('Remove Summary');
    // The files hint talks about steps, not Agents, on a run with prompt steps.
    expect(text).toContain('Every step that reads the files gets the ones you tick.');
    expect(text).not.toContain('Every Agent can open');
    expect(start().textContent).toContain('Start 2 steps');
    // No step is sent the card, so the sheet neither shows it nor talks about Agents.
    expect(text).toContain('Each prompt step is one model call, in the background. You stay here.');
    expect(text).not.toContain('Context from this conversation');
    // One lens over the file, the summary over nothing priced here: no card for either.
    // 10,000 tokens × 1.4 (the tokenizer factor), written to the cache at 1.25 × $1/M, is $0.0175,
    // plus the two requests.
    expect(text).toContain('About $0.02 for what the steps are sent (estimate). Their answers and any follow-up cost extra.');
  });

  it('leads a checklist step with its name, then "Checklist · {model} · {N} field sets", and prices one call per set (PR-D.7c)', async () => {
    const files = [
      { uploadId: 'f1', filename: 'proposal.pdf', mimeType: 'application/pdf', sizeBytes: 1, estimatedTokens: 10_000 },
    ];
    const audit: RunReviewStep = {
      ...step(1, 'compliance_audit', 'Haiku 5.5'),
      kind: 'checklist',
      agentId: '',
      // A checklist step's text is its own guidance, possibly empty, never the shared request.
      ownRequest: '',
      modelId: 'us.haiku',
      inputPricePerMillionTokens: 1,
      fieldSets: [
        { name: 'compliance', canRun: true, title: 'Compliance', fieldCount: 6 },
        { name: 'budget', canRun: true, title: 'Budget', fieldCount: 10 },
      ],
    };
    await render(review({ steps: [step(2, 'generalist', 'Generalist'), audit], card: 'card', files, fileIds: ['f1'] }));
    const text = el().textContent ?? '';
    const titles = Array.from(el().querySelectorAll('li p.font-medium')).map((p) => p.textContent?.trim());
    expect(titles).toEqual(['Generalist', 'Compliance audit']);
    expect(text).toContain('Checklist · Haiku 5.5 · 2 field sets');
    expect(text).toContain('Each Agent starts a new conversation and each checklist step is one model call per field set, in the background.');
    // Edit and Remove are named per step, and a checklist step's Edit is its guidance.
    const labels = buttons().map((b) => b.getAttribute('aria-label'));
    expect(labels).toContain('Edit the guidance for Compliance audit');
    expect(labels).toContain('Remove Compliance audit');
    // An empty guidance doesn't hold Start back.
    expect(start().disabled).toBe(false);
    expect(start().textContent).toContain('Start 2 steps');
  });

  it('shows each of a checklist step’s blockers once, in the sheet’s words', async () => {
    await render(
      review({
        phase: 'blocked',
        steps: [
          step(1, 'generalist', 'Generalist'),
          {
            ...step(2, 'audit', 'Haiku 5.5', {
              unavailable: true,
              unavailableReason:
                "This step's field set 'budget' is no longer in the workflow's skill. Remove the step, or add the set back. Checklist steps aren’t available here yet. Remove the step to start.",
            }),
            kind: 'checklist',
            agentId: '',
            fieldSets: [{ name: 'budget', canRun: false, reason: 'missing' }],
          },
        ],
      }),
    );
    const titles = Array.from(el().querySelectorAll('li p.font-medium')).map((p) => p.textContent?.trim());
    expect(titles).toEqual(['Generalist', 'Audit']);
    expect(el().textContent).toContain('Checklist · Haiku 5.5 · 1 field set');
    expect(el().textContent).toContain("field set 'budget' is no longer in the workflow's skill");
    expect(buttons().some((b) => b.getAttribute('aria-label') === 'Remove Audit')).toBe(true);
  });

  it('says why a prompt step’s model can’t be used, in the sheet’s words', async () => {
    await render(
      review({
        phase: 'blocked',
        steps: [
          step(1, 'generalist', 'Generalist'),
          {
            ...step(2, 'budget', 'Haiku 5.5', { unavailable: true, unavailableReason: 'You can’t use this step’s model. Remove the step to start.' }),
            kind: 'prompt',
            agentId: '',
          },
        ],
      }),
    );
    // A blocked prompt step still says which step it is, and on which model.
    const titles = Array.from(el().querySelectorAll('li p.font-medium')).map((p) => p.textContent?.trim());
    expect(titles).toEqual(['Generalist', 'Budget']);
    expect(el().textContent).toContain('Prompt · Haiku 5.5');
    expect(el().textContent).toContain('You can’t use this step’s model. Remove the step to start.');
    expect(buttons().some((b) => b.getAttribute('aria-label') === 'Remove Budget')).toBe(true);
  });

  it('a workflow that takes one file keeps Start off until exactly one is ticked', async () => {
    const files = [
      { uploadId: 'f1', filename: 'proposal.pdf', mimeType: 'application/pdf', sizeBytes: 10, estimatedTokens: 100, pages: 2 },
    ];
    await render(review({ files, fileIds: [] }, { files: 'one' }));
    expect(el().textContent).toContain('This workflow takes exactly one file.');
    expect(start().disabled).toBe(true);
    // No figure without the file: it is most of what the steps are sent, and a figure for the
    // requests alone read a tenth of the bill on dev (2026-12-01).
    expect(el().textContent).toContain('The cost estimate appears once the file is attached');
    expect(el().textContent).not.toContain('for what the steps are sent');
    state.updateReview('src', { fileIds: ['f1'] });
    fixture.detectChanges();
    expect(start().disabled).toBe(false);
    expect(el().textContent).not.toContain('The cost estimate appears once the file is attached');
    expect(el().textContent).toContain('for what the steps are sent (estimate)');
  });

  describe('leading with the file (#2786)', () => {
    const drop = (): HTMLElement | null => el().querySelector('[data-testid="run-file-drop"]');
    const body = (): HTMLElement => el().querySelector('[data-testid="run-sheet-body"]')!;
    const reason = (): HTMLElement | null => el().querySelector('[data-testid="run-start-reason"]');
    const toggle = (): HTMLButtonElement | null => el().querySelector('[data-testid="run-request-toggle"]');
    const attach = (): HTMLButtonElement => buttons().find((b) => b.textContent?.includes('Attach a file') || b.textContent?.includes('Attach files') || b.textContent?.includes('Choose'))!;
    const pdf = { uploadId: 'f1', filename: 'proposal.pdf', mimeType: 'application/pdf', sizeBytes: 10, estimatedTokens: 100, pages: 2 };

    function noDefault(r: RunReview): RunReview {
      const doc = { ...r.workflow!.document, workflow: { ...r.workflow!.document.workflow, request: undefined } };
      return { ...r, request: '', workflow: { ...r.workflow!, document: doc }, draft: { ...r.draft, request: '' } };
    }

    function dropEvent(files: File[]): Event {
      const event = new Event('drop', { bubbles: true, cancelable: true });
      Object.defineProperty(event, 'dataTransfer', { value: { files, types: ['Files'] } });
      return event;
    }

    it('puts the drop zone first, above the request, for a workflow that takes one file', async () => {
      await render(review({ files: [] }, { files: 'one' }));
      const zone = drop()!;
      expect(zone).not.toBeNull();
      // Document order: the zone comes before the request's disclosure and the steps.
      expect(zone.compareDocumentPosition(toggle()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(zone.compareDocumentPosition(body().querySelector('ul[role="list"]')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(attach().textContent).toContain('Attach a file');
      // A 44 px target: a near miss on a phone must not land on the sheet behind it.
      expect(attach().className).toContain('min-h-11');
    });

    it('uses the author’s default request as the zone’s heading, else plain words', async () => {
      await render(review({ files: [] }, { files: 'one' }));
      expect(el().querySelector('[data-testid="run-file-heading"]')?.textContent?.trim()).toBe('Review this proposal');
      TestBed.resetTestingModule();

      await render(noDefault(review({ files: [] }, { files: 'one' })));
      expect(el().querySelector('[data-testid="run-file-heading"]')?.textContent?.trim()).toBe('Drop the file this workflow needs here');
    });

    it('also leads with the files for a workflow that takes any, without holding Start', async () => {
      await render(review({ files: [] }, { files: 'any' }));
      expect(drop()).not.toBeNull();
      expect(attach().textContent).toContain('Attach files');
      expect(el().textContent).toContain('Optional, up to');
      expect(start().disabled).toBe(false);
      expect(reason()).toBeNull();
    });

    it('has no drop zone for a workflow that takes no files, and keeps the request open on top', async () => {
      await render(review({ files: [] }, { files: 'none' }));
      expect(drop()).toBeNull();
      expect(toggle()).toBeNull();
      expect(body().querySelector('textarea')).not.toBeNull();
    });

    it('folds a default request away, pre-filled, and opens it on demand', async () => {
      await render(review({ files: [] }, { files: 'one' }));
      expect(body().querySelector('textarea')).toBeNull();
      expect(toggle()!.getAttribute('aria-expanded')).toBe('false');
      expect(toggle()!.textContent).toContain('the workflow’s default');

      toggle()!.click();
      fixture.detectChanges();
      expect(toggle()!.getAttribute('aria-expanded')).toBe('true');
      const textarea = body().querySelector('textarea')!;
      expect(toggle()!.getAttribute('aria-controls')).toBe(textarea.id);
      await fixture.whenStable();
      expect(textarea.value).toBe('Review this proposal');
    });

    it('a folded request the starter changed says what it now asks', async () => {
      await render(review({ files: [], request: 'Only the budget, please' }, { files: 'one' }));
      expect(toggle()!.textContent).toContain('Only the budget, please');
    });

    it('with no default request, the request stays open', async () => {
      await render(noDefault(review({ files: [] }, { files: 'one' })));
      expect(toggle()).toBeNull();
      expect(body().querySelector('textarea')).not.toBeNull();
    });

    it('keeps Start off with the reason shown until the file is attached, then enables it', async () => {
      await render(review({ files: [] }, { files: 'one' }));
      expect(start().disabled).toBe(true);
      expect(reason()?.textContent?.trim()).toBe('Attach the file to start.');
      expect(start().getAttribute('aria-describedby')).toBe(reason()!.id);

      state.updateReview('src', { files: [pdf], fileIds: ['f1'] });
      fixture.detectChanges();
      expect(start().disabled).toBe(false);
      expect(reason()).toBeNull();
      expect(start().getAttribute('aria-describedby')).toBeNull();
      // The zone shrinks to a line once the file is there, and offers a different one.
      expect(el().querySelector('[data-testid="run-file-heading"]')).toBeNull();
      expect(drop()!.textContent).toContain('Drop a different file here');
      expect(el().textContent).toContain('proposal.pdf');
    });

    it('uploads a dropped file into this conversation, takes it off the composer, and ticks it', async () => {
      const uploadFile = vi.fn().mockResolvedValue({ uploadId: 'up-1', status: 'ready', filename: 'a.pdf', sizeBytes: 3 });
      const clearPendingUpload = vi.fn();
      Object.assign(upload, { uploadFile, clearPendingUpload });
      runs.attachFiles.mockImplementation(async () => {
        state.updateReview('src', { files: [{ ...pdf, uploadId: 'up-1', filename: 'a.pdf' }], fileIds: ['up-1'] });
      });
      await render(review({ files: [] }, { files: 'one' }));

      const first = new File(['abc'], 'a.pdf', { type: 'application/pdf' });
      const second = new File(['def'], 'b.pdf', { type: 'application/pdf' });
      drop()!.dispatchEvent(dropEvent([first, second]));
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();

      // One file for a one-file workflow: the first, and the sheet says so.
      expect(uploadFile).toHaveBeenCalledTimes(1);
      expect(uploadFile).toHaveBeenCalledWith('src', first);
      expect(clearPendingUpload).toHaveBeenCalledWith('up-1');
      expect(runs.attachFiles).toHaveBeenCalledWith('src', ['up-1']);
      expect(el().textContent).toContain('only a.pdf was attached');
      expect(start().disabled).toBe(false);
    });

    it('announces the upload in one live region that is always there, and puts focus back on the zone’s button', async () => {
      let finish!: (value: unknown) => void;
      Object.assign(upload, {
        uploadFile: vi.fn().mockReturnValue(new Promise((resolve) => (finish = resolve))),
        clearPendingUpload: vi.fn(),
      });
      runs.attachFiles.mockImplementation(async () => {
        state.updateReview('src', { files: [{ ...pdf, uploadId: 'up-1', filename: 'a.pdf' }], fileIds: ['up-1'] });
      });
      await render(review({ files: [] }, { files: 'one' }));
      const live = el().querySelector('[data-testid="run-file-announce"]')!;
      expect(live.getAttribute('aria-live')).toBe('polite');
      expect(live.textContent?.trim()).toBe('');

      attach().focus();
      drop()!.dispatchEvent(dropEvent([new File(['abc'], 'a.pdf', { type: 'application/pdf' })]));
      fixture.detectChanges();
      expect(el().querySelector('[data-testid="run-file-announce"]')).toBe(live);
      expect(live.textContent?.trim()).toBe('Uploading a.pdf…');
      expect(attach().disabled).toBe(true);

      finish({ uploadId: 'up-1', status: 'ready', filename: 'a.pdf', sizeBytes: 3 });
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();
      await fixture.whenStable();

      expect(el().querySelector('[data-testid="run-file-announce"]')).toBe(live);
      expect(live.textContent?.trim()).toBe('a.pdf attached.');
      // The zone shrank, so this is a new button: focus is on it rather than lost to the page.
      expect(attach().textContent).toContain('Choose another');
      expect(globalThis.document.activeElement).toBe(attach());
    });

    it('a failure after presign takes the failed card off the composer too, and says why in plain words', async () => {
      const file = new File(['x'], 'proposal.doc', { type: 'application/msword' });
      const clearPendingUpload = vi.fn();
      Object.assign(upload, {
        // The service has made its card by the time the upload fails (an S3 PUT, a complete 400).
        pendingUploadsList: () => [{ file, uploadId: 'up-9', status: 'error', progress: 0 }],
        uploadFile: vi.fn().mockRejectedValue(new InvalidFileTypeError('application/msword')),
        clearPendingUpload,
      });
      await render(review({ files: [] }, { files: 'one' }));

      const picker = el().querySelector<HTMLInputElement>('[data-testid="run-file-input"]')!;
      Object.defineProperty(picker, 'files', { value: [file], configurable: true });
      picker.dispatchEvent(new Event('change'));
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();

      expect(clearPendingUpload).toHaveBeenCalledWith('up-9');
      const error = el().querySelector('[data-testid="run-file-error"]')!.textContent!;
      expect(error).toContain('proposal.doc is not a supported file type. Allowed: ');
      expect(error).not.toContain('application/msword');
      expect(el().querySelector('[data-testid="run-file-announce"]')!.textContent).toContain('proposal.doc is not a supported file type');
      expect(runs.attachFiles).not.toHaveBeenCalled();
      expect(start().disabled).toBe(true);
    });

    it('words a file that is too large as the composer does', async () => {
      const file = new File(['x'], 'big.pdf', { type: 'application/pdf' });
      Object.assign(upload, {
        pendingUploadsList: () => [],
        uploadFile: vi.fn().mockRejectedValue(new FileTooLargeError(90 * 1024 * 1024, 50 * 1024 * 1024)),
        clearPendingUpload: vi.fn(),
      });
      await render(review({ files: [] }, { files: 'one' }));
      drop()!.dispatchEvent(dropEvent([file]));
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();

      expect(el().querySelector('[data-testid="run-file-error"]')!.textContent).toContain(
        'big.pdf is 1 B. The maximum for this file type is 50 MB.',
      );
    });

    it('a file dropped anywhere on the sheet is taken, and never left for the browser to open', async () => {
      const uploadFile = vi.fn().mockResolvedValue({ uploadId: 'up-1', status: 'ready', filename: 'a.pdf', sizeBytes: 3 });
      Object.assign(upload, { uploadFile, clearPendingUpload: vi.fn() });
      await render(review({ files: [] }, { files: 'one' }));
      const footer = el().querySelector<HTMLElement>('[data-testid="run-sheet-footer"]')!;

      const over = new Event('dragover', { bubbles: true, cancelable: true });
      Object.defineProperty(over, 'dataTransfer', { value: { types: ['Files'] } });
      footer.dispatchEvent(over);
      expect(over.defaultPrevented).toBe(true);

      const missed = dropEvent([new File(['abc'], 'a.pdf', { type: 'application/pdf' })]);
      footer.dispatchEvent(missed);
      expect(missed.defaultPrevented).toBe(true);
      await new Promise((resolve) => setTimeout(resolve));
      expect(uploadFile).toHaveBeenCalledTimes(1);
      expect(runs.attachFiles).toHaveBeenCalledWith('src', ['up-1']);
    });

    it('a workflow that takes no files keeps a dropped file from the browser but uploads nothing', async () => {
      const uploadFile = vi.fn();
      Object.assign(upload, { uploadFile, clearPendingUpload: vi.fn() });
      await render(review({ files: [] }, { files: 'none' }));
      const missed = dropEvent([new File(['abc'], 'a.pdf', { type: 'application/pdf' })]);
      el().querySelector<HTMLElement>('[data-testid="run-sheet-body"]')!.dispatchEvent(missed);
      expect(missed.defaultPrevented).toBe(true);
      expect(uploadFile).not.toHaveBeenCalled();
    });

    it('unticking the attached file turns Start off again and brings the reason back', async () => {
      await render(review({ files: [pdf], fileIds: ['f1'] }, { files: 'one' }));
      expect(start().disabled).toBe(false);
      expect(reason()).toBeNull();

      state.updateReview('src', { fileIds: [] });
      fixture.detectChanges();
      expect(start().disabled).toBe(true);
      expect(reason()?.textContent?.trim()).toBe('Attach the file to start.');
    });

    it('with the file in and the request empty, Start says to write one', async () => {
      await render(noDefault(review({ files: [pdf], fileIds: ['f1'] }, { files: 'one' })));
      expect(start().disabled).toBe(true);
      expect(reason()?.textContent?.trim()).toBe('Write a request to start.');

      state.updateReview('src', { request: 'Review it' });
      fixture.detectChanges();
      expect(start().disabled).toBe(false);
      expect(reason()).toBeNull();
    });

    it('an emptied default request opens again, so nothing hidden holds Start', async () => {
      await render(review({ files: [pdf], fileIds: ['f1'] }, { files: 'one' }));
      expect(body().querySelector('textarea')).toBeNull();
      state.updateReview('src', { request: '   ' });
      fixture.detectChanges();
      expect(body().querySelector('textarea')).not.toBeNull();
      expect(reason()?.textContent?.trim()).toBe('Write a request to start.');
    });

    it('Attach opens the device’s file picker, which takes one file for a one-file workflow', async () => {
      await render(review({ files: [] }, { files: 'one' }));
      const picker = el().querySelector<HTMLInputElement>('[data-testid="run-file-input"]')!;
      const click = vi.spyOn(picker, 'click').mockImplementation(() => undefined);
      attach().click();
      expect(click).toHaveBeenCalled();
      expect(picker.multiple).toBe(false);
      expect(picker.accept).toContain('.pdf');
    });
  });

  it('a file attached while the sheet is open is listed as soon as its upload finishes, once', async () => {
    const files = [{ uploadId: 'f1', filename: 'old.pdf', mimeType: 'application/pdf', sizeBytes: 10 }];
    await render(review({ files }, { files: 'one' }));
    expect(runs.refreshFiles).not.toHaveBeenCalled();

    composerReady.set(['f1']);
    fixture.detectChanges();
    expect(runs.refreshFiles).not.toHaveBeenCalled();

    composerReady.set(['f1', 'f2']);
    fixture.detectChanges();
    expect(runs.refreshFiles).toHaveBeenCalledTimes(1);
    expect(runs.refreshFiles).toHaveBeenCalledWith('src');

    // A listing that changes the review doesn't list again: only a new upload does.
    state.updateReview('src', { files: [...files, { uploadId: 'f2', filename: 'new.pdf', mimeType: 'application/pdf', sizeBytes: 10 }] });
    fixture.detectChanges();
    expect(runs.refreshFiles).toHaveBeenCalledTimes(1);
  });

  it('a workflow that takes no files never lists them again on an upload', async () => {
    await render(review({ files: [] }, { files: 'none' }));
    composerReady.set(['f9']);
    fixture.detectChanges();
    expect(runs.refreshFiles).not.toHaveBeenCalled();
  });

  it('a workflow that takes no files lists none', async () => {
    const files = [{ uploadId: 'f1', filename: 'notes.txt', mimeType: 'text/plain', sizeBytes: 10 }];
    await render(review({ files }, { files: 'none' }));
    expect(el().textContent).not.toContain('notes.txt');
    expect(start().disabled).toBe(false);
  });

  describe('a locked request (#2822)', () => {
    const locked = (): HTMLElement | null => el().querySelector('[data-testid="run-request-locked"]');
    const editButtons = (): HTMLButtonElement[] => buttons().filter((b) => b.getAttribute('aria-label')?.startsWith('Edit the request for'));

    it('shows no request box and no step Edit, only the line, the drop zone and Start', async () => {
      await render(review({ files: [] }, { files: 'one', requestLocked: true }));
      expect(locked()?.textContent?.trim()).toBe('This workflow runs with its built-in instructions. You can chat once it starts.');
      expect(el().querySelector('[data-testid="run-request-toggle"]')).toBeNull();
      expect(el().querySelector('[data-testid="run-sheet-body"] textarea')).toBeNull();
      expect(editButtons()).toEqual([]);
      expect(el().querySelector('[data-testid="run-file-drop"]')).not.toBeNull();
      expect(start()).toBeDefined();
    });

    it('a workflow that takes no files shows the line where the request would be', async () => {
      await render(review({}, { files: 'none', requestLocked: true }));
      expect(locked()).not.toBeNull();
      expect(el().querySelector('[data-testid="run-sheet-body"] textarea')).toBeNull();
      expect(start().disabled).toBe(false);
    });

    it('with no default request, the lock has no effect: the request box and Edit stay', async () => {
      const r = review({ request: '' }, { files: 'none', requestLocked: true });
      const doc = { ...r.workflow!.document, workflow: { ...r.workflow!.document.workflow, request: undefined } };
      await render({ ...r, workflow: { ...r.workflow!, document: doc } });
      expect(locked()).toBeNull();
      expect(el().querySelector('[data-testid="run-sheet-body"] textarea')).not.toBeNull();
      expect(editButtons().length).toBe(2);
    });

    it('an unlocked workflow keeps both', async () => {
      await render(review({}, { files: 'none' }));
      expect(locked()).toBeNull();
      expect(editButtons().length).toBe(2);
    });

    const openCard = (): void => {
      buttons().find((b) => b.textContent?.includes('Context from this conversation'))!.click();
      fixture.detectChanges();
    };
    const cardEdit = (): HTMLButtonElement | null => el().querySelector('[data-testid="run-card-edit"]');

    it('sends the context card as written: no Edit, but it can still be removed', async () => {
      await render(review({ card: '<conversation_excerpt>ctx</conversation_excerpt>' }, { files: 'none', requestLocked: true }));
      openCard();
      expect(el().querySelector('[aria-label="Context card"]')?.textContent).toContain('ctx');
      expect(cardEdit()).toBeNull();
      expect(buttons().some((b) => b.textContent?.trim() === 'Remove')).toBe(true);
    });

    it('an unlocked workflow’s card keeps its Edit', async () => {
      await render(review({ card: '<conversation_excerpt>ctx</conversation_excerpt>' }, { files: 'none' }));
      openCard();
      expect(cardEdit()?.textContent?.trim()).toBe('Edit');
    });
  });

  describe('removing a step that others read (PR-D.5a)', () => {
    const staged = (): RunReview =>
      review({
        steps: [
          step(1, 'generalist', 'Generalist'),
          step(2, 'colleague', 'Colleague'),
          step(3, 'summary', 'Summary', { readsSteps: ['generalist'] }),
          step(4, 'editor', 'Editor', { readsSteps: ['summary'] }),
        ],
      });
    const remove = (label: string): HTMLButtonElement => buttons().find((b) => b.getAttribute('aria-label') === label)!;

    it('names the steps that go with it, on Remove and after', async () => {
      await render(staged());

      expect(remove('Remove Colleague')).toBeDefined();
      expect(remove('Remove Summary and the step that reads it')).toBeDefined();
      remove('Remove Generalist and the 2 steps that read it').click();
      fixture.detectChanges();

      expect(runs.removeStep).toHaveBeenCalledWith('src', 's1');
      expect(el().textContent).toContain('Removed Generalist, and Summary and Editor, which read it.');
    });

    it('a step every other step reads can’t be removed, and says so', async () => {
      await render(review({ steps: [step(1, 'generalist', 'Generalist'), step(2, 'summary', 'Summary', { readsSteps: ['generalist'] })] }));

      remove('Remove Generalist and the step that reads it').click();
      fixture.detectChanges();

      expect(runs.removeStep).not.toHaveBeenCalled();
      expect(el().textContent).toContain('Generalist can’t be removed: every other step reads it.');
    });
  });

  describe('the small graph and the merge (PR-D.5b)', () => {
    function merging(): RunReview {
      const r = review();
      const doc = {
        ...r.workflow!.document,
        workflow: { ...r.workflow!.document.workflow, result: { mode: 'merge', steps: ['generalist', 'colleague'], instruction: 'Write one review.' } },
        sheet: { startable: true, blockers: [], mergeInstruction: 'Write one review.' },
      };
      return { ...r, workflow: { ...r.workflow!, document: doc } };
    }

    it('says before Start that the merge starts by itself, and when it waits', async () => {
      await render(merging());
      const notice = el().querySelector('[data-testid="run-merge-notice"]');
      expect(notice?.textContent?.replace(/\s+/g, ' ')).toContain('Then this conversation merges the results: Write one review.');
      expect(notice?.textContent?.replace(/\s+/g, ' ')).toContain(
        'The merge starts by itself when every Agent finishes, if this conversation is open and nothing is typed in its composer. Otherwise the results wait on your composer.',
      );
    });

    it('a card result says nothing about a merge', async () => {
      await render(review());
      expect(el().querySelector('[data-testid="run-merge-notice"]')).toBeNull();
    });

    it('Show as a graph draws the steps it would start, as a disclosure', async () => {
      await render(merging());
      const toggle = buttons().find((b) => b.textContent?.includes('Show as a graph'))!;
      expect(toggle.getAttribute('aria-expanded')).toBe('false');
      toggle.click();
      fixture.detectChanges();

      const graph = el().querySelector('app-workflow-graph')!;
      expect(graph).not.toBeNull();
      expect(toggle.getAttribute('aria-controls')).toBe(graph.id);
      expect(graph.querySelector('[data-node-id="s1"]')?.textContent).toContain('Starts first');
      expect(graph.querySelector('[data-node-id="result"]')?.textContent).toContain('Merged in this conversation');
      expect(graph.querySelector('[role="region"]')?.getAttribute('aria-label')).toBe('Graph of the steps to start');
    });
  });
});
