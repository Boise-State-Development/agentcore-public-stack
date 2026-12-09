import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { FormArray, FormBuilder, FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowLeft, heroPlus, heroTrash } from '@ng-icons/heroicons/outline';
import { ToastService } from '../../services/toast/toast.service';
import { ModelService } from '../../session/services/model/model.service';
import { RoleOptionsService } from '../roles/services/role-options.service';
import {
  BlueprintActiveHours,
  BlueprintContent,
  BlueprintDetail,
  BlueprintIssue,
  BlueprintRefusal,
  BlueprintSchedule,
  BlueprintScheduleRole,
  IntervalUnit,
  LoopSource,
  MEMORY_TEMPLATE_OPTIONS,
  ScheduleCadence,
  assistantsLabel,
  emptyContent,
  publishPreviewText,
} from './models/blueprint.model';
import { PersonalAssistantsAdminService } from './services/personal-assistants-admin.service';

type ScheduleForm = FormGroup<{
  id: FormControl<string | null>;
  role: FormControl<BlueprintScheduleRole>;
  cadence: FormControl<ScheduleCadence>;
  hourLocal: FormControl<number | null>;
  intervalValue: FormControl<number | null>;
  intervalUnit: FormControl<IntervalUnit>;
  weekday: FormControl<number>;
  activeStart: FormControl<string>;
  activeEnd: FormControl<string>;
  includeHeld: FormControl<boolean>;
  maxCostPerDay: FormControl<string>;
  promptText: FormControl<string>;
  actWithoutAsking: FormControl<string>;
}>;

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map(
  (label, value) => ({ label, value }),
);

/** A run window from the two time fields: both set, or none. */
export function activeHours(start: string, end: string): BlueprintActiveHours | null {
  const from = start.trim();
  const until = end.trim();
  return from && until ? { start: from, end: until } : null;
}

/** One id per line (or comma), trimmed, blanks dropped. */
/** Loop checks, one read call per line; each names its source by its catalog id (the part before `::`). */
export function parseLoopSources(text: string): LoopSource[] {
  const seen = new Set<string>();
  const sources: LoopSource[] = [];
  for (const readTool of parseIdList(text)) {
    const source = readTool.split('::')[0].trim();
    if (!source || seen.has(source)) continue;
    seen.add(source);
    sources.push({ source, readTool });
  }
  return sources;
}

export function parseIdList(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map(s => s.trim())
    .filter(Boolean);
}

const INPUT =
  'block w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white';
const LABEL = 'block text-sm/6 font-medium text-gray-900 dark:text-white';
const HINT = 'mt-1 text-xs/5 text-gray-600 dark:text-gray-400';
const BUTTON =
  'inline-flex items-center gap-1.5 rounded-2xl border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600';
const PRIMARY =
  'inline-flex items-center gap-1.5 rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:brightness-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50';

/**
 * Write a blueprint's draft, publish it as a version and assign it to roles
 * (docs/specs/personal-assistants.md §3.3). `/admin/personal-assistants/new`
 * creates; `/admin/personal-assistants/:id` edits.
 */
@Component({
  selector: 'app-blueprint-editor-page',
  imports: [ReactiveFormsModule, RouterLink, NgIcon],
  providers: [provideIcons({ heroArrowLeft, heroPlus, heroTrash })],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div>
      <a routerLink="/admin/personal-assistants" class="inline-flex items-center gap-1 text-sm/6 text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white">
        <ng-icon name="heroArrowLeft" class="size-4" aria-hidden="true" />
        Personal Assistants
      </a>

      <div class="mt-3 mb-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h1 class="text-3xl/9 font-bold text-gray-900 dark:text-white">
          {{ isNew() ? 'New blueprint' : (detail()?.blueprint?.name ?? 'Blueprint') }}
        </h1>
        @if (detail(); as d) {
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">
            @if (d.blueprint.latestVersion > 0) {
              Live: version {{ d.blueprint.latestVersion }}
              @if (d.hasUnpublishedChanges) { · draft has unpublished changes }
            } @else {
              Not published yet
            }
          </p>
        }
      </div>

      @if (loading()) {
        <p role="status" class="text-sm/6 text-gray-600 dark:text-gray-400">Loading blueprint…</p>
      } @else if (loadError()) {
        <div role="alert" class="rounded-2xl border border-state-danger-300 bg-state-danger-50 p-4 text-sm/6 text-state-danger-700 dark:border-state-danger-700 dark:bg-state-danger-900/20 dark:text-state-danger-300">{{ loadError() }}</div>
      } @else {
        <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <form [formGroup]="form" (ngSubmit)="save()" class="space-y-8" aria-label="Blueprint draft">
            <section class="space-y-4" aria-labelledby="pa-basics">
              <h2 id="pa-basics" class="text-base/7 font-semibold text-gray-900 dark:text-white">Basics</h2>
              <div class="grid gap-4 sm:grid-cols-[6rem_minmax(0,1fr)]">
                <div>
                  <label for="pa-emoji" [class]="LABEL">Emoji</label>
                  <input id="pa-emoji" formControlName="emoji" maxlength="16" [class]="INPUT" />
                </div>
                <div>
                  <label for="pa-name" [class]="LABEL">Name</label>
                  <input id="pa-name" formControlName="name" maxlength="100" required [class]="INPUT" />
                  <p [class]="HINT">The assistant's default name. Users may rename theirs.</p>
                </div>
              </div>
              <div>
                <label for="pa-description" [class]="LABEL">Description</label>
                <input id="pa-description" formControlName="description" maxlength="500" [class]="INPUT" />
              </div>
              <div>
                <label for="pa-about" [class]="LABEL">Question setup asks the user</label>
                <input id="pa-about" formControlName="aboutPrompt" maxlength="300" [class]="INPUT" placeholder="What should your assistant know about your work?" />
              </div>
            </section>

            <section class="space-y-4" aria-labelledby="pa-behaviour">
              <h2 id="pa-behaviour" class="text-base/7 font-semibold text-gray-900 dark:text-white">Behaviour</h2>
              <div>
                <label for="pa-instructions" [class]="LABEL">Instructions</label>
                <textarea id="pa-instructions" formControlName="instructions" rows="12" [class]="INPUT + ' font-mono'"></textarea>
                <p [class]="HINT">Locked: users can add about themselves but can't change these.</p>
              </div>
              <div class="grid gap-4 sm:grid-cols-2">
                <div>
                  <label for="pa-model" [class]="LABEL">Model id</label>
                  <input id="pa-model" formControlName="modelId" list="pa-model-options" [class]="INPUT" />
                  <datalist id="pa-model-options">
                    @for (m of models(); track m.modelId) {
                      <option [value]="m.modelId">{{ m.modelName }}</option>
                    }
                  </datalist>
                  <p [class]="HINT">Must have a row in the model catalog.</p>
                </div>
                <div>
                  <label for="pa-memory" [class]="LABEL">Memory template</label>
                  <select id="pa-memory" formControlName="memoryTemplate" [class]="INPUT">
                    @for (t of memoryTemplates; track t.id) {
                      <option [value]="t.id">{{ t.label }}</option>
                    }
                  </select>
                </div>
              </div>
            </section>

            <section class="space-y-4" aria-labelledby="pa-tools">
              <h2 id="pa-tools" class="text-base/7 font-semibold text-gray-900 dark:text-white">Tools</h2>
              <p class="text-sm/6 text-gray-600 dark:text-gray-400">
                Catalog tool ids, one per line. A scoped ref (<code>toolId::toolName</code>) names one tool of a server.
                A blueprint never grants a tool: a required tool a user's role doesn't grant is left out, with a notice.
              </p>
              <div class="grid gap-4 sm:grid-cols-3">
                <div>
                  <label for="pa-required" [class]="LABEL">Required</label>
                  <textarea id="pa-required" formControlName="required" rows="4" [class]="INPUT + ' font-mono'"></textarea>
                </div>
                <div>
                  <label for="pa-recommended" [class]="LABEL">Recommended</label>
                  <textarea id="pa-recommended" formControlName="recommended" rows="4" [class]="INPUT + ' font-mono'"></textarea>
                </div>
                <div>
                  <label for="pa-forbidden" [class]="LABEL">Forbidden</label>
                  <textarea id="pa-forbidden" formControlName="forbidden" rows="4" [class]="INPUT + ' font-mono'"></textarea>
                </div>
              </div>
              <div>
                <label for="pa-loop-sources" [class]="LABEL">Loop checks</label>
                <textarea id="pa-loop-sources" formControlName="loopSources" rows="3" aria-describedby="pa-loop-sources-hint" [class]="INPUT + ' font-mono'"></textarea>
                <p id="pa-loop-sources-hint" [class]="HINT">
                  For each source that can carry an open loop, the read call that checks one, one per line
                  (<code>toolId::toolName</code>, for example a mail tool's get-thread). It must be read-only. A user who
                  connects the source gets it as a required tool, so their brief can check a loop before it reminds them.
                </p>
              </div>
            </section>

            <section class="space-y-4" aria-labelledby="pa-schedules">
              <div class="flex items-center justify-between">
                <h2 id="pa-schedules" class="text-base/7 font-semibold text-gray-900 dark:text-white">Default schedules</h2>
                <button type="button" (click)="addSchedule()" [disabled]="schedules.length >= 4" [class]="BUTTON">
                  <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
                  Add schedule
                </button>
              </div>
              <p class="text-sm/6 text-gray-600 dark:text-gray-400">Every schedule is a quiet watcher that posts to the user's thread.</p>
              <div formArrayName="schedules" class="space-y-4">
                @for (group of schedules.controls; track group; let i = $index) {
                  <fieldset [formGroupName]="i" class="space-y-3 rounded-2xl border border-gray-200 p-4 dark:border-gray-700">
                    <legend class="px-1 text-sm/6 font-medium text-gray-900 dark:text-white">Schedule {{ i + 1 }}</legend>
                    <div class="grid gap-3 sm:grid-cols-4">
                      <div>
                        <label [for]="'pa-s-role-' + i" [class]="LABEL">Kind</label>
                        <select [id]="'pa-s-role-' + i" formControlName="role" [class]="INPUT">
                          <option value="brief">Brief</option>
                          <option value="watch">Watch</option>
                        </select>
                      </div>
                      <div>
                        <label [for]="'pa-s-cadence-' + i" [class]="LABEL">Cadence</label>
                        <select [id]="'pa-s-cadence-' + i" formControlName="cadence" [class]="INPUT">
                          <option value="daily">Daily</option>
                          <option value="weekday">Weekdays</option>
                          <option value="weekly">Weekly</option>
                          <option value="interval">Every…</option>
                        </select>
                      </div>
                      @if (group.controls.cadence.value === 'interval') {
                        <div>
                          <label [for]="'pa-s-iv-' + i" [class]="LABEL">Every</label>
                          <input [id]="'pa-s-iv-' + i" type="number" min="1" formControlName="intervalValue" [class]="INPUT" />
                        </div>
                        <div>
                          <label [for]="'pa-s-iu-' + i" [class]="LABEL">Unit</label>
                          <select [id]="'pa-s-iu-' + i" formControlName="intervalUnit" [class]="INPUT">
                            <option value="minutes">Minutes</option>
                            <option value="hours">Hours</option>
                          </select>
                        </div>
                      } @else {
                        <div>
                          <label [for]="'pa-s-hour-' + i" [class]="LABEL">Local hour (0–23)</label>
                          <input [id]="'pa-s-hour-' + i" type="number" min="0" max="23" formControlName="hourLocal" [class]="INPUT" />
                        </div>
                        @if (group.controls.cadence.value === 'weekly') {
                          <div>
                            <label [for]="'pa-s-wd-' + i" [class]="LABEL">Day</label>
                            <select [id]="'pa-s-wd-' + i" formControlName="weekday" [class]="INPUT">
                              @for (day of WEEKDAYS; track day.value) {
                                <option [ngValue]="day.value">{{ day.label }}</option>
                              }
                            </select>
                          </div>
                        }
                      }
                    </div>
                    @if (group.controls.cadence.value === 'interval') {
                      <div class="grid gap-3 sm:grid-cols-4">
                        <div>
                          <label [for]="'pa-s-from-' + i" [class]="LABEL">Runs from</label>
                          <input [id]="'pa-s-from-' + i" type="time" formControlName="activeStart" [class]="INPUT" />
                        </div>
                        <div>
                          <label [for]="'pa-s-until-' + i" [class]="LABEL">Until</label>
                          <input [id]="'pa-s-until-' + i" type="time" formControlName="activeEnd" [class]="INPUT" />
                        </div>
                        <p [class]="HINT + ' sm:col-span-2 sm:pt-6'">In each user's time zone. Leave both empty to run around the clock.</p>
                      </div>
                    }
                    <div class="grid gap-3 sm:grid-cols-2">
                      <div>
                        <label [for]="'pa-s-cost-' + i" [class]="LABEL">Daily budget (USD)</label>
                        <input [id]="'pa-s-cost-' + i" inputmode="decimal" formControlName="maxCostPerDay" [class]="INPUT" />
                        <p [class]="HINT">Required for an interval under 60 minutes.</p>
                      </div>
                      <div class="flex items-center gap-2 pt-6">
                        <input [id]="'pa-s-held-' + i" type="checkbox" formControlName="includeHeld" class="size-4 rounded border-gray-300" />
                        <label [for]="'pa-s-held-' + i" class="text-sm/6 text-gray-900 dark:text-white">Include what the user hasn't opened (brief only)</label>
                      </div>
                    </div>
                    <div>
                      <label [for]="'pa-s-prompt-' + i" [class]="LABEL">Prompt</label>
                      <textarea [id]="'pa-s-prompt-' + i" formControlName="promptText" rows="4" [class]="INPUT"></textarea>
                    </div>
                    <div>
                      <label [for]="'pa-s-act-' + i" [class]="LABEL">Act without asking</label>
                      <textarea [id]="'pa-s-act-' + i" formControlName="actWithoutAsking" rows="2" [class]="INPUT + ' font-mono'"></textarea>
                      <p [class]="HINT">One <code>catalogId/toolName</code> per line. Everything else that writes asks first.</p>
                    </div>
                    <button type="button" (click)="removeSchedule(i)" [class]="BUTTON" [attr.aria-label]="'Remove schedule ' + (i + 1)">
                      <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                      Remove
                    </button>
                  </fieldset>
                }
              </div>
              <div>
                <label for="pa-standing" [class]="LABEL">Standing instructions</label>
                <textarea id="pa-standing" formControlName="standingInstructions" rows="4" maxlength="2000" [class]="INPUT"></textarea>
                <p [class]="HINT">The watch schedules' defaults. Users may edit theirs.</p>
              </div>
            </section>

            <div class="flex flex-wrap items-center gap-3 border-t border-gray-200 pt-6 dark:border-gray-700">
              <button type="submit" [disabled]="saving() || form.invalid" [class]="PRIMARY">
                {{ saving() ? 'Saving…' : isNew() ? 'Create draft' : 'Save draft' }}
              </button>
              @if (saveError()) {
                <p role="alert" class="text-sm/6 text-state-danger-700 dark:text-state-danger-300">{{ saveError() }}</p>
              }
            </div>
          </form>

          @if (detail(); as d) {
            <aside class="space-y-8" aria-label="Publishing and roles">
              <section aria-labelledby="pa-publish">
                <h2 id="pa-publish" class="text-base/7 font-semibold text-gray-900 dark:text-white">Publish</h2>
                @if (shownIssues().length) {
                  <ul class="mt-3 space-y-2" aria-label="Findings">
                    @for (issue of shownIssues(); track issue.code + issue.message) {
                      <li
                        class="rounded-xl border p-3 text-xs/5"
                        [class]="issue.blocking
                          ? 'border-state-danger-300 bg-state-danger-50 text-state-danger-800 dark:border-state-danger-700 dark:bg-state-danger-900/20 dark:text-state-danger-200'
                          : 'border-state-warning-300 bg-state-warning-50 text-state-warning-800 dark:border-state-warning-700 dark:bg-state-warning-900/20 dark:text-state-warning-200'"
                      >
                        <span class="font-semibold">{{ issue.blocking ? 'Must fix' : 'Note' }}:</span> {{ issue.message }}
                      </li>
                    }
                  </ul>
                } @else {
                  <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">Nothing to fix.</p>
                }
                <button type="button" (click)="publish()" [disabled]="!canPublish()" [class]="PRIMARY + ' mt-4'">
                  {{ publishing() ? 'Publishing…' : 'Publish version ' + (d.blueprint.latestVersion + 1) }}
                </button>
                <p [class]="HINT">{{ publishHint() }}</p>
                @if (previewText(); as preview) {
                  <p class="mt-2 text-xs/5 text-gray-700 dark:text-gray-300" data-testid="publish-preview">{{ preview }}</p>
                }

                @if (d.versions.length) {
                  <h3 class="mt-6 text-sm/6 font-semibold text-gray-900 dark:text-white">Versions</h3>
                  <ul class="mt-2 space-y-1 text-xs/5 text-gray-700 dark:text-gray-300">
                    @for (v of d.versions; track v.version) {
                      <li>Version {{ v.version }} · {{ v.publishedAt.slice(0, 10) }}@if (v.publishedByEmail) { · {{ v.publishedByEmail }} } · {{ assistantsLabel(v.copies ?? 0) }}</li>
                    }
                  </ul>
                }
              </section>

              <section aria-labelledby="pa-roles">
                <h2 id="pa-roles" class="text-base/7 font-semibold text-gray-900 dark:text-white">Roles</h2>
                <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
                  Members of these roles are offered this assistant. An assignment is not a permission.
                </p>
                @if (d.blueprint.latestVersion < 1) {
                  <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">Publish a version before assigning roles.</p>
                } @else {
                  <fieldset class="mt-3 space-y-2">
                    <legend class="sr-only">Assigned roles</legend>
                    @for (role of roles(); track role.roleId) {
                      <div class="flex items-center gap-2">
                        <input
                          type="checkbox"
                          [id]="'pa-role-' + role.roleId"
                          class="size-4 rounded border-gray-300"
                          [checked]="selectedRoles().has(role.roleId)"
                          (change)="toggleRole(role.roleId)"
                        />
                        <label [for]="'pa-role-' + role.roleId" class="text-sm/6 text-gray-900 dark:text-white">
                          {{ role.displayName || role.roleId }}@if (!role.enabled) { <span class="text-gray-500"> (disabled)</span> }
                        </label>
                      </div>
                    }
                  </fieldset>
                  <button type="button" (click)="saveRoles()" [disabled]="!rolesChanged() || savingRoles()" [class]="BUTTON + ' mt-3'">
                    {{ savingRoles() ? 'Saving…' : 'Save roles' }}
                  </button>
                  @for (row of d.assignments; track row.roleId) {
                    @if (row.shadowedBlueprintIds.includes(d.blueprint.blueprintId)) {
                      <p class="mt-2 text-xs/5 text-state-warning-800 dark:text-state-warning-200">
                        {{ row.roleLabel }} already offers another blueprint, so its members aren't offered this one.
                      </p>
                    }
                  }
                }
              </section>
            </aside>
          }
        </div>
      }
    </div>
  `,
})
export class BlueprintEditorPage {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly service = inject(PersonalAssistantsAdminService);
  private readonly roleOptions = inject(RoleOptionsService);
  private readonly modelService = inject(ModelService);
  private readonly toast = inject(ToastService);
  private readonly fb = inject(FormBuilder).nonNullable;

  protected readonly INPUT = INPUT;
  protected readonly LABEL = LABEL;
  protected readonly HINT = HINT;
  protected readonly WEEKDAYS = WEEKDAYS;
  protected readonly BUTTON = BUTTON;
  protected readonly PRIMARY = PRIMARY;
  protected readonly memoryTemplates = MEMORY_TEMPLATE_OPTIONS;

  private readonly blueprintId = signal<string | null>(this.route.snapshot.paramMap.get('id'));
  protected readonly isNew = computed(() => this.blueprintId() === null);

  protected readonly detail = signal<BlueprintDetail | null>(null);
  protected readonly loading = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | null>(null);
  protected readonly publishing = signal(false);
  protected readonly refusalIssues = signal<BlueprintIssue[] | null>(null);
  protected readonly savingRoles = signal(false);
  protected readonly selectedRoles = signal<ReadonlySet<string>>(new Set());
  /** Mirrors the form's dirty state so `computed()`s can read it. */
  private readonly formDirty = signal(false);

  protected readonly models = computed(() => this.modelService.availableModels());
  protected readonly roles = computed(() => this.roleOptions.getRoles());

  protected readonly form = this.fb.group({
    name: ['', [Validators.required, Validators.maxLength(100)]],
    emoji: [''],
    description: [''],
    aboutPrompt: [''],
    instructions: [''],
    modelId: [''],
    memoryTemplate: ['chief-of-staff'],
    required: [''],
    recommended: [''],
    forbidden: [''],
    loopSources: [''],
    schedules: this.fb.array<ScheduleForm>([]),
    standingInstructions: [''],
  });

  protected get schedules(): FormArray<ScheduleForm> {
    return this.form.controls.schedules;
  }

  protected readonly shownIssues = computed(() => this.refusalIssues() ?? this.detail()?.issues ?? []);

  protected readonly canPublish = computed(() => {
    const d = this.detail();
    if (!d || this.publishing() || this.formDirty()) return false;
    return d.hasUnpublishedChanges && !d.issues.some(i => i.blocking);
  });

  protected readonly publishHint = computed(() => {
    const d = this.detail();
    if (!d) return '';
    if (this.formDirty()) return 'Save the draft before publishing.';
    if (d.issues.some(i => i.blocking)) return 'Fix what the draft must fix first.';
    if (!d.hasUnpublishedChanges) return 'The draft matches the live version.';
    return "Each user's assistant adopts the new version the next time it runs or is opened.";
  });

  protected readonly assistantsLabel = assistantsLabel;

  /** Shown only while there is something to publish (§3.3). */
  protected readonly previewText = computed(() => {
    const d = this.detail();
    if (!d || !d.hasUnpublishedChanges) return null;
    return publishPreviewText(d.publishPreview);
  });

  protected readonly rolesChanged = computed(() => {
    const current = new Set(this.detail()?.blueprint.roles ?? []);
    const selected = this.selectedRoles();
    return current.size !== selected.size || [...selected].some(r => !current.has(r));
  });

  constructor() {
    this.form.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.formDirty.set(this.form.dirty));
    const id = this.blueprintId();
    if (id) {
      void this.load(id);
    } else {
      this.patch(emptyContent());
    }
  }

  private async load(id: string): Promise<void> {
    this.loading.set(true);
    try {
      this.apply(await this.service.get(id));
    } catch (err) {
      this.loadError.set(err instanceof HttpErrorResponse && err.status === 404 ? 'Blueprint not found.' : 'Couldn’t load the blueprint.');
    } finally {
      this.loading.set(false);
    }
  }

  private apply(detail: BlueprintDetail): void {
    this.detail.set(detail);
    this.refusalIssues.set(null);
    this.selectedRoles.set(new Set(detail.blueprint.roles));
    this.patch(detail.blueprint.draft);
  }

  private patch(content: BlueprintContent): void {
    this.schedules.clear();
    for (const s of content.schedules) this.schedules.push(this.scheduleGroup(s));
    this.form.patchValue({
      name: content.name,
      emoji: content.emoji,
      description: content.description,
      aboutPrompt: content.aboutPrompt,
      instructions: content.instructions,
      modelId: content.modelId ?? '',
      memoryTemplate: content.memoryTemplate,
      required: content.tools.required.join('\n'),
      recommended: content.tools.recommended.join('\n'),
      forbidden: content.tools.forbidden.join('\n'),
      loopSources: (content.loopSources ?? []).map(l => l.readTool).join('\n'),
      standingInstructions: content.standingInstructions,
    });
    this.form.markAsPristine();
    this.formDirty.set(false);
  }

  private scheduleGroup(s?: BlueprintSchedule): ScheduleForm {
    return this.fb.group({
      id: this.fb.control<string | null>(s?.id ?? null),
      role: this.fb.control<BlueprintScheduleRole>(s?.role ?? 'watch'),
      cadence: this.fb.control<ScheduleCadence>(s?.cadence ?? 'daily'),
      hourLocal: this.fb.control<number | null>(s?.hourLocal ?? 7),
      intervalValue: this.fb.control<number | null>(s?.intervalValue ?? null),
      intervalUnit: this.fb.control<IntervalUnit>(s?.intervalUnit ?? 'hours'),
      weekday: this.fb.control<number>(s?.weekday ?? 0),
      activeStart: this.fb.control(s?.activeHours?.start ?? ''),
      activeEnd: this.fb.control(s?.activeHours?.end ?? ''),
      includeHeld: this.fb.control(s?.includeHeld ?? false),
      maxCostPerDay: this.fb.control(s?.maxCostPerDay != null ? String(s.maxCostPerDay) : ''),
      promptText: this.fb.control(s?.promptText ?? '', [Validators.required]),
      actWithoutAsking: this.fb.control((s?.actWithoutAsking ?? []).join('\n')),
    }) as ScheduleForm;
  }

  protected addSchedule(): void {
    this.schedules.push(this.scheduleGroup());
    this.form.markAsDirty();
    this.formDirty.set(true);
  }

  protected removeSchedule(index: number): void {
    this.schedules.removeAt(index);
    this.form.markAsDirty();
    this.formDirty.set(true);
  }

  /** The form as the API's draft shape. */
  protected content(): BlueprintContent {
    const v = this.form.getRawValue();
    return {
      name: v.name.trim(),
      emoji: v.emoji.trim(),
      description: v.description,
      aboutPrompt: v.aboutPrompt,
      instructions: v.instructions,
      modelId: v.modelId.trim() || null,
      memoryTemplate: v.memoryTemplate,
      tools: {
        required: parseIdList(v.required),
        recommended: parseIdList(v.recommended),
        forbidden: parseIdList(v.forbidden),
      },
      loopSources: parseLoopSources(v.loopSources),
      schedules: v.schedules.map(s => {
        const interval = s.cadence === 'interval';
        return {
          id: s.id,
          role: s.role,
          cadence: s.cadence,
          hourLocal: interval ? null : s.hourLocal,
          intervalValue: interval ? s.intervalValue : null,
          intervalUnit: interval ? s.intervalUnit : null,
          weekday: s.cadence === 'weekly' ? s.weekday : null,
          activeHours: interval ? activeHours(s.activeStart, s.activeEnd) : null,
          includeHeld: s.includeHeld,
          maxCostPerDay: s.maxCostPerDay.trim() || null,
          promptText: s.promptText,
          actWithoutAsking: parseIdList(s.actWithoutAsking),
        };
      }),
      standingInstructions: v.standingInstructions,
    };
  }

  protected async save(): Promise<void> {
    if (this.form.invalid || this.saving()) return;
    this.saving.set(true);
    this.saveError.set(null);
    try {
      const id = this.blueprintId();
      if (id) {
        this.apply(await this.service.saveDraft(id, this.content()));
        this.toast.success('Draft saved');
      } else {
        const created = await this.service.create(this.content());
        this.toast.success('Blueprint created');
        await this.router.navigate(['/admin/personal-assistants', created.blueprint.blueprintId], { replaceUrl: true });
        this.blueprintId.set(created.blueprint.blueprintId);
        this.apply(created);
      }
    } catch (err) {
      this.saveError.set(refusalMessage(err, 'Couldn’t save the draft.'));
    } finally {
      this.saving.set(false);
    }
  }

  protected async publish(): Promise<void> {
    const id = this.blueprintId();
    if (!id || !this.canPublish()) return;
    this.publishing.set(true);
    try {
      const published = await this.service.publish(id);
      this.apply(published);
      this.toast.success(`Version ${published.blueprint.latestVersion} published`);
    } catch (err) {
      const refusal = err instanceof HttpErrorResponse ? (err.error as BlueprintRefusal | null) : null;
      if (refusal?.issues?.length) this.refusalIssues.set(refusal.issues);
      this.toast.error('Not published', refusalMessage(err, 'Please try again.'));
    } finally {
      this.publishing.set(false);
    }
  }

  protected toggleRole(roleId: string): void {
    this.selectedRoles.update(current => {
      const next = new Set(current);
      if (next.has(roleId)) next.delete(roleId);
      else next.add(roleId);
      return next;
    });
  }

  protected async saveRoles(): Promise<void> {
    const id = this.blueprintId();
    if (!id || this.savingRoles()) return;
    this.savingRoles.set(true);
    try {
      const updated = await this.service.setRoles(id, [...this.selectedRoles()].sort());
      this.detail.set(updated);
      this.selectedRoles.set(new Set(updated.blueprint.roles));
      this.toast.success('Roles saved');
    } catch (err) {
      this.toast.error('Roles not saved', refusalMessage(err, 'Please try again.'));
    } finally {
      this.savingRoles.set(false);
    }
  }
}

function refusalMessage(err: unknown, fallback: string): string {
  if (err instanceof HttpErrorResponse) {
    const detail = (err.error as BlueprintRefusal | null)?.detail;
    if (typeof detail === 'string' && detail) return detail;
  }
  return fallback;
}
