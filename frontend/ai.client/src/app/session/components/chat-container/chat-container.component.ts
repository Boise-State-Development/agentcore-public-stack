import {
  Component,
  ChangeDetectionStrategy,
  ElementRef,
  effect,
  inject,
  input,
  output,
  computed,
  signal,
  viewChild,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { FolderAttachmentData, Message } from '../../services/models/message.model';
import { MessageListComponent } from '../message-list/message-list.component';
import { ThreadHeaderComponent } from '../../../threads/components/thread-header.component';
import { TasksButtonComponent } from '../../../threads/components/tasks-button.component';
import { TasksPanelComponent } from '../../../threads/components/tasks-panel.component';
import { TaskRunSheetComponent } from '../../../threads/components/task-run-sheet.component';
import { ThreadNewerDayComponent } from '../../../threads/components/thread-newer-day.component';
import { ThreadView } from '../../../threads/thread.models';
import { ChatInputComponent, ComposerProject } from '../chat-input/chat-input.component';
import { AnimatedTextComponent } from '../../../components/animated-text';
import { ParagraphSkeletonComponent } from '../../../components/paragraph-skeleton';
import { Topnav } from '../../../components/topnav/topnav';
import { SidenavService } from '../../../services/sidenav/sidenav.service';
import { DockedPaneService } from '../../services/docked-pane/docked-pane.service';
import { BrandingService } from '../../../../branding/branding.service';
import { Assistant } from '../../../assistants/models/assistant.model';
import { Agent, AgentRunnability } from '../../../agents/models/agent.model';
import {
  AgentLaunchCardComponent,
  AgentLaunchCardView,
  agentLaunchCardView,
} from '../../../agents/components/agent-launch-card.component';
import {
  AgentGovernance,
  AgentIndicatorComponent,
} from '../agent-indicator/agent-indicator.component';
import { ModelService } from '../../services/model/model.service';
import { ContextMeterComponent } from '../context-meter/context-meter.component';
import { VoiceOverlayComponent } from '../voice-overlay';
import { VoiceChatService } from '../../services/voice';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { ProjectsService } from '../../../projects/services/projects.service';
import { MessageMapService } from '../../services/session/message-map.service';
import { ExpiredSessionNoticeComponent } from '../expired-session-notice/expired-session-notice.component';
import { HandoffReviewSheetComponent } from '../handoff/handoff-review-sheet.component';
import { DeliveryCardsComponent } from '../handoff/delivery-cards.component';
import { SendBackSheetComponent } from '../handoff/send-back-sheet.component';
import { WorkflowRunSheetComponent } from '../handoff/workflow-run-sheet.component';
import { WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import { showsInThread } from '../../services/handoff/workflow-run-progress';
import { measureThreadReserve } from './thread-footer-reserve';

/**
 * Configuration options for ChatContainerComponent.
 * Controls which features are enabled based on usage context.
 */
export interface ChatContainerConfig {
  /** Show the top navigation bar (full-page mode only) */
  showTopnav: boolean;
  /** Show the greeting/empty state */
  showEmptyState: boolean;
  /** Allow closing the assistant card */
  allowCloseAssistant: boolean;
  /** Show file attachment controls in chat input */
  showFileControls: boolean;
  /** Show voice mode toggle in chat input */
  showVoiceControl: boolean;
  /** Show settings/tools button in chat input */
  /** Custom greeting message (overrides default) */
  customGreeting?: string;
  /** Enable embedded mode (flex layout, no fixed positioning) */
  embeddedMode: boolean;
  /** Enable full-page mode (fixed positioning with sidenav awareness) */
  fullPageMode: boolean;
}

/**
 * Reusable chat container component that can be used in both:
 * - Full-page mode (session page with fixed positioning and sidenav awareness)
 * - Embedded mode (assistant preview with flex layout)
 */
@Component({
  selector: 'app-chat-container',
  standalone: true,
  imports: [
    NgTemplateOutlet,
    MessageListComponent,
    ThreadHeaderComponent,
    TasksButtonComponent,
    TasksPanelComponent,
    TaskRunSheetComponent,
    ThreadNewerDayComponent,
    ChatInputComponent,
    AnimatedTextComponent,
    ParagraphSkeletonComponent,
    Topnav,
    AgentLaunchCardComponent,
    AgentIndicatorComponent,
    ContextMeterComponent,
    VoiceOverlayComponent,
    ExpiredSessionNoticeComponent,
    HandoffReviewSheetComponent,
    DeliveryCardsComponent,
    SendBackSheetComponent,
    WorkflowRunSheetComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './chat-container.component.html',
  styleUrl: './chat-container.component.css',
})
export class ChatContainerComponent {
  // Inject sidenav service for full-page mode positioning
  protected sidenavService = inject(SidenavService);
  private dockedPane = inject(DockedPaneService);
  private voiceChatService = inject(VoiceChatService);
  protected readonly isVoiceActive = this.voiceChatService.isVoiceActive;
  protected branding = inject(BrandingService);

  /** Whether the branding logo image failed to load (Requirement 2.8). */
  protected logoLoadFailed = signal(false);

  // Child component reference for scroll functionality
  private messageListComponent = viewChild(MessageListComponent);

  /** The composer on screen. Every layout renders at most one. */
  private chatInput = viewChild(ChatInputComponent);

  /** The thread's fixed footer in full-page mode: the composer and whatever waits above it. */
  private readonly threadFooter = viewChild<ElementRef<HTMLElement>>('threadFooter');

  /**
   * Room the thread leaves under its last row, in px, while the footer needs more than the CSS
   * default (result cards on the composer, or a tall draft); `null` leaves the default. Without
   * it the footer covered the thread's tail, which is where a run's Merge now is.
   */
  protected readonly threadBottomReserve = signal<number | null>(null);

  private readonly _reserveRoomForFooter = effect((onCleanup) => {
    const footer = this.threadFooter()?.nativeElement;
    if (!footer || typeof ResizeObserver === 'undefined') {
      this.threadBottomReserve.set(null);
      return;
    }
    const measure = () => this.threadBottomReserve.set(measureThreadReserve(footer));
    // The footer's height changes whenever a card arrives or leaves and as the draft grows.
    const observer = new ResizeObserver(measure);
    observer.observe(footer);
    measure();
    onCleanup(() => observer.disconnect());
  });

  private readonly chatState = inject(ChatStateService);
  private readonly modelService = inject(ModelService);
  private readonly projectsService = inject(ProjectsService);
  private readonly messageMap = inject(MessageMapService);
  private readonly workflowRunState = inject(WorkflowRunStateService);

  /**
   * What the bound Agent fixes for this conversation, for the indicator.
   *
   * Derived from the Agent record itself rather than from the picker locks,
   * which live on root singletons and outlive the view that set them. It also
   * makes the preview surfaces correct for free: the Designer preview and the
   * marketplace test-drive render this component without passing `[agent]`, so
   * they get null and the indicator says nothing — which is right, because a
   * draft being previewed is not a conversation anyone's saved settings apply to.
   */
  protected readonly agentGovernance = computed<AgentGovernance | null>(() => {
    const agent = this.agent();
    if (!agent) return null;

    const bindings = agent.bindings ?? [];
    const toolCount = bindings.filter(b => b.kind === 'tool').length;
    const skillCount = bindings.filter(b => b.kind === 'skill').length;

    const modelId = agent.modelConfig?.modelId ?? null;
    // Fall back to the raw id: the catalog may not have loaded yet, and naming
    // the model badly beats dropping the row that says one is pinned at all.
    const modelName = modelId
      ? (this.modelService.availableModels().find(m => m.modelId === modelId)?.modelName ?? modelId)
      : null;

    if (!modelName && toolCount === 0 && skillCount === 0) return null;
    return {
      modelName,
      toolCount: toolCount || null,
      skillCount: skillCount || null,
    };
  });

  // Non-composer submit paths (e.g. an MCP App widget's ui/message) bump
  // ChatStateService.scrollToLastUserTick to get the same "scroll the new
  // user message to the top" affordance the composer triggers in
  // onMessageSubmitted. Skip the initial 0 so we don't scroll on mount.
  private readonly _scrollOnExternalSubmit = effect(() => {
    const tick = this.chatState.scrollToLastUserTick();
    if (tick === 0) return;
    setTimeout(
      () => this.messageListComponent()?.scrollToLastUserMessage(),
      100,
    );
  });

  // Required inputs
  messages = input.required<Message[]>();
  sessionId = input<string | null>(null);
  /**
   * Let the composer attach Drive folders (drive-folder spec §4.7). Off unless
   * the parent sends folders with the turn: the session page does; the agent
   * preview and the marketplace test drive do not, so they never offer one.
   */
  allowFolderAttachments = input<boolean>(false);
  /**
   * Offer "Project or folder" beneath the full-page empty state's composer
   * (docs/specs/composer-project-folder-picker.md). Only the session page sets
   * it; a thread and the embedded previews never show it.
   */
  showScopePicker = input<boolean>(false);
  /**
   * The Shared Project this conversation runs in, resolved by the session page
   * (it resolves the URL's `?project=` before the harness Agent has loaded).
   * The empty state then shows the greeting, with the composer's placeholder
   * naming the project, instead of the harness Agent's launch card.
   */
  project = input<ComposerProject | null>(null);

  // Optional inputs

  /**
   * Conversation key for composer draft persistence, forwarded to
   * `app-chat-input` untouched. Null (the default) means this placement
   * remembers nothing — see the input's own note for why it is not
   * `sessionId`.
   */
  draftKey = input<string | null>(null);
  /**
   * Set when this conversation is a standing thread's day session (chief-of-staff-thread.md
   * §5.5): its messages layout, its name and Notes in the top bar, and a plain composer. Null
   * keeps every other conversation as it was.
   */
  threadView = input<ThreadView | null>(null);

  assistant = input<Assistant | null>(null);

  /**
   * The governed Agent behind this conversation, when it resolves (`agentId ==
   * assistantId`). The launch card reads from this rather than `assistant` because
   * tagline, publisher, category and capabilities exist only on the Agent shape — see
   * `agentLaunchCardView`.
   */
  agent = input<Agent | null>(null);
  /** D6, fetched best-effort by the session page; the card omits the line without it. */
  runnability = input<AgentRunnability | null>(null);
  assistantError = input<string | null>(null);
  isLoadingAssistant = input<boolean>(false);
  isChatLoading = input<boolean>(false);
  isLoadingSession = input<boolean>(false);
  streamingMessageId = input<string | null>(null);
  greetingMessage = input<string>('How can I help you today?');

  // Configuration with defaults
  config = input<Partial<ChatContainerConfig>>({});

  /**
   * The history on screen came from the conversation archive, so the
   * composer gives way to a read-only notice (conversation-search §10 q4).
   */
  protected readonly isArchiveServed = computed(() => this.messageMap.isArchiveServed(this.sessionId()));

  protected readonly resolvedConfig = computed<ChatContainerConfig>(() => ({
    showTopnav: false,
    showEmptyState: true,
    allowCloseAssistant: true,
    showFileControls: true,
    showVoiceControl: true,
    embeddedMode: false,
    fullPageMode: false,
    ...this.config(),
  }));

  /**
   * The Agent the URL binds this conversation to (`?assistantId=`, or a project's
   * harness), from the session page. Known before the Agent record loads, which is
   * the point: voice must not start as a plain chat while the Agent is loading.
   */
  boundAgentId = input<string | null>(null);
  /** The URL names a binding at all (`?assistantId=` or `?project=`), resolved or not. */
  hasUrlBinding = input<boolean>(false);
  /**
   * This conversation's stored row names an Agent, as a workflow-started one does (#2824). The
   * page's self-heal puts such an Agent straight back on the URL, so the card offers no X.
   */
  storedAgentBinding = input<boolean>(false);

  /**
   * The Agent whose voice setting decides the voice button: the loaded record, but
   * only once it is the one the URL names. While a switch is loading, `assistant()`
   * still holds the previous Agent.
   */
  private readonly voiceAssistant = computed<Assistant | null>(() => {
    const assistant = this.assistant();
    const bound = this.boundAgentId();
    if (!assistant) return null;
    return !bound || assistant.assistantId === bound ? assistant : null;
  });

  /**
   * The conversation's Agent for voice mode (#625). The backend checks it against
   * the Agent saved on the session, so this only matters for a brand-new chat.
   */
  protected readonly voiceAgentId = computed<string | null>(
    () => this.boundAgentId() ?? this.assistant()?.assistantId ?? null,
  );

  /**
   * Whether the Shared Project this conversation runs in can use voice mode (#2021):
   * `available` from `GET /projects/{id}/voice`, read by the session page. Null
   * until it is known, which keeps the voice button hidden.
   */
  projectVoiceAvailable = input<boolean | null>(null);

  /**
   * Voice mode (#625): offered on a plain chat, and on an Agent's chat only once the
   * Agent has loaded and its author turned voice on. Hidden while the Agent named in
   * the URL is still loading (or failed to load), so voice can never start without
   * it. In a Shared Project (#2021) the project's voice status decides, again only
   * once its harness has loaded, so voice never starts as a plain chat. The backend
   * enforces the same rules; this hides a button that could only fail.
   */
  protected readonly showVoiceControl = computed<boolean>(() => {
    if (!this.resolvedConfig().showVoiceControl) return false;
    const assistant = this.voiceAssistant();
    if (this.project() || assistant?.kind === 'project') {
      const project = this.project();
      const sameProject = !project || assistant?.projectId === project.projectId;
      return (
        this.projectVoiceAvailable() === true && assistant?.kind === 'project' && sameProject && !!this.voiceAgentId()
      );
    }
    const unbound = !this.hasUrlBinding() && !this.boundAgentId() && !this.assistant();
    if (unbound) return true;
    if (!assistant) return false;
    // The Agent record only counts when it is the same Agent (it can lag on a switch too).
    const agent = this.agent();
    const fromAgent = agent?.agentId === assistant.assistantId ? agent.voiceEnabled : undefined;
    return (fromAgent ?? assistant.voiceEnabled) === true;
  });

  // Output events
  // `mentionAgentId` and `invokedSkillIds` ride through untouched: the container is a
  // layout shell, and dropping either field here would silently turn every `@`-mention
  // back into a plain turn, or every `/` skill command into ordinary prose.
  messageSubmitted = output<{ content: string; timestamp: Date; fileUploadIds?: string[]; mentionAgentId?: string; mentionAgentIds?: string[]; invokedSkillIds?: string[]; folders?: FolderAttachmentData[]; pastedChars?: number }>();
  continueRequested = output<void>();
  /** "Try again" after a provider outage: resend the last message. */
  outageRetryRequested = output<void>();
  /** Review the data-handling notice the server refused the last turn for. */
  modelNoticeReviewRequested = output<void>();
  messageCancelled = output<void>();
  fileAttached = output<File>();
  assistantClosed = output<void>();
  starterSelected = output<string>();
  assistantNewSession = output<void>();
  assistantEdit = output<void>();
  assistantShare = output<void>();
  voiceClosed = output<void>();

  /**
   * What the launch card renders.
   *
   * Prefers the Agent shape and falls back to the Assistant, because the two loads are
   * independent: `loadAssistant` resolves first and `loadAgentBindings` follows, and the
   * Agent call is allowed to fail outright (the `/agents` surface can be off). Without
   * the fallback the card would flicker in a beat late, or never paint at all in a
   * flag-off environment — for a record that is the same record either way.
   *
   * The fallback is deliberately `listed: false`: an Assistant carries no listing, so
   * neither store affordance is offered rather than guessed at.
   *
   * Pinning is offered only from the Agent shape, and never for a hidden Agent (a project's
   * harness or a personal assistant, personal-assistants §4.1): the server refuses that pin
   * (400), and the Agent shape does not say what it is. The Assistant shape does, so it is
   * read here.
   */
  protected readonly launchCardView = computed<AgentLaunchCardView | null>(() => {
    const view = this.cardView();
    // A starter prompt is a message, and a locked workflow's sheet holds the chat until Start (#2863).
    return view && this.chatLocked() ? { ...view, starters: [] } : view;
  });

  /**
   * A saved workflow that locks the start has its sheet open here (#2863). The composer reads the
   * same fact for itself; the container needs it for what it sends past the composer.
   */
  protected readonly chatLocked = computed(() => !!this.workflowRunState.chatLockFor(this.sessionId()));

  private readonly cardView = computed<AgentLaunchCardView | null>(() => {
    const agent = this.agent();
    const assistant = this.assistant();
    if (agent) {
      const view = agentLaunchCardView(agent);
      return assistant?.kind ? { ...view, pinnable: false } : view;
    }

    if (!assistant) return null;
    return {
      agentId: assistant.assistantId,
      name: assistant.name,
      description: assistant.description,
      ownerName: assistant.ownerName,
      emoji: assistant.emoji,
      starters: assistant.starters ?? [],
      listed: false,
      pinnable: false,
    };
  });

  /**
   * The agent the foot-of-conversation feedback link asks about, or null.
   *
   * Read off `agent()` rather than `launchCardView()` even though the card already carries
   * a `listed` flag: the card falls back to the Assistant shape with `listed: false`, and
   * an affordance that is silently absent whenever the `/agents` load loses a race would
   * be a hard thing to notice and a harder one to explain. Here, no Agent means no link,
   * for the one honest reason — we do not know that this is a store agent.
   */
  protected readonly feedbackAgent = computed<{ id: string; name: string } | null>(() => {
    const agent = this.agent();
    if (agent?.listing?.state !== 'published') return null;
    return { id: agent.agentId, name: agent.name };
  });

  // Computed signals
  protected readonly hasMessages = computed(() => this.messages().length > 0);
  /**
   * Whether to draw the thread rather than the empty state. A conversation with no turns still
   * has a thread once a workflow run started from it has been approved (workflow-designer spec
   * §20.3, PR-D.2's new-conversation start): the run's row, with Bring back results, Stop run and
   * Save as workflow, and the result card it makes, are drawn only in the thread.
   */
  /** A run sheet is open on this conversation: the empty layout makes room for it (PR-D.5b). */
  protected readonly runSheetOpen = computed(() => !!this.workflowRunState.reviewFor(this.sessionId()));

  protected readonly showsThread = computed(
    () =>
      this.hasMessages() ||
      this.threadView() !== null ||
      this.workflowRunState.runsFor(this.sessionId()).some(showsInThread),
  );
  /**
   * #111: whether the active agent permits source-document download from citations.
   * Read from the Agent shape first (the Designer surface), falling back to the legacy
   * Assistant shape, defaulting true so existing agents behave exactly as before.
   * Passed to <app-message-list> → the citation card to hide its download button.
   */
  protected readonly citationsDownloadAllowed = computed(
    () => this.agent()?.allowDocumentDownload ?? this.assistant()?.allowDocumentDownload ?? true,
  );
  protected readonly showSkeleton = computed(
    () => this.isLoadingSession() && !this.hasMessages()
  );
  /** The greeting/empty state (new chat, nothing loading). No top bar here. */
  protected readonly isEmptyState = computed(
    () =>
      !this.showSkeleton() &&
      !this.hasMessages() &&
      // A standing thread's day with only posts so far is a conversation, with its top bar.
      this.threadView() === null &&
      this.resolvedConfig().showEmptyState
  );
  /**
   * Whether the fixed top bar should render. Kept as a single computed so one
   * persistent <app-topnav> spans the skeleton→loaded transition instead of
   * remounting — a remount restarts the fixed wrapper's `left` transition,
   * which reads as the whole bar sweeping across the screen.
   */
  /**
   * Whether a composer in this container may float an announcement.
   *
   * Off in embedded mode: an agent preview or a marketplace test-drive is
   * exercising one specific agent, and a platform-wide notice inside that
   * pane reads as a bug. The real chat is the only place it belongs.
   */
  protected readonly showAnnouncements = computed(
    () => !this.resolvedConfig().embeddedMode,
  );

  /**
   * Which side of the composer an announcement takes, following the composer.
   *
   * The empty state centres the composer with the greeting immediately above
   * it, so a pill placed above would float over the greeting — visibly so at
   * narrow widths, where the greeting wraps. A conversation pins the composer
   * to the bottom, where below would be off the edge. Same `isEmptyState()`
   * that picks the layout branch picks the side, so the two cannot drift.
   */
  protected readonly announcementPlacement = computed<'above' | 'below'>(
    () => (this.isEmptyState() ? 'below' : 'above'),
  );

  protected readonly showChatTopnav = computed(
    () =>
      this.resolvedConfig().fullPageMode &&
      this.resolvedConfig().showTopnav &&
      !this.isEmptyState()
  );
  /**
   * The same rule as the session page's `canCloseAssistant` guard. #2824: no X while a workflow
   * run sheet is open here, nor once the stored row names the Agent (after Cancel, or a run that
   * ended without a turn). A workflow's Runs-in Agent is part of the run, and the page's self-heal
   * puts a dismissed stored Agent straight back, so the X only reloaded the page.
   */
  protected readonly canCloseAssistant = computed(
    () =>
      this.resolvedConfig().allowCloseAssistant &&
      this.hasUrlBinding() &&
      !this.hasMessages() &&
      !!this.assistant() &&
      !this.runSheetOpen() &&
      !this.storedAgentBinding()
  );
  protected readonly isSidenavCollapsed = computed(() =>
    this.sidenavService.isCollapsed()
  );
  /** True while any pane is docked (artifact or .docx preview) — the
   *  fixed footer / topnav reserve right-side space so the pane doesn't
   *  cover them. */
  protected readonly artifactPanelOpen = this.dockedPane.isOpen;
  /**
   * The crumb's name. A project's harness keeps the name the project was created
   * with, so a renamed project reads from the project list when the sidebar has
   * loaded it, and from the harness when it has not.
   */
  protected readonly indicatorName = computed(() => {
    const a = this.assistant();
    if (!a) return '';
    if (!a.projectId) return a.name;
    return this.projectsService.projects$().find(p => p.projectId === a.projectId)?.name ?? a.name;
  });

  protected readonly isAssistantOwner = computed(() => {
    const a = this.assistant();
    if (!a) return false;
    // Backend excludes ownerId from responses for privacy.
    // isSharedWithMe is true when the assistant belongs to someone else.
    return !a.isSharedWithMe;
  });

  /**
   * Anchor the latest user message at the top of the viewport. Exposed for
   * the session page's navigation scroll policy (first open of a
   * conversation lands on its latest turn, instantly); the composer submit
   * path below uses the same anchor with smooth scrolling.
   */
  scrollToLastUserMessage(behavior: ScrollBehavior = 'smooth'): void {
    this.messageListComponent()?.scrollToLastUserMessage(behavior);
  }

  /**
   * Anchor one message at the top of the viewport (a search result's turn).
   * True when the message was rendered and scrolled to.
   */
  scrollToMessage(messageId: string, behavior: ScrollBehavior = 'smooth'): boolean {
    return this.messageListComponent()?.scrollToMessage(messageId, behavior) ?? false;
  }

  // Event handlers
  onMessageSubmitted(event: { content: string; timestamp: Date; fileUploadIds?: string[]; mentionAgentId?: string; mentionAgentIds?: string[]; invokedSkillIds?: string[]; folders?: FolderAttachmentData[]; pastedChars?: number }) {
    this.messageSubmitted.emit(event);

    // Wait for DOM to update (user message to be added) then scroll to it
    setTimeout(() => {
      this.messageListComponent()?.scrollToLastUserMessage();
    }, 100);
  }

  onMessageCancelled() {
    this.messageCancelled.emit();
  }

  onFileAttached(file: File) {
    this.fileAttached.emit(file);
  }

  onAssistantClosed() {
    this.assistantClosed.emit();
  }

  /**
   * Send a starter prompt as the message, through the composer.
   *
   * Through the composer, not around it: the files and `@`-mention on the
   * composer belong to the message the user sends next, and this is it. Sent
   * past the composer, they were left behind and stayed in its new-conversation
   * draft, so the next new conversation opened with them already attached
   * (and with this conversation's id to file uploads under).
   */
  onStarterSelected(starter: string) {
    if (this.chatLocked()) return;
    this.starterSelected.emit(starter);
    const composer = this.chatInput();
    if (composer) {
      composer.submitText(starter);
      return;
    }
    this.onMessageSubmitted({ content: starter, timestamp: new Date() });
  }

  onAssistantNewSession() {
    this.assistantNewSession.emit();
  }

  onAssistantEdit() {
    this.assistantEdit.emit();
  }

  onAssistantShare() {
    this.assistantShare.emit();
  }

  onVoiceClosed() {
    this.voiceClosed.emit();
  }

  /**
   * Handles a branding logo `<img>` failing to load (missing/broken asset at
   * its documented path). Sets `logoLoadFailed`, which the template uses to
   * hide the broken `<img>` elements and reveal a same-dimension placeholder
   * with a visible "logo failed to load" indication, without collapsing the
   * layout (Requirement 2.8).
   */
  onLogoError(_event: Event): void {
    this.logoLoadFailed.set(true);
  }
}
