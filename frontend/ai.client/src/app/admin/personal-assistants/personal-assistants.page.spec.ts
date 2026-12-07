import { describe, it, expect, beforeEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { PersonalAssistantsPage } from './personal-assistants.page';
import { PersonalAssistantsAdminService } from './services/personal-assistants-admin.service';
import { Blueprint, BlueprintListResponse, emptyContent } from './models/blueprint.model';

function bp(overrides: Partial<Blueprint>): Blueprint {
  return {
    blueprintId: 'bp-aaaaaaaaaaaa',
    name: 'Assistant',
    emoji: '',
    status: 'draft',
    latestVersion: 0,
    roles: [],
    draft: emptyContent(),
    createdAt: '',
    updatedAt: '',
    ...overrides,
  };
}

function render(list: BlueprintListResponse | undefined, loading = false) {
  const service = {
    ensureLoaded: vi.fn(),
    list: {
      value: () => list,
      hasValue: () => list !== undefined,
      isLoading: () => loading,
      error: () => null,
    },
  };
  TestBed.resetTestingModule();
  TestBed.configureTestingModule({
    imports: [PersonalAssistantsPage],
    providers: [provideRouter([]), { provide: PersonalAssistantsAdminService, useValue: service }],
  });
  const fixture = TestBed.createComponent(PersonalAssistantsPage);
  fixture.detectChanges();
  return { el: fixture.nativeElement as HTMLElement, service };
}

describe('PersonalAssistantsPage', () => {
  beforeEach(() => vi.clearAllMocks());

  it('loads the list on entry and shows skeleton rows on the first load only', () => {
    const { el, service } = render(undefined, true);
    expect(service.ensureLoaded).toHaveBeenCalled();
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Loading blueprints');
  });

  it('shows each blueprint with its version or draft state and its roles', () => {
    const { el } = render({
      blueprints: [
        bp({ blueprintId: 'bp-aaaaaaaaaaaa', name: 'Faculty assistant', latestVersion: 2, roles: ['faculty'] }),
        bp({ blueprintId: 'bp-bbbbbbbbbbbb', name: 'Draft one' }),
      ],
      assignments: [
        { roleId: 'faculty', roleLabel: 'Faculty', priority: 50, offeredBlueprintId: 'bp-aaaaaaaaaaaa', shadowedBlueprintIds: [] },
      ],
    });
    const text = el.textContent ?? '';
    expect(text).toContain('Version 2');
    expect(text).toContain('Assigned to Faculty');
    expect(text).toContain('Draft');
    expect(text).toContain('Not assigned to any role');
    expect(el.querySelector('table')?.textContent).toContain('Faculty assistant');
  });

  it('counts the assistants on a published blueprint', () => {
    const { el } = render({
      blueprints: [bp({ name: 'Faculty assistant', latestVersion: 2, copies: { '1': 2, '2': 5 } })],
      assignments: [],
    });
    expect(el.textContent).toContain('7 assistants');
  });

  it('names a shadowed blueprint in the resolution table', () => {
    const { el } = render({
      blueprints: [
        bp({ blueprintId: 'bp-aaaaaaaaaaaa', name: 'First', latestVersion: 1, roles: ['staff'] }),
        bp({ blueprintId: 'bp-bbbbbbbbbbbb', name: 'Second', latestVersion: 1, roles: ['staff'] }),
      ],
      assignments: [
        {
          roleId: 'staff',
          roleLabel: 'Staff',
          priority: 10,
          offeredBlueprintId: 'bp-aaaaaaaaaaaa',
          shadowedBlueprintIds: ['bp-bbbbbbbbbbbb'],
        },
      ],
    });
    const cells = [...el.querySelectorAll('tbody td')].map(td => td.textContent?.trim());
    expect(cells).toEqual(['Staff', '10', 'First', 'Second']);
  });

  it('says nothing is offered when there are no blueprints', () => {
    const { el } = render({ blueprints: [], assignments: [] });
    expect(el.textContent).toContain('No blueprints yet');
  });
});
