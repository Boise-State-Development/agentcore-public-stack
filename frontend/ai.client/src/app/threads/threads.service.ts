import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, computed, inject, resource, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { ThreadNotes, ThreadNotesView, ThreadSummary, normalizeThreadNotes } from './thread.models';

/**
 * The caller's standing threads (`/threads`, chief-of-staff-thread.md §5.4).
 *
 * The list lives here for the life of the tab, so the sidebar shows the copy it has at once and
 * refreshes behind it. Nothing is fetched until the sidebar asks: the backend 404s `/threads`
 * while `STANDING_THREADS_ENABLED` is off, and the sidebar asks only under
 * `features.standingThreads`.
 */
@Injectable({ providedIn: 'root' })
export class ThreadsService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/threads`);
  private readonly listWanted = signal(false);

  /** Read with `hasValue()`: it keeps its copy while it refreshes. */
  readonly threads = resource({
    params: () => (this.listWanted() ? true : undefined),
    loader: () =>
      firstValueFrom(
        this.http.get<ThreadSummary[]>(this.baseUrl(), {
          // A sidebar section that can't load stays empty; it never toasts.
          context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true),
        }),
      ).then(list => (Array.isArray(list) ? list.filter(t => t && t.currentSessionId) : [])),
  });

  /** Show the list: the first call loads it, later ones refresh it behind the copy shown. */
  openList(): void {
    if (!this.listWanted()) {
      this.listWanted.set(true);
      return;
    }
    this.threads.reload();
  }

  /** Refresh the list if it was ever loaded (a post landed, a reply was sent). */
  refresh(): void {
    if (this.listWanted()) this.threads.reload();
  }

  /** The thread whose current day session this is, if the list has it. */
  threadForSession(sessionId: string | null): ThreadSummary | null {
    if (!sessionId || !this.threads.hasValue()) return null;
    return this.threads.value().find(t => t.currentSessionId === sessionId) ?? null;
  }

  /** The user opened the thread's day session, which clears its dot on the server too. */
  markRead(sessionId: string): void {
    if (!this.threads.hasValue()) return;
    const list = this.threads.value();
    if (!list.some(t => t.currentSessionId === sessionId && t.unread)) return;
    this.threads.set(list.map(t => (t.currentSessionId === sessionId ? { ...t, unread: false } : t)));
  }

  async getNotes(scope: string): Promise<ThreadNotesView> {
    const view = await firstValueFrom(
      this.http.get<ThreadNotesView>(`${this.baseUrl()}/${encodeURIComponent(scope)}/notes`),
    );
    return { ...view, notes: normalizeThreadNotes(view?.notes) };
  }

  /**
   * Replace the notes. Rejects with the `HttpErrorResponse`; a 409 means they changed since
   * `notesVersion` was read (a sweep or another tab), so the caller re-reads and says so.
   */
  async putNotes(scope: string, notes: ThreadNotes, notesVersion: number): Promise<ThreadNotesView> {
    const view = await firstValueFrom(
      this.http.put<ThreadNotesView>(
        `${this.baseUrl()}/${encodeURIComponent(scope)}/notes`,
        { notes, notesVersion },
        { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) },
      ),
    );
    return { ...view, notes: normalizeThreadNotes(view?.notes) };
  }

  /**
   * Close one open loop (personal-assistants.md §6.4 step 3): the server removes it and adds a
   * dated "Marked done" What lands line under `notesVersion`, and answers with the new notes. A
   * loop already closed elsewhere answers with the notes as they stand. Rejects with the
   * `HttpErrorResponse`; the caller rolls back and says so, so no global toast.
   */
  async markLoopDone(scope: string, loopId: string): Promise<ThreadNotesView> {
    const view = await firstValueFrom(
      this.http.post<ThreadNotesView>(
        `${this.baseUrl()}/${encodeURIComponent(scope)}/loops/${encodeURIComponent(loopId)}/done`,
        {},
        { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) },
      ),
    );
    return { ...view, notes: normalizeThreadNotes(view?.notes) };
  }
}
