import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, Injector, afterNextRender, computed, inject, signal } from '@angular/core';
import { FormArray, FormBuilder, FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowLeft, heroPlus, heroTrash, heroXMark } from '@ng-icons/heroicons/outline';
import { map, merge } from 'rxjs';
import { ToolSelectorComponent } from '../../components/tool-selector/tool-selector.component';
import { ToolSelectorItem } from '../../components/tool-selector/tool-selector.model';
import { ToastService } from '../../services/toast/toast.service';
import { splitToolDescription } from '../../shared/utils/tool-description';
import { ManagedModel } from '../manage-models/models/managed-model.model';
import { ManagedModelsService } from '../manage-models/services/managed-models.service';
import { RoleOptionsService } from '../roles/services/role-options.service';
import { AdminTool, MCPToolEntry } from '../tools/models/admin-tool.model';
import { AdminToolService } from '../tools/services/admin-tool.service';
import {
  BlueprintCallPickerComponent,
  CallOption,
  CallSource,
  PickedCall,
} from './components/blueprint-call-picker.component';
import {
  BlueprintActiveHours,
  BlueprintContent,
  BlueprintDetail,
  BlueprintIssue,
  BlueprintRefusal,
  BlueprintSchedule,
  BlueprintScheduleRole,
  BlueprintTools,
  IntervalUnit,
  LoopSource,
  MEMORY_TEMPLATE_OPTIONS,
  ScheduleCadence,
  TOOL_LISTS,
  ToolListName,
  actEntry,
  assistantsLabel,
  emptyContent,
  parseActEntry,
  publishPreviewText,
  refBase,
  refToolName,
  refsCollide,
  resolveListSelection,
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
  actWithoutAsking: FormControl<string[]>;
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

/**
 * A catalog tool's curated server tools: an external MCP server's or a Gateway target's
 * list, by protocol as the backend's `_server_config` reads it. `null` for a built-in.
 */
export function serverEntries(tool: AdminTool | undefined): readonly MCPToolEntry[] | null {
  if (!tool) return null;
  if (tool.protocol === 'mcp_external') return tool.mcpConfig?.tools ?? [];
  if (tool.protocol === 'mcp') return tool.mcpGatewayConfig?.tools ?? [];
  return null;
}

/**
 * What the catalog says about a server tool, as a loop check reads it. Only the catalog's
 * own marks: whether a call is read-only enough is `check_loop_sources`'s verdict
 * (`loop_read_not_read_only`), which also knows the built-ins that only read.
 */
export function readMark(entry: MCPToolEntry): 'read-only' | 'writes' | 'unmarked' {
  if (entry.writes) return 'writes';
  return entry.readOnly ? 'read-only' : 'unmarked';
}

const READ_MARK_GROUP = { 'read-only': 'Marked read-only', unmarked: 'Not marked read-only', writes: 'Writes' } as const;
const READ_MARK_ORDER = { 'read-only': 0, unmarked: 1, writes: 2 } as const;

/** A chip's text for a ref: the catalog name, and the server tool after `›`. */
interface RefChip {
  ref: string;
  /** What the chip shows: in a group, the server tool's name alone. */
  label: string;
  /** The whole name, for the remove button: `Mail › get_thread`. */
  fullLabel: string;
  /** Not in the catalog (or not in its server's list): shown, never dropped. */
  missing: boolean;
}

/**
 * A list's chips as shown: a ref on its own, or two or more tools of one server under
 * that server's name. Display only: the list's refs keep their stored order.
 */
type ChipRow =
  | { kind: 'chip'; chip: RefChip }
  | { kind: 'group'; base: string; label: string; missing: boolean; tools: RefChip[] };

/** A group with more tools than this starts collapsed. */
const GROUP_OPEN_MAX = 6;

const FIELD_FOR_LIST: Record<ToolListName, string> = {
  required: 'tools.required',
  recommended: 'tools.recommended',
  forbidden: 'tools.forbidden',
};

const INPUT =
  'block w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-white';
const LABEL = 'block text-sm/6 font-medium text-gray-900 dark:text-white';
const HINT = 'mt-1 text-xs/5 text-gray-600 dark:text-gray-400';
const BUTTON =
  'inline-flex items-center gap-1.5 rounded-2xl border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600';
const CHIP =
  'inline-flex max-w-full items-center gap-1 rounded-full border border-gray-300 bg-gray-50 py-0.5 pr-1.5 pl-2.5 text-xs/5 font-medium text-gray-800 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200';
const CHIP_MISSING =
  'inline-flex max-w-full items-center gap-1 rounded-full border border-state-warning-300 bg-state-warning-50 py-0.5 pr-1.5 pl-2.5 text-xs/5 font-medium text-state-warning-800 dark:border-state-warning-700 dark:bg-state-warning-900/20 dark:text-state-warning-200';
const SEGMENT =
  'rounded-full border border-gray-300 bg-white px-3 py-1 text-xs/5 font-medium text-gray-700 not-aria-pressed:hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 aria-pressed:border-gray-900 aria-pressed:bg-gray-900 aria-pressed:text-white dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300 dark:not-aria-pressed:hover:bg-gray-700 dark:aria-pressed:border-white dark:aria-pressed:bg-white dark:aria-pressed:text-gray-900';
const PRIMARY =
  'inline-flex items-center gap-1.5 rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:brightness-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50';

/**
 * Write a blueprint's draft, publish it as a version and assign it to roles
 * (docs/specs/personal-assistants.md §3.3). `/admin/personal-assistants/new`
 * creates; `/admin/personal-assistants/:id` edits.
 */
@Component({
  selector: 'app-blueprint-editor-page',
  imports: [ReactiveFormsModule, RouterLink, NgIcon, NgTemplateOutlet, ToolSelectorComponent, BlueprintCallPickerComponent],
  providers: [provideIcons({ heroArrowLeft, heroPlus, heroTrash, heroXMark })],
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
                  <label for="pa-model" [class]="LABEL">Model</label>
                  <select id="pa-model" formControlName="modelId" [class]="INPUT" aria-describedby="pa-model-hint">
                    <option value="">{{ modelsLoading() ? 'Loading models…' : 'Choose a model…' }}</option>
                    @if (strayModelId(); as stray) {
                      <option [value]="stray">{{ modelsLoading() ? stray : stray + ' (not in the catalog)' }}</option>
                    }
                    @if (currentModel(); as m) {
                      @if (!m.enabled) {
                        <option [value]="m.modelId">{{ m.modelName }} (turned off)</option>
                      }
                    }
                    @for (group of modelGroups(); track group.provider) {
                      <optgroup [label]="group.provider">
                        @for (m of group.models; track m.modelId) {
                          <option [value]="m.modelId">{{ m.modelName }}</option>
                        }
                      </optgroup>
                    }
                  </select>
                  <div id="pa-model-hint">
                    @if (currentModel(); as m) {
                      <p [class]="HINT"><span class="font-mono break-all">{{ m.modelId }}</span> · {{ m.providerName }}</p>
                    }
                    @if (strayModelId() && !modelsLoading()) {
                      <p class="mt-1 text-xs/5 text-state-warning-800 dark:text-state-warning-200">
                        This model isn't in the model catalog, so it can't run. It stays until you choose another.
                      </p>
                    } @else if (currentModel()?.enabled === false) {
                      <p class="mt-1 text-xs/5 text-state-warning-800 dark:text-state-warning-200">This model is turned off in the catalog.</p>
                    }
                    @if (modelsError()) {
                      <p class="mt-1 text-xs/5 text-state-danger-700 dark:text-state-danger-300">Couldn't load the model catalog.</p>
                    }
                  </div>
                  <ng-container *ngTemplateOutlet="findings; context: { $implicit: issuesFor('modelId') }" />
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
              <p id="pa-tools-blurb" class="text-sm/6 text-gray-600 dark:text-gray-400">
                A whole tool or server, or one tool of a server. A blueprint never grants a tool: a required tool a
                user's role doesn't grant is left out, with a notice.
              </p>
              <ng-container *ngTemplateOutlet="findings; context: { $implicit: issuesFor('tools') }" />
              <div class="grid gap-4 sm:grid-cols-3">
                @for (list of toolLists; track list.name) {
                  <div [id]="'pa-list-' + list.name" tabindex="-1" class="rounded-2xl focus:outline-none">
                    <h3 [id]="'pa-list-' + list.name + '-label'" [class]="LABEL">{{ list.label }}</h3>
                    @if (chips()[list.name]; as chipRows) {
                      @if (chipRows.length) {
                        <ul class="mt-2 flex flex-wrap gap-1.5" [attr.aria-labelledby]="'pa-list-' + list.name + '-label'">
                          @for (row of chipRows; track row.kind === 'chip' ? row.chip.ref : row.base) {
                            @if (row.kind === 'chip') {
                              <ng-container *ngTemplateOutlet="refChip; context: { $implicit: row.chip, list: list }" />
                            } @else {
                              @let open = groupOpen(list.name, row.base, row.tools.length);
                              <li class="w-full rounded-xl border border-gray-200 p-2 dark:border-gray-700">
                                <div class="flex items-start gap-1">
                                  <span
                                    class="min-w-0 flex-1 text-xs/5 font-medium [overflow-wrap:anywhere]"
                                    [class]="row.missing ? 'text-state-warning-800 dark:text-state-warning-200' : 'text-gray-900 dark:text-white'"
                                    [title]="row.base"
                                    >{{ row.label }} <span class="font-normal text-gray-600 dark:text-gray-400">· {{ row.tools.length }} tools</span
                                    >@if (row.missing) { <span class="font-normal"> · not in the catalog</span> }</span
                                  >
                                  <button
                                    type="button"
                                    (click)="toggleGroup(list.name, row.base)"
                                    [attr.aria-expanded]="open"
                                    [attr.aria-controls]="groupDomId(list.name, row.base)"
                                    class="shrink-0 rounded-full px-1.5 text-xs/5 font-medium text-primary-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500 dark:text-primary-300"
                                  >
                                    {{ open ? 'Hide' : 'Show' }}<span class="sr-only"> {{ row.label }} tools</span>
                                  </button>
                                  <button
                                    type="button"
                                    (click)="removeGroup(list.name, row.tools)"
                                    [attr.aria-label]="'Remove all ' + row.tools.length + ' ' + row.label + ' tools from ' + list.label"
                                    class="flex size-5 shrink-0 items-center justify-center rounded-full text-gray-700 hover:bg-black/10 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/15"
                                  >
                                    <ng-icon name="heroXMark" class="size-3.5" aria-hidden="true" />
                                  </button>
                                </div>
                                <ul [id]="groupDomId(list.name, row.base)" [hidden]="!open" class="mt-1.5 flex flex-wrap gap-1.5">
                                  @for (chip of row.tools; track chip.ref) {
                                    <ng-container *ngTemplateOutlet="refChip; context: { $implicit: chip, list: list }" />
                                  }
                                </ul>
                              </li>
                            }
                          }
                        </ul>
                      } @else {
                        <p class="mt-2 text-sm/6 text-gray-500 dark:text-gray-400">None</p>
                      }
                    }
                    <ng-container *ngTemplateOutlet="findings; context: { $implicit: issuesFor(fieldForList[list.name]) }" />
                  </div>
                }
              </div>

              <div class="space-y-3 rounded-2xl border border-gray-200 p-4 dark:border-gray-700">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 id="pa-tool-picker-label" class="text-sm/6 font-medium text-gray-900 dark:text-white">Choose {{ activeListLabel() }} tools</h3>
                  <div role="group" aria-label="List to choose for" class="ml-auto flex flex-wrap gap-1.5">
                    @for (list of toolLists; track list.name) {
                      <button type="button" [attr.aria-pressed]="activeList() === list.name" (click)="activeList.set(list.name)" [class]="SEGMENT">
                        {{ list.label }}
                      </button>
                    }
                  </div>
                </div>
                @if (toolsLoading()) {
                  <p role="status" class="text-sm/6 text-gray-600 dark:text-gray-400">Loading the tool catalog…</p>
                } @else if (toolsError()) {
                  <p role="alert" class="text-sm/6 text-state-danger-700 dark:text-state-danger-300">Couldn't load the tool catalog. The lists above are kept as they are.</p>
                } @else {
                  <app-tool-selector
                    [items]="toolItems()"
                    [selected]="activeSelection()"
                    (selectedChange)="setListSelection($event)"
                    labelledBy="pa-tool-picker-label"
                    describedBy="pa-tools-blurb"
                    helperText="A tool already in another list can't be added here. Open a server to choose some of its tools."
                    emptyText="No tools in the catalog."
                    maxHeight="sm"
                  />
                }
              </div>

              <div>
                <h3 id="pa-loop-label" [class]="LABEL">Loop checks</h3>
                <p id="pa-loop-sources-hint" [class]="HINT">
                  For each source that can carry an open loop, the read call that checks one, such as a mail tool's
                  get-thread. It must only read: a server's tool needs Read-only ticked on its catalog entry. A user who
                  connects the source gets the call as a required tool, so their brief can check a loop before it
                  reminds them.
                </p>
                @if (loopRows().length) {
                  <ul class="mt-2 divide-y divide-gray-200 rounded-2xl border border-gray-200 dark:divide-gray-700 dark:border-gray-700" aria-labelledby="pa-loop-label">
                    @for (row of loopRows(); track row.loop.source; let i = $index) {
                      <li class="flex items-center gap-3 px-3 py-2">
                        <span class="min-w-0 flex-1">
                          <span class="block text-sm/6 font-medium break-all text-gray-900 dark:text-white" [title]="row.loop.readTool">{{ row.label }}</span>
                          <span class="block text-xs/5" [class]="row.markTone === 'ok' ? 'text-gray-600 dark:text-gray-400' : 'text-state-warning-800 dark:text-state-warning-200'">{{ row.mark }}</span>
                        </span>
                        <button type="button" (click)="removeLoop(i)" [class]="BUTTON" [attr.aria-label]="'Remove loop check ' + row.label">
                          <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                          Remove
                        </button>
                      </li>
                    }
                  </ul>
                }
                @if (!toolsLoading() && !toolsError()) {
                  <app-blueprint-call-picker
                    class="mt-3"
                    [sources]="loopCallSources()"
                    sourceLabel="Source"
                    callLabel="Read call"
                    addLabel="Add loop check"
                    (picked)="addLoop($event)"
                  />
                }
                <ng-container *ngTemplateOutlet="findings; context: { $implicit: issuesFor('loopSources') }" />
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
                      <h3 [id]="'pa-s-act-' + i" [class]="LABEL">Act without asking</h3>
                      <p [class]="HINT">Tools this schedule may run without asking first. Everything else that writes asks.</p>
                      @if (group.controls.actWithoutAsking.value.length) {
                        <ul class="mt-2 flex flex-wrap gap-1.5" [attr.aria-labelledby]="'pa-s-act-' + i">
                          @for (entry of group.controls.actWithoutAsking.value; track entry) {
                            <li [class]="CHIP">
                              <span class="min-w-0 break-all" [title]="entry">{{ actLabel(entry) }}</span>
                              <button
                                type="button"
                                (click)="removeAct(i, entry)"
                                [attr.aria-label]="'Remove ' + actLabel(entry) + ' from schedule ' + (i + 1)"
                                class="-mr-1 flex size-5 shrink-0 items-center justify-center rounded-full hover:bg-black/10 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500 dark:hover:bg-white/15"
                              >
                                <ng-icon name="heroXMark" class="size-3.5" aria-hidden="true" />
                              </button>
                            </li>
                          }
                        </ul>
                      }
                      @if (!toolsLoading() && !toolsError()) {
                        <app-blueprint-call-picker
                          class="mt-2"
                          [sources]="actCallSources()"
                          sourceLabel="Tool"
                          callLabel="Action"
                          [addLabel]="'Add an action to schedule ' + (i + 1)"
                          (picked)="addAct(i, $event)"
                        />
                      }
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

            <ng-container *ngTemplateOutlet="findings; context: { $implicit: issuesFor('schedules.actWithoutAsking') }" />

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

    <!-- A field's own check findings, beside it; the Publish panel lists them all. -->
    <ng-template #refChip let-chip let-list="list">
      <li [class]="chip.missing ? CHIP_MISSING : CHIP">
        <span class="min-w-0 [overflow-wrap:anywhere]" [title]="chip.ref">{{ chip.label }}@if (chip.missing) { <span class="font-normal"> · not in the catalog</span> }</span>
        <button
          type="button"
          (click)="removeRef(list.name, chip.ref)"
          [attr.aria-label]="'Remove ' + chip.fullLabel + ' from ' + list.label"
          class="-mr-1 flex size-5 shrink-0 items-center justify-center rounded-full hover:bg-black/10 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500 dark:hover:bg-white/15"
        >
          <ng-icon name="heroXMark" class="size-3.5" aria-hidden="true" />
        </button>
      </li>
    </ng-template>

    <ng-template #findings let-issues>
      @if (issues.length) {
        <ul class="mt-2 space-y-1" aria-label="Findings">
          @for (issue of issues; track issue.code + issue.message) {
            <li class="text-xs/5" [class]="issue.blocking ? 'text-state-danger-700 dark:text-state-danger-300' : 'text-state-warning-800 dark:text-state-warning-200'">
              <span class="font-semibold">{{ issue.blocking ? 'Must fix' : 'Note' }}:</span> {{ issue.message }}
            </li>
          }
        </ul>
      }
    </ng-template>
  `,
})
export class BlueprintEditorPage {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly service = inject(PersonalAssistantsAdminService);
  private readonly roleOptions = inject(RoleOptionsService);
  private readonly managedModels = inject(ManagedModelsService);
  private readonly adminTools = inject(AdminToolService);
  private readonly toast = inject(ToastService);
  private readonly injector = inject(Injector);
  private readonly fb = inject(FormBuilder).nonNullable;

  protected readonly INPUT = INPUT;
  protected readonly LABEL = LABEL;
  protected readonly HINT = HINT;
  protected readonly WEEKDAYS = WEEKDAYS;
  protected readonly BUTTON = BUTTON;
  protected readonly PRIMARY = PRIMARY;
  protected readonly CHIP = CHIP;
  protected readonly CHIP_MISSING = CHIP_MISSING;
  protected readonly SEGMENT = SEGMENT;
  protected readonly toolLists = TOOL_LISTS;
  protected readonly fieldForList = FIELD_FOR_LIST;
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

  protected readonly roles = computed(() => this.roleOptions.getRoles());

  protected readonly form = this.fb.group({
    name: ['', [Validators.required, Validators.maxLength(100)]],
    emoji: [''],
    description: [''],
    aboutPrompt: [''],
    instructions: [''],
    modelId: [''],
    memoryTemplate: ['chief-of-staff'],
    required: this.fb.control<string[]>([]),
    recommended: this.fb.control<string[]>([]),
    forbidden: this.fb.control<string[]>([]),
    loopSources: this.fb.control<LoopSource[]>([]),
    schedules: this.fb.array<ScheduleForm>([]),
    standingInstructions: [''],
  });

  protected get schedules(): FormArray<ScheduleForm> {
    return this.form.controls.schedules;
  }

  // ---- catalogs ----------------------------------------------------------------------
  //
  // A blueprint is for other people, so it picks from the admin catalogs (every model and
  // tool), never from what the admin's own roles grant.

  private readonly modelIdValue = toSignal(this.form.controls.modelId.valueChanges, {
    initialValue: this.form.controls.modelId.value,
  });

  private readonly catalogModels = computed<ManagedModel[]>(() => this.managedModels.getManagedModels());
  protected readonly modelsLoading = computed(
    () => !this.managedModels.modelsResource.hasValue() && this.managedModels.modelsResource.isLoading(),
  );
  protected readonly modelsError = computed(() => this.managedModels.modelsResource.error() != null);

  /** The enabled catalog models, by provider then name. */
  protected readonly modelGroups = computed(() => {
    const byProvider = new Map<string, ManagedModel[]>();
    for (const m of this.catalogModels()) {
      if (!m.enabled) continue;
      const bucket = byProvider.get(m.providerName);
      if (bucket) bucket.push(m);
      else byProvider.set(m.providerName, [m]);
    }
    return [...byProvider.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([provider, models]) => ({
        provider,
        models: [...models].sort((a, b) => a.modelName.localeCompare(b.modelName)),
      }));
  });

  protected readonly currentModel = computed(
    () => this.catalogModels().find((m) => m.modelId === this.modelIdValue()) ?? null,
  );

  /** The stored model id when the catalog has no row for it: kept, and marked. */
  protected readonly strayModelId = computed(() => {
    const id = this.modelIdValue();
    return id && !this.currentModel() ? id : null;
  });

  protected readonly toolsLoading = computed(
    () => !this.adminTools.toolsResource.hasValue() && this.adminTools.toolsResource.isLoading(),
  );
  protected readonly toolsError = computed(() => this.adminTools.toolsResource.error() != null);

  private readonly catalog = computed(() => new Map(this.adminTools.getTools().map((t) => [t.toolId, t])));

  /** Catalog tools by category then name, the order the pickers list them in. */
  private readonly sortedTools = computed(() =>
    [...this.adminTools.getTools()].sort(
      (a, b) => a.category.localeCompare(b.category) || a.displayName.localeCompare(b.displayName),
    ),
  );

  // ---- tool lists ----------------------------------------------------------------------

  private readonly tools = toSignal(
    merge(
      this.form.controls.required.valueChanges,
      this.form.controls.recommended.valueChanges,
      this.form.controls.forbidden.valueChanges,
    ).pipe(map(() => this.currentTools())),
    { initialValue: this.currentTools() },
  );

  protected readonly activeList = signal<ToolListName>('required');
  protected readonly activeListLabel = computed(
    () => TOOL_LISTS.find((l) => l.name === this.activeList())?.label.toLowerCase() ?? '',
  );
  protected readonly activeSelection = computed<ReadonlySet<string>>(() => new Set(this.tools()[this.activeList()]));

  protected readonly chips = computed<Record<ToolListName, ChipRow[]>>(() => {
    const tools = this.tools();
    return {
      required: this.chipRows(tools.required),
      recommended: this.chipRows(tools.recommended),
      forbidden: this.chipRows(tools.forbidden),
    };
  });

  /** Groups opened (or, past `GROUP_OPEN_MAX`, closed) by hand, keyed `list:base`. */
  private readonly toggledGroups = signal<ReadonlySet<string>>(new Set());

  protected groupOpen(list: ToolListName, base: string, size: number): boolean {
    // Open by default up to `GROUP_OPEN_MAX` tools; a toggle flips that.
    return this.toggledGroups().has(`${list}:${base}`) === size > GROUP_OPEN_MAX;
  }

  protected toggleGroup(list: ToolListName, base: string): void {
    const key = `${list}:${base}`;
    this.toggledGroups.update((keys) => {
      const next = new Set(keys);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  }

  protected groupDomId(list: ToolListName, base: string): string {
    return `pa-group-${list}-${base.replace(/[^A-Za-z0-9_-]/g, '_')}`;
  }

  /**
   * The selector's rows for the list being edited. A tool another list holds whole can't
   * be added; one whose server tools another list holds some of can be, as its other tools
   * (`resolveListSelection`), and those tools can't be turned on here.
   */
  protected readonly toolItems = computed<ToolSelectorItem[]>(() => {
    const tools = this.tools();
    const list = this.activeList();
    const others = TOOL_LISTS.filter((l) => l.name !== list);
    return this.sortedTools().map((tool) => {
      const id = tool.toolId;
      const wholeIn = others.find((l) => tools[l.name].includes(id));
      const someIn = others.find((l) => tools[l.name].some((ref) => refBase(ref) === id));
      const children = (serverEntries(tool) ?? []).map((entry) => {
        const holder = others.find((l) => tools[l.name].some((ref) => refsCollide(ref, `${id}::${entry.name}`)));
        return {
          name: entry.name,
          ...splitToolDescription(entry.description ?? ''),
          addBlocked: !!holder,
          note: holder ? `In ${holder.label}` : undefined,
        };
      });
      const offForList = tool.status === 'disabled' && list !== 'forbidden';
      const noToolLeft = !wholeIn && !!someIn && !children.some((c) => !c.addBlocked);
      let note: string | undefined;
      if (wholeIn) note = `In ${wholeIn.label}`;
      else if (someIn) note = `Some of its tools are in ${someIn.label}`;
      else if (offForList) note = 'Disabled in the catalog';
      return {
        id,
        name: tool.displayName,
        description: tool.description,
        group: tool.category,
        badge: tool.status !== 'active' ? tool.status.replace('_', ' ') : undefined,
        note,
        addBlocked: !!wholeIn || noToolLeft || offForList,
        children,
      };
    });
  });

  // ---- loop checks ---------------------------------------------------------------------

  protected readonly loopSources = toSignal(this.form.controls.loopSources.valueChanges, {
    initialValue: this.form.controls.loopSources.value,
  });

  protected readonly loopRows = computed(() =>
    this.loopSources().map((loop) => {
      const tool = this.catalog().get(loop.source);
      const name = refToolName(loop.readTool);
      const label = tool ? (name ? `${tool.displayName} › ${name}` : tool.displayName) : loop.readTool;
      let mark = 'Built-in';
      let markTone: 'ok' | 'warn' = 'ok';
      if (!tool) {
        mark = this.toolsLoading() ? '' : 'Not in the catalog';
        markTone = 'warn';
      } else {
        const entries = serverEntries(tool);
        if (entries !== null) {
          const entry = entries.find((e) => e.name === name);
          const read = entry ? readMark(entry) : null;
          mark = read ? READ_MARK_GROUP[read] : name ? 'Not in the server’s tool list' : 'Names the whole server';
          markTone = read === 'read-only' ? 'ok' : 'warn';
        }
      }
      return { loop, label, mark, markTone };
    }),
  );

  /** Sources for a new loop check: one each, never a forbidden call. */
  protected readonly loopCallSources = computed<CallSource[]>(() => {
    const forbidden = this.tools().forbidden;
    const taken = new Set(this.loopSources().map((l) => l.source));
    const isForbidden = (ref: string) => forbidden.some((f) => refsCollide(f, ref));
    return this.sortedTools().map((tool) => {
      const entries = serverEntries(tool);
      const calls =
        entries === null
          ? null
          : [...entries]
              .sort((a, b) => READ_MARK_ORDER[readMark(a)] - READ_MARK_ORDER[readMark(b)])
              .map<CallOption>((e) => ({
                name: e.name,
                group: READ_MARK_GROUP[readMark(e)],
                disabled: isForbidden(`${tool.toolId}::${e.name}`),
              }));
      const whollyForbidden = forbidden.includes(tool.toolId) || (entries === null && isForbidden(tool.toolId));
      let note: string | undefined;
      if (taken.has(tool.toolId)) note = 'has a loop check';
      else if (whollyForbidden) note = 'forbidden';
      else if (tool.status === 'disabled') note = 'disabled';
      return {
        id: tool.toolId,
        name: tool.displayName,
        group: tool.category,
        calls,
        disabled: !!note,
        note,
      };
    });
  });

  /** Sources for a schedule's Act without asking: each server's tools, writes first. */
  protected readonly actCallSources = computed<CallSource[]>(() =>
    this.sortedTools().map((tool) => {
      const entries = serverEntries(tool);
      return {
        id: tool.toolId,
        name: tool.displayName,
        group: tool.category,
        calls:
          entries === null
            ? null
            : [...entries]
                .sort((a, b) => Number(!a.writes) - Number(!b.writes))
                .map<CallOption>((e) => ({ name: e.name, group: e.writes ? 'Writes' : 'Other tools' })),
      };
    }),
  );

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
      required: [...content.tools.required],
      recommended: [...content.tools.recommended],
      forbidden: [...content.tools.forbidden],
      loopSources: (content.loopSources ?? []).map(l => ({ ...l })),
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
      actWithoutAsking: this.fb.control<string[]>([...(s?.actWithoutAsking ?? [])]),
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

  // ---- tool, loop and action edits ------------------------------------------------------

  private currentTools(): BlueprintTools {
    const c = this.form.controls;
    return { required: c.required.value, recommended: c.recommended.value, forbidden: c.forbidden.value };
  }

  private refChip(ref: string): RefChip {
    const tool = this.catalog().get(refBase(ref));
    const name = refToolName(ref);
    if (!tool) return { ref, label: ref, fullLabel: ref, missing: !this.toolsLoading() };
    const entries = serverEntries(tool);
    const missingTool = !!name && !!entries?.length && !entries.some((e) => e.name === name);
    const fullLabel = name ? `${tool.displayName} › ${name}` : tool.displayName;
    return { ref, label: fullLabel, fullLabel, missing: missingTool };
  }

  /** A list's refs as chips, two or more tools of one server grouped where the first sits. */
  private chipRows(refs: readonly string[]): ChipRow[] {
    const scoped = new Map<string, string[]>();
    for (const ref of refs) {
      if (refToolName(ref)) scoped.set(refBase(ref), [...(scoped.get(refBase(ref)) ?? []), ref]);
    }
    const rows: ChipRow[] = [];
    const placed = new Set<string>();
    for (const ref of refs) {
      const base = refBase(ref);
      const siblings = refToolName(ref) ? scoped.get(base)! : [];
      if (siblings.length < 2) {
        rows.push({ kind: 'chip', chip: this.refChip(ref) });
        continue;
      }
      if (placed.has(base)) continue;
      placed.add(base);
      const tool = this.catalog().get(base);
      rows.push({
        kind: 'group',
        base,
        label: tool?.displayName ?? base,
        missing: !tool && !this.toolsLoading(),
        tools: siblings.map((r) => ({ ...this.refChip(r), label: refToolName(r)! })),
      });
    }
    return rows;
  }

  private serverToolNames(toolId: string): string[] {
    return (serverEntries(this.catalog().get(toolId)) ?? []).map((e) => e.name);
  }

  private markEdited(): void {
    this.form.markAsDirty();
    this.formDirty.set(true);
  }

  protected setListSelection(next: ReadonlySet<string>): void {
    const list = this.activeList();
    const refs = resolveListSelection(this.tools(), list, next, (id) => this.serverToolNames(id));
    this.form.controls[list].setValue(refs);
    this.markEdited();
  }

  protected removeRef(list: ToolListName, ref: string): void {
    this.removeRefs(list, [ref]);
  }

  protected removeGroup(list: ToolListName, tools: readonly RefChip[]): void {
    this.removeRefs(list, tools.map((t) => t.ref));
  }

  private removeRefs(list: ToolListName, refs: readonly string[]): void {
    const gone = new Set(refs);
    const control = this.form.controls[list];
    control.setValue(control.value.filter((r) => !gone.has(r)));
    this.markEdited();
    this.focusAfterRender(`pa-list-${list}`);
  }

  protected addLoop(picked: PickedCall): void {
    const control = this.form.controls.loopSources;
    if (control.value.some((l) => l.source === picked.source)) return;
    const readTool = picked.toolName ? `${picked.source}::${picked.toolName}` : picked.source;
    control.setValue([...control.value, { source: picked.source, readTool }]);
    this.markEdited();
  }

  protected removeLoop(index: number): void {
    const control = this.form.controls.loopSources;
    control.setValue(control.value.filter((_, i) => i !== index));
    this.markEdited();
    this.focusAfterRender('pa-loop-label');
  }

  protected actLabel(entry: string): string {
    const { source, toolName } = parseActEntry(entry);
    const tool = this.catalog().get(source);
    if (!tool) return entry;
    return serverEntries(tool) === null ? tool.displayName : `${tool.displayName} › ${toolName}`;
  }

  protected addAct(index: number, picked: PickedCall): void {
    const control = this.schedules.at(index).controls.actWithoutAsking;
    // A built-in is exempted by the name it's called by, which is its catalog id.
    const entry = actEntry(picked.source, picked.toolName ?? picked.source);
    if (control.value.includes(entry)) return;
    control.setValue([...control.value, entry]);
    this.markEdited();
  }

  protected removeAct(index: number, entry: string): void {
    const control = this.schedules.at(index).controls.actWithoutAsking;
    control.setValue(control.value.filter((e) => e !== entry));
    this.markEdited();
    this.focusAfterRender(`pa-s-act-${index}`);
  }

  /** A removed chip takes its button with it, so focus goes to its list instead of the page. */
  private focusAfterRender(id: string): void {
    afterNextRender(
      () => {
        const el = document.getElementById(id);
        if (!el) return;
        if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
        el.focus();
      },
      { injector: this.injector },
    );
  }

  /** Findings on one field of the saved draft, shown beside it. */
  protected issuesFor(field: string): BlueprintIssue[] {
    return this.shownIssues().filter((issue) => issue.field === field);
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
        required: [...v.required],
        recommended: [...v.recommended],
        forbidden: [...v.forbidden],
      },
      loopSources: v.loopSources.map(l => ({ ...l })),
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
          actWithoutAsking: [...s.actWithoutAsking],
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
