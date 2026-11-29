import { Injectable, inject, signal } from '@angular/core';
import { Dialog } from '@angular/cdk/dialog';
import { firstValueFrom } from 'rxjs';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { ToastService } from '../../services/toast/toast.service';
import {
  InstructionSuggestionDialogComponent,
  InstructionSuggestionDialogData,
  InstructionSuggestionDialogResult,
} from '../components/instruction-suggestion-dialog/instruction-suggestion-dialog.component';
import { ScheduleService } from './schedule.service';

/**
 * Opens the review dialog for a watcher's suggested standing instructions (proactive-trust §3.3),
 * from the bell's `agent_suggestion` row or the schedule's page, and acts on how it closed.
 *
 * Either answer settles the bell row on the server, so the bell re-reads. A root service, so the
 * bell can load it on demand and the schedule page can follow what it answered.
 */
@Injectable({ providedIn: 'root' })
export class InstructionSuggestionService {
  private readonly dialog = inject(Dialog);
  private readonly schedules = inject(ScheduleService);
  private readonly notifications = inject(NotificationsService);
  private readonly toast = inject(ToastService);

  private readonly answered = signal(0);

  /** Bumped each time a suggestion is accepted or dismissed here, so a page showing it re-reads. */
  readonly answeredCount = this.answered.asReadonly();

  async review(data: InstructionSuggestionDialogData): Promise<InstructionSuggestionDialogResult | undefined> {
    const ref = this.dialog.open<InstructionSuggestionDialogResult, InstructionSuggestionDialogData>(
      InstructionSuggestionDialogComponent,
      { data },
    );
    const result = await firstValueFrom(ref.closed);
    if (!result) return undefined;
    if (result.kind === 'accepted') {
      this.schedules.applyServerCopy(result.schedule);
      this.toast.success('Instructions updated', 'Its next run checks everything with the new instructions.');
    } else {
      this.toast.info('Suggestion dismissed', 'Its standing instructions stay as they were.');
    }
    this.answered.update((n) => n + 1);
    void this.notifications.refresh();
    return result;
  }
}
