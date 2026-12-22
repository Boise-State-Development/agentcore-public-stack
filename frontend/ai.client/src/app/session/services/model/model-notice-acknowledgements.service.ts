import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { ConfigService } from '../../../services/config.service';

/** Mirrors `ModelNoticeAcknowledgement` in `apis/shared/model_notices/repository.py`. */
export interface ModelNoticeAcknowledgement {
  acknowledgedAt: string;
  noticeDigest: string | null;
}

interface AcknowledgementsResponse {
  acknowledgements: Record<string, ModelNoticeAcknowledgement>;
}

/**
 * The user's confirmations of model data-handling notices,
 * `/users/me/settings/model-notices`. Stored on an item of their own, not on
 * the user's settings, which the turn path reads before every first token.
 */
@Injectable({ providedIn: 'root' })
export class ModelNoticeAcknowledgementsService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly url = () => `${this.config.appApiUrl()}/users/me/settings/model-notices`;

  async list(): Promise<Record<string, ModelNoticeAcknowledgement>> {
    const response = await firstValueFrom(this.http.get<AcknowledgementsResponse>(this.url()));
    return response.acknowledgements ?? {};
  }

  /**
   * Record that the user confirmed `modelId`'s notice. The server stamps the
   * time and the digest of the notice the catalog holds, so the client never
   * claims a wording it did not show.
   */
  async acknowledge(modelId: string): Promise<Record<string, ModelNoticeAcknowledgement>> {
    const response = await firstValueFrom(
      this.http.post<AcknowledgementsResponse>(this.url(), { modelId }),
    );
    return response.acknowledgements ?? {};
  }
}
