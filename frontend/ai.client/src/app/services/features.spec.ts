import { describe, it, expect, beforeEach } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Route } from '@angular/router';
import { FEATURES } from './features';
import { environment } from '../../environments/environment';
import { routes } from '../app.routes';

describe('FEATURES', () => {
  beforeEach(() => TestBed.resetTestingModule());

  it('is this build’s environment switches', () => {
    expect(TestBed.inject(FEATURES)).toBe(environment.features);
  });

  it('keeps local development opt-in: in-development features start off', () => {
    // environment.ts is what `ng serve` builds. A developer turns a feature on there
    // (and its backend *_ENABLED) by choice; see CLAUDE.md "Feature flags".
    expect(environment.features.sessionPrewarm).toBe(false);
    expect(environment.features.sessionPrewarmPrepare).toBe(false);
    expect(environment.features.attachmentKb).toBe(false);
    expect(environment.features.skillBundleImport).toBe(false);
    expect(environment.features.quotaRequests).toBe(false);
    expect(environment.features.projectFileReadiness).toBe(false);
    expect(environment.features.awsLimits).toBe(false);
    expect(environment.features.personalAssistants).toBe(false);
    expect(environment.features.organizeLists).toBe(false);
    expect(environment.features.knowledgeBaseMode).toBe(false);
    expect(environment.features.releaseLedger).toBe(false);
    expect(environment.features.proactiveRuns).toBe(false);
  });

  it('turns finished features on locally, matching their default-on backend switches', () => {
    expect(environment.features.projects).toBe(true);
    expect(environment.features.userGrants).toBe(true);
    expect(environment.features.clientTurnTiming).toBe(true);
    expect(environment.features.largeDocumentAttachments).toBe(true);
    expect(environment.features.folderAttachments).toBe(true);
    expect(environment.features.folderSync).toBe(true);
    expect(environment.features.sessionRewind).toBe(true);
    expect(environment.features.sessionFork).toBe(true);
    expect(environment.features.sourceProvenance).toBe(true);
    expect(environment.features.documentExtract).toBe(true);
    expect(environment.features.fieldSetAuthoring).toBe(true);
  });
});

describe('/projects routes follow the Projects switch', () => {
  // Every page under `projects/:id` is a child of that one guarded route (projects.routes.ts).
  const projectRoutes = routes.filter(r => r.path?.startsWith('projects'));

  function matches(route: Route, projects: boolean): boolean {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [{ provide: FEATURES, useValue: { projects } }] });
    return (route.canMatch ?? []).every(guard =>
      TestBed.runInInjectionContext(() => (guard as () => boolean)()),
    );
  }

  it('covers every /projects route', () => {
    expect(projectRoutes.map(r => r.path)).toEqual(['projects/:id', 'projects']);
    for (const route of projectRoutes) expect(route.canMatch?.length).toBeGreaterThan(0);
  });

  it('matches only when Projects are on', () => {
    for (const route of projectRoutes) {
      expect(matches(route, true)).toBe(true);
      expect(matches(route, false)).toBe(false);
    }
  });
});

describe('a schedule’s page follows the quiet-watcher switch', () => {
  const route = routes.find(r => r.path === 'schedules/:scheduleId')!;

  function matches(proactiveRuns: boolean): boolean {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [{ provide: FEATURES, useValue: { proactiveRuns } }] });
    return (route.canMatch ?? []).every(guard =>
      TestBed.runInInjectionContext(() => (guard as () => boolean)()),
    );
  }

  it('is guarded, and matches only while quiet watchers are on', () => {
    expect(route.canMatch?.length).toBeGreaterThan(0);
    expect(matches(true)).toBe(true);
    expect(matches(false)).toBe(false);
  });

  it('leaves the form’s routes unguarded', () => {
    for (const path of ['schedules/new', 'schedules/:scheduleId/edit', 'schedules']) {
      expect(routes.find(r => r.path === path)?.canMatch).toBeUndefined();
    }
  });
});
