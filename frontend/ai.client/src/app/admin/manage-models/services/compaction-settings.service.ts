import { Injectable, computed, inject, resource } from '@angular/core';
import { HttpClient, HttpContext } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { ConfigService } from '../../../services/config.service';
import {
  CompactionSettingsResponse,
  CompactionSettingsUpdate,
} from '../models/compaction-settings.model';

/** Reads and writes the Compaction tab (`/admin/compaction`). */
@Injectable({ providedIn: 'root' })
export class CompactionSettingsService {
  private http = inject(HttpClient);
  private config = inject(ConfigService);
  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/admin/compaction`);
  /** The page shows a refused write itself, with the way out of a conflict. */
  private readonly write = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

  readonly settingsResource = resource({
    loader: () => firstValueFrom(this.http.get<CompactionSettingsResponse>(this.baseUrl())),
  });

  /** Replace the settings. A number left out goes back to the deployment's own. */
  async update(update: CompactionSettingsUpdate): Promise<void> {
    this.settingsResource.set(
      await firstValueFrom(this.http.put<CompactionSettingsResponse>(this.baseUrl(), update, this.write)),
    );
  }

  /** Drop every advanced number, keeping the default level and the user-choice rules. */
  async resetOverrides(version: number): Promise<void> {
    this.settingsResource.set(
      await firstValueFrom(
        this.http.delete<CompactionSettingsResponse>(`${this.baseUrl()}/overrides`, {
          ...this.write,
          params: { version },
        }),
      ),
    );
  }
}
