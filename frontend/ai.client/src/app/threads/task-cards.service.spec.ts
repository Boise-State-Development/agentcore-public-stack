import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigService } from '../services/config.service';
import { ToastService } from '../services/toast/toast.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { TaskCardsService } from './task-cards.service';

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

describe('TaskCardsService', () => {
  let service: TaskCardsService;
  let http: HttpTestingController;
  let state: HandoffStateService;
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
    state.upsertRow(CARD);
  });

  afterEach(() => http.verify());

  async function openSheet(agent = { name: 'Chief of Staff' }) {
    const opening = service.approve(CARD, agent);
    expect(service.sheetFor('day-1')?.phase).toBe('loading');
    http.expectOne(URL).flush({ ...CARD, request: PROMPT });
    await opening;
  }

  it("Approve reads the card's full prompt into the sheet, and keeps it out of the thread's copy", async () => {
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
});
