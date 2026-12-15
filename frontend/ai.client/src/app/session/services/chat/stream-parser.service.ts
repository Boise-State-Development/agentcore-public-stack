// services/stream-parser.service.ts
import { Injectable, Injector, Signal, WritableSignal, signal, computed, inject } from '@angular/core';
import { Message, ContentBlock, Citation } from '../models/message.model';
import { MetadataEvent } from '../models/content-types';
import { ChatStateService } from './chat-state.service';
import { providerOutageFrom } from './provider-outage';
import { modelNoticeFrom } from './model-notice-refusal';
import { v4 as uuidv4 } from 'uuid';
import {
  ErrorService,
  ErrorCode,
  StreamErrorEvent,
  ConversationalStreamError,
} from '../../../services/error/error.service';
import {
  QuotaWarningService,
  QuotaWarning,
  QuotaSessionNotice,
  QuotaFundingNotice,
  QuotaExceeded,
} from '../../../services/quota/quota-warning.service';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { ToolApprovalService } from '../../../services/tool-approval/tool-approval.service';
import { UserQuestionService } from '../../../services/user-question/user-question.service';
import { BrowserLoginService } from '../../../services/browser-login/browser-login.service';
import { McpElicitationService } from '../../../services/mcp-elicitation/mcp-elicitation.service';
import { readElicitationOutcome } from '../../../services/mcp-elicitation/elicitation-outcome';
import { CompactionSummaryService } from './compaction-summary.service';
import { SteeringService } from './steering.service';
import { buildSteeringMessage } from './steering';
import { ArtifactStateService } from '../artifacts/artifact-state.service';
import { FilePreviewStateService } from '../file-preview/file-preview-state.service';
import { isPreviewableFilename } from '../file-preview/file-preview.model';
import { McpAppStateService } from '../mcp-apps/mcp-app-state.service';
import { ToolInsightService } from './tool-insight.service';
import { SessionService } from '../session/session.service';
import { isToolResultMessage, toolResultMetadata } from '../session/tool-results';
import { AgentNoticeService } from '../agent-notice/agent-notice.service';
import { HandoffStateService } from '../handoff/handoff-state.service';
import { QuotaStatusService } from '../../../services/quota/quota-status.service';
import type {
  OAuthRequiredEvent,
  ToolApprovalRequiredEvent,
  UserQuestionRequiredEvent,
  BrowserLoginRequiredEvent,
  McpElicitationRequiredEvent,
  CompactionEvent,
  ArtifactEvent,
  UiResourceEvent,
  ToolInputPartialEvent,
  SessionTitleEvent,
  ModelRetryEvent,
  AgentNoticeEvent,
} from '../../../shared/utils/stream-parser';
import {
  processStreamEvent,
  createStreamLineParser,
  inferContentBlockType,
  extractStreamingStringField,
  parseToolResultContent,
  type StreamParserCallbacks,
  type ContentBlockBuilder,
  type MessageBuilder,
  type SteeringAppliedEvent,
  type HandoffSuggestedEvent,
  type ContentBlockDeltaEvent,
  type ContentBlockStartEvent,
  type ToolResultEventData,
} from '../../../shared/utils/stream-parser';

/**
 * Stream state tracking
 */
enum StreamState {
  Idle = 'idle',
  Streaming = 'streaming',
  Completed = 'completed',
  Error = 'error',
}

/**
 * Tools whose `content` input is a long document worth surfacing live (as a
 * "generating…" preview) while the model is still streaming the tool call.
 */
const STREAMING_CONTENT_TOOLS = new Set(['create_artifact', 'update_artifact']);

/**
 * All mutable parse state for one session's stream. Each session gets its
 * own instance so two conversations can stream concurrently without one
 * stream's events corrupting the other's message builders or identity.
 */
interface ParserSessionState {
  /** Session this state belongs to (used for message IDs and side channels). */
  sessionId: string;

  /** Starting message count for ID computation */
  startingMessageCount: number;

  /**
   * Current stream ID. Regenerated on every reset — a stream captures it at
   * start and passes it back with each event so late events from a
   * superseded stream (same session, e.g. a re-submit) are dropped.
   */
  currentStreamId: string;

  /** Current stream state */
  streamState: StreamState;

  /** The current message being streamed */
  currentMessageBuilder: WritableSignal<MessageBuilder | null>;

  /** Completed messages in the current turn (for multi-turn tool use) */
  completedMessages: WritableSignal<Message[]>;

  /**
   * Mid-turn steering messages that must render AFTER the message currently
   * being built (docs/specs/mid-turn-steering.md).
   *
   * A steer lands at a tool boundary, and on a `tool_use` stop reason the
   * tool-calling assistant message is deliberately kept active so its results
   * can attach — so at the moment the ack arrives, that message is still the
   * *current* one. Appending the user's words straight to `completedMessages`
   * would sort them ahead of the assistant turn they interrupted. They wait
   * here instead and are folded in, in order, when that message finalizes.
   */
  steeringMessages: WritableSignal<Message[]>;

  /**
   * Epoch ms of the last event received on this stream. Stamped on EVERY
   * event, including ones the state gate then drops — the point is liveness
   * of the connection, not whether the payload was useful. Lets the UI tell a
   * long stall apart from a hang, which is otherwise impossible from the
   * client side (prod 5f34d2b0: two turns went ~95s with no output and the
   * user abandoned both).
   */
  lastEventAt: WritableSignal<number>;

  /**
   * The most recent model-call retry this turn, or null. Set by the
   * `model_retry` SSE event and cleared as soon as content arrives, so the
   * loading indicator can explain the silence instead of leaving the user to
   * read it as a hang.
   */
  modelRetry: WritableSignal<ModelRetryEvent | null>;

  /** Error state */
  error: WritableSignal<string | null>;

  /**
   * Parser-side completion: true once `done` was handled OR the parser gave
   * up on the stream (`setError`). Drives rendering only — a client parse
   * error says nothing about whether the server's turn is still running.
   */
  isStreamComplete: WritableSignal<boolean>;

  /**
   * True once the server sent this stream's `done` frame — the turn is over
   * server-side, whatever the parser made of it. Recorded before the state
   * gate, so a parser already in `Error` still learns the turn ended.
   * Read by the Stop path: a Stop after this point must not mark the
   * finished turn interrupted. Reset with the rest of the state on every
   * new stream.
   */
  doneReceived: boolean;

  /** Metadata (usage, metrics) from the stream */
  metadata: WritableSignal<MetadataEvent | null>;

  /** Pending citations for the next assistant message */
  pendingCitations: WritableSignal<Citation[]>;

  /** The current message converted to the final Message format. */
  currentMessage: Signal<Message | null>;

  /** All messages in this stream (completed + current). */
  allMessages: Signal<Message[]>;

  /** The ID of the message currently being streamed, or null. */
  streamingMessageId: Signal<string | null>;

  /** Callbacks wiring the pure parsing logic to this state's signals. */
  callbacks: StreamParserCallbacks;

  /** Line parser for raw SSE lines */
  lineParser: ReturnType<typeof createStreamLineParser>;
}

/**
 * A block opened by a content_block_start that named no type and has received
 * nothing since: not yet known to be text, a tool call or reasoning.
 */
function isEmptyUntypedBlock(block: ContentBlockBuilder): boolean {
  return (
    block.type === 'text' &&
    !block.isComplete &&
    block.toolUseId === undefined &&
    block.textChunks.length === 0 &&
    block.inputChunks.length === 0 &&
    block.reasoningChunks.length === 0
  );
}

@Injectable({
  providedIn: 'root',
})
export class StreamParserService {
  private chatStateService = inject(ChatStateService);
  private errorService = inject(ErrorService);
  private quotaWarningService = inject(QuotaWarningService);
  private oauthConsentService = inject(OAuthConsentService);
  private toolApprovalService = inject(ToolApprovalService);
  private userQuestionService = inject(UserQuestionService);
  private browserLoginService = inject(BrowserLoginService);
  private mcpElicitationService = inject(McpElicitationService);
  private compactionSummary = inject(CompactionSummaryService);
  private steering = inject(SteeringService);
  private artifactState = inject(ArtifactStateService);
  private filePreview = inject(FilePreviewStateService);
  private mcpAppState = inject(McpAppStateService);
  private sessionService = inject(SessionService);
  private toolInsight = inject(ToolInsightService);
  private agentNotice = inject(AgentNoticeService);
  private handoffState = inject(HandoffStateService);
  private injector = inject(Injector);

  // =========================================================================
  // Per-Session State
  // =========================================================================

  /**
   * Parser state per session, held in a signal so the cached per-session
   * accessor computeds below re-read when reset() swaps in a fresh state.
   */
  private readonly states = signal<ReadonlyMap<string, ParserSessionState>>(new Map());

  /** Stable per-session accessor signals (cached so callers can hold them). */
  private readonly allMessagesCache = new Map<string, Signal<Message[]>>();
  private readonly streamingMessageIdCache = new Map<string, Signal<string | null>>();
  private readonly modelRetryCache = new Map<string, Signal<ModelRetryEvent | null>>();
  private readonly lastEventAtCache = new Map<string, Signal<number>>();
  private readonly citationsCache = new Map<string, Signal<Citation[]>>();
  private readonly errorCache = new Map<string, Signal<string | null>>();

  // =========================================================================
  // Public API
  // =========================================================================

  /**
   * All messages in a session's current streaming batch (completed +
   * current). This is what the message-map sync binds to for rendering.
   * Returns a stable signal per session; empty until the first reset().
   */
  allMessagesFor(sessionId: string): Signal<Message[]> {
    return this.cachedAccessor(this.allMessagesCache, sessionId, (state) => state.allMessages(), []);
  }

  /**
   * The ID of the message currently being streamed in a session, or null.
   * Used by UI components to determine which message should animate.
   */
  streamingMessageIdFor(sessionId: string): Signal<string | null> {
    return this.cachedAccessor(this.streamingMessageIdCache, sessionId, (state) => state.streamingMessageId(), null);
  }

  /**
   * The current model-call retry notice for a session, or null when the model
   * is responding normally. Drives the "still working" copy on the loader.
   */
  modelRetryFor(sessionId: string): Signal<ModelRetryEvent | null> {
    return this.cachedAccessor(this.modelRetryCache, sessionId, (state) => state.modelRetry(), null);
  }

  /**
   * Epoch ms of the last event seen on a session's stream, or 0 before one
   * starts. The UI compares it against the clock to decide when silence has
   * gone on long enough to be worth explaining.
   */
  lastEventAtFor(sessionId: string): Signal<number> {
    return this.cachedAccessor(this.lastEventAtCache, sessionId, (state) => state.lastEventAt(), 0);
  }

  /** Pending citations for a session's next assistant message. */
  citationsFor(sessionId: string): Signal<Citation[]> {
    return this.cachedAccessor(this.citationsCache, sessionId, (state) => state.pendingCitations(), []);
  }

  /** Parse-error state for a session. */
  errorFor(sessionId: string): Signal<string | null> {
    return this.cachedAccessor(this.errorCache, sessionId, (state) => state.error(), null);
  }

  /**
   * Whether a session's CURRENT stream has received the server's `done`.
   *
   * Scoped to the stream the parser was last reset for, so a new turn reads
   * false until its own `done`. Deliberately not derived from
   * `isStreamComplete`, which a client-side parse error also sets while the
   * server turn keeps running — a Stop then is a real interruption.
   */
  hasReceivedDone(sessionId: string): boolean {
    return this.states().get(sessionId)?.doneReceived ?? false;
  }

  /**
   * Parse an incoming SSE line for a session and update its state.
   * Handles the event: and data: format from SSE.
   */
  parseSSELine(sessionId: string, line: string): void {
    const state = this.states().get(sessionId);
    if (!state) {
      return;
    }

    // Liveness first — see parseEventSourceMessage. A line the state gate
    // below drops still proves the connection is alive.
    state.lastEventAt.set(Date.now());

    if (!this.shouldProcessEvent(state)) {
      return;
    }

    state.lineParser.parseLine(line);
  }

  /**
   * Parse a pre-parsed EventSourceMessage (from fetch-event-source).
   *
   * @param sessionId - The session whose stream produced the event
   * @param expectedStreamId - The stream ID captured when the request
   *   started (see {@link getCurrentStreamId}). If the session's parser has
   *   since been reset for a newer stream, the event is silently dropped —
   *   this is what keeps a superseded stream's late events from corrupting
   *   its replacement.
   */
  parseEventSourceMessage(
    sessionId: string,
    event: string,
    data: unknown,
    expectedStreamId?: string | null,
  ): void {
    const state = this.states().get(sessionId);
    if (!state) {
      return; // No active parser for this session — nothing to update.
    }

    if (expectedStreamId && state.currentStreamId !== expectedStreamId) {
      return; // Stale event from a superseded stream for this session.
    }

    // Stamp liveness before the validation and state gates below: a `ping` or
    // an event this stream state drops is still proof the server is talking.
    // Placed after the stale-stream guard so a superseded stream can't keep
    // its replacement looking alive.
    state.lastEventAt.set(Date.now());

    // Like liveness, the end of the server's turn is a transport fact the
    // state gate below must not swallow (a parser in `Error` drops `done`).
    if (event === 'done') {
      state.doneReceived = true;
    }

    // Validate inputs
    if (!event || typeof event !== 'string') {
      this.setError(state, 'parseEventSourceMessage: event must be a non-empty string');
      return;
    }

    // Check if we should process this event
    // oauth_required arrives after message_stop/done by design (see CLAUDE.md SSE
    // table) — allow it through even when the stream state is Completed.
    // stream_error is a terminal signal that likewise arrives after
    // message_stop (e.g. max_tokens truncation) and must never be dropped by
    // state gating, or recovery affordances (Continue) silently disappear.
    // session_title is a side-channel event interleaved between agent
    // events — it can land right after `done` when title generation
    // finishes late in the turn, and it never touches message builders,
    // so state gating must not drop it.
    const isAlwaysAllowedEvent =
      event === 'message_start' ||
      event === 'error' ||
      event === 'oauth_required' ||
      event === 'stream_error' ||
      event === 'session_title';
    if (!isAlwaysAllowedEvent && !this.shouldProcessEvent(state)) {
      return;
    }

    // Special handling for 'done' event which may have null/undefined data
    if (data === undefined || data === null) {
      if (event === 'done') {
        processStreamEvent(event, data, state.callbacks);
        return;
      }
      this.setError(state, `parseEventSourceMessage: data cannot be null/undefined for event '${event}'`);
      return;
    }

    processStreamEvent(event, data, state.callbacks);
  }

  /**
   * Reset a session's state for a new stream.
   * Generates a new stream ID to prevent race conditions.
   *
   * IMPORTANT: Call this before starting a new stream so events from that
   * session's previous stream (identified by their captured stream ID) are
   * dropped instead of interfering.
   *
   * @param sessionId - Session the stream belongs to (also used for computing
   *   predictable message IDs)
   * @param startingMessageCount - Current message count in the session (for ID computation)
   */
  reset(sessionId: string, startingMessageCount?: number): void {
    // A fresh turn has called nothing yet, so a follow-up typed right now has
    // no boundary to land on until it does. The composer's placeholder reads
    // this; leaving the previous turn's flag set would promise mid-turn
    // delivery on a turn that may be pure text.
    this.steering.startTurn(sessionId);
    // Start the elapsed clock here, not at the first runtime event: the wait
    // the user is measuring begins when they hit send.
    this.toolInsight.startTurn(sessionId);
    // A blocked turn re-sends quota_exceeded, and a turn still charging a fund
    // or still over the session share re-sends quota_funding_notice and
    // quota_session_notice, so each turn starts without any of them: the
    // composer's tab tracks the latest answer, not one from before an approval
    // or from spend measured against a limit that has since changed.
    this.quotaWarningService.clearQuotaExceeded();
    this.quotaWarningService.clearFundingNotice();
    this.quotaWarningService.forgetSessionNotice();
    // The previous turn's ending belongs to that turn. A new one that never
    // reaches `message_start` (refused, dropped before it opened) must not
    // inherit it — the composer reads it to decide what to do with a queued
    // follow-up when this turn ends.
    this.chatStateService.setStopReason(sessionId, null);
    const state = this.createState(sessionId, startingMessageCount || 0);
    this.states.update((map) => {
      const next = new Map(map);
      next.set(sessionId, state);
      return next;
    });
  }

  /**
   * Get a session's current stream ID. Captured by ChatHttpService when a
   * request starts, and passed back with each event / lifecycle callback to
   * detect stale streams.
   */
  getCurrentStreamId(sessionId: string): string | null {
    return this.states().get(sessionId)?.currentStreamId ?? null;
  }

  /**
   * Get a session's completed messages and clear them.
   */
  flushCompletedMessages(sessionId: string): Message[] {
    const state = this.states().get(sessionId);
    if (!state) return [];
    const messages = state.completedMessages();
    state.completedMessages.set([]);
    return messages;
  }

  /**
   * Drop a session's parser state entirely (e.g. when the session is
   * cleared). Cached accessor signals keep working — they fall back to
   * their empty defaults.
   */
  clearSession(sessionId: string): void {
    if (!this.states().get(sessionId)) return;
    this.states.update((map) => {
      const next = new Map(map);
      next.delete(sessionId);
      return next;
    });
  }

  // =========================================================================
  // State Factory
  // =========================================================================

  private createState(sessionId: string, startingMessageCount: number): ParserSessionState {
    const currentMessageBuilder = signal<MessageBuilder | null>(null);
    const completedMessages = signal<Message[]>([]);
    const steeringMessages = signal<Message[]>([]);
    const isStreamComplete = signal<boolean>(false);

    const state: ParserSessionState = {
      sessionId,
      startingMessageCount,
      currentStreamId: uuidv4(),
      streamState: StreamState.Idle,
      currentMessageBuilder,
      completedMessages,
      steeringMessages,
      modelRetry: signal<ModelRetryEvent | null>(null),
      lastEventAt: signal<number>(Date.now()),
      error: signal<string | null>(null),
      isStreamComplete,
      doneReceived: false,
      metadata: signal<MetadataEvent | null>(null),
      pendingCitations: signal<Citation[]>([]),
      currentMessage: computed<Message | null>(() => {
        const builder = currentMessageBuilder();
        return builder ? this.buildMessage(state, builder) : null;
      }),
      allMessages: computed<Message[]>(() => {
        const completed = completedMessages();
        const current = state.currentMessage();
        const steering = steeringMessages();
        if (!current) {
          return steering.length > 0 ? [...completed, ...steering] : completed;
        }
        // A turn stopped between its tool results and the next model call
        // ends here, so the stored results message is listed from the moment
        // it exists, not only once a next message finalizes this one.
        const builder = currentMessageBuilder();
        const results =
          builder && steering.length === 0 ? this.storedToolResultMessage(state, builder, completed.length + 1) : null;
        if (results) return [...completed, current, results];
        return [...completed, current, ...steering];
      }),
      streamingMessageId: computed<string | null>(() => {
        const builder = currentMessageBuilder();
        const isComplete = isStreamComplete();

        // Return the message ID if we have an active builder and stream is not complete
        if (builder && !isComplete) {
          return builder.id;
        }
        return null;
      }),
      callbacks: undefined as unknown as StreamParserCallbacks,
      lineParser: undefined as unknown as ReturnType<typeof createStreamLineParser>,
    };

    state.callbacks = this.createCallbacks(state);
    state.lineParser = createStreamLineParser(state.callbacks);
    return state;
  }

  /**
   * Cached per-session accessor: a stable computed that follows the
   * session's current state object across resets and falls back to a
   * default before the first reset.
   */
  private cachedAccessor<T>(
    cache: Map<string, Signal<T>>,
    sessionId: string,
    read: (state: ParserSessionState) => T,
    fallback: T,
  ): Signal<T> {
    let cached = cache.get(sessionId);
    if (!cached) {
      cached = computed(() => {
        const state = this.states().get(sessionId);
        return state ? read(state) : fallback;
      });
      cache.set(sessionId, cached);
    }
    return cached;
  }

  /**
   * Whether this stream's session is the one the user is currently viewing.
   * Conversation-view side channels (artifacts panel, MCP App frames,
   * compaction badge) are viewed-session-scoped: they reset on route change
   * and re-hydrate from the server, so a background stream must not push
   * into them while another conversation is on screen.
   */
  /**
   * Surface a file the turn just produced in the docked preview pane.
   *
   * Parity with artifacts, which pop their panel from `onArtifact`. The
   * office tools have no SSE event of their own — the download card is
   * just a `file_download` inline visual inside the tool result — so the
   * hook lives here instead. That is the right place for a second reason:
   * `tool_result` only ever arrives mid-stream, so reopening an old
   * conversation replays the card without reopening the pane, matching
   * `seedFromHydration` on the artifact side.
   *
   * Viewed-session only, for the same reason as `onArtifact`: a
   * conversation streaming in the background must never seize the rail.
   *
   * A turn that writes several files opens each in turn and the last one
   * wins, which is also how the artifact panel behaves. Formats the pane
   * cannot render (.xlsx today) are skipped, so the card is left to speak
   * for itself rather than opening a pane that would only show an error.
   */
  private maybeOpenFilePreview(
    state: ParserSessionState,
    resultContent: ReadonlyArray<{ json?: unknown }>,
  ): void {
    if (!this.isViewedSession(state)) return;

    for (const entry of resultContent) {
      const json = entry.json as
        | { ui_type?: string; payload?: { filename?: string; upload_id?: string } }
        | undefined;
      if (!json || json.ui_type !== 'file_download') continue;

      const filename = json.payload?.filename;
      const uploadId = json.payload?.upload_id;
      // `upload_id` is the current contract; cards persisted before it
      // carry only an expired presigned URL, and those never stream live.
      if (!filename || !uploadId) continue;
      if (!isPreviewableFilename(filename)) continue;

      this.filePreview.open({ uploadId, filename });
    }
  }

  private isViewedSession(state: ParserSessionState): boolean {
    return this.chatStateService.viewedSessionId() === state.sessionId;
  }

  // =========================================================================
  // Callbacks Factory
  // =========================================================================

  /**
   * Create callbacks for the stream parser core.
   * These callbacks wire the pure parsing logic to one session's state.
   */
  private createCallbacks(state: ParserSessionState): StreamParserCallbacks {
    return {
      onMessageStart: (data) => this.handleMessageStart(state, data),
      onMessageStop: (data) => this.handleMessageStop(state, data),
      onDone: () => this.handleDone(state),

      onContentBlockStart: (data) => this.handleContentBlockStart(state, data),
      onContentBlockDelta: (data) => this.handleContentBlockDelta(state, data),
      onContentBlockStop: (data) => this.handleContentBlockStop(state, data),

      onToolUse: () => {
        // This turn has tool boundaries, so a follow-up typed from here can
        // land mid-turn. Drives the composer's placeholder wording.
        this.steering.markToolUsed(state.sessionId);
      },
      onToolResult: (data) => this.handleToolResult(state, data),

      // Live narration. Not viewed-session-scoped: a background
      // conversation's status stays with that conversation rather than
      // leaking onto the one on screen (same reasoning as model_retry).
      onAgentStatus: (data) => this.toolInsight.recordStatus(state.sessionId, data),

      // A finished batch's model-generated summary. Arrives out of band with
      // the content stream, keyed by tool-use id, so it can land after the
      // rail that shows it has already rendered — the registry is a signal,
      // so the rail re-renders when it does.
      onToolGroupSummary: (data) =>
        this.toolInsight.recordSummary(state.sessionId, data),

      // Source-provenance verdicts for a `verify_sources` call. Scoped to the
      // streaming session, not the viewed one: a background conversation's
      // verdicts belong to that conversation.
      onSourceProvenance: (data) =>
        this.toolInsight.recordProvenance(state.sessionId, data),

      // One document's structured-extraction rows. Same scoping as the
      // verdicts above; N documents in one call arrive as N events.
      onDocumentExtraction: (data) =>
        this.toolInsight.recordExtraction(state.sessionId, data),

      onModelRetry: (data: ModelRetryEvent) => {
        // Not viewed-session-scoped on purpose: this signal is read per
        // session id, so a background conversation's retry stays with that
        // conversation instead of leaking into the one on screen.
        state.modelRetry.set(data);
      },

      // Keyed by this stream's session, like model_retry: a background
      // task's notice stays with that task.
      onAgentNotice: (data: AgentNoticeEvent) => this.agentNotice.set(state.sessionId, data),

      onMetadata: (data) => this.handleMetadata(state, data),
      onReasoning: (data) => this.handleReasoning(state, data),
      onCitation: (data) => this.handleCitation(state, data),

      onQuotaWarning: (data) => this.quotaWarningService.setWarning(data as QuotaWarning),
      onQuotaSessionNotice: (data) =>
        this.quotaWarningService.setSessionNotice(data as QuotaSessionNotice),
      onQuotaFundingNotice: (data) =>
        this.quotaWarningService.setFundingNotice(data as QuotaFundingNotice),
      onQuotaExceeded: (data) => {
        this.quotaWarningService.setQuotaExceeded(data as QuotaExceeded);
        // The status was read at page load; the request dialog and the
        // blocked tab's "Fund cap reached" read the spend that blocked.
        this.injector.get(QuotaStatusService).reload();
      },

      onOAuthRequired: (data: OAuthRequiredEvent) => {
        // oauth_required arrives after message_stop, so the triggering
        // assistant message is normally in completedMessages; fall back
        // to the in-flight builder for tool_use stop reasons that keep
        // the message active.
        const lastAssistantId = this.findLastAssistantId(state);
        this.oauthConsentService.requestConsent(
          data.providerId,
          data.authorizationUrl,
          data.interruptId,
          lastAssistantId,
          state.sessionId,
        );
        // Only the interrupt-driven flavor pauses the turn. A pre-flight
        // prompt (no interruptId) left a finished turn behind, so the
        // conversation is not waiting on anything.
        if (data.interruptId) {
          this.chatStateService.markSessionAwaitingInput(state.sessionId, 'oauth');
        }
      },

      onSteeringApplied: (data: SteeringAppliedEvent) => {
        // A follow-up the user typed mid-stream is now in conversation
        // history. Two things follow, and they are independent:
        //
        //  1. The composer drops its queued copy (via SteeringService), so
        //     the end-of-turn flush does not send it a second time. NOT
        //     viewed-session-scoped — the entry belongs to the conversation
        //     that armed it, and a background stream's ack must still clear
        //     it or the user gets a duplicate when they come back.
        //  2. It renders as a user message inside the still-streaming turn.
        this.steering.recordApplied(data);
        this.appendSteeringMessage(state, data);
      },

      onHandoffSuggested: (data: HandoffSuggestedEvent) => {
        // A chip for the conversation that made it, keyed by its own session
        // id like the rest of handoff state, so a background stream's chip
        // waits in its own thread. It renders under the message holding
        // `toolUseId`; Start fetches the prompt (handoffs spec §4.4).
        const now = new Date().toISOString();
        this.handoffState.upsertRow({
          handoffId: data.handoffId,
          sessionId: data.sessionId,
          kind: 'suggested',
          status: 'open',
          agentId: '',
          agentName: '',
          request: '',
          sourceMessageIndex: -1,
          excerptTokens: 0,
          createdAt: now,
          updatedAt: now,
          title: data.title,
          tldr: data.tldr,
          agentHint: data.agentName,
          toolUseId: data.toolUseId,
        });
      },

      onCompaction: (data: CompactionEvent) => {
        // CompactionSummaryService is viewed-session-scoped (reset on route
        // change, reseeded from session metadata) — a background stream's
        // compaction must not bump the viewed conversation's badge.
        if (this.isViewedSession(state)) {
          this.compactionSummary.recordLive(data);
        }
      },

      onArtifact: (data: ArtifactEvent) => {
        // Viewed-session only: recordLive auto-opens the artifact panel,
        // which must never happen for a conversation streaming in the
        // background. Navigating back re-hydrates artifacts from the
        // server, so the dropped event is recovered there.
        if (!this.isViewedSession(state)) {
          return;
        }
        // Same post-message_stop timing as oauth_required: the producing
        // assistant message is the last assistant message in the list.
        // Anchor live placement to its concrete id — the numeric index
        // only lines up after a reload (it counts the memory tool
        // messages the folded client message doesn't have).
        const lastAssistantId = this.findLastAssistantId(state);
        this.artifactState.recordLive(data, lastAssistantId);
      },

      onUiResource: (data: UiResourceEvent) => {
        // Inline event (arrives right after its tool_result, mid-stream),
        // unlike the post-message_stop side channels above — just record
        // it under this stream's own session, keyed by toolUseId. The
        // tool-use renderer picks it up reactively and swaps in the MCP App
        // frame. Deliberately NOT viewed-session-scoped: McpAppStateService
        // retains per conversation rather than resetting on route change, so
        // a background conversation's App is there when the user navigates
        // to it. Dropping it here would lose it for good — the inline event
        // never re-streams and the persisted replay rides on a `GET
        // /messages` that navigate-back skips.
        this.mcpAppState.recordLive(state.sessionId, data);
      },

      onToolInputPartial: (data: ToolInputPartialEvent) => {
        // Streamed partial tool input (SEP-1865). Arrives repeatedly while a
        // UI tool's args are still streaming (after early frame mount). Record
        // the latest healed prefix keyed by toolUseId; the frame relays it to
        // the App as `ui/notifications/tool-input-partial` for progressive
        // rendering (e.g. Excalidraw's guided camera tour). Recorded under
        // this stream's own session, same as the resource above.
        this.mcpAppState.recordPartialInput(
          state.sessionId,
          data.toolUseId,
          data.arguments,
        );
      },

      onSessionTitle: (data: SessionTitleEvent) => {
        // Server-generated title, pushed mid-stream on the session's first
        // turn (concurrent with the pending response). Deliberately NOT
        // viewed-session-scoped: the sidebar row must rename even when the
        // conversation streams in the background; applyServerTitle only
        // touches the header when this session is the one being viewed.
        // Guard on the event's own sessionId (belt-and-braces with the
        // parser's per-session state).
        if (data.sessionId === state.sessionId) {
          this.sessionService.applyServerTitle(data.sessionId, data.title);
        }
      },

      onToolApprovalRequired: (data: ToolApprovalRequiredEvent) => {
        const lastAssistantId = this.findLastAssistantId(state);
        this.toolApprovalService.requestApproval({
          interruptId: data.interruptId,
          toolUseId: data.toolUseId,
          toolName: data.toolName,
          toolInput: data.toolInput ?? undefined,
          message: data.message,
          messageId: lastAssistantId,
          sessionId: state.sessionId,
        });
        this.chatStateService.markSessionAwaitingInput(state.sessionId, 'tool_approval');
      },

      onUserQuestionRequired: (data: UserQuestionRequiredEvent) => {
        const lastAssistantId = this.findLastAssistantId(state);
        this.userQuestionService.requestAnswers({
          interruptId: data.interruptId,
          toolUseId: data.toolUseId,
          questions: data.questions,
          messageId: lastAssistantId,
          sessionId: state.sessionId,
        });
        this.chatStateService.markSessionAwaitingInput(state.sessionId, 'user_question');
      },

      onBrowserLoginRequired: (data: BrowserLoginRequiredEvent) => {
        const lastAssistantId = this.findLastAssistantId(state);
        // `data.sessionId` is the conversation the backend named; prefer the
        // parser's own state so a late event from a previous conversation
        // cannot point the viewer at the wrong thread.
        this.browserLoginService.requestLogin({
          interruptId: data.interruptId,
          toolUseId: data.toolUseId,
          sessionId: state.sessionId || data.sessionId,
          browserSessionId: data.browserSessionId,
          browserId: data.browserId,
          viewport: data.viewport,
          deadlineAt: data.deadlineAt,
          targetUrl: data.targetUrl,
          reason: data.reason,
          sandboxOrigin: data.sandboxOrigin,
          messageId: lastAssistantId,
        });
        this.chatStateService.markSessionAwaitingInput(state.sessionId, 'browser_login');
      },

      onMcpElicitationRequired: (data: McpElicitationRequiredEvent) => {
        const lastAssistantId = this.findLastAssistantId(state);
        this.mcpElicitationService.requestInput({
          interruptId: data.interruptId,
          toolUseId: data.toolUseId,
          toolName: data.toolName,
          serverName: data.serverName,
          message: data.message,
          fields: data.fields,
          messageId: lastAssistantId,
          sessionId: state.sessionId,
        });
        this.chatStateService.markSessionAwaitingInput(state.sessionId, 'mcp_elicitation');
      },

      onError: (data) => this.handleError(state, data),
      onStreamError: (data) => {
        const streamError = data as ConversationalStreamError;
        this.errorService.handleConversationalStreamError(streamError);
        // A max_tokens truncation is recoverable: Strands already persisted
        // the partial assistant turn, so the user can continue from it.
        // Surface the "Continue" affordance on the last assistant message.
        const isMaxTokens =
          streamError.code === ErrorCode.MAX_TOKENS ||
          streamError.metadata?.['error_kind'] === 'max_tokens';
        if (isMaxTokens) {
          this.chatStateService.setLastTurnContinuable(state.sessionId, true);
        }
        const outage = providerOutageFrom(streamError);
        if (outage) {
          this.chatStateService.setLastTurnProviderOutage(state.sessionId, outage);
        }
        const notice = modelNoticeFrom(streamError);
        if (notice) {
          this.chatStateService.setLastTurnModelNotice(state.sessionId, notice);
        }
        if (streamError.metadata?.['error_kind'] === 'resume_unavailable') {
          const reason = streamError.metadata?.['reason'];
          this.chatStateService.markResumeUnavailable(
            state.sessionId,
            typeof reason === 'string' ? reason : undefined,
          );
        }
      },

      onParseError: (message) => this.setError(state, message),
    };
  }

  /** Whether a message holds anything the user could have seen. */
  private hasVisibleContent(builder: MessageBuilder): boolean {
    for (const block of builder.contentBlocks.values()) {
      if (block.type !== 'text') return true;
      if (block.textChunks.join('').trim()) return true;
    }
    return false;
  }

  private findLastAssistantId(state: ParserSessionState): string | undefined {
    const messages = state.allMessages();
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === 'assistant') {
        return messages[i].id;
      }
    }
    return undefined;
  }

  // =========================================================================
  // Event Handlers
  // =========================================================================

  private handleMessageStart(state: ParserSessionState, data: { role: 'user' | 'assistant' }): void {
    // Update stream state
    state.streamState = StreamState.Streaming;

    // Clear any previous errors
    state.error.set(null);

    // Content is arriving, so whatever retry we were explaining is over.
    state.modelRetry.set(null);

    // If there's an existing message, finalize it before starting a new one —
    // unless it is a model call that died before it said anything.
    //
    // Bedrock opens a call with `messageStart` before any content, so a call
    // that fails mid-stream (a read timeout while the model thinks silently)
    // leaves an empty, never-stopped builder behind, and the server's error
    // reply then arrives as a second `message_start`. The server never stored
    // that empty call: Strands commits only a completed one. Keeping it showed
    // an empty bubble above the error, and, worse, numbered every later
    // message one past the server's index for the rest of the session, so
    // feedback, rewind and fork on those messages pointed at the wrong one.
    // A model retry (`model_retry`) leaves the same abandoned attempt behind.
    const currentBuilder = state.currentMessageBuilder();
    if (currentBuilder) {
      if (!currentBuilder.isComplete && !this.hasVisibleContent(currentBuilder)) {
        state.currentMessageBuilder.set(null);
      } else {
        this.finalizeCurrentMessage(state);
      }
    }

    // Clear stopReason in ChatStateService
    this.chatStateService.setStopReason(state.sessionId, null);

    // A new assistant turn is streaming — retire any stale "Continue"
    // affordance from a previous max_tokens truncation, and any interrupted
    // chip from a previous aborted turn.
    this.chatStateService.setLastTurnContinuable(state.sessionId, false);
    this.chatStateService.setLastTurnInterrupted(state.sessionId, false);
    this.chatStateService.setLastTurnProviderOutage(state.sessionId, null);
    this.chatStateService.setLastTurnModelNotice(state.sessionId, null);

    // Compute predictable message ID
    const completedCount = state.completedMessages().length;
    const messageIndex = state.startingMessageCount + completedCount;
    const computedId = `msg-${state.sessionId}-${messageIndex}`;

    // Create new message builder
    const builder: MessageBuilder = {
      id: computedId,
      role: data.role,
      contentBlocks: new Map(),
      createdAt: new Date().toISOString(),
      isComplete: false,
    };

    state.currentMessageBuilder.set(builder);
  }

  private handleContentBlockStart(state: ParserSessionState, data: ContentBlockStartEvent): void {
    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      this.setError(state, 'content_block_start: received without active message');
      return;
    }

    if (currentBuilder.contentBlocks.has(data.contentBlockIndex)) {
      this.setError(state, `content_block_start: block at index ${data.contentBlockIndex} already exists`);
      return;
    }

    const blockType: 'text' | 'tool_use' = data.type === 'tool_use' ? 'tool_use' : 'text';

    // Output is starting, so any thinking that preceded it is over.
    this.closeReasoningSpan(state);

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;

      const blockBuilder: ContentBlockBuilder = {
        index: data.contentBlockIndex,
        type: blockType,
        textChunks: [],
        inputChunks: [],
        reasoningChunks: [],
        toolUseId: data.toolUse?.toolUseId,
        toolName: data.toolUse?.name,
        isComplete: false,
      };

      const newBlocks = new Map(builder.contentBlocks);
      newBlocks.set(data.contentBlockIndex, blockBuilder);

      return { ...builder, contentBlocks: newBlocks };
    });
  }

  private handleContentBlockDelta(state: ParserSessionState, data: ContentBlockDeltaEvent): void {
    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      this.setError(state, 'content_block_delta: received without active message');
      return;
    }

    const inferredType = inferContentBlockType(data);

    // The accurate end of thinking for a model that skips content_block_start
    // for text (Claude does), which is the common case.
    this.closeReasoningSpan(state);

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;

      let block = builder.contentBlocks.get(data.contentBlockIndex);

      // Auto-create block if it doesn't exist (Claude skips content_block_start for text)
      if (!block) {
        block = {
          index: data.contentBlockIndex,
          type: inferredType,
          textChunks: [],
          inputChunks: [],
          reasoningChunks: [],
          isComplete: false,
        };
      }

      // Upgrade block type if needed
      if (block.type === 'text' && inferredType === 'tool_use') {
        block.type = 'tool_use';
      }

      // Update chunks
      if (data.text !== undefined) {
        if (typeof data.text !== 'string') {
          this.setError(state, `content_block_delta: text must be string, got ${typeof data.text}`);
          return builder;
        }
        block.textChunks.push(data.text);
      }

      if (data.input !== undefined) {
        if (typeof data.input !== 'string') {
          this.setError(state, `content_block_delta: input must be string, got ${typeof data.input}`);
          return builder;
        }
        block.inputChunks.push(data.input);
      }

      const newBlocks = new Map(builder.contentBlocks);
      newBlocks.set(data.contentBlockIndex, { ...block });

      return { ...builder, contentBlocks: newBlocks };
    });
  }

  private handleContentBlockStop(state: ParserSessionState, data: { contentBlockIndex: number }): void {
    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      this.setError(state, 'content_block_stop: received without active message');
      return;
    }

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;

      const block = builder.contentBlocks.get(data.contentBlockIndex);
      if (!block) {
        this.setError(state, `content_block_stop: block at index ${data.contentBlockIndex} does not exist`);
        return builder;
      }

      if (block.isComplete) {
        return builder; // Idempotent
      }

      block.isComplete = true;

      const newBlocks = new Map(builder.contentBlocks);
      newBlocks.set(data.contentBlockIndex, { ...block });

      return { ...builder, contentBlocks: newBlocks };
    });
  }

  private handleToolResult(state: ParserSessionState, data: ToolResultEventData): void {
    const toolUseId = data.tool_result.toolUseId;
    const content = data.tool_result.content || [];
    const status = data.tool_result.status || 'success';
    const structuredContent = data.tool_result.structuredContent;
    const metadata = toolResultMetadata(data.tool_result.metadata);
    const elicitation = readElicitationOutcome(data.tool_result.elicitation);

    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      this.setError(state, 'tool_result: received without active message');
      return;
    }

    // Parsed before the block lookup, and the pane opened from it, so
    // surfacing a file the turn produced does not depend on the block
    // bookkeeping below finding its tool_use — an unmatched result still
    // means the file exists.
    const resultContent = parseToolResultContent(content);
    this.maybeOpenFilePreview(state, resultContent);

    // Find the tool_use block
    let foundIndex: number | null = null;
    for (const [index, block] of currentBuilder.contentBlocks.entries()) {
      if (
        (block.type === 'tool_use' || block.type === 'toolUse') &&
        block.toolUseId === toolUseId
      ) {
        foundIndex = index;
        break;
      }
    }

    if (foundIndex === null) {
      return; // Tool use block not found
    }

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;

      const block = builder.contentBlocks.get(foundIndex!);
      if (!block) return builder;

      const updatedBlock: ContentBlockBuilder = {
        ...block,
        result: {
          content: resultContent,
          status: status,
          // Kept so an MCP App's "waiting for you" result is not read as a
          // failure (`isAwaitingUserSubmission`).
          ...(structuredContent !== undefined ? { structuredContent } : {}),
          // An MCP App may render from `_meta` (Atlassian's widget context).
          ...(metadata ? { metadata } : {}),
          // What the user did with an MCP server's form, so a decline is not
          // read as a failure (`isDeclinedElicitation`).
          ...(elicitation ? { elicitation } : {}),
        },
        status: status === 'error' ? 'error' : 'complete',
      };

      const newBlocks = new Map(builder.contentBlocks);
      newBlocks.set(foundIndex!, updatedBlock);

      return { ...builder, contentBlocks: newBlocks };
    });
  }

  private handleMessageStop(state: ParserSessionState, data: { stopReason: string }): void {
    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      this.setError(state, 'message_stop: received without active message');
      return;
    }

    this.chatStateService.setStopReason(state.sessionId, data.stopReason);

    // Backstop for a cycle that reasoned and emitted nothing else — without it
    // that block would keep the live "Thinking" header forever.
    this.closeReasoningSpan(state);

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;
      return { ...builder, isComplete: true };
    });

    // If stop reason is tool_use, keep message active for tool result
    if (data.stopReason !== 'tool_use') {
      this.finalizeCurrentMessage(state);
    }
  }

  private handleDone(state: ParserSessionState): void {
    this.finalizeCurrentMessage(state);
    state.isStreamComplete.set(true);
    state.doneReceived = true;
    state.modelRetry.set(null);
    // "Using list_courses" on a finished turn is a lie, not a stale nicety.
    // Durations and summaries already recorded are untouched.
    this.toolInsight.clearStatus(state.sessionId);
    state.streamState = StreamState.Completed;

    // Automatic cleanup after delay. Guarded on the stream ID so a session
    // that started a new stream in the meantime isn't flushed mid-parse.
    const streamId = state.currentStreamId;
    setTimeout(() => {
      const current = this.states().get(state.sessionId);
      if (
        current === state &&
        current.currentStreamId === streamId &&
        current.streamState === StreamState.Completed
      ) {
        this.flushCompletedMessages(state.sessionId);
      }
    }, 5000);
  }

  private handleError(state: ParserSessionState, data: unknown): void {
    let errorMessage = 'Unknown error';

    if (data && typeof data === 'object') {
      const potentialError = data as Partial<StreamErrorEvent>;

      if (potentialError.error && potentialError.code) {
        const streamError: StreamErrorEvent = {
          error: potentialError.error,
          code: potentialError.code,
          detail: potentialError.detail,
          recoverable: potentialError.recoverable ?? false,
          metadata: potentialError.metadata,
        };

        this.errorService.handleStreamError(streamError);
        errorMessage = streamError.error;
      } else {
        const errorData = data as { error?: string; message?: string };
        errorMessage = errorData.error || errorData.message || errorMessage;
        this.errorService.addError('Stream Error', errorMessage);
      }
    } else if (typeof data === 'string') {
      errorMessage = data;
      this.errorService.addError('Stream Error', errorMessage);
    } else if (data instanceof Error) {
      errorMessage = data.message;
      this.errorService.addError('Stream Error', errorMessage);
    }

    this.setError(state, `Stream error: ${errorMessage}`);
  }

  private handleMetadata(state: ParserSessionState, data: MetadataEvent): void {
    if (!data.usage && !data.metrics) {
      return;
    }

    state.metadata.set(data);
    this.updateLastCompletedMessageWithMetadata(state);

    // Drive the session cost + context badge above the composer.
    // Cost on the wire may be either a number (legacy) or a CostBreakdown
    // object — extract the total either way (matches backend's Union shape).
    const turnCost = typeof data.cost === 'number' ? data.cost : data.cost?.total ?? 0;
    if (turnCost > 0) {
      this.chatStateService.addTurnCost(state.sessionId, turnCost);
    }

    // Only update the context badge from the *final* metadata event —
    // the synthesized one the stream coordinator emits right before
    // `done`. Strands fires a `metadata` event per LLM call within a
    // turn; intermediate events carry per-call usage (sometimes with
    // missing or zero cache fields) that would make the badge collapse
    // mid-turn. The final event is the only one that carries
    // `contextWindow`, so we use that as the gate.
    //
    // Sum all three usage buckets: `inputTokens` is uncached input
    // only, `cacheReadInputTokens` is the cached prefix, and
    // `cacheWriteInputTokens` is freshly-cached content. Together they
    // represent true context-window occupancy.
    const usage = data.usage;
    if (data.contextWindow && usage && typeof usage.inputTokens === 'number') {
      const totalContext =
        usage.inputTokens +
        (usage.cacheReadInputTokens ?? 0) +
        (usage.cacheWriteInputTokens ?? 0);
      this.chatStateService.setContext(
        state.sessionId,
        totalContext,
        data.contextWindow,
        data.contextBreakdown ?? null,
        data.longContextThreshold ?? 0,
      );
    }
  }

  /**
   * Stamp the end of an open reasoning span, if there is one.
   *
   * Called from every point where the model has demonstrably switched from
   * thinking to producing output: a non-reasoning `content_block_start`, a
   * non-reasoning `content_block_delta`, and `message_stop` as the backstop
   * for a cycle that reasoned and then ended without emitting anything else.
   *
   * Idempotent and cheap: it reads the builder first and returns without
   * touching the signal unless there is an open span to close. That matters
   * because the delta path calls it on every token of the answer.
   */
  private closeReasoningSpan(state: ParserSessionState): void {
    const builder = state.currentMessageBuilder();
    if (!builder) return;

    let openIndex = -1;
    for (const [index, block] of builder.contentBlocks.entries()) {
      if (
        block.type === 'reasoningContent' &&
        block.reasoningStartedAt !== undefined &&
        block.reasoningEndedAt === undefined
      ) {
        openIndex = index;
        break;
      }
    }
    if (openIndex === -1) return;

    const endedAt = Date.now();
    state.currentMessageBuilder.update((current) => {
      if (!current) return current;
      const block = current.contentBlocks.get(openIndex);
      if (!block || block.reasoningEndedAt !== undefined) return current;

      const newBlocks = new Map(current.contentBlocks);
      newBlocks.set(openIndex, { ...block, reasoningEndedAt: endedAt });
      return { ...current, contentBlocks: newBlocks };
    });
  }

  private handleReasoning(state: ParserSessionState, data: { reasoningText?: string }): void {
    if (!data.reasoningText) {
      return;
    }

    const currentBuilder = state.currentMessageBuilder();
    if (!currentBuilder) {
      return;
    }

    state.currentMessageBuilder.update((builder) => {
      if (!builder) return builder;

      // Find or create reasoning block
      let reasoningBlock: ContentBlockBuilder | undefined;
      let reasoningIndex: number = -1;

      for (const [index, block] of builder.contentBlocks.entries()) {
        if (block.type === 'reasoningContent') {
          reasoningBlock = block;
          reasoningIndex = index;
          break;
        }
      }

      if (!reasoningBlock) {
        const maxIndex = Math.max(-1, ...Array.from(builder.contentBlocks.keys()));
        const newest = builder.contentBlocks.get(maxIndex);

        // A provider that opens its reasoning with an untyped
        // content_block_start (Kimi over Bedrock Responses) has already made
        // that index an empty placeholder. It is this reasoning block: adopt
        // it, or the next real block lands on the index we would take here and
        // its content_block_start fails as a duplicate.
        reasoningIndex = newest && isEmptyUntypedBlock(newest) ? maxIndex : maxIndex + 1;

        reasoningBlock = {
          index: reasoningIndex,
          type: 'reasoningContent',
          textChunks: [],
          inputChunks: [],
          reasoningChunks: [],
          isComplete: false,
          // Opens the span the header's "Thought for 17s" reports. Closed by
          // `closeReasoningSpan` at the first non-reasoning content, or at
          // message_stop. See docs/specs/agent-state-feedback.md PR-1.
          reasoningStartedAt: Date.now(),
        };
      }

      reasoningBlock.reasoningChunks.push(data.reasoningText!);

      const newBlocks = new Map(builder.contentBlocks);
      newBlocks.set(reasoningIndex, { ...reasoningBlock });

      return { ...builder, contentBlocks: newBlocks };
    });
  }

  private handleCitation(state: ParserSessionState, data: Citation): void {
    // Copied field by field so nothing unexpected on the frame reaches the
    // card. Every Citation field belongs here: a crawled web page's sourceUrl
    // was once dropped at this line while the server sent it.
    const citation: Citation = {
      assistantId: data.assistantId,
      documentId: data.documentId,
      fileName: data.fileName,
      text: data.text,
    };
    if (data.sourceUrl) {
      citation.sourceUrl = data.sourceUrl;
    }
    state.pendingCitations.update((citations) => [...citations, citation]);
  }

  // =========================================================================
  // Helper Methods
  // =========================================================================

  private shouldProcessEvent(state: ParserSessionState): boolean {
    return state.streamState !== StreamState.Completed && state.streamState !== StreamState.Error;
  }

  private setError(state: ParserSessionState, message: string): void {
    state.error.set(message);
    state.isStreamComplete.set(true);
    this.toolInsight.clearStatus(state.sessionId);
    state.streamState = StreamState.Error;
  }

  private updateLastCompletedMessageWithMetadata(state: ParserSessionState): void {
    const completed = state.completedMessages();
    // The answer the usage describes, never the tool results stored after it
    // (a turn that ends on a tool round ends on that message).
    let at = completed.length - 1;
    while (at >= 0 && isToolResultMessage(completed[at])) at--;
    if (at < 0) return;

    const lastMessage = completed[at];
    const newMetadata = this.getMetadataForMessage(state);
    if (!newMetadata) return;

    if (!lastMessage.metadata) {
      state.completedMessages.update((messages) => {
        const updated = [...messages];
        updated[at] = {
          ...updated[at],
          metadata: newMetadata,
        };
        return updated;
      });
      return;
    }

    // Check if we need to update
    const existingMetadata = lastMessage.metadata as Record<string, unknown>;
    const existingLatency = existingMetadata['latency'] as { timeToFirstToken?: number | null } | undefined;
    const existingTTFT = existingLatency?.timeToFirstToken;
    const existingCost = existingMetadata['cost'] as number | undefined;
    const existingTokenUsage = existingMetadata['tokenUsage'] as {
      cacheReadInputTokens?: number;
      cacheWriteInputTokens?: number;
    } | undefined;

    const newLatency = newMetadata['latency'] as { timeToFirstToken?: number | null } | undefined;
    const newTTFT = newLatency?.timeToFirstToken;
    const newCost = newMetadata['cost'] as number | undefined;
    const newTokenUsage = newMetadata['tokenUsage'] as {
      cacheReadInputTokens?: number;
      cacheWriteInputTokens?: number;
    } | undefined;

    const existingBreakdown = existingMetadata['contextBreakdown'];
    const newBreakdown = newMetadata['contextBreakdown'];

    const needsUpdate =
      (!existingTTFT && newTTFT) ||
      (existingCost === undefined && newCost !== undefined) ||
      (existingTokenUsage?.cacheReadInputTokens === undefined &&
        newTokenUsage?.cacheReadInputTokens !== undefined) ||
      (existingTokenUsage?.cacheWriteInputTokens === undefined &&
        newTokenUsage?.cacheWriteInputTokens !== undefined) ||
      (existingBreakdown === undefined && newBreakdown !== undefined);

    if (needsUpdate) {
      state.completedMessages.update((messages) => {
        const updated = [...messages];
        const existingLatencyObj = existingMetadata['latency'] as Record<string, unknown> | undefined;
        const newLatencyObj = newMetadata['latency'] as Record<string, unknown> | undefined;
        const existingTokenUsageObj = existingMetadata['tokenUsage'] as Record<string, unknown> | undefined;
        const newTokenUsageObj = newMetadata['tokenUsage'] as Record<string, unknown> | undefined;

        updated[at] = {
          ...updated[at],
          metadata: {
            ...existingMetadata,
            ...newMetadata,
            latency: { ...(existingLatencyObj || {}), ...(newLatencyObj || {}) },
            tokenUsage: { ...(existingTokenUsageObj || {}), ...(newTokenUsageObj || {}) },
          },
        };
        return updated;
      });
    }
  }

  // =========================================================================
  // Message Building
  // =========================================================================

  private buildMessage(state: ParserSessionState, builder: MessageBuilder): Message {
    const sortedBlocks = Array.from(builder.contentBlocks.entries())
      .sort(([a], [b]) => a - b)
      .map(([_, block]) => this.buildContentBlock(state, block));

    const message: Message = {
      id: builder.id,
      role: builder.role,
      content: sortedBlocks,
      createdAt: builder.createdAt,
      metadata: this.getMetadataForMessage(state),
    };

    if (builder.role === 'assistant') {
      const citations = state.pendingCitations();
      if (citations.length > 0) {
        message.citations = citations;
      }
    }

    return message;
  }

  private getMetadataForMessage(state: ParserSessionState): Record<string, unknown> | null {
    const metadataEvent = state.metadata();
    if (!metadataEvent) {
      return null;
    }

    const result: Record<string, unknown> = {};

    if (metadataEvent.usage) {
      result['tokenUsage'] = {
        inputTokens: metadataEvent.usage.inputTokens,
        outputTokens: metadataEvent.usage.outputTokens,
        totalTokens: metadataEvent.usage.totalTokens,
        ...(metadataEvent.usage.cacheReadInputTokens !== undefined && {
          cacheReadInputTokens: metadataEvent.usage.cacheReadInputTokens,
        }),
        ...(metadataEvent.usage.cacheWriteInputTokens !== undefined && {
          cacheWriteInputTokens: metadataEvent.usage.cacheWriteInputTokens,
        }),
      };
    }

    if (metadataEvent.metrics) {
      // Preserve `null` for unmeasured TTFT instead of coercing to 0 — a
      // real time-to-first-token can never be 0ms, and the badge below
      // already hides itself for null/undefined/0 via a truthy check.
      result['latency'] = {
        timeToFirstToken: metadataEvent.metrics.timeToFirstByteMs ?? null,
        endToEndLatency: metadataEvent.metrics.latencyMs,
      };
    }

    // Turn-level: how long the whole turn took, server-measured. Kept
    // separate from `latency.endToEndLatency` because the persisted form of
    // that field is the provider's API-call time, so the two disagree.
    if (metadataEvent.turnDurationMs !== undefined) {
      result['turnDurationMs'] = metadataEvent.turnDurationMs;
    }

    if (metadataEvent.cost !== undefined) {
      result['cost'] = metadataEvent.cost;
    }

    if (metadataEvent.contextBreakdown !== undefined) {
      result['contextBreakdown'] = metadataEvent.contextBreakdown;
    }

    if (metadataEvent.trace !== undefined) {
      result['trace'] = metadataEvent.trace;
    }

    return Object.keys(result).length > 0 ? result : null;
  }

  private buildContentBlock(state: ParserSessionState, builder: ContentBlockBuilder): ContentBlock {
    // Handle reasoning content blocks
    if (builder.type === 'reasoningContent') {
      const block: ContentBlock = {
        type: 'reasoningContent',
        reasoningContent: {
          reasoningText: {
            text: builder.reasoningChunks.join(''),
          },
        },
      } as ContentBlock;

      // Only once the span is closed. A duration that ticked upward while the
      // model was still thinking would be a stopwatch, not the summary the
      // header is for — and the live state is already conveyed by the label.
      if (
        builder.reasoningStartedAt !== undefined &&
        builder.reasoningEndedAt !== undefined
      ) {
        block.reasoningDurationMs = Math.max(
          0,
          builder.reasoningEndedAt - builder.reasoningStartedAt,
        );
      }

      return block;
    }

    // Handle tool use blocks
    if (builder.type === 'tool_use' || builder.type === 'toolUse') {
      const inputStr = builder.inputChunks.join('');
      let parsedInput: Record<string, unknown> = {};

      try {
        if (inputStr) {
          parsedInput = JSON.parse(inputStr);
        }
      } catch (e) {
        if (builder.isComplete) {
          const errorMsg = e instanceof Error ? e.message : 'Unknown JSON parse error';
          this.setError(state, `Failed to parse tool input JSON for '${builder.toolName}': ${errorMsg}`);
        }
      }

      const toolUseData: Record<string, unknown> = {
        toolUseId: builder.toolUseId || uuidv4(),
        name: builder.toolName || 'unknown',
        input: parsedInput,
      };

      if (builder.result) {
        toolUseData['result'] = builder.result;
      }

      if (builder.status) {
        toolUseData['status'] = builder.status;
      }

      // While an artifact tool is still streaming (no result yet), surface the
      // partially-generated `content` so the UI can show live progress. The
      // full tool-input JSON is incomplete during this window, so JSON.parse
      // above yields {} — we extract the in-flight value directly instead.
      if (
        !builder.result &&
        builder.toolName &&
        STREAMING_CONTENT_TOOLS.has(builder.toolName)
      ) {
        const streaming = extractStreamingStringField(inputStr, 'content');
        if (streaming) {
          toolUseData['streamingContent'] = streaming;
        }
      }

      return {
        type: 'toolUse',
        toolUse: toolUseData,
      } as ContentBlock;
    }

    // Handle text blocks (default)
    return {
      type: 'text',
      text: builder.textChunks.join(''),
    } as ContentBlock;
  }

  /**
   * Render a confirmed mid-turn steer as a user message in the live thread.
   *
   * Ordering is the whole job here. On a `tool_use` stop reason the
   * tool-calling assistant message stays *current* so its results can attach,
   * so at ack time appending to `completedMessages` would place the user's
   * words before the assistant turn they interrupted. They go to
   * `steeringMessages`, which `allMessages` renders after the current message
   * and `finalizeCurrentMessage` folds in behind it.
   *
   * Idempotent by message id: a replayed ack (reconnect, duplicated frame)
   * updates nothing rather than adding a second bubble.
   */
  private appendSteeringMessage(
    state: ParserSessionState,
    data: SteeringAppliedEvent,
  ): void {
    const message = buildSteeringMessage(state.sessionId, data.entryId, data.text);
    const alreadyRendered =
      state.steeringMessages().some((m) => m.id === message.id) ||
      state.completedMessages().some((m) => m.id === message.id);
    if (alreadyRendered) return;
    state.steeringMessages.update((messages) => [...messages, message]);
  }

  /**
   * The user message the server stored after `builder` with its tool results,
   * shaped as `GET /messages` returns it, at the index it holds there; `null`
   * when no result came back. A `tool_result` event is only sent once that
   * message is stored, so a result here means the message exists.
   */
  private storedToolResultMessage(state: ParserSessionState, builder: MessageBuilder, offset: number): Message | null {
    if (builder.role !== 'assistant') return null;
    const content: ContentBlock[] = [];
    for (const [, block] of [...builder.contentBlocks.entries()].sort(([a], [b]) => a - b)) {
      if ((block.type === 'tool_use' || block.type === 'toolUse') && block.toolUseId && block.result) {
        content.push({
          type: 'toolResult',
          toolResult: { toolUseId: block.toolUseId, content: block.result.content, status: block.result.status },
        });
      }
    }
    if (content.length === 0) return null;
    return {
      id: `msg-${state.sessionId}-${state.startingMessageCount + offset}`,
      role: 'user',
      content,
      createdAt: builder.createdAt,
    };
  }

  private finalizeCurrentMessage(state: ParserSessionState): void {
    const builder = state.currentMessageBuilder();
    if (!builder) {
      // No message in flight, but a steer may still be waiting (it landed on a
      // boundary after the last assistant message finalized). Commit it so the
      // turn's final message list is the one that gets persisted to the map.
      const orphaned = state.steeringMessages();
      if (orphaned.length > 0) {
        state.steeringMessages.set([]);
        state.completedMessages.update((messages) => [...messages, ...orphaned]);
      }
      return;
    }

    const message = this.buildMessage(state, builder);

    // Fold any mid-turn steering that arrived while this message was the
    // current one in behind it, in arrival order — the same order
    // `allMessages` was already rendering them in, so the list does not jump
    // when a finished message moves from `current` into `completed`.
    const steering = state.steeringMessages();
    if (message.content.length > 0 || steering.length > 0) {
      const appended = message.content.length > 0 ? [message, ...steering] : steering;
      // The server stores a tool round's results as a user message of their
      // own, right after the assistant message that called the tools, and
      // numbers every later message past it. Leave it out here and each tool
      // round puts the live ids one behind the stored ones until a reload, so
      // feedback, rewind, fork and Send to name the wrong message. A steer
      // already stands in for it: it rides inside that same stored message.
      if (message.content.length > 0 && steering.length === 0) {
        const results = this.storedToolResultMessage(state, builder, state.completedMessages().length + 1);
        if (results) appended.push(results);
      }
      state.completedMessages.update((messages) => [...messages, ...appended]);
    }
    if (steering.length > 0) {
      state.steeringMessages.set([]);
    }

    if (builder.role === 'assistant') {
      state.pendingCitations.set([]);
    }

    state.currentMessageBuilder.set(null);
  }
}
