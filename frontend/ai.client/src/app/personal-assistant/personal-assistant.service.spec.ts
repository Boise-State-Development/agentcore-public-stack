import { afterEach, describe, expect, it, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { FEATURES } from '../services/features';
import { ThreadsService } from '../threads/threads.service';
import { AssistantState } from './personal-assistant.models';
import { PersonalAssistantError, PersonalAssistantService } from './personal-assistant.service';

const URL = 'http://localhost:8000/assistant';

const OFFER: AssistantState = {
  offer: {
    blueprintId: 'bp-1',
    version: 3,
    name: 'Chief of staff',
    emoji: '',
    description: 'A morning brief and check-ins.',
    aboutPrompt: 'What do you do?',
    requiredTools: [],
    recommendedTools: [],
    forbiddenTools: [],
  },
};

const MINE: AssistantState = {
  assistant: {
    assistantId: 'pa-1',
    blueprintId: 'bp-1',
    blueprintVersion: 3,
    name: 'Chief of staff',
    emoji: '',
    description: '',
    aboutUser: '',
    sources: [],
    requiredTools: [],
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z',
    personalSpaceId: 'space-1',
  },
  schedules: [],
  missingSchedules: [],
};

describe('PersonalAssistantService', () => {
  let http: HttpTestingController;

  function setup(personalAssistants = true): PersonalAssistantService {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { personalAssistants } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    return TestBed.inject(PersonalAssistantService);
  }

  afterEach(() => http.verify());

  it('requests nothing while the feature is off', async () => {
    const service = setup(false);
    expect(await service.load()).toBeNull();
    http.expectNone(URL);
  });

  it('loads the offer quietly, without the global toast', async () => {
    const service = setup();
    const loading = service.load();
    const req = http.expectOne(URL);
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    req.flush(OFFER);
    await loading;
    expect(service.offer()?.name).toBe('Chief of staff');
    expect(service.assistant()).toBeNull();
  });

  it('reads a 404 (the backend flag off) as nothing offered', async () => {
    const service = setup();
    const loading = service.load();
    http.expectOne(URL).flush({ detail: 'Not found' }, { status: 404, statusText: 'Not Found' });
    expect(await loading).toEqual({});
    expect(service.offer()).toBeNull();
  });

  it('loads once for every caller of ensureLoaded', async () => {
    const service = setup();
    const first = service.ensureLoaded();
    const second = service.ensureLoaded();
    http.expectOne(URL).flush(OFFER);
    await Promise.all([first, second]);
    await service.ensureLoaded();
    http.expectNone(URL);
  });

  it('hides the offer once the user has an assistant', async () => {
    const service = setup();
    const setUp = service.setUp({ blueprintId: 'bp-1', aboutUser: '', sources: [], timezone: 'UTC' });
    const req = http.expectOne(URL);
    expect(req.request.method).toBe('POST');
    req.flush({ ...MINE, offer: OFFER.offer });
    await setUp;
    expect(service.assistant()?.assistantId).toBe('pa-1');
    expect(service.offer()).toBeNull();
  });

  it('carries the server sentence on a refusal', async () => {
    const service = setup();
    const setUp = service.setUp({ blueprintId: 'bp-1', aboutUser: '', sources: ['mail'], timezone: 'UTC' });
    http.expectOne(URL).flush({ detail: 'Your assistant can’t use mail.' }, { status: 400, statusText: 'Bad Request' });
    await expect(setUp).rejects.toEqual(new PersonalAssistantError(400, 'Your assistant can’t use mail.'));
  });

  it('refreshes the threads after a rename, since the thread goes by its name', async () => {
    const service = setup();
    const refresh = vi.spyOn(TestBed.inject(ThreadsService), 'refresh').mockImplementation(() => undefined);
    const about = service.update({ aboutUser: 'Staff' });
    http.expectOne(URL).flush(MINE);
    await about;
    expect(refresh).not.toHaveBeenCalled();
    const renamed = service.update({ name: 'Robin' });
    http.expectOne(URL).flush(MINE);
    await renamed;
    expect(refresh).toHaveBeenCalledOnce();
  });

  it('carries the open loops a sources change would leave unchecked', async () => {
    const service = setup();
    const saving = service.update({ sources: [] });
    const loop = { id: 'loop-1', text: 'Reply to the budget email', source: 'gmail' };
    http
      .expectOne(URL)
      .flush(
        { detail: '1 open loop depends on gmail.', code: 'open_loops', openLoops: [loop, { id: 'bad' }] },
        { status: 409, statusText: 'Conflict' },
      );
    await expect(saving).rejects.toEqual(new PersonalAssistantError(409, '1 open loop depends on gmail.', [loop]));
  });

  it('adds a schedule back with the browser zone and only the hour it was given', async () => {
    const service = setup();
    const adding = service.addSchedule('s-0000000b', 'America/Boise');
    const req = http.expectOne(`${URL}/schedules`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ blueprintScheduleId: 's-0000000b', timezone: 'America/Boise' });
    req.flush(MINE);
    await adding;
  });

  it('keeps the adoption notice through a save until it is dismissed', async () => {
    const service = setup();
    const loading = service.load();
    http.expectOne(URL).flush({ ...MINE, notice: { fromVersion: 2, toVersion: 3, removedSources: ['mail'] } });
    await loading;
    const saving = service.update({ name: 'Mine' });
    http.expectOne(URL).flush(MINE);
    await saving;
    expect(service.state()?.notice?.removedSources).toEqual(['mail']);
    service.dismissNotice();
    expect(service.state()?.notice).toBeNull();
  });

  it('turns scheduled runs on and remembers it', async () => {
    const service = setup();
    const loading = service.load();
    http.expectOne(URL).flush({ ...MINE, scheduledRunsEnabled: false });
    await loading;
    const enabling = service.enableScheduledRuns();
    const req = http.expectOne('http://localhost:8000/runs/grant');
    expect(req.request.method).toBe('POST');
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    req.flush({ enabled: true });
    await enabling;
    expect(service.state()?.scheduledRunsEnabled).toBe(true);
  });

  it('leaves scheduled runs as they were when the grant is refused', async () => {
    const service = setup();
    const loading = service.load();
    http.expectOne(URL).flush({ ...MINE, scheduledRunsEnabled: false });
    await loading;
    const enabling = service.enableScheduledRuns();
    http.expectOne('http://localhost:8000/runs/grant').flush({ detail: 'Sign in again.' }, { status: 401, statusText: 'Unauthorized' });
    await expect(enabling).rejects.toBeInstanceOf(PersonalAssistantError);
    expect(service.state()?.scheduledRunsEnabled).toBe(false);
  });

  it('exports the memory space as a zip', async () => {
    const service = setup();
    const exporting = service.exportMemory('space-1');
    const req = http.expectOne('http://localhost:8000/memory/spaces/space-1/export');
    expect(req.request.responseType).toBe('blob');
    req.flush(new Blob(['zip']));
    expect(await exporting).toBeInstanceOf(Blob);
  });

  it('re-reads the offer after a delete', async () => {
    const service = setup();
    const removing = service.remove();
    const del = http.expectOne(URL);
    expect(del.request.method).toBe('DELETE');
    del.flush(null, { status: 204, statusText: 'No Content' });
    await new Promise(resolve => setTimeout(resolve));
    http.expectOne(URL).flush(OFFER);
    await removing;
    expect(service.assistant()).toBeNull();
    expect(service.offer()?.blueprintId).toBe('bp-1');
  });
});
