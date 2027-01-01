import { Injectable, computed, inject, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { HttpClient } from '@angular/common/http';
import { ConfigService } from '../../../services/config.service';
import { AgentSpendResponse } from '../models';

/**
 * The Agents tab's data. Held here rather than on the panel, which is destroyed
 * on every tab switch: coming back to the same month shows the rows it had while
 * they refresh. Nothing is asked for until the tab opens.
 */
@Injectable({ providedIn: 'root' })
export class AgentSpendService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ConfigService);
  private readonly url = computed(() => `${this.config.appApiUrl()}/admin/costs/agents`);
  private readonly period = signal<string | undefined>(undefined);

  readonly spend = rxResource({
    params: () => this.period(),
    stream: ({ params }) => this.http.get<AgentSpendResponse>(this.url(), { params: { period: params } }),
  });

  /** A new month loads fresh; the month already shown refreshes behind its rows. */
  show(period: string): void {
    if (this.period() === period) {
      this.spend.reload();
    } else {
      this.period.set(period);
    }
  }
}
