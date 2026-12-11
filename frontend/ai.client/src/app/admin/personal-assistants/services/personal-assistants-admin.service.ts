import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, resource, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { ConfigService } from '../../../services/config.service';
import {
  BlueprintContent,
  BlueprintDetail,
  BlueprintListResponse,
  BlueprintVersion,
} from '../models/blueprint.model';

/**
 * Admin reads and writes on personal-assistant blueprints
 * (`/admin/personal-assistants`, scope `admin.personal_assistants`).
 *
 * The list is a root-level `resource()`, loaded lazily on the page's first
 * `ensureLoaded()`: the endpoint 404s while the flag is off, so nothing asks
 * for it until the page that only exists with the flag on does. Every write
 * that changes the list refreshes it from here, so no caller can forget.
 */
@Injectable({ providedIn: 'root' })
export class PersonalAssistantsAdminService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);

  private readonly baseUrl = computed(() => `${this.config.appApiUrl()}/admin/personal-assistants`);
  private readonly wanted = signal(false);

  readonly list = resource({
    params: () => (this.wanted() ? true : undefined),
    loader: () => firstValueFrom(this.http.get<BlueprintListResponse>(this.baseUrl())),
  });

  /** Load the list on first call, refresh it behind the shown copy after that. */
  ensureLoaded(): void {
    if (this.wanted()) {
      this.list.reload();
    } else {
      this.wanted.set(true);
    }
  }

  async get(blueprintId: string): Promise<BlueprintDetail> {
    return firstValueFrom(this.http.get<BlueprintDetail>(`${this.baseUrl()}/${blueprintId}`));
  }

  async getVersion(blueprintId: string, version: number): Promise<BlueprintVersion> {
    return firstValueFrom(
      this.http.get<BlueprintVersion>(`${this.baseUrl()}/${blueprintId}/versions/${version}`),
    );
  }

  async create(content: BlueprintContent): Promise<BlueprintDetail> {
    const created = await firstValueFrom(this.http.post<BlueprintDetail>(this.baseUrl(), content));
    this.refresh();
    return created;
  }

  async saveDraft(blueprintId: string, content: BlueprintContent): Promise<BlueprintDetail> {
    const saved = await firstValueFrom(
      this.http.put<BlueprintDetail>(`${this.baseUrl()}/${blueprintId}`, content),
    );
    this.refresh();
    return saved;
  }

  async publish(blueprintId: string): Promise<BlueprintDetail> {
    const published = await firstValueFrom(
      this.http.post<BlueprintDetail>(`${this.baseUrl()}/${blueprintId}/publish`, {}),
    );
    this.refresh();
    return published;
  }

  async setRoles(blueprintId: string, roleIds: string[]): Promise<BlueprintDetail> {
    const updated = await firstValueFrom(
      this.http.put<BlueprintDetail>(`${this.baseUrl()}/${blueprintId}/roles`, { roleIds }),
    );
    this.refresh();
    return updated;
  }

  private refresh(): void {
    if (this.wanted()) {
      this.list.reload();
    }
  }
}
