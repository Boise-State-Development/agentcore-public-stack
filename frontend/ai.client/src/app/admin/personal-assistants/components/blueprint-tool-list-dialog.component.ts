import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { DialogShellComponent } from '../../../components/dialog/dialog-shell.component';
import { ToolSelectorComponent } from '../../../components/tool-selector/tool-selector.component';
import { ToolSelectorItem } from '../../../components/tool-selector/tool-selector.model';

export interface BlueprintToolListDialogData {
  /** The list's name as the editor shows it: `Required`. */
  listLabel: string;
  /** The selector's rows, already blocked for what the other lists hold. */
  items: readonly ToolSelectorItem[];
  /** The list's refs as stored. */
  selected: readonly string[];
  /**
   * The list's refs for a new set of ticks, given the refs it holds now: a server another
   * list holds some tools of becomes its other tools (`resolveListSelection`).
   */
  resolve: (current: readonly string[], next: ReadonlySet<string>) => string[];
}

/** The list's refs on Done; undefined when cancelled. */
export type BlueprintToolListDialogResult = string[] | undefined;

/**
 * Picks the tools of one of a blueprint's tool lists. The editor opens one per list from
 * that list's own button, so the list being edited is never a mode to set. Ticks apply
 * on Done; Cancel, Escape and a click outside drop them.
 */
@Component({
  selector: 'app-blueprint-tool-list-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent, ToolSelectorComponent],
  host: { class: 'block' },
  template: `
    <app-dialog-shell [title]="title" [description]="description" size="lg" (closed)="cancel()">
      <app-tool-selector
        [items]="data.items"
        [selected]="selectedSet()"
        (selectedChange)="select($event)"
        [label]="data.listLabel + ' tools'"
        helperText="A tool already in another list can't be added here. Open a server to choose some of its tools."
        emptyText="No tools in the catalog."
        maxHeight="lg"
      />

      <div dialogFooter class="flex items-center gap-2 border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        <p class="mr-auto text-sm/6 text-gray-600 dark:text-gray-400">{{ summary() }}</p>
        <button
          type="button"
          (click)="cancel()"
          class="rounded-2xl border border-gray-300 bg-white px-4 py-2 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700"
        >
          Cancel
        </button>
        <button
          type="button"
          (click)="done()"
          class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500"
        >
          Done
        </button>
      </div>
    </app-dialog-shell>
  `,
})
export class BlueprintToolListDialogComponent {
  protected readonly data = inject<BlueprintToolListDialogData>(DIALOG_DATA);
  private readonly dialogRef = inject<DialogRef<BlueprintToolListDialogResult>>(DialogRef);

  protected readonly title = `Choose ${this.data.listLabel.toLowerCase()} tools`;
  protected readonly description =
    'A whole tool or server, or one tool of a server. Changes apply to the draft when you choose Done.';

  private readonly selection = signal<string[]>([...this.data.selected]);
  protected readonly selectedSet = computed<ReadonlySet<string>>(() => new Set(this.selection()));
  protected readonly summary = computed(() => {
    const n = this.selection().length;
    return n === 1 ? '1 entry' : `${n} entries`;
  });

  protected select(next: ReadonlySet<string>): void {
    this.selection.set(this.data.resolve(this.selection(), next));
  }

  protected done(): void {
    this.dialogRef.close(this.selection());
  }

  protected cancel(): void {
    this.dialogRef.close(undefined);
  }
}
