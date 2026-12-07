import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroPencil, heroPlus } from '@ng-icons/heroicons/outline';
import { Blueprint, assistantsLabel, copyCount } from './models/blueprint.model';
import { PersonalAssistantsAdminService } from './services/personal-assistants-admin.service';

/**
 * The admin's list of personal-assistant blueprints
 * (docs/specs/personal-assistants.md §3.3), with how each assigned role resolves.
 *
 * Only in a build with `features.personalAssistants` (the route's `canMatch`).
 */
@Component({
  selector: 'app-personal-assistants-page',
  imports: [RouterLink, NgIcon],
  providers: [provideIcons({ heroPencil, heroPlus })],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div>
      <div class="mb-8 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 class="text-3xl/9 font-bold text-gray-900 dark:text-white">Personal Assistants</h1>
          <p class="mt-1 max-w-3xl text-sm/6 text-gray-600 dark:text-gray-400">
            A blueprint is what every user's assistant starts from: locked instructions, the model,
            the memory template, tool rules and default schedules. Publish a version, then assign it
            to roles. Users choose their own sources; they can't change the rules.
          </p>
        </div>
        <a
          routerLink="/admin/personal-assistants/new"
          class="inline-flex shrink-0 items-center gap-2 rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:brightness-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
        >
          <ng-icon name="heroPlus" class="size-5" aria-hidden="true" />
          New blueprint
        </a>
      </div>

      @if (loadError()) {
        <div role="alert" class="mb-4 rounded-2xl border border-state-danger-300 bg-state-danger-50 p-4 text-sm/6 text-state-danger-700 dark:border-state-danger-700 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          Couldn't load blueprints. {{ loadError() }}
        </div>
      }

      @if (firstLoad()) {
        <span class="sr-only" role="status">Loading blueprints</span>
        <ul class="space-y-3" aria-hidden="true">
          @for (row of skeletonRows; track row) {
            <li class="h-[74px] animate-pulse rounded-2xl border border-gray-200 bg-gray-100 motion-reduce:animate-none dark:border-gray-700 dark:bg-gray-800"></li>
          }
        </ul>
      } @else if (blueprints().length === 0) {
        <div class="rounded-2xl border border-dashed border-gray-300 p-12 text-center dark:border-gray-600">
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">No blueprints yet. Users are offered no assistant until one is published and assigned.</p>
        </div>
      } @else {
        <ul class="space-y-3">
          @for (bp of blueprints(); track bp.blueprintId) {
            <li class="flex items-center justify-between gap-4 rounded-2xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
              <div class="flex min-w-0 items-center gap-3">
                <span class="shrink-0 text-2xl" aria-hidden="true">{{ bp.emoji || '🗂️' }}</span>
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="truncate text-sm/6 font-medium text-gray-900 dark:text-white">{{ bp.name }}</span>
                    @if (bp.latestVersion > 0) {
                      <span class="rounded-full bg-state-success-100 px-2 py-0.5 text-xs/5 font-medium text-state-success-700 dark:bg-state-success-900/40 dark:text-state-success-300">Version {{ bp.latestVersion }}</span>
                    } @else {
                      <span class="rounded-full bg-gray-100 px-2 py-0.5 text-xs/5 font-medium text-gray-700 dark:bg-gray-700 dark:text-gray-300">Draft</span>
                    }
                  </div>
                  <p class="mt-0.5 text-xs/5 text-gray-600 dark:text-gray-400">
                    @if (bp.roles.length) {
                      Assigned to {{ roleNames(bp) }}
                    } @else {
                      Not assigned to any role
                    }
                    @if (bp.latestVersion > 0) {
                      · {{ assistantsLabel(copyCount(bp)) }}
                    }
                  </p>
                </div>
              </div>
              <a
                [routerLink]="['/admin/personal-assistants', bp.blueprintId]"
                class="inline-flex shrink-0 items-center gap-1 rounded-2xl border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600"
                [attr.aria-label]="'Edit ' + bp.name"
              >
                <ng-icon name="heroPencil" class="size-4" aria-hidden="true" />
                Edit
              </a>
            </li>
          }
        </ul>

        @if (assignments().length) {
          <section class="mt-10" aria-labelledby="pa-resolution-heading">
            <h2 id="pa-resolution-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">What each role is offered</h2>
            <p class="mt-1 max-w-3xl text-sm/6 text-gray-600 dark:text-gray-400">
              Each user gets one assistant. A user in several roles is offered the blueprint of their
              highest-priority role that has one. Within a role, the blueprint assigned first wins.
            </p>
            <div class="mt-4 overflow-x-auto rounded-2xl border border-gray-200 dark:border-gray-700">
              <table class="min-w-full divide-y divide-gray-200 text-left text-sm/6 dark:divide-gray-700">
                <thead class="bg-gray-50 dark:bg-gray-800">
                  <tr>
                    <th scope="col" class="px-4 py-2 font-semibold text-gray-900 dark:text-white">Role</th>
                    <th scope="col" class="px-4 py-2 font-semibold text-gray-900 dark:text-white">Priority</th>
                    <th scope="col" class="px-4 py-2 font-semibold text-gray-900 dark:text-white">Offered</th>
                    <th scope="col" class="px-4 py-2 font-semibold text-gray-900 dark:text-white">Not offered</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-200 bg-white dark:divide-gray-700 dark:bg-gray-900">
                  @for (row of assignments(); track row.roleId) {
                    <tr>
                      <td class="px-4 py-2 text-gray-900 dark:text-white">{{ row.roleLabel }}</td>
                      <td class="px-4 py-2 text-gray-700 dark:text-gray-300">{{ row.priority }}</td>
                      <td class="px-4 py-2 text-gray-700 dark:text-gray-300">{{ nameOf(row.offeredBlueprintId) }}</td>
                      <td class="px-4 py-2 text-gray-700 dark:text-gray-300">
                        @for (id of row.shadowedBlueprintIds; track id; let last = $last) {
                          {{ nameOf(id) }}@if (!last) {, }
                        } @empty {
                          —
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          </section>
        }
      }
    </div>
  `,
})
export class PersonalAssistantsPage {
  private readonly service = inject(PersonalAssistantsAdminService);

  protected readonly skeletonRows = [0, 1, 2];
  protected readonly assistantsLabel = assistantsLabel;
  protected readonly copyCount = copyCount;

  constructor() {
    this.service.ensureLoaded();
  }

  protected readonly blueprints = computed<Blueprint[]>(() => this.service.list.value()?.blueprints ?? []);
  protected readonly assignments = computed(() => this.service.list.value()?.assignments ?? []);
  protected readonly firstLoad = computed(() => !this.service.list.hasValue() && this.service.list.isLoading());
  protected readonly loadError = computed(() => {
    const err = this.service.list.error();
    return err ? (err instanceof Error ? err.message : String(err)) : null;
  });

  private readonly roleLabels = computed(() => {
    const labels = new Map<string, string>();
    for (const row of this.assignments()) labels.set(row.roleId, row.roleLabel);
    return labels;
  });

  private readonly names = computed(() => {
    const names = new Map<string, string>();
    for (const bp of this.blueprints()) names.set(bp.blueprintId, bp.name);
    return names;
  });

  protected roleNames(bp: Blueprint): string {
    return bp.roles.map(id => this.roleLabels().get(id) ?? id).join(', ');
  }

  protected nameOf(blueprintId: string | null | undefined): string {
    if (!blueprintId) return '—';
    return this.names().get(blueprintId) ?? blueprintId;
  }
}
