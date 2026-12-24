import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { DockedPaneService } from '../session/services/docked-pane/docked-pane.service';
import { HandoffStateService } from '../session/services/handoff/handoff-state.service';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { FEATURES } from '../services/features';
import { ToastService } from '../services/toast/toast.service';
import { ExpectedTaskPost, TASK_FILE_REFUSED, TaskCardsService } from './task-cards.service';
import { taskIsWorking, taskListState } from './task-list';

const QUIET = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

function statusOf(error: unknown): number {
  return error instanceof HttpErrorResponse ? error.status : 0;
}

/** Why app-api refused to add a task, in words. */
function addRefusal(status: number): string {
  switch (status) {
    case 400:
      return TASK_FILE_REFUSED;
    case 401:
    case 403:
      return 'Scheduled runs need turning on again in Schedules before a task can start.';
    case 404:
      return "You can't use that Agent. Choose another.";
    case 422:
      return 'Choose an Agent to do this task.';
    default:
      return "Couldn't add the task. Try again.";
  }
}

/** The post a task's outcome leaves in its thread, or `null` while it has none. */
function outcomePost(task: HandoffView): ExpectedTaskPost['kind'] | null {
  switch (taskListState(task)) {
    case 'waiting':
      return 'waiting';
    case 'review':
    case 'stopped':
      return 'task_result';
    default:
      return null;
  }
}

/** A task to show in the panel. One from an earlier day's thread may not be in the list. */
export interface OpenedTask {
  taskId: string;
  title?: string;
  /** Its conversation, when the row can't be found to say. */
  sessionId?: string;
}

/**
 * The user's task list (`/tasks`, chief-of-staff-thread.md §9.11) and whether its panel is open.
 * A task is a thread's task card, so Start stays `TaskCardsService`'s. The panel shares the one
 * right-docked rail with artifacts and previews, through `DockedPaneService`.
 */
@Injectable({ providedIn: 'root' })
export class TasksService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly pane = inject(DockedPaneService);
  private readonly state = inject(HandoffStateService);
  private readonly cards = inject(TaskCardsService);
  private readonly toast = inject(ToastService);
  private readonly features = inject(FEATURES);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/tasks`);

  private readonly rows = signal<readonly HandoffView[] | null>(null);
  private readonly failed = signal(false);
  private readonly adding = signal(false);
  private readonly addProblem = signal<string | null>(null);
  private readonly busyIds = signal<ReadonlySet<string>>(new Set());
  /** Bumped by every change made here, so a list read that began before it is thrown away. */
  private revision = 0;
  private reading: Promise<void> | null = null;

  /** The tasks, or `null` before the first read. */
  readonly tasks = this.rows.asReadonly();
  /** The last read failed. What was read before is still shown. */
  readonly loadFailed = this.failed.asReadonly();
  readonly isAdding = this.adding.asReadonly();
  readonly addError = this.addProblem.asReadonly();
  /** Tasks are a thread's task cards, which are handoffs. */
  readonly isAvailable = this.features.standingThreads && this.features.handoffs;
  readonly isOpen = computed(() => this.pane.owner() === 'tasks');

  /** The user closed the panel, so it stays closed until they open it or the app reloads. */
  private readonly closedByUser = signal(false);
  /** The panel opens on its own beside a thread: the rail is free and the user hasn't closed it. */
  readonly opensByDefault = computed(() => this.isAvailable && !this.closedByUser() && this.pane.owner() === null);

  private readonly openedTask = signal<OpenedTask | null>(null);
  /** The task shown in the panel, or `null` while it shows the list. */
  readonly opened = this.openedTask.asReadonly();

  open(): void {
    this.closedByUser.set(false);
    this.pane.claim('tasks');
  }

  /** The user closed it. */
  close(): void {
    this.closedByUser.set(true);
    this.pane.release('tasks');
  }

  /** Put the panel away without the user having asked: the thread left the page, or it needs the room. */
  hide(): void {
    this.pane.release('tasks');
  }

  /** Show one task in the panel: its conversation, or what it proposes when it hasn't started. */
  openTask(task: OpenedTask): void {
    this.openedTask.set(task);
    this.open();
  }

  /** Back to the list. */
  showList(): void {
    this.openedTask.set(null);
  }

  isBusy(taskId: string): boolean {
    return this.busyIds().has(taskId);
  }

  clearAddError(): void {
    this.addProblem.set(null);
  }

  /** Read the list. Calls made while one is in flight share it. */
  refresh(): Promise<void> {
    this.reading ??= this.read().finally(() => (this.reading = null));
    return this.reading;
  }

  /** Add a task and start it. `true` once app-api took it, so the caller can clear its input. */
  async add(prompt: string, scope: string, agentId?: string, fileUploadIds: readonly string[] = []): Promise<boolean> {
    const text = prompt.trim();
    if (!text || this.adding()) return false;
    this.adding.set(true);
    this.addProblem.set(null);
    try {
      const task = await firstValueFrom(
        this.http.post<HandoffView>(
          this.baseUrl(),
          { prompt: text, scope, ...(agentId ? { agentId } : {}), ...(fileUploadIds.length ? { fileUploadIds } : {}) },
          QUIET,
        ),
      );
      this.change(rows => [task, ...rows.filter(row => row.handoffId !== task.handoffId)]);
      // "I've started." lands in the thread a moment later, and nothing streams it.
      void this.cards.refreshThread(task.sessionId, { taskId: task.handoffId, kind: 'task_started' });
      return true;
    } catch (error) {
      this.addProblem.set(addRefusal(statusOf(error)));
      return false;
    } finally {
      this.adding.set(false);
    }
  }

  /** Mark a task done; it moves to Resolved at once and comes back if app-api refuses. */
  async markDone(task: HandoffView): Promise<void> {
    await this.update(task, { ...task, resolvedAt: new Date().toISOString() }, 'done', "Couldn't mark it done");
  }

  /** Undo done. */
  async reopen(task: HandoffView): Promise<void> {
    const { resolvedAt: _resolvedAt, ...open } = task;
    // A suggestion marked done was put away; offered again, it is open.
    const row: HandoffView = task.status === 'dismissed' ? { ...open, status: 'open', expiresAt: undefined } : open;
    await this.update(task, row, 'reopen', "Couldn't reopen it");
  }

  /** Take a task off the list. Its conversation stays; a suggestion is also put away in its thread. */
  async remove(task: HandoffView): Promise<void> {
    if (this.isBusy(task.handoffId)) return;
    this.setBusy(task.handoffId, true);
    try {
      await firstValueFrom(this.http.delete<void>(this.url(task.handoffId), QUIET));
      this.drop(task);
      if (task.status === 'open') this.syncCard({ ...task, status: 'dismissed' });
    } catch (error) {
      // Already gone, on another device: what the user asked for.
      if (statusOf(error) === 404) this.drop(task);
      else await this.refused(error, "Couldn't delete it");
    } finally {
      this.setBusy(task.handoffId, false);
    }
  }

  /** Take a deleted task off the list, and out of the panel if it is the one shown. */
  private drop(task: HandoffView): void {
    this.change(rows => rows.filter(row => row.handoffId !== task.handoffId));
    if (this.openedTask()?.taskId === task.handoffId) this.showList();
  }

  private async update(task: HandoffView, shown: HandoffView, action: 'done' | 'reopen', problem: string): Promise<void> {
    if (this.isBusy(task.handoffId)) return;
    this.setBusy(task.handoffId, true);
    this.replace(shown);
    try {
      const row = await firstValueFrom(this.http.post<HandoffView>(`${this.url(task.handoffId)}/${action}`, {}, QUIET));
      this.replace(row);
      this.syncCard(row);
    } catch (error) {
      this.replace(task);
      await this.refused(error, problem);
    } finally {
      this.setBusy(task.handoffId, false);
    }
  }

  private async refused(error: unknown, problem: string): Promise<void> {
    if (statusOf(error) === 409) {
      this.toast.info('This task changed. Here is where it stands now.');
      await this.refresh();
      return;
    }
    this.toast.error(problem, 'Try again.');
  }

  private async read(): Promise<void> {
    const revision = this.revision;
    try {
      const response = await firstValueFrom(this.http.get<{ tasks: HandoffView[] }>(this.baseUrl(), QUIET));
      this.failed.set(false);
      if (revision !== this.revision) return;
      const before = this.rows();
      const after = Array.isArray(response?.tasks) ? response.tasks : [];
      this.rows.set(after);
      this.followOutcomes(before ?? [], after);
    } catch {
      this.failed.set(true);
    }
  }

  /** A task that was working has stopped: its outcome is in its thread, or about to be, and nothing streams it. */
  private followOutcomes(before: readonly HandoffView[], after: readonly HandoffView[]): void {
    const working = new Set(before.filter(row => taskIsWorking(taskListState(row))).map(row => row.handoffId));
    for (const task of after) {
      const kind = working.has(task.handoffId) ? outcomePost(task) : null;
      if (kind) void this.cards.refreshThread(task.sessionId, { taskId: task.handoffId, kind });
    }
  }

  /** Keep the card in the open thread in step. One this tab doesn't hold is left alone. */
  private syncCard(row: HandoffView): void {
    if (this.state.rowsFor(row.sessionId).some(held => held.handoffId === row.handoffId)) {
      this.state.upsertRow({ ...row, request: '' });
    }
  }

  private replace(row: HandoffView): void {
    this.change(rows => rows.map(existing => (existing.handoffId === row.handoffId ? row : existing)));
  }

  private change(update: (rows: readonly HandoffView[]) => readonly HandoffView[]): void {
    this.revision += 1;
    this.rows.update(rows => update(rows ?? []));
  }

  private setBusy(taskId: string, on: boolean): void {
    this.busyIds.update(ids => {
      const next = new Set(ids);
      if (on) next.add(taskId);
      else next.delete(taskId);
      return next;
    });
  }

  private url(taskId: string): string {
    return `${this.baseUrl()}/${encodeURIComponent(taskId)}`;
  }
}
