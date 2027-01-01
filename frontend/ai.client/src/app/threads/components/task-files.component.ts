import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { ALLOWED_EXTENSIONS } from '../../services/file-upload';
import { ComposerAttachmentsComponent } from '../../session/components/attachment-card/composer-attachments.component';
import { ComposerAddMenuComponent } from '../../session/components/chat-input/composer-add-menu.component';
import { TaskFiles } from '../task-files';

/**
 * A task's files around the field it is typed in (chief-of-staff-thread.md §9.12): their cards
 * above, the add button beside it, and files pasted or dropped on it. `TaskFiles` holds them.
 */
@Component({
  selector: 'app-task-files',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ComposerAddMenuComponent, ComposerAttachmentsComponent],
  host: {
    class: 'block',
    '(paste)': 'onPaste($event)',
    '(dragover)': 'onDragOver($event)',
    '(drop)': 'onDrop($event)',
  },
  template: `
    @if (files().hasCards()) {
      <app-composer-attachments
        [restored]="files().imported()"
        [importing]="files().importing()"
        [pending]="files().uploads()"
        (remove)="files().remove($event)"
        (retry)="files().retry($event)"
      />
    }
    <div class="flex items-end gap-1">
      <input
        #picker
        type="file"
        class="hidden"
        tabindex="-1"
        multiple
        [id]="files().composer + 'files'"
        [accept]="accept"
        (change)="onPicked(picker)"
      />
      <app-composer-add-menu
        [filesOnly]="true"
        [showSkills]="false"
        [remainingFiles]="files().remaining()"
        (pickFromDevice)="picker.click()"
        (sourceFilesPicked)="files().importFiles($event)"
      />
      <ng-content />
    </div>
  `,
})
export class TaskFilesComponent {
  readonly files = input.required<TaskFiles>();

  protected readonly accept = ALLOWED_EXTENSIONS.join(',');

  protected onPicked(field: HTMLInputElement): void {
    const files = [...(field.files ?? [])];
    // So the same file can be picked again after it was removed.
    field.value = '';
    void this.files().add(files);
  }

  protected onPaste(event: ClipboardEvent): void {
    this.take(event, event.clipboardData);
  }

  protected onDragOver(event: DragEvent): void {
    if (event.dataTransfer?.types.includes('Files')) event.preventDefault();
  }

  protected onDrop(event: DragEvent): void {
    this.take(event, event.dataTransfer);
  }

  private take(event: Event, data: DataTransfer | null): void {
    const files = [...(data?.files ?? [])];
    if (!files.length) return;
    event.preventDefault();
    void this.files().add(files);
  }
}
