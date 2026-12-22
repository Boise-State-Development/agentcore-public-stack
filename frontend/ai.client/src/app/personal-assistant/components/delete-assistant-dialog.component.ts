import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { DialogShellComponent } from '../../components/dialog/dialog-shell.component';
import { PersonalAssistantService } from '../personal-assistant.service';

export interface DeleteAssistantDialogData {
  name: string;
  /** The assistant's Memory Space, offered for export first (§6.1); absent when it has none. */
  personalSpaceId?: string | null;
}

/** `true` when the user confirmed the delete; `undefined` when they cancelled. */
export type DeleteAssistantDialogResult = true | undefined;

/**
 * Delete the assistant (docs/specs/personal-assistants.md §4.4): its memory, schedules and thread
 * pointer go with it. "The export offer is the client's" (§6.1), so when it has a memory space the
 * dialog offers the space's own export before the button that deletes it.
 */
@Component({
  selector: 'app-delete-assistant-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent],
  host: { class: 'block' },
  template: `
    <app-dialog-shell
      [title]="'Delete ' + data.name + '?'"
      description="Its memory, its brief and check-ins, and its thread go with it. Past conversations stay. This can’t be undone."
      dialogRole="alertdialog"
      (closed)="cancel()"
    >
      @if (data.personalSpaceId) {
        <div class="px-6 pb-2">
          <p class="text-sm/6 text-gray-700 dark:text-gray-300">Want a copy of what it remembers first?</p>
          <button
            type="button"
            (click)="download()"
            [disabled]="downloading()"
            class="mt-2 rounded-2xl border border-gray-300 bg-white px-4 py-2 text-sm/6 font-semibold text-gray-900 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:hover:bg-gray-700"
          >
            {{ downloading() ? 'Preparing…' : downloaded() ? 'Downloaded — download again' : 'Download memory (.zip)' }}
          </button>
          @if (error()) {
            <p role="alert" class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ error() }}</p>
          }
        </div>
      }
      <div dialogFooter class="flex justify-end gap-3 border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        <button
          type="button"
          cdkFocusInitial
          (click)="cancel()"
          class="rounded-2xl px-4 py-2 text-sm/6 font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white"
        >
          Cancel
        </button>
        <button
          type="button"
          (click)="confirm()"
          class="rounded-2xl bg-state-danger-600 px-4 py-2 text-sm/6 font-semibold text-white hover:bg-state-danger-700"
        >
          Delete assistant
        </button>
      </div>
    </app-dialog-shell>
  `,
})
export class DeleteAssistantDialogComponent {
  protected readonly data = inject<DeleteAssistantDialogData>(DIALOG_DATA);
  private readonly dialogRef = inject<DialogRef<DeleteAssistantDialogResult>>(DialogRef);
  private readonly service = inject(PersonalAssistantService);

  protected readonly downloading = signal(false);
  protected readonly downloaded = signal(false);
  protected readonly error = signal<string | null>(null);

  protected async download(): Promise<void> {
    const spaceId = this.data.personalSpaceId;
    if (!spaceId) return;
    this.downloading.set(true);
    this.error.set(null);
    try {
      const blob = await this.service.exportMemory(spaceId);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${this.data.name.replace(/[^\w.-]+/g, '-') || 'assistant'}-memory.zip`;
      link.click();
      URL.revokeObjectURL(url);
      this.downloaded.set(true);
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Couldn’t download the memory.');
    } finally {
      this.downloading.set(false);
    }
  }

  protected confirm(): void {
    this.dialogRef.close(true);
  }

  protected cancel(): void {
    this.dialogRef.close(undefined);
  }
}
