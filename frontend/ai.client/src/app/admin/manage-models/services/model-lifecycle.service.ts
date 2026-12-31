import { Injectable, computed, inject, resource } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { ConfigService } from '../../../services/config.service';
import {
  ModelLifecycleNotice,
  ModelLifecycleResponse,
  lifecycleCheckStatus,
} from '../models/model-lifecycle.model';

/** Reads the last daily check of our models against AWS's retirement dates. */
@Injectable({ providedIn: 'root' })
export class ModelLifecycleService {
  private http = inject(HttpClient);
  private config = inject(ConfigService);

  readonly lifecycleResource = resource({
    loader: () =>
      firstValueFrom(
        this.http.get<ModelLifecycleResponse>(
          `${this.config.appApiUrl()}/admin/model-lifecycle`,
        ),
      ),
  });

  /** Undefined while loading or after a failure: the model list never waits on this. */
  private readonly lifecycle = computed(() =>
    this.lifecycleResource.hasValue() ? this.lifecycleResource.value() : undefined,
  );

  readonly needsAction = computed(() =>
    (this.lifecycle()?.notices ?? []).filter(notice => notice.needsAction),
  );

  readonly untracked = computed(() => this.lifecycle()?.untracked ?? []);

  readonly byModelId = computed<ReadonlyMap<string, ModelLifecycleNotice>>(
    () => new Map((this.lifecycle()?.notices ?? []).map(notice => [notice.modelId, notice])),
  );

  /** When the check last ran, so one that has stopped doesn't read as "all clear". */
  readonly checkStatus = computed(() => {
    if (this.lifecycleResource.error()) {
      return { text: "Couldn't load AWS retirement dates.", overdue: true };
    }
    const lifecycle = this.lifecycle();
    return lifecycle ? lifecycleCheckStatus(lifecycle.checkedAt, new Date()) : null;
  });

  /** Refetch: a status or replacement edit changes what still needs doing. */
  reload(): void {
    this.lifecycleResource.reload();
  }
}
