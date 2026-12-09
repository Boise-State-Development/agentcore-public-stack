import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroPlus } from '@ng-icons/heroicons/outline';

/** One call a source offers: an MCP or Gateway server's tool, by its own name. */
export interface CallOption {
  name: string;
  /** Options group under this heading in the list, such as "Marked read-only". */
  group: string;
  /** Can't be picked here, such as a tool the blueprint forbids. */
  disabled?: boolean;
}

/** A catalog tool a call can come from. */
export interface CallSource {
  id: string;
  name: string;
  /** Catalog category, the source list's heading. */
  group: string;
  /** A server's tools, in catalog order; `null` for a built-in, which is called by its id. */
  calls: readonly CallOption[] | null;
  /** Can't be picked here, such as a source that already has a loop check. */
  disabled?: boolean;
  /** Why it is disabled, appended to its option. */
  note?: string;
}

/** What the admin picked: the source, and the server tool (`null` for a built-in). */
export interface PickedCall {
  source: string;
  toolName: string | null;
}

let nextInstance = 0;

const SELECT =
  'block w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-60 dark:border-gray-600 dark:bg-gray-800 dark:text-white';

/**
 * Pick one call of one catalog tool: a source, then the tool of it (for a server), then Add.
 * The blueprint editor's loop checks and a schedule's Act without asking both name exactly
 * one call each, which a multi-select checklist (`<app-tool-selector>`) can't hold to.
 * Presentational: the parent supplies the rows and decides what an added call becomes.
 */
@Component({
  selector: 'app-blueprint-call-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon],
  providers: [provideIcons({ heroPlus })],
  host: { class: 'block' },
  template: `
    <div class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
      <div>
        <label [for]="uid + '-source'" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">{{ sourceLabel() }}</label>
        <select [id]="uid + '-source'" [class]="SELECT" [value]="sourceId()" (change)="pickSource($event)" [disabled]="!sources().length">
          <option value="">{{ sources().length ? 'Choose a tool…' : 'No tools in the catalog' }}</option>
          @for (group of sourceGroups(); track group.name) {
            <optgroup [label]="group.name">
              @for (s of group.rows; track s.id) {
                <option [value]="s.id" [disabled]="s.disabled">{{ s.name }}@if (s.note) { ({{ s.note }})}</option>
              }
            </optgroup>
          }
        </select>
      </div>
      <div>
        <label [for]="uid + '-call'" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">{{ callLabel() }}</label>
        @if (source(); as s) {
          @if (s.calls === null) {
            <p [id]="uid + '-call'" class="py-2 text-sm/6 text-gray-600 dark:text-gray-400">Built-in, called as {{ s.id }}</p>
          } @else if (!s.calls.length) {
            <p [id]="uid + '-call'" class="py-2 text-sm/6 text-gray-600 dark:text-gray-400">No tools listed for this server</p>
          } @else {
            <select [id]="uid + '-call'" [class]="SELECT + ' font-mono'" [value]="callName()" (change)="pickCall($event)">
              <option value="">Choose a call…</option>
              @for (group of callGroups(); track group.name) {
                <optgroup [label]="group.name">
                  @for (c of group.rows; track c.name) {
                    <option [value]="c.name" [disabled]="c.disabled">{{ c.name }}</option>
                  }
                </optgroup>
              }
            </select>
          }
        } @else {
          <select [id]="uid + '-call'" [class]="SELECT" disabled>
            <option>Choose a tool first</option>
          </select>
        }
      </div>
      <button
        type="button"
        (click)="add()"
        [disabled]="!canAdd()"
        [attr.aria-label]="addLabel()"
        class="inline-flex items-center justify-center gap-1.5 rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600"
      >
        <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
        Add
      </button>
    </div>
  `,
})
export class BlueprintCallPickerComponent {
  readonly sources = input.required<readonly CallSource[]>();
  readonly sourceLabel = input('Tool');
  readonly callLabel = input('Call');
  /** The Add button's accessible name, such as "Add loop check". */
  readonly addLabel = input('Add');
  readonly picked = output<PickedCall>();

  protected readonly uid = `bp-call-picker-${nextInstance++}`;
  protected readonly SELECT = SELECT;

  protected readonly sourceId = signal('');
  protected readonly callName = signal('');

  protected readonly source = computed(() => this.sources().find((s) => s.id === this.sourceId()) ?? null);

  protected readonly sourceGroups = computed(() => groupRows(this.sources()));
  protected readonly callGroups = computed(() => groupRows(this.source()?.calls ?? []));

  protected readonly canAdd = computed(() => {
    const s = this.source();
    if (!s || s.disabled) return false;
    if (s.calls === null) return true;
    const call = s.calls.find((c) => c.name === this.callName());
    return !!call && !call.disabled;
  });

  protected pickSource(event: Event): void {
    this.sourceId.set((event.target as HTMLSelectElement).value);
    this.callName.set('');
  }

  protected pickCall(event: Event): void {
    this.callName.set((event.target as HTMLSelectElement).value);
  }

  protected add(): void {
    const s = this.source();
    if (!s || !this.canAdd()) return;
    this.picked.emit({ source: s.id, toolName: s.calls === null ? null : this.callName() });
    this.sourceId.set('');
    this.callName.set('');
  }
}

function groupRows<T extends { group: string }>(rows: readonly T[]): { name: string; rows: T[] }[] {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const bucket = groups.get(row.group);
    if (bucket) bucket.push(row);
    else groups.set(row.group, [row]);
  }
  return [...groups.entries()].map(([name, groupRows]) => ({ name, rows: groupRows }));
}
