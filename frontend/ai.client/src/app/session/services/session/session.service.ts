import { DeliveryView, HandoffView, SpawnedFrom } from '../handoff/handoff.models';
import { inject, Injectable, signal, WritableSignal, resource, computed, effect, untracked } from '@angular/core';
import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { ConfigService } from '../../../services/config.service';
import { SessionService as BffSessionService } from '../../../auth/session.service';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { SessionMetadata, SessionPreferences, UpdateSessionMetadataRequest } from '../models/session-metadata.model';
import { Message } from '../models/message.model';
import { SessionAffinityService } from './session-affinity.service';
import type { UiResourceEvent, SourceProvenanceClaim } from '../../../shared/utils/stream-parser';

/**
 * Sessions the sidebar asks for at a time: the first load, and each page
 * fetched as the user scrolls toward the end of the list. A little more than
 * a tall window shows, so the first screen is full without front-loading a
 * user's whole history.
 */
export const SIDEBAR_PAGE_SIZE = 30;

/** `GET /sessions` rejects a `limit` above this (`le=1000` on the route). */
const MAX_SESSIONS_LIMIT = 1000;

/**
 * Query parameters for listing sessions.
 */
export interface ListSessionsParams {
  /** Maximum number of sessions to return (optional, no limit if not specified, max: 1000) */
  limit?: number;
  /** Pagination token for retrieving the next page of results */
  next_token?: string | null;
}

/**
 * Response model for listing sessions with pagination support.
 * 
 * Matches the SessionsListResponse model from the Python API.
 */
export interface SessionsListResponse {
  /** List of sessions for the user */
  sessions: SessionMetadata[];
  /** Pagination token for retrieving the next page of results */
  nextToken: string | null;
  /** The user's pinned conversations, most recently pinned first. First page only. */
  pinned?: SessionMetadata[];
}

/**
 * Pending OAuth consent interrupt that paused an agent turn for this session.
 *
 * Returned from `GET /sessions/{id}/messages` so the frontend can rediscover
 * pending consents after a browser refresh. `authorization_url` is intentionally
 * absent — those expire quickly; the frontend re-fetches on Connect.
 */
export interface PendingInterrupt {
  /** Strands interrupt id used to resume the paused turn */
  interruptId: string;
  /**
   * Discriminator: which variant this interrupt represents. Older rows
   * written before per-tool approval shipped omit this — backend defaults
   * to "oauth" on read.
   */
  kind?: 'oauth' | 'tool_approval' | 'user_question' | 'browser_login' | 'mcp_elicitation';
  /** Id of the assistant message whose tool call triggered this interrupt, if known */
  triggeringMessageId?: string | null;
  /** ISO 8601 timestamp when the interrupt was recorded */
  createdAt: string;
  /** (oauth) Connector providerId needing consent */
  providerId?: string | null;
  /** (tool_approval) Strands tool-use id of the paused call */
  toolUseId?: string | null;
  /** (tool_approval) MCP-server-exposed tool name */
  toolName?: string | null;
  /** (tool_approval) JSON-encoded tool input arguments */
  toolInput?: string | null;
  /** (tool_approval) Message to display in the approval prompt */
  message?: string | null;
  /**
   * (user_question) JSON-encoded list of questions to re-render.
   *
   * A string rather than a structured field for the same reason `toolInput`
   * is: DynamoDB coerces numbers inside nested objects to Decimal on the way
   * out, so the backend stores the payload pre-serialized and the client
   * parses it back. Validate with `validateUserQuestions` after parsing —
   * never trust it to be renderable.
   */
  questions?: string | null;
  /**
   * (mcp_elicitation) JSON-encoded `mcp_elicitation_required` payload: the
   * server's message and normalised fields, never the user's answer. Validate
   * with `validateMcpElicitationRequiredEvent` after parsing.
   */
  elicitation?: string | null;
}

/**
 * Response model for listing messages with pagination support.
 *
 * Matches the MessagesListResponse model from the Python API.
 */
/** What `POST /sessions/{id}/fork` answers. */
export interface SessionForkResult {
  sessionId: string;
  title: string;
  /** The forked-from message's text as the user typed it, for the new composer. */
  prefillText: string;
  /** The conversation this family of forks started from; see SessionAffinityService. */
  rootSessionId: string;
}

/** What `POST /sessions/{id}/rewind` answers. */
export interface SessionRewindResult {
  /** The index the next stored message takes; ids are never reused. */
  nextMessageIndex: number;
  /** The rewound message's text as the user typed it, for the composer. */
  prefillText: string;
  /** The visible messages the rewind hid, oldest first. */
  rewoundMessageIds: string[];
  epoch: number;
}

export interface MessagesListResponse {
  /** List of messages in the session */
  messages: Message[];
  /**
   * The index the next stored message will take. Larger than the number of
   * messages once a rewind has hidden some, because ids are positional and
   * never reused. Present only while the backend's rewind flag is on.
   */
  nextMessageIndex?: number;
  /** Pagination token for retrieving the next page of results */
  nextToken: string | null;
  /** OAuth consent interrupts that paused agent turns and are awaiting user action */
  pendingInterrupts?: PendingInterrupt[];
  /**
   * Persisted MCP App UI resources (SEP-1865), each shaped like the inline
   * `ui_resource` SSE event. Replayed on load to re-seed McpAppStateService
   * so the `mcp-app-frame` survives a refresh. Present only on the first page.
   */
  uiResources?: UiResourceEvent[];
  /**
   * Persisted model-generated tool-batch summaries, each shaped like the live
   * `tool_group_summary` SSE event. Replayed on load to re-seed
   * ToolInsightService so a reloaded conversation keeps the prose line the
   * user saw live instead of downgrading to the deterministic formatter.
   * Present only on the first page.
   */
  toolSummaries?: { batchId?: string; toolUseIds?: string[]; summary?: string }[];
  /**
   * Persisted source-provenance verdicts, each shaped like the live
   * `source_provenance` SSE event. Replayed on load because that event never
   * re-streams: without it a reloaded conversation shows cited values with no
   * provenance, and a `quote_unsupported` that vanishes on refresh reads as a
   * clean answer. Present only on the first page.
   */
  sourceProvenance?: { toolUseId?: string; claims?: SourceProvenanceClaim[] }[];
  /**
   * Persisted structured-extraction runs, one per document, each shaped like
   * the live `document_extraction` SSE event plus `quotesOmitted` when the
   * stored row dropped its quotes. Raw on purpose: ToolInsightService
   * validates each row through the same normalizer as the live event.
   * Present only on the first page.
   */
  extractions?: unknown[];
  /**
   * Handoffs sent from this conversation (handoffs spec §4.3), each shaped like
   * `GET /sessions/{id}/handoffs/{handoffId}`. Rendered as handoff rows after their
   * `sourceMessageIndex`. Present only on the first page, and empty while the backend
   * flag is off.
   */
  handoffs?: HandoffView[];
  /** Set when this conversation was started by a handoff: where its context came from. */
  spawnedFrom?: SpawnedFrom;
  /**
   * Cards waiting on this conversation's composer (handoffs spec §4.8), oldest first: results
   * sent back from another of the user's conversations. The next send carries them. An attached
   * card isn't listed; its block is in the user message it went with. First page only.
   */
  deliveries?: DeliveryView[];
  /**
   * Workflow runs started from this conversation (workflow-runs spec §9), oldest first, each shaped
   * like `GET /sessions/{id}/workflow-runs/{runId}`. Validated by `WorkflowRunStateService`. First
   * page only; empty while the backend flag is off.
   */
  workflowRuns?: unknown[];
  /**
   * A standing thread's posts in this session (chief-of-staff-thread.md §4.5), oldest first. Raw:
   * `ThreadPostsStateService` validates them. First page only; empty while the backend flag is off.
   */
  threadPosts?: unknown[];
  /**
   * True when Memory's events for this session have expired and these
   * messages are the conversation archive's text-only copy. The agent cannot
   * restore from the archive, and a new turn would overwrite the archived
   * first turn, so the session is offered read-only. Absent on older servers.
   */
  fromArchive?: boolean;
}

/**
 * Query parameters for getting messages for a session.
 */
export interface GetMessagesParams {
  /** Maximum number of messages to return (optional, no limit if not specified, max: 1000) */
  limit?: number;
  /** Pagination token for retrieving the next page of results */
  next_token?: string | null;
}

/**
 * Request model for bulk deleting sessions.
 */
export interface BulkDeleteSessionsRequest {
  /** List of session IDs to delete (max 20) */
  sessionIds: string[];
}

/**
 * Result for a single session in bulk delete operation.
 */
export interface BulkDeleteSessionResult {
  /** Session identifier */
  sessionId: string;
  /** Whether deletion was successful */
  success: boolean;
  /** Error message if deletion failed */
  error?: string;
}

/**
 * Response model for bulk delete sessions operation.
 */
export interface BulkDeleteSessionsResponse {
  /** Number of sessions successfully deleted */
  deletedCount: number;
  /** Number of sessions that failed to delete */
  failedCount: number;
  /** Individual results for each session */
  results: BulkDeleteSessionResult[];
}

@Injectable({
  providedIn: 'root'
})
export class SessionService {
  private http = inject(HttpClient);
  private affinity = inject(SessionAffinityService);
  private bffSession = inject(BffSessionService);
  private config = inject(ConfigService);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/sessions`);

  /**
   * Signal representing the current active session.
   * Initialized with default values to indicate no session is currently selected.
   */
  currentSession: WritableSignal<SessionMetadata> = signal<SessionMetadata>({
    sessionId: '',
    userId: '',
    title: '',
    status: 'active',
    createdAt: '',
    lastMessageAt: '',
    messageCount: 0
  });

  /**
   * Computed signal that returns true if a session is currently selected.
   * A session is considered selected if it has a non-empty sessionId.
   */
  readonly hasCurrentSession = computed(() => {
    return this.currentSession().sessionId !== '';
  });

  /**
   * How many sessions the sidebar holds from the API — one page to start,
   * growing by a page each time `loadMoreSessions` appends one.
   *
   * Every reload re-fetches this whole window in one request rather than
   * just the first page. Reloads happen constantly (new session, delete,
   * rename, tab focus, mark unread), and a first-page-only refetch would
   * drop rows: a new session pushes page one's last row down past the page
   * boundary, where the pages already appended below it — cut from the old
   * cursor — do not have it either.
   */
  private sessionsWindow = signal(SIDEBAR_PAGE_SIZE);

  /** A scroll-triggered page is in flight. */
  readonly isLoadingMoreSessions = signal(false);

  /**
   * The last scroll-triggered page failed. Stops the sidebar re-requesting it
   * in a loop while the sentinel stays on screen; cleared by the next attempt.
   */
  readonly loadMoreSessionsError = signal(false);

  /**
   * Signal to control when the sessions resource should load.
   * Set to true when the user is authenticated or authentication is disabled.
   * This prevents the resource from loading before authentication is ready.
   */
  private sessionsRequest = signal<boolean>(false);

  /**
   * Signal to hold the local sessions cache.
   * This allows us to optimistically update the UI without refetching from the API.
   */
  private localSessionsCache = signal<SessionMetadata[]>([]);

  /**
   * Optimistic read-watermark: sessionId → the `lastMessageAt` the user has
   * locally acknowledged as read. Suppresses the server-driven `unread` dot
   * the instant a session is opened, before `POST /read` round-trips and the
   * next list refetch reflects `unread=false`. Keyed by `lastMessageAt` (not a
   * bare id) so a *later* scheduled run — which advances `lastMessageAt` —
   * correctly re-surfaces the dot instead of being permanently suppressed.
   */
  private readonly readWatermarks = signal<ReadonlyMap<string, string>>(new Map());

  /**
   * Signal for the session ID used by the session metadata resource.
   * Update this signal to trigger a refetch with new session ID.
   * Set to null to disable the resource.
   */
  private sessionMetadataId = signal<string | null>(null);

  /**
   * Set of session IDs that are known to be new (not yet saved to backend).
   * Used to skip unnecessary metadata fetches for brand new sessions.
   */
  private newSessionIds = new Set<string>();

  /**
   * Sessions started in this tab whose server row has not been read back yet.
   * Their cache row is written before the backend binds the session to an agent
   * or a project, and `currentSession` is that row (the metadata resource skips
   * new sessions). The `session_title` event takes a session out of
   * `newSessionIds` without fetching anything, so without this nothing reads the
   * server's `preferences` before a reload or a list refetch.
   */
  private unreadServerRowIds = new Set<string>();

  /**
   * Reactive resource for fetching sessions.
   *
   * The loader runs untracked, so nothing it reads triggers a fetch — loads
   * happen through `reload()` (see `enableSessionsLoading` and `refreshSessions`).
   * Each load fetches the sidebar's current window (`sessionsWindow`); further
   * pages are appended by `loadMoreSessions`.
   * Provides reactive signals for data, loading state, and errors.
   *
   * The resource ensures the user is authenticated before making the HTTP request.
   * If the token is expired, it will attempt to refresh it automatically.
   *
   * The resource will not load until `enableSessionsLoading()` is called, which should be done
   * after authentication is ready or when authentication is disabled.
   *
   * Returns SessionsListResponse which includes both the sessions array and pagination token.
   *
   * Benefits of Angular's resource API:
   * - Automatic refetch when tracked signals change
   * - Built-in request cancellation if loader is called again before completion
   * - Seamless integration with Angular's reactivity system
   *
   * @example
   * ```typescript
   * // Enable loading (typically done after authentication)
   * sessionService.enableSessionsLoading();
   *
   * // Access data (may be undefined initially)
   * const response = sessionService.sessionsResource.value();
   * const sessions = response?.sessions;
   * const nextToken = response?.next_token;
   *
   * // Check loading state
   * const isLoading = sessionService.sessionsResource.isPending();
   *
   * // Handle errors
   * const error = sessionService.sessionsResource.error();
   *
   * // Append the next page
   * await sessionService.loadMoreSessions();
   *
   * // Manually refetch
   * sessionService.sessionsResource.reload();
   * ```
   */
  readonly sessionsResource = resource({
    loader: async () => {
      // Don't load until explicitly enabled
      if (!this.sessionsRequest()) {
        return null;
      }

      // Fetch sessions from API (without merging cache here)
      return this.getSessions({ limit: Math.min(this.sessionsWindow(), MAX_SESSIONS_LIMIT) });
    }
  });

  /**
   * Computed signal that merges API sessions with local cache.
   * This automatically updates whenever either the resource data or local cache changes.
   */
  readonly mergedSessionsResource = computed(() => {
    const apiResponse = this.sessionsResource.value();
    const localCache = this.localSessionsCache();

    if (!apiResponse) {
      // Resource hasn't loaded yet or is disabled, return cached sessions only
      return {
        sessions: localCache,
        nextToken: null,
        pinned: undefined,
      };
    }

    // Merge local cache with API data
    const mergedSessions = this.mergeSessions(localCache, apiResponse.sessions);

    return {
      ...apiResponse,
      sessions: mergedSessions
    };
  });

  /**
   * Enables the sessions resource to start loading.
   * This should be called after authentication is ready or when authentication is disabled.
   * Once enabled, the resource will automatically fetch sessions and refetch when signals change.
   *
   * @example
   * ```typescript
   * // In a component or guard after user logs in
   * sessionService.enableSessionsLoading();
   * ```
   */
  enableSessionsLoading(): void {
    const wasDisabled = !this.sessionsRequest();
    this.sessionsRequest.set(true);

    // If we're transitioning from disabled to enabled, trigger a reload
    // This ensures the resource fetches data immediately after authentication
    if (wasDisabled) {
      this.sessionsResource.reload();
    }
  }

  /**
   * Disables the sessions resource from loading.
   * Useful when the user logs out or when you want to prevent unnecessary API calls.
   */
  disableSessionsLoading(): void {
    this.sessionsRequest.set(false);
    // The next user to sign in starts from one page, not this one's scroll depth.
    this.sessionsWindow.set(SIDEBAR_PAGE_SIZE);
    this.loadMoreSessionsError.set(false);
    this.pinOverrides.set(new Map());
  }

  /**
   * Optimistic pin state: sessionId → `pinnedAt` (pinned) or `null` (unpinned),
   * applied over the server's `pinned` list so the sidebar moves a row the
   * instant Pin/Unpin is clicked. An entry is dropped once a list response
   * agrees with it, or rolled back if the request fails.
   */
  private readonly pinOverrides = signal<ReadonlyMap<string, string | null>>(new Map());

  /**
   * The user's pinned conversations, most recently pinned first: the server's
   * list with optimistic pins/unpins applied. Rows come from the main list when
   * it has them, so a rename or local-cache update shows up here too.
   */
  readonly pinnedSessions = computed<SessionMetadata[]>(() => {
    const merged = this.mergedSessionsResource();
    const overrides = this.pinOverrides();
    const byId = new Map(merged.sessions.map(s => [s.sessionId, s]));
    const pinned = new Map<string, SessionMetadata>();

    for (const session of merged.pinned ?? []) {
      const override = overrides.get(session.sessionId);
      if (override === null) continue;
      pinned.set(session.sessionId, {
        ...(byId.get(session.sessionId) ?? session),
        pinnedAt: override ?? session.pinnedAt,
      });
    }
    for (const [sessionId, pinnedAt] of overrides) {
      const session = byId.get(sessionId);
      if (pinnedAt === null || pinned.has(sessionId) || !session) continue;
      pinned.set(sessionId, { ...session, pinnedAt });
    }

    return [...pinned.values()].sort((a, b) => (b.pinnedAt ?? '').localeCompare(a.pinnedAt ?? ''));
  });

  readonly pinnedSessionIds = computed(() => new Set(this.pinnedSessions().map(s => s.sessionId)));

  /** Drop optimistic pin entries once the server's list reflects them. */
  private readonly reconcilePinOverrides = effect(() => {
    const response = this.sessionsResource.hasValue() ? this.sessionsResource.value() : null;
    if (!response?.pinned) return;
    untracked(() => {
      const overrides = this.pinOverrides();
      if (overrides.size === 0) return;
      const serverIds = new Set(response.pinned!.map(s => s.sessionId));
      const next = new Map(overrides);
      for (const [sessionId, pinnedAt] of overrides) {
        if (serverIds.has(sessionId) === (pinnedAt !== null)) next.delete(sessionId);
      }
      if (next.size !== overrides.size) this.pinOverrides.set(next);
    });
  });

  /**
   * Pins or unpins a conversation. Updates the sidebar immediately, then
   * `PUT`/`DELETE /sessions/{id}/pin`; on failure the optimistic change is
   * rolled back and the error rethrown so the caller can tell the user.
   */
  async setSessionPinned(sessionId: string, pinned: boolean): Promise<void> {
    const previous = this.pinOverrides();
    this.pinOverrides.set(new Map(previous).set(sessionId, pinned ? new Date().toISOString() : null));

    try {
      const url = `${this.baseUrl()}/${sessionId}/pin`;
      await firstValueFrom(pinned ? this.http.put<void>(url, {}) : this.http.delete<void>(url));
      this.refreshSessions();
    } catch (error) {
      this.pinOverrides.update(current => {
        const next = new Map(current);
        if (previous.has(sessionId)) next.set(sessionId, previous.get(sessionId)!);
        else next.delete(sessionId);
        return next;
      });
      throw error;
    }
  }

  /**
   * Appends the next page of sessions to the sidebar list.
   *
   * No-op while a load or reload is running, while another page is in
   * flight, or once the list is exhausted. A page that lands after a reload
   * has started is dropped: writing it would abort that reload (`set()`
   * cancels the in-progress load), and it was cut from a cursor the reload is
   * about to replace. The caller asks again once the reload settles.
   */
  async loadMoreSessions(): Promise<void> {
    if (this.isLoadingMoreSessions() || this.sessionsResource.isLoading()) return;
    const token = this.sessionsResource.hasValue() ? this.sessionsResource.value()?.nextToken : null;
    if (!token) return;

    this.isLoadingMoreSessions.set(true);
    this.loadMoreSessionsError.set(false);
    try {
      const page = await this.getSessions({ limit: SIDEBAR_PAGE_SIZE, next_token: token });

      const latest = this.sessionsResource.hasValue() ? this.sessionsResource.value() : null;
      if (this.sessionsResource.isLoading() || !latest || latest.nextToken !== token) return;

      const seen = new Set(latest.sessions.map(s => s.sessionId));
      const sessions = [...latest.sessions, ...page.sessions.filter(s => !seen.has(s.sessionId))];
      this.sessionsResource.set({ ...latest, sessions, nextToken: page.nextToken });
      this.sessionsWindow.set(Math.max(SIDEBAR_PAGE_SIZE, sessions.length));
    } catch (error) {
      console.error('Failed to load more sessions:', error);
      this.loadMoreSessionsError.set(true);
    } finally {
      this.isLoadingMoreSessions.set(false);
    }
  }

  /**
   * Reactive resource for fetching session metadata.
   * 
   * This resource automatically refetches when `sessionMetadataId` signal changes.
   * Set the session ID using `setSessionMetadataId()` to fetch metadata for a specific session.
   * Set to null to disable the resource.
   * 
   * The resource ensures the user is authenticated before making the HTTP request.
   * 
   * @example
   * ```typescript
   * // Fetch metadata for a session
   * sessionService.setSessionMetadataId('session-id-123');
   * 
   * // Access data
   * const metadata = sessionService.sessionMetadataResource.value();
   * 
   * // Check loading state
   * const isLoading = sessionService.sessionMetadataResource.isPending();
   * 
   * // Manually refetch
   * sessionService.sessionMetadataResource.refetch();
   * 
   * // Disable resource
   * sessionService.setSessionMetadataId(null);
   * ```
   */
  readonly sessionMetadataResource = resource({
    loader: async () => {
      // Reading this signal inside the loader makes the resource reactive to its changes
      // Angular's resource API automatically tracks signal dependencies
      const sessionId = this.sessionMetadataId();

      // If no session ID, return null
      if (!sessionId) {
        return null;
      }

      // Skip API call for new sessions that haven't been saved yet
      if (this.newSessionIds.has(sessionId)) {
        return null;
      }

      // Ensure user is authenticated before making the request
      return this.getSessionMetadata(sessionId);
    }
  });

  /**
   * Sets the session ID for the metadata resource.
   * This will automatically trigger a refetch of the resource.
   * Set to null to disable the resource.
   *
   * @param sessionId - Session ID to fetch metadata for, or null to disable
   */
  setSessionMetadataId(sessionId: string | null): void {
    this.sessionMetadataId.set(sessionId);
  }

  /**
   * Checks if a session is new (not yet saved to backend).
   *
   * @param sessionId - The session ID to check
   * @returns true if the session is new, false otherwise
   */
  isNewSession(sessionId: string): boolean {
    return this.newSessionIds.has(sessionId);
  }

  /**
   * Whether a session started in this tab is still shown from its optimistic
   * row, i.e. `adoptServerPreferences` has not run for it yet.
   */
  awaitsServerRow(sessionId: string): boolean {
    return this.unreadServerRowIds.has(sessionId);
  }

  /**
   * Fills a session started in this tab with the preferences the backend bound
   * on its first turn (its agent, its project), on both the list cache row and
   * `currentSession`. That is what groups a project conversation under its
   * project and offers "Project members" sharing without a reload.
   *
   * Keys this tab already holds win: they were written here after the row was
   * created and may be newer than the read.
   */
  adoptServerPreferences(sessionId: string, preferences: SessionPreferences | undefined): void {
    this.unreadServerRowIds.delete(sessionId);
    if (!preferences) return;

    const fill = (session: SessionMetadata): SessionMetadata => ({
      ...session,
      preferences: { ...preferences, ...session.preferences },
    });
    this.localSessionsCache.update(sessions =>
      sessions.map(session => (session.sessionId === sessionId ? fill(session) : session))
    );
    if (this.currentSession().sessionId === sessionId) {
      this.currentSession.update(fill);
    }
  }

  /**
   * Fetches a list of sessions from the Python API with pagination support.
   * 
   * @param params - Optional query parameters for pagination
   * @returns Promise resolving to SessionsListResponse with sessions and pagination token
   * @throws Error if the API request fails
   * 
   * @example
   * ```typescript
   * // Get first page of sessions
   * const response = await sessionService.getSessions({ limit: 20 });
   * 
   * // Get next page
   * const nextPage = await sessionService.getSessions({
   *   limit: 20,
   *   next_token: response.nextToken
   * });
   * ```
   */
  async getSessions(params?: ListSessionsParams): Promise<SessionsListResponse> {
    let httpParams = new HttpParams();
    
    if (params?.limit !== undefined) {
      httpParams = httpParams.set('limit', params.limit.toString());
    }
    
    if (params?.next_token) {
      httpParams = httpParams.set('next_token', params.next_token);
    }

    try {
      const response = await firstValueFrom(
        this.http.get<SessionsListResponse>(
          this.baseUrl(),
          { params: httpParams }
        )
      );

      return response;
    } catch (error) {
      throw error;
    }
  }

  /**
   * Fetches messages for a specific session from the Python API.
   * 
   * @param sessionId - UUID of the session
   * @param params - Optional query parameters for pagination
   * @returns Promise resolving to MessagesListResponse with messages and pagination token
   * @throws Error if the API request fails
   * 
   * @example
   * ```typescript
   * // Get first page of messages
   * const response = await sessionService.getMessages(
   *   '8e70ae89-93af-4db7-ba60-f13ea201f4cd',
   *   { limit: 20 }
   * );
   * 
   * // Get next page
   * const nextPage = await sessionService.getMessages(
   *   '8e70ae89-93af-4db7-ba60-f13ea201f4cd',
   *   { limit: 20, next_token: response.nextToken }
   * );
   * ```
   */
  async getMessages(sessionId: string, params?: GetMessagesParams): Promise<MessagesListResponse> {
    let httpParams = new HttpParams();

    if (params?.limit !== undefined) {
      httpParams = httpParams.set('limit', params.limit.toString());
    }

    if (params?.next_token) {
      httpParams = httpParams.set('next_token', params.next_token);
    }

    try {
      const response = await firstValueFrom(
        this.http.get<MessagesListResponse>(
          `${this.baseUrl()}/${sessionId}/messages`,
          { params: httpParams }
        )
      );

      return response;
    } catch (error) {
      throw error;
    }
  }

  /**
   * Dismiss a persisted OAuth pending interrupt for a session. Idempotent —
   * the backend returns 204 even if the entry is already gone.
   */
  async dismissPendingInterrupt(sessionId: string, interruptId: string): Promise<void> {
    // The interrupt id contains a colon (e.g. ``oauth:google-calendar``);
    // encode it so it survives URL parsing on the path.
    const encoded = encodeURIComponent(interruptId);
    await firstValueFrom(
      this.http.delete<void>(`${this.baseUrl()}/${sessionId}/pending-interrupts/${encoded}`),
    );
  }

  /**
   * Queue a follow-up for injection into the turn streaming right now.
   *
   * Mid-turn steering (docs/specs/mid-turn-steering.md). Resolves `true` when
   * the backend armed the entry against a live turn, `false` when there was
   * nothing to steer — the turn ended between the user typing and this
   * landing, or the feature is off in this environment. `false` is not an
   * error condition: the caller leaves the entry queued and the composer's
   * existing end-of-turn flush sends it as a normal turn.
   */
  async steerRunningTurn(
    sessionId: string,
    entryId: string,
    text: string,
  ): Promise<boolean> {
    const response = await firstValueFrom(
      this.http.post<{ queued: boolean; entryId: string }>(
        `${this.baseUrl()}/${sessionId}/steer`,
        { text, entryId },
      ),
    );
    return response?.queued === true;
  }

  /**
   * Rewind the conversation to just before one of the user's messages
   * (docs/specs/conversation-rewind-and-fork.md §4). The message and
   * everything after it are hidden server-side; nothing is deleted. Rejects
   * with the HTTP error for a refusal (409 while a turn streams, or for a
   * message the compaction summary covers), whose `detail` is user-readable.
   */
  async rewindSession(sessionId: string, messageId: string): Promise<SessionRewindResult> {
    return firstValueFrom(
      this.http.post<SessionRewindResult>(
        `${this.baseUrl()}/${sessionId}/rewind`,
        { messageId },
        // The caller explains a refusal in its own words, from the detail.
        { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) },
      ),
    );
  }

  /**
   * Start a new conversation from everything before one of the user's
   * messages (rewind/fork spec §7). The parent is untouched. Rejects with the
   * HTTP error for a refusal, whose `detail` is user-readable.
   */
  async forkSession(sessionId: string, messageId: string): Promise<SessionForkResult> {
    const result = await firstValueFrom(
      this.http.post<SessionForkResult>(
        `${this.baseUrl()}/${sessionId}/fork`,
        { messageId },
        { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) },
      ),
    );
    this.affinity.record(result.sessionId, result.rootSessionId);
    return result;
  }

  /**
   * Withdraw a queued follow-up the user removed from the composer.
   * Idempotent — the backend returns 204 whether or not the entry is still
   * there, because the user's intent is satisfied either way.
   */
  async withdrawSteer(sessionId: string, entryId: string): Promise<void> {
    await firstValueFrom(
      this.http.delete<void>(
        `${this.baseUrl()}/${sessionId}/steer/${encodeURIComponent(entryId)}`,
      ),
    );
  }

  /**
   * Fetches metadata for a specific session from the Python API.
   * 
   * @param sessionId - UUID of the session
   * @param options.quiet - Skip the global error toast. For best-effort
   *   background reads whose caller already tolerates failure. A first turn
   *   refused before the session row exists (model access) leaves no row, so
   *   the post-stream title fallback 404s there by design.
   * @returns Promise resolving to SessionMetadata object
   * @throws Error if the API request fails
   * 
   * @example
   * ```typescript
   * const metadata = await sessionService.getSessionMetadata(
   *   '8e70ae89-93af-4db7-ba60-f13ea201f4cd'
   * );
   * ```
   */
  async getSessionMetadata(
    sessionId: string,
    options: { quiet?: boolean } = {},
  ): Promise<SessionMetadata> {
    // Ensure user is authenticated before making the request
    try {
      const response = await firstValueFrom(
        this.http.get<SessionMetadata>(`${this.baseUrl()}/${sessionId}/metadata`, {
          context: new HttpContext().set(SUPPRESS_ERROR_TOAST, options.quiet ?? false),
        })
      );
      // A fork's turns pin to its root's microVM; learn it before the next send.
      this.affinity.record(sessionId, response?.rootSessionId);

      return response;
    } catch (error) {
      throw error;
    }
  }

  /**
   * Updates session metadata.
   * Performs a deep merge - only updates fields that are provided.
   * 
   * @param sessionId - UUID of the session
   * @param updates - Partial metadata updates
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   * 
   * @example
   * ```typescript
   * const updated = await sessionService.updateSessionMetadata(
   *   '8e70ae89-93af-4db7-ba60-f13ea201f4cd',
   *   { title: 'New Title', starred: true }
   * );
   * ```
   */
  async updateSessionMetadata(
    sessionId: string,
    updates: UpdateSessionMetadataRequest
  ): Promise<SessionMetadata> {
    try {
      const response = await firstValueFrom(
        this.http.put<SessionMetadata>(
          `${this.baseUrl()}/${sessionId}/metadata`,
          updates
        )
      );

      // Mirror the persisted state into the in-memory currentSession so
      // downstream signal consumers (active prompt hydration, assistant_id
      // checks, model preference) see the just-saved values immediately
      // without waiting for the next session fetch.
      if (this.currentSession().sessionId === sessionId) {
        this.currentSession.update(current => ({ ...current, ...response }));
      }

      return response;
    } catch (error) {
      throw error;
    }
  }

  /**
   * Updates the title of a session.
   * 
   * @param sessionId - UUID of the session
   * @param title - New title for the session
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   */
  async updateSessionTitle(sessionId: string, title: string): Promise<SessionMetadata> {
    return this.updateSessionMetadata(sessionId, { title });
  }

  /**
   * Toggles the starred status of a session.
   * 
   * @param sessionId - UUID of the session
   * @param starred - Starred status
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   */
  async toggleStarred(sessionId: string, starred: boolean): Promise<SessionMetadata> {
    return this.updateSessionMetadata(sessionId, { starred });
  }

  /**
   * Updates the tags for a session.
   * 
   * @param sessionId - UUID of the session
   * @param tags - Array of tags
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   */
  async updateSessionTags(sessionId: string, tags: string[]): Promise<SessionMetadata> {
    return this.updateSessionMetadata(sessionId, { tags });
  }

  /**
   * Updates the status of a session.
   * 
   * @param sessionId - UUID of the session
   * @param status - Session status ('active' | 'archived' | 'deleted')
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   */
  async updateSessionStatus(
    sessionId: string,
    status: 'active' | 'archived' | 'deleted'
  ): Promise<SessionMetadata> {
    return this.updateSessionMetadata(sessionId, { status });
  }

  /**
   * Updates session preferences.
   *
   * @param sessionId - UUID of the session
   * @param preferences - Session preferences to update
   * @returns Promise resolving to updated SessionMetadata object
   * @throws Error if the API request fails
   */
  async updateSessionPreferences(
    sessionId: string,
    preferences: {
      lastModel?: string;
      enabledTools?: string[];
      // Explicit `null` clears the selection; `undefined` (omitted) leaves it
      // unchanged. The BFF mirrors this convention.
      selectedPromptId?: string | null;
      customPromptText?: string;
    }
  ): Promise<SessionMetadata> {
    return this.updateSessionMetadata(sessionId, preferences);
  }

  /**
   * Deletes a session (soft delete).
   * The session metadata is marked as deleted but cost records are preserved for billing/audit.
   *
   * @param sessionId - UUID of the session to delete
   * @returns Promise that resolves when deletion is complete
   * @throws Error if the API request fails (404 if not found, 500 for server errors)
   *
   * @example
   * ```typescript
   * try {
   *   await sessionService.deleteSession('8e70ae89-93af-4db7-ba60-f13ea201f4cd');
   *   console.log('Session deleted successfully');
   * } catch (error) {
   *   console.error('Failed to delete session:', error);
   * }
   * ```
   */
  async deleteSession(sessionId: string): Promise<void> {
    // Ensure user is authenticated before making the request
    try {
      await firstValueFrom(
        this.http.delete(`${this.baseUrl()}/${sessionId}`)
      );

      // Remove from new session IDs set if present
      this.newSessionIds.delete(sessionId);

      // Optimistically remove from local cache
      this.localSessionsCache.update(sessions =>
        sessions.filter(s => s.sessionId !== sessionId)
      );

      // Clear current session if we just deleted it
      if (this.currentSession().sessionId === sessionId) {
        this.currentSession.set({
          sessionId: '',
          userId: '',
          title: '',
          status: 'active',
          createdAt: '',
          lastMessageAt: '',
          messageCount: 0
        });
      }

      // Trigger sessions resource reload to ensure UI is in sync with backend
      this.sessionsResource.reload();
    } catch (error) {
      throw error;
    }
  }

  /**
   * Bulk delete multiple sessions.
   * Deletes up to 20 sessions at once. Sessions are soft-deleted and cost records
   * are preserved for billing/audit purposes.
   *
   * @param sessionIds - Array of session IDs to delete (max 20)
   * @returns Promise resolving to BulkDeleteSessionsResponse with individual results
   * @throws Error if the API request fails
   *
   * @example
   * ```typescript
   * try {
   *   const result = await sessionService.bulkDeleteSessions([
   *     'session-1',
   *     'session-2',
   *     'session-3'
   *   ]);
   *   console.log(`Deleted ${result.deletedCount} sessions`);
   *   if (result.failedCount > 0) {
   *     console.warn(`Failed to delete ${result.failedCount} sessions`);
   *   }
   * } catch (error) {
   *   console.error('Bulk delete failed:', error);
   * }
   * ```
   */
  async bulkDeleteSessions(sessionIds: string[]): Promise<BulkDeleteSessionsResponse> {
    // Ensure user is authenticated before making the request
    try {
      const response = await firstValueFrom(
        this.http.post<BulkDeleteSessionsResponse>(
          `${this.baseUrl()}/bulk-delete`,
          { sessionIds } as BulkDeleteSessionsRequest
        )
      );

      // Remove successfully deleted sessions from new session IDs set
      for (const result of response.results) {
        if (result.success) {
          this.newSessionIds.delete(result.sessionId);
        }
      }

      // Optimistically remove successfully deleted sessions from local cache
      const deletedIds = new Set(
        response.results
          .filter(r => r.success)
          .map(r => r.sessionId)
      );

      this.localSessionsCache.update(sessions =>
        sessions.filter(s => !deletedIds.has(s.sessionId))
      );

      // Clear current session if it was deleted
      if (deletedIds.has(this.currentSession().sessionId)) {
        this.currentSession.set({
          sessionId: '',
          userId: '',
          title: '',
          status: 'active',
          createdAt: '',
          lastMessageAt: '',
          messageCount: 0
        });
      }

      // Trigger sessions resource reload to ensure UI is in sync with backend
      this.sessionsResource.reload();

      return response;
    } catch (error) {
      throw error;
    }
  }

  /**
   * Adds a new session to the local cache optimistically.
   * This allows the UI to update immediately without waiting for an API refetch.
   * The session will appear at the top of the list until the next API refresh.
   *
   * @param sessionId - The session ID
   * @param userId - The user ID
   * @param title - Optional title for the session (defaults to empty string)
   * @param preferences - The binding the caller already knows (an Agent, a project),
   *   so the row is grouped under its project before the API row arrives. A voice
   *   session's row needs it: no turn reloads the list after the backend writes it.
   *
   * @example
   * ```typescript
   * // When creating a new session
   * sessionService.addSessionToCache('new-session-id', 'user-123');
   * ```
   */
  addSessionToCache(sessionId: string, userId: string, title: string = '', preferences?: SessionPreferences): void {
    const newSession: SessionMetadata = {
      sessionId,
      userId,
      title,
      status: 'active',
      createdAt: new Date().toISOString(),
      lastMessageAt: new Date().toISOString(),
      messageCount: 0,
      ...(preferences ? { preferences } : {}),
    };

    // Mark this session as new to skip metadata fetches
    this.newSessionIds.add(sessionId);
    this.unreadServerRowIds.add(sessionId);

    // Add to local cache (will be merged with API data on next load)
    this.localSessionsCache.update(sessions => {
      return [newSession, ...sessions];
    });
  }

  /**
   * Merges local cache sessions with API sessions.
   * Local cache sessions take precedence and appear first.
   * Deduplicates by sessionId (local cache wins).
   *
   * @param localSessions - Sessions from local cache (optimistic updates)
   * @param apiSessions - Sessions from API
   * @returns Merged and deduplicated session list
   */
  private mergeSessions(localSessions: SessionMetadata[], apiSessions: SessionMetadata[]): SessionMetadata[] {
    // If no local sessions, just return API sessions
    if (localSessions.length === 0) {
      return apiSessions;
    }

    // Create a Set of local session IDs for deduplication
    const localSessionIds = new Set(localSessions.map(s => s.sessionId));

    // Filter out API sessions that are already in local cache
    const uniqueApiSessions = apiSessions.filter(s => !localSessionIds.has(s.sessionId));

    // An optimistic row is created before the backend has bound the session to an
    // agent or a project, so it carries no preferences. Once the API row has them,
    // use them: the list opens the row on its agent and groups a project task
    // under its project without waiting for a reload.
    const apiById = new Map(apiSessions.map(s => [s.sessionId, s] as const));
    const merged = localSessions.map(local => {
      const api = apiById.get(local.sessionId);
      return api?.preferences && !local.preferences ? { ...local, preferences: api.preferences } : local;
    });

    // Return local sessions first (most recent), then unique API sessions
    return [...merged, ...uniqueApiSessions];
  }

  /**
   * Updates the title of a session in the local cache.
   * This allows the UI to update immediately without waiting for an API refetch.
   *
   * @param sessionId - The session ID to update
   * @param title - The new title for the session
   *
   * @example
   * ```typescript
   * // Update session title in cache
   * sessionService.updateSessionTitleInCache('session-id-123', 'New Title');
   * ```
   */
  updateSessionTitleInCache(sessionId: string, title: string): void {
    // Remove from new sessions set since the title is generated after session creation
    // This indicates the session now exists in the backend
    this.newSessionIds.delete(sessionId);

    this.localSessionsCache.update(sessions => {
      return sessions.map(session =>
        session.sessionId === sessionId
          ? { ...session, title }
          : session
      );
    });
  }

  /**
   * Applies a server-generated title everywhere the UI reads one: the
   * sidebar list cache AND — when it's the session being viewed — the
   * `currentSession` signal that drives the top-nav header.
   *
   * The cache→currentSession sync effect in the constructor only covers
   * sessions still in `newSessionIds`, and `updateSessionTitleInCache`
   * removes the id from that set before the effect can run — so callers
   * that only update the cache never rename the header. The top-nav's
   * inline-rename path patches `currentSession` itself for the same
   * reason. Use this for titles arriving from the server (the mid-stream
   * `session_title` SSE event and the post-stream metadata fallback).
   */
  applyServerTitle(sessionId: string, title: string): void {
    this.updateSessionTitleInCache(sessionId, title);
    if (this.currentSession().sessionId === sessionId) {
      this.currentSession.update(current => ({ ...current, title }));
    }
  }


  /**
   * Clears the local session cache.
   * Useful when you want to force a full refresh from the API.
   */
  clearSessionCache(): void {
    this.localSessionsCache.set([]);
    this.unreadServerRowIds.clear();
  }

  /**
   * Reloads the session list from the API if loading is enabled. Called when
   * the tab regains focus so a session that a scheduled (server-side) run left
   * `unread` surfaces its dot without polling. No-op before auth is ready.
   */
  refreshSessions(): void {
    if (this.sessionsRequest()) {
      this.sessionsResource.reload();
    }
  }

  /**
   * Whether the session's current activity has been locally acknowledged as
   * read (see `readWatermarks`). The session list uses this to suppress the
   * server `unread` dot immediately on open, before the server round-trips.
   */
  isLocallyRead(session: SessionMetadata): boolean {
    return this.readWatermarks().get(session.sessionId) === session.lastMessageAt;
  }

  /**
   * Marks a session as read: clears the durable server-side `unread` flag via
   * `POST /sessions/{id}/read`, and optimistically suppresses the dot locally
   * (keyed to the activity being acknowledged) so it vanishes instantly.
   * Best-effort — a failed POST leaves the durable flag set, so the dot simply
   * re-appears on the next list load rather than being silently lost.
   */
  async markSessionRead(session: SessionMetadata): Promise<void> {
    this.readWatermarks.update(watermarks => {
      const next = new Map(watermarks);
      next.set(session.sessionId, session.lastMessageAt);
      return next;
    });
    this.syncCurrentSessionUnread(session.sessionId, false);

    try {
      await firstValueFrom(
        this.http.post<void>(`${this.baseUrl()}/${session.sessionId}/read`, {})
      );
    } catch (error) {
      console.error('Failed to mark session read:', error);
    }
  }

  /**
   * Marks a session as unread — the manual counterpart to `markSessionRead`.
   * Lifts the local read-watermark (so the dot's server-side suppression is
   * released), sets the durable flag via `POST /sessions/{id}/unread`, then
   * refetches the list so the row carries `unread=true` and the sidebar dot
   * returns. Best-effort — a failed POST leaves the flag clear, so the dot
   * simply won't appear rather than being silently wrong.
   */
  async markSessionUnread(session: SessionMetadata): Promise<void> {
    this.readWatermarks.update(watermarks => {
      const next = new Map(watermarks);
      next.delete(session.sessionId);
      return next;
    });
    this.syncCurrentSessionUnread(session.sessionId, true);

    try {
      await firstValueFrom(
        this.http.post<void>(`${this.baseUrl()}/${session.sessionId}/unread`, {})
      );
      // The dot reads off the list row's `unread` field — refetch so it flips.
      this.refreshSessions();
    } catch (error) {
      console.error('Failed to mark session unread:', error);
    }
  }

  /**
   * Mirror an unread change onto `currentSession` when it's the active session,
   * so a menu toggle keyed on `currentSession().unread` flips label instantly.
   */
  private syncCurrentSessionUnread(sessionId: string, unread: boolean): void {
    if (this.currentSession().sessionId === sessionId) {
      this.currentSession.update(current => ({ ...current, unread }));
    }
  }

  constructor() {
    // Eager fetch when this service is instantiated post-bootstrap with an
    // already-authenticated session — the most common case, since
    // APP_INITIALIZER awaits BffSessionService.bootstrap() before any
    // component (including the sidenav that injects us) renders. The effect
    // below handles the rarer login/logout transitions that happen later.
    if (this.bffSession.isAuthenticated()) {
      this.enableSessionsLoading();
    }

    // Track BFF session auth state — toggle the sessions resource on
    // when the user logs in mid-session, off (and clear cache) on logout.
    effect(() => {
      if (this.bffSession.isAuthenticated()) {
        this.enableSessionsLoading();
      } else {
        this.disableSessionsLoading();
        this.clearSessionCache();
      }
    });

    // Effect to trigger resource reload when session ID changes
    effect(() => {
      const id = this.sessionMetadataId();

      if (id) {
        // Check if this is a new session (in cache but not in backend yet)
        if (this.newSessionIds.has(id)) {
          // For new sessions, get metadata from local cache
          const cachedSession = this.localSessionsCache().find(s => s.sessionId === id);
          if (cachedSession) {
            this.currentSession.set(cachedSession);
          }
        } else {
          // For existing sessions, fetch from API
          this.sessionMetadataResource.reload();
        }
      } else {
        // Clear current session when no session is selected
        this.currentSession.set({
          sessionId: '',
          userId: '',
          title: '',
          status: 'active',
          createdAt: '',
          lastMessageAt: '',
          messageCount: 0
        });
      }
    });

    // Effect to sync sessionMetadataResource with currentSession signal
    effect(() => {
      const metadata = this.sessionMetadataResource.value();

      if (metadata && typeof metadata === 'object' && 'sessionId' in metadata) {
        this.currentSession.set(metadata);
      }
    });

    // Effect to sync title updates from cache to currentSession
    effect(() => {
      const cache = this.localSessionsCache();
      const currentSessionId = this.currentSession().sessionId;

      // If we have a current session, check if its title was updated in the cache
      if (currentSessionId && this.newSessionIds.has(currentSessionId)) {
        const cachedSession = cache.find(s => s.sessionId === currentSessionId);
        if (cachedSession && cachedSession.title !== this.currentSession().title) {
          // Only sync the title — replacing the whole object would drop preferences
          // (the list cache doesn't carry the full preferences sub-object)
          this.currentSession.update(current => ({ ...current, title: cachedSession.title }));
        }
      }
    });
  }
}

