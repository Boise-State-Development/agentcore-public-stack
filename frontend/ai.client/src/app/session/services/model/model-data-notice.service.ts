import { Injectable, inject } from '@angular/core';
import { Dialog } from '@angular/cdk/dialog';
import { firstValueFrom } from 'rxjs';
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from '../../../components/confirmation-dialog/confirmation-dialog.component';
import {
  ManagedModel,
  keepsConversationsForReview,
} from '../../../admin/manage-models/models/managed-model.model';
import { RequiredModelNotice } from '../chat/model-notice-refusal';
import { ModelNoticeAcknowledgementsService } from './model-notice-acknowledgements.service';

/**
 * The data-handling notice a user confirms before using a model whose
 * provider keeps conversations for review (`apis/shared/models/data_handling.py`).
 *
 * Asked once per model and wording: a confirmation is stored with the
 * notice's digest, so a reworded notice is asked again. Two entry points:
 *
 * - {@link confirmBeforeChoosing}: the chat model picker and the default-model
 *   setting, before the choice applies.
 * - {@link confirmRequired}: a turn the server refused with
 *   `model_notice_required`, which is how an Agent or project bound to such a
 *   model, or a reworded notice, reaches the user. The server is the gate
 *   (`apis/shared/model_notices/gate.py`); this only asks.
 */
@Injectable({ providedIn: 'root' })
export class ModelDataNoticeService {
  private readonly dialog = inject(Dialog);
  private readonly acknowledgements = inject(ModelNoticeAcknowledgementsService);

  /** Whether the user may go ahead with `model`: true for a standard model. */
  async confirmBeforeChoosing(model: ManagedModel): Promise<boolean> {
    if (!keepsConversationsForReview(model)) return true;
    if (await this.alreadyConfirmed(model.modelId, model.dataHandlingNoticeDigest ?? null)) return true;

    const confirmed = await this.ask({
      modelName: model.modelName,
      noticeText:
        model.dataHandlingNoticeText ??
        'Conversations with this model are kept by its provider for review.',
      cancelText: 'Keep my current model',
    });
    if (!confirmed) return false;

    try {
      await this.acknowledgements.acknowledge(model.modelId);
    } catch {
      // The user did confirm; failing to store it only means asking again,
      // here or when the server refuses the first turn.
    }
    return true;
  }

  /**
   * Show the notice the server refused a turn for. True only once the
   * confirmation is stored: the server checks it on the resend, so a resend
   * after a failed save would only be refused again.
   */
  async confirmRequired(notice: RequiredModelNotice): Promise<boolean> {
    const confirmed = await this.ask({
      modelName: notice.modelName,
      noticeText: notice.noticeText,
      cancelText: 'Not now',
    });
    if (!confirmed) return false;
    try {
      await this.acknowledgements.acknowledge(notice.modelId);
      return true;
    } catch {
      return false;
    }
  }

  private async ask(options: { modelName: string; noticeText: string; cancelText: string }): Promise<boolean> {
    const ref = this.dialog.open<boolean>(ConfirmationDialogComponent, {
      data: {
        title: `Before you use ${options.modelName}`,
        message: options.noticeText,
        confirmText: `Use ${options.modelName}`,
        cancelText: options.cancelText,
      } satisfies ConfirmationDialogData,
    });
    return (await firstValueFrom(ref.closed)) === true;
  }

  private async alreadyConfirmed(modelId: string, digest: string | null): Promise<boolean> {
    try {
      const entry = (await this.acknowledgements.list())[modelId];
      return !!entry && entry.noticeDigest === digest;
    } catch {
      return false;
    }
  }
}
