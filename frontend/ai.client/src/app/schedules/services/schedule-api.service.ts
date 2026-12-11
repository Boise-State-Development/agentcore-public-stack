import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, computed, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { ConfigService } from '../../services/config.service';
import { SUPPRESS_ERROR_TOAST } from '../../auth/error.interceptor';
import {
  CreateScheduleRequest,
  ScheduleActionsResponse,
  ScheduledPrompt,
  ScheduleRunsResponse,
  ScheduledPromptsListResponse,
  UpdateScheduleRequest,
  WatchFeedbackResponse,
  WatchStateResponse,
} from '../models/schedule.model';

/**
 * Thin HTTP layer over `/schedules/*` (app-api, cookie-authed). Mirrors
 * `AssistantApiService` — no state, just the wire calls.
 */
@Injectable({
  providedIn: 'root',
})
export class ScheduleApiService {
  private http = inject(HttpClient);
  private config = inject(ConfigService);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/schedules`);

  list(): Observable<ScheduledPromptsListResponse> {
    return this.http.get<ScheduledPromptsListResponse>(this.baseUrl());
  }

  get(scheduleId: string): Observable<ScheduledPrompt> {
    return this.http.get<ScheduledPrompt>(`${this.baseUrl()}/${scheduleId}`);
  }

  create(request: CreateScheduleRequest): Observable<ScheduledPrompt> {
    return this.http.post<ScheduledPrompt>(this.baseUrl(), request);
  }

  update(scheduleId: string, request: UpdateScheduleRequest): Observable<ScheduledPrompt> {
    return this.http.patch<ScheduledPrompt>(`${this.baseUrl()}/${scheduleId}`, request);
  }

  pause(scheduleId: string): Observable<ScheduledPrompt> {
    return this.http.post<ScheduledPrompt>(`${this.baseUrl()}/${scheduleId}/pause`, {});
  }

  resume(scheduleId: string): Observable<ScheduledPrompt> {
    return this.http.post<ScheduledPrompt>(`${this.baseUrl()}/${scheduleId}/resume`, {});
  }

  delete(scheduleId: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl()}/${scheduleId}`);
  }

  /**
   * A personal schedule's runs, newest first (quiet-watcher §3.4). 404s while
   * the backend's PROACTIVE_RUNS_ENABLED is off, so only call it behind
   * `features.proactiveRuns`.
   */
  runs(scheduleId: string): Observable<ScheduleRunsResponse> {
    return this.http.get<ScheduleRunsResponse>(`${this.baseUrl()}/${scheduleId}/runs`);
  }

  /** A watcher's state, or `{state: null}` when it has none. Behind the same flag as `runs`. */
  watchState(scheduleId: string): Observable<WatchStateResponse> {
    return this.http.get<WatchStateResponse>(`${this.baseUrl()}/${scheduleId}/state`);
  }

  /** Start over: clears the watcher's state, so its next run reads everything as new. */
  clearWatchState(scheduleId: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl()}/${scheduleId}/state`);
  }

  /**
   * What a schedule's unattended runs did that isn't known to be read-only, newest first
   * (proactive-trust §7.4). Behind the same flag as `runs`.
   */
  actions(scheduleId: string): Observable<ScheduleActionsResponse> {
    return this.http.get<ScheduleActionsResponse>(`${this.baseUrl()}/${scheduleId}/actions`);
  }

  /** A watcher's feedback counts and the suggestion waiting on them (§3.2–§3.3). Behind the same flag. */
  feedback(scheduleId: string): Observable<WatchFeedbackResponse> {
    return this.http.get<WatchFeedbackResponse>(`${this.baseUrl()}/${scheduleId}/feedback`);
  }

  /**
   * Make the suggestion the watcher's standing instructions. 409 when `suggestionId` is no longer
   * the pending one; the caller says so itself, so the global error toast is suppressed.
   */
  acceptSuggestion(scheduleId: string, suggestionId: string): Observable<ScheduledPrompt> {
    return this.http.post<ScheduledPrompt>(
      `${this.baseUrl()}/${scheduleId}/instruction-suggestion/accept`,
      { suggestionId },
      this.quiet,
    );
  }

  /** Drop the pending suggestion; the instructions stay. 409 as for accept. */
  dismissSuggestion(scheduleId: string, suggestionId: string): Observable<void> {
    return this.http.post<void>(
      `${this.baseUrl()}/${scheduleId}/instruction-suggestion/dismiss`,
      { suggestionId },
      this.quiet,
    );
  }

  private readonly quiet = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };
}
