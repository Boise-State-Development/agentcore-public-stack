import { ThreadsService } from '../threads/threads.service';
import { ThreadView } from '../threads/thread.models';
import { Component, inject, effect, Signal, signal, computed, untracked, viewChild, OnDestroy, PLATFORM_ID, ChangeDetectionStrategy } from '@angular/core';
import { isPlatformBrowser } from '@angular/common';
import { ActivatedRoute, Router } from '@angular/router';
import { Subscription, firstValueFrom } from 'rxjs';
import { ProjectApiService } from '../projects/services/project-api.service';
import { v4 as uuidv4 } from 'uuid';
import { ChatRequestService } from './services/chat/chat-request.service';
import { MessageMapService } from './services/session/message-map.service';
import { FolderAttachmentData, Message } from './services/models/message.model';
import { SessionService } from './services/session/session.service';
import { SessionPrewarmService } from './services/session/session-prewarm.service';
import { persistedAggregatesOf, samePersistedAggregates } from './services/session/persisted-aggregates';
import { ScrollPositionService } from './services/session/scroll-position.service';
import {
  ComposerDraftStorageService,
  newConversationDraftKey,
} from './services/session/composer-draft-storage.service';
import { ChatStateService } from './services/chat/chat-state.service';
import { lastUserText } from './services/chat/provider-outage';
import { ModelDataNoticeService } from './services/model/model-data-notice.service';
import { SidenavService } from '../services/sidenav/sidenav.service';
import { ModelService } from './services/model/model.service';
import { UserService } from '../auth/user.service';
import { ChatHttpService } from './services/chat/chat-http.service';
import { StreamParserService } from './services/chat/stream-parser.service';
import { CompactionSummaryService } from './services/chat/compaction-summary.service';
import { SteeringService } from './services/chat/steering.service';
import { ArtifactStateService } from './services/artifacts/artifact-state.service';
import { FilePreviewStateService } from './services/file-preview/file-preview-state.service';
import { BrowserPaneStateService } from './services/browser-pane/browser-pane-state.service';
import { ArtifactHttpService } from './services/artifacts/artifact-http.service';
import { McpAppCardStateService } from './services/mcp-apps/mcp-app-card-state.service';
import { McpAppCardHttpService } from './services/mcp-apps/mcp-app-card-http.service';
import { McpAppTeardownService } from './services/mcp-apps/mcp-app-teardown.service';
import { McpAppConsentService } from './services/mcp-apps/mcp-app-consent.service';
import { Dialog } from '@angular/cdk/dialog';
import { AssistantService } from '../assistants/services/assistant.service';
import { Assistant } from '../assistants/models/assistant.model';
import { FEATURES } from '../services/features';
import { ComposerProject } from './components/chat-input/chat-input.component';
import { ConversationBindingService } from './services/session/conversation-binding.service';
import { AgentService } from '../agents/services/agent.service';
import { AgentBindingLocksService } from '../agents/services/agent-binding-locks.service';
import { AgentMentionService } from '../agents/services/agent-mention.service';
import {
  mentionsOpenRunSheet,
  routeMention,
  runMentionTargets,
  stripMention,
  stripMentions,
} from './services/chat/mention-routing';
import { AgentHandoffService } from './services/handoff/agent-handoff.service';
import { WorkflowRunService } from './services/handoff/workflow-run.service';
import { WorkflowRunStateService } from './services/handoff/workflow-run-state.service';
import { WorkflowRunMergeService } from './services/handoff/workflow-run-merge.service';
import { ToastService } from '../services/toast/toast.service';
import { Agent, AgentRunnability } from '../agents/models/agent.model';
import { ChatContainerComponent, ChatContainerConfig } from './components/chat-container/chat-container.component';
import {
  ShareAgentDialogComponent,
  ShareAgentDialogData,
} from '../agents/components/share-agent-dialog.component';
import { VoiceChatService } from './services/voice';
import { SystemPromptsService } from '../services/system-prompts/system-prompts.service';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { GreetingProvider } from '../../branding/greeting.provider';

@Component({
  selector: 'app-session-page',
  imports: [ChatContainerComponent],
  templateUrl: './session.page.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
  styleUrl: './session.page.css',
})
export class ConversationPage implements OnDestroy {
  private route = inject(ActivatedRoute);
  private sessionService = inject(SessionService);
  private sessionPrewarm = inject(SessionPrewarmService);
  private chatRequestService = inject(ChatRequestService);
  private messageMapService = inject(MessageMapService);
  private chatStateService = inject(ChatStateService);
  private readonly modelDataNotice = inject(ModelDataNoticeService);
  protected sidenavService = inject(SidenavService);
  private modelService = inject(ModelService);
  private userService = inject(UserService);
  private chatHttpService = inject(ChatHttpService);
  private streamParserService = inject(StreamParserService);
  private compactionSummary = inject(CompactionSummaryService);
  private steering = inject(SteeringService);
  private artifactState = inject(ArtifactStateService);
  private filePreviewState = inject(FilePreviewStateService);
  private browserPaneState = inject(BrowserPaneStateService);
  private mcpAppCardState = inject(McpAppCardStateService);
  private mcpAppCardHttp = inject(McpAppCardHttpService);
  private mcpAppTeardown = inject(McpAppTeardownService);
  private mcpAppConsent = inject(McpAppConsentService);
  private oauthConsent = inject(OAuthConsentService);
  private artifactHttp = inject(ArtifactHttpService);
  private assistantService = inject(AssistantService);
  private agentService = inject(AgentService);
  private bindingLocks = inject(AgentBindingLocksService);
  private router = inject(Router);
  private dialog = inject(Dialog);
  private voiceChatService = inject(VoiceChatService);
  private systemPromptsService = inject(SystemPromptsService);
  private greetingProvider = inject(GreetingProvider);
  private scrollPositions = inject(ScrollPositionService);
  private composerDrafts = inject(ComposerDraftStorageService);
  private agentMentionService = inject(AgentMentionService);
  private toast = inject(ToastService);
  private features = inject(FEATURES);
  private readonly threads = inject(ThreadsService);
  private agentHandoff = inject(AgentHandoffService);
  private workflowRuns = inject(WorkflowRunService);
  private readonly workflowRunState = inject(WorkflowRunStateService);
  private readonly workflowMerge = inject(WorkflowRunMergeService);
  private projectApi = inject(ProjectApiService);
  /** Protected: the template hands the URL binding to the composer's voice control (#625). */
  protected readonly binding = inject(ConversationBindingService);
  private platformId = inject(PLATFORM_ID);
  private isBrowser = isPlatformBrowser(this.platformId);

  private chatContainer = viewChild(ChatContainerComponent);

  /**
   * The app shell's scroll container (#app-scroll-container in app.html).
   * Since the shell became a real scroll container (frosted sticky nav),
   * the window itself never scrolls — all scroll save/restore reads and
   * writes go through this element. Browser-only callers guard isBrowser.
   */
  private get scrollContainer(): HTMLElement | null {
    return document.getElementById('app-scroll-container');
  }

  /**
   * The conversation the viewport was last reset for, so a route-param
   * re-emission for the same one does not reset it again — see the scroll
   * policy note on the route subscription.
   */
  private lastViewedSessionId: string | null = null;

  /**
   * Set in ngOnDestroy, so a restore still waiting on its animation frames
   * neither scrolls the page that replaced this one nor re-tracks this
   * conversation in ScrollPositionService.
   */
  private destroyed = false;

  /**
   * The `?m=` message last scrolled to (conversation search's jump-to-message),
   * as `{sessionId}|{messageId}`, so a query-param re-emission does not yank the
   * viewport back after the user has scrolled away from it.
   */
  private lastJumpedTo: string | null = null;

  sessionId = signal<string | null>(null);

  assistant = signal<Assistant | null>(null);
  assistantError = signal<string | null>(null);
  /** The empty state's error line: the Agent's load, else a `?project=` that would not resolve. */
  readonly bindingError = computed(() => this.assistantError() ?? this.binding.projectError());
  // Agent Designer: the governed Agent behind this conversation (agentId ==
  // assistantId), when the /agents surface is enabled and it resolves. Drives
  // the per-primitive picker locks; null for plain chat or a legacy assistant.
  agent = signal<Agent | null>(null);
  /**
   * D6 for the launch card, when it resolves. Deliberately a third signal rather than a
   * field on `agent`: it fans out across the viewer's model/tool/skill catalogs, so it
   * settles in after the card has already painted — the same two-load split the store's
   * detail page uses.
   */
  runnability = signal<AgentRunnability | null>(null);
  isLoadingAssistant = signal(false);

  /**
   * Staged session ID for file uploads before the first message is sent.
   * This allows users to attach files before typing their first message.
   * The staged session ID is used for file uploads and then consumed when
   * the first message is submitted.
   */
  private stagedSessionId = signal<string | null>(null);

  /**
   * Effective session ID to pass to chat-input for file uploads.
   * Returns the route sessionId if navigating to an existing session,
   * or creates/returns a staged session ID for new conversations.
   */
  readonly effectiveSessionId = computed(() => {
    return this.sessionId() ?? this.stagedSessionId();
  });

  /**
   * Which conversation the composer parks its unsent text under.
   *
   * The *route* conversation, not {@link effectiveSessionId}: a new
   * conversation mints a staged id the moment a file is attached, and keying
   * drafts off that would swap the composer out from under text the user had
   * already typed. Before the first send every visit to `/` with the same
   * binding (none, one Agent, one project) is the same composer, so they share
   * one key; a different Agent or project is a different composer.
   */
  readonly draftKey = computed(
    () =>
      this.sessionId() ??
      newConversationDraftKey(this.binding.queryAssistantId(), this.binding.queryProjectId()),
  );

  // Writable signal that holds the current messages signal reference
  private messagesSignal = signal<Signal<Message[]>>(signal([]));

  // Computed that unwraps the current messages signal, merging in
  // real-time voice messages. Voice messages are cleared on voice close
  // after being persisted to the map, so there's no double-counting.
  readonly messages = computed(() => {
    const base = this.messagesSignal()();
    const voice = this.voiceChatService.voiceMessages();
    return voice.length > 0 ? [...base, ...voice] : base;
  });

  // Get user's first name from the user service
  private firstName = computed(() => {
    const user = this.userService.currentUser();
    return user?.firstName || null;
  });

  // Computed greeting message that reacts to user changes. Delegates
  // selection and `{name}` substitution to GreetingProvider, which reads
  // the greeting templates/fallbacks from BrandingService.
  greetingMessage = computed(() => this.greetingProvider.resolveGreeting(this.firstName()));

  private routeSubscription?: Subscription;
  private queryParamSubscription?: Subscription;
  readonly sessionConversation = this.sessionService.currentSession;

  // The session row's cost/context aggregates, changing only when one of
  // them (or the session) does — see `samePersistedAggregates`.
  private readonly persistedAggregates = computed(
    () => persistedAggregatesOf(this.sessionConversation()),
    { equal: samePersistedAggregates },
  );

  readonly isChatLoading = this.chatStateService.isChatLoading;
  readonly isLoadingSession = this.messageMapService.isLoadingSession;

  // Streaming indicator for the conversation on screen. Parser state is
  // per-session, so a conversation streaming in the background never
  // animates the one being viewed.
  readonly streamingMessageId = computed<string | null>(() => {
    const id = this.sessionId();
    return id ? this.streamParserService.streamingMessageIdFor(id)() : null;
  });

  // Computed signal to check if session has messages
  readonly hasMessages = computed(() => this.messages().length > 0);

  /**
   * A standing thread's day session (chief-of-staff-thread.md §5.5): chosen by the session row's
   * `threadScope`, never by the URL, and only under `features.standingThreads`. Its name is the
   * thread's, from the threads list, else the part of the day's title before " · {day}".
   */
  readonly threadView = computed<ThreadView | null>(() => {
    if (!this.features.standingThreads) return null;
    const session = this.sessionConversation();
    const id = this.sessionId();
    if (!id || session.sessionId !== id || !session.threadScope) return null;
    const listed = this.threads.threads.hasValue()
      ? this.threads.threads.value().find(t => t.scope === session.threadScope)
      : undefined;
    const title = listed?.title || (session.title ?? '').split(' · ')[0] || 'Thread';
    return { scope: session.threadScope, title, previousSessionId: session.previousSessionId ?? null };
  });

  /** Opening a thread's day clears its dot in the sidebar; a finished reply refreshes its last line. */
  private readonly threadListSync = effect(() => {
    const view = this.threadView();
    const id = this.sessionId();
    const loading = this.isChatLoading();
    if (!view || !id) return;
    untracked(() => {
      this.threads.markRead(id);
      if (!loading && this.threadWasLoading) this.threads.refresh();
      this.threadWasLoading = loading;
    });
  });
  private threadWasLoading = false;

  // Chat container configuration for full-page mode
  readonly chatConfig: Partial<ChatContainerConfig> = {
    fullPageMode: true,
    showTopnav: true,
    showEmptyState: true,
    allowCloseAssistant: true,
    showFileControls: true,
    embeddedMode: false,
  };

  /**
   * The Shared Project this conversation runs in, for the composer's
   * placeholder and the empty state's layout. The URL names it (`?project=`,
   * resolved by `ConversationBindingService`), so a project picked from the
   * composer shows at once rather than after its harness Agent loads, under the
   * project's current name. An older link that names the harness in
   * `assistantId` resolves through the project list; until that list loads, the
   * loaded harness's own `projectId` stands in, with the harness's (possibly
   * older) name. That fallback only trusts an Agent matching the URL: on a
   * switch, `assistant()` still holds the previous one until the new load lands.
   */
  readonly composerProject = computed<ComposerProject | null>(() => {
    const bound = this.binding.boundProject();
    if (bound) return { projectId: bound.projectId, name: bound.name };
    const assistant = this.assistant();
    if (
      this.features.projects &&
      assistant?.projectId &&
      assistant.assistantId === this.binding.boundAgentId()
    ) {
      return { projectId: assistant.projectId, name: assistant.name };
    }
    return null;
  });

  /**
   * Whether the conversation's project can use voice mode (#2021), keyed by project
   * so a switch never shows the previous project's answer. Read each time a project
   * conversation is opened from somewhere else; a failed read leaves voice hidden.
   */
  private readonly projectVoice = signal<{ projectId: string; available: boolean } | null>(null);
  readonly projectVoiceAvailable = computed<boolean | null>(() => {
    const project = this.composerProject();
    const voice = this.projectVoice();
    return project && voice?.projectId === project.projectId ? voice.available : null;
  });
  /** The project whose voice status was last asked for, so one open reads it once. */
  private projectVoiceRequested: string | null = null;
  private readonly projectVoiceLoader = effect(() => {
    const projectId = this.composerProject()?.projectId ?? null;
    untracked(() => {
      if (!projectId) {
        this.projectVoiceRequested = null;
        this.projectVoice.set(null);
        return;
      }
      if (this.projectVoiceRequested === projectId) return;
      this.projectVoiceRequested = projectId;
      // A late answer for a project the page has since left is dropped.
      const settle = (available: boolean) => {
        if (this.composerProject()?.projectId === projectId) this.projectVoice.set({ projectId, available });
      };
      firstValueFrom(this.projectApi.voice(projectId))
        .then(v => settle(v.available))
        .catch(() => settle(false));
    });
  });

  // Computed signal to determine if assistant can be closed
  /**
   * This conversation's stored row names an Agent: what the self-heal effect below reads to put
   * a dismissed `?assistantId=` straight back. A workflow-started conversation has one before its
   * first turn (#2824); a plain `/?assistantId=` chat has no row until then.
   */
  readonly storedAgentBinding = computed(() => {
    const session = this.sessionConversation();
    const sessionId = this.sessionId();
    return !!sessionId && session?.sessionId === sessionId && !!session.preferences?.assistantId;
  });

  // Only allow closing if: no messages exist AND the binding is on the URL (not session preferences)
  // AND no workflow run sheet is open here AND the stored row names no Agent: a workflow's
  // Runs-in Agent is part of the run, and the self-heal would put it straight back (#2824).
  // Chat-container's `canCloseAssistant` applies the same rule to draw the X.
  readonly canCloseAssistant = computed(() => {
    return (
      !this.hasMessages() &&
      this.binding.hasUrlBinding() &&
      !!this.assistant() &&
      !this.workflowRunState.reviewFor(this.effectiveSessionId()) &&
      !this.storedAgentBinding()
    );
  });

  // Show skeleton when loading a session that matches current route and has no messages yet
  readonly showSkeleton = computed(() => {
    const loadingSessionId = this.isLoadingSession();
    const currentSessionId = this.sessionId();
    return loadingSessionId !== null && loadingSessionId === currentSessionId && !this.hasMessages();
  });

  constructor() {
    // Session prewarm's prepare asks what a send from this page would bind to.
    // The same answer `onMessageSubmitted` gives; a project still resolving to
    // its harness cannot be told yet, so it prepares nothing.
    this.sessionPrewarm.setPrepareContext(() => {
      if (this.binding.projectPending() || (this.binding.queryProjectId() && !this.binding.boundAgentId())) {
        return null;
      }
      return { assistantId: this.binding.boundAgentId() || this.assistant()?.assistantId || undefined };
    });
    // Moving between new conversations with different bindings changes only
    // the query string, which the route subscription below never sees. The
    // staged id belongs to the draft being left, so it is swapped for the one
    // the incoming draft names (or none) here.
    effect(() => {
      this.draftKey();
      untracked(() => this.adoptStagedSession());
    });

    // Keep the viewed-session facades in ChatStateService (loading, cost
    // badge, Continue affordance, Stop button) pointed at the conversation
    // on screen. Uses the effective id so a staged session (file attached
    // before the first message) counts as viewed too.
    effect(() => {
      this.chatStateService.setViewedSession(this.effectiveSessionId());
    });

    // A saved workflow's merge starts by itself only in the conversation on screen (PR-D.5b): it
    // is sent here, as Send would send it, with this page's binding and its restored model. Not in
    // a Shared Project, where workflows are never offered.
    effect((onCleanup) => {
      const sessionId = this.sessionId();
      if (!sessionId || !this.features.workflows || this.binding.queryProjectId()) return;
      const unregister = this.workflowMerge.register(sessionId, (text) => this.sendMergeTurn(sessionId, text));
      onCleanup(unregister);
    });

    // Apply the conversation's last model once, when it is opened. Not on
    // every metadata update: a model switch now continues the conversation
    // in place, and a later refresh (rename, star, the post-turn title read)
    // can still carry the previous turn's model, which would silently undo
    // the user's pick. Retried until the model list has loaded, because
    // `setSelectedModelById` changes nothing for an id it can't find yet.
    let restoredSessionId: string | undefined;
    let restored = false;
    effect(() => {
      const session = this.sessionConversation();
      if (session?.sessionId !== restoredSessionId) {
        restoredSessionId = session?.sessionId;
        restored = false;
      }
      const lastModel = session?.preferences?.lastModel;
      if (restored || !lastModel) return;
      restored = this.modelService.setSelectedModelById(lastModel);
    });

    // Hydrate active system prompt from session preferences. We treat the
    // sessionId itself as the trigger so that switching from Session A to a
    // brand-new Session B (whose metadata hasn't loaded yet) resets the
    // chip rather than leaking A's selection into B.
    //
    // The service tracks which session a local selection is bound to, so
    // a freshly-claimed home-page selection isn't wiped when the new
    // session's metadata arrives without preferences yet.
    effect(() => {
      const id = this.sessionId();
      const session = this.sessionConversation();

      if (!id || session?.sessionId !== id) {
        // Provisional: clears the previous conversation's selection without
        // claiming this session, so the real hydration below is not blocked
        // when the metadata arrives a tick later.
        this.systemPromptsService.hydrateFromSession(id, null, false);
        return;
      }

      this.systemPromptsService.hydrateFromSession(
        id,
        session?.preferences?.selectedPromptId ?? null
      );
    });

    // Seed the session cost + context aggregates from session metadata so
    // the badge shows totals immediately on revisit. Keyed on the aggregates
    // themselves, not the whole row: see `persistedAggregates`.
    effect(() => {
      const aggregates = this.persistedAggregates();
      if (!aggregates) return;
      this.chatStateService.seedSessionAggregates(aggregates.sessionId, {
        totalCost: aggregates.totalCost,
        lastContextTokens: aggregates.lastContextTokens,
        contextWindow: aggregates.contextWindow,
        longContextThreshold: aggregates.longContextThreshold,
      });
    });

    effect(() => {
      const session = this.sessionConversation();
      if (!session?.sessionId) return;
      // Refresh-survival for the max_tokens "Continue" affordance: the
      // truncated partial is already in restored history; this flag is the
      // missing piece. Only set true here — the live stream_error path owns
      // the in-turn signal, so we never clobber a live true with stale
      // metadata.
      if (session.lastTurnContinuable) {
        this.chatStateService.setLastTurnContinuable(session.sessionId, true);
      }
      // Refresh-survival for the interrupted-turn chip: the partial (or a
      // placeholder) is already in restored history; the marker + reason are
      // the missing pieces. Only set true here — a new send / live abort owns
      // the in-turn signal, so we never clobber a live true with stale
      // metadata.
      if (session.lastTurnInterrupted) {
        this.chatStateService.setLastTurnInterrupted(
          session.sessionId,
          true,
          session.lastTurnInterruptReason ?? 'unknown',
        );
      }
    });

    // Hydrate the compaction summary indicator from persisted session
    // metadata. `seedFromHydration` is idempotent and won't clobber live
    // increments, so re-runs of this effect (e.g. when other fields on
    // currentSession update) are harmless. The route subscription resets
    // the service before triggering the metadata fetch, so cross-session
    // bleed is impossible.
    effect(() => {
      const session = this.sessionConversation();
      if (!session?.sessionId || session.sessionId !== this.sessionId()) return;
      const total = session.totalSummarizedTurns ?? 0;
      if (total > 0) {
        this.compactionSummary.seedFromHydration(total);
      }
    });

    // Single source of truth: the URL's binding — `?assistantId=` for an
    // Agent, `?project=` for a Shared Project, whose harness Agent
    // `ConversationBindingService` resolves.
    //
    // The URL is authoritative for which assistant is attached to the
    // current view. Session preferences on the backend still record the
    // attached assistant (so we can rebuild the URL after a user lands on
    // a bare `/s/:id` URL from a bookmark or legacy link), but that
    // rebuild is handled by a dedicated self-heal redirect below — not by
    // reading preferences here. Keeping this effect URL-only removes an
    // entire class of races around metadata fetch timing and component
    // recreation (see #205).
    effect(() => {
      const queryAssistantId = this.binding.boundAgentId();
      const loadedAssistant = this.assistant();

      if (queryAssistantId) {
        // Already loaded — avoid a redundant fetch and the transient null
        // state while the fetch would resolve.
        if (loadedAssistant?.assistantId === queryAssistantId) {
          return;
        }
        // Existence check only; access is validated on the backend when
        // the next message is sent.
        this.loadAssistant(queryAssistantId).catch(error => {
          console.error('Failed to load assistant from query param:', error);
        });
        return;
      }

      // No assistant in the URL — clear any stale local state from a prior load.
      if (loadedAssistant || this.assistantError() || this.agent()) {
        this.assistant.set(null);
        this.assistantError.set(null);
        this.agent.set(null);
        this.runnability.set(null);
      }
      // Always release the picker locks. They live in root singleton services
      // that OUTLIVE this component, so a freshly-created "new chat" component
      // (whose own assistant()/agent() signals start null, making the guard
      // above false) must still release locks the previous conversation left
      // behind. Idempotent — a no-op when nothing is locked.
      this.clearAgentBindingLocks();
    });

    // Self-heal effect: when the user lands on `/s/:id` without a binding
    // on the URL but the session's stored preferences carry one (bookmarks,
    // legacy URLs, shared session links), redirect to the same session with
    // it filled in: `?project=` for a project task, else `?assistantId=`.
    // From that point on, the URL is the sole source of truth for the
    // assistant-loading effect above.
    //
    // Intentionally narrow: we only redirect when the URL is empty. If the
    // URL already carries a binding, we trust it — including when it
    // differs from preferences (the backend will reject a conflict on the
    // next message).
    effect(() => {
      const session = this.sessionConversation();
      const preferences = session?.preferences;
      const currentSessionId = this.sessionId();

      if (
        currentSessionId &&
        session?.sessionId === currentSessionId &&
        (preferences?.assistantId || preferences?.projectId) &&
        !this.binding.hasUrlBinding()
      ) {
        this.router.navigate([], {
          relativeTo: this.route,
          queryParams: this.binding.queryParamsFor(preferences.assistantId, preferences.projectId),
          queryParamsHandling: 'merge',
          replaceUrl: true,
        });
      }
    });

    // An older link names a project's harness Agent in `assistantId`. It
    // resolves as-is; this only rewrites the address to `?project=`, the one
    // shape a project conversation's URL takes, once the project is known.
    effect(() => {
      const project = this.binding.boundProject();
      if (!project || this.binding.queryProjectId() || !this.binding.queryAssistantId()) return;
      this.router.navigate([], {
        relativeTo: this.route,
        queryParams: this.binding.queryParamsFor(project.harnessAgentId, project.projectId),
        queryParamsHandling: 'merge',
        replaceUrl: true,
      });
    });

    // Subscribe to route parameter changes.
    //
    // Deliberately does NOT abort an in-flight stream for the session being
    // navigated away from: the stream keeps running in the background,
    // syncing into its own session's message map (per-session parser +
    // per-session sync effect), and the backend completes and persists the
    // turn either way. Only the Stop button aborts, and only its own session.
    //
    // Scroll policy on conversation change: ScrollPositionService has
    // already remembered where the user was in the conversation they're
    // leaving (at NavigationStart, while it was still on screen). Stop
    // tracking it, reset to the top while the next one loads (the leftover
    // offset is meaningless against different content), then restore below —
    // remembered position if we have one, otherwise anchor the latest turn
    // (restoreScrollPosition).
    this.routeSubscription = this.route.paramMap.subscribe(async params => {
      const id = params.get('sessionId');

      if (this.isBrowser && this.lastViewedSessionId !== id) {
        this.scrollPositions.untrack();
        this.scrollContainer?.scrollTo({ top: 0, behavior: 'auto' });
      }
      this.lastViewedSessionId = id;
      this.lastJumpedTo = null;

      this.sessionId.set(id);

      // A new conversation's draft may name the conversation its uploads were
      // filed under; see adoptStagedSession.
      this.adoptStagedSession();

      // Session prewarm: start the Runtime microVM this conversation's next
      // turn will use while the user reads and types. A new conversation warms
      // on load (the id its first send will claim, or the staged id its
      // attachments are filed under): opening it is almost always intent to
      // send. An existing one warms on the composer's first input, since
      // opening it is often just reading. A conversation this tab just created
      // is already warm from its first turn. Fire-and-forget, off unless
      // `features.sessionPrewarm`; see SessionPrewarmService.
      if (!id) {
        const staged = this.stagedSessionId();
        if (staged) {
          this.sessionPrewarm.warm(staged);
        } else {
          this.sessionPrewarm.warmNewConversation();
        }
      } else if (!this.sessionService.isNewSession(id)) {
        this.sessionPrewarm.armOnTyping(id);
      } else {
        this.sessionPrewarm.clearCurrent();
      }

      // Cost/context badge and Continue-affordance state is per-session in
      // ChatStateService, and the viewed-session effect above repoints the
      // facades — no cross-session clearing needed here anymore.

      // Compaction summary is session-scoped — clear before loading the
      // next session's metadata so the previous session's totals don't
      // bleed in. The hydration effect above will reseed from
      // currentSession.totalSummarizedTurns once the metadata fetch lands.
      this.compactionSummary.reset();

      // Mid-turn steering acks and the "this turn uses tools" flag are both
      // per-conversation. A stale ack would clear a queued follow-up in the
      // conversation the user just moved to, whose composer minted a
      // different entry id — a no-op today, but only by luck.
      this.steering.reset();

      // Artifacts are session-scoped — clear before the next session
      // loads so a prior session's cards don't bleed in, then re-hydrate
      // from the app-api list endpoint below.
      this.artifactState.reset();

      // Same scoping for a docked .docx preview: it points at an upload
      // owned by the conversation being left, and the two panes share
      // one rail, so leaving it open would also hold the gutter for a
      // session that has nothing to show in it.
      this.filePreviewState.reset();
      // And the sign-in browser, which belongs to the conversation being left.
      this.browserPaneState.reset();

      // Tell every open MCP App it is going away BEFORE its iframe
      // unmounts with the message list (SEP-1865: the host sends
      // `ui/resource-teardown` for any teardown, so the App can flush state
      // to its own server — the host is deliberately not the store of
      // record for App state). Fired, not awaited: this effect is
      // synchronous, and the value is in the timing, not the wait — the
      // notification goes out while the Views are still alive, and each
      // bridge keeps listening through its grace window so a save call the
      // App makes in response is still proxied. A truly blocking wait would
      // need a route guard; see the follow-up note in the teardown service.
      void this.mcpAppTeardown.teardownAll('conversation-change');

      // MCP App UI resources are deliberately NOT cleared here. They are
      // held per conversation in McpAppStateService and retained for the
      // SPA session, mirroring the message cache: the only server-side
      // replay is the `uiResources` sidecar on `GET /messages`, and
      // loadMessagesForSession skips that request once a conversation's
      // messages are already in memory — so a reset on navigation had no
      // way back and dropped every frame to a plain tool card until a hard
      // refresh. The iframes themselves still tear down with the message
      // list components on conversation change.

      // Option A (PR #6): app-initiated tool cards DO re-hydrate (the
      // broker is in-memory). Any open consent prompt for the prior
      // conversation is dropped fail-closed.
      this.mcpAppCardState.reset();
      this.mcpAppConsent.reset();

      // OAuth "Authorization needed" prompts are held in a root singleton
      // keyed by providerId (not sessionId), so a prior conversation's
      // request would otherwise bleed onto the next session — including the
      // blank welcome screen. Clear fail-closed on conversation change;
      // loadMessagesForSession below re-seeds this session's own pending
      // interrupts from the persisted server metadata.
      this.oauthConsent.clear();

      if (id) {
        // Update the messages signal reference (this triggers reactivity)
        this.messagesSignal.set(this.messageMapService.getMessagesForSession(id));

        // Set loading state immediately before async call to show skeleton
        this.messageMapService.setLoadingSession(id);

        // Trigger fetching session metadata to populate currentSession
        this.sessionService.setSessionMetadataId(id);

        // Load messages from API for deep linking support
        try {
          await this.messageMapService.loadMessagesForSession(id);
        } catch (error) {
          console.error('Failed to load messages for session:', id, error);
        }

        // Re-hydrate artifact cards for this session so they survive a
        // refresh / deep link. Best-effort and non-blocking: a 404 (the
        // artifacts feature is off for this environment) or any network
        // error just means no cards — never disrupt the session.
        this.hydrateArtifacts(id);
        this.hydrateMcpAppCards(id);

        // Messages are in the map and rendering — position the viewport
        // per the scroll policy (remembered spot, else latest turn).
        this.restoreScrollPosition(id);
      } else {
        // No session selected, clear the session metadata
        this.sessionService.setSessionMetadataId(null);
      }
    });

    // Subscribe to query parameter changes for `m` — the turn a search
    // result points at. (The binding params are read by
    // ConversationBindingService.) A new `m` on the conversation already
    // open (no route-param change, so no restore) scrolls straight to it; on a
    // fresh navigation the element is not rendered yet, so this misses and
    // restoreScrollPosition handles it once the messages land.
    this.queryParamSubscription = this.route.queryParamMap.subscribe(params => {
      const messageId = params.get('m');
      const sessionId = this.sessionId();
      if (this.isBrowser && messageId && sessionId) {
        requestAnimationFrame(() => {
          if (this.sessionId() === sessionId) this.jumpToMessage(sessionId, messageId);
        });
      }
    });
  }

  ngOnDestroy() {
    this.destroyed = true;
    // Leaving the conversation page: returning to this tab later warms nothing.
    this.sessionPrewarm.clearCurrent();
    // Leaving the conversation view entirely (e.g. to an admin page, or the
    // `/` ↔ `/s/:id` transitions that recreate this component). Where the
    // user was is already remembered — reading it here would be too late, as
    // the router has removed this page's DOM before calling ngOnDestroy, so
    // the container has clamped to 0. Stop tracking so the next page's
    // navigations are not recorded against this conversation.
    this.scrollPositions.untrack();
    this.routeSubscription?.unsubscribe();
    this.queryParamSubscription?.unsubscribe();
  }

  /**
   * Position the viewport for a freshly navigated-to conversation:
   * the remembered offset when the user has been here this SPA session,
   * otherwise the latest turn (last user message anchored at top — the same
   * framing the composer submit uses, so "returning to" and "just asked in"
   * a conversation look alike). Instant, never smooth: animating a jump
   * across a whole conversation is noise.
   *
   * Runs two animation frames after the messages landed in the map so the
   * message DOM (and the last-turn min-height that provides the scroll
   * room) has committed and the full scroll height exists; bails if the
   * user has already navigated elsewhere. Once positioned, the conversation
   * is tracked: ScrollPositionService remembers its offset as each
   * navigation starts.
   */
  private restoreScrollPosition(sessionId: string): void {
    if (!this.isBrowser) return;

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (this.destroyed || this.sessionId() !== sessionId) return;

        // From here on, leaving remembers this conversation's offset.
        this.scrollPositions.track(sessionId);

        // Opened from a search result: the matching turn wins over any
        // remembered position. Falls through when that turn is not rendered.
        const messageId = this.route.snapshot.queryParamMap.get('m');
        if (messageId && this.jumpToMessage(sessionId, messageId)) return;

        const saved = this.scrollPositions.get(sessionId);
        if (saved !== undefined) {
          this.scrollContainer?.scrollTo({ top: saved, behavior: 'auto' });
        } else {
          this.chatContainer()?.scrollToLastUserMessage('auto');
        }
      });
    });
  }

  /**
   * Scroll to a turn's user message (`message-{id}` anchor), instantly. True if
   * it was there to scroll to. Only user messages carry anchors, which is where
   * a matched turn's answer begins (conversation-search §6).
   */
  private jumpToMessage(sessionId: string, messageId: string): boolean {
    const key = `${sessionId}|${messageId}`;
    if (this.lastJumpedTo === key) return true;
    if (!this.chatContainer()?.scrollToMessage(messageId, 'auto')) return false;
    this.lastJumpedTo = key;
    return true;
  }

  /**
   * Best-effort: pull the session's artifacts and seed the registry so
   * cards render on load. `seedFromHydration` is non-clobbering, so a
   * slow response that lands after a live `artifact` event won't undo a
   * newer version. A guard re-checks the active session because the
   * fetch is async and the user may have navigated away.
   */
  private hydrateArtifacts(sessionId: string): void {
    this.artifactHttp
      .listSessionArtifacts(sessionId)
      .then(artifacts => {
        if (artifacts.length && this.sessionId() === sessionId) {
          this.artifactState.seedFromHydration(artifacts);
        }
      })
      .catch(() => {
        // Feature disabled (404) or transient error — no cards, no noise.
      });
  }

  /**
   * Best-effort: pull persisted app-initiated tool cards and seed the
   * registry so they survive a reload (the PR #5 broker is in-memory).
   * Mirrors {@link hydrateArtifacts}: non-clobbering, session-guarded,
   * silent on 404 (MCP Apps host flag off) or transient error.
   */
  private hydrateMcpAppCards(sessionId: string): void {
    this.mcpAppCardHttp
      .listSessionCards(sessionId)
      .then(cards => {
        if (cards.length && this.sessionId() === sessionId) {
          this.mcpAppCardState.seedFromHydration(cards);
        }
      })
      .catch(() => {
        // Feature disabled (404) or transient error — no cards, no noise.
      });
  }

  async onMessageSubmitted(message: { content: string, timestamp: Date, fileUploadIds?: string[], mentionAgentId?: string, mentionAgentIds?: string[], invokedSkillIds?: string[], folders?: FolderAttachmentData[], pastedChars?: number }) {
    // Use the effective session ID (route sessionId or staged sessionId)
    const sessionIdToUse = this.effectiveSessionId();

    // The URL's binding is the sole source of truth. It's set on initial
    // navigation (assistant card, project, share link) and kept in sync by
    // the self-heal redirect in the constructor for existing sessions opened
    // without one. Falling back to the in-memory `assistant()` signal guards
    // the brief window during the `/` → `/s/:id` route transition where the
    // component is recreated and the query param hasn't yet propagated to the
    // new instance.
    //
    // A `?project=` still resolving to its harness is waited for: sent now,
    // the message would go out unbound and start a plain chat. Only that case
    // awaits, so every other send stays synchronous.
    const urlAgentId = this.binding.projectPending()
      ? await this.binding.resolveBoundAgentId()
      : this.binding.boundAgentId();
    if (this.binding.queryProjectId() && !urlAgentId) {
      this.toast.error('This project isn’t available', 'Your message was not sent.');
      return;
    }
    const boundAssistantId = urlAgentId || this.assistant()?.assistantId || undefined;

    // Workflow runs (docs/specs/workflow-runs.md §20.1): several Agents mentioned mid-thread open
    // one review sheet for all of them. Nothing is sent yet; Start hands the work to each.
    if (message.mentionAgentIds?.length && this.features.handoffs && this.features.workflowRuns) {
      const targets = runMentionTargets(message.mentionAgentIds, boundAssistantId);
      const names = message.mentionAgentIds.map((id) => this.mentionedAgentName(id));
      if (sessionIdToUse && mentionsOpenRunSheet(targets.length, sessionIdToUse, this.hasMessages())) {
        void this.workflowRuns.open(sessionIdToUse, {
          agents: targets.map((agentId) => this.runDraftAgent(agentId)),
          request: stripMentions(message.content, names),
          fileUploadIds: message.fileUploadIds,
          invokedSkillIds: message.invokedSkillIds,
          folders: message.folders,
          sourceAssistantId: boundAssistantId,
        });
        return;
      }
      // One Agent left once the bound one is set aside: today's single handoff, with every
      // mention's name taken out of the request.
      if (targets.length === 1) {
        const others = names.filter((_, i) => message.mentionAgentIds?.[i] !== targets[0]);
        message = { ...message, mentionAgentId: targets[0], content: stripMentions(message.content, others) };
      }
    }

    // An `@`-mention means "talk to this Agent", and always yields a conversation the
    // Agent keeps its tools in — never the one-turn borrow that used to leave the *next*
    // message agent-less with no signal to the user or the model. Rule in
    // `mention-routing.ts` so it is testable without this component's ~30 injections.
    const routed = routeMention({
      mentionedAgentId: message.mentionAgentId,
      boundAssistantId,
      sessionId: sessionIdToUse,
      threadHasMessages: this.hasMessages(),
    });

    // Handoffs (docs/specs/agent-handoffs-and-consults.md §4.2): with the feature on, a
    // mid-thread mention sends nothing yet. The review sheet opens above the composer with
    // the request and a context card from this thread; Send starts the Agent's conversation
    // in the background and the user stays here.
    if (routed.handedOff && message.mentionAgentId && this.features.handoffs && sessionIdToUse) {
      void this.agentHandoff.open(sessionIdToUse, {
        agentId: message.mentionAgentId,
        agentName: this.mentionedAgentName(message.mentionAgentId),
        request: stripMention(message.content, this.mentionedAgentName(message.mentionAgentId)),
        fileUploadIds: message.fileUploadIds,
        invokedSkillIds: message.invokedSkillIds,
        folders: message.folders,
        sourceAssistantId: boundAssistantId,
      });
      return;
    }

    if (routed.handedOff && message.mentionAgentId) {
      this.toast.info(
        `Starting a new conversation with ${this.mentionedAgentName(message.mentionAgentId)}`,
        'Agents keep their tools and knowledge in their own conversation, so this message opens one.',
      );
    }

    // Loading state is set inside submitChatRequest once the (possibly
    // freshly generated) session id is known — it's per-session now.

    // `mentionAgentId` is deliberately not forwarded any more: the backend's
    // `agent_mention` flag exists only to suppress binding, which is the behaviour being
    // removed. Sending the Agent as the bound `assistantId` is what puts it on the URL
    // and keeps it on every following turn.
    this.chatRequestService.submitChatRequest(
      message.content,
      routed.sessionId,
      message.fileUploadIds,
      routed.assistantId,
      undefined,
      message.invokedSkillIds,
      message.folders,
      message.pastedChars,
    ).catch((error) => {
      console.error('Error sending chat request:', error);
    });

    // Clear the staged session ID after submission (it's now a real session)
    if (this.stagedSessionId()) {
      this.stagedSessionId.set(null);
    }
  }

  /**
   * Take the staged conversation id the new-conversation draft names.
   *
   * A new-conversation draft with attachments names the conversation its
   * uploads were filed under. Re-adopt it, or the next file attached after a
   * reload mints a *second* staged id and the send carries upload ids from a
   * conversation it does not name. A draft that names none clears the staged
   * id, since it belonged to another new conversation's draft.
   *
   * `addSessionToCache` is not optional here, even though this id was already
   * staged once: it also marks the id as new, which is what tells the metadata
   * fetch to skip a conversation the backend has not created yet. That marker
   * lives in memory and so died with the reload; without this call the first
   * send lands on "Session not found".
   */
  private adoptStagedSession(): void {
    if (this.sessionId()) return;
    const key = this.draftKey();
    const staged = this.composerDrafts.read(key).attachmentSessionId ?? null;
    if (this.stagedSessionId() === staged) return;
    this.stagedSessionId.set(staged);
    if (staged) void this.confirmStagedSessionUnsent(key, staged);
  }

  /**
   * Keep a staged id only while its conversation has not been sent.
   *
   * Uploads create no conversation row, so a row for a staged id means it has
   * been sent since the draft named it: a send that bypassed the composer left
   * its files in the draft. Re-adopting it would file the next upload under
   * that conversation and send this "new" conversation's first message into
   * it. Its files are dropped from the draft, since they are that
   * conversation's; the text stays.
   *
   * Any failure (the expected one is a 404) keeps the id, as before this
   * check, rather than strip a draft on a network blip.
   */
  private async confirmStagedSessionUnsent(key: string, staged: string): Promise<void> {
    let sent: boolean;
    try {
      await this.sessionService.getSessionMetadata(staged, { quiet: true });
      sent = true;
    } catch {
      sent = false;
    }
    if (this.stagedSessionId() !== staged) return;
    if (sent) {
      this.stagedSessionId.set(null);
      this.composerDrafts.discardAttachments(key);
      return;
    }
    this.sessionService.addSessionToCache(
      staged,
      this.userService.currentUser()?.user_id || 'anonymous',
    );
  }

  /** A mentioned Agent as the run sheet shows it: its name and icon from the mention list. */
  private runDraftAgent(agentId: string): { agentId: string; agentName: string; emoji?: string; iconUrl?: string } {
    const match = this.agentMentionService.mentionable().find((candidate) => candidate.agentId === agentId);
    return { agentId, agentName: match?.name || 'this agent', emoji: match?.emoji, iconUrl: match?.iconUrl };
  }

  /**
   * Display name for a mentioned Agent, for the hand-off notice.
   *
   * Falls back to a generic noun rather than an id: the toast explains what just happened
   * to the user's message, and a raw `ast-…` in that sentence is worse than no name.
   */
  private mentionedAgentName(agentId: string): string {
    const match = this.agentMentionService
      .mentionable()
      .find((candidate) => candidate.agentId === agentId);
    return match?.name || 'this agent';
  }

  /**
   * "Continue" affordance on a max_tokens-truncated assistant message.
   * NOT a new user turn: it resumes the truncated assistant message via the
   * continuation path (no visible user bubble, empty prompt) so the model
   * picks up where it stopped instead of re-answering the original request.
   */
  onContinueRequested() {
    if (this.heldByLockedSheet()) return;
    const sessionIdToUse = this.effectiveSessionId();
    const assistantIdToUse =
      this.binding.boundAgentId() || this.assistant()?.assistantId || undefined;
    this.chatRequestService
      .continueTruncatedTurn(sessionIdToUse, assistantIdToUse)
      .catch((error) => {
        console.error('Error continuing truncated turn:', error);
      });
  }

  /**
   * The one turn that merges a saved workflow's results (PR-D.5b): its instruction as the text, with
   * the run's card riding it from the composer, exactly as Try again sends a turn from this page.
   */
  private sendMergeTurn(sessionId: string, text: string): Promise<void> {
    const assistantIdToUse = this.binding.boundAgentId() || this.assistant()?.assistantId || undefined;
    return this.chatRequestService.submitChatRequest(text, sessionId, undefined, assistantIdToUse);
  }

  /**
   * A locked workflow's sheet is open here (#2863), so a turn from a message action waits for Start.
   * The actions are disabled with the reason beside them; this is the guard behind them, and it
   * says why if one is reached anyway.
   */
  private heldByLockedSheet(): boolean {
    const reason = this.workflowRunState.chatLockFor(this.effectiveSessionId());
    if (reason) this.toast.info('Workflow not started', reason);
    return !!reason;
  }

  /**
   * "Try again" under a provider-outage reply: send the last message again, a
   * new turn, exactly what the reply advises the user to do by hand. The failed
   * turn's attachments are still on the server's pending marker (a failed turn
   * never clears it), so its files go with the resend without being re-attached.
   */
  onOutageRetryRequested() {
    if (this.heldByLockedSheet()) return;
    const text = lastUserText(this.messages());
    if (!text) return;
    const assistantIdToUse =
      this.binding.boundAgentId() || this.assistant()?.assistantId || undefined;
    this.chatRequestService
      .submitChatRequest(text, this.effectiveSessionId(), undefined, assistantIdToUse)
      .catch((error) => {
        console.error('Error resending after a provider outage:', error);
      });
  }

  /**
   * "Review notice" under a `model_notice_required` refusal: show the notice,
   * and once the confirmation is stored, send the last message again. The
   * server checks the confirmation on that resend, so nothing goes to the
   * model before the user has seen the notice.
   */
  async onModelNoticeReviewRequested() {
    if (this.heldByLockedSheet()) return;
    const sessionId = this.effectiveSessionId();
    const notice = this.chatStateService.lastTurnModelNotice();
    if (!notice || !sessionId) return;
    if (!(await this.modelDataNotice.confirmRequired(notice))) return;
    this.chatStateService.setLastTurnModelNotice(sessionId, null);
    this.onOutageRetryRequested();
  }

  /**
   * Called when user selects a file to attach.
   * Creates a staged session if one doesn't exist yet.
   */
  onFileAttached(file: File) {
    // If no session exists (not navigated to /s/:id and no staged session),
    // create a staged session for file uploads
    if (!this.sessionId() && !this.stagedSessionId()) {
      // Reuse the id the page warmed, so the uploads and the first turn share
      // the microVM that is already starting (session prewarm).
      const newSessionId = this.sessionPrewarm.claimNewConversationId() ?? uuidv4();
      this.stagedSessionId.set(newSessionId);

      // Add the session to cache so sidenav can show it
      const user = this.userService.currentUser();
      const userId = user?.user_id || 'anonymous';
      this.sessionService.addSessionToCache(newSessionId, userId);
    }
  }

  onMessageCancelled() {
    // Stop only the viewed conversation's stream; a conversation streaming
    // in the background is unaffected.
    const sessionId = this.effectiveSessionId();
    if (sessionId) {
      this.chatHttpService.cancelChatRequest(sessionId);
    }
  }

  /**
   * Called when the voice overlay closes.
   *
   * By this point, disconnect() has already set isVoiceActive = false,
   * so the messages computed stops merging voiceMessages. We persist
   * those messages into the message map (so they survive navigation)
   * and update the URL.
   */
  onVoiceClosed() {
    const voiceMsgs = this.voiceChatService.voiceMessages();
    if (voiceMsgs.length === 0) return;

    const sessionId = this.voiceChatService.getSessionId();
    if (!sessionId) return;

    // Persist voice messages into the message map so they survive
    // page navigation and show up when the overlay is gone.
    // Filter out any messages with no text (e.g. interrupted before first delta).
    this.messagesSignal.set(this.messageMapService.getMessagesForSession(sessionId));
    for (const msg of voiceMsgs) {
      const textBlock = msg.content.find(b => b.type === 'text');
      const text = textBlock?.text || '';
      if (!text) continue;
      this.messageMapService.addVoiceMessage(
        sessionId,
        msg.role as 'user' | 'assistant',
        text,
        msg.metadata ?? undefined,
      );
    }

    // Clear voice messages now that they're in the map — prevents any
    // change detection cycle from seeing both sources simultaneously.
    this.voiceChatService.clearVoiceMessages();

    // If there's no route session yet, navigate (fire-and-forget).
    // addSessionToCache MUST happen before navigation so the route
    // subscription recognises this as new and skips the API fetch
    // (same sequencing as ChatRequestService.navigateToSession).
    if (!this.effectiveSessionId()) {
      const user = this.userService.currentUser();
      const userId = user?.user_id || 'anonymous';
      // Carry the assistant id forward if one is attached to this view —
      // keeps the URL the single source of truth after voice ends. The row
      // carries it too, with the project, so the sidebar groups a project's
      // voice conversation under it without waiting for a reload (#2021).
      const assistantId = this.binding.boundAgentId() || this.assistant()?.assistantId;
      const projectId = this.composerProject()?.projectId;
      this.sessionService.addSessionToCache(
        sessionId,
        userId,
        '',
        assistantId ? { assistantId, ...(projectId ? { projectId } : {}) } : undefined,
      );
      this.router.navigate(['s', sessionId], {
        replaceUrl: true,
        queryParams: this.binding.queryParamsFor(assistantId),
      });
    }

    // Generate title for new voice sessions (fire and forget)
    const firstUserMsg = voiceMsgs.find(m => m.role === 'user');
    const firstUserText = firstUserMsg?.content[0]?.text;
    if (firstUserText && this.sessionService.isNewSession(sessionId)) {
      this.chatHttpService.generateTitle(sessionId, firstUserText)
        .then((response) => {
          this.sessionService.updateSessionTitleInCache(sessionId, response.title);
        })
        .catch((err) => {
          console.warn('Failed to generate voice session title:', err);
        });
    }
  }

  /**
   * Load assistant by ID - only checks existence, not access.
   * Access and mid-session conflicts are validated on the backend when the
   * next message is sent (the inference-api compares the request's
   * rag_assistant_id against the session's stored assistant and rejects
   * mismatches). Doing the same check here is unreliable because the
   * component is recreated on the `/` → `/s/:id` route transition, so any
   * "session has messages" guard fires on the normal first-turn flow and
   * clears the assistant that the user just opened (#205).
   */
  private async loadAssistant(assistantId: string): Promise<void> {
    try {
      this.assistantError.set(null);
      this.isLoadingAssistant.set(true);
      // Only check existence (404), not access (403) - access validated on backend
      const loadedAssistant = await this.assistantService.getAssistant(assistantId);
      this.assistant.set(loadedAssistant);
      // Reflect the Agent's governed bindings in the chat-input (Agent Designer).
      // Best-effort and independent of the assistant fetch above.
      await this.loadAgentBindings(assistantId);
    } catch (error: any) {
      console.error('Failed to load assistant:', error);
      
      // Only handle existence errors (404) - access errors (403) will be handled on backend
      if (error?.status === 404) {
        this.assistantError.set('Assistant not found');
      } else {
        // Other errors (network, etc.) - show generic error but don't block
        this.assistantError.set('Failed to load assistant');
      }
      
      // Don't clear assistant on error - let backend validate on message send
      // This allows user to see the assistant card even if frontend fetch fails
    } finally {
      this.isLoadingAssistant.set(false);
    }
  }

  /**
   * Fetch the governed Agent behind this conversation and lock the chat-input
   * pickers to its bindings (Agent Designer). `agentId == assistantId`, so the
   * same query-param id resolves the Agent. Best-effort: the /agents surface may
   * be disabled (404) or the assistant may be a legacy assistant with no
   * bindings — in every failure case the pickers stay free-select (locks cleared),
   * and the conversation is never blocked on this. The backend still governs
   * bindings at invocation regardless, so this is UI honesty, not enforcement.
   */
  private async loadAgentBindings(assistantId: string): Promise<void> {
    try {
      const agent = await this.agentService.getAgent(assistantId);
      this.agent.set(agent);
      this.applyAgentBindingLocks(agent);
    } catch {
      this.agent.set(null);
      this.runnability.set(null);
      this.clearAgentBindingLocks();
      return;
    }

    // D6 for the launch card's run line. Not awaited by anything the conversation needs,
    // and a failure leaves the line absent rather than erroring — "will this run for you?"
    // is advisory here exactly as it is on the store's detail page.
    try {
      this.runnability.set(await this.agentService.getRunnability(assistantId));
    } catch {
      this.runnability.set(null);
    }
  }

  /**
   * Lock each picker to the Agent's binding (`AgentBindingLocksService`). A skill
   * resolve that lands after the conversation moved to another Agent is dropped.
   */
  private applyAgentBindingLocks(agent: Agent): void {
    this.bindingLocks.apply(agent, () => this.agent()?.agentId === agent.agentId);
  }

  /** Release every Agent picker lock (plain chat / navigating away). */
  private clearAgentBindingLocks(): void {
    this.bindingLocks.clear();
  }

  /**
   * Clear the binding (`assistantId` or `project`) from URL query parameters
   */
  private clearAssistantIdFromUrl(): void {
    this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { assistantId: null, project: null },
      queryParamsHandling: 'merge'
    });
  }

  /**
   * Start a new session with the same assistant.
   * Uses onSameUrlNavigation workaround since we may already be on '/'.
   */
  newAssistantSession(): void {
    const assistantId = this.assistant()?.assistantId;
    if (!assistantId) return;

    // If already on the root route (no sessionId), clear state and re-trigger assistant load
    if (!this.sessionId()) {
      // Already on a new session page — just reset signals to clear messages
      this.assistant.set(null);
      this.assistantError.set(null);
      // Re-set the binding query param to trigger the assistant load effect
      this.router.navigate(['/'], {
        queryParams: this.binding.queryParamsFor(assistantId),
        queryParamsHandling: 'replace',
      });
      return;
    }

    // Navigate from an existing session to a fresh one with the assistant
    // (`?project=` when it is a project's harness)
    this.router.navigate(['/'], { queryParams: this.binding.queryParamsFor(assistantId) });
  }

  /**
   * Navigate to the Designer for the Agent driving this session.
   *
   * The id is the same record either way — the compat mapping renders a legacy Assistant
   * *as* an Agent, so `/agents/:id/edit` opens what `/assistants/:id/edit` used to. Routed
   * directly rather than through the redirect so the address bar never shows the retired
   * path.
   */
  editAssistant(): void {
    const assistantId = this.assistant()?.assistantId;
    if (assistantId) {
      this.router.navigate(['/agents', assistantId, 'edit']);
    }
  }

  /**
   * Open the share assistant dialog.
   */
  shareAssistant(): void {
    const assistant = this.assistant();
    if (!assistant) return;

    this.dialog.open<unknown, ShareAgentDialogData>(ShareAgentDialogComponent, {
      data: {
        agent: {
          assistantId: assistant.assistantId,
          name: assistant.name,
          visibility: assistant.visibility,
          userPermission: assistant.userPermission ?? 'owner',
          emoji: assistant.emoji,
        },
      },
      hasBackdrop: false,
    });
  }

  /**
   * Close/remove the assistant from the conversation.
   * Only works for new conversations (no messages) with assistants from query params.
   */
  closeAssistant(): void {
    // Safety check: only allow closing if conditions are met
    if (!this.canCloseAssistant()) {
      return;
    }

    // Clear the assistant and error state
    this.assistant.set(null);
    this.assistantError.set(null);

    // Clear the query parameter from URL
    this.clearAssistantIdFromUrl();
  }
}
