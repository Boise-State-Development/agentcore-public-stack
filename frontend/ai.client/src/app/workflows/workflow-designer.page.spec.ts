import { LiveAnnouncer } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { Location } from '@angular/common';
import { Component, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AgentMentionService, MentionableAgent } from '../agents/services/agent-mention.service';
import { RunProgress, RunStepLine } from '../session/services/handoff/workflow-run-progress';
import { WorkflowRunView } from '../session/services/handoff/workflow-run.models';
import { ModelService } from '../session/services/model/model.service';
import { FEATURES } from '../services/features';
import { environment } from '../../environments/environment';
import { ShareWorkflowDialogData } from './components/share-workflow-dialog.component';
import { fitScale } from './components/workflow-graph.component';
import { WorkflowTestRunPanelComponent } from './components/workflow-test-run-panel.component';
import { WorkflowDesignerPage, elapsedLabel } from './workflow-designer.page';
import { NAME_FIRST, WorkflowDesignerStore } from './workflow-designer.store';
import { TestRunRecord, WorkflowTestRunService } from './workflow-test-run.service';
import { WorkflowDocument, WorkflowView, WorkflowWrite } from './workflow.models';
import { WorkflowStartService } from '../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../services/workflows/workflows-api.service';
import { MySkillService } from '../customize/skills/services/my-skill.service';

const AGENTS: MentionableAgent[] = [
  { agentId: 'AST-gen', name: 'Generalist', emoji: '🧭', group: 'own' },
  { agentId: 'AST-fis', name: 'Fiscal reader', emoji: '💵', group: 'pinned' },
  { agentId: 'AST-col', name: 'Colleague', emoji: '🤝', group: 'own' },
];

const AGENT_VIEW = { canRun: true, hasIcon: false, changed: false, runsDraft: false };

function view(overrides: Partial<WorkflowView> = {}): WorkflowView {
  return {
    skillId: 'SKL-1',
    name: 'proposal-review',
    title: 'Proposal review',
    version: 3,
    files: 'one',
    request: 'Review this proposal',
    steps: [
      { name: 'generalist', kind: 'agent', agentId: 'AST-gen', agentVersion: 2, reads: ['request', 'files'], effectiveRequest: 'Review this proposal', agent: { ...AGENT_VIEW, name: 'Generalist', modelId: 'us.model-a', inputPricePerMillionTokens: 3, publishedVersion: 2 } },
      { name: 'fiscal', kind: 'agent', agentId: 'AST-fis', agentVersion: 4, reads: ['request', 'files'], effectiveRequest: 'Review this proposal', agent: { ...AGENT_VIEW, name: 'Fiscal reader', publishedVersion: 4 } },
      { name: 'colleague', kind: 'agent', agentId: 'AST-col', agentVersion: 1, reads: ['request', 'files'], effectiveRequest: 'Review this proposal', agent: { ...AGENT_VIEW, name: 'Colleague', publishedVersion: 1 } },
    ],
    result: { mode: 'card', steps: ['generalist', 'fiscal', 'colleague'] },
    fingerprint: 'f',
    isOwned: true,
    ...overrides,
  };
}

/** The panel stands in for itself: its own spec covers what it renders. */
@Component({ selector: 'app-workflow-test-run-panel', template: '<p data-testid="test-run-panel">{{ ref().name }}</p>' })
class StubTestRunPanel {
  readonly ref = input.required<{ skillId: string; name: string }>();
}

const APPROVED_AT = '2026-11-20T10:00:00Z';

function runLine(stepName: string, agentId: string, state: RunStepLine['state'], updatedAt = APPROVED_AT): RunStepLine {
  const step = { stepId: `st-${stepName}`, handoffId: `h-${stepName}`, agentId, agentName: stepName, request: 'r', removed: false, stepName };
  const row = state === 'queued' ? null : ({ handoffId: step.handoffId, targetSessionId: `t-${stepName}`, updatedAt } as RunStepLine['row']);
  return { step, row, state };
}

/** A stand-in for the test-run service: a record and a run whose progress the spec sets. */
class FakeTestRuns {
  readonly record = signal<TestRunRecord | undefined>(undefined);
  readonly run = signal<WorkflowRunView | undefined>(undefined);
  readonly lines = signal<RunStepLine[]>([]);
  readonly begin = vi.fn(async () => {
    this.record.set({ sessionId: 'test-conv' });
    return true;
  });
  recordFor() {
    return this.record();
  }
  runFor() {
    return this.run();
  }
  progress(): RunProgress {
    const lines = this.lines();
    const done = lines.filter((l) => l.state === 'done').length;
    return { lines, total: lines.length, done, needsInput: 0, settled: false, active: true };
  }
  phrase(line: RunStepLine): string {
    return line.state === 'done' ? 'Finished' : line.state === 'needs_input' ? 'Waiting for your approval to run budget_check' : 'Working';
  }
}

function doc(overrides: Partial<WorkflowView> = {}, written?: boolean): WorkflowDocument {
  return { workflow: view(overrides), sheet: { startable: true, blockers: [] }, written };
}

describe('WorkflowDesignerPage', () => {
  let fixture: ComponentFixture<WorkflowDesignerPage>;
  let el: HTMLElement;
  let service: {
    read: ReturnType<typeof vi.fn>;
    create: ReturnType<typeof vi.fn>;
    write: ReturnType<typeof vi.fn>;
    validate: ReturnType<typeof vi.fn>;
    remove: ReturnType<typeof vi.fn>;
    messageFor: (err: unknown, fallback: string) => string;
  };
  let announce: ReturnType<typeof vi.fn>;
  let replaceState: ReturnType<typeof vi.fn>;
  let start: ReturnType<typeof vi.fn>;
  let testRuns: FakeTestRuns;

  beforeEach(() => {
    testRuns = new FakeTestRuns();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    service = {
      read: vi.fn().mockResolvedValue({ ok: true, document: doc() }),
      create: vi.fn(),
      write: vi.fn(),
      validate: vi.fn().mockResolvedValue(doc()),
      remove: vi.fn(),
      messageFor: (_err, fallback) => fallback,
    };
    announce = vi.fn();
    replaceState = vi.fn();
    start = vi.fn().mockResolvedValue('new-session');
    TestBed.configureTestingModule({
      imports: [WorkflowDesignerPage],
      providers: [
        provideRouter([]),
        { provide: WorkflowsApiService, useValue: service },
        { provide: AgentMentionService, useValue: { mentionable: signal(AGENTS), load: vi.fn().mockResolvedValue(undefined) } },
        { provide: ModelService, useValue: { modelNameFor: (id: string) => (id === 'us.model-a' ? 'Model A' : null) } },
        { provide: LiveAnnouncer, useValue: { announce } },
        { provide: Location, useValue: { replaceState, path: () => '' } },
        { provide: WorkflowStartService, useValue: { start } },
        { provide: WorkflowTestRunService, useValue: testRuns },
      ],
    });
    TestBed.overrideComponent(WorkflowDesignerPage, {
      remove: { imports: [WorkflowTestRunPanelComponent] },
      add: { imports: [StubTestRunPanel] },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    fixture?.destroy();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  async function open(inputs: { skillId?: string; name?: string; template?: string }): Promise<void> {
    fixture = TestBed.createComponent(WorkflowDesignerPage);
    for (const [key, value] of Object.entries(inputs)) fixture.componentRef.setInput(key, value);
    el = fixture.nativeElement as HTMLElement;
    fixture.detectChanges();
    await settle();
  }

  /** Type into the workflow's title field, as the author does. */
  async function typeTitle(text: string): Promise<void> {
    const title = el.querySelector<HTMLInputElement>('#wf-title')!;
    title.value = text;
    title.dispatchEvent(new Event('input'));
    await settle();
  }

  function button(name: string): HTMLButtonElement {
    const found = [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').trim().startsWith(name),
    );
    if (!found) throw new Error(`no button "${name}"`);
    return found;
  }

  describe('the canvas', () => {
    it('is a list of stages, each a labelled group of step buttons whose names say what the card shows', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      const group = el.querySelector('[role="group"]')!;
      expect(el.querySelector(`#${group.getAttribute('aria-labelledby')}`)!.textContent).toContain('Stage 1');
      const cards = [...group.querySelectorAll('ul[role="list"] button')];
      expect(cards.map((c) => c.getAttribute('aria-label'))).toEqual([
        'Generalist, Agent step, stage 1, reads the request and the files',
        'Fiscal reader, Agent step, stage 1, reads the request and the files',
        'Colleague, Agent step, stage 1, reads the request and the files',
      ]);
      expect(cards[0].textContent).toContain('Agent · Model A');
      expect(el.textContent).toContain('3 of 8 steps');
    });

    it('hides the connectors from assistive technology', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('app-workflow-graph svg')!.getAttribute('aria-hidden')).toBe('true');
    });

    it('turns Add step off at the cap, and says so from the start', async () => {
      const steps = Array.from({ length: 8 }, (_, i) => ({ ...view().steps[0], name: `s${i}`, agentId: `AST-${i}` }));
      service.read.mockResolvedValue({ ok: true, document: doc({ steps }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(button('Add step').disabled).toBe(true);
      expect(el.textContent).toContain('8 of 8 steps');
    });

  });

  describe('sharing (§11.1)', () => {
    function hasButton(name: RegExp): boolean {
      return [...el.querySelectorAll('button')].some((b) => name.test((b.textContent ?? '').trim()));
    }

    it('offers Share, Delete and Save to the owner', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(hasButton(/^Share$/)).toBe(true);
      expect(hasButton(/^Delete$/)).toBe(true);
      expect(hasButton(/^Save workflow$/)).toBe(true);
      expect(el.querySelector('[data-testid="wf-permission-badge"]')).toBeNull();
    });

    it('lets Can edit save and see who has it, but never delete it', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'editor' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      expect(hasButton(/^Share$/)).toBe(true);
      expect(hasButton(/^Delete$/)).toBe(false);
      expect(hasButton(/^Save workflow$/)).toBe(true);
      expect(el.querySelector('[data-testid="wf-permission-badge"]')!.textContent!.trim()).toBe('Can edit');
      expect((el.querySelector('#wf-title') as HTMLInputElement).readOnly).toBe(false);
    });

    it('opens a Can use workflow read-only, and says why it can’t be saved', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      expect(hasButton(/^Share$/)).toBe(false);
      expect(hasButton(/^Save workflow$/)).toBe(false);
      expect(el.querySelector('[data-testid="wf-permission-badge"]')!.textContent!.trim()).toBe('Can use');
      // The title is text, not an input: no edit border on hover, no stop in the tab order.
      expect(el.querySelector('#wf-title')).toBeNull();
      const title = el.querySelector('[data-testid="wf-title-text"]')!;
      expect(title.tagName).toBe('P');
      expect(title.textContent!.trim()).toBe('Proposal review');
      expect(title.hasAttribute('tabindex')).toBe(false);
      expect(el.textContent).toContain('Ask its owner for Can edit');
      // The canvas offers no way to change it either.
      expect(el.querySelector('[aria-label="Add step to stage 1"]')).toBeNull();
    });

    it('gives Can use a view, not the designer: the sheet first, Start, and no save control anywhere (#2785)', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      expect(el.querySelector('h1')!.textContent!.trim()).toBe('Workflow');
      expect(el.querySelector('#wf-tab-preview')!.getAttribute('aria-selected')).toBe('true');
      expect(el.querySelector('#wf-panel-preview')).not.toBeNull();
      expect(el.textContent).toContain('Version 3');
      expect(el.textContent).not.toMatch(/Saved ·|Unsaved changes|Save workflow|Saving/);
      expect(hasButton(/^Delete$/)).toBe(false);
      // The sheet is shown, but its author-only starts are not: the header's Start is the one way in.
      expect(el.querySelector('#wf-sheet-title')).not.toBeNull();
      expect(hasButton(/^Start test run$/)).toBe(false);
      expect(hasButton(/^Try in a chat$/)).toBe(false);

      let opened!: (id: string | null) => void;
      start.mockReturnValue(new Promise<string | null>((resolve) => (opened = resolve)));
      const startButton = () => el.querySelector<HTMLButtonElement>('[data-testid="wf-start"]')!;
      expect(startButton().textContent!.trim()).toBe('Start');
      startButton().click();
      fixture.detectChanges();
      expect(startButton().disabled).toBe(true);
      expect(startButton().textContent!.trim()).toBe('Opening…');
      startButton().click();
      expect(start).toHaveBeenCalledTimes(1);
      expect(start).toHaveBeenCalledWith({ skillId: 'SKL-1', name: 'proposal-review' });
      opened('new-session');
      await settle();
      expect(startButton().disabled).toBe(false);

      // A step opened from the canvas reads, and nothing in it edits.
      button('Generalist').click();
      await settle();
      const panel = el.querySelector('#wf-panel-step')!;
      const fields = [...panel.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>('input, textarea, select')];
      expect(fields.length).toBeGreaterThan(0);
      expect(fields.every((f) => f.disabled || ('readOnly' in f && f.readOnly))).toBe(true);
      expect(hasButton(/^Move up$/)).toBe(false);
      expect(hasButton(/^Move down$/)).toBe(false);
      expect(hasButton(/^Remove step$/)).toBe(false);
    });

    it('keeps the designer for owner and Can edit: no view-only Start in the header', async () => {
      for (const permission of ['owner', 'editor'] as const) {
        service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: permission === 'owner', permission }) });
        await open({ skillId: 'SKL-1', name: 'proposal-review' });
        expect(el.querySelector('h1')!.textContent!.trim()).toBe('Workflow designer');
        expect(el.querySelector('#wf-tab-step')!.getAttribute('aria-selected')).toBe('true');
        expect(el.querySelector('[data-testid="wf-start"]')).toBeNull();
        expect(el.textContent).toContain('Saved · version 3');
        fixture.destroy();
      }
    });

    it('reads an older server’s document by ownership alone', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(hasButton(/^Save workflow$/)).toBe(false);
    });

    it('offers no Share before the workflow is saved', async () => {
      await open({});
      expect(hasButton(/^Share$/)).toBe(false);
    });
  });

  describe('stages', () => {
    /** Colleague reads Generalist and Fiscal reader, so it is stage 2; the Result reads Colleague only. */
    function staged(): WorkflowDocument {
      const [gen, fis, col] = view().steps;
      return doc({
        steps: [gen, fis, { ...col, reads: ['request', 'files', 'generalist', 'fiscal'] }],
        result: { mode: 'merge', reads: ['colleague'], steps: ['colleague'], instruction: 'Write one report.' },
      });
    }

    function checkbox(label: string): HTMLInputElement {
      const found = [...el.querySelectorAll<HTMLLabelElement>('#wf-panel-step label')].find((l) => l.textContent!.includes(label));
      if (!found) throw new Error(`no checkbox "${label}"`);
      return found.querySelector('input')!;
    }

    it('draws a column per stage from the reads, with connectors that follow them', async () => {
      service.read.mockResolvedValue({ ok: true, document: staged() });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      const groups = [...el.querySelectorAll('[role="group"]')];
      const headings = groups.map((g) => el.querySelector(`#${g.getAttribute('aria-labelledby')}`)!.textContent!.trim());
      expect(headings).toEqual(['Stage 1', 'Stage 2', 'Stage 3']);
      expect([...groups[1].querySelectorAll('ul button')].map((c) => c.getAttribute('aria-label'))).toEqual([
        'Colleague, Agent step, stage 2, reads the request, the files and 2 results',
      ]);
      const edges = fixture.componentInstance['graphEdges']().map(([from, to]) => `${from}>${to}`);
      const keys = fixture.componentInstance['graphStages']().flat().map((c) => c.key);
      const [gen, fis, col] = keys;
      expect(edges).toEqual([`start>${gen}`, `start>${fis}`, `${gen}>${col}`, `${fis}>${col}`, `${col}>result`]);
    });

    it('counts the results the Result reads, not every step, and names a merge', async () => {
      service.read.mockResolvedValue({ ok: true, document: staged() });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const result = el.querySelector('[data-node-id="result"]')!;
      expect(result.textContent).toContain('A merge');
      expect(result.textContent).toContain('Starts by itself · 1 result');
    });

    it('starts a new stage from the last column, reading every step of the stage before', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Add step to stage 2, a new stage').click();
      await settle();

      expect(announce).toHaveBeenCalledWith('Step added to stage 2. 4 of 8 steps', 'polite');
      expect(checkbox('Generalist’s result').checked).toBe(true);
      expect(checkbox('Fiscal reader’s result').checked).toBe(true);
      expect(checkbox('Colleague’s result').checked).toBe(true);
      expect(el.querySelector('#wf-panel-step')!.textContent).toContain('Agent step · stage 2');
    });

    it('reads another step, says the new stage, and keeps focus on the checkbox', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Colleague').click();
      await settle();

      const box = checkbox('Generalist’s result');
      expect(box.disabled).toBe(false);
      box.focus();
      box.click();
      await settle();

      expect(announce).toHaveBeenCalledWith('Colleague moved to stage 2', 'polite');
      expect(document.activeElement).toBe(checkbox('Generalist’s result'));
      expect(el.querySelector('#wf-panel-step')!.textContent).toContain('Agent step · stage 2');
      expect(el.querySelector('#wf-reads-rules')!.textContent).toContain('can’t read itself, or a step that reads it');
      expect(el.querySelector('#wf-reads-rules')!.textContent).toContain('3 of 8 steps');
    });

    it('never offers a read that would make a cycle, and says why', async () => {
      service.read.mockResolvedValue({ ok: true, document: staged() });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Generalist').click();
      await settle();

      const box = checkbox('Colleague’s result');
      expect(box.disabled).toBe(true);
      const why = el.querySelector(`#${box.getAttribute('aria-describedby')}`)!;
      expect(why.textContent).toContain('Reads this step');
      // The step itself is never listed.
      expect([...el.querySelectorAll('#wf-panel-step label')].some((l) => l.textContent!.includes('Generalist’s result'))).toBe(false);
    });

    it('edits the Result: merge and its instruction, and which results it includes, and saves them', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Result').click();
      await settle();

      const merge = el.querySelector<HTMLInputElement>('input[name="wf-result"][value="merge"]')!;
      expect(merge.disabled).toBe(false);
      merge.click();
      await settle();
      expect(document.activeElement?.id).toBe('wf-result-instruction');
      const instruction = el.querySelector<HTMLTextAreaElement>('#wf-result-instruction')!;
      instruction.value = 'Write one report.';
      instruction.dispatchEvent(new Event('input'));
      checkbox('Generalist’s result').click();
      checkbox('Fiscal reader’s result').click();
      await settle();

      // One left, and it can't be left out.
      expect(checkbox('Colleague’s result').disabled).toBe(true);
      expect(el.querySelector('[data-node-id="result"]')!.textContent).toContain('Starts by itself · 1 result');

      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4 }, true) });
      button('Save workflow').click();
      await settle();
      expect((service.write.mock.calls[0][1] as WorkflowWrite).result).toEqual({
        mode: 'merge',
        reads: ['colleague'],
        instruction: 'Write one report.',
      });
    });

    it('picks the Agent the workflow runs in, saves it, and names a saved one this user hasn’t pinned', async () => {
      service.read.mockResolvedValue({
        ok: true,
        document: doc({ agentId: 'AST-other', agent: { ...AGENT_VIEW, name: 'Someone’s reviewer' } }),
      });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Result').click();
      await settle();

      const runsIn = el.querySelector<HTMLSelectElement>('#wf-runs-in')!;
      expect(runsIn.value).toBe('AST-other');
      expect([...runsIn.options].map((o) => o.textContent!.trim())).toEqual([
        'Whatever conversation starts it',
        'Someone’s reviewer',
        '🧭 Generalist',
        '💵 Fiscal reader',
        '🤝 Colleague',
      ]);

      runsIn.value = 'AST-col';
      runsIn.dispatchEvent(new Event('change'));
      await settle();
      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4, agentId: 'AST-col' }, true) });
      button('Save workflow').click();
      await settle();
      expect((service.write.mock.calls[0][1] as WorkflowWrite).agentId).toBe('AST-col');
    });

    it('edits the description on Starts with, as one line, saves it, and hands it to Share (#2787)', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ description: 'Reviews a draft.' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      const field = el.querySelector<HTMLTextAreaElement>('#wf-description')!;
      expect(field.value).toBe('Reviews a draft.');
      expect(field.getAttribute('maxlength')).toBe('600');
      // The help and the live count both describe it, so the limit is heard as well as seen.
      expect(field.getAttribute('aria-describedby')).toBe('wf-description-help wf-description-count');
      expect(el.querySelector('#wf-description-count')!.textContent).toContain('characters');
      expect(el.querySelector('label[for="wf-description"]')!.textContent!.trim()).toBe('Description');
      expect(el.querySelector('[data-testid="wf-description-count"]')!.textContent!.replace(/\s+/g, ' ').trim()).toBe('16 / 600 characters');
      // Enter adds no line: the file holds one.
      const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
      field.dispatchEvent(enter);
      expect(enter.defaultPrevented).toBe(true);

      // A pasted line break is saved as a space.
      field.value = 'Reviews a draft.\nNot an official review.  ';
      field.dispatchEvent(new Event('input'));
      await settle();
      expect(el.textContent).toContain('Unsaved changes');
      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4, description: 'Reviews a draft. Not an official review.' }, true) });
      button('Save workflow').click();
      await settle();
      expect((service.write.mock.calls[0][1] as WorkflowWrite).description).toBe('Reviews a draft. Not an official review.');

      const opened = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({ closed: of(undefined) } as never);
      button('Share').click();
      await settle();
      expect((opened.mock.calls[0][1]!.data as ShareWorkflowDialogData).description).toBe('Reviews a draft. Not an official review.');
    });

    it('saves no description when the field is empty, and shows it read-only to Can use', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector<HTMLTextAreaElement>('#wf-description')!.value).toBe('');
      el.querySelector<HTMLTextAreaElement>('#wf-request')!.value = 'Changed';
      el.querySelector<HTMLTextAreaElement>('#wf-request')!.dispatchEvent(new Event('input'));
      await settle();
      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4 }, true) });
      button('Save workflow').click();
      await settle();
      expect((service.write.mock.calls[0][1] as WorkflowWrite).description).toBeNull();
      fixture.destroy();

      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer', description: 'Reviews a draft.' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('[data-testid="wf-preview-description"]')!.textContent!.trim()).toBe('Reviews a draft.');
      expect(el.querySelector('[data-testid="wf-preview-description"]')!.classList.contains('break-words')).toBe(true);
      button('Starts with').click();
      await settle();
      expect(el.querySelector<HTMLTextAreaElement>('#wf-description')!.readOnly).toBe(true);
      expect(el.querySelector('[data-testid="wf-description-count"]')).toBeNull();
      // Nothing written for the author: no hint to write one, no limit, no help line.
      expect(el.querySelector('#wf-description-help')).toBeNull();
      expect(el.querySelector('#wf-description')!.hasAttribute('aria-describedby')).toBe(false);
      fixture.destroy();

      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer' }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Starts with').click();
      await settle();
      expect(el.querySelector<HTMLTextAreaElement>('#wf-description')!.placeholder).toBe('No description');
    });

    it('ticks “Lock the start” on Starts with, unticked by default, and saves the lock (#2822, #2863)', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const box = el.querySelector<HTMLInputElement>('[data-testid="wf-lock-start"]')!;
      expect(box.checked).toBe(false);
      const label = box.closest('label')!.textContent!;
      expect(label).toContain('Lock the start');
      expect(label).toContain('Starters attach the file and press Start. They can’t change the request or type in the chat until the run begins.');
      expect(el.querySelector('#wf-request-help')!.textContent).toContain('the starter can change it');

      box.click();
      await settle();
      expect(el.textContent).toContain('Unsaved changes');
      expect(el.querySelector('#wf-request-help')!.textContent).toContain('word for word');
      expect(el.querySelector('[data-testid="wf-request-locked-warning"]')).toBeNull();
      // The hint is in the label, so it is never read a second time as a description.
      expect(box.hasAttribute('aria-describedby')).toBe(false);
      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4, requestLocked: true }, true) });
      button('Save workflow').click();
      await settle();
      expect((service.write.mock.calls[0][1] as WorkflowWrite).requestLocked).toBe(true);
    });

    it('warns on the card when the request is locked with no default request to send', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ request: undefined, requestLocked: true }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const box = el.querySelector<HTMLInputElement>('[data-testid="wf-lock-start"]')!;
      expect(box.checked).toBe(true);
      const warning = el.querySelector('[data-testid="wf-request-locked-warning"]')!;
      expect(warning.textContent).toContain('Write a default request for the lock to work');
      // Announced as it appears, and tied to the checkbox that caused it.
      expect(warning.getAttribute('role')).toBe('status');
      expect(box.getAttribute('aria-describedby')).toBe(warning.id);

      const request = el.querySelector<HTMLTextAreaElement>('#wf-request')!;
      request.value = 'Review this proposal';
      request.dispatchEvent(new Event('input'));
      await settle();
      expect(el.querySelector('[data-testid="wf-request-locked-warning"]')).toBeNull();
      expect(box.hasAttribute('aria-describedby')).toBe(false);
    });

    it('never warns Can use, who can’t write the default request', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer', request: undefined, requestLocked: true }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Starts with').click();
      await settle();
      expect(el.querySelector('[data-testid="wf-request-locked-warning"]')).toBeNull();
    });

    it('a lock with no default request says nothing on the Preview tab, which shows what is sent', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer', request: undefined, requestLocked: true }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('[data-testid="wf-preview-locked"]')).toBeNull();
      expect(el.textContent).toContain('A starter can change the request and remove a step');
    });

    it('shows the lock read-only to Can use, and on the Preview tab', async () => {
      service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission: 'viewer', requestLocked: true }) });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('[data-testid="wf-preview-locked"]')!.textContent).toContain('the start is locked, so starters can’t change it');
      expect(el.textContent).toContain('can’t change any request or type in the chat until the run begins');
      button('Starts with').click();
      await settle();
      const box = el.querySelector<HTMLInputElement>('[data-testid="wf-lock-start"]')!;
      expect(box.checked).toBe(true);
      expect(box.disabled).toBe(true);
      expect(box.closest('label')!.textContent).toContain('Lock the start');
    });

    it('shows the server’s message when it refuses a save', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const title = el.querySelector<HTMLInputElement>('#wf-title')!;
      title.value = 'Edited';
      title.dispatchEvent(new Event('input'));
      await settle();
      service.write.mockResolvedValue({
        ok: false,
        conflict: false,
        message: "workflow 'proposal-review' has a cycle: generalist → colleague → generalist",
      });
      button('Save workflow').click();
      await settle();
      expect(el.querySelector('header [role="alert"]')!.textContent).toContain('has a cycle');
    });
  });

  describe('Move up and Move down', () => {
    it('moves the step, keeps focus on the control, and says where it went', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Fiscal reader').click();
      await settle();

      const down = button('Move Fiscal reader down');
      down.focus();
      down.click();
      await settle();

      const names = [...el.querySelectorAll('[role="group"] ul[role="list"] button')].map((c) => c.getAttribute('aria-label')!.split(',')[0]);
      expect(names).toEqual(['Generalist', 'Colleague', 'Fiscal reader']);
      expect(announce).toHaveBeenCalledWith('Fiscal reader moved to position 3 of 3 in stage 1', 'polite');
      // At the bottom Move down is off, so focus lands on Move up.
      expect(document.activeElement?.id).toBe('wf-move-up');
      expect(el.textContent).toContain('Unsaved changes');
    });
  });

  describe('a new workflow from the template', () => {
    it('saves nothing until every step has an Agent', async () => {
      await open({ template: 'proposal-review' });
      expect(el.textContent).toContain('Choose an Agent for the 4 steps that have none.');
      // The template has a real title, so its first save names the link after it (#2861).
      expect(el.querySelector<HTMLInputElement>('#wf-title')!.value).toBe('Proposal review');
      expect(el.textContent).not.toContain(NAME_FIRST);
      expect((el.querySelector('header button:last-of-type') as HTMLButtonElement).disabled).toBe(true);
      expect(service.create).not.toHaveBeenCalled();
      expect(service.validate).not.toHaveBeenCalled();
    });
  });

  describe('a new blank workflow', () => {
    async function addAgentStep(): Promise<void> {
      button('Add step').click();
      await settle();
      const radio = [...el.querySelectorAll<HTMLInputElement>('input[name="wf-agent"]')].find((r) => r.value === 'AST-gen')!;
      radio.click();
      await settle();
    }

    it('starts with an empty, focused title and saves nothing until it has one (#2861)', async () => {
      await open({});
      const title = el.querySelector<HTMLInputElement>('#wf-title')!;
      expect(title.value).toBe('');
      expect(title.placeholder).toBe('Name this workflow');
      expect(document.activeElement).toBe(title);

      // A step with no Agent yet: Save's reason has both parts, the title field only its own.
      button('Add step').click();
      await settle();
      let save = button('Save workflow');
      expect(save.disabled).toBe(true);
      expect(save.getAttribute('aria-describedby')).toBe('wf-save-blocked');
      const reason = el.querySelector('#wf-save-blocked')!.textContent!.replace(/\s+/g, ' ').trim();
      expect(reason).toBe(`${NAME_FIRST} Choose an Agent for the step that has none.`);
      expect(title.getAttribute('aria-describedby')).toBe('wf-name-reason');
      expect(el.querySelector('#wf-name-reason')!.textContent!.trim()).toBe(NAME_FIRST);

      const radio = [...el.querySelectorAll<HTMLInputElement>('input[name="wf-agent"]')].find((r) => r.value === 'AST-gen')!;
      radio.click();
      await settle();
      save = button('Save workflow');
      expect(save.disabled).toBe(true);
      expect(el.querySelector('#wf-save-blocked')!.textContent!.trim()).toBe(NAME_FIRST);
      expect(title.getAttribute('aria-describedby')).toBe('wf-name-reason');

      // Spaces are not a title.
      await typeTitle('   ');
      expect(button('Save workflow').disabled).toBe(true);
      button('Save workflow').click();
      await settle();
      expect(service.create).not.toHaveBeenCalled();

      await typeTitle('Deep Research');
      expect(button('Save workflow').disabled).toBe(false);
      expect(el.textContent).not.toContain(NAME_FIRST);
      expect(el.querySelector<HTMLInputElement>('#wf-title')!.getAttribute('aria-describedby')).toBeNull();
      expect(el.querySelector('#wf-name-reason')).toBeNull();
    });

    it('creates no workflow when the store is asked to before the draft has a title', async () => {
      await open({});
      const store = fixture.debugElement.injector.get(WorkflowDesignerStore);

      expect(await store.createCarrier()).toBeNull();
      expect(service.create).not.toHaveBeenCalled();
      expect(store.ref()).toBeNull();
      expect(store.saveError()).toBe(NAME_FIRST);
    });

    it('creates the carrier from its title, writes against the version it was created at, and takes its URL without navigating', async () => {
      await open({});
      await addAgentStep();
      await typeTitle('Deep Research');

      service.create.mockResolvedValue(doc({ version: 1, steps: [], title: 'Deep Research', name: 'deep-research' }));
      service.validate.mockResolvedValue(doc({ version: 1, title: 'Deep Research', name: 'deep-research', steps: [view().steps[0]] }));
      service.write.mockResolvedValue({
        ok: true,
        document: doc({ version: 2, title: 'Deep Research', name: 'deep-research', steps: [view().steps[0]] }, true),
      });

      button('Save workflow').click();
      await settle();

      expect(service.create).toHaveBeenCalledWith({ title: 'Deep Research' });
      const body = service.write.mock.calls[0][1] as WorkflowWrite;
      expect(body.expectedVersion).toBe(1);
      expect(body.steps).toEqual([
        { name: 'generalist', kind: 'agent', agentId: 'AST-gen', agentVersion: 2, reads: ['request', 'files'], request: null },
      ]);
      expect(replaceState).toHaveBeenCalledWith('/workflows/SKL-1/deep-research');
      expect(el.textContent).toContain('Saved · version 2');
    });
  });

  describe('saving', () => {
    it('a retitled saved workflow keeps its skill id and name, so a link already sent still opens it (#2861)', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      await typeTitle('Deep Research');
      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4, title: 'Deep Research' }, true) });
      replaceState.mockClear();

      button('Save workflow').click();
      await settle();

      expect(service.create).not.toHaveBeenCalled();
      expect(service.write).toHaveBeenCalledTimes(1);
      expect(service.write.mock.calls[0][0]).toEqual({ skillId: 'SKL-1', name: 'proposal-review' });
      expect((service.write.mock.calls[0][1] as WorkflowWrite).title).toBe('Deep Research');
      expect(replaceState).not.toHaveBeenCalled();
    });

    it('a saved workflow with its title cleared can’t be saved until it has one again', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      await typeTitle('');
      expect(button('Save workflow').disabled).toBe(true);
      expect(el.querySelector('#wf-save-blocked')!.textContent).toContain('Give the workflow a name.');
    });

    it('sends the version it opened, and a conflict offers to reload what is stored', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const title = el.querySelector<HTMLInputElement>('#wf-title')!;
      title.value = 'Proposal review, edited';
      title.dispatchEvent(new Event('input'));
      await settle();

      service.write.mockResolvedValue({
        ok: false,
        conflict: true,
        message: 'This workflow changed somewhere else since you opened it.',
        document: doc({ version: 5, title: 'Changed elsewhere' }),
      });
      button('Save workflow').click();
      await settle();

      expect((service.write.mock.calls[0][1] as WorkflowWrite).expectedVersion).toBe(3);
      const alert = el.querySelector('[role="alert"]')!;
      expect(alert.textContent).toContain('changed somewhere else');

      button('Reload the saved workflow').click();
      await settle();
      expect(el.querySelector<HTMLInputElement>('#wf-title')!.value).toBe('Changed elsewhere');
      expect(el.textContent).toContain('Saved · version 5');
    });
  });

  describe('the Preview tab', () => {
    it('is the server’s sheet for the draft, with its blockers, and makes no other call', async () => {
      service.validate.mockResolvedValue({
        ...doc(),
        sheet: { startable: false, blockers: [{ code: 'step_unavailable', step: 'fiscal', message: 'You can’t use this step’s Agent' }] },
      });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      // An edit makes the draft differ from what GET described, so the sheet is asked for again.
      el.querySelector<HTMLInputElement>('#wf-title')!.dispatchEvent(new Event('input'));
      const title = el.querySelector<HTMLInputElement>('#wf-title')!;
      title.value = 'Edited';
      title.dispatchEvent(new Event('input'));
      await vi.advanceTimersByTimeAsync(600);
      await settle();

      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();

      expect(service.validate).toHaveBeenCalledTimes(1);
      const panel = el.querySelector('#wf-panel-preview')!;
      expect(panel.textContent).toContain('Asks for exactly one file');
      expect(panel.textContent).toContain('Model A');
      expect(panel.textContent).toContain('Fiscal reader: You can’t use this step’s Agent');
      expect(panel.textContent).toContain('makes no model call');
      expect(service.write).not.toHaveBeenCalled();
    });

    it('Try in a chat starts the saved workflow through D.2’s start service, which navigates', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();

      button('Try in a chat').click();
      await settle();

      expect(start.mock.calls).toEqual([[{ skillId: 'SKL-1', name: 'proposal-review' }]]);
      expect(testRuns.begin).not.toHaveBeenCalled();
      expect(service.validate).not.toHaveBeenCalled();
    });

    it('Start test run opens the sheet in the panel’s Test run tab and stays on the designer', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('#wf-tab-test')).toBeNull();
      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();

      button('Start test run').click();
      await settle();

      expect(testRuns.begin).toHaveBeenCalledWith({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(start).not.toHaveBeenCalled();
      const tab = el.querySelector<HTMLButtonElement>('#wf-tab-test')!;
      expect(tab.getAttribute('aria-selected')).toBe('true');
      expect(el.querySelector('#wf-panel-test [data-testid="test-run-panel"]')!.textContent).toBe('proposal-review');
      // The sheet is up but nothing has started: the canvas is still the designer's.
      expect(el.querySelector('[aria-label="Workflow canvas"]')).not.toBeNull();
    });

    it('keeps Start off while there are unsaved changes, and says why', async () => {
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const title = el.querySelector<HTMLInputElement>('#wf-title')!;
      title.value = 'Edited';
      title.dispatchEvent(new Event('input'));
      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();

      expect(button('Start test run').disabled).toBe(true);
      expect(button('Try in a chat').disabled).toBe(true);
      expect(el.querySelector('#wf-start-blocked')!.textContent).toContain('Save your changes to start');
    });
  });

  describe('the test run', () => {
    function approvedRun(): WorkflowRunView {
      return { runId: 'RUN-1', sessionId: 'test-conv', status: 'approved', approvedAt: APPROVED_AT } as WorkflowRunView;
    }

    it('comes back on its own tab, and the canvas draws the run: states, phrases, elapsed, nothing to edit', async () => {
      testRuns.record.set({ sessionId: 'test-conv', runId: 'RUN-1' });
      testRuns.run.set(approvedRun());
      testRuns.lines.set([
        runLine('generalist', 'AST-gen', 'done', '2026-11-20T10:01:04Z'),
        runLine('fiscal', 'AST-fis', 'needs_input'),
        runLine('colleague', 'AST-col', 'running'),
      ]);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      expect(el.querySelector('#wf-tab-test')!.getAttribute('aria-selected')).toBe('true');
      expect(el.querySelector('[aria-label="Test run canvas"]')).not.toBeNull();
      const cards = [...el.querySelectorAll<HTMLElement>('[role="group"] [data-node-id]')];
      expect(cards.map((c) => c.dataset['state'])).toEqual(['done', 'needs_input', 'running']);
      expect(cards.map((c) => c.textContent!.replace(/\s+/g, ' ').trim())).toEqual([
        '🧭Generalist Finished · 1m 04s',
        '💵Fiscal reader Waiting for your approval to run budget_check',
        '🤝Colleague Working',
      ]);
      // Nothing on the canvas edits a run: no card is a button, and Add step is gone.
      expect(el.querySelector('[role="group"] button')).toBeNull();
      expect(el.textContent).not.toContain('Add step');
      // The running pulse stops under reduced motion.
      expect(el.querySelector('[data-mark="running"] .animate-ping')!.classList).toContain('motion-reduce:animate-none');
      expect(el.querySelector('[data-node-id="result"]')!.textContent).toContain('1 of 3 finished');
    });

    it('draws the canvas for design again on the Step tab', async () => {
      testRuns.record.set({ sessionId: 'test-conv', runId: 'RUN-1' });
      testRuns.run.set(approvedRun());
      testRuns.lines.set([runLine('generalist', 'AST-gen', 'running')]);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      el.querySelector<HTMLButtonElement>('#wf-tab-step')!.click();
      await settle();

      expect(el.querySelector('[aria-label="Workflow canvas"]')).not.toBeNull();
      expect(el.querySelectorAll('[role="group"] ul button').length).toBe(3);
      expect(el.textContent).toContain('Add step');
    });

    it('goes back to Preview when the test run is cancelled on its sheet', async () => {
      testRuns.record.set({ sessionId: 'test-conv' });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(el.querySelector('#wf-tab-test')!.getAttribute('aria-selected')).toBe('true');

      testRuns.record.set(undefined);
      await settle();

      expect(el.querySelector('#wf-tab-test')).toBeNull();
      expect(el.querySelector('#wf-tab-preview')!.getAttribute('aria-selected')).toBe('true');
    });

    it('moves between three tabs with the arrow keys, wrapping', async () => {
      testRuns.record.set({ sessionId: 'test-conv' });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });

      const test = el.querySelector<HTMLButtonElement>('#wf-tab-test')!;
      test.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
      await settle();
      expect(el.querySelector('#wf-tab-step')!.getAttribute('aria-selected')).toBe('true');
      el.querySelector('#wf-tab-step')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
      await settle();
      expect(el.querySelector('#wf-tab-test')!.getAttribute('aria-selected')).toBe('true');
    });
  });

  describe('prompt steps (PR-D.6c)', () => {
    const MODELS = [
      { modelId: 'us.model-a', modelName: 'Model A', provider: 'bedrock', inputModalities: ['TEXT', 'IMAGE'], outputModalities: ['TEXT'] },
      { modelId: 'us.micro', modelName: 'Micro', provider: 'bedrock', inputModalities: ['TEXT'], outputModalities: ['TEXT'] },
      { modelId: 'us.sonic', modelName: 'Sonic', provider: 'bedrock', inputModalities: ['TEXT', 'SPEECH'], outputModalities: ['SPEECH'] },
    ];

    function on(promptSteps: boolean): void {
      TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, promptSteps } });
      TestBed.overrideProvider(ModelService, {
        useValue: {
          modelNameFor: (id: string) => MODELS.find((m) => m.modelId === id)?.modelName ?? null,
          availableModels: signal(MODELS),
        },
      });
    }

    function radio(label: string): HTMLInputElement {
      const found = [...el.querySelectorAll('label')].find((l) => (l.textContent ?? '').trim().startsWith(label))?.querySelector('input');
      if (!found) throw new Error(`no radio "${label}"`);
      return found as HTMLInputElement;
    }

    it('offers no prompt step while the flag is off', async () => {
      on(false);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Add step to stage 1').click();
      await settle();
      expect(el.querySelector('#wf-kind-prompt')).toBeNull();
    });

    it('Add step offers Prompt; the step gets a model the user can use, a name and an instruction, and saves as a prompt step', async () => {
      on(true);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Add step to stage 1').click();
      await settle();
      expect(document.activeElement?.id).toBe('wf-kind-agent');

      (el.querySelector('#wf-kind-prompt') as HTMLInputElement).click();
      await settle();
      // Only models that run a prompt step: the speech model is left out.
      const models = [...el.querySelectorAll<HTMLInputElement>('input[name="wf-model"]')].map((input) => input.value);
      expect(models).toEqual(['us.model-a', 'us.micro']);
      // A text-only model can't be sent the run's files, which a new step reads.
      expect(radio('Micro').disabled).toBe(true);
      expect(el.textContent).toContain('Choose the model this step runs on.');
      expect(button('Save workflow').disabled).toBe(true);
      expect(el.textContent).toContain('Choose a model for the prompt step that has none.');

      radio('Model A').click();
      const name = el.querySelector('#wf-step-name') as HTMLInputElement;
      name.value = 'Budget check';
      name.dispatchEvent(new Event('change'));
      const instruction = el.querySelector('#wf-instruction') as HTMLTextAreaElement;
      instruction.value = 'List the budget risks.';
      instruction.dispatchEvent(new Event('input'));
      await settle();

      const card = el.querySelector('[data-node-id][aria-pressed="true"]')!;
      expect(card.getAttribute('aria-label')).toBe('Budget check, Prompt · Model A, stage 1, reads the request and the files');
      expect(card.textContent).toContain('Prompt · Model A');

      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4 }, true) });
      button('Save workflow').click();
      await settle();
      const body = service.write.mock.calls[0][1] as WorkflowWrite;
      expect(body.steps[body.steps.length - 1]).toEqual({
        name: 'budget_check',
        kind: 'prompt',
        agentId: '',
        modelId: 'us.model-a',
        reads: ['request', 'files'],
        request: 'List the budget risks.',
      });
    });
  });
  describe('version pinning (PR-D.8c)', () => {
    /** Generalist (the user's own) is pinned to 2 while 4 is published; Fiscal reader is pinned to its current 4. */
    function pinnedDoc(): WorkflowDocument {
      const [gen, fis, col] = view().steps;
      return doc({
        steps: [
          { ...gen, agent: { ...gen.agent, publishedVersion: 4, changed: true }, pin: { version: 2, canRun: true, offerVersion: 4 } },
          { ...fis, pin: { version: 4, canRun: true } },
          col,
        ],
      });
    }

    function on(agentVersionPinning: boolean): void {
      TestBed.overrideProvider(FEATURES, { useValue: { ...environment.features, agentVersionPinning } });
      service.read.mockResolvedValue({ ok: true, document: pinnedDoc() });
      service.validate.mockResolvedValue(pinnedDoc());
    }

    const stepPanel = (): string => el.querySelector('#wf-panel-step')!.textContent ?? '';

    it('tells the Agent’s owner the pin runs for them too, and Use version records the current one on save', async () => {
      on(true);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Generalist, Agent step').click();
      await settle();

      expect(stepPanel()).toContain('Runs version 2 for everyone, including you. Version 4 is the current published version.');
      expect(stepPanel()).not.toContain('your test runs use its draft');
      button('Use version 4').click();
      await settle();
      expect(announce).toHaveBeenCalledWith('The step now uses version 4. Save to keep it.', 'polite');

      service.write.mockResolvedValue({ ok: true, document: doc({}, true) });
      button('Save workflow').click();
      await settle();
      const written = service.write.mock.calls[0][1] as WorkflowWrite;
      expect(written.steps.map((step) => step.agentVersion)).toEqual([4, 4, 1]);
    });

    it('says which version another’s Agent runs, with nothing to offer when it is the current one', async () => {
      on(true);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Fiscal reader, Agent step').click();
      await settle();
      expect(stepPanel()).toContain('Uses version 4.');
      expect([...el.querySelectorAll('button')].some((b) => (b.textContent ?? '').includes('Use version'))).toBe(false);
    });

    it('the preview says what a pinned step runs, never that a run uses the published version', async () => {
      on(true);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();
      const panel = el.querySelector('#wf-panel-preview')!.textContent ?? '';
      expect(panel).toContain('Runs version 2 for everyone, including you. Version 4 is the current published version.');
      expect(panel).toContain('Uses version 4.');
      expect(panel).not.toContain('A run uses its published version');
    });

    it('a refused version says why in the server’s words', async () => {
      on(true);
      const refused = pinnedDoc();
      refused.workflow.steps[1] = { ...refused.workflow.steps[1], pin: { version: 4, canRun: false, reason: 'unpublished' } };
      refused.sheet = {
        startable: false,
        blockers: [{ code: 'agent_version_unavailable', step: 'fiscal', message: "This Agent is no longer published, so version 4 can't run. Remove the step or choose another Agent" }],
      };
      service.read.mockResolvedValue({ ok: true, document: refused });
      service.validate.mockResolvedValue(refused);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Fiscal reader, Agent step').click();
      await settle();
      expect(stepPanel()).toContain("This Agent is no longer published, so version 4 can't run. Remove the step or choose another Agent.");
      expect(stepPanel()).not.toContain('Uses version 4');
    });

    it('with the flag off, says nothing about versions, as today', async () => {
      on(false);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Generalist, Agent step').click();
      await settle();
      expect(stepPanel()).not.toContain('version 2');
      el.querySelector<HTMLButtonElement>('#wf-tab-preview')!.click();
      await settle();
      expect(el.querySelector('#wf-panel-preview')!.textContent).toContain('A run uses its published version, now version 4.');
    });
  });

  describe('checklist steps (PR-D.7c)', () => {
    const MODELS = [
      { modelId: 'us.model-a', modelName: 'Model A', provider: 'bedrock', inputModalities: ['TEXT', 'IMAGE'], outputModalities: ['TEXT'] },
      { modelId: 'us.micro', modelName: 'Micro', provider: 'bedrock', inputModalities: ['TEXT'], outputModalities: ['TEXT'] },
    ];
    let getSkill: ReturnType<typeof vi.fn>;

    function on(flags: { checklistSteps: boolean; fieldSetAuthoring?: boolean }): void {
      TestBed.overrideProvider(FEATURES, {
        useValue: { ...environment.features, promptSteps: true, fieldSetAuthoring: false, ...flags },
      });
      TestBed.overrideProvider(ModelService, {
        useValue: {
          modelNameFor: (id: string) => MODELS.find((m) => m.modelId === id)?.modelName ?? null,
          availableModels: signal(MODELS),
        },
      });
      const ref = (filename: string, kind = 'reference', path?: string) => ({ filename, kind, path: path ?? filename });
      getSkill = vi.fn().mockResolvedValue({
        resources: [
          ref('field-set.budget.md'),
          ref('field-set.compliance.md'),
          ref('workflow.proposal-review.md'),
          ref('notes.md'),
          // A same-named file in a subfolder is an ordinary file, not a set.
          ref('field-set.nested.md', 'reference', 'old/field-set.nested.md'),
        ],
      });
      TestBed.overrideProvider(MySkillService, { useValue: { getSkill } });
    }

    function checklistDoc(sets: { name: string; canRun?: boolean; title?: string; fieldCount?: number; reason?: 'missing' | 'unreadable' }[]): WorkflowDocument {
      return doc({
        steps: [
          ...view().steps,
          {
            name: 'compliance_audit',
            kind: 'checklist',
            agentId: '',
            modelId: 'us.model-a',
            reads: ['files'],
            effectiveRequest: '',
            agent: { ...AGENT_VIEW, name: 'Model A', modelId: 'us.model-a' },
            model: { canRun: true, modelId: 'us.model-a', name: 'Model A' },
            fieldSets: sets.map((set) => ({ canRun: true, ...set })),
            calls: sets.length,
          },
        ],
      });
    }

    it('offers no checklist step while the flag is off, and reads no field sets', async () => {
      on({ checklistSteps: false });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      button('Add step to stage 1').click();
      await settle();
      expect(el.querySelector('#wf-kind-prompt')).not.toBeNull();
      expect(el.querySelector('#wf-kind-checklist')).toBeNull();
      expect(getSkill).not.toHaveBeenCalled();
    });

    it('reads no field sets for a workflow shared with the caller, which only its owner may list', async () => {
      on({ checklistSteps: true });
      for (const permission of ['viewer', 'editor'] as const) {
        service.read.mockResolvedValue({ ok: true, document: doc({ isOwned: false, permission }) });
        await open({ skillId: 'SKL-1', name: 'proposal-review' });
        expect(getSkill).not.toHaveBeenCalled();
      }
    });

    it('Add step offers Checklist: a model, the skill’s sets in order, guidance, and the files it must read', async () => {
      on({ checklistSteps: true, fieldSetAuthoring: true });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      expect(getSkill).toHaveBeenCalledWith('SKL-1');
      button('Add step to stage 1').click();
      await settle();
      (el.querySelector('#wf-kind-checklist') as HTMLInputElement).click();
      await settle();

      // The same model rule as a prompt step: a text-only model can't be sent the files it reads.
      const micro = [...el.querySelectorAll<HTMLInputElement>('input[name="wf-model"]')].find((input) => input.value === 'us.micro')!;
      expect(micro.disabled).toBe(true);
      expect(el.textContent).toContain('Choose at least one field set.');
      expect(el.textContent).toContain('New checklist step needs a model and a field set.');
      // The files are required, and the form says so rather than let the server refuse it.
      const files = [...el.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')].find((input) => input.getAttribute('aria-describedby') === 'wf-files-required')!;
      expect(files.checked).toBe(true);
      expect(files.disabled).toBe(true);
      expect(el.querySelector('#wf-files-required')?.textContent).toContain('Required');

      // Only top-level field-set files are offered, by their names.
      const adds = [...el.querySelectorAll('[data-testid="wf-skill-sets"] button')].map((b) => b.getAttribute('aria-label') ?? b.textContent!.trim());
      expect(adds).toEqual(['Add the field set budget', 'Add the field set compliance', 'Refresh the list']);
      // The editor opens in a new tab, so the unsaved draft stays as it is.
      const create = el.querySelector('[data-testid="wf-skill-sets"] a[href="/customize/skills/SKL-1/field-sets/new"]')!;
      expect(create.getAttribute('target')).toBe('_blank');
      expect(create.textContent).toContain('(opens in a new tab)');

      ([...el.querySelectorAll<HTMLInputElement>('input[name="wf-model"]')].find((input) => input.value === 'us.model-a')!).click();
      button('Add the field set compliance').click();
      await settle();
      button('Add the field set budget').click();
      await settle();
      expect(announce).toHaveBeenCalledWith('budget added. 2 field sets on this step', 'polite');
      const chosen = () => [...el.querySelectorAll('[data-testid="wf-chosen-sets"] li')].map((li) => li.textContent!.replace(/\s+/g, ' ').trim());
      expect(chosen()[0]).toContain('compliance');
      expect(chosen()[1]).toContain('budget');
      // Each set links to the field-set editor under its own flag.
      expect(el.querySelector('[data-testid="wf-chosen-sets"] a[href="/customize/skills/SKL-1/field-sets/compliance"]')).not.toBeNull();

      // Move up keeps focus on the control that moved it, or the other one at the end.
      button('Move budget up').click();
      await settle();
      expect(chosen()[0]).toContain('budget');
      expect(document.activeElement?.id).toBe('wf-set-down-budget');
      expect(announce).toHaveBeenCalledWith('budget moved to position 1 of 2', 'polite');

      const name = el.querySelector('#wf-step-name') as HTMLInputElement;
      name.value = 'Compliance audit';
      name.dispatchEvent(new Event('change'));
      const guidance = el.querySelector('#wf-guidance') as HTMLTextAreaElement;
      guidance.value = 'Treat a missing section as a fail.';
      guidance.dispatchEvent(new Event('input'));
      await settle();

      const card = el.querySelector('[data-node-id][aria-pressed="true"]')!;
      expect(card.getAttribute('aria-label')).toBe('Compliance audit, Checklist · Model A · 2 field sets, stage 1, reads the request and the files');

      service.write.mockResolvedValue({ ok: true, document: doc({ version: 4 }, true) });
      button('Save workflow').click();
      await settle();
      const body = service.write.mock.calls[0][1] as WorkflowWrite;
      expect(body.steps[body.steps.length - 1]).toEqual({
        name: 'compliance_audit',
        kind: 'checklist',
        agentId: '',
        modelId: 'us.model-a',
        reads: ['request', 'files'],
        request: 'Treat a missing section as a fail.',
        fieldSets: ['budget', 'compliance'],
      });
    });

    it('on a new workflow, makes its skill on request so a checklist step can pick sets before the first save', async () => {
      on({ checklistSteps: true });
      TestBed.overrideProvider(Location, { useValue: { replaceState, path: () => '/workflows/new' } });
      service.create.mockResolvedValue(doc({ skillId: 'SKL-new', name: 'untitled', version: 1, steps: [], request: '' }));
      await open({});
      button('Add step to stage 1').click();
      await settle();
      (el.querySelector('#wf-kind-checklist') as HTMLInputElement).click();
      await settle();
      expect(getSkill).not.toHaveBeenCalled();
      expect(button('Save workflow').disabled).toBe(true);

      // Not before it has a title: the carrier's skill id and name are the link (#2861).
      expect(button('Create the workflow now').disabled).toBe(true);
      expect(button('Create the workflow now').getAttribute('aria-describedby')).toBe('wf-create-name-first');
      expect(el.querySelector('#wf-create-name-first')!.textContent).toContain('Name the workflow first');
      await typeTitle('Budget check');
      expect(button('Create the workflow now').getAttribute('aria-describedby')).toBeNull();
      button('Create the workflow now').click();
      await settle();
      expect(service.create).toHaveBeenCalledWith({ title: 'Budget check' });
      // Only the carrier: the draft isn't written, and stays unsaved.
      expect(service.write).not.toHaveBeenCalled();
      expect(el.textContent).toContain('Unsaved changes');
      expect(replaceState).toHaveBeenCalledWith('/workflows/SKL-new/untitled');
      expect(getSkill).toHaveBeenCalledWith('SKL-new');
      expect(announce).toHaveBeenCalledWith('Workflow created. Add field sets to its skill, then save.', 'polite');
      await settle();
      expect(el.querySelector('[data-testid="wf-skill-sets"] button[aria-label="Add the field set budget"]')).not.toBeNull();
    });

    /** A new workflow with a checklist step whose carrier Create the workflow now made. */
    async function createCarrier(): Promise<void> {
      on({ checklistSteps: true });
      TestBed.overrideProvider(Location, { useValue: { replaceState, path: () => '/workflows/new' } });
      service.create.mockResolvedValue(doc({ skillId: 'SKL-new', name: 'untitled', version: 1, steps: [], request: '' }));
      service.remove.mockResolvedValue(undefined);
      await open({});
      button('Add step to stage 1').click();
      await settle();
      (el.querySelector('#wf-kind-checklist') as HTMLInputElement).click();
      await settle();
      await typeTitle('Budget check');
      button('Create the workflow now').click();
      await settle();
    }

    it('deletes the workflow Create the workflow now made when the designer is left unsaved', async () => {
      await createCarrier();
      expect(service.remove).not.toHaveBeenCalled();
      fixture.destroy();
      expect(service.remove).toHaveBeenCalledTimes(1);
      expect(service.remove).toHaveBeenCalledWith({ skillId: 'SKL-new', name: 'untitled' }, {});
    });

    it('deletes it with keepalive when the tab closes, and puts the URL back to a new workflow', async () => {
      await createCarrier();
      replaceState.mockClear();
      window.dispatchEvent(new Event('pagehide'));
      expect(service.remove).toHaveBeenCalledWith({ skillId: 'SKL-new', name: 'untitled' }, { keepalive: true });
      expect(replaceState).toHaveBeenCalledWith('/workflows/new');
      await settle();
      // The draft is still here, unsaved, and the next Save makes a new workflow.
      expect(el.textContent).toContain('Not saved yet');
      // Only once: leaving afterwards has nothing left to delete.
      fixture.destroy();
      expect(service.remove).toHaveBeenCalledTimes(1);
    });

    it('never deletes it once a save has kept it', async () => {
      await createCarrier();
      button('Add the field set budget').click();
      await settle();
      ([...el.querySelectorAll<HTMLInputElement>('input[name="wf-model"]')].find((input) => input.value === 'us.model-a')!).click();
      await settle();
      const saved = checklistDoc([{ name: 'budget', title: 'Budget', fieldCount: 3 }]);
      service.write.mockResolvedValue({ ok: true, document: { ...saved, workflow: { ...saved.workflow, skillId: 'SKL-new', name: 'untitled' } } });
      button('Save workflow').click();
      await settle();
      expect(service.write).toHaveBeenCalled();
      window.dispatchEvent(new Event('pagehide'));
      fixture.destroy();
      expect(service.remove).not.toHaveBeenCalled();
    });

    it('never deletes a saved workflow it opened', async () => {
      on({ checklistSteps: true });
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      window.dispatchEvent(new Event('pagehide'));
      fixture.destroy();
      expect(service.remove).not.toHaveBeenCalled();
    });

    it('opens a saved checklist step with its sets as the server read them, and says what can’t run', async () => {
      on({ checklistSteps: true });
      const saved = checklistDoc([
        { name: 'compliance', title: 'Compliance', fieldCount: 6 },
        { name: 'budget', canRun: false, reason: 'unreadable' },
      ]);
      service.read.mockResolvedValue({ ok: true, document: saved });
      service.validate.mockResolvedValue(saved);
      await open({ skillId: 'SKL-1', name: 'proposal-review' });
      const card = [...el.querySelectorAll('[data-node-id]')].find((c) => c.getAttribute('aria-label')?.startsWith('Compliance audit'))!;
      expect(card.getAttribute('aria-label')).toContain('Checklist · Model A · 2 field sets');
      expect(card.textContent).toContain('A field set can’t run');
      (card as HTMLButtonElement).click();
      await settle();
      const chosen = [...el.querySelectorAll('[data-testid="wf-chosen-sets"] li')].map((li) => li.textContent!.replace(/\s+/g, ' ').trim());
      expect(chosen[0]).toContain('Compliance');
      expect(chosen[0]).toContain('6 fields');
      expect(chosen[1]).toContain('Couldn’t be read. Try again, or remove it.');
      // No field-set editor link while its own flag is off.
      expect(el.querySelector('[data-testid="wf-chosen-sets"] a')).toBeNull();
      // Every set the skill holds is already on the step.
      expect(el.textContent).toContain('Every field set in this workflow’s skill is on this step.');
    });
  });
});

describe('elapsedLabel', () => {
  it('reads seconds, then minutes and seconds, then hours and minutes', () => {
    expect(elapsedLabel('2026-11-20T10:00:00Z', '2026-11-20T10:00:42Z')).toBe('42s');
    expect(elapsedLabel('2026-11-20T10:00:00Z', '2026-11-20T10:01:04Z')).toBe('1m 04s');
    expect(elapsedLabel('2026-11-20T10:00:00Z', '2026-11-20T11:02:00Z')).toBe('1h 02m');
    expect(elapsedLabel(undefined, '2026-11-20T10:00:42Z')).toBeUndefined();
    expect(elapsedLabel('2026-11-20T10:00:42Z', '2026-11-20T10:00:00Z')).toBeUndefined();
  });
});

describe('fitScale', () => {
  it('scales the graph to the canvas but never below 60% or above actual size', () => {
    expect(fitScale({ width: 2300, height: 500 }, { width: 900, height: 600 })).toBe(0.6);
    expect(fitScale({ width: 1000, height: 500 }, { width: 900, height: 600 })).toBe(0.9);
    expect(fitScale({ width: 600, height: 400 }, { width: 900, height: 600 })).toBe(1);
  });
});
