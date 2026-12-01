import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { ToastService } from '../services/toast/toast.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';

/** Who would do a task: an Agent the user picked or the model named, or the thread's own. */
export interface TaskAgent {
  /** Sent to Run. Absent means the thread's own Agent, which app-api fills in. */
  agentId?: string;
  name: string;
}

/** The Run sheet (chief-of-staff-thread.md §9.1): the card, its Agent, and the prompt as edited. */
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

const QUIET = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

/**
 * A standing thread's task cards (chief-of-staff-thread.md §9.4, §9.6): Approve opens the Run sheet
 * with the card's full prompt, read by id because the thread's replay leaves a suggestion's prompt
 * out; Run hands it to app-api, which starts the task in the background in its own conversation.
 * The card's row lives in `HandoffStateService` with the session's other handoffs, so every change
 * here is an upsert there.
 */
@Injectable({ providedIn: 'root' })
export class TaskCardsService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly state = inject(HandoffStateService);
  private readonly toast = inject(ToastService);

  private readonly sheet = signal<TaskRunSheet | null>(null);

  /** The open Run sheet for `sessionId`, if any. */
  sheetFor(sessionId: string | null | undefined): TaskRunSheet | null {
    const sheet = this.sheet();
    return sheet && sheet.sessionId === sessionId ? sheet : null;
  }

  readonly sheetCardId = computed(() => this.sheet()?.card.handoffId ?? null);

  /** Approve: open the sheet and read the card's prompt. */
  async approve(card: HandoffView, agent: TaskAgent): Promise<void> {
    const sessionId = card.sessionId;
    this.sheet.set({ sessionId, card, agent, phase: 'loading', original: '', prompt: '' });
    try {
      const row = await this.read(sessionId, card.handoffId);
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
    const { sessionId, card, agent } = sheet;
    const prompt = sheet.prompt.trim();
    const body: { agentId?: string; prompt?: string } = {};
    if (agent.agentId) body.agentId = agent.agentId;
    if (prompt !== sheet.original.trim()) body.prompt = prompt;
    this.sheet.set({ ...sheet, phase: 'running', error: undefined });
    try {
      const started = await firstValueFrom(
        this.http.post<RunTaskResponse>(`${this.url(sessionId, card.handoffId)}/run`, body, QUIET),
      );
      this.state.upsertRow({
        ...card,
        request: '',
        runClaimedAt: new Date().toISOString(),
        targetSessionId: started.targetSessionId,
        agentName: card.agentName || agent.name,
        ...(body.prompt ? { promptEdited: true } : {}),
      });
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
      const message =
        status === 422
          ? 'Choose an Agent to run this task.'
          : status === 404
            ? "You can't use that Agent. Choose another."
            : "Couldn't start the task. Try again.";
      this.sheet.update(s => (s ? { ...s, phase: 'ready', error: message } : s));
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

  private read(sessionId: string, handoffId: string): Promise<HandoffView> {
    return firstValueFrom(this.http.get<HandoffView>(this.url(sessionId, handoffId), QUIET));
  }

  private url(sessionId: string, handoffId: string): string {
    return `${this.config.appApiUrl()}/sessions/${encodeURIComponent(sessionId)}/handoffs/${encodeURIComponent(handoffId)}`;
  }
}
