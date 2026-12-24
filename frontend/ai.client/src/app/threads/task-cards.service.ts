import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { ToastService } from '../services/toast/toast.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { ThreadPostsStateService } from './thread-posts-state.service';
import { ThreadsService } from './threads.service';

/** Who would do a task: an Agent the user picked or the model named, or the thread's own. */
export interface TaskAgent {
  /** Sent to Run. Absent means the thread's own Agent, which app-api fills in. */
  agentId?: string;
  name: string;
}

/** The Run sheet (chief-of-staff-thread.md §9.1), opened by Edit instructions: the card, its Agent, and the prompt as edited. */
export interface TaskRunSheet {
  sessionId: string;
  card: HandoffView;
  agent: TaskAgent;
  phase: 'loading' | 'ready' | 'running';
  /** The prompt as the worker wrote it, read when the sheet opened. */
  original: string;
  prompt: string;
  error?: string;
}

/** What Run answers (202). */
interface RunTaskResponse {
  handoffId: string;
  runId: string;
  targetSessionId: string;
}

/** The post a thread re-read is waiting to see: one of `kind` that names the card `taskId`. */
export interface ExpectedTaskPost {
  taskId: string;
  kind: 'task_started' | 'task_result' | 'waiting';
}

/** The parts of `GET /sessions/{id}/messages` a thread re-read takes. */
interface ThreadReplay {
  threadPosts?: unknown;
  handoffs?: HandoffView[];
}

const QUIET = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

/** A thread re-read waiting on a post tries this many times in all, this far apart. */
const THREAD_READ_ATTEMPTS = 3;
const THREAD_READ_RETRY_MS = 4_000;
/** An outcome can start the thread's new day, whose notes sweep may take 20 seconds first. */
const OUTCOME_READ_ATTEMPTS = 8;

/** Why app-api refused to start a task, in words. A 409 is handled apart: the card already ran. */
/** app-api wouldn't take one of the task's files. */
export const TASK_FILE_REFUSED = "A file can't be used for this task. Remove it and attach it again.";

function refusalMessage(status: number): string {
  if (status === 400) return TASK_FILE_REFUSED;
  if (status === 422) return 'Choose an Agent to run this task.';
  if (status === 404) return "You can't use that Agent. Choose another.";
  return "Couldn't start the task. Try again.";
}

function wait(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

/**
 * A standing thread's task cards (chief-of-staff-thread.md §9.4, §9.6). **Start** runs a card as
 * written, in one click: app-api starts the task in the background in its own conversation.
 * **Edit instructions** opens the Run sheet with the card's full prompt, read by id because the
 * thread's replay leaves a suggestion's prompt out, and its Run sends the prompt as edited.
 * The card's row lives in `HandoffStateService` with the session's other handoffs, so every change
 * here is an upsert there.
 */
@Injectable({ providedIn: 'root' })
export class TaskCardsService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly state = inject(HandoffStateService);
  private readonly posts = inject(ThreadPostsStateService);
  private readonly threads = inject(ThreadsService);
  private readonly toast = inject(ToastService);

  private readonly sheet = signal<TaskRunSheet | null>(null);
  /** Cards whose Start is on its way: shown as Starting before app-api answers. */
  private readonly starting = signal<ReadonlySet<string>>(new Set());
  /** Why a card's Start was refused, by card, until it is tried again. */
  private readonly startErrors = signal<ReadonlyMap<string, string>>(new Map());
  /** One re-read of a thread at a time, by session. */
  private readonly threadReads = new Map<string, Promise<boolean>>();

  /** The open Run sheet for `sessionId`, if any. */
  sheetFor(sessionId: string | null | undefined): TaskRunSheet | null {
    const sheet = this.sheet();
    return sheet && sheet.sessionId === sessionId ? sheet : null;
  }

  readonly sheetCardId = computed(() => this.sheet()?.card.handoffId ?? null);

  /** Start was pressed on this card and app-api hasn't answered yet. Reactive. */
  isStarting(handoffId: string): boolean {
    return this.starting().has(handoffId);
  }

  /** Why this card's last Start was refused, if it was. Reactive. */
  startError(handoffId: string): string | null {
    return this.startErrors().get(handoffId) ?? null;
  }

  /**
   * Start: run the card as written, in one click. Without `prompt` none is sent, so the card's own
   * is used and the row isn't marked edited; the Tasks panel sends one when the user added a note. The Agent goes only when one was matched or picked. The card
   * reads as Starting at once, and goes back to its offer with the reason if app-api refuses.
   */
  async start(card: HandoffView, agent: TaskAgent, prompt?: string, fileUploadIds?: readonly string[]): Promise<void> {
    const id = card.handoffId;
    if (this.starting().has(id)) return;
    if (this.sheet()?.card.handoffId === id) this.sheet.set(null);
    this.setStartError(id, null);
    this.setStarting(id, true);
    try {
      const started = await this.postRun(card, agent, prompt, fileUploadIds);
      this.claimed(card, agent, started, prompt !== undefined);
    } catch (error) {
      const status = error instanceof HttpErrorResponse ? error.status : 0;
      if (status === 409) {
        await this.refresh(card);
        this.toast.info('This task already ran or was put away.');
      } else {
        this.setStartError(id, refusalMessage(status));
      }
    } finally {
      this.setStarting(id, false);
    }
  }

  /**
   * What the task's Agent would be told, or `null` when it can't be read. By id, because lists and
   * replays leave a suggestion's prompt out.
   */
  async instructions(card: HandoffView): Promise<string | null> {
    try {
      return (await this.read(card.sessionId, card.handoffId)).request;
    } catch {
      return null;
    }
  }

  /** Edit instructions: open the sheet and read the card's prompt. */
  async editInstructions(card: HandoffView, agent: TaskAgent): Promise<void> {
    this.setStartError(card.handoffId, null);
    this.sheet.set({ sessionId: card.sessionId, card, agent, phase: 'loading', original: '', prompt: '' });
    try {
      const row = await this.read(card.sessionId, card.handoffId);
      if (this.sheet()?.card.handoffId !== card.handoffId) return;
      this.state.upsertRow({ ...row, request: '' });
      this.sheet.update(s => (s ? { ...s, card: row, phase: 'ready', original: row.request, prompt: row.request } : s));
    } catch {
      this.sheet.update(s => (s ? { ...s, phase: 'ready', error: "Couldn't load this task. Close it and try again." } : s));
    }
  }

  setPrompt(prompt: string): void {
    this.sheet.update(s => (s ? { ...s, prompt, error: undefined } : s));
  }

  cancel(): void {
    this.sheet.set(null);
  }

  /** Run the task. The prompt goes only when the user changed it, so an untouched card isn't marked edited. */
  async run(): Promise<void> {
    const sheet = this.sheet();
    if (!sheet || sheet.phase !== 'ready' || !sheet.prompt.trim()) return;
    const { card, agent } = sheet;
    const prompt = sheet.prompt.trim();
    const edited = prompt !== sheet.original.trim() ? prompt : undefined;
    this.sheet.set({ ...sheet, phase: 'running', error: undefined });
    try {
      const started = await this.postRun(card, agent, edited);
      this.claimed(card, agent, started, edited !== undefined);
      this.sheet.set(null);
      this.toast.info(`${agent.name} is on it`, "It works in the background. Anything it would send or change asks you first.");
    } catch (error) {
      const status = error instanceof HttpErrorResponse ? error.status : 0;
      if (status === 409) {
        this.sheet.set(null);
        await this.refresh(card);
        this.toast.info('This task already ran or was put away.');
        return;
      }
      this.sheet.update(s => (s ? { ...s, phase: 'ready', error: refusalMessage(status) } : s));
    }
  }

  /**
   * Re-read a thread session's posts and task cards, and nothing else of the conversation. The
   * posts never stream, so this is how "I've started." and a task's result show without a reload.
   * With `expected`, a read that doesn't bring that post yet is tried again a few times, since
   * the worker can write the post a moment after the card's row moves; a post already here costs
   * no read at all.
   *
   * A task's outcome may instead start the thread's new day, and is then never posted here. The
   * threads list is refreshed with each read, so the page can offer the new day, and the wait
   * ends once the list says the thread moved on.
   */
  async refreshThread(sessionId: string, expected?: ExpectedTaskPost): Promise<void> {
    const outcome = !!expected && expected.kind !== 'task_started';
    const wasCurrent = this.threads.threadForSession(sessionId) !== null;
    const attempts = outcome ? OUTCOME_READ_ATTEMPTS : THREAD_READ_ATTEMPTS;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (expected && this.hasPost(sessionId, expected)) return;
      if (attempt > 0) await wait(THREAD_READ_RETRY_MS);
      if (outcome && wasCurrent && this.threads.threadForSession(sessionId) === null) return;
      this.threads.refresh();
      const read = await this.readThread(sessionId);
      if (!read || !expected) return;
    }
  }

  /**
   * Re-read a card. Its task runs headlessly, so no stream in this tab moves it: the server's copy
   * is the newest there is. A failed read leaves the card as it is.
   */
  async refresh(card: HandoffView): Promise<HandoffView | null> {
    try {
      const row = await this.read(card.sessionId, card.handoffId);
      this.state.upsertRow({ ...row, request: '' });
      return row;
    } catch {
      return null;
    }
  }

  /** `POST …/run`. The prompt goes only when the user changed it; the Agent only when one was chosen. */
  private postRun(
    card: HandoffView,
    agent: TaskAgent,
    prompt?: string,
    fileUploadIds?: readonly string[],
  ): Promise<RunTaskResponse> {
    const body: { agentId?: string; prompt?: string; fileUploadIds?: readonly string[] } = {};
    if (agent.agentId) body.agentId = agent.agentId;
    if (prompt) body.prompt = prompt;
    if (fileUploadIds?.length) body.fileUploadIds = fileUploadIds;
    return firstValueFrom(
      this.http.post<RunTaskResponse>(`${this.url(card.sessionId, card.handoffId)}/run`, body, QUIET),
    );
  }

  /** The card as Run's answer leaves it: claimed, with its task's conversation to link. */
  private claimed(card: HandoffView, agent: TaskAgent, started: RunTaskResponse, edited: boolean): void {
    this.state.upsertRow({
      ...card,
      request: '',
      runClaimedAt: new Date().toISOString(),
      targetSessionId: started.targetSessionId,
      agentName: card.agentName || agent.name,
      ...(edited ? { promptEdited: true } : {}),
    });
  }

  private setStarting(handoffId: string, on: boolean): void {
    this.starting.update(set => {
      if (set.has(handoffId) === on) return set;
      const next = new Set(set);
      if (on) next.add(handoffId);
      else next.delete(handoffId);
      return next;
    });
  }

  private setStartError(handoffId: string, message: string | null): void {
    this.startErrors.update(map => {
      if (message === null && !map.has(handoffId)) return map;
      const next = new Map(map);
      if (message === null) next.delete(handoffId);
      else next.set(handoffId, message);
      return next;
    });
  }

  private hasPost(sessionId: string, expected: ExpectedTaskPost): boolean {
    return this.posts
      .postsFor(sessionId)
      .some(post => post.kind === expected.kind && (post.taskIds ?? []).includes(expected.taskId));
  }

  /**
   * One page of the session's messages for its replays alone: `threadPosts` and `handoffs` come
   * with the first page whatever its size, and the messages themselves are left as this tab has
   * them, so a turn streaming here is never touched. Handoff rows only move forward. A read that
   * fails, or that brings no posts, changes nothing.
   */
  private readThread(sessionId: string): Promise<boolean> {
    const pending = this.threadReads.get(sessionId);
    if (pending) return pending;
    const read = firstValueFrom(
      this.http.get<ThreadReplay>(`${this.config.appApiUrl()}/sessions/${encodeURIComponent(sessionId)}/messages`, {
        ...QUIET,
        params: { limit: '1' },
      }),
    )
      .then(page => {
        if (Array.isArray(page?.threadPosts) && page.threadPosts.length > 0) this.posts.hydrate(sessionId, page.threadPosts);
        if (Array.isArray(page?.handoffs)) this.state.advanceRows(page.handoffs);
        return true;
      })
      .catch(() => false)
      .finally(() => this.threadReads.delete(sessionId));
    this.threadReads.set(sessionId, read);
    return read;
  }

  private read(sessionId: string, handoffId: string): Promise<HandoffView> {
    return firstValueFrom(this.http.get<HandoffView>(this.url(sessionId, handoffId), QUIET));
  }

  private url(sessionId: string, handoffId: string): string {
    return `${this.config.appApiUrl()}/sessions/${encodeURIComponent(sessionId)}/handoffs/${encodeURIComponent(handoffId)}`;
  }
}
