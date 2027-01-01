// services/message-map.service.ts (updated integration)
import { EffectRef, Injectable, Injector, Signal, WritableSignal, signal, effect, inject } from '@angular/core';
import { ContentBlock, FileAttachmentData, FolderAttachmentData, Message } from '../models/message.model';
import { parseFolderManifests } from './folder-manifest';
import { StreamParserService } from '../chat/stream-parser.service';
import { PendingInterrupt, SessionService } from './session.service';
import { FileUploadService, FileMetadata } from '../../../services/file-upload';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { ToolApprovalService } from '../../../services/tool-approval/tool-approval.service';
import { UserQuestionService } from '../../../services/user-question/user-question.service';
import { McpElicitationService } from '../../../services/mcp-elicitation/mcp-elicitation.service';
import {
  validateMcpElicitationRequiredEvent,
  validateUserQuestions,
} from '../../../shared/utils/stream-parser';
import { McpAppStateService } from '../mcp-apps/mcp-app-state.service';
import { ToolInsightService } from '../chat/tool-insight.service';
import { DeliveryStateService } from '../handoff/delivery-state.service';
import { HandoffStateService } from '../handoff/handoff-state.service';
import { WorkflowRunStateService } from '../handoff/workflow-run-state.service';
import { ThreadPostsStateService } from '../../../threads/thread-posts-state.service';
import { normalizeSteeringMessages } from '../chat/steering';
import { isToolResultMessage, matchToolResultsToToolUses } from './tool-results';
import { ChatStateService } from '../chat/chat-state.service';
import { ContextBreakdown } from '../models/content-types';

/** Regex to match file attachment marker in message text: [Attached files: file1.pdf, file2.png] */
const ATTACHED_FILES_PATTERN = /\n\n\[Attached files: ([^\]]+)\]$/;

interface MessageMap {
  [sessionId: string]: WritableSignal<Message[]>;
}

@Injectable({
  providedIn: 'root'
})
export class MessageMapService {
  private messageMap = signal<MessageMap>({});

  /**
   * Sessions with an in-flight stream. Multiple conversations can stream
   * concurrently — each one syncs its own parser state into its own map
   * entry via a dedicated effect (see {@link createSyncEffect}).
   */
  private activeStreamSessions = signal<ReadonlySet<string>>(new Set());

  /** One live sync effect per streaming session, torn down on endStreaming. */
  private syncEffects = new Map<string, EffectRef>();

  /**
   * Continuation-after-max_tokens state, per session. A "Continue" turn has
   * NO new user message, so the normal sync (which truncates back to the
   * last user message and replaces everything after it) would discard the
   * truncated partial + error bubbles and show only the continuation. In
   * continuation mode we instead pin a stable prefix (the messages that
   * existed when the continuation started) and append the continuation
   * stream after it.
   */
  private continuationPrefixes = new Map<string, Message[]>();

  /**
   * Stored messages a session's list does not show, because a rewind hid them
   * (docs/specs/conversation-rewind-and-fork.md §4). Ids are positional
   * (`msg-{sessionId}-{index}`) and the server never reuses an index, so the
   * next message is numbered from the list's length PLUS this. Zero, and so
   * today's numbering exactly, for a session that was never rewound.
   */
  private hiddenCounts = new Map<string, number>();

  /**
   * Tracks which session is currently loading messages from the API.
   * Used to show skeleton loading state when navigating to a session.
   */
  private _isLoadingSession = signal<string | null>(null);

  /**
   * Public readonly signal indicating the session ID currently loading,
   * or null if no session is loading.
   */
  readonly isLoadingSession = this._isLoadingSession.asReadonly();

  /**
   * Sessions whose last fetch was served from the conversation archive
   * (`fromArchive` on the messages response): Memory's events expired, so the
   * agent would start with no context and a new turn would overwrite the
   * archived history. The composer is replaced while a session is in here.
   */
  private archiveServedSessions = signal<ReadonlySet<string>>(new Set());

  /** Whether the session's history was served from the conversation archive. */
  isArchiveServed(sessionId: string | null | undefined): boolean {
    return !!sessionId && this.archiveServedSessions().has(sessionId);
  }

  /**
   * Set the loading session state.
   * Call this before loadMessagesForSession to show skeleton immediately on route change.
   */
  setLoadingSession(sessionId: string | null): void {
    this._isLoadingSession.set(sessionId);
  }

  private streamParser = inject(StreamParserService);
  private sessionService = inject(SessionService);
  private fileUploadService = inject(FileUploadService);
  private oauthConsentService = inject(OAuthConsentService);
  private toolApprovalService = inject(ToolApprovalService);
  private userQuestionService = inject(UserQuestionService);
  private mcpElicitationService = inject(McpElicitationService);
  private mcpAppState = inject(McpAppStateService);
  private toolInsight = inject(ToolInsightService);
  private handoffState = inject(HandoffStateService);
  private workflowRunState = inject(WorkflowRunStateService);
  private threadPosts = inject(ThreadPostsStateService);
  private deliveryState = inject(DeliveryStateService);
  private injector = inject(Injector);
  private chatStateService = inject(ChatStateService);

  /**
   * Start streaming for a session.
   * Call this before beginning to parse SSE events.
   */
  startStreaming(sessionId: string): void {
    // A normal turn uses the standard (truncate-to-last-user) sync.
    this.continuationPrefixes.delete(sessionId);

    // Get current message count for this session to enable predictable ID generation
    // Reset stream parser with session context for predictable message IDs
    this.streamParser.reset(sessionId, this.nextMessageIndex(sessionId));

    this.beginStreamTracking(sessionId);
  }

  /**
   * Start a "Continue" stream after a max_tokens truncation. Unlike
   * {@link startStreaming}, the messages that already exist (including the
   * truncated partial and the error bubble) are pinned as a stable prefix
   * and the continuation stream is appended after them — nothing is
   * truncated away. The parser is reset with the current message count so
   * the continuation's message IDs follow the prefix instead of colliding.
   */
  beginContinuationStreaming(sessionId: string): void {
    const currentMessages = this.messageMap()[sessionId]?.() ?? [];
    this.continuationPrefixes.set(sessionId, [...currentMessages]);

    this.streamParser.reset(sessionId, this.nextMessageIndex(sessionId));

    this.beginStreamTracking(sessionId);
  }

  /**
   * End streaming for a session.
   * Finalizes its messages and clears its streaming state. No-op when the
   * session has no active stream (e.g. a superseded stream's late cleanup),
   * so it can never tear down a newer stream for the same session.
   */
  endStreaming(sessionId: string): void {
    if (!this.activeStreamSessions().has(sessionId)) {
      return;
    }

    // Ensure final messages are synced (continuation merge still active
    // here so the final flush keeps the pinned prefix).
    const finalMessages = this.streamParser.allMessagesFor(sessionId)();
    if (finalMessages.length > 0) {
      this.syncStreamingMessages(sessionId, finalMessages);
    }

    this.syncEffects.get(sessionId)?.destroy();
    this.syncEffects.delete(sessionId);
    this.continuationPrefixes.delete(sessionId);
    this.activeStreamSessions.update(set => {
      const next = new Set(set);
      next.delete(sessionId);
      return next;
    });
  }

  /** Whether a session currently has an in-flight stream. */
  isStreaming(sessionId: string): boolean {
    return this.activeStreamSessions().has(sessionId);
  }

  /**
   * Mark a session as streaming, ensure its map entry exists, and attach
   * its live parser→map sync effect. Idempotent per session.
   */
  private beginStreamTracking(sessionId: string): void {
    this.activeStreamSessions.update(set => {
      if (set.has(sessionId)) return set;
      const next = new Set(set);
      next.add(sessionId);
      return next;
    });

    // Ensure the session exists in the map
    if (!this.messageMap()[sessionId]) {
      this.messageMap.update(map => ({
        ...map,
        [sessionId]: signal<Message[]>([])
      }));
    }

    // Reactive per-session effect: sync this stream's messages into this
    // session's map entry. Each concurrent stream gets its own effect, so
    // conversation A keeps updating while the user views conversation B.
    if (!this.syncEffects.has(sessionId)) {
      const ref = effect(() => {
        const streamMessages = this.streamParser.allMessagesFor(sessionId)();
        if (streamMessages.length > 0) {
          this.syncStreamingMessages(sessionId, streamMessages);
        }
      }, { injector: this.injector });
      this.syncEffects.set(sessionId, ref);
    }
  }

  /**
   * Get the messages signal for a session.
   */
  getMessagesForSession(sessionId: string): Signal<Message[]> {
    const existing = this.messageMap()[sessionId];
    if (existing) {
      return existing;
    }

    const newSignal = signal<Message[]>([]);
    this.messageMap.update(map => ({
      ...map,
      [sessionId]: newSignal
    }));

    return newSignal;
  }

  /**
   * Add a user message to a session (before streaming begins).
   * Generates a predictable message ID based on session ID and message count.
   *
   * @param sessionId - The session ID to add the message to
   * @param content - The text content of the message
   * @param fileAttachments - Optional array of file attachment metadata
   */
  addUserMessage(
    sessionId: string,
    content: string,
    fileAttachments?: FileAttachmentData[],
    folderAttachments?: FolderAttachmentData[],
    /**
     * What the model receives when it differs from what was typed (cards from another conversation
     * before it, handoffs spec §4.8). The bubble then shows `content` as `displayText`, the shape a
     * reload returns, so the two render alike.
     */
    modelText?: string,
  ): Message {
    const messageIndex = this.nextMessageIndex(sessionId);

    // Compute predictable message ID: msg-{sessionId}-{index}
    const messageId = `msg-${sessionId}-${messageIndex}`;

    // Build content blocks - file attachments first, then text
    const contentBlocks: ContentBlock[] = [];

    // Add file attachment blocks
    if (fileAttachments && fileAttachments.length > 0) {
      for (const attachment of fileAttachments) {
        contentBlocks.push({
          type: 'fileAttachment',
          fileAttachment: attachment
        });
      }
    }

    // Folder chips after the files: a folder is one attachment, shown as one
    // chip however many files it holds (drive-folder spec §4.7).
    for (const folder of folderAttachments ?? []) {
      contentBlocks.push({ type: 'folderAttachment', folderAttachment: folder });
    }

    // Add text content block
    contentBlocks.push({ type: 'text', text: modelText ?? content });

    const message: Message = {
      id: messageId,
      role: 'user',
      content: contentBlocks,
      ...(modelText !== undefined ? { metadata: { displayText: content } } : {}),
    };

    this.messageMap.update(map => {
      const updated = { ...map };

      if (!updated[sessionId]) {
        updated[sessionId] = signal([message]);
      } else {
        updated[sessionId].update(msgs => [...msgs, message]);
      }

      return updated;
    });

    return message;
  }

  /**
   * The index the session's next message takes: the list's length plus any
   * stored messages a rewind hid from it.
   */
  nextMessageIndex(sessionId: string): number {
    const shown = this.messageMap()[sessionId]?.().length ?? 0;
    return shown + (this.hiddenCounts.get(sessionId) ?? 0);
  }

  /**
   * Drop a rewound message and everything after it from the list, once the
   * server has recorded the rewind. `nextMessageIndex` is the server's count,
   * so the numbering stays right however the list was built. Returns whether
   * the message was found.
   */
  rewindToMessage(sessionId: string, messageId: string, nextMessageIndex: number): boolean {
    const sessionSignal = this.messageMap()[sessionId];
    const msgs = sessionSignal?.() ?? [];
    const index = msgs.findIndex(m => m.id === messageId);
    if (!sessionSignal || index === -1) return false;
    const kept = msgs.slice(0, index);
    sessionSignal.set(kept);
    this.setHiddenCount(sessionId, nextMessageIndex, kept.length);
    return true;
  }

  private setHiddenCount(sessionId: string, nextMessageIndex: number | undefined, shown: number): void {
    const hidden = typeof nextMessageIndex === 'number' ? Math.max(0, nextMessageIndex - shown) : 0;
    if (hidden > 0) {
      this.hiddenCounts.set(sessionId, hidden);
    } else {
      this.hiddenCounts.delete(sessionId);
    }
  }

  /**
   * Flag a user message as not sent — see `Message.sendFailure`. Replaces the
   * message object rather than mutating it so OnPush bubbles re-render.
   */
  markSendFailed(sessionId: string, messageId: string, reason: string): void {
    this.messageMap()[sessionId]?.update(msgs =>
      msgs.map(m => (m.id === messageId ? { ...m, sendFailure: { reason } } : m)),
    );
  }

  /**
   * Drop a message the server never received, ahead of resending it. Only a
   * trailing message is safe to drop: ids are `msg-{sessionId}-{index}`, so
   * removing one from the middle would leave every later id pointing at a
   * different index than the server will assign on reload. Returns whether
   * it was removed.
   */
  removeTrailingMessage(sessionId: string, messageId: string): boolean {
    const sessionSignal = this.messageMap()[sessionId];
    const msgs = sessionSignal?.() ?? [];
    if (msgs.length === 0 || msgs[msgs.length - 1].id !== messageId) return false;
    sessionSignal!.set(msgs.slice(0, -1));
    return true;
  }

  /**
   * Add a voice transcript message (from VoiceChatService) to the session.
   * Used when the voice agent completes a response and the transcript is finalized.
   *
   * @param sessionId - The session ID to add the message to
   * @param role - Message role (user or assistant)
   * @param text - Message text content
   * @param metadata - Optional metadata (token usage, cost) for badge display
   */
  addVoiceMessage(sessionId: string, role: 'user' | 'assistant', text: string, metadata?: Record<string, unknown>): Message {
    const messageIndex = this.nextMessageIndex(sessionId);
    const messageId = `msg-${sessionId}-${messageIndex}`;

    const message: Message = {
      id: messageId,
      role,
      content: [{ type: 'text', text }],
      ...(metadata ? { metadata } : {}),
    };

    this.messageMap.update(map => {
      const updated = { ...map };
      if (!updated[sessionId]) {
        updated[sessionId] = signal([message]);
      } else {
        updated[sessionId].update(msgs => [...msgs, message]);
      }
      return updated;
    });

    return message;
  }

  /**
   * Sync streaming messages to the message map.
   * Handles the case where we're appending to existing messages.
   * Preserves all previous complete messages and only replaces the currently streaming assistant response.
   */
  private syncStreamingMessages(sessionId: string, streamMessages: Message[]): void {
    const sessionSignal = this.messageMap()[sessionId];
    if (!sessionSignal) return;

    sessionSignal.update(existingMessages => {
      // Continuation-after-max_tokens: there is no new user message to
      // truncate back to. Pin the prefix captured when the continuation
      // started (history + truncated partial + error bubble) and append the
      // continuation stream after it. Rebuilt from the stable prefix every
      // tick so repeated syncs stay idempotent.
      const continuationPrefix = this.continuationPrefixes.get(sessionId);
      if (continuationPrefix) {
        return [...continuationPrefix, ...streamMessages];
      }

      // Find the index of the last TURN-STARTING user message.
      //
      // A mid-turn steer is a user message that does not start a turn — it is
      // part of the response already streaming, and the parser is still
      // emitting it in `streamMessages` every tick. Treating it as the
      // truncation point moves that point forward past itself, so the stream's
      // copy is appended again on the next tick, and the next, and the next:
      // one bubble per sync tick (observed live in dev as ~36 copies of one
      // follow-up). Skipping it keeps the truncation anchored on the user
      // message that actually opened the turn, which is what makes repeated
      // syncs idempotent. Same predicate turn grouping uses.
      //
      // A tool round's results message is the same case: the parser streams
      // it at the index the server stores it at, and it does not start a turn.
      let lastUserMessageIndex = -1;
      for (let i = existingMessages.length - 1; i >= 0; i--) {
        const message = existingMessages[i];
        if (message.role === 'user' && !message.steering && !isToolResultMessage(message)) {
          lastUserMessageIndex = i;
          break;
        }
      }

      // If no user message found, just return the stream messages
      if (lastUserMessageIndex === -1) {
        return streamMessages;
      }

      // Keep all messages up to and including the last user message
      // Then append the streaming messages (replacing any partial assistant messages after the last user message)
      const preservedMessages = existingMessages.slice(0, lastUserMessageIndex + 1);
      return [...preservedMessages, ...streamMessages];
    });
  }

  /**
   * Load messages for a session from the API.
   * If messages already exist in the map, they won't be reloaded.
   *
   * @param sessionId - The session ID to load messages for
   * @returns Promise that resolves when messages are loaded
   */
  async loadMessagesForSession(sessionId: string): Promise<void> {
    // Check if messages already exist
    const existingMessages = this.messageMap()[sessionId];
    if (existingMessages && existingMessages().length > 0) {
      // Messages already loaded, skip API call
      return;
    }

    try {
      await this.fetchAndApplyMessages(sessionId, /* showLoading */ true);
    } catch (error) {
      console.error('Failed to load messages for session:', sessionId, error);
      throw error;
    }
  }

  /**
   * Force a re-fetch of a session's messages from the server, replacing the
   * in-memory copy with the authoritative persisted state.
   *
   * Unlike {@link loadMessagesForSession} this bypasses the
   * "already loaded" guard and does NOT flip the skeleton loading state, so
   * it can reconcile a live thread without a visible flash. It is used after
   * an interrupt resume (OAuth consent / tool approval): the resumed stream
   * carries only the `tool_result` + the final assistant text — Strands does
   * not replay the interrupted `tool_use` block — so the live parser can't
   * attach the result to the paused tool card. Re-reading persisted memory
   * (where the backend stored both the `tool_use` and its `tool_result`)
   * flips the card from "Running…" to its completed result.
   *
   * Best-effort: a failure leaves the live-streamed state untouched rather
   * than disrupting the UI.
   */
  async reloadMessagesForSession(sessionId: string): Promise<boolean> {
    try {
      await this.fetchAndApplyMessages(sessionId, /* showLoading */ false);
      return true;
    } catch (error) {
      console.error('Failed to reload messages for session:', sessionId, error);
      return false;
    }
  }

  /**
   * Seed the context meter's breakdown from persisted history. Only the
   * conversation's last assistant message counts: the backend stores the
   * breakdown on each turn's last message, so an older one would describe a
   * prompt that is no longer the latest — and a last turn without one (a
   * provider that can't attribute) must read "no breakdown", not an old one.
   * Never overwrites a breakdown a live stream already set.
   */
  private hydrateContextBreakdown(sessionId: string, messages: Message[]): void {
    if (this.chatStateService.contextBreakdownFor(sessionId)) return;
    const last = [...messages].reverse().find((m) => m.role === 'assistant');
    const breakdown = last?.metadata?.['contextBreakdown'] as ContextBreakdown | undefined;
    if (breakdown && Array.isArray(breakdown.partitions) && breakdown.partitions.length > 0) {
      this.chatStateService.seedContextBreakdown(sessionId, breakdown);
    }
  }

  /**
   * Fetch a session's messages + file metadata, reconstruct tool results and
   * file attachments, and replace the message map entry. Shared by the
   * initial load and the post-resume reconcile.
   */
  private async fetchAndApplyMessages(sessionId: string, showLoading: boolean): Promise<void> {
    if (showLoading) {
      this._isLoadingSession.set(sessionId);
    }

    try {
      // Fetch messages and file metadata in parallel
      const [messagesResponse, sessionFiles] = await Promise.all([
        this.sessionService.getMessages(sessionId),
        this.fetchSessionFiles(sessionId)
      ]);

      // Create a lookup map for files by filename
      const filesByName = new Map<string, FileMetadata>();
      for (const file of sessionFiles) {
        filesByName.set(file.filename, file);
      }

      // Process messages to match tool results and restore file attachments
      let processedMessages = matchToolResultsToToolUses(messagesResponse.messages);
      // Mid-turn steering rides inside the tool-result message, so a reload
      // hands back a user message of `[toolResult…, text]` whose text is still
      // wrapped in the tags the model reads. Unwrap it, drop the results
      // (already folded into their toolUse above) and mark it as steering so
      // turn grouping doesn't split the response it interrupted. Runs after
      // the fold and before file restoration, both of which key on shapes it
      // leaves intact. See docs/specs/mid-turn-steering.md.
      processedMessages = normalizeSteeringMessages(processedMessages);
      processedMessages = this.restoreFileAttachments(processedMessages, filesByName);

      // Update the message map with loaded messages
      this.messageMap.update(map => {
        const updated = { ...map };

        if (!updated[sessionId]) {
          updated[sessionId] = signal(processedMessages);
        } else {
          updated[sessionId].set(processedMessages);
        }

        return updated;
      });

      this.setArchiveServed(sessionId, messagesResponse.fromArchive === true);
      this.setHiddenCount(sessionId, messagesResponse.nextMessageIndex, processedMessages.length);

      // Hydrate OAuth consent service from any persisted pending interrupts
      // so a reload restores the consent prompt anchored to the right turn.
      // Anchor falls back to the most recent assistant message in history,
      // matching how the live SSE flow already attaches prompts. Authorization
      // URL is intentionally omitted — fresh URL is fetched lazily on Connect.
      this.hydratePendingInterrupts(sessionId, messagesResponse.pendingInterrupts, processedMessages);

      // The context meter's breakdown survives a reload on the last
      // assistant message's metadata; session metadata has no copy of it.
      this.hydrateContextBreakdown(sessionId, processedMessages);

      // MCP Apps (SEP-1865): re-seed the App registry from the persisted
      // resources the backend replays on this response. The inline
      // `ui_resource` event never re-streams, so without this the
      // `mcp-app-frame` falls back to a plain tool card after a refresh.
      // Only reached on a real fetch — `loadMessagesForSession` skips this
      // whole path once a conversation's messages are cached, which is why
      // McpAppStateService retains per conversation instead of resetting on
      // navigation. The seed is non-clobbering, so it can't undo a live
      // `recordLive` entry for the same invocation.
      this.mcpAppState.seedFromHydration(
        sessionId,
        messagesResponse.uiResources ?? [],
      );

      // Tool-batch summaries: same reasoning, same non-clobbering seed. The
      // `tool_group_summary` event is emitted once mid-turn and never
      // re-streams, so without this a refreshed conversation silently drops
      // every rail from the model's prose ("Found the Syllabus Acknowledgment
      // assignment in BIO 101") back to the client-side formatter
      // ("Listed 12 assignments"). Durations are deliberately not replayed —
      // see ToolInsightService.
      this.toolInsight.seedFromHydration(
        sessionId,
        messagesResponse.toolSummaries ?? [],
      );

      // Source-provenance verdicts: same contract again. The one that matters
      // is `quote_unsupported` — a warning the user saw live that silently
      // disappeared on reload would leave the answer looking clean.
      this.toolInsight.seedProvenanceFromHydration(
        sessionId,
        messagesResponse.sourceProvenance ?? [],
      );

      // Structured-extraction rows: the `document_extraction` event never
      // re-streams either, and a reloaded conversation without them would
      // show the model's prose summary of a table the user can no longer see.
      this.toolInsight.seedExtractionsFromHydration(
        sessionId,
        messagesResponse.extractions ?? [],
      );

      // Handoffs (spec §4.3): the rows this thread sent, and where this
      // conversation came from if a handoff started it. Neither re-streams.
      this.handoffState.hydrate(
        sessionId,
        messagesResponse.handoffs,
        messagesResponse.spawnedFrom,
      );
      // Cards sent back into this conversation (spec §4.8), for its composer.
      this.deliveryState.hydrate(sessionId, messagesResponse.deliveries);
      // Workflow runs (workflow-runs spec §9): an approved run's unstarted steps can be started
      // again from here after a reload.
      this.workflowRunState.hydrate(sessionId, messagesResponse.workflowRuns);
      // A standing thread's posts (chief-of-staff-thread.md §4.5): display rows that never stream.
      this.threadPosts.hydrate(sessionId, messagesResponse.threadPosts);
    } finally {
      if (showLoading) {
        this._isLoadingSession.set(null);
      }
    }
  }

  /**
   * Replay persisted pending interrupts into the matching service so the
   * inline prompt re-renders. Branches on `kind` (defaults to "oauth" for
   * legacy rows written before per-tool approval shipped). If the backend
   * recorded a triggering message id we use it directly; otherwise we
   * anchor to the most recent assistant message, mirroring the live-stream
   * behavior in stream-parser.service.ts.
   */
  /**
   * Re-render a clarifying-question picker from its persisted breadcrumb.
   *
   * The questions arrive as a JSON string (DynamoDB would otherwise coerce
   * numbers nested inside them), so this is the one place in the SPA that
   * parses untrusted stored JSON back into questions. Both failure modes —
   * unparseable text and a parsed payload that is not renderable — drop the
   * prompt rather than render a broken one: a picker with no options is a
   * dead end the user cannot answer or dismiss, whereas a missing picker
   * leaves them able to retype their request.
   */
  private hydrateUserQuestion(
    sessionId: string,
    interrupt: PendingInterrupt,
    messageId: string | undefined,
  ): void {
    let parsed: unknown;
    try {
      parsed = JSON.parse(interrupt.questions ?? '');
    } catch {
      console.warn(
        'Skipping user_question interrupt with unparseable questions',
        interrupt.interruptId,
      );
      return;
    }

    if (!validateUserQuestions(parsed)) {
      console.warn(
        'Skipping user_question interrupt with unrenderable questions',
        interrupt.interruptId,
      );
      return;
    }

    this.userQuestionService.requestAnswers({
      interruptId: interrupt.interruptId,
      toolUseId: interrupt.toolUseId ?? '',
      questions: parsed,
      messageId,
      sessionId,
    });
  }

  /**
   * Re-render an MCP server's form from its persisted breadcrumb.
   *
   * The breadcrumb's `elicitation` is the live event's payload JSON-encoded,
   * so it goes through the same validator as the stream: a form that would
   * not render live does not render on reload either. The breadcrumb's own
   * interrupt id wins over the one inside the payload, because it is the id
   * the resume guard knows.
   */
  private hydrateMcpElicitation(
    sessionId: string,
    interrupt: PendingInterrupt,
    messageId: string | undefined,
  ): void {
    let parsed: unknown;
    try {
      parsed = JSON.parse(interrupt.elicitation ?? '');
    } catch {
      console.warn('Skipping mcp_elicitation interrupt with unparseable form', interrupt.interruptId);
      return;
    }
    if (!validateMcpElicitationRequiredEvent(parsed)) {
      console.warn('Skipping mcp_elicitation interrupt with unrenderable form', interrupt.interruptId);
      return;
    }
    this.mcpElicitationService.requestInput({
      interruptId: interrupt.interruptId,
      toolUseId: interrupt.toolUseId ?? parsed.toolUseId,
      toolName: parsed.toolName,
      serverName: parsed.serverName,
      message: parsed.message,
      fields: parsed.fields,
      messageId,
      sessionId,
    });
  }

  private hydratePendingInterrupts(
    sessionId: string,
    interrupts: PendingInterrupt[] | undefined,
    messages: Message[],
  ): void {
    if (!interrupts || interrupts.length === 0) {
      return;
    }
    let lastAssistantId: string | undefined;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === 'assistant') {
        lastAssistantId = messages[i].id;
        break;
      }
    }
    for (const interrupt of interrupts) {
      const messageId = interrupt.triggeringMessageId ?? lastAssistantId;
      const kind = interrupt.kind ?? 'oauth';

      if (kind === 'user_question') {
        this.hydrateUserQuestion(sessionId, interrupt, messageId);
        continue;
      }

      if (kind === 'mcp_elicitation') {
        this.hydrateMcpElicitation(sessionId, interrupt, messageId);
        continue;
      }

      if (kind === 'tool_approval') {
        if (!interrupt.toolName) {
          console.warn(
            'Skipping tool_approval interrupt with no toolName',
            interrupt.interruptId,
          );
          continue;
        }
        this.toolApprovalService.requestApproval({
          interruptId: interrupt.interruptId,
          toolUseId: interrupt.toolUseId ?? '',
          toolName: interrupt.toolName,
          toolInput: interrupt.toolInput ?? undefined,
          message: interrupt.message ?? '',
          messageId,
          sessionId,
        });
        continue;
      }

      // OAuth (default for legacy rows without `kind`)
      if (!interrupt.providerId) {
        console.warn(
          'Skipping oauth interrupt with no providerId',
          interrupt.interruptId,
        );
        continue;
      }
      this.oauthConsentService.requestConsent(
        interrupt.providerId,
        undefined, // URL is fetched lazily on Connect — stored URLs go stale
        interrupt.interruptId,
        messageId,
        sessionId,
      );
    }
  }

  /**
   * Fetch file metadata for a session from the backend.
   * Returns empty array on error to allow graceful degradation.
   */
  private async fetchSessionFiles(sessionId: string): Promise<FileMetadata[]> {
    try {
      return await this.fileUploadService.listSessionFiles(sessionId);
    } catch (error) {
      console.warn('Failed to fetch session files, file attachments will not be displayed:', error);
      return [];
    }
  }

  /**
   * Restore file attachment blocks in user messages.
   * Parses the [Attached files: ...] marker in text and creates fileAttachment blocks.
   */
  private restoreFileAttachments(
    messages: Message[],
    filesByName: Map<string, FileMetadata>
  ): Message[] {
    return messages.map(message => {
      if (message.role !== 'user') {
        return message;
      }

      // Process each content block
      const newContent: ContentBlock[] = [];
      const fileAttachmentBlocks: ContentBlock[] = [];
      const folderAttachmentBlocks: ContentBlock[] = [];

      for (const rawBlock of message.content) {
        let block = rawBlock;
        // A folder's manifest sits in the stored text, ahead of the files
        // marker; read it back as a chip and take it out of the text.
        if (block.type === 'text' && block.text && block.text.includes('<folder ')) {
          const parsed = parseFolderManifests(block.text);
          for (const folder of parsed.folders) {
            folderAttachmentBlocks.push({ type: 'folderAttachment', folderAttachment: folder });
          }
          block = { ...block, text: parsed.text };
          if (!parsed.text) continue;
        }
        if (block.type === 'text' && block.text) {
          // Check for attached files marker
          const match = block.text.match(ATTACHED_FILES_PATTERN);
          if (match) {
            // Extract filenames and create file attachment blocks
            const fileNames = match[1].split(', ').map(name => name.trim());
            for (const filename of fileNames) {
              const fileMeta = filesByName.get(filename);
              if (fileMeta) {
                fileAttachmentBlocks.push({
                  type: 'fileAttachment',
                  fileAttachment: {
                    uploadId: fileMeta.uploadId,
                    filename: fileMeta.filename,
                    mimeType: fileMeta.mimeType,
                    sizeBytes: fileMeta.sizeBytes
                  }
                });
              }
            }

            // Remove the marker from the text
            const cleanText = block.text.replace(ATTACHED_FILES_PATTERN, '');
            if (cleanText.trim()) {
              newContent.push({ type: 'text', text: cleanText });
            }
          } else {
            newContent.push(block);
          }
        } else {
          newContent.push(block);
        }
      }

      // Return message with file attachments first, then folders, then other content
      if (fileAttachmentBlocks.length > 0 || folderAttachmentBlocks.length > 0) {
        return {
          ...message,
          content: [...fileAttachmentBlocks, ...folderAttachmentBlocks, ...newContent]
        };
      }

      return message;
    });
  }

  /**
   * Clear all data for a session, including any in-flight stream sync and
   * its parser state.
   */
  clearSession(sessionId: string): void {
    this.endStreaming(sessionId);
    this.streamParser.clearSession(sessionId);
    this.messageMap.update(map => {
      const { [sessionId]: _, ...rest } = map;
      return rest;
    });
    this.setArchiveServed(sessionId, false);
    this.hiddenCounts.delete(sessionId);
  }

  private setArchiveServed(sessionId: string, served: boolean): void {
    if (this.archiveServedSessions().has(sessionId) === served) {
      return;
    }
    this.archiveServedSessions.update(set => {
      const next = new Set(set);
      if (served) {
        next.add(sessionId);
      } else {
        next.delete(sessionId);
      }
      return next;
    });
  }

}
