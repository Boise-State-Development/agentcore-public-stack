import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, computed, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { CompactionLevel, CompactionModelPreview } from '../../../admin/manage-models/models/compaction-settings.model';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { ConfigService } from '../../../services/config.service';

/** `GET /compaction-preferences`. Mirrors `apis/app_api/compaction_preferences/routes.py`. */
export interface CompactionPreferences {
  /** The level the user's conversations run on. */
  level: CompactionLevel;
  /** Whose choice that is. */
  source: 'builtin' | 'admin' | 'user';
  /** The user's stored choice, which may not be the one in force. */
  savedLevel: CompactionLevel | null;
  defaultLevel: CompactionLevel;
  userChoiceEnabled: boolean;
  allowedLevels: CompactionLevel[];
  /** False when summarizing is off or uses one fixed limit: levels then have no effect. */
  levelsApply: boolean;
  /** 0 when nothing is stored. Sent back on a write; a stale one is refused with a 409. */
  version: number;
  /** What each level means on each model the user may use. */
  models: CompactionModelPreview[];
}

/** When the user's conversations are summarized. Errors are shown beside the control, never toasted. */
@Injectable({ providedIn: 'root' })
export class CompactionPreferencesService {
  private http = inject(HttpClient);
  private config = inject(ConfigService);
  private readonly url = computed(() => `${this.config.appApiUrl()}/compaction-preferences`);
  private readonly options = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

  load(): Promise<CompactionPreferences> {
    return firstValueFrom(this.http.get<CompactionPreferences>(this.url(), this.options));
  }

  /** Picking the organization's default clears the stored choice, so the user follows it if it moves. */
  save(level: CompactionLevel, version: number): Promise<CompactionPreferences> {
    return firstValueFrom(this.http.put<CompactionPreferences>(this.url(), { level, version }, this.options));
  }
}
