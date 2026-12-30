import {
  Component,
  signal,
  output,
  inject,
  input,
  computed,
  viewChild,
  effect,
  untracked,
  afterNextRender,
  DestroyRef,
  EffectRef,
  ElementRef,
  Injector,
  ChangeDetectionStrategy,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { v4 as uuidv4 } from 'uuid';
import { Router } from '@angular/router';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroPlus,
  heroArrowTurnDownRight,
  heroCheck,
  heroChevronRight,
  heroClock,
  heroLockClosed,
  heroMicrophone,
  heroXMark,
} from '@ng-icons/heroicons/outline';
import { heroArrowUpSolid, heroStopSolid } from '@ng-icons/heroicons/solid';
import { ModelDropdownComponent } from '../../../components/model-dropdown/model-dropdown.component';
import { AnnouncementBannerComponent } from '../../../components/announcement-banner/announcement-banner.component';
import { QuotaWarningBannerComponent } from '../../../components/quota-warning-banner/quota-warning-banner.component';
import { AgentNoticeBannerComponent } from '../agent-notice-banner/agent-notice-banner.component';
import { ProjectFileReadinessComponent } from '../project-file-readiness/project-file-readiness.component';
import { TooltipDirective } from '../../../components/tooltip';
import { FileCardComponent } from '../../../components/file-card';
import { ComposerAttachmentsComponent } from '../attachment-card/composer-attachments.component';
import { ComposerFolderCardComponent } from '../attachment-card/composer-folder-card.component';
import { StorageQuotaBannerComponent } from '../../../components/storage-quota-banner';
import { SpinnerComponent } from '../../../components/spinner/spinner.component';
import {
  FileUploadService,
  FileMetadata,
  PendingUpload,
  ALLOWED_EXTENSIONS,
  AttachmentLimitsService,
  maxFileSizeFor,
  formatBytes,
  resolveMimeTypeFor,
  isPermanentUploadRefusal,
  inlineBudgetOverflow,
  type BudgetedAttachment,
} from '../../../services/file-upload';
import { InlineBudgetNoticeComponent } from './inline-budget-notice.component';
import { FileSourceService } from '../../../assistants/services/file-source.service';
import { FileSourceConnector, ImportFileRef } from '../../../assistants/models/file-source.model';
import {
  AttachSelection,
  FolderAttachSelection,
} from '../../../assistants/components/file-source-browser-dialog.component';
import {
  FOLDER_POLL_DELAYS_MS,
  FOLDER_POLL_MAX_MS,
  FolderAttachment,
  FolderAttachmentError,
  FolderAttachmentService,
  FolderRefreshService,
  isSettledStatus,
} from '../../../services/folder-attachments';
import { UserConnectorsService } from '../../../settings/connectors/services/user-connectors.service';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { FolderAttachmentData } from '../../services/models/message.model';
import { folderDataFromRow } from '../../services/session/folder-manifest';
import { ComposerFolder, FolderCardComponent } from './folder-card.component';
import { ComposerAddMenuComponent } from './composer-add-menu.component';
import { ComposerScopePickerComponent, folderKey } from './composer-scope-picker.component';
import { FEATURES } from '../../../services/features';
import { ToastService } from '../../../services/toast/toast.service';
import { ShortcutTargetsService } from '../../../components/shortcuts/shortcut-targets.service';
import { ToolService } from '../../../services/tool/tool.service';
import { ModelService, isTextOnlyModel } from '../../services/model/model.service';
import {
  AudioRecorderService,
  VoiceChatService,
  VOICE_GROUPS,
  describeAudioError,
  voiceDescription,
  type AudioInputDevice,
  type VoiceStatus,
} from '../../services/voice';
import {
  DictationService,
  DictationUnavailableError,
  type DictationEndReason,
} from '../../services/dictation';
import { SystemPromptsService } from '../../../services/system-prompts/system-prompts.service';
import {
  AgentMentionService,
  MentionableAgent,
} from '../../../agents/services/agent-mention.service';
import { AgentMentionMenuComponent } from './agent-mention-menu.component';
import {
  SkillCommand,
  SkillCommandService,
  findSkillCommands,
} from '../../../services/skill/skill-command.service';
import { SkillCommandMenuComponent } from './skill-command-menu.component';
import { SteeringService } from '../../services/chat/steering.service';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { ComposerDraftService, withQuote } from '../../services/session/composer-draft.service';
import { SessionPrewarmService } from '../../services/session/session-prewarm.service';
import {
  ComposerDraftStorageService,
  EMPTY_DRAFT,
  StoredAttachment,
  StoredComposerDraft,
  StoredFolder,
} from '../../services/session/composer-draft-storage.service';
import { ComposerEmptyService } from '../../services/session/composer-empty.service';
import { ComposerHandoffService } from './composer-handoff.service';
import { MAX_RUN_STEPS } from '../../services/handoff/workflow-run.models';
import { WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import { IncognitoToggleComponent } from './incognito-toggle.component';
import { IncognitoChatService } from '../../services/incognito';
import { ComposerSegment, findHighlightRanges, toSegments } from './composer-highlights';

// Must stay in sync with the min-height/max-height classes on the textarea in
// chat-input.component.html (`textareaClass`).
const MIN_TEXTAREA_HEIGHT_PX = 60;
const COMPACT_MIN_TEXTAREA_HEIGHT_PX = 40;
const MAX_TEXTAREA_HEIGHT_PX = 200;

/**
 * A compact textarea taller than this has wrapped onto a second line: one
 * 24px line plus 8px padding top and bottom is 40, and the slack absorbs
 * sub-pixel rounding without admitting a second line.
 */
const COMPACT_SINGLE_LINE_MAX_PX = 44;

/** How long the shell takes to change height when the composer folds, unfolds or docks. */
const SHELL_RESIZE_MS = 200;

/** The composer's resting placeholder, and the string the rotation settles back on. */
const IDLE_PLACEHOLDER = 'How can I help you today?';

/**
 * The Shared Project a conversation runs in, as the composer shows it. The
 * name is the project's own, read from the project list, never the harness
 * Agent's, which keeps the name the project was created with.
 */
export interface ComposerProject {
  projectId: string;
  name: string;
}

/**
 * Where dictated text goes: the composer's text either side of the caret (or
 * selection, which dictation replaces) when the user pressed Dictate.
 */
export interface DictationAnchor {
  before: string;
  after: string;
}

/**
 * Splice dictated text into the composer at its anchor, padding with a space
 * only where the neighbouring text does not already supply whitespace.
 * Returns the new value and where the caret belongs — just after the insert.
 */
export function spliceDictation(
  anchor: DictationAnchor,
  dictated: string,
): { value: string; caret: number } {
  const text = dictated.trim();
  if (!text) {
    return { value: anchor.before + anchor.after, caret: anchor.before.length };
  }
  const lead = anchor.before && !/\s$/.test(anchor.before) ? ' ' : '';
  const trail = anchor.after && !/^\s/.test(anchor.after) ? ' ' : '';
  const head = anchor.before + lead + text;
  return { value: head + trail + anchor.after, caret: head.length };
}

/** Dwell per rotating hint. Long enough to read a short line without hurrying. */
const HINT_ROTATION_MS = 4500;

/**
 * How many times the hints cycle before the composer comes to rest.
 *
 * One pass was not enough to be worth building: at three hints it was over
 * thirteen seconds after mount, most of which is page load and the user
 * reading the greeting above the composer — so the thing they were meant to
 * discover had finished before they looked down. Three passes is about forty
 * seconds of an empty composer, and the first keystroke ends it early.
 */
const HINT_PASSES = 3;

/** Attachments a TEXT-only model never sees: the backend drops them. */
const IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.avif'];

/**
 * Attachments a TEXT-only model reads as extracted text instead of a native
 * document block. Spreadsheets and decks are absent on purpose: they go to
 * their tools whatever the model, so nothing changes for them.
 */
const TEXT_EXTRACTED_EXTENSIONS = ['.pdf', '.docx', '.txt', '.html', '.md'];

interface Message {
  content: string;
  timestamp: Date;
  fileUploadIds?: string[];
  /** Attached Drive folders, each one attachment (drive-folder spec §4.4). */
  folders?: FolderAttachmentData[];
  /**
   * Marketplace D11: the Agent `@`-mentioned for **this turn only**. The conversation is
   * not bound to it — the next message with no mention is plain chat again.
   */
  mentionAgentId?: string;
  /**
   * Every Agent mentioned, in order, when there are two or more (workflow runs,
   * `features.workflowRuns`): one handoff to several Agents from one review sheet.
   * `mentionAgentId` is the first of them. Absent for a single mention.
   */
  mentionAgentIds?: string[];
  /**
   * Skills the user invoked with a `/` slash command in this message. Derived from the
   * message text, so it is always exactly what the thread will show.
   */
  invokedSkillIds?: string[];
  /**
   * How many characters of `content` were pasted rather than typed. A count only, sent so
   * the turn's cost row can tell a large paste from context the server added
   * (docs/one-pagers/idle-return-context.md). Absent when nothing was pasted.
   */
  pastedChars?: number;
}

/**
 * A follow-up the user sent while a response was still streaming. Carries
 * everything a real send carries except the timestamp, which is stamped at
 * flush time: the message enters the conversation when it is actually sent, and
 * stamping it at queue time would sort it ahead of the assistant reply that was
 * still streaming when the user typed it.
 */
interface QueuedMessage {
  /**
   * Client-minted id, and the whole reason mid-turn steering can be
   * idempotent: it is the id armed on the backend, the id the runtime clears
   * once the injection is committed, and the id `steering_applied` names back.
   */
  id: string;
  content: string;
  fileUploadIds?: string[];
  /**
   * Display metadata for `fileUploadIds`, captured at queue time.
   *
   * Queueing releases the composer's attachments so the next follow-up can
   * attach its own, which means the ids on this entry outlive the only two
   * places their filename and size could be read from. Without this copy a
   * queued question restored after a reload comes back without the file it
   * was about.
   */
  attachments?: StoredAttachment[];
  /** Folders queued with this follow-up: the chip data for the send, and the draft copy. */
  folders?: FolderAttachmentData[];
  storedFolders?: StoredFolder[];
  mentionAgentId?: string;
  mentionAgentIds?: string[];
  invokedSkillIds?: string[];
  /** Characters of `content` that were pasted, counted when it was queued. */
  pastedChars?: number;
  /**
   * True once the backend has confirmed this entry is armed against the
   * running turn, so it may land at the agent's next tool boundary rather than
   * waiting for the turn to end.
   *
   * Armed is not delivered. If the ack never arrives — the turn ended first,
   * the stream dropped — the entry flushes on the falling edge exactly as an
   * unarmed one does. That can double-send text the agent already read if an
   * ack was lost in flight, which is the deliberate trade: a visible duplicate
   * the user can see and work around, over silently swallowing something they
   * said.
   */
  armed?: boolean;
}

/** The `@…` or `/…` the caret is currently sitting in, and where it starts in the text. */
interface MentionToken {
  query: string;
  start: number;
}

/**
 * A restored card back into the shape storage keeps.
 *
 * The composer holds restored attachments as `FileMetadata` — the card's own
 * server-side shape — so the template binds them directly instead of mapping
 * on every change detection pass. Only the four display fields are stored;
 * `createdAt` and `status` come back from the reconcile, and nothing
 * reads them before it lands.
 */
function toStoredAttachment(file: FileMetadata): StoredAttachment {
  return {
    uploadId: file.uploadId,
    filename: file.filename,
    mimeType: file.mimeType,
    sizeBytes: file.sizeBytes,
  };
}

/** The cached half of a `FileMetadata`, good enough to paint a card with. */
function toFileMetadata(attachment: StoredAttachment, sessionId: string): FileMetadata {
  return {
    uploadId: attachment.uploadId,
    filename: attachment.filename,
    mimeType: attachment.mimeType,
    sizeBytes: attachment.sizeBytes,
    sessionId,
    status: 'ready',
    createdAt: '',
  };
}

/** First mention of each folder wins, as for files below. */
function dedupeFolders(folders: StoredFolder[]): StoredFolder[] {
  const seen = new Set<string>();
  return folders.filter(folder => {
    if (seen.has(folder.folderAttachId)) return false;
    seen.add(folder.folderAttachId);
    return true;
  });
}

/**
 * First mention of each upload id wins, so an attachment held by both the
 * composer and a queued follow-up is stored (and restored) once.
 */
function dedupeAttachments(attachments: StoredAttachment[]): StoredAttachment[] {
  const seen = new Set<string>();
  return attachments.filter(attachment => {
    if (seen.has(attachment.uploadId)) return false;
    seen.add(attachment.uploadId);
    return true;
  });
}

/**
 * Shown in a project conversation whose harness binds no skills. A member's own
 * skills are not offered there, so the one place a skill can come from is the
 * project's Skills page, and the hint names it.
 */
export const PROJECT_SKILLS_HINT = "Skills for this project are chosen on its Skills page";

@Component({
  selector: 'app-chat-input',
  imports: [AgentNoticeBannerComponent, ProjectFileReadinessComponent, AnnouncementBannerComponent, CdkMenu, CdkMenuItem, CdkMenuTrigger, ComposerAddMenuComponent, ComposerScopePickerComponent, FormsModule, ModelDropdownComponent, NgIcon, QuotaWarningBannerComponent, StorageQuotaBannerComponent, TooltipDirective, FileCardComponent, ComposerAttachmentsComponent, ComposerFolderCardComponent, FolderCardComponent, AgentMentionMenuComponent, SkillCommandMenuComponent, SpinnerComponent, IncognitoToggleComponent, InlineBudgetNoticeComponent],
  // `relative` is the anchor the announcement banner floats against — it sits
  // `bottom-full` of this host, above the quota tabs and clear of the composer.
  host: { class: 'relative block' },
  providers: [
    provideIcons({
      heroPlus,
      heroArrowTurnDownRight,
      heroCheck,
      heroChevronRight,
      heroClock,
      heroLockClosed,
      heroMicrophone,
      heroXMark,
      heroStopSolid,
      heroArrowUpSolid
    })
  ],
  templateUrl: './chat-input.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
  styleUrl: './chat-input.component.css'
})
export class ChatInputComponent {
  // Service injection
  private readonly fileUploadService = inject(FileUploadService);
  /** `GET /files/limits`, read at load; the built-in fallback until it answers. */
  private readonly attachmentLimits = inject(AttachmentLimitsService);
  /** Files one message may carry (served; the fallback says 5). */
  protected readonly maxFilesPerMessage = this.attachmentLimits.filesPerMessage;
  /** Folders one message may carry, while folder attachments are on. */
  private readonly maxFoldersPerMessage = computed(() => this.attachmentLimits.limits().folders.perMessage ?? 0);
  private readonly fileSourceService = inject(FileSourceService);
  private readonly folderAttachments = inject(FolderAttachmentService);
  private readonly folderRefresh = inject(FolderRefreshService);
  private readonly features = inject(FEATURES);
  /** The redesigned attachment cards (`features.attachmentCards`). */
  protected readonly attachmentCards = this.features.attachmentCards;
  private readonly toastService = inject(ToastService);
  private readonly steering = inject(SteeringService);
  private readonly chatState = inject(ChatStateService);
  private readonly sessionPrewarm = inject(SessionPrewarmService);
  /**
   * Characters pasted into the composer since the last send. Not state the
   * template reads, so a plain field; reset when the text is emptied or sent.
   */
  private pastedChars = 0;
  private readonly composerDraft = inject(ComposerDraftService);
  private readonly draftStorage = inject(ComposerDraftStorageService);
  /** Whether this composer is empty, for readers off the composer (the automatic merge, PR-D.5b). */
  private readonly composerEmpty = inject(ComposerEmptyService);
  private readonly toolService = inject(ToolService);
  private readonly modelService = inject(ModelService);
  private readonly voiceChatService = inject(VoiceChatService);
  private readonly audioRecorder = inject(AudioRecorderService);
  private readonly dictation = inject(DictationService);
  protected readonly systemPromptsService = inject(SystemPromptsService);
  private readonly router = inject(Router);
  private readonly handoff = inject(ComposerHandoffService);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);
  private readonly shortcutTargets = inject(ShortcutTargetsService);
  private readonly workflowRunState = inject(WorkflowRunStateService);

  // Input: session ID for file uploads
  readonly sessionId = input<string | null>(null);

  /**
   * Offer "Attach this folder" in the file-source browser (drive-folder spec
   * §4.7). Off by default: only a composer whose parent sends folders turns it
   * on, so a preview composer that drops them never offers one. Also needs
   * `features.folderAttachments`.
   */
  readonly allowFolderAttachments = input<boolean>(false);

  // Input: loading state (required - parent must provide this)
  readonly isChatLoading = input<boolean>(false);

  // Input: show file attachment controls (defaults to true)
  readonly showFileControls = input<boolean>(true);

  // Input: show voice mode toggle (defaults to true). Disabled where voice
  // is not meaningful, e.g. the assistant editor preview.
  readonly showVoiceControl = input<boolean>(true);
  /** The conversation's Agent, sent with a voice connect so voice runs it (#625). */
  readonly voiceAgentId = input<string | null>(null);

  // Input: show the Dictate (speech-to-text) button (defaults to true). Unlike
  // voice, dictation only fills this composer, so it stays on in the preview
  // panes; the input is here for an embedder that has no use for it.
  readonly showDictationControl = input<boolean>(true);

  // Input: auto-focus the textarea on load and session change (defaults to true).
  // Disabled where the input sits beside an editable form (e.g. assistant preview).
  readonly autoFocus = input<boolean>(true);

  // Input: offer the `@`-mention menu (defaults to true). Off where handing the turn to
  // another Agent makes no sense — the Agent editor's own preview, which is already
  // running the Agent being edited.
  readonly showAgentMentions = input<boolean>(true);

  /**
   * Whether one message may mention several Agents, to hand work to all of them from one
   * review sheet (workflow runs, docs/specs/workflow-runs.md §20.1). Only where a mention is a
   * mid-thread handoff, and only with `features.handoffs` and `features.workflowRuns`; off,
   * the composer keeps one mention per turn.
   */
  readonly offerMultipleMentions = input<boolean>(false);

  // Input: offer the `/` skill-command menu (defaults to true). Off in the embedded
  // previews for the same reason as `@`-mentions — those panes exercise one Agent whose
  // skills the Agent itself dictates, so a menu built from the *user's* enabled skills
  // would offer commands the previewed turn does not disclose.
  readonly showSkillCommands = input<boolean>(true);

  /**
   * Whether an announcement banner may float above this composer.
   *
   * True for the real chat and false for the embedded preview panes — an
   * agent-preview or a marketplace test-drive is exercising one specific
   * agent, and a platform-wide "new models are available" notice appearing
   * inside that small pane reads as a bug rather than an announcement.
   * Follows the same opt-out shape as the `show*` controls above.
   */
  readonly showAnnouncements = input<boolean>(true);

  /**
   * Which side of this composer an announcement takes. Supplied by the
   * container, which knows whether the composer is centred (empty state) or
   * pinned to the bottom (a conversation).
   */
  readonly announcementPlacement = input<'above' | 'below'>('above');

  /**
   * Which conversation's unsent text this composer parks and takes back, or
   * `null` (the default) to remember nothing.
   *
   * Deliberately not `sessionId`. That input is the id file uploads attach
   * to, which a new conversation mints the moment a file is staged — keying
   * drafts off it would blank the composer the instant someone attached a
   * file to text they had already typed. The container passes the *route*
   * conversation, or `NEW_CONVERSATION_DRAFT_KEY` for one not yet sent.
   *
   * Opt-in rather than opt-out, unlike the `show*` controls above: an
   * embedded preview pane is a throwaway, and text left in one should not
   * come back the next time it is opened.
   */
  readonly draftKey = input<string | null>(null);

  /**
   * The conversation layout: one row — attach, text, speech controls — with
   * the cost/context meter beside the model picker beneath the shell. False
   * (the default) is the roomy empty-state composer, text above a control
   * bar; its model picker sits beneath the shell too, so the two layouts
   * match. The container sets this once the conversation has messages.
   */
  readonly compact = input<boolean>(false);

  /**
   * Offer "Project or folder" on the line beneath a new conversation's
   * composer (docs/specs/composer-project-folder-picker.md). Opt-in, like
   * `allowFolderAttachments`: only the conversation page's empty state sets
   * it, never a thread (`compact`) and never an embedded preview. The picker
   * hides itself when neither projects nor folders have anything to offer.
   */
  readonly showScopePicker = input<boolean>(false);

  /**
   * Offer the incognito switch beside the model picker (#1738). Only the
   * conversation page's empty state for a plain chat sets it: an Agent chat
   * or a project task never writes to the user's memory anyway. Shown only
   * while the account's memory mode is "on".
   */
  readonly offerIncognito = input<boolean>(false);

  /**
   * A standing thread's composer (chief-of-staff-thread.md §5.5): no model picker and nothing
   * projected beside it. The thread sends its scope's own choices on every turn, so the cached
   * prefix stays the one the scope set.
   */
  readonly plain = input<boolean>(false);

  /** The quota tab. Off for a second composer on the same page, so the notice shows once. */
  readonly showQuotaNotice = input<boolean>(true);

  /** Goes before this composer's element ids, for a second composer on the same page. */
  readonly idPrefix = input<string>('');

  /** The resting placeholder and the field's label, in place of the general one. */
  readonly idleText = input<string | null>(null);
  private readonly incognitoChat = inject(IncognitoChatService);
  protected readonly incognitoOffered = computed(
    () => this.offerIncognito() && !this.compact() && this.incognitoChat.available(),
  );

  /**
   * The project this conversation runs in, or null. Named in the placeholder:
   * a project task has no launch card, so the empty box is what says where
   * the first message goes.
   */
  readonly project = input<ComposerProject | null>(null);
  /** The project whose file readiness shows above the composer, while that's switched on. */
  protected readonly readinessProjectId = computed(() =>
    this.features.projectFileReadiness ? (this.project()?.projectId ?? null) : null,
  );

  /**
   * Whether `@` hands a turn to another Agent here. Never in a project: a
   * project's messages run on its harness — the project's instructions,
   * memory, tools and skills — and a mention would run the turn on a personal
   * Agent with none of them, inside the project's conversation. The switch
   * would also re-write the cached prefix for that turn.
   */
  protected readonly agentMentionsOffered = computed(
    () => this.showAgentMentions() && this.project() === null,
  );

  /**
   * The `+` menu's Workflows submenu (workflow-designer.md §8.3, PR-D.2): saved workflows start
   * wherever several Agents could, so never in a Shared Project or an embedded preview. A pick
   * opens the run sheet in this conversation, or a new one when there is none yet.
   */
  protected readonly workflowsOffered = computed(
    () =>
      this.agentMentionsOffered() &&
      this.features.handoffs &&
      this.features.workflowRuns &&
      this.features.workflows,
  );

  /** Several `@`-mentions in one message (workflow runs). Never without `agentMentionsOffered`. */
  protected readonly multipleMentionsOffered = computed(
    () =>
      this.agentMentionsOffered() &&
      this.offerMultipleMentions() &&
      this.features.handoffs &&
      this.features.workflowRuns,
  );

  private readonly messageInput = viewChild<ElementRef<HTMLTextAreaElement>>('messageInput');
  private readonly fileInput = viewChild<ElementRef<HTMLInputElement>>('fileInput');
  private readonly shell = viewChild<ElementRef<HTMLElement>>('shell');
  private readonly highlightMirror = viewChild<ElementRef<HTMLElement>>('highlightMirror');

  // Use the input directly - parent controls loading state
  protected readonly isLoading = computed(() => this.isChatLoading());

  // Signals for state management
  userInput = signal('');
  isFocused = signal(false);
  isDraggingOver = signal(false);

  /**
   * Follow-ups typed while a response was streaming, oldest first.
   *
   * Enter used to mean Stop mid-stream, so a follow-up typed out of habit
   * killed the response the user was waiting on — and a send that raced the
   * single-flight guard cleared the composer before the 409 came back, eating
   * the text outright. Queueing removes both: the draft is never destroyed, so
   * there is nothing to recover, and the guard becomes unreachable for
   * user-typed follow-ups rather than merely survivable.
   *
   * A list rather than one slot, because a queue that silently drops the second
   * entry is the same bug in a smaller box.
   */
  readonly queuedMessages = signal<QueuedMessage[]>([]);

  // Track drag enter/leave depth to handle nested elements
  private dragCounter = 0;

  /** Whether a turn has been observed in flight since the last queue flush. */
  private turnInFlight = false;

  /**
   * The draft key this composer is currently mirroring, or `undefined` before
   * it has adopted one.
   *
   * The three states are distinct and all load-bearing: `undefined` means
   * there is no outgoing draft to park (first mount), `null` means
   * persistence is off for this placement, and a string is a conversation
   * whose text must be written back before the composer adopts another's.
   */
  private mirroredDraftKey: string | null | undefined = undefined;

  /**
   * An `@`-mention restored from a draft, waiting for the candidate list to
   * load so it can be re-bound to a current row. Cleared on the first resolve
   * attempt with a non-empty list — a hit binds, a miss drops it, and both are
   * final so a later list change cannot resurrect a mention the user has since
   * removed.
   */
  private readonly pendingMentionAgentId = signal<string | null>(null);

  /** Further mentions restored from a draft, re-bound as `pendingMentionAgentId` is. */
  private readonly pendingAdditionalMentionIds = signal<readonly string[]>([]);

  // Output events
  fileAttached = output<File>();
  messageSubmitted = output<Message>();
  messageCancelled = output<void>();

  /** The service holds every composer's uploads; this one shows and sends its own. */
  private readonly isMine = (upload: PendingUpload): boolean => (upload.composer ?? '') === this.idPrefix();

  // File upload state from service
  readonly pendingUploads = computed(() => this.fileUploadService.pendingUploadsList().filter(this.isMine));
  private readonly readyUploads = computed(() => this.fileUploadService.readyUploads().filter(this.isMine));
  readonly readyUploadIds = computed(() => this.readyUploads().map(upload => upload.uploadId));

  /**
   * Files on their way from a connected file source (the `+` menu's "Add from
   * Google Drive"), one card each.
   *
   * Composer-local rather than in `FileUploadService`: that service's list is
   * uploads from this browser, with a `File` to send and a percentage to show,
   * and it feeds the draft and the send. An import has neither — app-api
   * fetches the bytes — so it rides here until the server answers with the
   * file's metadata, at which point it joins `restoredAttachments` and is an
   * ordinary attachment from then on. The placeholder `File` carries only the
   * name, for the card. `uploadId` is a local `source:` id until then.
   */
  readonly importingAttachments = signal<PendingUpload[]>([]);

  /** What each in-flight or failed import was asked for, by its local id (for retry). */
  private readonly importRequests = new Map<string, { connector: FileSourceConnector; file: ImportFileRef }>();

  /**
   * Drive folders on the composer (drive-folder spec §4.7). A folder is one
   * attachment whatever its file count; app-api expands it in the background
   * and this composer polls the row so the card's count moves. Sending does
   * not wait for the expansion: the manifest says what is ready.
   */
  readonly attachedFolders = signal<ComposerFolder[]>([]);

  /** Poll timers and start times, by the card's `localId`. */
  private readonly folderPolls = new Map<string, { timer: ReturnType<typeof setTimeout> | null; startedAt: number; attempt: number; resumed: boolean }>();

  /** Folders whose id the send can carry: attached, not still being created, not failed to attach. */
  private readonly sendableFolders = computed(() =>
    this.attachedFolders().filter(folder => folder.phase === 'attached' && !!folder.folderAttachId),
  );

  /**
   * The source folders on this message, keyed as the picker's recent list is,
   * so the picker never offers one a second time. A card still being created
   * has no row yet and is missed for that fraction of a second.
   */
  protected readonly attachedFolderKeys = computed(() =>
    this.attachedFolders()
      .map(folder => folder.row)
      .filter((row): row is NonNullable<typeof row> => row !== null)
      .map(row => folderKey(row.connectorId, row.providerFolderId)),
  );

  /** How many more folders this message can take; zero hides "Attach this folder". */
  readonly remainingFolderSlots = computed(() => {
    if (!this.features.folderAttachments || !this.allowFolderAttachments()) return 0;
    return Math.min(
      Math.max(0, this.maxFoldersPerMessage() - this.attachedFolders().length),
      this.remainingFileSlots(),
    );
  });

  /**
   * An upload, an import or a folder attach still in flight: Enter waits, and
   * so does the queue. A folder only holds the send until app-api has created
   * its row (a fraction of a second); its expansion never holds it.
   */
  /**
   * Files a drop or pick accepted that have not started uploading yet. Uploads
   * run one at a time, so most of a batch waits here; counting it is what
   * stops a second pick made mid-batch from passing the per-message limit.
   */
  private readonly queuedFileCount = signal(0);

  readonly hasActivePendingUploads = computed(
    () =>
      this.queuedFileCount() > 0 ||
      this.fileUploadService.presigningFor(this.idPrefix()) > 0 ||
      this.pendingUploads().some(upload => upload.status === 'uploading' || upload.status === 'completing') ||
      this.importingAttachments().some(upload => upload.status === 'uploading') ||
      this.attachedFolders().some(folder => folder.phase === 'attaching'),
  );

  /**
   * Attachments the composer holds as server metadata rather than a local
   * upload: files attached in an earlier visit, rebuilt from the stored draft,
   * and files imported from a connected file source once app-api has them.
   *
   * Metadata, not an upload: the bytes are already in S3 and the id is all the
   * send needs, so there is nothing to re-upload and no `File` to hold. They
   * render through `app-file-card`'s existing `[file]` input — the same shape
   * the file browser passes it — which is why restoring one costs no changes
   * to the card.
   *
   * Restored ones are painted straight from storage so the cards are there on
   * first frame, then reconciled against the server (see
   * `reconcileRestoredAttachments`), which is what makes a stale or hand-edited
   * id disappear instead of failing at send time.
   */
  readonly restoredAttachments = signal<FileMetadata[]>([]);

  /**
   * Every upload id this message would carry: restored first, then the ones
   * uploaded in this sitting, so the order matches the order they were
   * attached. Both send paths read this rather than `readyUploadIds`, or a
   * restored attachment would show a card and then not travel.
   */
  readonly attachmentIds = computed(() => [
    ...new Set([
      ...this.restoredAttachments().map(attachment => attachment.uploadId),
      ...this.readyUploadIds(),
    ]),
  ]);

  /**
   * The attachments this message's combined inline budget will leave out, or
   * `null` while everything fits. Judged before send, in the order the send
   * carries them (`attachmentIds`: restored, then this sitting's uploads), with
   * the first-fit walk the backend runs. An upload still in flight counts, since
   * it will travel; a failed one and an import without its metadata yet do not.
   */
  readonly budgetOverflow = computed(() => {
    const seen = new Set<string>();
    const attachments: BudgetedAttachment[] = [];
    for (const file of this.restoredAttachments()) {
      if (seen.has(file.uploadId)) continue;
      seen.add(file.uploadId);
      attachments.push({ id: file.uploadId, filename: file.filename, mimeType: file.mimeType, sizeBytes: file.sizeBytes });
    }
    for (const upload of this.pendingUploads()) {
      if (upload.status === 'error' || seen.has(upload.uploadId)) continue;
      seen.add(upload.uploadId);
      attachments.push({
        id: upload.uploadId,
        filename: upload.file.name,
        mimeType: upload.file.type,
        sizeBytes: upload.file.size,
      });
    }
    return inlineBudgetOverflow(attachments, this.attachmentLimits.limits());
  });

  // Computed: show file attachments area
  readonly showFileAttachments = computed(
    () =>
      this.pendingUploads().length > 0 ||
      this.restoredAttachments().length > 0 ||
      this.importingAttachments().length > 0 ||
      this.attachedFolders().length > 0,
  );

  /** How many more files this message can take, counting what is on its way. */
  readonly remainingFileSlots = computed(() =>
    Math.max(
      0,
      this.maxFilesPerMessage() -
        this.pendingUploads().length -
        this.queuedFileCount() -
        this.fileUploadService.presigningFor(this.idPrefix()) -
        this.restoredAttachments().length -
        this.importingAttachments().length -
        // A folder is ONE attachment, whatever its file count (spec §9 D1).
        this.attachedFolders().length,
    ),
  );

  /**
   * Whether a follow-up typed right now could land *inside* the running turn.
   *
   * True once the turn has called at least one tool, because a tool boundary is
   * the only place an injection can go — a pure-text turn has none, which is
   * why PR #916's end-of-turn flush is a permanent fallback rather than a
   * transitional one. See docs/specs/mid-turn-steering.md (D5).
   */
  protected readonly canSteer = computed(
    () => this.isLoading() && this.steering.canSteer(this.sessionId()),
  );

  /**
   * The composer stays usable mid-stream, so the placeholder is the only place
   * the queueing behaviour announces itself before the user tries it — and the
   * two behaviours make different promises, so it has to say which one is on
   * offer. Overstating this is the failure that matters: a user told their
   * follow-up lands at the next step, who then watches it sit until the turn
   * ends, learns not to trust the affordance.
   */
  protected readonly placeholder = computed(() => {
    const locked = this.lockedReason();
    if (locked) return locked;
    // Shown only until the first words arrive; after that the transcript is
    // the textarea's value.
    if (this.isDictating()) {
      return this.dictationStatus() === 'connecting' ? 'Starting dictation…' : 'Listening…';
    }
    // A prompt awaiting an answer holds the queue, and the turn is NOT
    // streaming while it does — so the idle placeholder would be the most
    // wrong of the three: it promises immediate delivery on the one path that
    // waits the longest.
    if (this.queueHeld()) {
      return 'Send a follow-up — it goes in when you answer above';
    }
    if (!this.isLoading()) return this.idlePlaceholder();
    return this.canSteer()
      ? 'Send a follow-up — it goes in at the next step'
      : 'Send a follow-up — it goes out when this response finishes';
  });

  /**
   * The resting line, and so also where the hint rotation settles. In a
   * project it names the project, so the box says where a message goes
   * before anything is typed into it.
   */
  private readonly idlePlaceholder = computed(() => {
    const project = this.project();
    return this.idleText() ?? (project ? `Ask anything in ${project.name}…` : IDLE_PLACEHOLDER);
  });

  /**
   * Whether this conversation's queue is waiting on a consent / approval
   * prompt rather than on a running turn. Read by the placeholder and the
   * queued chips so a held follow-up explains itself instead of looking stuck.
   */
  protected readonly queueHeld = computed(() =>
    this.steering.shouldHoldQueue(this.sessionId()),
  );

  /**
   * Why nothing can go into this conversation from here, or null (#2863): a saved workflow that
   * locks the start has its run sheet open on this conversation, so the starter attaches the file
   * and presses Start, and types once the run has begun. Read from the run state for this
   * composer's own conversation rather than passed in, so every layout that renders a composer
   * follows it. Every path that adds content checks it, not only the template's `disabled`.
   */
  readonly lockedReason = computed(() => this.workflowRunState.chatLockFor(this.sessionId()));

  // =========================================================================
  // Layout
  //
  // There is no send button: Enter sends, and a button nobody clicked was
  // costing a row of height on every conversation page. What the button also
  // did has to live somewhere else, and each piece has its own home:
  //
  // - **Stop** takes voice mode's slot while a response streams (and Escape
  //   stops, when no menu or dictation is using the key).
  // - **Send on touch.** A phone has no Enter a user thinks of as "send", so on
  //   a coarse pointer return adds a line and a send button appears, in the
  //   same slot, only once there is something to send.
  // - **Why Enter did nothing** — an upload still in flight — is said in words
  //   on the status line under the shell, where the disabled button used to
  //   say it by being grey.
  //
  // Compact is one row while the draft fits on one line. Once it wraps, the
  // text takes the full width and the buttons drop to a bar beneath it (the
  // empty state's shape), so a long draft is not framed by two columns of dead
  // space. It folds back only when the draft is empty again: folding at the
  // wrap point would flip the layout back and forth on every keystroke that
  // crossed it.
  // =========================================================================

  /** A compact draft that wrapped and took the full width. */
  protected readonly unfolded = signal(false);

  /** Text on top, controls in a bar beneath: the empty state, or a compact draft that wrapped. */
  protected readonly stacked = computed(() => !this.compact() || this.unfolded());

  /**
   * Whether the primary pointer is a finger. Read live rather than once: a
   * tablet that gains a trackpad, or devtools' device toggle, flips it.
   */
  protected readonly isCoarsePointer = signal(false);

  /** There is something a send would carry. */
  private readonly hasDraft = computed(
    () => this.userInput().trim().length > 0 || this.attachmentIds().length > 0,
  );

  /** Stop, in voice mode's slot. Voice runs its own stop inside the overlay. */
  protected readonly showStop = computed(
    () => this.isLoading() && !this.isVoiceActive() && !this.isDictating(),
  );

  /**
   * Send, for touch only. Makes the same decision Enter does (`onSubmit`), so
   * mid-stream it queues a follow-up exactly as a keyboard user's Enter would.
   */
  protected readonly showTouchSend = computed(
    () => this.isCoarsePointer() && this.hasDraft() && !this.isDictating(),
  );

  /** Voice mode keeps its slot unless Stop or touch Send needs it — or voice is live, to end it. */
  protected readonly showVoiceSlot = computed(
    () =>
      this.showVoiceControl() &&
      (this.isVoiceActive() || (!this.showStop() && !this.showTouchSend())),
  );

  /**
   * One short line on the status side of the meta line, standing in for cost
   * and context while it applies. Only for the states where the composer is
   * doing something the user did not see coming — a queue held behind a prompt
   * already explains itself in the shelf above the text.
   */
  protected readonly statusHint = computed<string | null>(() => {
    if (this.isDictating()) {
      return this.dictationStatus() === 'connecting'
        ? 'Starting dictation…'
        : 'Enter to insert · Esc to cancel';
    }
    if (this.hasActivePendingUploads()) return 'Enter sends once the upload finishes';
    // Compact only: the empty state's composer streams for a frame or two at
    // most — until the first send swaps it out — and a line flashing in under
    // it for that long reads as a glitch, not a hint.
    if (this.showStop() && this.compact() && !this.isCoarsePointer()) return 'Esc to stop';
    return null;
  });

  /**
   * Whether the line holds "Project or folder": a new conversation whose page
   * asked for it, with projects or folders switched on. The picker makes the
   * final call on what it has to offer; this only keeps an empty line from
   * rendering where it could have nothing.
   */
  protected readonly scopePickerOffered = computed(
    () =>
      this.showScopePicker() &&
      !this.compact() &&
      (this.features.projects || this.remainingFolderSlots() > 0),
  );

  /**
   * Padding shared by the textarea, the highlight mirror behind it and the
   * hint overlay in front of it. The three must wrap identically, or the
   * highlight drifts off its token and the hint off the placeholder.
   */
  protected readonly fieldPadding = computed(() => {
    if (!this.compact()) return 'px-2 py-4';
    return this.unfolded() ? 'px-2 pt-2 pb-1' : 'px-2 py-2';
  });

  // =========================================================================
  // Rotating discovery hints
  //
  // `@` and `/` are the two shortcuts nothing on the page advertises: each one
  // only reveals itself once you have already typed the character that opens
  // its menu. The empty composer is where a user looks when they do not yet
  // know what to type, so it is where the hint belongs.
  //
  // Three rules keep this from being the kind of animation people file bugs
  // about:
  //
  // 1. **It is decoration, not information.** The native `placeholder`
  //    attribute never rotates — assistive tech reads one stable string. The
  //    visible line is an `aria-hidden` overlay painted over a placeholder
  //    that is transparent but still there. A placeholder that re-announced
  //    itself every few seconds would be a screen-reader defect, not a
  //    feature.
  // 2. **It stops.** One pass through the list, then it settles on the idle
  //    string for good, and the first keystroke settles it on the spot. Since
  //    nothing auto-updates indefinitely, WCAG 2.2.2 asks for no pause control
  //    that we would then have to fit into the composer's chrome.
  // 3. **It honours `prefers-reduced-motion`.** Reduce means no rotation at
  //    all — a plain static placeholder — not the same rotation with the fade
  //    taken off.
  //
  // Hints are offered only for surfaces this composer actually has: an
  // environment with Agents switched off, or a user with no skills enabled, is
  // never told to type a character that opens an empty menu.
  // =========================================================================

  /** How many times the hint has advanced since the composer last came alive. */
  private readonly hintStep = signal(0);

  /** Set once the rotation is over — by finishing its passes, or by the user typing. */
  private readonly hintsSettled = signal(false);

  /**
   * Read once at construction. A preference change mid-session lands on the
   * next load, which is acceptable for something that stops after one pass;
   * `matchMedia` is guarded because the specs run in jsdom, which has none.
   */
  private readonly prefersReducedMotion =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false;

  protected readonly composerHints = computed<string[]>(() => {
    const hints = [this.idlePlaceholder()];
    if (this.agentMentionsOffered() && this.mentionService.mentionable().length > 0) {
      hints.push('Type @ to hand this turn to one of your agents');
    }
    if (this.showSkillCommands() && this.skillCommandService.commands().length > 0) {
      // A project that binds skills offers its own, not the member's.
      hints.push(
        this.project() && this.skillCommandService.agentLocked()
          ? "Type / to run one of this project's skills"
          : 'Type / to run one of your skills',
      );
    } else if (this.showSkillCommands() && this.projectSkillsSettled()) {
      // A project that binds no skills offers none, the member's own included — a
      // skill written under Customize never reaches a project on its own. Say where
      // it does, or the member who just wrote one is left looking for it here.
      hints.push(PROJECT_SKILLS_HINT);
    }
    return hints;
  });

  /**
   * Whether the overlay is painting — and so also the gate on the textarea's
   * placeholder colour, because the two must never both be visible.
   *
   * Deliberately **not** gated on `hintsSettled`. The overlay stays up when the
   * rotation ends, resting on the idle line, so coming to rest is a cross-fade
   * onto a string rather than an unmount. Unmounting would exit-animate a copy
   * of the idle line straight off the native placeholder underneath, which
   * spells the same words — a ghost double-image on the one transition every
   * user sees.
   */
  protected readonly showHintOverlay = computed(
    () =>
      !this.prefersReducedMotion &&
      this.userInput().length === 0 &&
      !this.isDictating() &&
      !this.isLoading() &&
      !this.queueHeld() &&
      !this.lockedReason() &&
      this.composerHints().length > 1,
  );

  /**
   * Placeholder colour follows the hint overlay (the two must never both show);
   * text colour goes italic and a step lighter while a dictation preview is
   * showing, so heard-but-not-inserted words read as provisional.
   */
  protected readonly textareaClass = computed(() => {
    const placeholder = this.showHintOverlay()
      ? 'placeholder:text-transparent'
      : 'placeholder:text-gray-500 dark:placeholder:text-gray-400';
    const text = this.isDictating()
      ? 'italic text-gray-600 dark:text-gray-300'
      : 'text-gray-900 dark:text-gray-100';
    const minHeight = this.compact() ? 'min-h-10' : 'min-h-15';
    return `${placeholder} ${text} ${minHeight} ${this.fieldPadding()}`;
  });

  /** Whether the hint is still advancing, as opposed to resting on the idle line. */
  protected readonly rotateHints = computed(
    () => this.showHintOverlay() && !this.hintsSettled(),
  );

  /**
   * The hint to paint, as a single-item list.
   *
   * A list rather than a string because `@for`'s `track` is what swaps the
   * node on each rotation, and the node is what carries `animate.enter` /
   * `animate.leave`: a reused element with a new interpolation animates
   * nothing. Both nodes are absolutely positioned in the same spot, so the
   * outgoing line rises out while the incoming one rises in.
   */
  protected readonly visibleHint = computed<string[]>(() => {
    if (!this.showHintOverlay()) return [];
    const hints = this.composerHints();
    return [hints[this.hintStep() % hints.length]];
  });

  /**
   * Come to rest on the idle line. Called when the passes run out, and on the
   * first keystroke — a user who is typing has stopped needing to be told how
   * to start.
   */
  private settleHints(): void {
    this.hintsSettled.set(true);
    this.hintStep.set(0);
  }

  // Computed: can submit (has content or ready files)
  readonly canSubmit = computed(() => {
    const hasText = this.userInput().trim().length > 0;
    const hasReadyFiles = this.attachmentIds().length > 0 || this.sendableFolders().length > 0;
    const isUploading = this.hasActivePendingUploads();
    return (hasText || hasReadyFiles) && !isUploading;
  });

  // Allowed file types for input accept attribute
  readonly acceptedFileTypes = ALLOWED_EXTENSIONS.join(',');

  // Voice state (from VoiceChatService)
  readonly voiceStatus = this.voiceChatService.status;
  readonly isVoiceActive = this.voiceChatService.isVoiceActive;
  readonly voiceTranscript = this.voiceChatService.agentTranscript;

  readonly voiceButtonClass = computed(() => {
    const status = this.voiceStatus();
    const base = 'flex size-10 items-center justify-center rounded-lg transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-primary)]';
    switch (status) {
      case 'listening':
        return `${base} bg-state-danger-100 text-state-danger-700 dark:bg-state-danger-900/30 dark:text-state-danger-400 animate-pulse`;
      case 'speaking':
        return `${base} bg-state-success-100 text-state-success-700 dark:bg-state-success-900/30 dark:text-state-success-400`;
      case 'connecting':
        return `${base} bg-state-warning-100 text-state-warning-700 dark:bg-state-warning-900/30 dark:text-state-warning-400`;
      default:
        return `${base} text-gray-500 dark:text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/5 dark:hover:text-gray-300`;
    }
  });

  readonly voiceAriaLabel = computed(() => {
    const status = this.voiceStatus();
    switch (status) {
      case 'listening': return 'Listening... Click to stop voice';
      case 'speaking': return 'Agent is speaking... Click to stop voice';
      case 'connecting': return 'Connecting voice...';
      default: return 'Start voice conversation';
    }
  });

  readonly voiceTooltip = computed(() => {
    const status = this.voiceStatus();
    switch (status) {
      case 'listening': return 'Listening...';
      case 'speaking': return 'Speaking...';
      case 'connecting': return 'Connecting...';
      default: return 'Voice mode';
    }
  });

  // ---- Voice mode options (the chevron beside the waveform) ----

  /** Every catalog voice, grouped by language, in catalog order. */
  protected readonly voiceGroups = VOICE_GROUPS;
  protected readonly voiceDescription = voiceDescription;
  /** The voice the next session speaks with, and its catalog entry. */
  protected readonly selectedVoiceId = this.voiceChatService.voiceId;
  protected readonly selectedVoice = this.voiceChatService.voice;

  /** The microphone the recorder will open, or null for the browser default. */
  protected readonly inputDeviceId = this.audioRecorder.inputDeviceId;
  /** Microphones seen the last time the menu opened; refreshed on each open. */
  protected readonly microphones = signal<AudioInputDevice[]>([]);
  /** Labels stay blank until mic access has been granted once. */
  protected readonly microphoneLabelsKnown = computed(() => this.microphones().some((m) => !!m.label));
  protected readonly selectedMicrophoneLabel = computed(() => {
    const id = this.inputDeviceId();
    if (!id) return 'System default';
    const index = this.microphones().findIndex((m) => m.deviceId === id);
    if (index < 0) return 'Chosen device';
    return this.microphones()[index].label || `Microphone ${index + 1}`;
  });

  protected readonly voiceMenuOpen = signal(false);

  /**
   * The options menu opens upward from the control's right edge: the composer
   * sits at the bottom of the viewport, and the control at its right end.
   */
  protected readonly voiceMenuPositions: ConnectedPosition[] = [
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -8 },
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 8 },
  ];

  /** Submenus fly out to the left of their row (the menu hugs the right edge), flipping right when cramped. */
  protected readonly voiceSubmenuPositions: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'end', overlayY: 'bottom', offsetX: -4 },
    { originX: 'end', originY: 'bottom', overlayX: 'start', overlayY: 'bottom', offsetX: 4 },
    { originX: 'start', originY: 'top', overlayX: 'end', overlayY: 'top', offsetX: -4 },
    { originX: 'end', originY: 'top', overlayX: 'start', overlayY: 'top', offsetX: 4 },
  ];

  protected onVoiceMenuOpened(): void {
    this.voiceMenuOpen.set(true);
    // Enumerate on open, not at construction: the list changes when a headset
    // is plugged in, and enumerating is cheap. Labels appear once the user has
    // granted mic access, so the second open after a first session names them.
    void this.audioRecorder.listInputDevices().then((devices) => this.microphones.set(devices));
  }

  protected onVoiceMenuClosed(): void {
    this.voiceMenuOpen.set(false);
  }

  /** Persisted on the account; applies to the next voice session. */
  protected selectVoice(voiceId: string): void {
    void this.voiceChatService.setVoice(voiceId);
  }

  /** Per-browser; applies to the next capture (voice mode and dictation both). */
  protected selectMicrophone(deviceId: string | null): void {
    this.audioRecorder.setInputDevice(deviceId);
  }

  // =========================================================================
  // Dictation
  //
  // Speech-to-text into this composer. While it runs the textarea shows the
  // anchored text with the live transcript spliced in, read-only and in
  // italics; `userInput` is not touched until Done, so a Cancel restores the
  // composer exactly and a draft never captures a half-heard partial.
  //
  // `DictationService` is a root singleton; `ownsDictation` scopes its state
  // to the composer that started it, so an embedded preview composer never
  // renders another composer's dictation.
  // =========================================================================

  private readonly ownsDictation = signal(false);
  private readonly dictationAnchor = signal<DictationAnchor | null>(null);

  protected readonly isDictating = computed(
    () => this.ownsDictation() && this.dictation.isActive(),
  );
  protected readonly dictationStatus = this.dictation.status;
  protected readonly dictationLevels = this.dictation.levels;

  protected readonly showDictateButton = computed(
    () =>
      this.showDictationControl() &&
      this.dictation.isSupported() &&
      !this.dictation.unavailable(),
  );

  /** The live composed text while dictating, or null when not. */
  private readonly dictationPreview = computed(() => {
    const anchor = this.dictationAnchor();
    if (!anchor || !this.isDictating()) return null;
    return spliceDictation(anchor, this.dictation.transcript()).value;
  });

  /** What the textarea shows: the dictation preview while it runs, else the user's text. */
  protected readonly composerText = computed(() => this.dictationPreview() ?? this.userInput());

  // =========================================================================
  // `@`-mention (Marketplace D11)
  //
  // Mentioning an Agent hands **that turn** to its model, tools and skills without
  // leaving the thread. The conversation is not bound to it: the mention rides one
  // request, and the next plain message is plain chat again.
  //
  // The menu opens on an `@` that starts a word and closes on anything that ends the
  // token — whitespace, a second `@`, moving the caret away, or Escape. `mentionedAgent`
  // survives the menu closing, because the *selection* is a property of the pending turn
  // while the menu is a property of what is being typed right now.
  // =========================================================================
  private readonly mentionService = inject(AgentMentionService);

  /** The Agent this turn will be handed to, once picked. Cleared on submit. */
  readonly mentionedAgent = signal<MentionableAgent | null>(null);

  /**
   * The second to eighth Agents, when one message mentions several (workflow runs). Empty
   * unless `multipleMentionsOffered`, and cleared with `mentionedAgent`.
   */
  readonly additionalMentions = signal<readonly MentionableAgent[]>([]);

  /** Every Agent this message is handed to, in the order they were mentioned. */
  readonly mentionedAgents = computed<readonly MentionableAgent[]>(() => {
    const first = this.mentionedAgent();
    return first ? [first, ...this.additionalMentions()] : [];
  });

  /** The `@…` token under the caret, or null when the caret is not in one. */
  private readonly mentionToken = signal<MentionToken | null>(null);

  readonly mentionActiveIndex = signal(0);

  readonly mentionResults = computed(() => {
    const token = this.mentionToken();
    if (!token) return [];
    // An Agent already mentioned is not offered twice.
    const taken = new Set(this.mentionedAgents().map((agent) => agent.agentId));
    const results = this.mentionService.search(token.query);
    return taken.size ? results.filter((agent) => !taken.has(agent.agentId)) : results;
  });

  /**
   * The caret is inside a `@Name` already committed. Names contain spaces, so without this a
   * click back into one would re-open the menu on its first word.
   */
  private readonly tokenOnCommittedMention = computed(() => {
    const token = this.mentionToken();
    if (!token) return false;
    const text = this.userInput();
    return this.mentionedAgents().some((agent) => text.startsWith(`@${agent.name}`, token.start));
  });

  /**
   * With several mentions offered, a ninth is refused: the menu gives way to a helper line
   * (§20.5, "Up to 8 Agents in one handoff").
   */
  readonly mentionLimitReached = computed(
    () =>
      this.multipleMentionsOffered() &&
      this.mentionToken() !== null &&
      this.mentionedAgents().length >= MAX_RUN_STEPS &&
      !this.tokenOnCommittedMention(),
  );

  /**
   * The menu opens only when there is something to offer, and only when the turn is not
   * already spoken for.
   *
   * A user with no Agents — or an environment with the whole surface switched off, where
   * both source calls 404 — must be able to type `@` in a sentence without a menu
   * appearing to say it has nothing. Once the lists load, the token is still set and the
   * menu pops in on its own.
   *
   * **One mention per turn.** D11 hands *the* turn to *an* Agent, so a second mention has
   * nothing to mean. Suppressing the menu while one is pending also stops it re-opening
   * when the caret lands back inside the `@Name` text already committed — names contain
   * spaces, so that would otherwise happen constantly. Deleting the `@Name` is how you
   * change your mind (`dropStaleMention`).
   */
  readonly isMentionMenuOpen = computed(
    () =>
      this.agentMentionsOffered() &&
      this.mentionToken() !== null &&
      (this.mentionedAgent() === null ||
        // Workflow runs: further Agents for the same handoff, up to the run's limit.
        (this.multipleMentionsOffered() &&
          this.mentionedAgents().length < MAX_RUN_STEPS &&
          !this.tokenOnCommittedMention())) &&
      this.mentionService.mentionable().length > 0,
  );

  readonly mentionQuery = computed(() => this.mentionToken()?.query ?? '');

  // =========================================================================
  // `/` skill commands
  //
  // Typing `/pdf-workflows` invokes that skill for **this message**. The scope is
  // deliberately the skills the user already has switched on, so the command changes
  // nothing about what the turn discloses to the model — the same `<available_skills>`
  // block ships either way and the cacheable prefix is untouched. All the backend adds is
  // a one-line directive telling the model to activate the named skill before answering.
  //
  // **The text is the state.** Unlike the `@` menu, there is no remembered pick: the
  // invoked set is derived from what is in the composer, because a slug is a single
  // unambiguous token and reading it back is exact. That makes a hand-typed command work
  // identically to a menu pick, and it removes the whole class of bugs where a chip and
  // the message text disagree about what is about to happen.
  // =========================================================================
  private readonly skillCommandService = inject(SkillCommandService);

  /** The `/…` token under the caret, or null when the caret is not in one. */
  private readonly skillToken = signal<MentionToken | null>(null);

  readonly skillActiveIndex = signal(0);

  readonly skillResults = computed(() => {
    const token = this.skillToken();
    return token ? this.skillCommandService.search(token.query) : [];
  });

  /**
   * The conversation runs in a project whose harness dictates the skills. The `/` menu
   * then speaks for the project: its rows are the project's skills, its empty state says
   * where those are chosen, and its last row opens the project's Skills page rather than
   * Customize, which cannot change a project.
   */
  readonly projectSkillsLocked = computed(
    () => this.project() !== null && this.skillCommandService.agentLocked(),
  );

  /**
   * The project's skills are locked *and* resolved for this member. An empty command
   * list before that means "not here yet", not "none", so the empty-state hint and the
   * menu that carries it wait for this rather than telling a member their project has
   * no skills while the list is still on its way.
   */
  readonly projectSkillsSettled = computed(
    () => this.projectSkillsLocked() && !this.skillCommandService.resolving(),
  );

  /**
   * The menu opens only when there is something to offer.
   *
   * `/` is far more common in prose than `@` — dates, fractions, "and/or", paths, URLs —
   * so the token rule below is what does the real work; this only stops an empty menu
   * appearing for a user who has no skills switched on. In a project the menu opens
   * even with no skills bound, because then it has something to say: the empty state
   * names the Skills page, which is the answer to "where did my skill go?" at the
   * moment the question is asked.
   */
  readonly isSkillMenuOpen = computed(
    () =>
      this.showSkillCommands() &&
      this.skillToken() !== null &&
      (this.skillCommandService.commands().length > 0 || this.projectSkillsSettled()),
  );

  readonly skillQuery = computed(() => this.skillToken()?.query ?? '');

  /** The skills this message will invoke, read straight out of the composer text. */
  readonly invokedSkills = computed<SkillCommand[]>(() => {
    if (!this.showSkillCommands()) return [];
    const commands = this.skillCommandService.commands();
    return findSkillCommands(
      this.userInput(),
      commands.map((command) => command.slug),
    )
      .map((slug) => commands.find((command) => command.slug === slug))
      .filter((command): command is SkillCommand => command !== undefined);
  });

  private invokedSkillIds(): string[] | undefined {
    const ids = this.invokedSkills().map((command) => command.skillId);
    return ids.length > 0 ? ids : undefined;
  }

  /**
   * The draft split into plain and live runs, for the mirror layer painted
   * behind the textarea — or null when nothing in it is live, so the mirror is
   * not rendered at all.
   *
   * This is the whole indicator for `@` and `/` now. A chip beside the input
   * said the same thing as the token already in the text, and cost the compact
   * row its width; a tint on the token itself says it in place. Off while
   * dictating, when the textarea shows a preview rather than `userInput`.
   */
  protected readonly highlightSegments = computed<ComposerSegment[] | null>(() => {
    if (this.isDictating()) return null;
    const text = this.userInput();
    const ranges = findHighlightRanges(
      text,
      this.mentionedAgents().map((agent) => agent.name),
      this.invokedSkills().map((command) => command.slug),
    );
    return toSegments(text, ranges);
  });

  /**
   * Only one of the two menus is ever open. `@` wins a tie because it is the narrower
   * token (a `@` cannot also be the start of a `/` command), and because both menus
   * claiming the arrow keys would make neither usable.
   */
  readonly isSkillMenuVisible = computed(() => this.isSkillMenuOpen() && !this.isMentionMenuOpen());

  constructor() {
    // The composer judges drops against the fallback until this answers.
    void this.attachmentLimits.load();

    // Walk the rotating hints once, then stop for good. The interval is torn
    // down the moment `rotateHints` goes false — the user typed, a turn
    // started, or the pass finished — so nothing ticks behind an idle tab's
    // composer for the life of the session.
    effect((onCleanup) => {
      if (!this.rotateHints()) return;
      // A whole number of passes, so the last advance lands back on the idle
      // line — the rotation always comes to rest on the string the composer
      // would have shown anyway.
      const steps = this.composerHints().length * HINT_PASSES;
      const timer = setInterval(() => {
        const step = untracked(this.hintStep) + 1;
        if (step > steps) {
          this.settleHints();
          return;
        }
        this.hintStep.set(step);
      }, HINT_ROTATION_MS);
      onCleanup(() => clearInterval(timer));
    });

    // Focus the textarea on first mount...
    // ...and size it, because a draft restored before the view existed set the
    // signal but had no element to grow.
    afterNextRender(() => {
      this.focusInput();
      this.sizeTextareaTo(untracked(this.userInput));
      // A compact composer mounted by the first send: shrink from the empty
      // state's composer rather than appearing at the final size.
      if (untracked(this.compact)) {
        const from = this.handoff.take();
        const shell = this.shell()?.nativeElement;
        if (from && shell) this.animateShellFrom(shell, from);
      }
    });

    // Shift+Esc, from anywhere on the page, comes back to this field.
    this.destroyRef.onDestroy(
      // A locked composer is no place to land (#2863): the shortcut finds nothing rather than a dead field.
      this.shortcutTargets.registerComposer(() => (this.lockedReason() ? undefined : this.messageInput()?.nativeElement)),
    );

    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      const pointer = window.matchMedia('(pointer: coarse)');
      this.isCoarsePointer.set(pointer.matches);
      const onPointerChange = (event: MediaQueryListEvent) => this.isCoarsePointer.set(event.matches);
      pointer.addEventListener?.('change', onPointerChange);
      this.destroyRef.onDestroy(() => pointer.removeEventListener?.('change', onPointerChange));
    }

    // Fold a wrapped compact draft back to one row once it is empty — after a
    // send, a queue, or the user clearing it. Never earlier: see "Layout".
    effect(() => {
      if (this.unfolded() && this.userInput().length === 0 && !this.isDictating()) {
        untracked(() => this.setUnfolded(false));
      }
    });
    // ...and whenever the session changes (new or existing). When switching
    // between sessions in the messages view the component instance is reused,
    // so afterNextRender alone would not refocus.
    effect(() => {
      const sessionId = this.sessionId();
      this.focusInput();
      // A brand-new conversation is the one moment the hints are worth showing
      // again: the composer is empty, the user has not committed to anything,
      // and this instance is reused across sessions so nothing else would
      // reset them. Opening an *existing* conversation deliberately does not
      // restart them — that would turn a hint into a tic.
      if (sessionId === null) {
        this.hintStep.set(0);
        this.hintsSettled.set(false);
      }
    });

    // Park the composer's unsent text under its conversation, and take back
    // whatever was parked when the user returns to one.
    //
    // A single effect over both signals, because the two cases have to be
    // told apart: when only the text changed, mirror it; when the
    // conversation changed, the text still belongs to the one being left, so
    // it is written *there* before this composer adopts the new one's draft.
    // Keying the write off the incoming conversation instead would file one
    // thread's half-written question under another's.
    //
    // Every path that empties the composer — send, queue-as-follow-up, the
    // user deleting it — flows through `userInput` and so forgets the draft
    // without naming it. The one exception is send: it also writes at once
    // (`persistDraftNow`), because the first send can destroy this instance
    // before the effect runs again.
    effect(() => {
      const key = this.draftKey();
      const draft = this.composerDraftSnapshot();
      untracked(() => this.syncDraft(key, draft));
    });

    // The page found that the files in this composer's restored draft belong
    // to a conversation already sent (`discardAttachments`); take the cards
    // down so they are neither shown nor sent from here.
    effect(() => {
      const discarded = this.draftStorage.discarded();
      if (!discarded) return;
      untracked(() => {
        if (discarded.key !== this.mirroredDraftKey) return;
        this.restoredAttachments.set([]);
        this.stopAllFolderPolls();
        this.attachedFolders.set([]);
      });
    });

    // A saved workflow's run started with files from this composer, and they went to the run
    // (`releaseAttachments`): take those cards down and leave the rest of the draft as it is.
    effect(() => {
      const released = this.draftStorage.released();
      if (!released) return;
      untracked(() => {
        if (released.key !== this.mirroredDraftKey) return;
        for (const uploadId of released.uploadIds) this.onFileRemove(uploadId);
      });
    });

    // Picking a project after an `@`-mention un-hands the turn: the `@Name`
    // stays in the text as prose, but the send must not carry the Agent past
    // a project that offers no mentions.
    effect(() => {
      if (this.agentMentionsOffered()) return;
      untracked(() => {
        this.mentionedAgent.set(null);
        this.additionalMentions.set([]);
        this.pendingMentionAgentId.set(null);
        this.pendingAdditionalMentionIds.set([]);
        this.mentionToken.set(null);
      });
    });

    // Re-bind a restored `@`-mention once the candidate list arrives.
    //
    // The draft stores the Agent's id, not the row: a name, icon or tagline
    // that changed since the draft was written must come back current, and an
    // Agent that was deleted or unshared must come back not at all rather than
    // as a stale row the send would reject. The list loads lazily, so this
    // waits for it instead of resolving at adopt time — `pendingMentionAgentId`
    // is what holds the intent across that gap.
    effect(() => {
      const candidates = this.mentionService.mentionable();
      const wanted = this.pendingMentionAgentId();
      if (!wanted || candidates.length === 0 || !this.agentMentionsOffered()) return;
      const match = candidates.find(agent => agent.agentId === wanted);
      untracked(() => {
        this.pendingMentionAgentId.set(null);
        if (match) this.mentionedAgent.set(match);
        // A draft's further mentions come back only with the first, and only where several
        // are still offered; each resolves or drops as the first does.
        const more = this.pendingAdditionalMentionIds();
        this.pendingAdditionalMentionIds.set([]);
        if (match && more.length && this.multipleMentionsOffered()) {
          this.additionalMentions.set(
            more
              .map(id => candidates.find(agent => agent.agentId === id))
              .filter((agent): agent is MentionableAgent => !!agent && agent.agentId !== match.agentId)
              .slice(0, MAX_RUN_STEPS - 1),
          );
        }
      });
    });

    // A feature (today: the feedback retry-with-correction) can hand this
    // composer a draft for its session. Set it, size the textarea to it and
    // focus so the user edits and sends; never submit on their behalf.
    effect(() => {
      const draft = this.composerDraft.pending();
      const sessionId = untracked(this.sessionId);
      if (!draft || draft.sessionId !== sessionId) return;
      const taken = untracked(() => this.composerDraft.consume(sessionId));
      if (!taken) return;
      // A reply's quote goes ahead of what the user has typed, replacing an earlier quote.
      const text = taken.quote ? withQuote(taken.text, untracked(this.userInput)) : taken.text;
      this.userInput.set(text);
      const textarea = this.messageInput()?.nativeElement;
      if (textarea) {
        textarea.value = text;
        this.autoResize(textarea);
        textarea.focus();
        textarea.setSelectionRange(text.length, text.length);
      }
    });

    // Mirror the queue into SteeringService so the resume path can carry it
    // into the turn it restarts without reaching into this component.
    effect(() => {
      const sessionId = this.sessionId();
      const queue = this.queuedMessages();
      untracked(() =>
        this.steering.publishQueue(
          sessionId,
          queue.map(q => ({ id: q.id, text: q.content })),
        ),
      );
    });

    // Drop entries the backend confirmed it injected mid-turn.
    //
    // This is what keeps the two delivery paths from both firing: once
    // `steering_applied` lands, the text is in conversation history and the
    // falling-edge flush below must not send it again. It runs on the ack, not
    // on the falling edge, precisely so it wins that race — the ack is emitted
    // ahead of `done`, and `isChatLoading` only falls after the stream closes.
    effect(() => {
      const applied = this.steering.applied();
      if (applied.length === 0) return;
      untracked(() => {
        const queue = this.queuedMessages();
        for (const entryId of applied) {
          // Consume regardless of whether we hold the entry: an ack for
          // another composer's entry (or one already removed) is finished
          // business either way, and leaving it would grow the list forever.
          this.steering.consumeApplied(entryId);
        }
        const appliedIds = new Set(applied);
        const remaining = queue.filter(q => !appliedIds.has(q.id));
        if (remaining.length !== queue.length) {
          this.queuedMessages.set(remaining);
        }
      });
    });

    // Send one queued follow-up per completed turn.
    //
    // Edge-triggered on loading going true -> false, not level-triggered on
    // "idle with something waiting". The parent only raises `isChatLoading`
    // after `messageSubmitted` round-trips through the chat service, so a level
    // check sees itself as still-idle immediately after emitting and drains the
    // whole queue in one pass — straight into the single-flight guard that
    // rejects the second turn. Consuming the edge is what holds it to one.
    //
    // The parent cannot tell us *how* the turn ended, and it doesn't need to:
    // done, aborted and errored all land on the same falling edge, which is
    // what makes the three paths symmetric without three code paths.
    effect(() => {
      if (this.isLoading()) {
        this.turnInFlight = true;
        return;
      }
      if (!this.turnInFlight) return;
      // Hold while a consent / approval prompt for this conversation is
      // waiting on the user. Flushing here would start a new turn that
      // abandons the paused one they are in the middle of answering, and can
      // race the resume that follows into the single-flight guard. Answering
      // the prompt carries the queue into the resumed turn; dismissing it
      // clears the prompt, which re-runs this effect and flushes normally —
      // so the hold is always bounded by an action the user already has.
      // See docs/specs/mid-turn-steering.md ("Paused turns").
      if (this.steering.shouldHoldQueue(this.sessionId())) return;
      // A locked workflow's sheet opened here (#2863): what was queued waits for Start, or Cancel.
      if (this.lockedReason()) return;
      // A turn that ended in an error hands the queue back instead of
      // sending it. What was typed while a failing turn sat silent ("is this
      // working?", or the next request) was written against a turn the user
      // now knows failed, and sending it the instant the error lands starts a
      // new turn under the failed one's "Please try again" without the user
      // choosing to. Worse, the first turn after a failure re-sends the failed
      // turn's attachments, so the failed request quietly runs again with it.
      // Back in the composer, Enter sends it — one deliberate step.
      const sessionId = this.sessionId();
      if (sessionId && untracked(() => this.chatState.stopReasonFor(sessionId)) === 'error') {
        this.turnInFlight = false;
        untracked(() => this.returnQueueToComposer());
        return;
      }
      const [next, ...rest] = untracked(() => this.queuedMessages());
      if (!next) return;
      // Consume the edge before emitting: the next message waits for the next
      // turn to start and finish. If the parent never starts one, the follow-up
      // stays visible and removable rather than being fired into a rejection.
      this.turnInFlight = false;
      this.queuedMessages.set(rest);
      // Built field by field rather than spread: the entry also carries queue
      // bookkeeping (`id`, `armed`, cached attachment metadata) that is ours,
      // not the conversation's.
      this.messageSubmitted.emit({
        content: next.content,
        timestamp: new Date(),
        fileUploadIds: next.fileUploadIds,
        folders: next.folders,
        mentionAgentId: next.mentionAgentId,
        mentionAgentIds: next.mentionAgentIds,
        invokedSkillIds: next.invokedSkillIds,
        pastedChars: next.pastedChars,
      });
    });

    // Keep the textarea's height tracking the transcript as it grows, and
    // keep the newest words in view.
    effect(() => {
      const preview = this.dictationPreview();
      if (preview === null) return;
      const textarea = this.messageInput()?.nativeElement;
      if (!textarea) return;
      textarea.value = preview;
      this.autoResize(textarea);
      textarea.scrollTop = textarea.scrollHeight;
    });

    // The conversation changed under a running dictation (the route moving
    // from a new chat to its id after a send, or the user switching threads).
    // Re-anchor at the end of the composer that is now showing rather than
    // cancel: the user is mid-sentence, and the old anchor's text has already
    // been parked with its own conversation by the draft effect above.
    effect(() => {
      this.draftKey();
      untracked(() => {
        if (!this.ownsDictation()) return;
        this.dictationAnchor.set({ before: this.userInput(), after: '' });
      });
    });

    inject(DestroyRef).onDestroy(() => this.cancelDictation());
    // A locked workflow's sheet opening here ends a dictation, which would otherwise land text in
    // a box the starter can't send from, and a voice conversation, which would keep talking into
    // the conversation (#2863).
    effect(() => {
      if (!this.lockedReason()) return;
      untracked(() => {
        this.cancelDictation();
        if (this.isVoiceActive()) void this.voiceChatService.disconnect();
      });
    });
    // File this composer's uploads under its draft and release them, as a
    // conversation change does (`syncDraft`). `FileUploadService` outlives the
    // composer, so without this the composer that replaces it (another Agent's
    // new conversation renders a new one) shows them and files them as its own.
    // A replacement with the same key gets them back from the draft.
    inject(DestroyRef).onDestroy(() => {
      if (!this.mirroredDraftKey) return;
      const draft = this.composerDraftSnapshot();
      this.draftStorage.write(this.mirroredDraftKey, draft);
      this.composerEmpty.note(this.mirroredDraftKey, draft);
      this.fileUploadService.clearReadyUploads(this.idPrefix());
    });
    // A folder card's poll must not outlive the composer that shows it.
    inject(DestroyRef).onDestroy(() => {
      this.stopAllFolderPolls();
      this.consentWatch?.destroy();
    });

    // A folder refreshed from its chip on a sent message (spec §4.6) comes
    // onto this composer as a card, so the next message carries a manifest of
    // the folder as it is now. Only for this conversation, only once.
    effect(() => {
      const handoff = this.folderRefresh.handoff();
      const sessionId = this.sessionId();
      if (!handoff || !sessionId || handoff.sessionId !== sessionId) return;
      untracked(() => {
        this.folderRefresh.take();
        this.adoptRefreshedFolder(handoff.row);
      });
    });
  }

  private focusInput(): void {
    // Never into a locked field (#2863): the run sheet takes focus when it opens.
    if (this.autoFocus() && !untracked(this.lockedReason)) {
      this.messageInput()?.nativeElement.focus();
    }
  }

  /**
   * Everything about the composer worth coming back to, as one value the
   * persistence effect can depend on.
   *
   * **Only unarmed follow-ups are captured.** An armed entry is one the
   * backend has confirmed it holds against the running turn, so the user's
   * words are already delivered and restoring them would be the duplicate;
   * an unarmed one has no such confirmation and dies with this component, so
   * it is the one actually at risk. Between those two the ambiguous case —
   * armed while the arm request was still in flight — resolves as a visible
   * duplicate rather than a silent loss, which is the same trade the queue
   * itself makes (see `QueuedMessage.armed`).
   */
  private composerDraftSnapshot(): StoredComposerDraft {
    const queuedEntries = this.queuedMessages().filter(entry => !entry.armed);
    const attachments = [
      ...this.attachmentMetadata(),
      // A queued follow-up carries its own attachments; they are just as unsent
      // as the composer's, and folding the text back without them would send
      // the question without the file it was about.
      ...queuedEntries.flatMap(entry => entry.attachments ?? []),
    ];
    const folders = [
      ...this.folderDraft(),
      ...queuedEntries.flatMap(entry => entry.storedFolders ?? []),
    ];
    return {
      text: this.userInput(),
      mentionAgentId: this.mentionedAgent()?.agentId ?? this.pendingMentionAgentId() ?? undefined,
      additionalMentionAgentIds: this.additionalMentionDraft(),
      queued: queuedEntries.map(entry => entry.content).filter(content => !!content),
      attachments: dedupeAttachments(attachments),
      folders: dedupeFolders(folders),
      attachmentSessionId: this.sessionId() ?? undefined,
    };
  }

  /** Every attachment currently on the composer, in the order it will be sent. */
  private attachmentMetadata(): StoredAttachment[] {
    return dedupeAttachments([
      ...this.restoredAttachments().map(toStoredAttachment),
      ...this.readyUploads().map(upload => ({
        uploadId: upload.uploadId,
        filename: upload.file.name,
        mimeType: upload.file.type || 'application/octet-stream',
        sizeBytes: upload.file.size,
      })),
    ]);
  }

  /**
   * Mirror the composer into storage, or swap drafts when the conversation
   * changed. See the effect in the constructor.
   */
  private syncDraft(key: string | null, draft: StoredComposerDraft): void {
    if (key === this.mirroredDraftKey) {
      if (key !== null) this.draftStorage.write(key, draft);
      this.composerEmpty.note(key, draft);
      return;
    }
    // `draft` is the outgoing conversation's — park it there first. `undefined`
    // is first mount, where there is nothing to park.
    if (this.mirroredDraftKey) {
      this.draftStorage.write(this.mirroredDraftKey, draft);
      this.composerEmpty.note(this.mirroredDraftKey, draft);
      // `FileUploadService` is application-wide, so its pending list is not
      // scoped to a conversation by itself. The line above just filed these
      // under the conversation being left; releasing them here is what stops
      // them following the user into the next one.
      this.fileUploadService.clearReadyUploads(this.idPrefix());
    }
    this.mirroredDraftKey = key;
    this.adoptDraft(key === null ? EMPTY_DRAFT : this.draftStorage.read(key));
    // Write the adopted state straight back, rather than waiting for the next
    // change. On first mount there is nothing to wait for, and a file staged
    // from the empty-state page before this composer rendered would otherwise
    // never be filed against the conversation at all.
    if (key !== null) {
      const adopted = this.composerDraftSnapshot();
      this.draftStorage.write(key, adopted);
      this.composerEmpty.note(key, adopted);
    }
  }

  /**
   * Write the composer's state under its conversation now, instead of on the
   * draft effect's next run.
   *
   * The first send from the empty state swaps this composer for the compact
   * one, and the swap destroys this instance before its effect runs again. The
   * mirrored draft would then still hold the message just sent, and every later
   * New Session would open with it in the composer.
   */
  private persistDraftNow(): void {
    if (this.mirroredDraftKey) {
      const draft = this.composerDraftSnapshot();
      this.draftStorage.write(this.mirroredDraftKey, draft);
      this.composerEmpty.note(this.mirroredDraftKey, draft);
    }
  }

  /**
   * Replace the composer's contents with a conversation's remembered draft
   * (or empty it, when that conversation has none).
   *
   * **Queued follow-ups come back as composer text, not as queued chips.** A
   * chip promises the follow-up goes out when the turn ends, and after a
   * reload there is no turn left to hang that promise on: the flush is
   * edge-triggered on a stream this component never saw start, so a restored
   * chip would sit there forever. Text makes no promise and loses nothing —
   * the user presses Enter and it queues again. They land ahead of the live
   * text because that is the order they were written in.
   *
   * The textarea is written directly as well as through the signal: the
   * `[value]` binding only lands on the next change detection, and the resize
   * below has to measure the new text, not the old.
   */
  private adoptDraft(draft: StoredComposerDraft): void {
    const text = [...(draft.queued ?? []), draft.text]
      .map(part => part.trim())
      .filter(part => !!part)
      .join('\n\n');

    this.userInput.set(text);
    this.mentionedAgent.set(null);
    this.additionalMentions.set([]);
    this.pendingMentionAgentId.set(draft.mentionAgentId ?? null);
    this.pendingAdditionalMentionIds.set(draft.additionalMentionAgentIds ?? []);
    if (draft.mentionAgentId) void this.mentionService.load();
    this.closeMentionMenu();
    this.closeSkillMenu();

    const restored = (draft.attachments ?? []).map(attachment =>
      toFileMetadata(attachment, draft.attachmentSessionId ?? ''),
    );
    // So the sent message shows a card for a file attached in an earlier
    // visit, which `FileUploadService` never saw upload.
    for (const file of restored) this.fileUploadService.registerKnownFile(file);
    this.restoredAttachments.set(restored);
    void this.reconcileRestoredAttachments(draft.attachmentSessionId);
    this.adoptFolders(draft.folders ?? [], draft.attachmentSessionId);

    const textarea = this.messageInput()?.nativeElement;
    if (textarea) textarea.value = text;
    this.sizeTextareaTo(text);
  }

  /**
   * Check restored attachments against the server and drop what it does not
   * confirm.
   *
   * The cards are already on screen by the time this runs, which is the point:
   * storage is a display cache so the composer paints in one frame, and this
   * is what stops that cache outliving the truth. A file deleted from the file
   * browser, an id left over from another account, a hand-edited entry — all
   * resolve to nothing here and the card goes away, rather than travelling
   * with the send and silently resolving to no file server-side.
   *
   * Failure is deliberately a no-op: the listing is owner-scoped and the send
   * re-checks ownership anyway, so a network blip should leave the user's
   * attachments on screen rather than quietly stripping them.
   */
  private async reconcileRestoredAttachments(sessionId: string | undefined): Promise<void> {
    const wanted = new Set(untracked(this.restoredAttachments).map(a => a.uploadId));
    if (!sessionId || wanted.size === 0) return;
    const adoptedFor = this.mirroredDraftKey;
    try {
      const files = await this.fileUploadService.listSessionFiles(sessionId);
      // The conversation moved on while the request was in flight; whatever
      // this answers is about a composer that no longer exists.
      if (this.mirroredDraftKey !== adoptedFor) return;
      const confirmed = files.filter(file => wanted.has(file.uploadId));
      const byId = new Map(confirmed.map(file => [file.uploadId, file]));
      this.restoredAttachments.update(list =>
        list.flatMap(attachment => {
          const server = byId.get(attachment.uploadId);
          return server ? [server] : [];
        }),
      );
    } catch {
      // Leave the cached cards alone — see the note above.
    }
  }

  /** Grow the textarea to `text`, or collapse it to one row when empty. */
  private sizeTextareaTo(text: string): void {
    const textarea = this.messageInput()?.nativeElement;
    if (!textarea) return;
    if (!text) {
      this.resetTextareaHeight();
      return;
    }
    this.autoResize(textarea);
  }

  /**
   * Enter (and the touch Send button). While a response is streaming this
   * **queues** rather than stopping: Enter always means "say this".
   *
   * Stopping has its own controls — the Stop button in voice mode's slot, and
   * Escape — deliberately. Making Enter ambiguous (send when idle, abort when
   * busy) is what let a reflex keystroke kill a run the user was waiting on,
   * and stopping is the rarer, more destructive of the two.
   *
   * `queueHeld()` is the second reason to queue, and it is NOT covered by
   * `isLoading()`: a turn paused for consent or approval has already closed its
   * stream, so loading is false while the prompt sits there waiting. Gating on
   * loading alone sent the follow-up as a brand-new turn — abandoning the
   * paused turn the user was mid-answer on — while the placeholder promised it
   * would go in when they answered. See docs/specs/mid-turn-steering.md
   * ("Paused turns").
   */
  onSubmit() {
    if (this.isLoading() || this.queueHeld()) {
      this.queueChatRequest();
    } else {
      this.submitChatRequest();
    }
  }

  /**
   * Capture the composer's contents as a pending follow-up and clear it, so the
   * user can keep typing. Mirrors `submitChatRequest`'s validation exactly —
   * anything that would not have been sendable is not queueable either.
   */
  private queueChatRequest(): void {
    if (this.lockedReason()) return;
    const content = this.userInput().trim();
    const fileUploadIds = this.attachmentIds();
    const folders = this.folderSendData();

    if (!content && fileUploadIds.length === 0 && folders.length === 0) {
      return;
    }

    if (this.hasActivePendingUploads()) {
      this.toastService.warning('Upload in Progress', 'Please wait for file uploads to complete.');
      return;
    }

    const entry: QueuedMessage = {
      id: uuidv4(),
      content,
      fileUploadIds: fileUploadIds.length > 0 ? [...fileUploadIds] : undefined,
      attachments: fileUploadIds.length > 0 ? this.attachmentMetadata() : undefined,
      folders: folders.length > 0 ? folders : undefined,
      storedFolders: folders.length > 0 ? this.folderDraft() : undefined,
      mentionAgentId: this.mentionedAgent()?.agentId,
      mentionAgentIds: this.mentionAgentIdsForSend(),
      invokedSkillIds: this.invokedSkillIds(),
      pastedChars: this.takePastedChars(content),
    };
    this.queuedMessages.update(queue => [...queue, entry]);

    // Mid-turn steering: try to land this inside the running turn rather than
    // after it. Fire-and-forget — the queue entry is already visible and the
    // end-of-turn flush already covers it, so nothing here needs to be awaited
    // and no failure needs to be surfaced.
    void this.armSteering(entry);

    // Clear exactly what a real send clears — the queued copy already owns the
    // upload ids, so releasing them here is what lets the next message attach
    // its own files.
    this.userInput.set('');
    this.mentionedAgent.set(null);
    this.additionalMentions.set([]);
    this.closeMentionMenu();
    this.closeSkillMenu();
    this.resetTextareaHeight();
    this.clearAttachments();
  }

  /**
   * Ask the backend to inject this follow-up at the running turn's next tool
   * boundary. See docs/specs/mid-turn-steering.md.
   *
   * Text only, no `@`-mention and no `/` skill command. An injection is a text block
   * appended to the tool-result message, so it cannot carry file attachments; a mention
   * picks the Agent that runs a *turn*, which a mid-turn injection cannot change; and a
   * slash command's directive rides the turn's user message, which by then is already
   * sent. All three must go as a normal turn, and skipping the round trip here is
   * what makes that automatic rather than a backend rejection.
   */
  private async armSteering(entry: QueuedMessage): Promise<void> {
    const sessionId = this.sessionId();
    if (!sessionId) return;
    if (entry.fileUploadIds?.length || entry.folders?.length || entry.mentionAgentId) return;
    // A slash command has to go as a normal turn too: the directive it produces is
    // appended to the turn's *user message*, and a mid-turn injection lands as a text
    // block on the tool-result message of a turn whose skills were already resolved.
    if (entry.invokedSkillIds?.length) return;
    // A paused turn released its lease when the stream closed, so there is no
    // inbox to arm against. This entry rides the resume request instead.
    if (this.queueHeld()) return;

    const armed = await this.steering.arm(sessionId, entry.id, entry.content);
    if (!armed) return;

    // Re-read rather than closing over the entry: the user may have removed it
    // while the request was in flight, in which case it must stay removed (the
    // withdrawal below already raced us to the backend).
    this.queuedMessages.update(queue =>
      queue.map(q => (q.id === entry.id ? { ...q, armed: true } : q)),
    );
  }

  /**
   * Fold every queued follow-up back into the composer, ahead of what is being
   * typed, in the order they were written — the same shape a reload restores
   * them in (`adoptDraft`). Their attachments, folders and `@`-mention come
   * back with them; a `/` skill command lives in the text, so it already does.
   *
   * Armed entries are included: arming only put them in the running turn's
   * steering inbox, and that inbox was deleted with the turn's lease.
   */
  private returnQueueToComposer(): void {
    const entries = this.queuedMessages();
    if (entries.length === 0) return;
    this.queuedMessages.set([]);

    const text = [...entries.map(entry => entry.content), this.userInput()]
      .map(part => part.trim())
      .filter(part => !!part)
      .join('\n\n');
    this.userInput.set(text);
    const textarea = this.messageInput()?.nativeElement;
    if (textarea) textarea.value = text;
    this.sizeTextareaTo(text);

    const sessionId = this.sessionId() ?? '';
    const files = entries
      .flatMap(entry => entry.attachments ?? [])
      .map(attachment => toFileMetadata(attachment, sessionId));
    if (files.length > 0) {
      for (const file of files) this.fileUploadService.registerKnownFile(file);
      this.restoredAttachments.update(current => {
        const held = new Set(current.map(file => file.uploadId));
        return [...current, ...files.filter(file => !held.has(file.uploadId))];
      });
    }

    const folders = entries.flatMap(entry => entry.storedFolders ?? []);
    if (folders.length > 0) {
      this.adoptFolders(dedupeFolders([...this.folderDraft(), ...folders]), sessionId);
    }

    if (!this.mentionedAgent() && !this.pendingMentionAgentId()) {
      const mentioned = entries.find(entry => entry.mentionAgentId);
      if (mentioned?.mentionAgentId) {
        this.pendingMentionAgentId.set(mentioned.mentionAgentId);
        this.pendingAdditionalMentionIds.set((mentioned.mentionAgentIds ?? []).slice(1));
        void this.mentionService.load();
      }
    }

    this.toastService.info(
      'Follow-up not sent',
      'The last response failed, so what you queued is back in the message box. Press Enter to send it.',
    );
  }

  /** Drop a pending follow-up before it is sent. */
  removeQueuedMessage(index: number): void {
    const entry = this.queuedMessages()[index];
    const sessionId = this.sessionId();
    // Withdraw unconditionally when we have a session: the arm may still be in
    // flight, so "not armed yet" is not the same as "nothing to withdraw", and
    // the endpoint is idempotent by design.
    if (entry && sessionId) {
      void this.steering.withdraw(sessionId, entry.id);
    }
    this.queuedMessages.update(queue => queue.filter((_, i) => i !== index));
  }

  submitChatRequest() {
    // Enter, touch Send and a starter prompt all end here (#2863).
    if (this.lockedReason()) return;
    const content = this.userInput().trim();
    const fileUploadIds = this.attachmentIds();
    const folders = this.folderSendData();

    // Must have content, files or a folder to submit
    if (!content && fileUploadIds.length === 0 && folders.length === 0) {
      return;
    }

    // Don't submit while uploads are in progress
    if (this.hasActivePendingUploads()) {
      this.toastService.warning('Upload in Progress', 'Please wait for file uploads to complete.');
      return;
    }

    // Past the limit the backend keeps the first ones and drops the rest, so
    // the user is asked to choose instead (a folder counts as one).
    const attached = fileUploadIds.length + folders.length;
    if (attached > this.maxFilesPerMessage()) {
      this.toastService.warning(
        'Too Many Files',
        `A message can carry ${this.maxFilesPerMessage()} files and this one has ${attached}. Remove ${attached - this.maxFilesPerMessage()} to send.`,
      );
      return;
    }

    // The empty state's composer is about to be replaced by a compact one (the
    // first send navigates to the new conversation); leave it our height so the
    // replacement shrinks from here instead of popping in.
    if (!this.compact()) {
      this.handoff.leave(this.shell()?.nativeElement.getBoundingClientRect().height ?? 0);
    }

    // Emit the message - parent is responsible for managing loading state
    this.messageSubmitted.emit({
      content,
      timestamp: new Date(),
      fileUploadIds: fileUploadIds.length > 0 ? fileUploadIds : undefined,
      folders: folders.length > 0 ? folders : undefined,
      mentionAgentId: this.mentionedAgent()?.agentId,
      mentionAgentIds: this.mentionAgentIdsForSend(),
      invokedSkillIds: this.invokedSkillIds(),
      pastedChars: this.takePastedChars(content),
    });

    // Clear input and pending uploads. The mention clears with them: it belongs to the
    // turn that was just sent, not to the composer (D11). Invoked skills need no clearing
    // — they are derived from the text, so emptying the text un-invokes them.
    this.userInput.set('');
    this.mentionedAgent.set(null);
    this.additionalMentions.set([]);
    this.closeMentionMenu();
    this.closeSkillMenu();
    this.resetTextareaHeight();
    this.clearAttachments();
    this.persistDraftNow();
  }

  /**
   * Send `text` as this message, with whatever else is on the composer: its
   * attachments, folders and `@`-mention. A starter prompt is sent this way.
   *
   * The text replaces what was typed. If an upload is still running the send
   * is refused as Enter's would be, and the text stays in the box to send once
   * it finishes.
   */
  submitText(text: string): void {
    this.userInput.set(text);
    const textarea = this.messageInput()?.nativeElement;
    if (textarea) textarea.value = text;
    this.submitChatRequest();
    // Set and cleared within one tick, the signal never changes for the binding, so the box would
    // keep the sent text. A send that was refused leaves it there.
    if (textarea) textarea.value = this.userInput();
  }

  cancelChatRequest() {
    this.messageCancelled.emit();
  }

  async startDictation(): Promise<void> {
    if (this.isDictating() || this.isVoiceActive() || this.lockedReason()) return;
    const textarea = this.messageInput()?.nativeElement;
    const text = this.userInput();
    const start = textarea?.selectionStart ?? text.length;
    const end = textarea?.selectionEnd ?? text.length;
    this.dictationAnchor.set({ before: text.slice(0, start), after: text.slice(end) });
    this.ownsDictation.set(true);
    this.settleHints();
    this.closeMentionMenu();
    this.closeSkillMenu();
    // The Dictate button is about to be replaced; keep focus in the composer so
    // Enter (done) and Escape (cancel) work straight from the keyboard.
    textarea?.focus();

    try {
      await this.dictation.start({
        onEnd: (dictated, reason) => this.commitDictation(dictated, reason),
        onError: message => {
          this.releaseDictation();
          this.toastService.error('Dictation', message);
        },
      });
    } catch (err) {
      this.releaseDictation();
      if (err instanceof DictationUnavailableError) {
        this.toastService.info('Dictation', 'Dictation is not available here.');
        return;
      }
      this.toastService.error('Dictation', describeAudioError(err, 'Could not start dictation.'));
    }
  }

  /** Done: stop listening; the text lands via `commitDictation` once the tail is in. */
  finishDictation(): void {
    if (!this.isDictating()) return;
    this.dictation.finish();
  }

  /** Throw the dictation away and put the composer back exactly as it was. */
  cancelDictation(): void {
    if (!this.ownsDictation()) return;
    this.dictation.cancel();
    this.releaseDictation();
  }

  private commitDictation(dictated: string, reason: DictationEndReason): void {
    const anchor = this.dictationAnchor();
    this.ownsDictation.set(false);
    this.dictationAnchor.set(null);
    if (anchor && dictated.trim()) {
      const { value, caret } = spliceDictation(anchor, dictated);
      this.userInput.set(value);
      const textarea = this.messageInput()?.nativeElement;
      if (textarea) {
        textarea.value = value;
        this.autoResize(textarea);
        textarea.focus();
        textarea.setSelectionRange(caret, caret);
      }
    } else {
      this.restoreComposerAfterDictation();
    }
    if (reason === 'limit') {
      this.toastService.info('Dictation', 'Dictation stopped at its time limit.');
    }
  }

  private releaseDictation(): void {
    this.ownsDictation.set(false);
    this.dictationAnchor.set(null);
    this.restoreComposerAfterDictation();
  }

  /** The textarea was showing the preview; put the user's own text back in it. */
  private restoreComposerAfterDictation(): void {
    const textarea = this.messageInput()?.nativeElement;
    if (!textarea) return;
    textarea.value = this.userInput();
    this.sizeTextareaTo(this.userInput());
    textarea.focus();
  }

  async toggleVoice() {
    if (this.isVoiceActive()) {
      await this.voiceChatService.disconnect();
    } else {
      // Ending a voice conversation stays allowed; starting one is talking in the chat (#2863).
      if (this.lockedReason()) return;
      try {
        await this.voiceChatService.connect(this.sessionId() || undefined, this.voiceAgentId());
      } catch (err) {
        this.toastService.error('Voice Error', describeAudioError(err, 'Failed to start voice'));
      }
    }
  }

  /** The `+` menu's "Add files or photos": open the browser's own picker. */
  openFilePicker(): void {
    if (this.lockedReason()) return;
    this.fileInput()?.nativeElement.click();
  }

  /**
   * The `+` menu's "Add from …": the user picked files in a connected file
   * source's browser. Each is fetched by app-api and attached to the
   * conversation; this composer shows a card per file while that happens.
   */
  onSourceFilesPicked(selection: AttachSelection): void {
    if (this.lockedReason()) return;
    void this.processSourceFiles(selection.connector, selection.files);
  }

  /**
   * The browser's "Attach this folder": attach the whole folder as one item
   * (drive-folder spec §4.1). app-api creates the row at once and expands it in
   * the background; the card polls the row until it settles.
   */
  onSourceFolderPicked(selection: FolderAttachSelection): void {
    if (this.lockedReason()) return;
    void this.attachFolder(selection);
  }

  /** Remove a folder card, and the folder and its files server-side. */
  onFolderRemove(localId: string): void {
    const folder = this.attachedFolders().find(f => f.localId === localId);
    this.stopFolderPoll(localId);
    this.attachedFolders.update(list => list.filter(f => f.localId !== localId));
    const folderAttachId = folder?.folderAttachId;
    if (folder && folderAttachId) {
      void this.folderAttachments.remove(folder.sessionId, folderAttachId).catch(() => {
        this.toastService.error('Folder', "Couldn't remove the folder's files. They will be deleted with the conversation.");
      });
    }
  }

  /**
   * Reconnect the folder's connector, then pick the walk up where it stopped.
   *
   * The consent services are resolved here rather than injected: only a card
   * whose token lapsed ever needs them, and the composer is constructed far
   * more often than that.
   */
  async onFolderConnect(localId: string): Promise<void> {
    const folder = this.attachedFolders().find(f => f.localId === localId);
    const providerId = folder?.row?.connectorId;
    if (!folder || !providerId) return;
    const connectors = this.injector.get(UserConnectorsService);
    const consent = this.injector.get(OAuthConsentService);
    try {
      const result = await connectors.initiateConsent(providerId);
      if (result.connected) {
        await this.onFolderRetry(localId);
        return;
      }
      if (!result.authorizationUrl) {
        this.toastService.error('Folder', 'Unexpected response from the server.');
        return;
      }
      this.watchConsent(consent, providerId, localId);
      void consent.startUserConsent(providerId, result.authorizationUrl);
    } catch (err) {
      this.toastService.error('Folder', err instanceof Error ? err.message : "Couldn't start connecting.");
    }
  }

  /** The popup's outcome for this provider: resume the folder on success. */
  private consentWatch: EffectRef | null = null;

  private watchConsent(consent: OAuthConsentService, providerId: string, localId: string): void {
    this.consentWatch?.destroy();
    this.consentWatch = effect(
      () => {
        const completion = consent.completion();
        if (!completion || completion.providerId !== providerId) return;
        untracked(() => {
          consent.acknowledgeCompletion();
          this.consentWatch?.destroy();
          this.consentWatch = null;
          if (completion.status === 'success') {
            void this.onFolderRetry(localId);
          } else {
            this.toastService.error('Folder', completion.error ?? 'Could not connect Google Drive.');
          }
        });
      },
      { injector: this.injector },
    );
  }

  /** A folder refreshed elsewhere becomes this composer's card, polling until it settles. */
  private adoptRefreshedFolder(row: FolderAttachment): void {
    const existing = untracked(this.attachedFolders).find(f => f.folderAttachId === row.folderAttachId);
    if (existing) {
      this.updateFolder(existing.localId, { row, phase: 'attached', error: null });
      this.startFolderPoll(existing.localId);
      return;
    }
    if (untracked(this.remainingFolderSlots) <= 0) {
      this.toastService.warning(
        'Folder limit',
        'The folder is refreshing, but this message has no room for it. Remove an attachment to add it.',
      );
      return;
    }
    const localId = `folder:${row.folderAttachId}`;
    this.attachedFolders.update(list => [
      ...list,
      {
        localId,
        folderAttachId: row.folderAttachId,
        sessionId: row.sessionId,
        name: row.folderName,
        source: row.connectorName ?? row.connectorId,
        row,
        phase: 'attached',
        error: null,
      },
    ]);
    this.startFolderPoll(localId);
  }

  /** Re-run a walk that stopped short (consent, quota, a listing error). */
  async onFolderRetry(localId: string): Promise<void> {
    const folder = this.attachedFolders().find(f => f.localId === localId);
    const folderAttachId = folder?.folderAttachId;
    if (!folder || !folderAttachId) return;
    try {
      const row = await this.folderAttachments.resume(folder.sessionId, folderAttachId);
      this.updateFolder(localId, { row, phase: 'attached', error: null });
      this.startFolderPoll(localId);
    } catch (err) {
      this.toastService.error('Folder', this.folderErrorMessage(err));
    }
  }

  /**
   * The `+` menu's Skills row: write the skill's `/command` into the message.
   *
   * At the caret, padded so it never fuses with the text either side of it,
   * and followed by a space so the user can carry on typing. The literal
   * `/slug` is the binding, exactly as a pick from the `/` autocomplete is
   * (see `onSkillPicked`).
   */
  insertSkillCommand(command: SkillCommand): void {
    if (this.lockedReason()) return;
    const textarea = this.messageInput()?.nativeElement;
    const current = textarea?.value ?? this.userInput();
    const caret = textarea?.selectionStart ?? current.length;
    const before = current.slice(0, caret);
    const after = current.slice(textarea?.selectionEnd ?? caret);
    const lead = before.length > 0 && !/\s$/.test(before) ? ' ' : '';
    const replacement = `${lead}/${command.slug} `;
    const next = before + replacement + after;

    this.userInput.set(next);
    this.closeSkillMenu();
    if (!textarea) return;
    textarea.value = next;
    const caretAfter = before.length + replacement.length;
    textarea.setSelectionRange(caretAfter, caretAfter);
    textarea.focus();
    this.autoResize(textarea);
  }

  async onFileSelect(event: Event) {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) {
      return;
    }

    await this.processFiles(Array.from(input.files));

    // Reset input to allow re-selecting same file
    input.value = '';
  }

  /**
   * Handle file removal from pending uploads
   */
  onFileRemove(uploadId: string): void {
    // A restored card has no live upload behind it, so it comes off this list
    // instead. Removing from all three is safe and saves the caller knowing
    // which kind of card it clicked.
    this.restoredAttachments.update(list =>
      list.filter(attachment => attachment.uploadId !== uploadId),
    );
    // An import that is still in flight cannot be cancelled server-side;
    // forgetting its request is what tells the completion to delete the file.
    this.importRequests.delete(uploadId);
    this.removeImporting(uploadId);
    this.fileUploadService.clearPendingUpload(uploadId);
  }

  /** Release every attachment on the composer — what a send or a queue clears. */
  private clearAttachments(): void {
    this.restoredAttachments.set([]);
    this.importingAttachments.set([]);
    this.importRequests.clear();
    this.fileUploadService.clearReadyUploads(this.idPrefix());
    // The folders travel with the send (or the queued entry); only the cards
    // and their polling stop here, never the rows.
    this.stopAllFolderPolls();
    this.attachedFolders.set([]);
  }

  /**
   * Handle retry for failed uploads
   */
  async onFileRetry(pendingUpload: PendingUpload): Promise<void> {
    const sessionId = this.sessionId();
    if (!sessionId) {
      return;
    }

    // A failed import is asked for again, under the same card.
    const importRequest = this.importRequests.get(pendingUpload.uploadId);
    if (importRequest) {
      await this.importSourceFile(sessionId, importRequest.connector, importRequest.file, pendingUpload.uploadId);
      return;
    }

    // Clear the failed upload
    this.fileUploadService.clearPendingUpload(pendingUpload.uploadId);

    // Retry the upload
    try {
      await this.fileUploadService.uploadFile(sessionId, pendingUpload.file, this.idPrefix());
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Retry failed';
      this.toastService.error('Retry Failed', message);
    }
  }

  /**
   * Count what the user pastes. Only the length is kept — never the text — and
   * the composer's own handling of the paste is untouched.
   */
  onTextareaPaste(event: ClipboardEvent): void {
    if (this.lockedReason()) {
      event.preventDefault();
      return;
    }
    this.pastedChars += event.clipboardData?.getData('text/plain').length ?? 0;
  }

  /**
   * The paste count for a send of `content`, and reset it. Capped at the sent
   * text's length: a paste the user then trimmed must not outgrow the message.
   */
  private takePastedChars(content: string): number | undefined {
    const count = Math.min(this.pastedChars, content.length);
    this.pastedChars = 0;
    return count > 0 ? count : undefined;
  }

  onTextareaInput(event: Event) {
    // First keystroke or paste in an existing conversation: start its Runtime
    // microVM while the user finishes typing (session prewarm). A no-op unless
    // the conversation page armed it, and deduped per conversation.
    this.sessionPrewarm.noteTyping({
      mention: Boolean(this.mentionedAgent() || this.pendingMentionAgentId()),
    });
    this.settleHints();
    const textarea = event.target as HTMLTextAreaElement;
    // Text cleared by hand: whatever was pasted into it is gone too.
    if (!textarea.value) this.pastedChars = 0;
    this.userInput.set(textarea.value);
    this.dropStaleMention(textarea.value);
    this.autoResize(textarea);
    this.syncMentionToken(textarea);
    this.syncSkillToken(textarea);
  }

  /**
   * Keep the mention bound to the `@Name` in the text: once the user deletes or
   * edits the name, the turn goes back to plain chat.
   *
   * The binding is still a separate pick (a hand-typed `@Name` binds nothing),
   * but with no chip beside the input the highlighted name is the only thing
   * saying the turn is handed off — so removing it has to un-hand it. Otherwise
   * a user who deleted the name would send to an Agent with nothing on screen
   * saying so.
   */
  private dropStaleMention(text: string): void {
    const agent = this.mentionedAgent();
    if (agent && !text.includes(`@${agent.name}`)) {
      this.mentionedAgent.set(null);
    }
    // Several mentions: each one stays only while its `@Name` does, and the first one left
    // becomes the turn's mention.
    const more = this.additionalMentions();
    if (more.length === 0) return;
    const kept = more.filter(candidate => text.includes(`@${candidate.name}`));
    if (!this.mentionedAgent() && kept.length > 0) {
      this.mentionedAgent.set(kept[0]);
      this.additionalMentions.set(kept.slice(1));
    } else if (kept.length !== more.length) {
      this.additionalMentions.set(kept);
    }
  }

  /** Every mentioned Agent's id for the send, only when there are two or more. */
  private mentionAgentIdsForSend(): string[] | undefined {
    const agents = this.mentionedAgents();
    return agents.length > 1 ? agents.map(agent => agent.agentId) : undefined;
  }

  /** The further mentions a draft keeps: the bound ones, or those still waiting to re-bind. */
  private additionalMentionDraft(): string[] | undefined {
    const bound = this.additionalMentions().map(agent => agent.agentId);
    const ids = bound.length ? bound : [...this.pendingAdditionalMentionIds()];
    return ids.length ? ids : undefined;
  }

  /** The mirror behind the textarea has to scroll with it, or the tint slides off its token. */
  onTextareaScroll(event: Event): void {
    const mirror = this.highlightMirror()?.nativeElement;
    if (mirror) mirror.scrollTop = (event.target as HTMLTextAreaElement).scrollTop;
  }

  // ---------------------------------------------------------------- mentions (D11)

  /**
   * Recompute the `@…` token from the text before the caret.
   *
   * Matched rather than tracked: the caret can move by click, arrow key, undo or paste,
   * and a state machine that only listens to typing gets out of step with all four. The
   * token must start a word (`^` or whitespace) so an email address never opens the menu,
   * and it ends at whitespace or a second `@`.
   */
  private syncMentionToken(textarea: HTMLTextAreaElement): void {
    if (!this.agentMentionsOffered()) {
      return;
    }
    const caret = textarea.selectionStart ?? textarea.value.length;
    const before = textarea.value.slice(0, caret);
    const match = /(?:^|\s)@([^\s@]*)$/.exec(before);

    if (!match) {
      this.mentionToken.set(null);
      return;
    }

    void this.mentionService.load();
    const next: MentionToken = { query: match[1], start: caret - match[1].length - 1 };

    // Reset the highlight only when the token itself changed. This runs on `keyup` too,
    // and arrow keys are `preventDefault`ed in `onKeyDown` — so an unconditional reset
    // here would drag the selection back to the first row on the keyup of every
    // ArrowDown, making the menu impossible to walk.
    const current = this.mentionToken();
    if (!current || current.query !== next.query || current.start !== next.start) {
      this.mentionActiveIndex.set(0);
    }
    this.mentionToken.set(next);
  }

  /** Caret moves that are not edits — a click or an arrow key — also open or close the menu. */
  onTextareaCaretMove(event: Event): void {
    const textarea = event.target as HTMLTextAreaElement;
    this.syncMentionToken(textarea);
    this.syncSkillToken(textarea);
  }

  /**
   * Commit a pick: replace the typed `@query` with the Agent's name and remember it for
   * this turn.
   *
   * The literal `@Name` stays in the message text. It is what the user typed, it is what
   * the thread will show them tomorrow when they wonder why one answer looks different,
   * and the model reads it as the address it is.
   */
  onMentionPicked(agent: MentionableAgent): void {
    const token = this.mentionToken();
    const textarea = this.messageInput()?.nativeElement;
    if (!token || !textarea) {
      return;
    }

    const caret = textarea.selectionStart ?? textarea.value.length;
    const replacement = `@${agent.name} `;
    const next =
      textarea.value.slice(0, token.start) + replacement + textarea.value.slice(caret);

    this.userInput.set(next);
    if (this.mentionedAgent() === null) {
      this.mentionedAgent.set(agent);
    } else if (
      this.multipleMentionsOffered() &&
      !this.mentionedAgents().some(candidate => candidate.agentId === agent.agentId)
    ) {
      // A further Agent for the same handoff (workflow runs).
      this.additionalMentions.update(more => [...more, agent]);
    }
    this.mentionToken.set(null);

    // Write through to the element and restore the caret: the textarea is not bound to
    // the signal (it uses `[value]` + an input handler), so the DOM is authoritative for
    // the caret and would otherwise sit at the end of the replaced text.
    textarea.value = next;
    const caretAfter = token.start + replacement.length;
    textarea.setSelectionRange(caretAfter, caretAfter);
    textarea.focus();
    this.autoResize(textarea);
  }

  private closeMentionMenu(): void {
    this.mentionToken.set(null);
  }

  private moveMentionSelection(delta: number): void {
    const count = this.mentionResults().length;
    if (count === 0) {
      return;
    }
    const next = (this.mentionActiveIndex() + delta + count) % count;
    this.mentionActiveIndex.set(next);
  }

  private commitActiveMention(): void {
    const agent = this.mentionResults()[this.mentionActiveIndex()];
    if (agent) {
      this.onMentionPicked(agent);
    }
  }

  // ---------------------------------------------------------------- `/` skill commands

  /**
   * Recompute the `/…` token from the text before the caret.
   *
   * Matched rather than tracked, for the same reason as the `@` token: the caret can move
   * by click, arrow key, undo or paste, and a state machine that only listens to typing
   * gets out of step with all four.
   *
   * The token rule is what keeps `/` usable as ordinary punctuation. It must start a word,
   * so `and/or`, `24/7`, `https://x` and `src/app/foo` never open the menu; it ends at
   * whitespace or a second `/`, so a path that *does* start a word (`/usr/bin`) closes the
   * menu the moment the second slash arrives; and the body is restricted to slug
   * characters, so `/what?` is prose.
   */
  private syncSkillToken(textarea: HTMLTextAreaElement): void {
    if (!this.showSkillCommands()) {
      return;
    }
    const caret = textarea.selectionStart ?? textarea.value.length;
    const before = textarea.value.slice(0, caret);
    const match = /(?:^|\s)\/([a-zA-Z0-9-]*)$/.exec(before);

    if (!match) {
      this.skillToken.set(null);
      return;
    }

    void this.skillCommandService.load();
    const next: MentionToken = { query: match[1], start: caret - match[1].length - 1 };

    // Reset the highlight only when the token itself changed — same reason as the `@`
    // menu: this runs on `keyup`, and an unconditional reset would drag the selection
    // back to the first row on the keyup of every ArrowDown.
    const current = this.skillToken();
    if (!current || current.query !== next.query || current.start !== next.start) {
      this.skillActiveIndex.set(0);
    }
    this.skillToken.set(next);
  }

  /**
   * Commit a pick: replace the typed `/query` with the skill's full command.
   *
   * The literal `/slug` stays in the message. It is what the user typed, it is what the
   * thread will show them tomorrow when they wonder why one answer followed a recipe, and
   * — because the invoked set is derived from the text — it is also the binding itself.
   */
  onSkillPicked(command: SkillCommand): void {
    const token = this.skillToken();
    const textarea = this.messageInput()?.nativeElement;
    if (!token || !textarea) {
      return;
    }

    const caret = textarea.selectionStart ?? textarea.value.length;
    const replacement = `/${command.slug} `;
    const next =
      textarea.value.slice(0, token.start) + replacement + textarea.value.slice(caret);

    this.userInput.set(next);
    this.skillToken.set(null);

    // Write through to the element and restore the caret: the textarea is not bound to
    // the signal (it uses `[value]` + an input handler), so the DOM is authoritative for
    // the caret and would otherwise sit at the end of the replaced text.
    textarea.value = next;
    const caretAfter = token.start + replacement.length;
    textarea.setSelectionRange(caretAfter, caretAfter);
    textarea.focus();
    this.autoResize(textarea);
  }

  private closeSkillMenu(): void {
    this.skillToken.set(null);
  }

  private moveSkillSelection(delta: number): void {
    const count = this.skillResults().length;
    if (count === 0) {
      return;
    }
    this.skillActiveIndex.set((this.skillActiveIndex() + delta + count) % count);
  }

  private commitActiveSkill(): void {
    const command = this.skillResults()[this.skillActiveIndex()];
    if (command) {
      this.onSkillPicked(command);
    }
  }

  /** The menu's last row: Customize → Skills, which is where turning one on belongs. */
  onSkillBrowseAll(): void {
    this.closeSkillMenu();
    const project = this.project();
    if (project && this.skillCommandService.agentLocked()) {
      void this.router.navigate(['/projects', project.projectId, 'skills']);
      return;
    }
    void this.router.navigate(['/customize/skills']);
  }

  /**
   * Grow the textarea with its content up to MAX_TEXTAREA_HEIGHT_PX, past which
   * it scrolls internally (the template sets overflow-y-auto). Without the clamp
   * the inline height keeps growing past max-height and the scrollbar never
   * becomes usable.
   */
  private autoResize(textarea: HTMLTextAreaElement): void {
    textarea.style.height = 'auto';
    if (this.needsUnfold(textarea)) {
      // Sized again once the wider, stacked layout has rendered.
      this.setUnfolded(true);
      return;
    }
    const height = Math.min(textarea.scrollHeight, MAX_TEXTAREA_HEIGHT_PX);
    textarea.style.height = `${height}px`;
  }

  /** A compact draft that no longer fits on its one line. */
  private needsUnfold(textarea: HTMLTextAreaElement): boolean {
    return (
      this.compact() &&
      !this.unfolded() &&
      textarea.value.length > 0 &&
      (textarea.value.includes('\n') || textarea.scrollHeight > COMPACT_SINGLE_LINE_MAX_PX)
    );
  }

  /**
   * Switch between the one-row and stacked compact layouts, animating the
   * shell's height across the change. The textarea is re-sized after the new
   * layout renders, because its width — and so its wrapping — just changed.
   */
  private setUnfolded(next: boolean): void {
    if (untracked(this.unfolded) === next) return;
    const shell = this.shell()?.nativeElement;
    const from = shell?.getBoundingClientRect().height ?? 0;
    this.unfolded.set(next);
    afterNextRender(
      {
        write: () => {
          const textarea = this.messageInput()?.nativeElement;
          if (textarea) this.sizeTextareaTo(textarea.value);
          if (shell) this.animateShellFrom(shell, from);
        },
      },
      { injector: this.injector },
    );
  }

  /**
   * Ease the shell from `from` to wherever layout has just put it.
   *
   * A Web Animation on `height` rather than a CSS transition: the natural
   * height is `auto`, which does not transition, and the change is a layout
   * swap rather than a property the stylesheet could interpolate. Overflow is
   * clipped only for the length of the animation, so the `@` / `/` menus the
   * shell anchors are never cut off at rest.
   */
  private animateShellFrom(shell: HTMLElement, from: number): void {
    if (this.prefersReducedMotion || typeof shell.animate !== 'function' || from <= 0) return;
    const to = shell.getBoundingClientRect().height;
    if (Math.abs(to - from) < 1) return;
    shell.animate(
      [
        { height: `${from}px`, overflow: 'hidden' },
        { height: `${to}px`, overflow: 'hidden' },
      ],
      { duration: SHELL_RESIZE_MS, easing: 'cubic-bezier(0.2, 0, 0, 1)' },
    );
  }

  /** Collapse the textarea back to a single row (after submit or clear). */
  private resetTextareaHeight(): void {
    const textarea = this.messageInput()?.nativeElement;
    if (!textarea) {
      return;
    }
    textarea.style.height = `${this.compact() ? COMPACT_MIN_TEXTAREA_HEIGHT_PX : MIN_TEXTAREA_HEIGHT_PX}px`;
    textarea.scrollTop = 0;
  }

  onKeyDown(event: KeyboardEvent) {
    // While dictating the textarea is read-only and the keyboard drives the
    // dictation: Enter inserts what was heard, Escape throws it away.
    if (this.isDictating()) {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        this.finishDictation();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        this.cancelDictation();
      }
      return;
    }

    // Any key at all — including the arrows and Escape a menu consumes below —
    // means the user is working, not reading hints.
    this.settleHints();

    // The `@` menu owns the keyboard while it is open (D11). Enter must pick an Agent
    // rather than send the half-typed message — a send that fires out from under an open
    // menu is the single most annoying way to get an autocomplete wrong.
    if (this.isMentionMenuOpen()) {
      switch (event.key) {
        case 'ArrowDown':
          event.preventDefault();
          this.moveMentionSelection(1);
          return;
        case 'ArrowUp':
          event.preventDefault();
          this.moveMentionSelection(-1);
          return;
        case 'Enter':
        case 'Tab':
          if (this.mentionResults().length > 0) {
            event.preventDefault();
            this.commitActiveMention();
            return;
          }
          break;
        case 'Escape':
          event.preventDefault();
          this.closeMentionMenu();
          return;
      }
    }

    // The `/` menu owns the keyboard on exactly the same terms, and only when the `@`
    // menu is not already claiming it (`isSkillMenuVisible`).
    if (this.isSkillMenuVisible()) {
      switch (event.key) {
        case 'ArrowDown':
          event.preventDefault();
          this.moveSkillSelection(1);
          return;
        case 'ArrowUp':
          event.preventDefault();
          this.moveSkillSelection(-1);
          return;
        case 'Enter':
        case 'Tab':
          if (this.skillResults().length > 0) {
            event.preventDefault();
            this.commitActiveSkill();
            return;
          }
          break;
        case 'Escape':
          event.preventDefault();
          this.closeSkillMenu();
          return;
      }
    }

    // Escape stops a streaming response — only down here, after every menu has
    // had its chance at the key, so closing a menu never also kills the run.
    // Not Shift+Esc: that is the "focus the composer" shortcut, and pressing it
    // while already here must not cancel the reply.
    if (event.key === 'Escape' && !event.shiftKey && this.showStop()) {
      event.preventDefault();
      this.cancelChatRequest();
      return;
    }

    // Submit on Enter (without Shift). On touch, return is the newline key a
    // phone keyboard offers, and sending is the Send button's job.
    if (event.key === 'Enter' && !event.shiftKey && !this.isCoarsePointer()) {
      event.preventDefault();
      this.onSubmit();
    }
  }

  onFocus() {
    this.isFocused.set(true);
    // Warm the `@` candidates before the first keystroke needs them — both sources are
    // session-cached, so this costs one request per session and makes the menu instant.
    if (this.agentMentionsOffered()) {
      void this.mentionService.load();
    }
    if (this.showSkillCommands()) {
      void this.skillCommandService.load();
    }
  }

  onBlur() {
    this.isFocused.set(false);
    // The menu's own rows commit on `mousedown` and preventDefault, so reaching here
    // means the user went somewhere else entirely — close it. The *selected* Agent
    // survives: it belongs to the pending turn, not to the menu. So do the skill
    // commands, which live in the message text rather than in the menu.
    this.closeMentionMenu();
    this.closeSkillMenu();
  }

  /** The menu's last row: the store, which is where a search over everything belongs (D11). */
  onMentionBrowseAll(): void {
    this.closeMentionMenu();
    void this.router.navigate(['/agents/discover']);
  }

  // =========================================================================
  // Drag and Drop Handlers
  // =========================================================================

  onDragEnter(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
    this.dragCounter++;

    // Check if dragging files. A locked composer offers no drop (#2863).
    if (event.dataTransfer?.types.includes('Files') && !this.lockedReason()) {
      this.isDraggingOver.set(true);
    }
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();

    // Set the drop effect
    if (event.dataTransfer) {
      event.dataTransfer.dropEffect = this.lockedReason() ? 'none' : 'copy';
    }
  }

  onDragLeave(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
    this.dragCounter--;

    // Only hide overlay when truly leaving the dropzone
    if (this.dragCounter === 0) {
      this.isDraggingOver.set(false);
    }
  }

  async onDrop(event: DragEvent): Promise<void> {
    event.preventDefault();
    event.stopPropagation();

    // Reset drag state
    this.dragCounter = 0;
    this.isDraggingOver.set(false);

    const files = event.dataTransfer?.files;
    if (!files || files.length === 0) {
      return;
    }

    // Process dropped files using the same logic as file select
    await this.processFiles(Array.from(files));
  }

  /**
   * Process files for upload (shared by file input and drag-drop)
   */
  private async processFiles(newFiles: File[]): Promise<void> {
    // A drop, a pick or a paste while a locked workflow's sheet is open goes nowhere (#2863).
    // `onDrop` has already prevented the browser's default, so the file isn't opened either.
    if (this.lockedReason()) return;
    // Emit fileAttached for each file FIRST to trigger session creation if needed
    for (const file of newFiles) {
      this.fileAttached.emit(file);
    }

    // Wait a tick for Angular to process the signal update from parent
    await new Promise(resolve => setTimeout(resolve, 0));

    // Now get the session ID (should be available after parent creates staged session)
    const sessionId = this.sessionId();
    if (!sessionId) {
      this.toastService.error('Upload Error', 'Failed to create session for file upload.');
      return;
    }

    // Check file count limit. Counts what `remainingFileSlots` counts
    // (restored, importing and folder attachments too), so a drop and the
    // composer's other add paths refuse the same sixth attachment.
    const remaining = this.remainingFileSlots();
    if (newFiles.length > remaining) {
      this.toastService.warning(
        'File Limit',
        `Maximum ${this.maxFilesPerMessage()} files per message. You can add ${remaining} more.`
      );
      return;
    }

    // Held from here until each file starts uploading or is turned away, with
    // no await before it, so a batch picked meanwhile sees these slots taken.
    this.queuedFileCount.update(count => count + newFiles.length);

    // Nudge the user once per batch if they're attaching tabular files
    // without the Spreadsheet Analysis tool enabled — the backend routes
    // these to the tool instead of inline Bedrock document blocks (#206),
    // so the user needs the tool enabled to get answers about the data.
    let tabularNudgeShown = false;

    // Likewise once per batch, per kind, when the turn's model reads text only:
    // the backend drops its images and hands it a document's extracted text
    // (`_adapt_attachments_for_model`), so say so before the user sends rather
    // than after the reply. The picker's model is the turn's model, including
    // an Agent-pinned one (the session page locks the picker to it). What it
    // cannot know is an `@`-mentioned agent's model, which the backend picks
    // for that turn alone — the model's own note about dropped files covers it.
    // A plain composer has no picker: its turns run on the Agent's own model and tools.
    const textOnly = !this.plain() && isTextOnlyModel(this.modelService.selectedModel());
    let imageNoticeShown = false;
    let documentNoticeShown = false;

    // Validate and upload each file. Each leaves the queue as it starts or is
    // turned away; the upload's own presign and card count it from there.
    for (const file of newFiles) {
      this.queuedFileCount.update(count => count - 1);
      // Check file size (pptx and, behind the flag, large documents have
      // their own caps — see maxFileSizeFor)
      const sizeLimit = maxFileSizeFor(file, this.attachmentLimits.limits());
      if (file.size > sizeLimit) {
        this.toastService.error(
          'File Too Large',
          `${file.name} is ${formatBytes(file.size)}. The maximum for this file type is ${formatBytes(sizeLimit)}.`
        );
        continue;
      }

      // Check file type
      const ext = file.name.substring(file.name.lastIndexOf('.')).toLowerCase();
      if (!ALLOWED_EXTENSIONS.includes(ext)) {
        this.toastService.error(
          'Invalid File Type',
          `${file.name} is not a supported file type. Allowed: ${ALLOWED_EXTENSIONS.join(', ')}`
        );
        continue;
      }

      if (!tabularNudgeShown && !this.plain() && this.isTabularFile(file)) {
        const enabled = this.toolService
          .enabledToolIds()
          .includes('analyze_spreadsheet');
        if (!enabled) {
          this.toastService.info(
            'Enable Spreadsheet Analysis',
            'To analyze spreadsheets, enable "Spreadsheet Analysis" under Customize → Tools in the sidebar.'
          );
          tabularNudgeShown = true;
        }
      }

      if (textOnly && !imageNoticeShown && IMAGE_EXTENSIONS.includes(ext)) {
        this.toastService.info(
          'Images will be skipped',
          "This model can't see images, so they won't be sent to it. Switch models to ask about an image."
        );
        imageNoticeShown = true;
      } else if (textOnly && !documentNoticeShown && TEXT_EXTRACTED_EXTENSIONS.includes(ext)) {
        this.toastService.info(
          'This model reads text only',
          "The document's text will be extracted and sent instead. Layout and images are lost."
        );
        documentNoticeShown = true;
      }

      // Upload file
      try {
        await this.fileUploadService.uploadFile(sessionId, file, this.idPrefix());
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Upload failed';
        this.toastService.error('Upload Failed', `${file.name}: ${message}`);
      }
    }
  }

  /**
   * Attach files chosen in a connected file source's browser.
   *
   * Mirrors `processFiles`: stage a session first (the placeholder `File`
   * carries only the name — the page uses the event to mint a session, never
   * the bytes), then check the per-message count, then start every import at
   * once so the cards fill in as app-api answers. Type and size were judged
   * in the browser from the listing, and are judged again by the backend
   * once the bytes are in hand.
   */
  /** Attach a whole folder: a card at once, the row when app-api answers, then polling. */
  private async attachFolder(selection: FolderAttachSelection): Promise<void> {
    if (this.remainingFolderSlots() <= 0) {
      this.toastService.warning(
        'Folder limit',
        `A message can carry ${this.maxFoldersPerMessage()} folders, and each counts as one of its ${this.maxFilesPerMessage()} attachments.`,
      );
      return;
    }
    // A first attachment on a new conversation: the parent mints its id from
    // this event, exactly as for an upload or an import.
    this.fileAttached.emit(new File([], selection.folder.folderName));
    await new Promise(resolve => setTimeout(resolve, 0));
    const sessionId = this.sessionId();
    if (!sessionId) {
      this.toastService.error('Folder', 'Failed to create a conversation for the folder.');
      return;
    }

    const localId = `folder:${uuidv4()}`;
    this.attachedFolders.update(list => [
      ...list,
      {
        localId,
        folderAttachId: null,
        sessionId,
        name: selection.folder.folderName,
        source: selection.connector.displayName,
        row: null,
        phase: 'attaching',
        error: null,
      },
    ]);
    try {
      const row = await this.folderAttachments.attach(sessionId, {
        connectorId: selection.connector.providerId,
        folderId: selection.folder.folderId,
        folderName: selection.folder.folderName,
        folderPath: selection.folder.folderPath || null,
      });
      // Removed while the attach was in flight: take it back server-side too.
      if (!untracked(this.attachedFolders).some(folder => folder.localId === localId)) {
        void this.folderAttachments.remove(sessionId, row.folderAttachId).catch(() => undefined);
        return;
      }
      this.updateFolder(localId, {
        row,
        folderAttachId: row.folderAttachId,
        source: row.connectorName ?? selection.connector.displayName,
        phase: 'attached',
      });
      this.startFolderPoll(localId);
    } catch (err) {
      this.updateFolder(localId, { phase: 'error', error: this.folderErrorMessage(err) });
    }
  }

  /** Bring back a draft's folders: cards at once, then each row re-read (a gone one is dropped). */
  private adoptFolders(stored: StoredFolder[], sessionId: string | undefined): void {
    this.stopAllFolderPolls();
    if (!sessionId || stored.length === 0) {
      this.attachedFolders.set([]);
      return;
    }
    const folders: ComposerFolder[] = stored.map(entry => ({
      localId: `folder:${entry.folderAttachId}`,
      folderAttachId: entry.folderAttachId,
      sessionId,
      name: entry.name,
      source: entry.source,
      row: null,
      phase: 'attached',
      error: null,
    }));
    this.attachedFolders.set(folders);
    for (const folder of folders) {
      this.folderPolls.set(folder.localId, { timer: null, startedAt: Date.now(), attempt: 0, resumed: false });
      void this.pollFolderOnce(folder.localId);
    }
  }

  private startFolderPoll(localId: string): void {
    this.stopFolderPoll(localId);
    this.folderPolls.set(localId, { timer: null, startedAt: Date.now(), attempt: 0, resumed: false });
    this.scheduleFolderPoll(localId);
  }

  /** Poll again unless the folder has settled or polling has run its course. */
  private scheduleFolderPoll(localId: string): void {
    const state = this.folderPolls.get(localId);
    const folder = untracked(this.attachedFolders).find(f => f.localId === localId);
    if (!state || !folder?.row) return;
    if (isSettledStatus(folder.row.status) || Date.now() - state.startedAt > FOLDER_POLL_MAX_MS) {
      this.folderPolls.delete(localId);
      return;
    }
    const delay = FOLDER_POLL_DELAYS_MS[Math.min(state.attempt, FOLDER_POLL_DELAYS_MS.length - 1)];
    state.attempt += 1;
    state.timer = setTimeout(() => void this.pollFolderOnce(localId), delay);
  }

  /**
   * One read of a folder's row. A row the server reports stale (its task was
   * lost to an app-api restart) is resumed once; a row that is gone (the user
   * removed it elsewhere) drops its card. A transient failure just polls again.
   */
  private async pollFolderOnce(localId: string): Promise<void> {
    const state = this.folderPolls.get(localId);
    const folder = untracked(this.attachedFolders).find(f => f.localId === localId);
    if (!state || !folder?.folderAttachId) return;
    state.timer = null;
    try {
      let row = await this.folderAttachments.get(folder.sessionId, folder.folderAttachId);
      if (this.folderPolls.get(localId) !== state) return;
      if (row.stale && !state.resumed) {
        state.resumed = true;
        row = await this.folderAttachments.resume(folder.sessionId, folder.folderAttachId);
        if (this.folderPolls.get(localId) !== state) return;
      }
      this.updateFolder(localId, { row, source: row.connectorName ?? folder.source });
    } catch (err) {
      if (this.folderPolls.get(localId) !== state) return;
      if (err instanceof FolderAttachmentError && err.status === 404) {
        this.folderPolls.delete(localId);
        this.attachedFolders.update(list => list.filter(f => f.localId !== localId));
        return;
      }
    }
    this.scheduleFolderPoll(localId);
  }

  private stopFolderPoll(localId: string): void {
    const state = this.folderPolls.get(localId);
    if (state?.timer) clearTimeout(state.timer);
    this.folderPolls.delete(localId);
  }

  private stopAllFolderPolls(): void {
    for (const localId of [...this.folderPolls.keys()]) this.stopFolderPoll(localId);
  }

  private updateFolder(localId: string, patch: Partial<ComposerFolder>): void {
    this.attachedFolders.update(list =>
      list.map(folder => (folder.localId === localId ? { ...folder, ...patch } : folder)),
    );
  }

  /** The chips this message's folders become on the sent bubble, and the ids the request carries. */
  private folderSendData(): FolderAttachmentData[] {
    return this.sendableFolders().map(folder =>
      folder.row
        ? folderDataFromRow(folder.row)
        : {
            folderAttachId: folder.folderAttachId ?? undefined,
            name: folder.name,
            source: folder.source,
            status: 'expanding',
            fileCount: 0,
            files: [],
            moreCount: 0,
          },
    );
  }

  /** The composer's folders, as the draft stores them. */
  private folderDraft(): StoredFolder[] {
    return this.attachedFolders().flatMap(folder =>
      folder.folderAttachId && folder.phase === 'attached'
        ? [{ folderAttachId: folder.folderAttachId, name: folder.name, source: folder.source }]
        : [],
    );
  }

  private folderErrorMessage(err: unknown): string {
    return err instanceof FolderAttachmentError ? err.message : "Couldn't attach this folder.";
  }

  private async processSourceFiles(connector: FileSourceConnector, files: ImportFileRef[]): Promise<void> {
    for (const file of files) {
      this.fileAttached.emit(new File([], file.name));
    }
    await new Promise(resolve => setTimeout(resolve, 0));

    const sessionId = this.sessionId();
    if (!sessionId) {
      this.toastService.error('Upload Error', 'Failed to create session for file upload.');
      return;
    }

    const remaining = this.remainingFileSlots();
    if (files.length > remaining) {
      this.toastService.warning(
        'File Limit',
        `Maximum ${this.maxFilesPerMessage()} files per message. You can add ${remaining} more.`,
      );
      return;
    }

    await Promise.all(files.map(file => this.importSourceFile(sessionId, connector, file)));
  }

  /**
   * One file-source import: a card the moment it starts, metadata when it
   * lands, an error with Retry when it does not.
   */
  private async importSourceFile(
    sessionId: string,
    connector: FileSourceConnector,
    file: ImportFileRef,
    uploadId = `source:${uuidv4()}`,
  ): Promise<void> {
    const pending: PendingUpload = {
      file: new File([], file.name, { type: resolveMimeTypeFor(file.name, '') }),
      uploadId,
      status: 'uploading',
      progress: 0,
      statusLabel: `Adding from ${connector.displayName}…`,
    };
    this.importRequests.set(uploadId, { connector, file });
    this.upsertImporting(pending);

    let attached: FileMetadata;
    try {
      attached = await this.fileSourceService.attachToConversation(sessionId, connector.providerId, file.fileId);
    } catch (err) {
      // Still wanted? A card removed mid-flight has nothing to report to.
      if (!this.importRequests.has(uploadId)) return;
      const message = err instanceof Error ? err.message : 'Could not add the file';
      this.upsertImporting({ ...pending, status: 'error', error: message, permanent: isPermanentUploadRefusal(err) });
      return;
    }

    if (!this.importRequests.has(uploadId)) {
      // Removed while app-api was fetching it: the file landed in the
      // conversation's storage anyway, so take it back out.
      void this.fileUploadService.deleteFile(attached.uploadId).catch(() => undefined);
      return;
    }
    this.importRequests.delete(uploadId);
    this.removeImporting(uploadId);
    // The thread's user message draws its cards through the upload service.
    this.fileUploadService.registerKnownFile(attached);
    this.restoredAttachments.update(list => [...list, attached]);
    this.noteTextOnlyModelFor(attached.filename);
  }

  private upsertImporting(upload: PendingUpload): void {
    this.importingAttachments.update(list => {
      const index = list.findIndex(item => item.uploadId === upload.uploadId);
      if (index < 0) return [...list, upload];
      const next = [...list];
      next[index] = upload;
      return next;
    });
  }

  private removeImporting(uploadId: string): void {
    this.importingAttachments.update(list => list.filter(item => item.uploadId !== uploadId));
  }

  /**
   * The notices `processFiles` gives a device upload when the turn's model
   * reads text only, for a file whose real name is known only once app-api
   * has fetched it (a Google Doc arrives as a .docx).
   */
  private noteTextOnlyModelFor(filename: string): void {
    if (!isTextOnlyModel(this.modelService.selectedModel())) return;
    const ext = filename.substring(filename.lastIndexOf('.')).toLowerCase();
    if (IMAGE_EXTENSIONS.includes(ext)) {
      this.toastService.info(
        'Images will be skipped',
        "This model can't see images, so they won't be sent to it. Switch models to ask about an image."
      );
    } else if (TEXT_EXTRACTED_EXTENSIONS.includes(ext)) {
      this.toastService.info(
        'This model reads text only',
        "The document's text will be extracted and sent instead. Layout and images are lost."
      );
    }
  }

  private isTabularFile(file: File): boolean {
    const tabularExts = ['.csv', '.xls', '.xlsx'];
    const tabularMimes = [
      'text/csv',
      'application/vnd.ms-excel',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    ];
    const lower = file.name.toLowerCase();
    if (tabularExts.some(ext => lower.endsWith(ext))) return true;
    return tabularMimes.includes((file.type || '').toLowerCase());
  }
}