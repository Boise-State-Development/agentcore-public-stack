import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { SUPPRESS_ERROR_TOAST } from '../../auth/error.interceptor';
import { ConfigService } from '../config.service';
import { WorkflowWrite, WorkflowsApiService } from './workflows-api.service';

const REF = { skillId: 'SKL-1', name: 'proposal-review' };
const BODY: WorkflowWrite = { title: 'Review', files: 'any', steps: [], result: { mode: 'card' }, expectedVersion: 3 };

describe('WorkflowsApiService, the designer’s calls (PR-D.3)', () => {
  let http: HttpTestingController;
  let service: WorkflowsApiService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    TestBed.inject(ConfigService).appApiUrl.set('/api');
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(WorkflowsApiService);
  });

  afterEach(() => http.verify());

  it('maps a stale save’s 409 to a conflict carrying what is stored now, with no global toast', async () => {
    const saving = service.write(REF, BODY);
    const req = http.expectOne('/api/workflows/SKL-1/proposal-review');
    expect(req.request.method).toBe('PUT');
    expect(req.request.body.expectedVersion).toBe(3);
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    const stored = { workflow: { version: 4 }, sheet: { startable: true, blockers: [] } };
    req.flush({ detail: 'changed', code: 'version_conflict', document: stored }, { status: 409, statusText: 'Conflict' });

    expect(await saving).toEqual({
      ok: false,
      conflict: true,
      message: 'This workflow changed somewhere else since you opened it.',
      document: stored,
    });
  });

  it('maps a save against a deleted workflow to a conflict with no document', async () => {
    const saving = service.write(REF, BODY);
    http
      .expectOne('/api/workflows/SKL-1/proposal-review')
      .flush({ detail: 'gone', code: 'workflow_deleted', document: null }, { status: 409, statusText: 'Conflict' });
    expect(await saving).toMatchObject({ ok: false, conflict: true, document: null, message: 'This workflow was deleted somewhere else.' });
  });

  it('reports any other refusal in the server’s words', async () => {
    const saving = service.write(REF, BODY);
    http.expectOne('/api/workflows/SKL-1/proposal-review').flush({ detail: 'a step reads itself' }, { status: 400, statusText: 'Bad Request' });
    expect(await saving).toEqual({ ok: false, conflict: false, message: 'a step reads itself' });
  });

  it('deletes a workflow, with keepalive only when asked, so a delete sent as the tab closes outlives it', async () => {
    const plain = service.remove(REF);
    const first = http.expectOne('/api/workflows/SKL-1/proposal-review');
    expect(first.request.method).toBe('DELETE');
    expect(first.request.keepalive).toBe(false);
    first.flush(null, { status: 204, statusText: 'No Content' });
    await plain;

    const closing = service.remove(REF, { keepalive: true });
    const second = http.expectOne('/api/workflows/SKL-1/proposal-review');
    expect(second.request.keepalive).toBe(true);
    second.flush(null, { status: 204, statusText: 'No Content' });
    await closing;
  });

  it('validates the draft without its expected version, so a preview never conflicts', () => {
    void service.validate(REF, BODY);
    const req = http.expectOne('/api/workflows/SKL-1/proposal-review?validate=true');
    expect('expectedVersion' in req.request.body).toBe(false);
    req.flush({});
  });

  it('opens a file that no longer parses as a message, not an exception', async () => {
    const reading = service.read(REF);
    http
      .expectOne('/api/workflows/SKL-1/proposal-review')
      .flush({ detail: 'a step reads itself', markdown: '…' }, { status: 400, statusText: 'Bad Request' });
    expect(await reading).toEqual({ ok: false, message: 'a step reads itself' });
  });

  it('lists quietly, the caller’s own first', async () => {
    const listing = service.listQuietly();
    const req = http.expectOne('/api/workflows');
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    req.flush({ workflows: [{ name: 'b', isOwned: false }, { name: 'a', isOwned: true }] });
    expect((await listing).map((w) => w.name)).toEqual(['a', 'b']);
  });

  it('leaves D.2’s own calls on the global toast', () => {
    void service.list();
    const req = http.expectOne('/api/workflows');
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(false);
    req.flush({ workflows: [] });
  });
});

describe('WorkflowsApiService, the kept list', () => {
  let http: HttpTestingController;
  let service: WorkflowsApiService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    TestBed.inject(ConfigService).appApiUrl.set('/api');
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(WorkflowsApiService);
  });

  afterEach(() => http.verify());

  async function flushList(names: string[]): Promise<void> {
    TestBed.tick();
    await Promise.resolve();
    http.expectOne('/api/workflows').flush({ workflows: names.map((name) => ({ skillId: 'SKL-1', name, isOwned: true })) });
    await new Promise((resolve) => setTimeout(resolve));
  }

  it('fetches nothing until a page opens the list, and a write before then refreshes nothing', async () => {
    TestBed.tick();
    expect(service.workflows.status()).toBe('idle');
    const removing = service.remove(REF);
    http.expectOne('/api/workflows/SKL-1/proposal-review').flush(null);
    await removing;
    TestBed.tick();
    http.expectNone('/api/workflows');
  });

  it('keeps the list it has while a second open refreshes it', async () => {
    service.openList();
    await flushList(['a']);
    expect((service.workflows.value() ?? []).map((w) => w.name)).toEqual(['a']);

    service.openList();
    TestBed.tick();
    expect(service.workflows.status()).toBe('reloading');
    expect(service.workflows.hasValue()).toBe(true);
    await flushList(['a', 'b']);
    expect((service.workflows.value() ?? []).map((w) => w.name)).toEqual(['a', 'b']);
  });

  it('drops a deleted workflow from the shown list at once, then refreshes it', async () => {
    service.openList();
    await flushList(['proposal-review', 'other']);

    const removing = service.remove(REF);
    http.expectOne('/api/workflows/SKL-1/proposal-review').flush(null);
    await removing;
    expect((service.workflows.value() ?? []).map((w) => w.name)).toEqual(['other']);
    await flushList(['other']);
  });

  it('refreshes the list after a create, a save and a stale save', async () => {
    service.openList();
    await flushList([]);

    const creating = service.create({ title: 'Review' });
    http.expectOne('/api/workflows').flush({ workflow: { skillId: 'SKL-1', name: 'proposal-review' } });
    await creating;
    await flushList(['proposal-review']);

    const saving = service.write(REF, BODY);
    http.expectOne('/api/workflows/SKL-1/proposal-review').flush({ workflow: { skillId: 'SKL-1', name: 'proposal-review' } });
    await saving;
    await flushList(['proposal-review']);

    const stale = service.write(REF, BODY);
    http
      .expectOne('/api/workflows/SKL-1/proposal-review')
      .flush({ code: 'workflow_deleted', document: null }, { status: 409, statusText: 'Conflict' });
    await stale;
    await flushList([]);
  });
});

describe('WorkflowsApiService, sharing (§11.1)', () => {
  let http: HttpTestingController;
  let service: WorkflowsApiService;
  const SHARES = { skillId: 'SKL-1', name: 'proposal-review', sharedWith: [{ email: 'pat@example.com', permission: 'editor' }], canManage: true };

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    TestBed.inject(ConfigService).appApiUrl.set('/api');
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(WorkflowsApiService);
  });

  afterEach(() => http.verify());

  it('reads, adds, changes and removes shares on the workflow’s own path, with no global toast', async () => {
    const url = '/api/workflows/SKL-1/proposal-review/shares';

    const listing = service.listShares(REF);
    const list = http.expectOne(url);
    expect(list.request.method).toBe('GET');
    expect(list.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    list.flush(SHARES);
    expect(await listing).toEqual(SHARES);

    const adding = service.share(REF, ['pat@example.com'], 'editor');
    const add = http.expectOne(url);
    expect(add.request.method).toBe('POST');
    expect(add.request.body).toEqual({ emails: ['pat@example.com'], permission: 'editor' });
    add.flush(SHARES);
    await adding;

    const changing = service.updateShare(REF, 'pat@example.com', 'viewer');
    const change = http.expectOne(url);
    expect(change.request.method).toBe('PATCH');
    expect(change.request.body).toEqual({ email: 'pat@example.com', permission: 'viewer' });
    change.flush(SHARES);
    await changing;

    const removing = service.unshare(REF, ['pat@example.com']);
    const remove = http.expectOne(url);
    expect(remove.request.method).toBe('DELETE');
    expect(remove.request.body).toEqual({ emails: ['pat@example.com'] });
    remove.flush({ ...SHARES, sharedWith: [] });
    expect((await removing).sharedWith).toEqual([]);
  });

  it('sends the ticked Agents with the people, and shares Agents with everyone on its own path', async () => {
    const url = '/api/workflows/SKL-1/proposal-review/shares';

    const adding = service.share(REF, ['pat@example.com'], 'viewer', ['AST-1']);
    const add = http.expectOne(url);
    expect(add.request.body).toEqual({ emails: ['pat@example.com'], permission: 'viewer', agentIds: ['AST-1'] });
    add.flush(SHARES);
    await adding;

    const backfilling = service.shareAgents(REF, ['AST-1']);
    const backfill = http.expectOne(`${url}/agents`);
    expect(backfill.request.method).toBe('POST');
    expect(backfill.request.body).toEqual({ agentIds: ['AST-1'] });
    expect(backfill.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    backfill.flush(SHARES);
    await backfilling;
  });
});
