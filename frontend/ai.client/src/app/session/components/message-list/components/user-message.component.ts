import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  signal,
  ElementRef,
  viewChild,
  AfterViewInit,
  OnDestroy,
  inject,
  Injector,
  afterNextRender,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowPath, heroArrowTurnDownRight, heroArrowUturnLeft, heroCheck, heroExclamationCircle, heroSquare2Stack } from '@ng-icons/heroicons/outline';
import { ContentBlock, Message, FileAttachmentData, FolderAttachmentData } from '../../../services/models/message.model';
import { FolderAttachmentChipComponent } from './folder-attachment/folder-attachment-chip.component';
import { withoutWatchState } from './watch-state';
import { withoutThreadBlocks } from './thread-blocks';
import { FileAttachmentBadgeComponent, ImageAttachmentGroupComponent } from './file-attachment';
import { FEATURES } from '../../../../services/features';
import { MessageAttachmentsComponent } from '../../attachment-card/message-attachments.component';
import { MentionTextComponent } from './mention-text.component';
import { LocalSettingsService } from '../../../../services/local-settings.service';
import { FailedSendService } from '../../../services/chat/failed-send.service';
import { ConversationRewindService } from '../../../services/session/conversation-rewind.service';
import { ConversationForkService } from '../../../services/session/conversation-fork.service';
import { TooltipDirective } from '../../../../components/tooltip';
import { parseIso } from '../../../../utils/date';
import { HandoffStateService } from '../../../services/handoff/handoff-state.service';
import { isVersionNumber, pinnedVersionOf } from '../../../services/handoff/workflow-run-progress';
import {
  BubbleDelivery,
  extractDeliveryBlocks,
  extractHandoffContext,
  groupRunResults,
  RunResultPartBlock,
} from '../../../services/handoff/handoff-prompt';
import { WorkflowRunStateService } from '../../../services/handoff/workflow-run-state.service';
import { promptWorkerLabel, stepNameLabel, stepsLabel } from '../../../services/handoff/workflow-run-progress';
import { DeliveryBlock } from '../../../services/handoff/handoff.models';
import { DeliveryArtifactChipsComponent } from '../../handoff/delivery-artifact-chips.component';
import { DeliveryFileChipsComponent } from '../../handoff/delivery-file-chips.component';
import { SessionService } from '../../../services/session/session.service';

function isImageMimeType(mimeType: string): boolean {
  return mimeType.startsWith('image/');
}

const MAX_HEIGHT_PX = 200;

/**
 * A branch: one line splitting into two. Heroicons has no fork glyph, so this
 * is drawn on its 24px outline grid, at its stroke width, to sit beside them.
 */
const FORK_ICON = `<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="6" cy="5" r="2"/><circle cx="18" cy="5" r="2"/><circle cx="12" cy="19" r="2"/><path stroke-linecap="round" stroke-linejoin="round" d="M6 7v1.5A3.5 3.5 0 0 0 9.5 12h5A3.5 3.5 0 0 0 18 8.5V7M12 12v5"/></svg>`;

@Component({
  selector: 'app-user-message',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DeliveryArtifactChipsComponent, DeliveryFileChipsComponent, FileAttachmentBadgeComponent, FolderAttachmentChipComponent, ImageAttachmentGroupComponent, MentionTextComponent, MessageAttachmentsComponent, NgIcon, RouterLink, TooltipDirective],
  viewProviders: [provideIcons({ heroArrowTurnDownRight, heroExclamationCircle, heroArrowPath, heroArrowUturnLeft, heroCheck, heroSquare2Stack, appFork: FORK_ICON })],
  template: `
    @if (hasTextContent() || hasFileAttachments() || folderAttachments().length > 0) {
      <div class="group relative flex w-full flex-col items-end gap-2">
        <!--
          Mid-turn steer: the user sent this INTO a response that was still
          streaming, and the agent picked it up at its next step. Labelled
          because the bubble alone reads as the start of a new turn, which is
          exactly what it isn't — the reply above and below it is one response.
        -->
        <!--
          The first message of a conversation a handoff started (handoffs spec §4.2): the bubble
          shows what the user typed, and this says where the context came from and links back.
          The context itself is one click away, read from the message the model received.
        -->
        @if (handoffOrigin(); as origin) {
          <div class="flex max-w-[80%] flex-col items-end gap-1 pr-1 text-xs text-gray-500 dark:text-gray-400">
            <span class="flex items-center gap-1" [class.flex-wrap]="!!origin.agentVersion" [class.justify-end]="!!origin.agentVersion">
              <ng-icon name="heroArrowUturnLeft" class="size-3.5" aria-hidden="true" />
              Context from
              <a
                [routerLink]="['/s', origin.sessionId]"
                class="font-medium text-gray-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300"
              >{{ origin.title }}</a>
              @if (origin.agentVersion) {
                <span class="whitespace-nowrap"><span aria-hidden="true">· </span><span class="font-medium text-gray-700 dark:text-gray-300">Version {{ origin.agentVersion }}</span></span>
              }
              @if (handoffContext()) {
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  class="font-medium text-gray-700 underline-offset-2 hover:underline dark:text-gray-300"
                  [attr.aria-expanded]="contextOpen()"
                  (click)="contextOpen.set(!contextOpen())"
                >
                  {{ contextOpen() ? 'Hide context' : 'Show context' }}
                </button>
              }
            </span>
            @if (contextOpen() && handoffContext(); as context) {
              <pre tabindex="0" role="region" aria-label="Context carried by this handoff" class="max-h-64 w-full overflow-auto whitespace-pre-wrap rounded-lg bg-gray-100 p-2 text-left font-mono text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-white/5 dark:text-gray-200">{{ context }}</pre>
            }
          </div>
        }

        <!-- Results this message carried from other conversations (handoffs spec §4.8). A workflow
             run's one result shows as one line for all its Agents (workflow-runs spec §20.3). -->
        @for (item of bubbleDeliveries(); track $index; let i = $index) {
          @if (item.kind === 'run') {
            <div class="flex max-w-[80%] flex-col items-end gap-1 pr-1 text-xs text-gray-500 dark:text-gray-400">
              <span class="flex items-center gap-1">
                <ng-icon name="heroArrowUturnLeft" class="size-3.5" aria-hidden="true" />
                From <span class="font-medium text-gray-700 dark:text-gray-300">{{ runPartsLabel(item.parts) }}</span>
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  class="font-medium text-gray-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300"
                  [attr.aria-expanded]="openDelivery() === i"
                  (click)="toggleDelivery(i)"
                >
                  {{ openDelivery() === i ? 'Hide results' : 'Show results' }}
                </button>
              </span>
              @if (openDelivery() === i) {
                <ul role="list" [attr.aria-label]="'Results from ' + runPartsLabel(item.parts)" class="w-full divide-y divide-gray-200 rounded-lg bg-gray-100 text-left dark:divide-white/10 dark:bg-white/5">
                  @for (part of item.parts; track $index) {
                    <li class="p-2">
                      @if (part.status === 'done') {
                        <p class="font-medium text-gray-800 dark:text-gray-200">{{ partTitle(part) }}</p>
                        @if (part.block.text) {
                          <pre tabindex="0" role="region" [attr.aria-label]="'Result from ' + partName(part)" class="mt-1 max-h-64 overflow-auto whitespace-pre-wrap text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-200">{{ part.block.text }}</pre>
                        }
                        @if (part.block.artifacts.length > 0) {
                          <div class="mt-1"><app-delivery-artifact-chips [artifacts]="part.block.artifacts" [label]="'Artifacts from ' + partName(part)" /></div>
                        }
                        @if (part.block.files.length > 0) {
                          <div class="mt-1"><app-delivery-file-chips [files]="part.block.files" [label]="'Files from ' + partName(part)" /></div>
                        }
                      } @else {
                        <p class="text-gray-600 dark:text-gray-400">
                          {{ partName(part) }} · {{ part.status === 'stopped' ? 'Stopped, not included' : 'Still waiting, not included' }}
                        </p>
                      }
                    </li>
                  }
                </ul>
              }
            </div>
          } @else {
          <div class="flex max-w-[80%] flex-col items-end gap-1 pr-1 text-xs text-gray-500 dark:text-gray-400">
            <span class="flex items-center gap-1">
              <ng-icon name="heroArrowUturnLeft" class="size-3.5" aria-hidden="true" />
              From <span class="font-medium text-gray-700 dark:text-gray-300">{{ item.block.fromTitle }}</span>
              @if (item.block.text) {
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  class="font-medium text-gray-700 underline-offset-2 hover:underline dark:text-gray-300"
                  [attr.aria-expanded]="openDelivery() === i"
                  (click)="toggleDelivery(i)"
                >
                  {{ openDelivery() === i ? 'Hide result' : 'Show result' }}
                </button>
              }
            </span>
            @if (openDelivery() === i) {
              <pre tabindex="0" role="region" [attr.aria-label]="'Result from ' + item.block.fromTitle" class="max-h-64 w-full overflow-auto whitespace-pre-wrap rounded-lg bg-gray-100 p-2 text-left text-xs text-gray-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-white/5 dark:text-gray-200">{{ item.block.text }}</pre>
            }
            @if (item.block.artifacts.length > 0) {
              <app-delivery-artifact-chips [artifacts]="item.block.artifacts" [label]="'Artifacts from ' + item.block.fromTitle" />
            }
            @if (item.block.files.length > 0) {
              <app-delivery-file-chips [files]="item.block.files" [label]="'Files from ' + item.block.fromTitle" />
            }
          </div>
          }
        }

        @if (message().steering) {
          <span class="flex items-center gap-1 pr-1 text-xs text-gray-500 dark:text-gray-400">
            <ng-icon name="heroArrowTurnDownRight" class="size-3.5" aria-hidden="true" />
            Sent while responding
          </span>
        }

        <!-- Text content (message bubble) -->
        @if (hasTextContent()) {
          <!--
            A mid-turn steer uses the SAME bubble as any other user message.
            It IS an ordinary thing the user said; only its timing is unusual,
            and the "Sent while responding" caption above already carries that.
            A second visual treatment made it read as a different kind of
            object, which it isn't.
          -->
          <div
            class="max-w-[80%] rounded-2xl bg-primary-accessible px-4 py-3 text-base/6 text-white/90"
          >
            <div class="relative">
              <div
                #contentWrapper
                class="overflow-hidden transition-[max-height] duration-300 ease-in-out"
                [style.max-height]="expanded() ? 'none' : maxHeightPx + 'px'"
              >
                @if (displayText(); as text) {
                  <p class="whitespace-pre-wrap"><app-mention-text [text]="text" /></p>
                } @else {
                  @for (block of message().content; track $index) {
                    @if (block.type === 'text' && block.text) {
                      <p class="whitespace-pre-wrap"><app-mention-text [text]="block.text" /></p>
                    }
                  }
                }
              </div>
              @if (isOverflowing() && !expanded()) {
                <div
                  class="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-primary-500 to-transparent"
                ></div>
              }
            </div>
            @if (isOverflowing()) {
              <button
                type="button"
                (click)="toggleExpanded()"
                class="mt-2 text-sm font-medium text-white/80 underline underline-offset-2 hover:text-white"
              >
                {{ expanded() ? 'Show less' : 'Show more' }}
              </button>
            }
          </div>
        }

        @if (attachmentCards) {
          <!--
            features.attachmentCards: documents, images and Drive folders in one
            layout (one card, a pair, or a mosaic with a "+N" tile).
          -->
          @if (fileAttachments().length > 0 || folderAttachments().length > 0) {
            <div class="flex w-full max-w-[80%] justify-end">
              <app-message-attachments [attachments]="fileAttachments()" [folders]="folderAttachments()" />
            </div>
          }
        } @else {
          <!-- Image attachments (iMessage-style mosaic) -->
          @if (imageAttachments().length > 0) {
            <div class="flex max-w-[80%] justify-end">
              <app-image-attachment-group [attachments]="imageAttachments()" />
            </div>
          }

          <!-- Non-image file attachments (below message bubble) -->
          @if (nonImageAttachments().length > 0) {
            <div class="flex max-w-[80%] flex-wrap justify-end gap-2">
              @for (attachment of nonImageAttachments(); track attachment.uploadId) {
                <app-file-attachment-badge [attachment]="attachment" />
              }
            </div>
          }

          <!-- Drive folders (drive-folder spec §4.7): one chip each, expanding to its files -->
          @if (folderAttachments().length > 0) {
            <div class="flex max-w-[80%] flex-wrap justify-end gap-2">
              @for (folder of folderAttachments(); track $index) {
                <app-folder-attachment-chip [folder]="folder" />
              }
            </div>
          }
        }

        <!--
          The request was refused before any reply streamed, so the agent never
          saw this. Said on the message itself: a toast is gone in seconds and
          leaves a bubble that looks delivered with nothing under it.
        -->
        @if (message().sendFailure; as failure) {
          <div
            role="alert"
            class="flex max-w-[80%] flex-wrap items-center justify-end gap-x-2 gap-y-1 pr-1 text-xs text-state-danger-600 dark:text-state-danger-400"
          >
            <span class="flex items-center gap-1">
              <ng-icon name="heroExclamationCircle" class="size-4" aria-hidden="true" />
              <span><span class="font-medium">Not sent.</span> {{ failure.reason }}</span>
            </span>
            @if (canRetry()) {
              <button
                type="button"
                (click)="retry()"
                class="flex items-center gap-1 rounded-full px-2 py-0.5 font-medium text-gray-700 ring-1 ring-gray-300 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-200 dark:ring-gray-600 dark:hover:bg-gray-800"
              >
                <ng-icon name="heroArrowPath" class="size-3.5" aria-hidden="true" />
                Retry
              </button>
            }
          </div>
        }

        <!--
          One action row under the bubble: when it was sent, Copy, and (behind
          their flags) Rewind and Fork. Revealed on hover; opacity only, so the
          buttons stay in the tab order and group-focus-within can reveal them
          for a keyboard user. It stays up while an action it started is
          showing its result.
        -->
        @if (formattedSentAt() || copyText() || showRewind() || showFork()) {
          <div
            class="flex items-center gap-1 pr-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100 motion-reduce:transition-none"
            [class.opacity-100]="copied() || rewinding() || forking()"
          >
            @if (formattedSentAt()) {
              <span class="mr-1 text-xs text-gray-400 dark:text-gray-500">{{ formattedSentAt() }}</span>
            }
            @if (copyText()) {
            <button
              #copyButton
              type="button"
              class="inline-flex items-center justify-center rounded-md p-1.5 text-gray-500 transition-colors hover:bg-gray-200 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200"
              [appTooltip]="copied() ? 'Copied' : 'Copy'"
              appTooltipPosition="top"
              [attr.aria-label]="copied() ? 'Copied to clipboard' : 'Copy message'"
              (click)="copy()"
            >
              @if (copied()) {
                <ng-icon name="heroCheck" class="size-4" aria-hidden="true" />
              } @else {
                <ng-icon name="heroSquare2Stack" class="size-4" aria-hidden="true" />
              }
            </button>
            }
            @if (showRewind()) {
            <button
              type="button"
              class="inline-flex items-center justify-center rounded-md p-1.5 text-gray-500 transition-colors hover:bg-gray-200 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200"
              appTooltip="Rewind to here"
              appTooltipPosition="top"
              aria-label="Rewind to here"
              [attr.aria-busy]="rewinding() ? 'true' : null"
              [disabled]="!canRewind()"
              (click)="rewind()"
            >
              <ng-icon name="heroArrowUturnLeft" class="size-4" aria-hidden="true" />
            </button>
            }
            <!-- Fork (rewind/fork spec §7): a new conversation from everything
                 before this message; this one stays as it is. -->
            @if (showFork()) {
            <button
              type="button"
              class="inline-flex items-center justify-center rounded-md p-1.5 text-gray-500 transition-colors hover:bg-gray-200 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200"
              appTooltip="Fork from here"
              appTooltipPosition="top"
              aria-label="Fork from here"
              [attr.aria-busy]="forking() ? 'true' : null"
              [disabled]="!canFork()"
              (click)="fork()"
            >
              <ng-icon name="appFork" class="size-4" aria-hidden="true" />
            </button>
            }
          </div>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
    }
  `,
})
export class UserMessageComponent implements AfterViewInit, OnDestroy {
  message = input.required<Message>();

  contentWrapper = viewChild<ElementRef<HTMLDivElement>>('contentWrapper');

  expanded = signal(false);
  isOverflowing = signal(false);

  private localSettings = inject(LocalSettingsService);
  /** The redesigned attachment cards (`features.attachmentCards`). */
  protected readonly attachmentCards = inject(FEATURES).attachmentCards;
  private failedSends = inject(FailedSendService);
  private handoffState = inject(HandoffStateService);
  /** "Version 3" beside a pinned step's "Context from" line (`features.agentVersionPinning`). */
  private readonly pinning = inject(FEATURES).agentVersionPinning;
  private sessions = inject(SessionService);

  protected readonly contextOpen = signal(false);

  /**
   * Set on the first message of a conversation a handoff started: the source to link back to,
   * titled as the sidenav titles it now (falling back to the title the context was sent under).
   */
  protected readonly handoffOrigin = computed((): { sessionId: string; title: string; agentVersion?: number } | null => {
    const id = this.message().id;
    const dash = id.lastIndexOf('-');
    if (!id.startsWith('msg-') || dash < 0 || id.slice(dash + 1) !== '0') return null;
    const spawned = this.handoffState.spawnedFrom(id.slice(4, dash));
    if (!spawned) return null;
    const listed = this.sessions
      .mergedSessionsResource()
      .sessions.find((s) => s.sessionId === spawned.sessionId)
      ?.title?.trim();
    const title = listed || spawned.sourceTitle || 'another conversation';
    const agentVersion = this.pinning ? (spawned.agentVersion ?? this.runStepVersion(spawned.sessionId, spawned.handoffId)) : undefined;
    return { sessionId: spawned.sessionId, title, ...(isVersionNumber(agentVersion) ? { agentVersion } : {}) };
  });

  /** A pinned step's version from its run, when the source's runs are loaded (workflow-designer §23.3). */
  private runStepVersion(sourceSessionId: string, handoffId: string): number | undefined {
    for (const run of this.workflowRuns.runsFor(sourceSessionId)) {
      const step = run.steps.find((candidate) => candidate.handoffId === handoffId);
      if (step) return pinnedVersionOf(run, step);
    }
    return undefined;
  }

  /** The context card this message carried, when the persisted message has it (after a reload). */
  protected readonly handoffContext = computed((): string | null => {
    if (!this.handoffOrigin()) return null;
    const text = this.message().content.find((block) => block.type === 'text' && block.text)?.text;
    if (!text) return null;
    // A step sent with no card opens with the earlier steps' results, which are not its context.
    const read = this.readResults();
    if (read && text.startsWith(read.head.trimEnd())) return null;
    return extractHandoffContext(text);
  });

  /**
   * A workflow step's first message that carries earlier steps' results (PR-D.5a): the text it was
   * sent with opens with their blocks, then its request. Read from what was sent (`displayText`
   * once stored, the live text before), so the bubble shows cards and the request, never the tags.
   */
  private readonly readResults = computed((): { blocks: DeliveryBlock[]; rest: string; head: string } | null => {
    if (!this.handoffOrigin()) return null;
    const metadata = this.message().metadata;
    const stored = typeof metadata?.['displayText'] === 'string' ? (metadata['displayText'] as string) : null;
    const sent = stored ?? this.message().content.find((block) => block.type === 'text' && block.text)?.text;
    if (!sent) return null;
    const { blocks, rest } = extractDeliveryBlocks(sent);
    return blocks.length ? { blocks, rest, head: sent.slice(0, sent.length - rest.length) } : null;
  });

  /**
   * Results from other conversations this message carried (handoffs spec §4.8): the delivery
   * blocks its stored text opens with. Read from the message itself, so a live bubble and a
   * reloaded one show the same cards. Never on a handoff's first message, whose block is its context.
   */
  protected readonly deliveryBlocks = computed((): DeliveryBlock[] => {
    if (this.handoffOrigin()) return this.readResults()?.blocks ?? [];
    if (!this.message().metadata?.['displayText']) return [];
    const text = this.message().content.find((block) => block.type === 'text' && block.text)?.text;
    return text ? extractDeliveryBlocks(text).blocks : [];
  });

  private readonly workflowRuns = inject(WorkflowRunStateService);

  /** "From 6 Agents", or "From 6 steps" once a part is a prompt step's, which has no Agent (§21.3). */
  protected runPartsLabel(parts: readonly RunResultPartBlock[]): string {
    return stepsLabel(parts.length, parts.some((part) => part.promptStep !== undefined));
  }

  /** What a part is called: its Agent, or a prompt step's own name (several can share one model). */
  protected partName(part: RunResultPartBlock): string {
    if (part.promptStep === undefined) return part.agentName;
    return stepNameLabel(part.promptStep) || promptWorkerLabel(part.agentName, part.checklist ? 'checklist' : 'prompt');
  }

  /** A finished part's heading: as its block names it, or "Generalist · Prompt · Sonnet 5.5". */
  protected partTitle(part: RunResultPartBlock): string {
    if (part.promptStep === undefined) return part.block.fromTitle;
    const name = stepNameLabel(part.promptStep);
    const worker = promptWorkerLabel(part.agentName, part.checklist ? 'checklist' : 'prompt');
    return name ? `${name} · ${worker}` : worker;
  }

  /**
   * The delivery blocks as the bubble shows them: a workflow run's result (one block per part) as
   * one "From *N* Agents", told apart by this conversation's runs' step Agents (§20.3).
   */
  protected readonly bubbleDeliveries = computed((): BubbleDelivery[] => {
    const blocks = this.deliveryBlocks();
    if (blocks.length === 0) return [];
    const id = this.message().id;
    const dash = id.lastIndexOf('-');
    const sessionId = id.startsWith('msg-') && dash > 4 ? id.slice(4, dash) : '';
    const runs = this.workflowRuns.runsFor(sessionId).map((run) => ({
      runId: run.runId,
      agentNames: run.steps.filter((step) => !step.removed).map((step) => step.agentName),
      promptSteps: run.steps
        .filter((step) => !step.removed)
        .map((step) => (step.kind === 'prompt' || step.kind === 'checklist' ? (step.stepName ?? '') : null)),
      checklistSteps: run.steps.filter((step) => !step.removed).map((step) => step.kind === 'checklist'),
    }));
    return groupRunResults(blocks, runs);
  });

  protected readonly openDelivery = signal<number | null>(null);

  protected toggleDelivery(index: number): void {
    this.openDelivery.set(this.openDelivery() === index ? null : index);
  }

  /** Offered only while a resend could start a turn — see FailedSendService. */
  canRetry = computed(() => this.failedSends.canRetry(this.message().id));

  retry(): void {
    this.failedSends.retry(this.message().id);
  }

  /**
   * What Copy puts on the clipboard: the words the user typed. `displayText`
   * when the sent prompt was augmented (attachment markers, folder
   * manifests), else the message's text blocks. Independent of the debug
   * setting, which only changes what the bubble shows.
   */
  copyText = computed((): string => {
    const read = this.readResults();
    if (read?.rest.trim()) return read.rest;
    const display = this.message().metadata?.['displayText'];
    if (typeof display === 'string' && display.trim()) return display;
    const watched = this.watchedPrompt();
    if (watched !== null) return watched;
    return this.message()
      .content.filter((block: ContentBlock) => block.type === 'text' && block.text)
      .map((block: ContentBlock) => block.text as string)
      .join('\n\n');
  });

  copied = signal(false);
  private copiedTimer: ReturnType<typeof setTimeout> | null = null;

  async copy(): Promise<void> {
    const text = this.copyText();
    if (!text || typeof navigator === 'undefined' || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // Clipboard unavailable (insecure context, permissions): nothing to show.
      return;
    }
    this.copied.set(true);
    if (this.copiedTimer) clearTimeout(this.copiedTimer);
    this.copiedTimer = setTimeout(() => {
      this.copied.set(false);
      this.copiedTimer = null;
    }, 2000);
  }

  private rewinder = inject(ConversationRewindService);
  private injector = inject(Injector);
  private copyButton = viewChild<ElementRef<HTMLButtonElement>>('copyButton');

  /**
   * Only on messages the server numbered and could cut before, and not on one
   * the compaction summary covers (learned from a refusal); see ConversationRewindService.
   */
  showRewind = computed(() => {
    const message = this.message();
    return (
      this.rewinder.enabled &&
      !message.steering &&
      !message.sendFailure &&
      message.id.startsWith('msg-') &&
      !this.rewinder.isSummarized(message)
    );
  });

  /** False while this conversation streams or another rewind is in flight. */
  canRewind = computed(() => this.rewinder.canRewind(this.message()));

  rewinding = computed(() => this.rewinder.pendingMessageId() === this.message().id);

  rewind(): void {
    void this.rewinder.rewind(this.message()).then((done) => {
      if (!done) this.keepFocusInRow();
    });
  }

  private forker = inject(ConversationForkService);

  showFork = computed(() => {
    const message = this.message();
    return (
      this.forker.enabled &&
      !message.steering &&
      !message.sendFailure &&
      message.id.startsWith('msg-') &&
      !this.rewinder.isSummarized(message)
    );
  });

  canFork = computed(() => this.forker.canFork(this.message()));

  forking = computed(() => this.forker.pendingMessageId() === this.message().id);

  fork(): void {
    void this.forker.fork(this.message()).then((sessionId) => {
      if (sessionId === null) this.keepFocusInRow();
    });
  }

  /**
   * A summary refusal removes the button that was just pressed, which would
   * drop keyboard focus onto the page. Land it on Copy in the same row instead.
   */
  private keepFocusInRow(): void {
    afterNextRender(
      () => {
        const active = document.activeElement;
        if (active && active !== document.body) return;
        this.copyButton()?.nativeElement.focus();
      },
      { injector: this.injector },
    );
  }

  readonly maxHeightPx = MAX_HEIGHT_PX;

  /** Original user message before prompt modification — skipped when debug output is enabled */
  displayText = computed((): string | null => {
    if (this.localSettings.showDebugOutput()) return null;
    // A step's request without the earlier results it was sent with, which show as cards above.
    const read = this.readResults();
    if (read) return read.rest;
    const metadata = this.message().metadata;
    if (metadata && typeof metadata['displayText'] === 'string') {
      // A project's or an Agent's watcher run: the prompt was added to before
      // the model read it, so the text it was sent with, kept here, is the
      // worker's whole message, `<watch_state>` block and all.
      const sent = metadata['displayText'];
      return withoutWatchState(sent) ?? withoutThreadBlocks(sent) ?? sent;
    }
    return this.watchedPrompt();
  });

  /**
   * A quiet-watcher run's prompt without the `<watch_state>` block the worker
   * put ahead of it; `null` for every other message. Display only: the stored
   * message, which the model reads, keeps the block.
   */
  private readonly watchedPrompt = computed((): string | null => {
    const first = this.message().content.find((block: ContentBlock) => block.type === 'text' && block.text);
    // A standing thread's turn: its `<thread_context>` / `<check_ins>` blocks are hidden the same
    // way (chief-of-staff-thread.md §4.5); the posts they carry show from their own rows.
    return first?.text ? (withoutWatchState(first.text) ?? withoutThreadBlocks(first.text)) : null;
  });

  /**
   * The "sent at" label at the start of the hover-revealed action row.
   *
   * - Under 1 minute: "Just now"
   * - Under 1 hour: "{n}m ago"
   * - Under 24 hours: "{n}h ago"
   * - 24 hours or older: full localized date and time
   * - Missing/unparseable timestamp: "" (the subtitle slot collapses out)
   *
   * Note: this is a `computed()` keyed off `message().createdAt`, so the
   * relative label is captured at render time and won't tick forward while
   * a session sits idle. Streaming and message updates re-render the list,
   * which is when the relative value refreshes for active conversations.
   */
  formattedSentAt = computed((): string => {
    const createdAt = this.message().createdAt;
    if (!createdAt) return '';

    const sentMs = Date.parse(createdAt);
    if (Number.isNaN(sentMs)) return '';

    const diffMs = Date.now() - sentMs;
    const diffMinutes = Math.floor(diffMs / 60_000);
    const diffHours = Math.floor(diffMs / 3_600_000);

    if (diffMs < 60_000) return 'Just now';
    if (diffMinutes < 60) return `${diffMinutes}m ago`;
    if (diffHours < 24) return `${diffHours}h ago`;

    return parseIso(sentMs).toLocaleString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    });
  });

  hasTextContent = computed(() => {
    if (this.displayText()) return true;
    return this.message().content.some(
      (block: ContentBlock) => block.type === 'text' && block.text
    );
  });

  hasFileAttachments = computed(() => {
    return this.message().content.some(
      (block: ContentBlock) => block.type === 'fileAttachment' && block.fileAttachment
    );
  });

  fileAttachments = computed((): FileAttachmentData[] => {
    return this.message().content
      .filter((block: ContentBlock) => block.type === 'fileAttachment' && block.fileAttachment)
      .map((block: ContentBlock) => block.fileAttachment as FileAttachmentData);
  });

  folderAttachments = computed((): FolderAttachmentData[] =>
    this.message()
      .content.filter((block: ContentBlock) => block.type === 'folderAttachment' && block.folderAttachment)
      .map((block: ContentBlock) => block.folderAttachment as FolderAttachmentData),
  );

  imageAttachments = computed((): FileAttachmentData[] =>
    this.fileAttachments().filter((a) => isImageMimeType(a.mimeType)),
  );

  nonImageAttachments = computed((): FileAttachmentData[] =>
    this.fileAttachments().filter((a) => !isImageMimeType(a.mimeType)),
  );

  /** Re-measures whenever the bubble's box settles. See {@link ngAfterViewInit}. */
  private resizeObserver?: ResizeObserver;

  ngAfterViewInit(): void {
    const wrapper = this.contentWrapper()?.nativeElement;
    if (!wrapper) {
      return;
    }

    // Measure whenever the box settles, not once and for all.
    //
    // A single `ngAfterViewInit` reading can land before layout has settled,
    // and it latched: a one-line mid-turn steer measured its 40 characters as
    // dozens of wrapped lines in a not-yet-widened container, set
    // `isOverflowing`, and rendered a "Show more" plus a fade dimming its own
    // single line — permanently, because nothing ever measured again.
    // Observed live on dev.
    //
    // The observed element is the inner wrapper, whose box is pinned by
    // `max-height` and unaffected by the fade (absolutely positioned) and the
    // button (a sibling outside it), so reacting here cannot feed back into a
    // resize loop.
    this.resizeObserver = new ResizeObserver(() => this.checkOverflow());
    this.resizeObserver.observe(wrapper);
    this.checkOverflow();
  }

  ngOnDestroy(): void {
    this.resizeObserver?.disconnect();
    if (this.copiedTimer) clearTimeout(this.copiedTimer);
  }

  toggleExpanded(): void {
    this.expanded.update((v) => !v);
  }

  private checkOverflow(): void {
    const wrapper = this.contentWrapper();
    if (wrapper) {
      const el = wrapper.nativeElement;
      this.isOverflowing.set(el.scrollHeight > MAX_HEIGHT_PX);
    }
  }
}

