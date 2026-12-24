import { ChangeDetectionStrategy, Component, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import ClipboardJS from 'clipboard';
import { provideMarkdown } from 'ngx-markdown';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { FileUploadService, PendingUpload } from '../../services/file-upload';
import { installLazyMermaid } from '../../shared/utils/lazy-mermaid';
import { TASK_PROMPT_MAX_CHARS } from '../task-card';
import { TaskCardsService } from '../task-cards.service';
import { ThreadPostsStateService } from '../thread-posts-state.service';
import { TaskFiles } from '../task-files';
import { TaskFilesComponent } from './task-files.component';
import { TASK_NOTE_HEADING, TaskOfferComponent, TaskOfferStart } from './task-offer.component';

const ROW: HandoffView = {
  handoffId: 'h1',
  sessionId: 'day-0',
  kind: 'suggested',
  status: 'open',
  agentId: '',
  agentName: '',
  request: '',
  sourceMessageIndex: -1,
  excerptTokens: 0,
  createdAt: '2026-12-01T14:00:00Z',
  updatedAt: '2026-12-01T14:00:00Z',
  expiresAt: '2999-01-01T12:00:00Z',
  title: 'Decline the two meetings?',
  tldr: 'You are away on both days.',
  taskKind: 'calendar',
  proposal: 'Decline: Security review',
  origin: { scheduleId: 's1', runId: 'r1', itemKey: 'k2' },
};
const POST = {
  postId: 'p1',
  postedAt: '2026-12-01T14:00:00Z',
  label: 'Morning brief',
  kind: 'finding',
  text: 'Your time off was extended.',
  items: [
    { key: 'k1', title: 'Budget email' },
    { key: 'k2', title: 'Time off overlaps two meetings' },
  ],
  taskIds: ['h1'],
  runSessionId: 'headless-1',
};
const PROMPT = 'Decline the meeting on Monday.';

@Component({ selector: 'app-task-files', changeDetection: ChangeDetectionStrategy.OnPush, template: '<ng-content />' })
class TaskFilesStub {
  readonly files = input.required<TaskFiles>();
}

describe('TaskOfferComponent', () => {
  // The markdown renderer's plugins throw on a missing global; angular.json supplies them in the browser.
  const globals = globalThis as Record<string, unknown>;
  beforeAll(() => {
    globals['ClipboardJS'] = ClipboardJS;
    installLazyMermaid();
  });
  afterAll(() => {
    delete globals['ClipboardJS'];
    delete globals['mermaid'];
  });

  const uploads = signal<PendingUpload[]>([]);
  const upload = (status: PendingUpload['status']): PendingUpload => ({
    file: new File(['x'], 'plan.pdf', { type: 'application/pdf' }),
    uploadId: 'up-1',
    status,
    progress: 100,
    composer: 'task-offer-',
  });

  let fixture: ComponentFixture<TaskOfferComponent>;
  const cards = { instructions: vi.fn(), refreshThread: vi.fn() };

  beforeEach(() => {
    TestBed.resetTestingModule();
    cards.instructions.mockReset().mockResolvedValue(PROMPT);
    cards.refreshThread.mockReset().mockResolvedValue(undefined);
    TestBed.overrideComponent(TaskOfferComponent, {
      remove: { imports: [TaskFilesComponent] },
      add: { imports: [TaskFilesStub] },
    });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideMarkdown(),
        { provide: TaskCardsService, useValue: cards },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: uploads,
            presigningFor: () => 0,
            clearPendingUpload: (id: string) => uploads.update(list => list.filter(held => held.uploadId !== id)),
          },
        },
        { provide: AgentMentionService, useValue: { mentionable: signal([{ agentId: 'writer', name: 'Writer', group: 'own' }]) } },
      ],
    });
  });

  async function render(over: Partial<HandoffView> = {}, scope = 'ast-cos') {
    fixture = TestBed.createComponent(TaskOfferComponent);
    fixture.componentRef.setInput('row', { ...ROW, ...over });
    fixture.componentRef.setInput('thread', { scope, title: 'Chief of Staff', previousSessionId: null });
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }
  const button = (label: string) =>
    [...(fixture.nativeElement as HTMLElement).querySelectorAll('button')].find(b => b.textContent?.trim().startsWith(label));
  function onStart() {
    const started = vi.fn<(event: TaskOfferStart) => void>();
    fixture.componentInstance.started.subscribe(started);
    return started;
  }

  it('shows why it was offered, what it proposes, and the item it came from', async () => {
    TestBed.inject(ThreadPostsStateService).hydrate('day-0', [POST]);
    const el = await render();
    expect(el.querySelector('h3')!.textContent).toBe('Decline the two meetings?');
    expect(el.textContent).toContain('You are away on both days.');
    expect(el.textContent).toContain('Decline: Security review');
    expect(el.textContent).toContain('Morning brief');
    expect(el.textContent).toContain('Time off overlaps two meetings');
    expect(el.textContent).not.toContain('Budget email');
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/s/headless-1');
    expect(cards.refreshThread).not.toHaveBeenCalled();
  });

  it("reads an earlier day's posts when this tab doesn't have them, and does without if there are none", async () => {
    const el = await render();
    expect(cards.refreshThread).toHaveBeenCalledWith('day-0');
    expect(el.textContent).not.toContain('Where this came from');
    TestBed.inject(ThreadPostsStateService).hydrate('day-0', [POST]);
    fixture.detectChanges();
    expect(el.textContent).toContain('Where this came from');
  });

  it('keeps the instructions a click away beside a proposal, and shows them when there is none', async () => {
    let el = await render();
    expect(el.textContent).not.toContain(PROMPT);
    button('What Chief of Staff will be told')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain(PROMPT);
    el = await render({ proposal: undefined });
    expect(el.textContent).toContain(PROMPT);
  });

  it('starts as written, or with a note after the instructions', async () => {
    const el = await render();
    const started = onStart();
    button('Start')!.click();
    expect(started).toHaveBeenLastCalledWith({ agent: { name: 'Chief of Staff' } });
    const note = el.querySelector('textarea')!;
    expect(PROMPT.length + TASK_NOTE_HEADING.length + note.maxLength).toBe(TASK_PROMPT_MAX_CHARS);
    note.value = '  Only the Monday one ';
    note.dispatchEvent(new Event('input'));
    button('Start')!.click();
    expect(started).toHaveBeenLastCalledWith({
      agent: { name: 'Chief of Staff' },
      prompt: `${PROMPT}${TASK_NOTE_HEADING}Only the Monday one`,
    });
  });

  it('can still start as written when the instructions could not be read, but takes no note', async () => {
    cards.instructions.mockResolvedValue(null);
    const el = await render({ proposal: undefined });
    expect(el.querySelector('[role=alert]')!.textContent).toContain('Couldn’t load the instructions');
    expect(el.querySelector('textarea')!.disabled).toBe(true);
    const started = onStart();
    button('Start')!.click();
    expect(started).toHaveBeenCalledWith({ agent: { name: 'Chief of Staff' } });
  });

  it('takes its files along, once they are uploaded, and keeps them when a start is refused', async () => {
    await render();
    const started = onStart();
    uploads.set([upload('uploading')]);
    fixture.detectChanges();
    expect(button('Start')!.disabled).toBe(true);
    uploads.set([upload('ready')]);
    fixture.detectChanges();
    button('Start')!.click();
    const sent = { agent: { name: 'Chief of Staff' }, fileUploadIds: ['up-1'] };
    expect(started).toHaveBeenLastCalledWith(sent);

    fixture.componentRef.setInput('starting', true);
    fixture.detectChanges();
    fixture.componentRef.setInput('starting', false);
    fixture.componentRef.setInput('error', "Couldn't start the task. Try again.");
    fixture.detectChanges();
    button('Start')!.click();
    expect(started).toHaveBeenLastCalledWith(sent);

    // Another suggestion starts with none.
    fixture.componentRef.setInput('row', { ...ROW, handoffId: 'h2' });
    fixture.detectChanges();
    expect(uploads()).toEqual([]);
  });

  it('asks who should do it on a thread with no Agent of its own', async () => {
    const el = await render({}, 'default');
    const started = onStart();
    expect(button('Start')!.disabled).toBe(true);
    const select = el.querySelector('select')!;
    select.value = 'writer';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button('Start')!.click();
    expect(started).toHaveBeenCalledWith({ agent: { agentId: 'writer', name: 'Writer' } });
  });

  it('offers no Start for a task that was put away without running', async () => {
    const el = await render({ status: 'dismissed', resolvedAt: '2026-12-02T00:00:00Z' });
    expect(button('Start')).toBeUndefined();
    expect(el.textContent).toContain('never ran');
  });
});
