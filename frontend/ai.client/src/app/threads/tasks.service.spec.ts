import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigService } from '../services/config.service';
import { FEATURES } from '../services/features';
import { ToastService } from '../services/toast/toast.service';
import { DockedPaneService } from '../session/services/docked-pane/docked-pane.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { TaskCardsService } from './task-cards.service';
import { TasksService } from './tasks.service';

const TASK: HandoffView = {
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
const URL = 'http://api/tasks';

describe('TasksService', () => {
  let service: TasksService;
  let http: HttpTestingController;
  let state: HandoffStateService;
  const toast = { info: vi.fn(), error: vi.fn() };
  const refreshThread = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    TestBed.resetTestingModule();
    [toast.info, toast.error, refreshThread].forEach(fn => fn.mockClear());
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: () => 'http://api' } },
        { provide: ToastService, useValue: toast },
        { provide: FEATURES, useValue: { standingThreads: true, handoffs: true } },
        { provide: TaskCardsService, useValue: { refreshThread } },
      ],
    });
    service = TestBed.inject(TasksService);
    http = TestBed.inject(HttpTestingController);
    state = TestBed.inject(HandoffStateService);
  });

  afterEach(() => http.verify());

  async function load(...tasks: HandoffView[]) {
    const reading = service.refresh();
    http.expectOne(URL).flush({ tasks });
    await reading;
  }

  const ids = () => service.tasks()?.map(task => task.handoffId);

  it("re-reads a task's thread when it stops working, and only then", async () => {
    const running: HandoffView = { ...TASK, status: 'running', targetSessionId: 'side-1', runClaimedAt: new Date().toISOString(), updatedAt: new Date().toISOString() };
    await load({ ...running, handoffId: 'h1' }, { ...running, handoffId: 'h2' }, { ...running, handoffId: 'h3' });
    expect(refreshThread).not.toHaveBeenCalled();
    const settled = [{ ...running, handoffId: 'h1', status: 'done' as const }, { ...running, handoffId: 'h2', status: 'needs_input' as const }, { ...running, handoffId: 'h3' }];
    await load(...settled);
    expect(refreshThread.mock.calls).toEqual([
      ['day-1', { taskId: 'h1', kind: 'task_result' }],
      ['day-1', { taskId: 'h2', kind: 'waiting' }],
    ]);
    await load(...settled);
    expect(refreshThread).toHaveBeenCalledTimes(2);
  });

  it('takes the docked rail, and is closed when another pane takes it', () => {
    service.open();
    expect(service.isOpen()).toBe(true);
    TestBed.inject(DockedPaneService).claim('artifact');
    expect(service.isOpen()).toBe(false);
  });

  it('opens by default until the user closes it, and never over another pane', () => {
    expect(service.opensByDefault()).toBe(true);
    TestBed.inject(DockedPaneService).claim('artifact');
    expect(service.opensByDefault()).toBe(false);
    service.open();
    service.hide();
    expect(service.opensByDefault()).toBe(true);
    service.open();
    service.close();
    expect(service.opensByDefault()).toBe(false);
    service.open();
    service.hide();
    expect(service.opensByDefault()).toBe(true);
  });

  it('opens the panel on one task, and goes back to the list when that task is deleted', async () => {
    await load(TASK);
    service.openTask({ taskId: 'h1' });
    expect(service.isOpen()).toBe(true);
    const removing = service.remove(TASK);
    http.expectOne(`${URL}/h1`).flush(null, { status: 404, statusText: 'Gone' });
    await removing;
    expect(service.opened()).toBeNull();
  });

  it('reads the list once for calls made together, and keeps it when a later read fails', async () => {
    const both = Promise.all([service.refresh(), service.refresh()]);
    http.expectOne(URL).flush({ tasks: [TASK] });
    await both;
    const again = service.refresh();
    http.expectOne(URL).flush(null, { status: 503, statusText: 'Down' });
    await again;
    expect(ids()).toEqual(['h1']);
    expect(service.loadFailed()).toBe(true);
  });

  it('adds a task to the thread, and re-reads the thread for its first post', async () => {
    await load(TASK);
    const adding = service.add('  Book a room  ', 'ast-cos');
    const request = http.expectOne(URL);
    expect(request.request.body).toEqual({ prompt: 'Book a room', scope: 'ast-cos' });
    request.flush({ ...TASK, handoffId: 'h2', status: 'open', runClaimedAt: 'now' });
    expect(await adding).toBe(true);
    expect(ids()).toEqual(['h2', 'h1']);
    expect(refreshThread).toHaveBeenCalledWith('day-1', { taskId: 'h2', kind: 'task_started' });
  });

  it('says why a task was refused, and adds nothing', async () => {
    const adding = service.add('Book a room', 'default');
    http.expectOne(URL).flush(null, { status: 422, statusText: 'No agent' });
    expect(await adding).toBe(false);
    expect(service.addError()).toContain('Choose an Agent');
    expect(service.tasks()).toBeNull();
  });

  it('marks a task done at once, and puts it back when app-api refuses', async () => {
    await load(TASK);
    const marking = service.markDone(TASK);
    expect(service.tasks()?.[0].resolvedAt).toBeTruthy();
    http.expectOne(`${URL}/h1/done`).flush(null, { status: 503, statusText: 'Down' });
    await marking;
    expect(service.tasks()?.[0].resolvedAt).toBeUndefined();
    expect(toast.error).toHaveBeenCalled();
  });

  it("reads the list again when the task moved, instead of calling it the user's failure", async () => {
    await load(TASK);
    const marking = service.markDone(TASK);
    http.expectOne(`${URL}/h1/done`).flush(null, { status: 409, statusText: 'Working' });
    await vi.waitFor(() => http.expectOne(URL).flush({ tasks: [{ ...TASK, status: 'running' }] }));
    await marking;
    expect(service.tasks()?.[0].status).toBe('running');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('reopens a suggestion that was marked done as an open one', async () => {
    const done: HandoffView = { ...TASK, status: 'dismissed', resolvedAt: '2026-12-02T00:00:00Z', expiresAt: '2026-12-01T00:00:00Z' };
    await load(done);
    const reopening = service.reopen(done);
    expect(service.tasks()?.[0]).toMatchObject({ status: 'open', expiresAt: undefined });
    http.expectOne(`${URL}/h1/reopen`).flush(TASK);
    await reopening;
    expect(service.tasks()?.[0]).toEqual(TASK);
  });

  it("deletes a suggestion and puts its card away in the open thread, but never adds a card to one that isn't open", async () => {
    state.upsertRow(TASK);
    const elsewhere = { ...TASK, handoffId: 'h2', sessionId: 'day-0' };
    await load(TASK, elsewhere);
    for (const task of [TASK, elsewhere]) {
      const removing = service.remove(task);
      http.expectOne(`${URL}/${task.handoffId}`).flush(null);
      await removing;
    }
    expect(ids()).toEqual([]);
    expect(state.rowsFor('day-1')[0].status).toBe('dismissed');
    expect(state.rowsFor('day-0')).toEqual([]);
  });

  it('throws away a read that began before a change made here', async () => {
    await load(TASK);
    const reading = service.refresh();
    const stale = http.expectOne(URL);
    const removing = service.remove(TASK);
    http.expectOne(`${URL}/h1`).flush(null);
    await removing;
    stale.flush({ tasks: [TASK] });
    await reading;
    expect(ids()).toEqual([]);
  });
});
