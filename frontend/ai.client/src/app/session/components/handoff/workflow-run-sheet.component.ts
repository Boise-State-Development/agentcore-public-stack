import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  DestroyRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowRight,
  heroArrowUpTray,
  heroChevronRight,
  heroDocumentArrowUp,
  heroMinusCircle,
  heroPaperClip,
  heroXMark,
} from '@ng-icons/heroicons/outline';

import { AgentIconComponent } from '../../../agents/components/agent-icon.component';
import { AgentMentionService } from '../../../agents/services/agent-mention.service';
import { FEATURES } from '../../../services/features';
import {
  ALLOWED_EXTENSIONS,
  FileTooLargeError,
  FileUploadService,
  InvalidFileTypeError,
  formatBytes,
} from '../../../services/file-upload/file-upload.service';
import { pinnedVersionLine } from '../../../services/workflows/workflow-pins';
import { ChecklistStepIconComponent } from '../../../workflows/components/checklist-step-icon.component';
import { PromptStepIconComponent } from '../../../workflows/components/prompt-step-icon.component';
import { SpinnerComponent } from '../../../components/spinner/spinner.component';
import { formatFileSize } from '../../services/handoff/handoff-prompt';
import { MAX_SHARED_FILES } from '../../services/handoff/handoff.models';
import {
  ESTIMATE_SCOPE,
  checklistEstimate,
  estimateFile,
  estimateRunInputUsd,
  formatEstimateUsd,
  promptEstimate,
} from '../../services/handoff/workflow-run-estimate';
import { RunReviewStep, RunReviewWorkflowStep, RunShareableFile } from '../../services/handoff/workflow-run.models';
import { WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import {
  WorkflowRunService,
  canStart,
  keptSteps,
  readersOf,
  removalOf,
  stepRequest,
  stepsLabel,
} from '../../services/handoff/workflow-run.service';
import { ModelService } from '../../services/model/model.service';
import { WorkflowGraphComponent } from '../../../workflows/components/workflow-graph.component';
import { MAX_WORKFLOW_STEPS } from '../../../workflows/workflow.models';
import { canEditWorkflow, locksRequest } from '../../../services/workflows/workflow.models';
import { reviewGraph } from '../../services/handoff/workflow-run-graph';
import { fieldSetsLabel, isModelStepKind, promptWorkerLabel, stepNameLabel } from '../../services/handoff/workflow-run-progress';

/** One step as the sheet renders it. */
interface StepRow {
  step: RunReviewStep;
  /** The Agent's name, or for a saved step the starter can't use, a stand-in naming the step. */
  label: string;
  modelName: string;
  emoji?: string;
  iconUrl?: string;
  ownRequest: boolean;
  /** A prompt step (workflow-designer §21.3) or a checklist step (§22.3): model calls, no Agent, no card. */
  prompt: boolean;
  /** A checklist step: its text is guidance, never the shared request, and it is drawn with its own mark. */
  checklist: boolean;
  /** A saved workflow's step whose Agent (or model) the starter can't use (§11, §21.3). */
  unavailable: boolean;
  /** Why, in the sheet's words. */
  unavailableCopy: string;
  /** The saved step's name, for Mark as reviewed. */
  stepName?: string;
  /** "This Agent has changed since it was added…" (§10), when it has and the step isn't pinned. */
  changedLine?: string;
  /** A pinned step's line (§23.2): "Uses version 3.", and the current published one when it differs. */
  pinLine?: string;
  /** Use version P: the Agent's current published version, which the step can be moved to. */
  offerVersion?: number;
  /** The kept steps that read this one, which Remove takes with it (PR-D.5a), as the sheet names them. */
  readers: string[];
}

/**
 * The run sheet: several `@`-mentioned Agents reviewed once (docs/specs/workflow-runs.md §4, §20.1).
 *
 * The single review sheet's look and controls, widened (`HandoffReviewSheetComponent` is left as it
 * is): a labelled region above the composer, never a modal, so the thread the card comes from
 * stays readable. The shared request on top is every step's request until that step's own Edit is
 * used. One card for every step, with the single sheet's Preview / Edit / Remove; Preview asks
 * which step, because the requests may differ. The files are the single sheet's checkboxes, and
 * every step gets the ticked ones. One primary button starts the kept steps. Esc cancels.
 *
 * A saved workflow that takes files leads with them (#2786): a drop zone first, its default request
 * folded away, and for a one-file workflow Start says why it is off until the file is there.
 */
@Component({
  selector: 'app-workflow-run-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    FormsModule,
    NgIcon,
    NgTemplateOutlet,
    SpinnerComponent,
    AgentIconComponent,
    PromptStepIconComponent,
    ChecklistStepIconComponent,
    WorkflowGraphComponent,
  ],
  providers: [
    provideIcons({ heroArrowRight, heroArrowUpTray, heroChevronRight, heroDocumentArrowUp, heroMinusCircle, heroPaperClip, heroXMark }),
  ],
  host: { '(keydown.escape)': 'cancel()' },
  template: `
    @if (review(); as r) {
      <section
        #sheet
        role="region"
        [attr.aria-label]="title()"
        tabindex="-1"
        [style.max-height.px]="fitMaxHeight()"
        (dragover)="onSheetDragOver($event)"
        (drop)="onSheetDrop($event)"
        class="mb-2 flex max-h-[min(42rem,calc(100dvh-14rem))] flex-col rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-700 dark:bg-gray-900"
      >
        <div class="shrink-0 border-b border-gray-200 px-4 pt-4 pb-3 dark:border-gray-700">
        <div class="flex items-start justify-between gap-3">
          <h2 class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ title() }}</h2>
          <button
            type="button"
            (click)="cancel()"
            class="rounded-sm p-0.5 text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200"
            aria-label="Cancel handoff"
          >
            <ng-icon name="heroXMark" class="size-4" aria-hidden="true" />
          </button>
        </div>
        <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">{{ subtitle() }}</p>
        </div>

        <!-- The body scrolls between the fixed header and footer, so Start never leaves the screen. -->
        <div class="min-h-0 flex-1 overflow-y-auto px-4 pb-3" data-testid="run-sheet-body">

        <!-- Always present, so a screen reader hears the upload start, finish or fail (#2786). -->
        <p class="sr-only" aria-live="polite" data-testid="run-file-announce">{{ uploadAnnouncement() }}</p>

        <!-- What the workflow is for, and any disclaimer (#2787): plain text, read before the file, steps and Start. -->
        @if (description(); as text) {
          <div class="mt-3 rounded-2xl bg-gray-50 px-3 py-2 dark:bg-white/5">
            <h3 class="sr-only">About this workflow</h3>
            <p class="text-sm/6 break-words text-gray-700 dark:text-gray-300" data-testid="run-description">{{ text }}</p>
          </div>
        }

        <!-- A workflow that takes files leads with them (#2786): the drop zone, then what is ticked. -->
        @if (leadsWithFile() && r.phase !== 'error') {
          <input
            #filePicker
            type="file"
            class="hidden"
            tabindex="-1"
            aria-hidden="true"
            [accept]="acceptedFileTypes"
            [multiple]="fileRule() === 'any'"
            (change)="onFilePicked($event)"
            data-testid="run-file-input"
          />
          <div
            data-testid="run-file-drop"
            (dragenter)="onDragEnter($event)"
            (dragover)="onDragOver($event)"
            (dragleave)="onDragLeave()"
            (drop)="onDrop($event)"
            class="mt-3 rounded-2xl border-2 border-dashed transition-colors motion-reduce:transition-none"
            [class]="
              dragging()
                ? 'border-primary-accessible bg-primary-50 dark:border-primary-accessible-dark dark:bg-primary-900/30'
                : 'border-gray-300 bg-gray-50 dark:border-gray-600 dark:bg-white/5'
            "
            [attr.data-dragging]="dragging() ? 'true' : null"
          >
            @if (fileAttached()) {
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
                <ng-icon name="heroArrowUpTray" class="size-5 shrink-0 text-gray-500 dark:text-gray-400" aria-hidden="true" />
                <p class="min-w-0 flex-1 text-sm/6 text-gray-700 dark:text-gray-300">
                  {{ fileRule() === 'one' ? 'Drop a different file here, or' : 'Drop more files here, or' }}
                </p>
                <ng-container [ngTemplateOutlet]="attachButton" />
              </div>
            } @else {
              <div class="flex flex-col items-center gap-2 px-4 py-6 text-center">
                <ng-icon name="heroDocumentArrowUp" class="size-8 text-gray-500 dark:text-gray-400" aria-hidden="true" />
                <p class="line-clamp-3 text-sm/6 font-semibold text-gray-900 dark:text-white" [attr.title]="dropHeading()" data-testid="run-file-heading">{{ dropHeading() }}</p>
                <p class="text-xs/5 text-gray-600 dark:text-gray-400">{{ dropHint() }}</p>
                <ng-container [ngTemplateOutlet]="attachButton" />
              </div>
            }
          </div>
          <ng-template #attachButton>
            <button
              type="button"
              class="inline-flex min-h-11 items-center gap-1.5 rounded-2xl border border-gray-300 bg-white px-4 text-sm/6 font-medium text-gray-900 shadow-xs hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-accessible disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:hover:bg-gray-700 dark:focus-visible:outline-primary-accessible-dark"
              [disabled]="uploading().length > 0 || r.phase === 'starting'"
              (click)="openFilePicker()"
              data-testid="run-file-attach"
            >
              <ng-icon name="heroPaperClip" class="size-4" aria-hidden="true" />
              {{ attachLabel() }}
            </button>
          </ng-template>
          <!-- Not live regions themselves: the one above says each of these once, politely. -->
          @if (uploading().length) {
            <p class="mt-2 flex items-center gap-2 text-sm/6 text-gray-600 dark:text-gray-400" aria-hidden="true">
              <app-spinner size="sm" />
              Uploading {{ joinNames(uploading()) }}…
            </p>
          }
          @if (uploadNote()) {
            <p class="mt-2 text-xs/5 text-gray-600 dark:text-gray-400">{{ uploadNote() }}</p>
          }
          @if (uploadError()) {
            <p class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-300" data-testid="run-file-error">{{ uploadError() }}</p>
          }
          <ng-container [ngTemplateOutlet]="fileList" />
        }

        @if (requestLocked()) {
          <!-- #2822: the author locked the request, so there is nothing to read or change here. -->
          <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300" data-testid="run-request-locked">This workflow runs with its built-in instructions. You can chat once it starts.</p>
        } @else {
        @if (requestCollapsible()) {
          <button
            type="button"
            class="mt-3 flex min-h-11 w-full items-center gap-1.5 rounded-lg text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-accessible dark:focus-visible:outline-primary-accessible-dark"
            [attr.aria-expanded]="requestOpen()"
            [attr.aria-controls]="requestOpen() ? requestId : null"
            data-testid="run-request-toggle"
            (click)="requestShown.set(!requestShown())"
          >
            <ng-icon name="heroChevronRight" class="size-4 shrink-0 text-gray-600 transition-transform motion-reduce:transition-none dark:text-gray-400" [class.rotate-90]="requestOpen()" aria-hidden="true" />
            <span class="shrink-0 text-xs font-medium text-gray-700 dark:text-gray-300">Request</span>
            @if (!requestOpen()) {
              <span class="min-w-0 truncate text-xs/5 text-gray-600 dark:text-gray-400">· {{ requestSummary() }}</span>
            }
          </button>
        } @else {
          <label [attr.for]="requestId" class="mt-3 block text-xs font-medium text-gray-700 dark:text-gray-300">
            Request
          </label>
        }
        @if (requestOpen()) {
        <textarea
          [id]="requestId"
          [attr.aria-label]="requestCollapsible() ? 'Request' : null"
          rows="2"
          class="mt-1 block w-full resize-y rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500/30 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
          [ngModel]="r.request"
          (ngModelChange)="runs.setRequest(sessionId(), $event)"
          [disabled]="r.phase === 'starting'"
        ></textarea>
        }
        }

        @switch (r.phase) {
          @case ('loading') {
            <p class="mt-3 flex items-center gap-2 text-sm/6 text-gray-600 dark:text-gray-400" role="status">
              <app-spinner size="sm" />
              Preparing context from this conversation…
            </p>
          }
          @case ('error') {
            <p class="mt-3 text-sm/6 text-state-danger-700 dark:text-state-danger-300" role="alert">{{ r.error }}</p>
          }
          @default {
            <ul role="list" class="mt-3 divide-y divide-gray-200 border-y border-gray-200 dark:divide-gray-700 dark:border-gray-700">
              @for (row of stepRows(); track row.step.stepId) {
                <li class="py-2">
                  <div class="flex items-center gap-3">
                    @if (row.checklist) {
                      <app-checklist-step-icon [size]="28" />
                    } @else if (row.prompt) {
                      <app-prompt-step-icon [size]="28" />
                    } @else {
                      <app-agent-icon [agentId]="row.step.agentId" [iconUrl]="row.iconUrl" [emoji]="row.emoji" [size]="28" />
                    }
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-sm/6 font-medium text-gray-900 dark:text-white">{{ row.label }}</p>
                      @if (row.unavailable) {
                        @if (row.prompt) {
                          <p class="truncate text-xs/5 text-gray-600 dark:text-gray-400">{{ row.modelName }}</p>
                        }
                        <p class="text-xs/5 text-state-danger-700 dark:text-state-danger-300">{{ row.unavailableCopy }}</p>
                      } @else {
                        <!-- A model step's line names its kind, model and sets: it wraps on a phone rather than cut them off. -->
                        <p class="text-xs/5 text-gray-600 dark:text-gray-400" [class.truncate]="!row.prompt" [class.break-words]="row.prompt">
                          {{ row.modelName }}@if (row.ownRequest) { · {{ row.checklist ? 'Guidance' : 'Own request' }} }
                        </p>
                      }
                    </div>
                    @if (!row.unavailable && !requestLocked()) {
                    <button
                      type="button"
                      class="text-sm/6 font-medium text-primary-accessible underline-offset-2 dark:text-primary-accessible-dark hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50"
                      [attr.aria-expanded]="editingStep() === row.step.stepId"
                      [attr.aria-controls]="stepEditorId(row.step.stepId)"
                      [attr.aria-label]="(row.checklist ? 'Edit the guidance for ' : 'Edit the request for ') + row.label"
                      [disabled]="r.phase === 'starting'"
                      (click)="toggleStepEditor(row.step.stepId)"
                    >
                      {{ editingStep() === row.step.stepId ? 'Done' : 'Edit' }}
                    </button>
                    }
                    @if (stepRows().length > 1) {
                      <button
                        type="button"
                        [id]="removeId(row.step.stepId)"
                        class="rounded-sm p-0.5 text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200"
                        [attr.aria-label]="removeLabel(row)"
                        [disabled]="r.phase === 'starting'"
                        (click)="removeStep(row.step.stepId)"
                      >
                        <ng-icon name="heroMinusCircle" class="size-5" aria-hidden="true" />
                      </button>
                    }
                  </div>
                  @if (row.pinLine || row.offerVersion) {
                    <div class="mt-1 pl-10 text-xs/5 text-gray-600 dark:text-gray-400">
                      @if (row.pinLine) {
                        <p>{{ row.pinLine }}</p>
                      }
                      @if (row.offerVersion; as offer) {
                        <button
                          type="button"
                          class="mt-0.5 font-medium text-primary-accessible underline-offset-2 dark:text-primary-accessible-dark hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50"
                          [disabled]="!!r.reviewingStep || r.phase === 'starting'"
                          [attr.aria-label]="'Use version ' + offer + ' of ' + row.label"
                          (click)="useVersion(row)"
                        >
                          {{ r.reviewingStep === row.stepName ? 'Using version ' + offer + '…' : 'Use version ' + offer }}
                        </button>
                      }
                    </div>
                  }
                  @if (row.changedLine; as line) {
                    <div class="mt-1 pl-10 text-xs/5 text-gray-600 dark:text-gray-400">
                      <p>{{ line }}</p>
                      @if (isOwner()) {
                        <button
                          type="button"
                          class="mt-0.5 font-medium text-primary-accessible underline-offset-2 dark:text-primary-accessible-dark hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50"
                          [disabled]="!!r.reviewingStep"
                          [attr.aria-label]="'Mark ' + row.label + ' as reviewed'"
                          (click)="markReviewed(row)"
                        >
                          {{ r.reviewingStep === row.stepName ? 'Marking as reviewed…' : 'Mark as reviewed' }}
                        </button>
                      }
                    </div>
                  }
                  @if (editingStep() === row.step.stepId) {
                    <div [id]="stepEditorId(row.step.stepId)" class="mt-2 pl-8">
                      <label [attr.for]="stepEditorId(row.step.stepId) + '-text'" class="block text-xs font-medium text-gray-700 dark:text-gray-300">
                        {{ row.checklist ? 'Guidance for' : 'Request for' }} {{ row.label }}
                      </label>
                      <textarea
                        [id]="stepEditorId(row.step.stepId) + '-text'"
                        rows="2"
                        class="mt-1 block w-full resize-y rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500/30 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                        [ngModel]="row.step.ownRequest ?? r.request"
                        (ngModelChange)="runs.setStepRequest(sessionId(), row.step.stepId, $event)"
                      ></textarea>
                      @if (row.checklist) {
                        <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">Optional. Added to every field set’s call; the shared request isn’t used.</p>
                      } @else if (row.ownRequest) {
                        <button
                          type="button"
                          class="mt-1 text-sm/6 font-medium text-primary-accessible underline-offset-2 dark:text-primary-accessible-dark hover:underline"
                          (click)="runs.setStepRequest(sessionId(), row.step.stepId, null)"
                        >
                          Use the shared request
                        </button>
                      }
                    </div>
                  }
                </li>
              }
            </ul>
            <p class="text-sm/6 text-gray-700 empty:hidden dark:text-gray-300" [class.mt-2]="!!removalNote()" role="status">{{ removalNote() }}</p>

            @if (r.workflow) {
              <button
                type="button"
                class="mt-2 flex items-center gap-1.5 text-sm/6 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark dark:focus-visible:outline-primary-accessible-dark"
                [attr.aria-expanded]="graphOpen()"
                [attr.aria-controls]="graphOpen() ? graphId : null"
                (click)="graphOpen.set(!graphOpen())"
              >
                <ng-icon name="heroChevronRight" class="size-4 shrink-0 transition-transform motion-reduce:transition-none" [class.rotate-90]="graphOpen()" aria-hidden="true" />
                {{ graphOpen() ? 'Hide the graph' : 'Show as a graph' }}
              </button>
              @if (graphOpen() && graph(); as g) {
                <app-workflow-graph
                  [id]="graphId"
                  class="mt-2 overflow-hidden rounded-xl border border-gray-200 md:h-64 dark:border-gray-700"
                  [stages]="g.stages"
                  [edges]="g.edges"
                  [start]="g.start"
                  [result]="g.result"
                  [stepCount]="g.stepCount"
                  [maxSteps]="maxSteps"
                  label="Graph of the steps to start"
                  mode="run"
                  [status]="g.status"
                  [finished]="g.finished"
                />
              }
            }

            @if (r.phase === 'blocked') {
              <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300" role="status">
                Remove the steps you can't use to continue.
              </p>
            } @else if (hasAgentSteps()) {
            <!-- The one card every Agent step is sent with; a prompt step gets none (§21.3). -->
            <div class="mt-3 rounded-lg bg-gray-50 px-3 py-2 dark:bg-white/5">
              @if (r.brief?.status === 'writing') {
                @if (!r.brief.text) {
                  <p class="flex items-center gap-2 text-sm/6 text-gray-600 dark:text-gray-400" role="status">
                    <app-spinner size="sm" />
                    Writing one brief for all {{ keptCount() }}…
                  </p>
                } @else {
                  <p class="text-sm/6 text-gray-700 dark:text-gray-300" role="status">Writing one brief for all {{ keptCount() }}…</p>
                  <pre tabindex="0" role="region" aria-label="Brief so far" aria-busy="true" class="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 font-mono text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-gray-800 dark:text-gray-200">{{ r.brief.text }}</pre>
                }
                <button type="button" class="mt-2 text-sm/6 font-medium text-primary-accessible underline-offset-2 dark:text-primary-50 hover:underline" (click)="runs.useExcerpt(sessionId())">
                  Use the conversation excerpt instead
                </button>
              } @else if (r.cardRemoved) {
                <p class="flex flex-wrap items-center gap-x-2 text-sm/6 text-gray-600 dark:text-gray-400">
                  No context from this conversation will be sent.
                  <button type="button" class="font-medium text-primary-accessible underline-offset-2 dark:text-primary-50 hover:underline" (click)="runs.setCardRemoved(sessionId(), false)">
                    Add it back
                  </button>
                </p>
              } @else if (!r.card) {
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">This conversation has no context to send yet.</p>
              } @else {
                <button
                  type="button"
                  class="flex w-full items-center gap-1.5 text-left text-sm/6 text-gray-700 dark:text-gray-300"
                  [attr.aria-expanded]="cardOpen()"
                  [attr.aria-controls]="cardId"
                  (click)="cardOpen.set(!cardOpen())"
                >
                  <ng-icon name="heroChevronRight" class="size-4 shrink-0 transition-transform" [class.rotate-90]="cardOpen()" aria-hidden="true" />
                  <span>
                    @if (r.brief?.status === 'written') {
                      One brief for all {{ keptCount() }}
                    } @else {
                      Context from this conversation
                      @if (coverage(); as c) { · {{ c }} }
                    }
                    · ~{{ tokensLabel() }} tokens
                  </span>
                </button>
                @if (cardOpen()) {
                  <div [id]="cardId" class="mt-2">
                    @if (editingCard() && !requestLocked()) {
                      <label [attr.for]="cardEditorId" class="sr-only">Context card</label>
                      <textarea
                        [id]="cardEditorId"
                        rows="10"
                        class="block w-full resize-y rounded-lg border border-gray-300 bg-white px-3 py-2 font-mono text-xs text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500/30 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                        [ngModel]="r.card"
                        (ngModelChange)="runs.setCard(sessionId(), $event)"
                      ></textarea>
                    } @else {
                      <!-- Scrollable, so focusable: keyboard users scroll it with the arrow keys (axe scrollable-region-focusable). -->
                      <pre tabindex="0" role="region" aria-label="Context card" class="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 font-mono text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-gray-800 dark:text-gray-200">{{ r.card }}</pre>
                    }
                    <div class="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm/6">
                      <button type="button" class="font-medium text-primary-accessible underline-offset-2 dark:text-primary-50 hover:underline" (click)="previewOpen.set(!previewOpen())" [attr.aria-expanded]="previewOpen()" [attr.aria-controls]="previewId">
                        {{ previewOpen() ? 'Hide full prompt' : 'Preview full prompt' }}
                      </button>
                      <!-- A locked workflow (#2822) sends the card as written: it can be removed, not rewritten. -->
                      @if (!requestLocked()) {
                      <button type="button" class="font-medium text-primary-accessible underline-offset-2 dark:text-primary-50 hover:underline" (click)="editingCard.set(!editingCard())" data-testid="run-card-edit">
                        {{ editingCard() ? 'Done editing' : 'Edit' }}
                      </button>
                      }
                      <button type="button" class="font-medium text-primary-accessible underline-offset-2 dark:text-primary-50 hover:underline" (click)="runs.setCardRemoved(sessionId(), true)">
                        Remove
                      </button>
                    </div>
                  </div>
                }
              }
              @if (r.brief?.status === 'fallback' && !r.cardRemoved && r.card) {
                <p class="mt-1 text-xs text-gray-600 dark:text-gray-400">{{ fallbackNote() }}</p>
              }
              @if (previewOpen() && ((!r.cardRemoved && r.card) || r.fileIds.length) && r.brief?.status !== 'writing') {
                <div [id]="previewId" class="mt-2">
                  <label [attr.for]="previewPickerId" class="block text-xs font-medium text-gray-700 dark:text-gray-300">Show the prompt for</label>
                  <select
                    [id]="previewPickerId"
                    class="mt-1 block rounded-lg border border-gray-300 bg-white py-1 pr-8 pl-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500/30 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                    [ngModel]="previewStepId()"
                    (ngModelChange)="previewStep.set($event)"
                  >
                    @for (row of stepRows(); track row.step.stepId) {
                      <option [value]="row.step.stepId">{{ row.label }}</option>
                    }
                  </select>
                  <pre tabindex="0" role="region" [attr.aria-label]="'Full prompt ' + previewAgentName() + ' will receive'" class="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 font-mono text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-gray-800 dark:text-gray-200">{{ prompt() }}</pre>
                </div>
              }
            </div>
            }
          }
        }

        <!-- A run of mentions keeps its files here, below the steps; a workflow that takes files lists them under its drop zone. -->
        @if (!leadsWithFile()) {
          <ng-container [ngTemplateOutlet]="fileList" />
        }
        <ng-template #fileList>
        @if (r.files?.length && fileRule() !== 'none') {
          <fieldset class="mt-3">
            <legend class="text-xs font-medium text-gray-700 dark:text-gray-300">Files from this conversation</legend>
            <p [id]="filesHintId" class="text-xs text-gray-600 dark:text-gray-400">
              @if (fileRule() === 'one') {
                @if (hasPromptSteps()) {
                  This workflow takes exactly one file. Tick the one its steps should read.
                } @else {
                  This workflow takes exactly one file. Tick the one every Agent should open.
                }
              } @else if (hasPromptSteps()) {
                Every step that reads the files gets the ones you tick. Up to {{ maxFiles }}.
              } @else {
                Every Agent can open the ones you tick. Up to {{ maxFiles }}.
              }
            </p>
            <ul class="mt-1 space-y-1" [attr.aria-describedby]="filesHintId">
              @for (file of r.files; track file.uploadId) {
                <li>
                  <label class="flex items-center gap-2 text-sm/6 text-gray-800 dark:text-gray-200">
                    <input
                      type="checkbox"
                      class="size-4 rounded-sm border-gray-300 text-primary-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:border-gray-600"
                      [checked]="r.fileIds.includes(file.uploadId)"
                      [disabled]="r.phase === 'starting' || (fileRule() !== 'one' && !r.fileIds.includes(file.uploadId) && r.fileIds.length >= maxFiles)"
                      (change)="toggleFile(file.uploadId, $event)"
                    />
                    <span class="min-w-0 truncate">{{ file.filename }}</span>
                    <span class="shrink-0 text-xs text-gray-600 dark:text-gray-400">{{ fileMeta(file) }}</span>
                  </label>
                </li>
              }
            </ul>
          </fieldset>
        }
        </ng-template>

        @if (attachmentCount() > 0) {
          <p class="mt-2 flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-400">
            <ng-icon name="heroPaperClip" class="size-4" aria-hidden="true" />
            {{ attachmentCount() }} {{ attachmentCount() === 1 ? 'attachment goes' : 'attachments go' }} with every request
          </p>
        }

        @if (r.phase === 'ready' || r.phase === 'starting') {
          <p class="mt-2 text-xs/5 text-gray-600 dark:text-gray-400">{{ estimateLine() }}</p>
        }
        @if (mergeInstruction(); as instruction) {
          <div class="mt-3 rounded-lg bg-gray-50 px-3 py-2 dark:bg-white/5" data-testid="run-merge-notice">
            <p class="text-sm/6 text-gray-800 dark:text-gray-200">
              <span class="font-medium">Then this conversation merges the results:</span> {{ instruction }}
            </p>
            <p class="mt-0.5 text-xs/5 text-gray-600 dark:text-gray-400">
              The merge starts by itself when every Agent finishes, if this conversation is open and
              nothing is typed in its composer. Otherwise the results wait on your composer.
            </p>
          </div>
        }
        @if (r.phase === 'ready' && r.error) {
          <p class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-300" role="alert">{{ r.error }}</p>
        }

        </div>

        <div class="flex shrink-0 items-center justify-end gap-2 border-t border-gray-200 px-4 py-3 dark:border-gray-700" data-testid="run-sheet-footer">
          @if (startReason(); as reason) {
            <p [id]="startReasonId" class="mr-auto text-xs/5 text-gray-600 dark:text-gray-400" data-testid="run-start-reason">{{ reason }}</p>
          }
          <button
            type="button"
            (click)="cancel()"
            class="rounded-2xl px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/10"
          >
            Cancel
          </button>
          <button
            type="button"
            (click)="start()"
            [disabled]="!startable()"
            [attr.aria-describedby]="startReason() ? startReasonId : null"
            class="inline-flex items-center gap-1.5 rounded-2xl bg-primary-accessible px-3 py-1.5 text-sm/6 font-semibold text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Start {{ agents() }}
            <ng-icon name="heroArrowRight" class="size-4" aria-hidden="true" />
          </button>
        </div>
      </section>
    }
  `,
})
export class WorkflowRunSheetComponent {
  protected readonly runs = inject(WorkflowRunService);
  private readonly state = inject(WorkflowRunStateService);
  private readonly models = inject(ModelService);
  private readonly injector = inject(Injector);
  private readonly features = inject(FEATURES);
  private readonly mentions = inject(AgentMentionService);
  private readonly fileUpload = inject(FileUploadService);

  /** The Agents the user owns, from the `@` list already loaded: a pinned step's owner runs the pin too (§23.2). */
  private readonly ownAgentIds = computed(
    () => new Set(this.mentions.mentionable().filter((agent) => agent.group === 'own').map((agent) => agent.agentId)),
  );

  /** The source conversation: the one being viewed. */
  readonly sessionId = input.required<string>();
  /**
   * Size the sheet to the room left above what shares its column (the composer, with its file
   * cards or a long draft), measured, rather than a fixed reserve. For a host that pins that
   * column to the bottom of the viewport: the chat page's footer and its empty state while a
   * sheet is open. Off (the designer's panel), only the CSS cap applies.
   */
  readonly fitAbove = input(false);

  private static nextId = 0;
  private readonly uid = WorkflowRunSheetComponent.nextId++;
  protected readonly requestId = `run-request-${this.uid}`;
  protected readonly cardId = `run-card-${this.uid}`;
  protected readonly cardEditorId = `run-card-editor-${this.uid}`;
  protected readonly previewId = `run-preview-${this.uid}`;
  protected readonly previewPickerId = `run-preview-picker-${this.uid}`;
  protected readonly filesHintId = `run-files-hint-${this.uid}`;
  protected readonly startReasonId = `run-start-reason-${this.uid}`;
  protected readonly acceptedFileTypes = ALLOWED_EXTENSIONS.join(',');
  protected readonly joinNames = joinNames;

  /** The drop zone (#2786): what is uploading, what went wrong, and whether a file is held over it. */
  protected readonly uploading = signal<string[]>([]);
  protected readonly uploadError = signal('');
  protected readonly uploadNote = signal('');
  /** What the always-present live region says: uploading, attached, or why not. */
  protected readonly uploadAnnouncement = signal('');
  protected readonly dragging = signal(false);
  private dragDepth = 0;
  private readonly filePicker = viewChild<ElementRef<HTMLInputElement>>('filePicker');
  /** The collapsed request, opened by the starter (#2786). */
  protected readonly requestShown = signal(false);
  protected readonly maxFiles = MAX_SHARED_FILES;
  protected readonly maxSteps = MAX_WORKFLOW_STEPS;
  protected readonly graphId = `run-sheet-graph-${this.uid}`;
  /** The small graph (PR-D.5b), behind a disclosure so the sheet stays short. */
  protected readonly graphOpen = signal(false);

  protected readonly cardOpen = signal(false);
  protected readonly editingCard = signal(false);
  protected readonly previewOpen = signal(false);
  protected readonly editingStep = signal<string | null>(null);
  /** What the last Remove took with it, or why it took nothing (PR-D.5a). */
  protected readonly removalNote = signal('');
  protected readonly previewStep = signal<string | null>(null);

  private readonly sheet = viewChild<ElementRef<HTMLElement>>('sheet');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  /** `fitAbove`'s measured cap in px, or null for the CSS cap alone. */
  protected readonly fitMaxHeight = signal<number | null>(null);

  protected readonly review = computed(() => this.state.reviewFor(this.sessionId()));

  protected readonly keptCount = computed(() => {
    const r = this.review();
    // While the run loads, the sheet already names what the composer mentioned.
    if (!r) return 0;
    if (r.phase === 'loading' || r.phase === 'error') return r.draft.agents.length - (r.removedSteps?.length ?? 0);
    return keptSteps(r).length;
  });

  /** The run has a prompt step (§21.3), which has no Agent: the sheet says "steps" then. */
  protected readonly hasPromptSteps = computed(() => {
    const r = this.review();
    if (!r) return false;
    return (
      r.steps.some((step) => isModelStepKind(step.kind) && !step.removed) ||
      (r.steps.length === 0 && !!r.workflow?.document.workflow.steps.some((step) => isModelStepKind(step.kind)))
    );
  });

  /** Some kept step is a checklist step (§22.3): one model call per field set. */
  private readonly hasChecklistSteps = computed(() => {
    const r = this.review();
    if (!r) return false;
    return (
      r.steps.some((step) => step.kind === 'checklist' && !step.removed) ||
      (r.steps.length === 0 && !!r.workflow?.document.workflow.steps.some((step) => step.kind === 'checklist'))
    );
  });

  /** What starting does, for the kinds of step the sheet holds. */
  protected readonly subtitle = computed(() => {
    const agents = this.hasAgentSteps();
    const checklists = this.hasChecklistSteps();
    const r = this.review();
    const prompts = !!r && r.steps.some((step) => step.kind === 'prompt' && !step.removed);
    if (!this.hasPromptSteps()) return 'Each Agent starts a new conversation in the background. You stay here.';
    if (!checklists) {
      return agents
        ? 'Each Agent starts a new conversation in the background, and each prompt step is one model call. You stay here.'
        : 'Each prompt step is one model call, in the background. You stay here.';
    }
    const parts = [
      ...(agents ? ['each Agent starts a new conversation'] : []),
      ...(prompts ? ['each prompt step is one model call'] : []),
      'each checklist step is one model call per field set',
    ];
    const joined = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
    return `${joined.charAt(0).toUpperCase()}${joined.slice(1)}, in the background. You stay here.`;
  });

  /** Some kept step is an Agent step, so the context card goes somewhere. */
  protected readonly hasAgentSteps = computed(() => {
    const r = this.review();
    if (!r) return true;
    const kept = r.steps.filter((step) => !step.removed);
    return kept.length === 0 || kept.some((step) => !isModelStepKind(step.kind));
  });

  /** "4 Agents", or "6 steps" once a prompt step is among them. */
  protected readonly agents = computed(() => stepsLabel(this.keptCount(), this.hasPromptSteps()));
  /** A saved workflow's sheet is titled with its name (§8.3); a run of mentions says who it goes to. */
  protected readonly title = computed(() => this.review()?.workflow?.document.workflow.title || `Hand off to ${this.agents()}`);
  /** A saved workflow's description (#2787), read before anything else in the body; empty for none. */
  protected readonly description = computed(() => (this.review()?.workflow?.document.workflow.description ?? '').trim());

  /** The saved workflow's `files` rule, or undefined for a run of mentions. */
  protected readonly fileRule = computed(() => this.review()?.workflow?.document.workflow.files);

  /**
   * A saved workflow that takes files (`one` or `any`) leads with them (#2786): a drop zone at the
   * top, then the files, then the request. A run of mentions, and a workflow that takes none, keep
   * the request on top.
   */
  protected readonly leadsWithFile = computed(() => {
    const rule = this.fileRule();
    return rule === 'one' || rule === 'any';
  });

  /** The author's default request (the Starts with card's), or '' when there is none. */
  private readonly defaultRequest = computed(() => this.review()?.workflow?.document.workflow.request?.trim() ?? '');

  /**
   * The author ticked "Lock the start" and wrote a default request (#2822, #2863): no request box,
   * no step's Edit, and the server sends the file's requests whatever this tab sends.
   */
  protected readonly requestLocked = computed(() => {
    const view = this.review()?.workflow?.document.workflow;
    return !!view && locksRequest(view);
  });

  /** Some file is ticked, so the drop zone shrinks to a line. */
  protected readonly fileAttached = computed(() => (this.review()?.fileIds.length ?? 0) > 0);

  /** The drop zone's first line: the workflow's own wording when the author wrote a default request. */
  protected readonly dropHeading = computed(
    () =>
      this.defaultRequest() ||
      (this.fileRule() === 'one' ? 'Drop the file this workflow needs here' : 'Drop the files for this workflow here'),
  );

  protected readonly dropHint = computed(() => {
    const one = this.fileRule() === 'one';
    const lead = this.defaultRequest() ? (one ? 'Drop the file here, or attach' : 'Drop the files here, or attach') : 'Or attach';
    return one
      ? `${lead} it from your device.`
      : `${lead} them from your device. Optional, up to ${MAX_SHARED_FILES}.`;
  });

  protected readonly attachLabel = computed(() => {
    const one = this.fileRule() === 'one';
    if (this.fileAttached()) return one ? 'Choose another' : 'Choose more';
    return one ? 'Attach a file' : 'Attach files';
  });

  /**
   * With a default request, a workflow that leads with its file folds the request away (#2786), so
   * a starter who only drops a file reads and types nothing. A request emptied out opens again.
   */
  protected readonly requestCollapsible = computed(() => this.leadsWithFile() && !!this.defaultRequest());

  protected readonly requestOpen = computed(() => {
    if (!this.requestCollapsible() || this.requestShown()) return true;
    const r = this.review();
    return r?.phase === 'ready' && !r.request.trim();
  });

  /** The folded request's one line: the request itself, unless it is still the default. */
  protected readonly requestSummary = computed(() => {
    const text = this.review()?.request.trim() ?? '';
    return !text || text === this.defaultRequest() ? 'the workflow’s default' : text;
  });

  /** Why Start is off, beside it, when the cause is the file the workflow needs (#2786). */
  protected readonly startReason = computed(() => {
    const r = this.review();
    if (!r || r.phase === 'error' || r.phase === 'starting' || !this.leadsWithFile()) return '';
    if (this.fileRule() === 'one' && r.fileIds.length === 0) {
      return this.uploading().length ? 'Start waits for the upload to finish.' : 'Attach the file to start.';
    }
    // The file is there, so the footer's promise is kept for the other thing Start needs.
    if (r.phase === 'ready' && keptSteps(r).some((step) => step.kind !== 'checklist' && !stepRequest(r, step))) {
      return 'Write a request to start.';
    }
    return '';
  });

  /** A merging Result's instruction, as the server's sheet words it (PR-D.5b). */
  protected readonly mergeInstruction = computed(() => this.review()?.workflow?.document.sheet.mergeInstruction?.trim() || null);

  /** The steps it would start, on the designer's graph (PR-D.5b). */
  protected readonly graph = computed(() => {
    const r = this.review();
    const rows = this.stepRows();
    const names = new Map(rows.map((row) => [row.step.stepId, row.prompt ? row.step.agentName : row.modelName]));
    return r ? reviewGraph(r, (stepId) => names.get(stepId) ?? 'Your selected model') : null;
  });

  /** Mark as reviewed is for whoever can edit the workflow (its owner, or Can edit): it rewrites the file (§10). */
  protected readonly isOwner = computed(() => {
    const view = this.review()?.workflow?.document.workflow;
    return !!view && canEditWorkflow(view);
  });

  protected readonly stepRows = computed<StepRow[]>(() => {
    const r = this.review();
    if (!r) return [];
    const catalog = this.models.availableModels();
    const sendModel = this.models.selectedModel();
    return keptSteps(r).map((step) => {
      const agent = r.draft.agents.find((candidate) => candidate.agentId === step.agentId);
      const model = step.modelId ? catalog.find((m) => m.modelId === step.modelId) : sendModel;
      const saved = step.workflowStep;
      const unavailable = !!saved?.unavailable;
      const checklist = step.kind === 'checklist';
      const prompt = step.kind === 'prompt' || checklist;
      const modelName = (prompt ? step.agentName : '') || model?.modelName || step.modelId || 'Your selected model';
      return {
        step,
        // Several model steps can share a model, so a prompt or checklist step is called by its own
        // name, as the run's row and its result card call it, and its buttons are told apart by it.
        // An Agent the starter can't use has no name; one whose pinned version can't run still does.
        label: prompt
          ? promptStepLabel(saved?.name, modelName, step.kind)
          : unavailable && !step.agentName
            ? `Unavailable Agent (${saved?.name})`
            : step.agentName,
        // The model is named even when it can't run: the file names it to everyone. A checklist
        // step says how many sets it runs instead of what it reads: it always reads the files.
        modelName: checklist
          ? [promptWorkerLabel(modelName, 'checklist'), fieldSetsLabel(step.fieldSets?.length ?? 0), checklistReadsLine(saved?.readsSteps.length ?? 0)]
              .filter(Boolean)
              .join(' · ')
          : prompt
            ? [promptWorkerLabel(modelName), promptReadsLine(saved?.readsFiles ?? true, saved?.readsSteps.length ?? 0)]
                .filter(Boolean)
                .join(' · ')
            : modelName,
        emoji: agent?.emoji,
        iconUrl: agent?.iconUrl,
        // A checklist step always has its own text (its guidance, possibly empty): only a written one is noted.
        ownRequest: checklist ? !!step.ownRequest?.trim() : step.ownRequest !== null,
        prompt,
        checklist,
        unavailable,
        unavailableCopy: saved?.unavailableReason ?? "You can't use this step's Agent. Remove the step, or ask its owner to share it.",
        stepName: saved?.name,
        changedLine:
          saved && !saved.pin && !unavailable && saved.changed ? changedLine(saved.publishedVersion, saved.runsDraft) : undefined,
        // A refused pin says why in `unavailableCopy`, so its own line is only the offer.
        pinLine: saved?.pin && !unavailable ? pinLine(saved, this.ownAgentIds().has(step.agentId)) : undefined,
        offerVersion: saved?.pin?.offerVersion,
        readers: readersOf(r, step.stepId).map((reader) => readerLabel(reader)),
      };
    });
  });

  /** The step Preview shows: the one picked, else the first kept. */
  protected readonly previewStepId = computed(() => {
    const rows = this.stepRows();
    const picked = this.previewStep();
    return rows.some((row) => row.step.stepId === picked) ? picked : (rows[0]?.step.stepId ?? null);
  });

  protected readonly previewAgentName = computed(
    () => this.stepRows().find((row) => row.step.stepId === this.previewStepId())?.label ?? '',
  );

  protected readonly prompt = computed(() => {
    const r = this.review();
    const stepId = this.previewStepId();
    return r && stepId ? this.runs.previewPrompt(r, stepId) : '';
  });

  protected readonly coverage = computed(() => {
    const turns = this.review()?.created?.turnsCovered;
    if (!turns) return '';
    return turns.first === turns.last ? `turn ${turns.first}` : `turns ${turns.first}–${turns.last}`;
  });

  protected readonly tokensLabel = computed(() => {
    const r = this.review();
    if (!r) return '0';
    // Same estimate as the server: four characters a token.
    const tokens = Math.ceil(r.card.length / 4);
    return tokens >= 1000 ? `${(tokens / 1000).toFixed(1)}k` : String(tokens);
  });

  protected readonly attachmentCount = computed(() => {
    const draft = this.review()?.draft;
    return (draft?.fileUploadIds?.length ?? 0) + (draft?.folders?.length ?? 0);
  });

  /**
   * "About $0.90 for what the steps are sent (estimate). Their answers and any follow-up cost
   * extra.": every kept step's input, at its model's rates and tokenizer (`workflow-run-estimate`).
   * A step whose Agent names no model is priced on the send's model. Anything unpriced says so
   * rather than show a wrong number, and so does a workflow that takes one file while none is
   * ticked: the file is most of what its steps are sent, and a figure without it read ten times
   * low on dev (2026-12-01).
   */
  protected readonly estimateLine = computed(() => {
    const r = this.review();
    if (!r) return '';
    if (this.fileRule() === 'one' && r.fileIds.length === 0) {
      return 'The cost estimate appears once the file is attached: the file is most of what the steps are sent';
    }
    const sendModel = this.models.selectedModel();
    const byId = new Map((r.files ?? []).map((file) => [file.uploadId, file]));
    const usd = estimateRunInputUsd({
      steps: keptSteps(r).map((step) => ({
        modelId: step.modelId ?? sendModel?.modelId ?? null,
        inputPricePerMillionTokens: step.modelId
          ? (step.inputPricePerMillionTokens ?? null)
          : (sendModel?.inputPricePerMillionTokens ?? null),
        request: stepRequest(r, step),
        // A prompt step gets no card, and the files only when it reads them (§21.3). A checklist
        // step makes one call per set (§22.3). Each kind's calls on one model share one cached
        // copy of the files, unless run create says the model takes no cachePoint.
        ...(step.kind === 'prompt'
          ? promptEstimate(step.modelId, step.workflowStep?.readsFiles ?? true, step.cachesDocuments !== false)
          : {}),
        ...(step.kind === 'checklist' ? checklistEstimate(step.modelId, step.fieldSets, step.cachesDocuments !== false) : {}),
        cacheWritePricePerMillionTokens: step.cacheWritePricePerMillionTokens ?? null,
        cacheReadPricePerMillionTokens: step.cacheReadPricePerMillionTokens ?? null,
      })),
      card: r.cardRemoved ? '' : r.card,
      files: r.fileIds.map((id) => estimateFile(byId.get(id))),
    });
    return usd === null
      ? 'Cost estimate unavailable: a model’s price or a file’s size isn’t known yet'
      : `${formatEstimateUsd(usd)} ${ESTIMATE_SCOPE}`;
  });

  protected readonly startable = computed(() => {
    const r = this.review();
    return !!r && canStart(r);
  });

  protected readonly fallbackNote = computed(() =>
    this.review()?.brief?.fallbackReason === 'preempted'
      ? 'The brief was stopped, so the conversation excerpt is shown instead.'
      : 'A brief couldn’t be written, so the conversation excerpt is shown instead.',
  );

  constructor() {
    this.fitToColumn();

    // The owner's line on a pinned step reads the user's own Agents, which the composer's `@` menu
    // loads on focus; a sheet opened from the + menu may come first, so warm the same cached list.
    effect(() => {
      if (!this.features.agentVersionPinning) return;
      if (this.review()?.steps.some((step) => step.workflowStep?.pin)) void this.mentions.load();
    });

    // A file attached while the sheet is open is listed (and, for a one-file workflow, ticked) as
    // soon as its upload finishes, so nobody has to press Look again. Only a new upload re-runs
    // this: a listing that still lacks the file must not list again, and again.
    effect(() => {
      const ready = this.fileUpload.readyUploadIds();
      const r = untracked(this.review);
      if (!r || r.files === undefined || untracked(this.fileRule) === 'none') return;
      const listed = new Set(r.files.map((file) => file.uploadId));
      if (ready.some((id) => !listed.has(id))) this.runs.refreshFiles(untracked(this.sessionId));
    });

    // Move focus into the sheet when it opens, so Esc and the keyboard land here and a screen
    // reader hears the region's name.
    let focusedFor: string | undefined;
    let lastBriefStatus: string | undefined;
    effect(() => {
      const r = this.review();
      const el = this.sheet()?.nativeElement;
      const key = r ? `${this.sessionId()}:${r.draft.agents.map((a) => a.agentId).join(',')}` : undefined;
      if (el && key && key !== focusedFor) {
        focusedFor = key;
        el.focus();
      }
      // A brief the user watched stream in stays open once written.
      const briefStatus = r?.brief?.status;
      if (briefStatus === 'written' && lastBriefStatus === 'writing') this.cardOpen.set(true);
      lastBriefStatus = briefStatus;
      if (!r) {
        focusedFor = undefined;
        this.cardOpen.set(false);
        this.editingCard.set(false);
        this.previewOpen.set(false);
        this.editingStep.set(null);
        this.previewStep.set(null);
        this.removalNote.set('');
        this.graphOpen.set(false);
        this.requestShown.set(false);
        this.uploadError.set('');
        this.uploadNote.set('');
        this.uploadAnnouncement.set('');
        this.dragging.set(false);
        this.dragDepth = 0;
      }
    });
  }

  /**
   * `fitAbove`: the room above everything else in the sheet's column, kept current as the composer
   * grows or shrinks and as the viewport changes. The column is pinned to the bottom, so its
   * bottom edge doesn't move with the sheet's own height and the cap can't feed back on itself.
   */
  private fitToColumn(): void {
    const destroyRef = inject(DestroyRef);
    afterNextRender(() => {
      if (typeof window === 'undefined') return;
      let column: HTMLElement | null = null;
      let observer: ResizeObserver | null = null;
      const measure = () => {
        const sheet = this.sheet()?.nativeElement;
        const parent = this.host.nativeElement.parentElement;
        if (!this.fitAbove() || !sheet || !parent) {
          this.fitMaxHeight.set(null);
          return;
        }
        if (parent !== column && typeof ResizeObserver !== 'undefined') {
          observer?.disconnect();
          observer = new ResizeObserver(measure);
          observer.observe(parent);
          column = parent;
        }
        const columnBox = parent.getBoundingClientRect();
        const others = columnBox.height - sheet.getBoundingClientRect().height - SHEET_GAP_PX;
        const room = Math.floor(columnBox.bottom - others - SHEET_TOP_RESERVE_PX);
        this.fitMaxHeight.set(Math.max(SHEET_MIN_HEIGHT_PX, Math.min(SHEET_MAX_HEIGHT_PX, room)));
      };
      const onResize = () => measure();
      window.addEventListener('resize', onResize);
      destroyRef.onDestroy(() => {
        window.removeEventListener('resize', onResize);
        observer?.disconnect();
      });
      // A sheet that opens after the page renders is drawn by `review()`; measure once it is.
      effect(
        () => {
          this.review();
          this.fitAbove();
          afterNextRender(measure, { injector: this.injector });
        },
        { injector: this.injector },
      );
    });
  }

  protected stepEditorId(stepId: string): string {
    return `run-step-editor-${this.uid}-${stepId}`;
  }

  protected removeId(stepId: string): string {
    return `run-step-remove-${this.uid}-${stepId}`;
  }

  protected toggleStepEditor(stepId: string): void {
    this.editingStep.set(this.editingStep() === stepId ? null : stepId);
  }

  /** Remove's name, which says when the steps reading this one go with it (PR-D.5a). */
  protected removeLabel(row: StepRow): string {
    const n = row.readers.length;
    if (n === 0) return `Remove ${row.label}`;
    return `Remove ${row.label} and the ${n === 1 ? 'step' : `${n} steps`} that ${n === 1 ? 'reads' : 'read'} it`;
  }

  /**
   * Remove a step, and every step that reads it (PR-D.5a), saying which went. Then move focus to
   * the Remove of the step now in its place (or the last one's), so the keyboard user stays in the
   * list rather than falling back to the page. With one step left there is no Remove, so focus
   * goes to the sheet. A step every other step reads can't be removed, and the sheet says so.
   */
  protected removeStep(stepId: string): void {
    const rows = this.stepRows();
    const index = rows.findIndex((row) => row.step.stepId === stepId);
    const row = rows[index];
    const r = this.review();
    if (!row || !r) return;
    const removed = removalOf(r, stepId);
    if (removed.length === 0) {
      this.removalNote.set(
        row.readers.length > 0 ? `${row.label} can’t be removed: every other step reads it.` : '',
      );
      return;
    }
    if (removed.includes(this.editingStep() ?? '')) this.editingStep.set(null);
    this.runs.removeStep(this.sessionId(), stepId);
    this.removalNote.set(row.readers.length > 0 ? `Removed ${row.label}, and ${joinNames(row.readers)}, which read it.` : '');
    afterNextRender(
      () => {
        const left = this.stepRows();
        const neighbour = left[Math.min(index, left.length - 1)];
        const next = left.length > 1 && neighbour ? document.getElementById(this.removeId(neighbour.step.stepId)) : null;
        (next ?? this.sheet()?.nativeElement)?.focus();
      },
      { injector: this.injector },
    );
  }

  protected cancel(): void {
    this.runs.cancel(this.sessionId());
  }

  protected toggleFile(uploadId: string, event: Event): void {
    this.runs.setFileShared(this.sessionId(), uploadId, (event.target as HTMLInputElement).checked);
  }

  protected fileMeta(file: RunShareableFile): string {
    if (file.pages) return `${file.pages} ${file.pages === 1 ? 'page' : 'pages'}`;
    return formatFileSize(file.sizeBytes);
  }

  protected start(): void {
    void this.runs.start(this.sessionId());
  }

  protected openFilePicker(): void {
    this.filePicker()?.nativeElement.click();
  }

  protected onFilePicked(event: Event): void {
    const picker = event.target as HTMLInputElement;
    const files = Array.from(picker.files ?? []);
    // Cleared, so picking the same file again after a failed upload still fires a change.
    picker.value = '';
    void this.attach(files);
  }

  protected onDragEnter(event: DragEvent): void {
    // No highlight while an upload runs: a drop then is not taken.
    if (!carriesFiles(event) || this.uploading().length > 0) return;
    event.preventDefault();
    this.dragDepth++;
    this.dragging.set(true);
  }

  protected onDragOver(event: DragEvent): void {
    if (!carriesFiles(event)) return;
    // Without this the browser opens the file instead of dropping it here.
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  }

  protected onDragLeave(): void {
    // Moving over the zone's own children leaves and re-enters; only the last leave counts.
    this.dragDepth = Math.max(0, this.dragDepth - 1);
    if (this.dragDepth === 0) this.dragging.set(false);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
    this.dragDepth = 0;
    this.dragging.set(false);
    void this.attach(Array.from(event.dataTransfer?.files ?? []));
  }

  /**
   * The whole sheet accepts a file drag, so a drop that misses the dashed box never makes the
   * browser open the file in this tab and lose the sheet. The box stays the visual target.
   */
  protected onSheetDragOver(event: DragEvent): void {
    if (carriesFiles(event)) event.preventDefault();
  }

  /** A file dropped anywhere on the sheet: taken when the workflow takes files, else just kept from the browser. */
  protected onSheetDrop(event: DragEvent): void {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    if (this.leadsWithFile() && this.review()?.phase !== 'error') this.onDrop(event);
  }

  /**
   * Upload files dropped or picked on the sheet into this conversation, then list and tick them
   * (#2786). They are the sheet's, not the composer's: each comes off the app-wide upload list as
   * soon as it is done, so it never sits on a composer and goes with the next message as well (and
   * the designer's test run, which has no composer, leaves nothing behind for the next one). A
   * workflow that takes one file takes the first; any other, up to the run's limit.
   */
  protected async attach(files: readonly File[]): Promise<void> {
    const r = this.review();
    if (!r || files.length === 0 || this.uploading().length > 0 || r.phase === 'starting') return;
    const one = this.fileRule() === 'one';
    const picked = files.slice(0, one ? 1 : MAX_SHARED_FILES);
    const sessionId = this.sessionId();
    this.uploadError.set('');
    this.uploadNote.set('');
    this.uploading.set(picked.map((file) => file.name));
    this.uploadAnnouncement.set(`Uploading ${joinNames(picked.map((file) => file.name))}…`);
    const uploaded: string[] = [];
    const attachedNames: string[] = [];
    const failed: string[] = [];
    for (const file of picked) {
      try {
        const done = await this.fileUpload.uploadFile(sessionId, file);
        this.fileUpload.clearPendingUpload(done.uploadId);
        uploaded.push(done.uploadId);
        attachedNames.push(file.name);
      } catch (error) {
        // A failure after presign leaves the service's card in `error`, which a composer would
        // show with Retry (sending it as a message attachment): take it off the list too.
        const card = this.fileUpload.pendingUploadsList().find((upload) => upload.file === file);
        if (card) this.fileUpload.clearPendingUpload(card.uploadId);
        failed.push(uploadRefusal(file, error));
      }
    }
    if (uploaded.length > 0) await this.runs.attachFiles(sessionId, uploaded);
    this.uploading.set([]);
    let note = '';
    if (uploaded.length > 0 && files.length > picked.length) {
      note = one
        ? `This workflow takes one file, so only ${picked[0].name} was attached.`
        : `A run takes up to ${MAX_SHARED_FILES} files, so only the first ${MAX_SHARED_FILES} were attached.`;
    }
    this.uploadNote.set(note);
    this.uploadError.set(failed.join(' '));
    this.uploadAnnouncement.set(
      [attachedNames.length ? `${joinNames(attachedNames)} attached.` : '', note, ...failed].filter(Boolean).join(' '),
    );
    // The button that was focused is gone (the zone shrinks once a file is ticked) or was disabled
    // during the upload, so focus would fall to the page: put it on the zone's button again.
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLButtonElement>('[data-testid="run-file-attach"]')?.focus(),
      { injector: this.injector },
    );
  }

  protected markReviewed(row: StepRow): void {
    if (row.stepName) void this.runs.markReviewed(this.sessionId(), row.stepName);
  }

  protected useVersion(row: StepRow): void {
    if (row.stepName) void this.runs.useVersion(this.sessionId(), row.stepName);
  }
}

/** Room kept above the sheet for the page's top bar, so its title is never under it. */
const SHEET_TOP_RESERVE_PX = 72;
/** The sheet's own bottom margin (`mb-2`), which sits between it and the rest of its column. */
const SHEET_GAP_PX = 8;
/** The CSS cap's 42rem; the measured cap never exceeds it. */
const SHEET_MAX_HEIGHT_PX = 672;
/** Below this the header, a little of the body and the footer still fit; the page scrolls past it. */
const SHEET_MIN_HEIGHT_PX = 240;

/**
 * §10's line for a saved step whose Agent published a newer version since it was added. There is
 * no "See what changed": the version diff routes are admin-only (§20.2).
 */
export function changedLine(publishedVersion: number | undefined, runsDraft: boolean): string {
  const now = publishedVersion !== undefined ? `, now version ${publishedVersion}` : '';
  const line = `This Agent has changed since it was added. A run uses its published version${now}.`;
  return runsDraft ? `${line} You own it, so your run uses its draft.` : line;
}

/**
 * A pinned step's line (workflow-designer §23.2). It runs its version for everyone, so its
 * owner is told they run it too, in place of the draft line; a newer published version is named
 * beside Use version. A version chosen for this run only says so.
 */
export function pinLine(saved: Pick<RunReviewWorkflowStep, 'pin' | 'pinForThisRun'>, ownsAgent: boolean): string | undefined {
  const pin = saved.pin;
  if (!pin) return undefined;
  if (saved.pinForThisRun) return `Uses version ${pin.version} for this run.`;
  return pinnedVersionLine(pin, ownsAgent);
}

/** A step as the sheet names it when another's Remove takes it too. */
function readerLabel(step: RunReviewStep): string {
  if (isModelStepKind(step.kind)) return promptStepLabel(step.workflowStep?.name, step.agentName, step.kind);
  return step.agentName || step.workflowStep?.name || 'a step';
}

/** A prompt or checklist step on the sheet: its own name, or "Prompt · {model}" when the file kept none. */
export function promptStepLabel(stepName: string | undefined, modelName: string | undefined, kind?: string): string {
  return stepNameLabel(stepName) || promptWorkerLabel(modelName, kind);
}

/** What a checklist step reads besides the files it always reads: "reads 2 results", or nothing. */
export function checklistReadsLine(results: number): string {
  return results ? `reads ${results} ${results === 1 ? 'result' : 'results'}` : '';
}

/**
 * What a prompt step's one call is sent besides its instruction, for its second line ("reads the
 * files and 2 results"); empty when it reads neither. The sheet's subtitle already says each prompt
 * step is one model call, so the line spends its width on the model and what it reads.
 */
export function promptReadsLine(readsFiles: boolean, results: number): string {
  const parts: string[] = [];
  if (readsFiles) parts.push('the files');
  if (results) parts.push(`${results} ${results === 1 ? 'result' : 'results'}`);
  return parts.length ? `reads ${parts.join(' and ')}` : '';
}

/** Why an upload was refused, in the composer's words for the two refusals it words itself. */
function uploadRefusal(file: File, error: unknown): string {
  if (error instanceof InvalidFileTypeError) {
    return `${file.name} is not a supported file type. Allowed: ${ALLOWED_EXTENSIONS.join(', ')}`;
  }
  if (error instanceof FileTooLargeError) {
    const max = Number(error.details?.['maxSize']);
    return Number.isFinite(max)
      ? `${file.name} is ${formatBytes(file.size)}. The maximum for this file type is ${formatBytes(max)}.`
      : `${file.name} is too large.`;
  }
  return `${file.name}: ${error instanceof Error ? error.message : 'Upload failed'}`;
}

/** A drag that holds files, not text or a link dragged from the page. */
function carriesFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files');
}

/** "A", "A and B", "A, B and C". */
function joinNames(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}
