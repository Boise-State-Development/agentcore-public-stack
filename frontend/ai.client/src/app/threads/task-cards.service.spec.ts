import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigService } from '../services/config.service';
import { ToastService } from '../services/toast/toast.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { TaskCardsService } from './task-cards.service';
import { ThreadPostsStateService } from './thread-posts-state.service';
import { ThreadsService } from './threads.service';

const CARD: HandoffView = {
  handoffId: 'h1',
  sessionId: 'day-1',
  kind: 'suggested',
  status: 'open',
  agentId: '',
  agentName: '',
  request: '',
  sourceMessageIndex: -1,
  excerptTokens: 0,
  createdAt: '2026-12-01T14:00:00Z',
  updatedAt: '2026-12-01T14:00:00Z',
  title: 'Draft a reply to Finance',
};
const URL = 'http://api/sessions/day-1/handoffs/h1';
const PROMPT = 'Draft a reply to the Finance email asking for the cost-center code.';
const OFFER = { postId: 'p-offer', postedAt: '2026-12-01T14:00:00Z', label: 'Watcher', kind: 'finding', text: 'Finance wrote.', items: [], taskIds: ['h1'] };
const STARTED = { postId: 'p-started', postedAt: '2026-12-01T15:00:00Z', label: 'Draft a reply to Finance', kind: 'task_started', text: "I've started.", items: [], taskIds: ['h1'], runSessionId: 'side-1' };
const RESULT = { postId: 'p-result', postedAt: '2026-12-01T15:05:00Z', label: 'Draft a reply to Finance', kind: 'task_result', text: 'Here is the draft.', items: [], taskIds: ['h1'], runSessionId: 'side-1' };

describe('TaskCardsService', () => {
  let service: TaskCardsService;
  let http: HttpTestingController;
  let state: HandoffStateService;
  let posts: ThreadPostsStateService;
  const toast = { info: vi.fn(), error: vi.fn(), success: vi.fn() };

  beforeEach(() => {
    TestBed.resetTestingModule();
    toast.info.mockClear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: () => 'http://api' } },
        { provide: ToastService, useValue: toast },
      ],
    });
    service = TestBed.inject(TaskCardsService);
    http = TestBed.inject(HttpTestingController);
    state = TestBed.inject(HandoffStateService);
    posts = TestBed.inject(ThreadPostsStateService);
    state.upsertRow(CARD);
  });

  afterEach(() => http.verify());

  async function openSheet(agent = { name: 'Chief of Staff' }) {
    const opening = service.editInstructions(CARD, agent);
    expect(service.sheetFor('day-1')?.phase).toBe('loading');
    http.expectOne(URL).flush({ ...CARD, request: PROMPT });
    await opening;
  }

  it("Edit instructions reads the card's full prompt into the sheet, and keeps it out of the thread's copy", async () => {
    await openSheet();
    expect(service.sheetFor('day-1')).toMatchObject({ phase: 'ready', prompt: PROMPT, original: PROMPT });
    expect(service.sheetFor('other')).toBeNull();
    expect(state.rowsFor('day-1')[0].request).toBe('');
  });

  it("Run sends neither Agent nor prompt for the thread's own Agent and an untouched prompt", async () => {
    await openSheet();
    const running = service.run();
    const req = http.expectOne(`${URL}/run`);
    expect(req.request.body).toEqual({});
    req.flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' }, { status: 202, statusText: 'Accepted' });
    await running;
    expect(service.sheetFor('day-1')).toBeNull();
    const row = state.rowsFor('day-1')[0];
    expect(row.targetSessionId).toBe('side-1');
    expect(row.runClaimedAt).toBeTruthy();
    expect(row.promptEdited).toBeUndefined();
    expect(toast.info).toHaveBeenCalled();
  });

  it('Run sends the matched Agent and an edited prompt, trimmed', async () => {
    await openSheet({ agentId: 'writer', name: 'Writer' } as never);
    service.setPrompt(`  ${PROMPT} Keep it short.  `);
    const running = service.run();
    const req = http.expectOne(`${URL}/run`);
    expect(req.request.body).toEqual({ agentId: 'writer', prompt: `${PROMPT} Keep it short.` });
    req.flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' });
    await running;
    expect(state.rowsFor('day-1')[0].promptEdited).toBe(true);
  });

  it('says in words why Run was refused, and keeps the sheet', async () => {
    await openSheet();
    let running = service.run();
    http.expectOne(`${URL}/run`).flush({ detail: 'x' }, { status: 422, statusText: 'Unprocessable' });
    await running;
    expect(service.sheetFor('day-1')).toMatchObject({ phase: 'ready', error: 'Choose an Agent to run this task.' });

    running = service.run();
    http.expectOne(`${URL}/run`).flush({ detail: 'x' }, { status: 404, statusText: 'Not Found' });
    await running;
    expect(service.sheetFor('day-1')?.error).toContain("can't use that Agent");
  });

  it('on a 409 closes the sheet and re-reads the card, which already ran elsewhere', async () => {
    await openSheet();
    const running = service.run();
    http.expectOne(`${URL}/run`).flush({ detail: 'x' }, { status: 409, statusText: 'Conflict' });
    await Promise.resolve();
    await Promise.resolve();
    http.expectOne(URL).flush({ ...CARD, status: 'running', targetSessionId: 'side-9', request: PROMPT, updatedAt: '2026-12-01T15:00:00Z' });
    await running;
    expect(service.sheetFor('day-1')).toBeNull();
    expect(state.rowsFor('day-1')[0]).toMatchObject({ status: 'running', targetSessionId: 'side-9', request: '' });
  });

  describe('Start', () => {
    it("runs the card as written in one click: no prompt, no Agent for the thread's own, Starting at once", async () => {
      const starting = service.start(CARD, { name: 'Chief of Staff' });
      expect(service.isStarting('h1')).toBe(true);
      expect(service.sheetFor('day-1')).toBeNull();
      const req = http.expectOne(`${URL}/run`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual({});
      req.flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' }, { status: 202, statusText: 'Accepted' });
      await starting;
      expect(service.isStarting('h1')).toBe(false);
      expect(service.startError('h1')).toBeNull();
      const row = state.rowsFor('day-1')[0];
      expect(row.targetSessionId).toBe('side-1');
      expect(row.runClaimedAt).toBeTruthy();
      expect(row.promptEdited).toBeUndefined();
      expect(row.agentName).toBe('Chief of Staff');
    });

    it('sends the matched Agent, and still no prompt', async () => {
      const starting = service.start(CARD, { agentId: 'writer', name: 'Writer' });
      const req = http.expectOne(`${URL}/run`);
      expect(req.request.body).toEqual({ agentId: 'writer' });
      req.flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' });
      await starting;
      expect(state.rowsFor('day-1')[0].agentName).toBe('Writer');
    });

    it('ignores a second press while the first is on its way', async () => {
      const first = service.start(CARD, { name: 'Chief of Staff' });
      const second = service.start(CARD, { name: 'Chief of Staff' });
      http.expectOne(`${URL}/run`).flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' });
      await Promise.all([first, second]);
    });

    it('puts the card back with the reason when it is refused, and clears the reason on the next try', async () => {
      const refusals: [number, string][] = [
        [422, 'Choose an Agent to run this task.'],
        [404, "You can't use that Agent. Choose another."],
        [500, "Couldn't start the task. Try again."],
      ];
      for (const [status, message] of refusals) {
        const starting = service.start(CARD, { name: 'Chief of Staff' });
        expect(service.startError('h1')).toBeNull();
        http.expectOne(`${URL}/run`).flush({ detail: 'x' }, { status, statusText: 'Refused' });
        await starting;
        expect(service.isStarting('h1')).toBe(false);
        expect(service.startError('h1')).toBe(message);
        expect(state.rowsFor('day-1')[0].runClaimedAt).toBeUndefined();
      }
      // Opening the sheet instead clears it too.
      const opening = service.editInstructions(CARD, { name: 'Chief of Staff' });
      expect(service.startError('h1')).toBeNull();
      http.expectOne(URL).flush({ ...CARD, request: PROMPT });
      await opening;
    });

    it('on a 409 re-reads the card, which already ran elsewhere, and says so', async () => {
      const starting = service.start(CARD, { name: 'Chief of Staff' });
      http.expectOne(`${URL}/run`).flush({ detail: 'x' }, { status: 409, statusText: 'Conflict' });
      await Promise.resolve();
      await Promise.resolve();
      http.expectOne(URL).flush({ ...CARD, status: 'running', targetSessionId: 'side-9', request: PROMPT, updatedAt: '2026-12-01T15:00:00Z' });
      await starting;
      expect(service.isStarting('h1')).toBe(false);
      expect(service.startError('h1')).toBeNull();
      expect(state.rowsFor('day-1')[0]).toMatchObject({ status: 'running', targetSessionId: 'side-9', request: '' });
      expect(toast.info).toHaveBeenCalledWith('This task already ran or was put away.');
    });

    it('sends a prompt only when one is given, and marks the card edited then', async () => {
      const starting = service.start(CARD, { name: 'Chief of Staff' }, 'Only the Monday one');
      const request = http.expectOne(`${URL}/run`);
      expect(request.request.body).toEqual({ prompt: 'Only the Monday one' });
      request.flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' }, { status: 202, statusText: 'Accepted' });
      await starting;
      expect(state.rowsFor('day-1')[0].promptEdited).toBe(true);
    });

    it('closes the sheet for the same card, so there is one way in flight', async () => {
      await openSheet();
      const starting = service.start(CARD, { name: 'Chief of Staff' });
      expect(service.sheetFor('day-1')).toBeNull();
      http.expectOne(`${URL}/run`).flush({ handoffId: 'h1', runId: 'r', targetSessionId: 'side-1' });
      await starting;
    });
  });

  describe('refreshThread', () => {
    const messages = (req: { url: string; params: { get(name: string): string | null } }) =>
      req.url === 'http://api/sessions/day-1/messages' && req.params.get('limit') === '1';

    it("re-reads the session's posts and task cards, and moves a card only forward", async () => {
      posts.hydrate('day-1', [OFFER]);
      const reading = service.refreshThread('day-1');
      const req = http.expectOne(messages);
      expect(req.request.method).toBe('GET');
      req.flush({
        messages: [],
        threadPosts: [OFFER, STARTED],
        handoffs: [
          { ...CARD, status: 'running', targetSessionId: 'side-1', updatedAt: '2026-12-01T15:00:00Z' },
          { ...CARD, handoffId: 'h2', title: 'A new card' },
        ],
      });
      await reading;
      expect(posts.postsFor('day-1').map(p => p.postId)).toEqual(['p-offer', 'p-started']);
      expect(state.rowsFor('day-1').map(r => [r.handoffId, r.status])).toEqual([
        ['h1', 'running'],
        ['h2', 'open'],
      ]);

      // An older copy of a card never moves it back.
      const again = service.refreshThread('day-1');
      http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER, STARTED], handoffs: [CARD] });
      await again;
      expect(state.rowsFor('day-1')[0].status).toBe('running');
    });

    it('makes no request when the post it waits for is already here', async () => {
      posts.hydrate('day-1', [OFFER, STARTED]);
      await service.refreshThread('day-1', { taskId: 'h1', kind: 'task_started' });
      http.expectNone(messages);
    });

    it('shares one read between cards that ask together', async () => {
      const both = Promise.all([service.refreshThread('day-1'), service.refreshThread('day-1')]);
      http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER], handoffs: [] });
      await both;
    });

    it('reads again a little later when the post it waits for is not written yet, then stops', async () => {
      vi.useFakeTimers();
      try {
        posts.hydrate('day-1', [OFFER, STARTED]);
        const reading = service.refreshThread('day-1', { taskId: 'h1', kind: 'task_result' });
        http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER, STARTED], handoffs: [] });
        await vi.advanceTimersByTimeAsync(0);
        http.expectNone(messages);
        await vi.advanceTimersByTimeAsync(4_000);
        http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER, STARTED, RESULT], handoffs: [] });
        await vi.advanceTimersByTimeAsync(0);
        await reading;
        expect(posts.postsFor('day-1').map(p => p.postId)).toEqual(['p-offer', 'p-started', 'p-result']);
        await vi.advanceTimersByTimeAsync(10_000);
        http.expectNone(messages);
      } finally {
        vi.useRealTimers();
      }
    });

    it('gives up after three reads when the post never comes', async () => {
      vi.useFakeTimers();
      try {
        const reading = service.refreshThread('day-1', { taskId: 'h1', kind: 'task_started' });
        for (let attempt = 0; attempt < 3; attempt += 1) {
          http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER], handoffs: [] });
          await vi.advanceTimersByTimeAsync(4_000);
        }
        await reading;
        await vi.advanceTimersByTimeAsync(20_000);
        http.expectNone(messages);
      } finally {
        vi.useRealTimers();
      }
    });

    it("waits longer for an outcome, and stops once the thread has moved to a new day", async () => {
      const threads = TestBed.inject(ThreadsService);
      const current = vi.spyOn(threads, 'threadForSession').mockReturnValue({ scope: 's', title: 'T', currentSessionId: 'day-1', day: '2026-12-01' });
      const refresh = vi.spyOn(threads, 'refresh');
      vi.useFakeTimers();
      try {
        const reading = service.refreshThread('day-1', { taskId: 'h1', kind: 'task_result' });
        for (let attempt = 0; attempt < 5; attempt += 1) {
          http.expectOne(messages).flush({ messages: [], threadPosts: [OFFER, STARTED], handoffs: [] });
          if (attempt === 4) current.mockReturnValue(null);
          await vi.advanceTimersByTimeAsync(4_000);
        }
        await reading;
        http.expectNone(messages);
        expect(refresh).toHaveBeenCalledTimes(5);
      } finally {
        vi.useRealTimers();
      }
    });

    it('changes nothing when the read fails or brings no posts', async () => {
      posts.hydrate('day-1', [OFFER]);
      let reading = service.refreshThread('day-1', { taskId: 'h1', kind: 'task_started' });
      http.expectOne(messages).flush({ detail: 'x' }, { status: 500, statusText: 'Server Error' });
      await reading;
      expect(posts.postsFor('day-1').map(p => p.postId)).toEqual(['p-offer']);

      reading = service.refreshThread('day-1');
      http.expectOne(messages).flush({ messages: [], threadPosts: [] });
      await reading;
      expect(posts.postsFor('day-1').map(p => p.postId)).toEqual(['p-offer']);
      expect(state.rowsFor('day-1')).toHaveLength(1);
    });
  });
});
