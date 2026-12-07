/**
 * The admin console's scope wiring holds together.
 *
 * SPA counterpart to `tests/architecture/test_admin_scope_coverage.py`. Two
 * silent failures this exists to catch:
 *
 *  1. An admin page added without `data.scope` — the guard denies it, so the
 *     page becomes unreachable for *everyone* including full admins, with no
 *     error anywhere.
 *  2. A nav entry whose scope disagrees with its route's scope — the link shows
 *     for someone the guard will bounce, which reads as a broken console.
 */
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, Routes, Route } from '@angular/router';
import { signal } from '@angular/core';
import { describe, it, expect, afterEach, vi } from 'vitest';

import { adminRoutes } from './admin.routes';
import { AdminNav } from './admin-nav';
import { AdminMarketplaceService } from './marketplace/services/admin-marketplace.service';
import { QuotaRequestsAdminService } from './quota-requests/services/quota-requests-admin.service';
import { FEATURES } from '../services/features';
import { environment } from '../../environments/environment';
import { UserService } from '../auth/user.service';
import { ADMIN_SCOPE_IDS } from './admin-scope.model';
import { adminScopeGuard } from '../auth/admin-scope.guard';

/**
 * Routes that legitimately carry no scope: pure redirects (which resolve to a
 * guarded target) and the landing route (which has its own guard and always
 * redirects).
 */
function isExempt(route: Route): boolean {
  return route.redirectTo !== undefined || route.path === '';
}

function scopedRoutes(routes: Routes): Route[] {
  return routes.filter(r => !isExempt(r));
}

describe('admin route scope wiring', () => {
  it('gives every non-redirect admin route a scope and the scope guard', () => {
    const unguarded: string[] = [];

    for (const route of scopedRoutes(adminRoutes)) {
      const scope = route.data?.['scope'];
      const guarded = route.canActivate?.includes(adminScopeGuard);
      if (!scope || !guarded) {
        unguarded.push(
          `${route.path} (scope: ${scope ?? 'MISSING'}, guard: ${guarded ? 'yes' : 'MISSING'})`
        );
      }
    }

    expect(unguarded).toEqual([]);
  });

  it('only uses scopes that exist in the registry', () => {
    for (const route of scopedRoutes(adminRoutes)) {
      expect(ADMIN_SCOPE_IDS).toContain(route.data?.['scope']);
    }
  });

  it('guards the landing route instead of statically redirecting', () => {
    const landing = adminRoutes.find(r => r.path === '');

    expect(landing).toBeDefined();
    // A static redirectTo would send a delegated admin to a page they cannot
    // open; the guard resolves the first area they can reach.
    expect(landing?.redirectTo).toBeUndefined();
    expect(landing?.canActivate?.length).toBe(1);
  });
});

describe('admin nav scope wiring', () => {
  let userService: { hasAdminScope: ReturnType<typeof vi.fn>; canAccessAdmin: () => boolean };

  // Quota requests on by default here, so the scope-agreement test covers its entry too.
  function buildNav(
    hasScope: (scope: string) => boolean,
    quotaRequests = true,
    awsLimits = true,
    personalAssistants = true,
  ) {
    TestBed.resetTestingModule();
    userService = {
      hasAdminScope: vi.fn().mockImplementation(hasScope),
      canAccessAdmin: () => true,
    };

    TestBed.configureTestingModule({
      providers: [
        // A real router: the nav's template uses routerLink, which needs
        // more than a Router stub once the component actually renders.
        provideRouter([]),
        { provide: UserService, useValue: userService },
        {
          provide: AdminMarketplaceService,
          useValue: {
            pendingCount: signal(0),
            openReportCount: signal(0),
            refreshQueueCounts: vi.fn().mockResolvedValue(undefined),
          },
        },
        {
          provide: QuotaRequestsAdminService,
          useValue: { pendingCount: signal(2), refreshSummary: vi.fn().mockResolvedValue(undefined) },
        },
        { provide: FEATURES, useValue: { ...environment.features, quotaRequests, awsLimits, personalAssistants } },
      ],
    });

    return TestBed.createComponent(AdminNav).componentInstance;
  }

  afterEach(() => {
    vi.restoreAllMocks();
    TestBed.resetTestingModule();
  });

  it('points every nav entry at a route carrying the same scope', () => {
    const nav = buildNav(() => true);

    const routeScopeByPath = new Map<string, unknown>();
    for (const route of adminRoutes) {
      if (route.path !== undefined && route.data?.['scope']) {
        routeScopeByPath.set(`/admin/${route.path}`, route.data['scope']);
      }
    }

    const mismatches: string[] = [];
    for (const group of nav.navGroups()) {
      for (const item of group.items) {
        const routeScope = routeScopeByPath.get(item.route);
        if (routeScope === undefined) {
          mismatches.push(`${item.route} — nav links to a route with no scope`);
        } else if (routeScope !== item.scope) {
          mismatches.push(
            `${item.route} — nav says ${item.scope}, route says ${routeScope}`
          );
        }
      }
    }

    expect(mismatches).toEqual([]);
  });

  it('shows every group to a full admin', () => {
    const nav = buildNav(() => true);

    // hasAdminScope short-circuits on system_admin, so a full admin's console
    // must be byte-identical to what it was before scopes existed.
    expect(nav.navGroups().length).toBe(5);
  });

  it('shows a skills-only admin exactly one entry', () => {
    const nav = buildNav(scope => scope === 'admin.skills');

    const groups = nav.navGroups();
    expect(groups.length).toBe(1);
    expect(groups[0].items.length).toBe(1);
    expect(groups[0].items[0].route).toBe('/admin/skills');
  });

  it('gives a skill-scripts admin the Skill Scripts page alone', () => {
    const nav = buildNav(scope => scope === 'admin.skill_scripts');

    const items = nav.navGroups().flatMap(g => g.items);
    expect(items.map(i => i.route)).toEqual(['/admin/skills/scripts']);
  });

  it('lights up Skill Scripts, not Skills, on the Skill Scripts page', async () => {
    const nav = buildNav(() => true);
    const items = nav.navGroups().flatMap(g => g.items);
    const skills = items.find(i => i.route === '/admin/skills')!;
    const scripts = items.find(i => i.route === '/admin/skills/scripts')!;
    const active = (item: typeof skills) => (nav as unknown as { activeClassesFor(i: typeof skills): string }).activeClassesFor(item);

    // The router has no navigation yet, so reach the URL through the test's own Router.
    const router = TestBed.inject(Router);
    vi.spyOn(router, 'url', 'get').mockReturnValue('/admin/skills/scripts?skillId=pdf');
    const fresh = TestBed.createComponent(AdminNav).componentInstance as unknown as {
      activeClassesFor(i: typeof skills): string;
    };

    expect(fresh.activeClassesFor(skills)).toBe('');
    expect(fresh.activeClassesFor(scripts)).not.toBe('');
    expect(active(skills)).not.toBe('');
  });

  it('drops a group whose items are all filtered out', () => {
    const nav = buildNav(scope => scope === 'admin.costs');

    const labels = nav.navGroups().map(g => g.label);
    expect(labels).toEqual(['Usage & Spend']);
  });

  it('skips the marketplace badge fetch without the marketplace scope', () => {
    // Otherwise it is a guaranteed 403 on every admin navigation.
    const nav = buildNav(scope => scope === 'admin.costs');
    const marketplace = TestBed.inject(AdminMarketplaceService);

    nav.ngOnInit();

    expect(marketplace.refreshQueueCounts).not.toHaveBeenCalled();
  });

  it('still fetches the marketplace badge with the scope', () => {
    const nav = buildNav(() => true);
    const marketplace = TestBed.inject(AdminMarketplaceService);

    nav.ngOnInit();

    expect(marketplace.refreshQueueCounts).toHaveBeenCalled();
  });

  it('lists Quota Requests only in a build with the feature on', () => {
    const routes = (nav: AdminNav) => nav.navGroups().flatMap(g => g.items.map(i => i.route));

    expect(routes(buildNav(() => true, false))).not.toContain('/admin/quota-requests');
    expect(routes(buildNav(() => true, true))).toContain('/admin/quota-requests');
  });

  it('gives a quota-requests approver the queue alone, badged, without the tier editor', () => {
    const nav = buildNav(scope => scope === 'admin.quota_requests');
    const quotaRequests = TestBed.inject(QuotaRequestsAdminService);

    const items = nav.navGroups().flatMap(g => g.items);
    expect(items.map(i => i.route)).toEqual(['/admin/quota-requests']);
    expect(items[0].badge?.()).toBe(2);

    nav.ngOnInit();
    expect(quotaRequests.refreshSummary).toHaveBeenCalled();
  });

  it('skips the quota request badge fetch with the feature off', () => {
    const nav = buildNav(() => true, false);
    const quotaRequests = TestBed.inject(QuotaRequestsAdminService);

    nav.ngOnInit();

    expect(quotaRequests.refreshSummary).not.toHaveBeenCalled();
  });

  it('lists AWS Limits under Usage & Spend only in a build with the feature on', () => {
    const routes = (nav: AdminNav) => nav.navGroups().flatMap(g => g.items.map(i => i.route));

    expect(routes(buildNav(() => true, true, false))).not.toContain('/admin/aws-limits');
    const usage = buildNav(() => true, true, true).navGroups().find(g => g.label === 'Usage & Spend');
    expect(usage?.items.map(i => i.route)).toContain('/admin/aws-limits');
  });

  it('lists Personal Assistants under AI Configuration only in a build with the feature on', () => {
    const routes = (nav: AdminNav) => nav.navGroups().flatMap(g => g.items.map(i => i.route));

    expect(routes(buildNav(() => true, true, true, false))).not.toContain('/admin/personal-assistants');
    const ai = buildNav(() => true).navGroups().find(g => g.label === 'AI Configuration');
    expect(ai?.items.map(i => i.route)).toContain('/admin/personal-assistants');
  });

  it('shows an admin holding only personal_assistants exactly one entry', () => {
    const groups = buildNav(scope => scope === 'admin.personal_assistants').navGroups();
    expect(groups.length).toBe(1);
    expect(groups[0].items.map(i => i.route)).toEqual(['/admin/personal-assistants']);
  });

  it('shows an admin holding only aws_limits exactly one entry', () => {
    const groups = buildNav(scope => scope === 'admin.aws_limits').navGroups();
    expect(groups.length).toBe(1);
    expect(groups[0].items.map(i => i.route)).toEqual(['/admin/aws-limits']);
  });
});
