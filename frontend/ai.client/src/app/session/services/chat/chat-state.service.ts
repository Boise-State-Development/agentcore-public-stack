import { Injectable, Signal, WritableSignal, computed, signal } from '@angular/core';
import type { RequiredModelNotice } from './model-notice-refusal';
import { ContextBreakdown } from '../models/content-types';
import { AwaitingInputKind, SessionMetadata } from '../models/session-metadata.model';

/**
 * How long a live "paused on the user" mark is trusted without the server
 * agreeing. Matches the interactive `pausedTurn` snapshot TTL the stream
 * coordinator writes (one hour); past it the resume route refuses the pause,
 * so a mark older than this would point at a prompt that can no longer resume.
 */
const LIVE_AWAITING_INPUT_TTL_MS = 60 * 60 * 1000;

/**
 * This tab's first-hand knowledge of whether a session's turn is paused on
 * the user, and when it learned it (epoch ms). `kind: null` records that the
 * pause was answered, dismissed or superseded.
 */
interface AwaitingInputMark {
    kind: AwaitingInputKind | null;
    at: number;
}

/**
 * The model provider failed this turn on its side (`provider_unavailable`),
 * and the automatic retries were spent. Drives the outage label and "Try
 * again" under the reply. Live only: the reply's text explains
 * the outage after a reload, and an offer to resend is only honest while the
 * failed turn is still the latest one.
 */
export interface ProviderOutage {
    /** The model that failed, when the server named it. */
    modelId: string | null;
    modelName: string | null;
    /** `ModelProvider` value (`bedrock`, `openai`, …), when known. */
    provider: string | null;
}

/**
 * Mutable chat state for one conversation. Every stream-scoped flag lives
 * here, keyed by session, so two conversations streaming concurrently can
 * never clobber each other's loading spinner, cost badge, Stop button, or
 * "Continue" affordance.
 */
interface SessionChatState {
    loading: WritableSignal<boolean>;
    stopReason: WritableSignal<string | null>;
    lastTurnContinuable: WritableSignal<boolean>;
    /** Set when the last turn failed on the model provider's side. */
    lastTurnProviderOutage: WritableSignal<ProviderOutage | null>;
    /** Set when the server refused the last turn until the user confirms its
     *  model's data-handling notice (`model_notice_required`). Live only. */
    lastTurnModelNotice: WritableSignal<RequiredModelNotice | null>;
    /** True when the last turn was interrupted before completion (Stop /
     *  refresh / dropped connection). Drives the reload chip. */
    lastTurnInterrupted: WritableSignal<boolean>;
    /** Why the last turn was interrupted — gates whether a Continue is
     *  offered ('connection_lost') or not ('user_stopped'). */
    lastTurnInterruptReason: WritableSignal<string | null>;
    costDollars: WritableSignal<number>;
    contextTokens: WritableSignal<number>;
    contextWindow: WritableSignal<number>;
    /** Prompt tokens past which the session's model bills on its long-context
     *  row; 0 when it has none. */
    longContextThreshold: WritableSignal<number>;
    /** What filled the context on the most recent turn, when the backend
     *  could attribute it (Bedrock Converse only; null until a turn streams). */
    contextBreakdown: WritableSignal<ContextBreakdown | null>;
    /** In-flight SSE request controller, one per session. */
    abortController: AbortController | null;
}

/** How a conversation's last turn ended, as the message list reads it. */
export type LastTurnState = {
    [K in
        | 'lastTurnContinuable'
        | 'lastTurnProviderOutage'
        | 'lastTurnModelNotice'
        | 'lastTurnInterrupted'
        | 'lastTurnInterruptReason']: Signal<ReturnType<SessionChatState[K]>>;
};

const NO_LAST_TURN: LastTurnState = {
    lastTurnContinuable: signal(false),
    lastTurnProviderOutage: signal(null),
    lastTurnModelNotice: signal(null),
    lastTurnInterrupted: signal(false),
    lastTurnInterruptReason: signal(null),
};

@Injectable({
    providedIn: 'root'
})
export class ChatStateService {

    /**
     * Per-session state, held in a signal so the viewed-session facades
     * below recompute when a session's state is lazily created.
     */
    private readonly states = signal<ReadonlyMap<string, SessionChatState>>(new Map());

    /**
     * The session the user is currently looking at. Set by the session page
     * on route change (and eagerly by ChatRequestService when it creates a
     * new session, so the composer spinner doesn't wait on navigation).
     * The readonly facades below project this session's state, which keeps
     * existing consumers (composer, cost badge, Continue affordance)
     * unchanged while the underlying state is per-session.
     */
    private readonly viewedSessionIdSignal = signal<string | null>(null);
    readonly viewedSessionId: Signal<string | null> = this.viewedSessionIdSignal.asReadonly();

    /**
     * Sessions whose most recent response finished while the user was looking
     * somewhere else — "unread" until they open the conversation. Held as a
     * signal so the OnPush session-list rows re-render when a background stream
     * completes (dot appears) or the user navigates in (dot clears).
     */
    private readonly unreadSessionIds = signal<ReadonlySet<string>>(new Set());

    /**
     * Sessions whose turn this tab saw pause on the user (or saw that pause
     * end). Overrides the list row's server-derived `awaitingInput` until the
     * row is newer than the mark, so a background stream that ends on a prompt
     * shows its dot without a refetch, and an answered prompt's dot goes at
     * once instead of waiting for the list to catch up.
     */
    private readonly awaitingInputMarks = signal<ReadonlyMap<string, AwaitingInputMark>>(new Map());

    /**
     * When each session's most recent turn finished in this tab (epoch ms).
     * The model's last call ends with the turn, so this is when the prompt
     * cache was last refreshed. Read at decision time only, so a plain map.
     */
    private readonly turnEndedAt = new Map<string, number>();

    /**
     * Sessions whose resume stream was refused because the paused turn could
     * no longer be picked up (`error_kind: 'resume_unavailable'`). The refusal
     * is streamed but not persisted, so the post-resume reload must be skipped
     * or it would erase the only explanation. Read once, then cleared. The
     * value is the backend's reason (`missing`, `expired`, `unknown_interrupt`).
     */
    private readonly resumeUnavailable = new Map<string, string>();

    readonly isChatLoading = computed(() => this.viewedState()?.loading() ?? false);
    readonly currentStopReason = computed(() => this.viewedState()?.stopReason() ?? null);
    readonly lastTurnContinuable = computed(() => this.viewedState()?.lastTurnContinuable() ?? false);
    readonly lastTurnInterrupted = computed(() => this.viewedState()?.lastTurnInterrupted() ?? false);
    readonly lastTurnProviderOutage = computed(() => this.viewedState()?.lastTurnProviderOutage() ?? null);
    readonly lastTurnModelNotice = computed(() => this.viewedState()?.lastTurnModelNotice() ?? null);
    readonly lastTurnInterruptReason = computed(() => this.viewedState()?.lastTurnInterruptReason() ?? null);

    // ----- Session-level cost / context aggregates ---------------------------
    // Drive the cost badge above the composer. Seeded from session metadata
    // on route change, then incrementally updated via the SSE metadata event
    // each turn (addTurnCost / setContext).
    readonly costDollars = computed(() => this.viewedState()?.costDollars() ?? 0);
    readonly contextTokens = computed(() => this.viewedState()?.contextTokens() ?? 0);
    readonly contextWindowSize = computed(() => this.viewedState()?.contextWindow() ?? 0);
    readonly longContextThreshold = computed(() => this.viewedState()?.longContextThreshold() ?? 0);
    readonly contextBreakdown = computed(() => this.viewedState()?.contextBreakdown() ?? null);

    readonly contextPct = computed(() => {
        const window = this.contextWindowSize();
        const tokens = this.contextTokens();
        if (!window || window <= 0) return 0;
        return (tokens / window) * 100;
    });

    // Bumped to ask the message list to scroll the latest user message to the
    // top of the viewport. Lets non-composer submit paths (e.g. an MCP App
    // widget's ui/message) get the same scroll affordance the composer
    // triggers in ChatContainerComponent.onMessageSubmitted.
    private readonly scrollToLastUserSignal = signal(0);
    readonly scrollToLastUserTick: Signal<number> = this.scrollToLastUserSignal.asReadonly();

    /**
     * Point the viewed-session facades at a (possibly null) session. Opening a
     * session also clears its unread flag — the user has now seen whatever
     * response finished while they were away.
     */
    setViewedSession(sessionId: string | null): void {
        this.viewedSessionIdSignal.set(sessionId);
        if (sessionId) {
            this.clearSessionUnread(sessionId);
        }
    }

    /**
     * Sets the chat loading state for a session. When a response *finishes*
     * (loading true→false) in a session the user isn't currently viewing, that
     * conversation is flagged unread so the session list can surface a dot.
     */
    setChatLoading(sessionId: string, loading: boolean): void {
        const state = this.stateFor(sessionId);
        const wasLoading = state.loading();
        state.loading.set(loading);

        // Any new turn in the session ends a pause there: a resume is the
        // user's answer, and a fresh message supersedes the paused turn.
        if (!wasLoading && loading) {
            this.clearSessionAwaitingInput(sessionId);
        }

        if (wasLoading && !loading) {
            this.turnEndedAt.set(sessionId, Date.now());
            if (sessionId !== this.viewedSessionIdSignal()) {
                this.markSessionUnread(sessionId);
            }
        }
    }

    /** When a session's last turn finished in this tab (epoch ms), or null. */
    lastTurnEndedAt(sessionId: string): number | null {
        return this.turnEndedAt.get(sessionId) ?? null;
    }

    /**
     * Whether ANY conversation is streaming, viewed or not. Navigating away
     * from a streaming session keeps its stream alive on purpose, so "the
     * viewed session is idle" does not mean a full page load is safe.
     */
    readonly anySessionLoading = computed(() =>
        [...this.states().values()].some(state => state.loading())
    );

    /** Whether a specific session is currently streaming (loading). */
    isSessionLoading(sessionId: string): boolean {
        return this.states().get(sessionId)?.loading() ?? false;
    }

    // ----- Per-session cost / context reads ----------------------------------
    // The facades above project the VIEWED session, which is right for the main
    // composer and wrong for anything else on screen at the same time. An
    // embedded preview (Designer, marketplace test drive) must never call
    // `setViewedSession` — that would hand the real composer's spinner and cost
    // badge to a conversation in a side panel — so it reads its own session
    // through these instead.
    //
    // Deliberately read-only: unlike `stateFor` they never create a bucket, so
    // they are safe to call from inside a `computed`. A session that has not
    // streamed yet simply reads zero.

    /** How a session's last turn ended. The same names as the viewed session's facades above. */
    lastTurnFor(sessionId: string): LastTurnState {
        return this.states().get(sessionId) ?? NO_LAST_TURN;
    }

    /** A session's running cost total, in dollars. */
    costDollarsFor(sessionId: string): number {
        return this.states().get(sessionId)?.costDollars() ?? 0;
    }

    /** A session's most-recent-turn context tokens. */
    contextTokensFor(sessionId: string): number {
        return this.states().get(sessionId)?.contextTokens() ?? 0;
    }

    /** A session's context window size, or 0 when unknown. */
    contextWindowFor(sessionId: string): number {
        return this.states().get(sessionId)?.contextWindow() ?? 0;
    }

    /** A session's model's long-context pricing line, or 0 when it has none. */
    longContextThresholdFor(sessionId: string): number {
        return this.states().get(sessionId)?.longContextThreshold() ?? 0;
    }

    /** A session's most-recent-turn context breakdown, or null when unknown. */
    contextBreakdownFor(sessionId: string): ContextBreakdown | null {
        return this.states().get(sessionId)?.contextBreakdown() ?? null;
    }

    /** A session's context usage as a percentage of its window. */
    contextPctFor(sessionId: string): number {
        const window = this.contextWindowFor(sessionId);
        if (!window || window <= 0) return 0;
        return (this.contextTokensFor(sessionId) / window) * 100;
    }

    /**
     * Whether a session has an unread response — one that finished streaming
     * while the user was looking at a different conversation. Cleared when the
     * user opens the session (see setViewedSession).
     */
    isSessionUnread(sessionId: string): boolean {
        return this.unreadSessionIds().has(sessionId);
    }

    /**
     * Flags a session's client-side unread state. Set internally when a
     * background stream finishes unwatched (see setChatLoading), and by the
     * session list's "Mark as unread" action for an instant dot — the durable
     * server flag lands async and the list query is eventually consistent, so
     * this signal is what surfaces the dot immediately. Cleared on open.
     */
    markSessionUnread(sessionId: string): void {
        this.unreadSessionIds.update(set => {
            if (set.has(sessionId)) return set;
            const next = new Set(set);
            next.add(sessionId);
            return next;
        });
    }

    /**
     * Clears a session's client-side unread flag. Called internally when a
     * session is opened (see setViewedSession), and by the session list's
     * "Mark as read" action so a background-stream unread dot can be dismissed
     * without opening the conversation.
     */
    clearSessionUnread(sessionId: string): void {
        this.unreadSessionIds.update(set => {
            if (!set.has(sessionId)) return set;
            const next = new Set(set);
            next.delete(sessionId);
            return next;
        });
    }

    /**
     * Records that a session's turn paused on the user. Set by the stream
     * parser when a stream ends on `oauth_required` (with an interrupt id),
     * `tool_approval_required`, `user_question_required` or
     * `browser_login_required` — viewed or not.
     */
    markSessionAwaitingInput(sessionId: string, kind: AwaitingInputKind): void {
        this.setAwaitingInputMark(sessionId, kind);
    }

    /**
     * Records that a session's pause is over: answered (its resume starts a
     * new stream, see setChatLoading), dismissed, or superseded by a new turn.
     */
    clearSessionAwaitingInput(sessionId: string): void {
        this.setAwaitingInputMark(sessionId, null);
    }

    /**
     * What a session-list row's paused turn waits on, or null. The tab's own
     * mark wins while the server row predates it; a row whose `lastMessageAt`
     * is newer reflects a later turn (a scheduled run, another tab) and wins.
     * A live pause mark lapses after the snapshot TTL even if the row never
     * advances, because the server stops offering that pause then too.
     */
    awaitingInputFor(
        session: Pick<SessionMetadata, 'sessionId' | 'lastMessageAt' | 'awaitingInput'>,
    ): AwaitingInputKind | null {
        const serverKind = session.awaitingInput ?? null;
        const mark = this.awaitingInputMarks().get(session.sessionId);
        if (!mark) return serverKind;
        const rowAt = Date.parse(session.lastMessageAt);
        if (Number.isFinite(rowAt) && rowAt > mark.at) return serverKind;
        if (mark.kind && Date.now() - mark.at >= LIVE_AWAITING_INPUT_TTL_MS) return null;
        return mark.kind;
    }

    private setAwaitingInputMark(sessionId: string, kind: AwaitingInputKind | null): void {
        this.awaitingInputMarks.update(marks => {
            const next = new Map(marks);
            next.set(sessionId, { kind, at: Date.now() });
            return next;
        });
    }

    /**
     * Request that the message list scroll the latest user message to the top
     * of the viewport (e.g. after a programmatic, non-composer user turn such
     * as an MCP App widget relaying a `ui/message`).
     */
    requestScrollToLastUser(): void {
        this.scrollToLastUserSignal.update(n => n + 1);
    }

    /**
     * Sets the stop reason for a session's current message.
     */
    setStopReason(sessionId: string, reason: string | null): void {
        this.stateFor(sessionId).stopReason.set(reason);
    }

    /**
     * How a session's last assistant message ended (`end_turn`, `max_tokens`,
     * `error`, …), or null while one is streaming or none has. `error` means
     * the turn's reply is the server's error message.
     */
    stopReasonFor(sessionId: string): string | null {
        return this.states().get(sessionId)?.stopReason() ?? null;
    }

    /**
     * Marks (or clears) whether a session's last turn ended in a recoverable
     * max_tokens truncation that the user can continue from.
     */
    setLastTurnContinuable(sessionId: string, continuable: boolean): void {
        this.stateFor(sessionId).lastTurnContinuable.set(continuable);
    }

    /** Marks (or clears, with null) a provider outage on the session's last turn. */
    setLastTurnProviderOutage(sessionId: string, outage: ProviderOutage | null): void {
        this.stateFor(sessionId).lastTurnProviderOutage.set(outage);
    }

    /** Marks (or clears, with null) a notice the server refused the last turn for. */
    setLastTurnModelNotice(sessionId: string, notice: RequiredModelNotice | null): void {
        this.stateFor(sessionId).lastTurnModelNotice.set(notice);
    }

    /** Records that a session's resume was refused as unresumable, and why. */
    markResumeUnavailable(sessionId: string, reason = 'unknown'): void {
        this.resumeUnavailable.set(sessionId, reason);
    }

    /** Whether the session's last resume was refused; clears the mark. */
    takeResumeUnavailable(sessionId: string): boolean {
        return this.takeResumeRefusal(sessionId) !== null;
    }

    /** Why the session's last resume was refused, or null if it wasn't; clears the mark. */
    takeResumeRefusal(sessionId: string): string | null {
        const reason = this.resumeUnavailable.get(sessionId) ?? null;
        this.resumeUnavailable.delete(sessionId);
        return reason;
    }

    /**
     * Marks (or clears) whether a session's last turn was interrupted before
     * completion, and why. Setting `interrupted=false` also clears the reason.
     */
    setLastTurnInterrupted(sessionId: string, interrupted: boolean, reason: string | null = null): void {
        const state = this.stateFor(sessionId);
        state.lastTurnInterrupted.set(interrupted);
        state.lastTurnInterruptReason.set(interrupted ? reason : null);
    }

    /**
     * Seed a session's cost/context signals from its metadata payload (e.g.
     * when navigating to an existing session).
     */
    seedSessionAggregates(sessionId: string, values: {
        totalCost?: number;
        lastContextTokens?: number;
        contextWindow?: number;
        longContextThreshold?: number;
        contextBreakdown?: ContextBreakdown | null;
    } = {}): void {
        const state = this.stateFor(sessionId);
        state.costDollars.set(values.totalCost ?? 0);
        state.contextTokens.set(values.lastContextTokens ?? 0);
        state.contextWindow.set(values.contextWindow ?? 0);
        state.longContextThreshold.set(values.longContextThreshold ?? 0);
        // Session metadata carries no breakdown, and this re-runs whenever that
        // metadata refreshes — so keep the live one unless a caller has one.
        if (values.contextBreakdown !== undefined) {
            state.contextBreakdown.set(values.contextBreakdown);
        }
    }

    /** Restore a session's breakdown from persisted history (see MessageMapService). */
    seedContextBreakdown(sessionId: string, breakdown: ContextBreakdown): void {
        this.stateFor(sessionId).contextBreakdown.set(breakdown);
    }

    /** Add the cost of a completed turn, or of a settled workflow step's calls, to a session's running total. */
    addTurnCost(sessionId: string, amount: number): void {
        if (!Number.isFinite(amount) || amount <= 0) return;
        this.stateFor(sessionId).costDollars.update(prev => prev + amount);
    }

    /**
     * Set a session's most-recent-turn context tokens (and optionally the
     * window and breakdown). A turn without a breakdown clears the previous
     * one: it described a different prompt, and pairing it with this turn's
     * total would misstate what is in the window.
     */
    setContext(
        sessionId: string,
        tokens: number,
        window?: number,
        breakdown?: ContextBreakdown | null,
        longContextThreshold?: number,
    ): void {
        const state = this.stateFor(sessionId);
        state.contextBreakdown.set(breakdown ?? null);
        if (Number.isFinite(tokens) && tokens >= 0) {
            state.contextTokens.set(tokens);
        }
        if (window !== undefined && Number.isFinite(window) && window > 0) {
            state.contextWindow.set(window);
            // The final metadata event names the line whenever the model has
            // one, so a window without it means this model has none.
            const threshold = longContextThreshold ?? 0;
            state.longContextThreshold.set(Number.isFinite(threshold) && threshold > 0 ? threshold : 0);
        }
    }

    // ----- Abort controller management ---------------------------------------

    /**
     * Create a fresh AbortController for a session's outgoing stream. Any
     * in-flight request for the SAME session is aborted first (double-submit
     * guard); streams for other sessions are untouched.
     */
    createAbortController(sessionId: string): AbortController {
        const state = this.stateFor(sessionId);
        state.abortController?.abort();
        const controller = new AbortController();
        state.abortController = controller;
        return controller;
    }

    /**
     * Release a session's controller once its stream has finished.
     *
     * The counterpart to `createAbortController`, and what makes
     * `streamingSessionIds()` honest: without it a controller outlives its
     * stream for the life of the tab, so every completed turn keeps looking
     * in-flight and the page-hide attribution below marks turns that
     * finished minutes (or days) earlier as `navigated_away`. That is a
     * false "Response interrupted" chip on a complete answer, and a false
     * interruption note prepended to the session's next prompt.
     *
     * Identity-checked: a superseded stream's late teardown must not clear
     * the controller of the stream that replaced it (`createAbortController`
     * installs the replacement before the old stream's abort unwinds).
     */
    releaseAbortController(sessionId: string, controller: AbortController): void {
        const state = this.states().get(sessionId);
        if (state && state.abortController === controller) {
            state.abortController = null;
        }
    }

    /**
     * Session ids with a stream in flight right now.
     *
     * Read at page-hide time to attribute a departure to the turns it
     * actually interrupted. A live controller is the truthful test: it is
     * created per request and released on abort (`abortRequest`) or on
     * stream teardown (`releaseAbortController`), so it tracks the transport
     * rather than the `loading` flag, which other code also drives.
     */
    streamingSessionIds(): string[] {
        return [...this.states().entries()]
            .filter(([, state]) => state.abortController !== null)
            .map(([sessionId]) => sessionId);
    }

    /** Abort a session's in-flight request (Stop button), if any. */
    abortRequest(sessionId: string): void {
        const state = this.states().get(sessionId);
        state?.abortController?.abort();
        if (state) {
            state.abortController = null;
        }
    }

    private viewedState(): SessionChatState | undefined {
        const sessionId = this.viewedSessionIdSignal();
        return sessionId ? this.states().get(sessionId) : undefined;
    }

    /** Get (lazily creating) the state bucket for a session. */
    private stateFor(sessionId: string): SessionChatState {
        const existing = this.states().get(sessionId);
        if (existing) return existing;

        const created: SessionChatState = {
            loading: signal(false),
            stopReason: signal<string | null>(null),
            lastTurnContinuable: signal(false),
            lastTurnProviderOutage: signal<ProviderOutage | null>(null),
            lastTurnModelNotice: signal<RequiredModelNotice | null>(null),
            lastTurnInterrupted: signal(false),
            lastTurnInterruptReason: signal<string | null>(null),
            costDollars: signal(0),
            contextTokens: signal(0),
            contextWindow: signal(0),
            longContextThreshold: signal(0),
            contextBreakdown: signal<ContextBreakdown | null>(null),
            abortController: null,
        };
        this.states.update(map => {
            const next = new Map(map);
            next.set(sessionId, created);
            return next;
        });
        return created;
    }
}
