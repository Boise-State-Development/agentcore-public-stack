import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { signal } from '@angular/core';
import { PersonalAssistantsAdminService } from './personal-assistants-admin.service';
import { ConfigService } from '../../../services/config.service';
import { emptyContent } from '../models/blueprint.model';

const BASE = 'http://localhost:8000/admin/personal-assistants';
const EMPTY_LIST = { blueprints: [], assignments: [] };

describe('PersonalAssistantsAdminService', () => {
  let service: PersonalAssistantsAdminService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
      ],
    });
    service = TestBed.inject(PersonalAssistantsAdminService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.match(() => true).forEach(req => {
      if (!req.cancelled) req.flush(EMPTY_LIST);
    });
    TestBed.resetTestingModule();
  });

  it('asks for nothing until a page wants the list (the route 404s while the flag is off)', async () => {
    TestBed.tick();
    http.expectNone(BASE);

    service.ensureLoaded();
    await vi.waitFor(() => http.expectOne(BASE).flush(EMPTY_LIST));
    await vi.waitFor(() => expect(service.list.hasValue()).toBe(true));
  });

  it('refreshes the loaded list after a write, keeping the shown copy', async () => {
    service.ensureLoaded();
    await vi.waitFor(() => http.expectOne(BASE).flush(EMPTY_LIST));
    await vi.waitFor(() => expect(service.list.hasValue()).toBe(true));

    const created = service.create({ ...emptyContent(), name: 'Assistant' });
    const post = http.expectOne(req => req.method === 'POST' && req.url === BASE);
    expect(post.request.body.name).toBe('Assistant');
    post.flush({ blueprint: { blueprintId: 'bp-0123456789ab' } });
    await created;

    await vi.waitFor(() => http.expectOne(req => req.method === 'GET' && req.url === BASE).flush(EMPTY_LIST));
    expect(service.list.hasValue()).toBe(true);
  });

  it('skips the refresh when the list was never loaded', async () => {
    const saved = service.saveDraft('bp-0123456789ab', emptyContent());
    http.expectOne(`${BASE}/bp-0123456789ab`).flush({});
    await saved;
    TestBed.tick();
    http.expectNone(BASE);
  });

  it('publishes and assigns through their own routes', async () => {
    const published = service.publish('bp-0123456789ab');
    http.expectOne(req => req.method === 'POST' && req.url === `${BASE}/bp-0123456789ab/publish`).flush({});
    await published;

    const roles = service.setRoles('bp-0123456789ab', ['faculty', 'staff']);
    const put = http.expectOne(req => req.method === 'PUT' && req.url === `${BASE}/bp-0123456789ab/roles`);
    expect(put.request.body).toEqual({ roleIds: ['faculty', 'staff'] });
    put.flush({});
    await roles;
  });
});
