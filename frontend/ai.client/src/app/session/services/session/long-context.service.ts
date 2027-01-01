import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, computed, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { ConfigService } from '../../../services/config.service';
import { SessionLongContext } from '../models/session-metadata.model';
import { SessionService } from './session.service';

/**
 * One conversation's choice to go past a model's long-prompt price line
 * (docs/specs/compaction-threshold-settings.md §3.11). Errors are shown beside the control,
 * never toasted.
 */
@Injectable({ providedIn: 'root' })
export class LongContextService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly sessions = inject(SessionService);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/sessions`);
  private readonly quiet = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

  /** The stored choice and what the conversation's current model offers. Null while the feature is off. */
  async load(sessionId: string): Promise<SessionLongContext | null> {
    return (await this.sessions.getSessionMetadata(sessionId, { quiet: true })).longContext ?? null;
  }

  allow(sessionId: string, modelId: string): Promise<SessionLongContext> {
    return firstValueFrom(this.http.put<SessionLongContext>(this.url(sessionId), { modelId }, this.quiet));
  }

  turnOff(sessionId: string, modelId: string): Promise<SessionLongContext> {
    return firstValueFrom(
      this.http.delete<SessionLongContext>(this.url(sessionId), { ...this.quiet, body: { modelId } }),
    );
  }

  private url(sessionId: string): string {
    return `${this.baseUrl()}/${encodeURIComponent(sessionId)}/long-context`;
  }
}
