import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../auth/error.interceptor';
import { ConfigService } from '../services/config.service';
import { FEATURES } from '../services/features';
import { ThreadsService } from '../threads/threads.service';
import {
  AssistantSetupBody,
  AssistantSources,
  AssistantState,
  AssistantUpdateBody,
  DependentOpenLoop,
  browserTimezone,
} from './personal-assistant.models';

/**
 * A refused or failed `/assistant` call, with the server's sentence when it gave one.
 * `openLoops` is set when a sources change was refused because open loops depend on a
 * source it removes (409, `code: "open_loops"`); resend with `confirmOpenLoops` to go ahead.
 */
export class PersonalAssistantError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly openLoops: DependentOpenLoop[] = [],
  ) {
    super(message);
    this.name = 'PersonalAssistantError';
  }
}

function dependentLoops(body: unknown): DependentOpenLoop[] {
  const value = body as { code?: unknown; openLoops?: unknown } | null;
  if (value?.code !== 'open_loops' || !Array.isArray(value.openLoops)) return [];
  return value.openLoops.filter(
    (loop): loop is DependentOpenLoop =>
      !!loop && typeof loop.id === 'string' && typeof loop.text === 'string' && typeof loop.source === 'string',
  );
}

function errorOf(error: unknown, fallback: string): PersonalAssistantError {
  if (error instanceof HttpErrorResponse) {
    const detail = (error.error as { detail?: unknown } | null)?.detail;
    if (typeof detail === 'string' && detail) {
      return new PersonalAssistantError(error.status, detail, dependentLoops(error.error));
    }
    if (error.status === 422) return new PersonalAssistantError(422, 'Some of these values aren’t valid. Check them and try again.');
    return new PersonalAssistantError(error.status, fallback);
  }
  return new PersonalAssistantError(0, fallback);
}

/**
 * The signed-in user's personal assistant (docs/specs/personal-assistants.md §4.4, §8).
 *
 * `state` is the last `/assistant` answer, shared by the sidebar entry, the onboarding and the
 * assistant's page, so a setup or a delete updates every one of them. Nothing is requested while
 * `features.personalAssistants` is off, and a 404 (the backend flag off) reads as "nothing
 * offered", never as an error. Every call opts out of the global toast: the pages show errors
 * where they happen.
 */
@Injectable({ providedIn: 'root' })
export class PersonalAssistantService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly features = inject(FEATURES);
  private readonly router = inject(Router);
  private readonly threads = inject(ThreadsService);

  private readonly url = computed(() => `${this.config.appApiUrl()}/assistant`);
  private readonly options = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

  private readonly stateSignal = signal<AssistantState | null>(null);
  /** The last answer; `null` until the first load (or while the flag is off). */
  readonly state = this.stateSignal.asReadonly();
  readonly assistant = computed(() => this.stateSignal()?.assistant ?? null);
  /** The offer, only while the user has no assistant yet. */
  readonly offer = computed(() => (this.stateSignal()?.assistant ? null : (this.stateSignal()?.offer ?? null)));

  private inFlight: Promise<AssistantState | null> | null = null;

  /** Read `/assistant` (adopting a new version server-side). `null` while the feature is off. */
  async load(): Promise<AssistantState | null> {
    if (!this.features.personalAssistants) return null;
    if (this.inFlight) return this.inFlight;
    this.inFlight = (async () => {
      try {
        const state = await firstValueFrom(this.http.get<AssistantState>(this.url(), this.options));
        this.stateSignal.set(state);
        return state;
      } catch (error) {
        if (error instanceof HttpErrorResponse && error.status === 404) {
          this.stateSignal.set({});
          return {};
        }
        throw errorOf(error, 'Couldn’t load your assistant. Try again.');
      } finally {
        this.inFlight = null;
      }
    })();
    return this.inFlight;
  }

  /** Load once: the sidebar's entry calls this on every page, so it never re-requests. */
  async ensureLoaded(): Promise<void> {
    if (this.stateSignal() !== null) return;
    try {
      await this.load();
    } catch {
      // The entry just stays hidden; the pages that need it show the error themselves.
    }
  }

  async sources(): Promise<AssistantSources> {
    try {
      return await firstValueFrom(this.http.get<AssistantSources>(`${this.url()}/sources`, this.options));
    } catch (error) {
      throw errorOf(error, 'Couldn’t load your sources. Try again.');
    }
  }

  async setUp(body: AssistantSetupBody): Promise<AssistantState> {
    try {
      return this.keep(await firstValueFrom(this.http.post<AssistantState>(this.url(), body, this.options)));
    } catch (error) {
      throw errorOf(error, 'Your assistant couldn’t be set up. Try again.');
    }
  }

  /** Only the fields given change; an empty body is never sent. */
  async update(body: AssistantUpdateBody): Promise<AssistantState> {
    try {
      const state = this.keep(await firstValueFrom(this.http.patch<AssistantState>(this.url(), body, this.options)));
      // The thread goes by the assistant's name.
      if (body.name !== undefined) this.threads.refresh();
      return state;
    } catch (error) {
      throw errorOf(error, 'Couldn’t save your changes. Try again.');
    }
  }

  /** Add back one of the blueprint's schedules the copy doesn't have (§7). */
  async addSchedule(blueprintScheduleId: string, timezone: string, hourLocal?: number): Promise<AssistantState> {
    const body: Record<string, unknown> = { blueprintScheduleId, timezone };
    if (hourLocal !== undefined) body['hourLocal'] = hourLocal;
    try {
      return this.keep(await firstValueFrom(this.http.post<AssistantState>(`${this.url()}/schedules`, body, this.options)));
    } catch (error) {
      throw errorOf(error, 'Couldn’t add the schedule. Try again.');
    }
  }

  /**
   * Go to the assistant's thread, which the server starts with a hello when there is none (§8.2).
   * Safe to repeat: an existing thread is opened as it stands.
   */
  async openThread(): Promise<void> {
    let thread: { assistantId: string; sessionId: string };
    try {
      thread = await firstValueFrom(
        this.http.post<{ assistantId: string; sessionId: string }>(
          `${this.url()}/thread`,
          { timezone: browserTimezone() },
          this.options,
        ),
      );
    } catch (error) {
      throw errorOf(error, 'Couldn’t open the chat. Try again.');
    }
    this.threads.refresh();
    await this.router.navigate(['/s', thread.sessionId], { queryParams: { assistantId: thread.assistantId } });
  }

  /**
   * Turn scheduled runs on, as the Schedules page does (`POST /runs/grant` pins the grant to this
   * browser session), so the assistant's brief and check-ins can run while the user is away (§8.1).
   */
  async enableScheduledRuns(): Promise<void> {
    try {
      const status = await firstValueFrom(
        this.http.post<{ enabled?: boolean }>(`${this.config.appApiUrl()}/runs/grant`, {}, this.options),
      );
      if (status?.enabled === false) throw new PersonalAssistantError(409, 'Scheduled runs couldn’t be turned on. Try again.');
    } catch (error) {
      if (error instanceof PersonalAssistantError) throw error;
      throw errorOf(error, 'Scheduled runs couldn’t be turned on. Try again.');
    }
    this.stateSignal.update(previous => (previous ? { ...previous, scheduledRunsEnabled: true } : previous));
  }

  /** The assistant's memory as a zip (`GET /memory/spaces/{id}/export`), for the export before Delete. */
  async exportMemory(spaceId: string): Promise<Blob> {
    try {
      return await firstValueFrom(
        this.http.get(`${this.config.appApiUrl()}/memory/spaces/${encodeURIComponent(spaceId)}/export`, {
          ...this.options,
          responseType: 'blob',
        }),
      );
    } catch (error) {
      throw errorOf(error, 'Couldn’t download your assistant’s memory. Try again.');
    }
  }

  /** Delete the assistant, its memory, its schedules and its thread pointer, then re-read the offer. */
  async remove(): Promise<void> {
    try {
      await firstValueFrom(this.http.delete(this.url(), this.options));
    } catch (error) {
      if (!(error instanceof HttpErrorResponse && error.status === 404)) {
        throw errorOf(error, 'Couldn’t delete your assistant. Try again.');
      }
    }
    this.stateSignal.set(null);
    try {
      await this.load();
    } catch {
      this.stateSignal.set({});
    }
  }

  /** A write's answer replaces the state; a POST/PATCH answer carries no offer, which is right. */
  private keep(state: AssistantState): AssistantState {
    this.stateSignal.update(previous => ({
      ...state,
      // The adoption notice is shown once by GET; a write's answer never carries one.
      notice: state.notice ?? previous?.notice ?? null,
    }));
    return state;
  }

  /** Forget the notice once it was shown. */
  dismissNotice(): void {
    this.stateSignal.update(previous => (previous ? { ...previous, notice: null } : previous));
  }
}
