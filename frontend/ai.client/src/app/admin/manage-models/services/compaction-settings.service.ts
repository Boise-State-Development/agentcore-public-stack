import { Injectable, computed, inject, resource } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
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

  readonly settingsResource = resource({
    loader: () => firstValueFrom(this.http.get<CompactionSettingsResponse>(this.baseUrl())),
  });

  /** Replace the settings. A number left out goes back to the deployment's own. */
  async update(update: CompactionSettingsUpdate): Promise<void> {
    this.settingsResource.set(
      await firstValueFrom(this.http.put<CompactionSettingsResponse>(this.baseUrl(), update)),
    );
  }

  /** Drop every advanced number, keeping the default level and the user-choice rules. */
  async resetOverrides(version: number): Promise<void> {
    this.settingsResource.set(
      await firstValueFrom(
        this.http.delete<CompactionSettingsResponse>(`${this.baseUrl()}/overrides`, {
          params: { version },
        }),
      ),
    );
  }
}
