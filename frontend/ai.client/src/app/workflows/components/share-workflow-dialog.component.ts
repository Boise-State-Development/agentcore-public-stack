import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroChevronDown, heroInformationCircle, heroMagnifyingGlass, heroPlus, heroTrash } from '@ng-icons/heroicons/outline';
import { Subject, catchError, debounceTime, distinctUntilChanged, of, switchMap } from 'rxjs';

import { DialogShellComponent } from '../../components/dialog/dialog-shell.component';
import { UserApiService } from '../../users/services/user-api.service';
import { UserSearchResult } from '../../assistants/models/assistant.model';
import { WorkflowsApiService } from '../../services/workflows/workflows-api.service';
import {
  WorkflowPermission,
  WorkflowRef,
  WorkflowShareEntry,
  WorkflowSharePermission,
  WorkflowShares,
} from '../../services/workflows/workflow.models';

/** Good enough to tell an address from a half-typed name: the backend is the authority. */
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface ShareWorkflowDialogData {
  ref: WorkflowRef;
  title: string;
  /** The caller's permission: the owner manages shares, Can edit sees them read-only. */
  permission: WorkflowPermission;
  /** The names of the workflow's Agent steps, to say that sharing doesn't share them. */
  agentNames: string[];
}

/** Nothing to hand back: every change is saved as it is made. `undefined` is the only close. */
export type ShareWorkflowDialogResult = void;

/**
 * Share a workflow (docs/specs/workflow-designer.md §11.1): **Can use** opens, previews and starts it;
 * **Can edit** also saves changes to it. Sharing and deleting stay the owner's.
 *
 * Unlike the Agent dialog, each add, change and removal is saved at once and the list redrawn from
 * the server's answer, so there is no Save to forget and nothing to diff. The share is on the
 * workflow's skill, so a hand-built skill with several workflows shares them all; the designer's own
 * skill holds one.
 *
 * Sharing a workflow shares none of its Agents. Each person's steps are judged as them, so the dialog
 * names the Agents and says so beside the list that does the granting.
 */
@Component({
  selector: 'app-share-workflow-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent, NgIcon],
  providers: [provideIcons({ heroChevronDown, heroInformationCircle, heroMagnifyingGlass, heroPlus, heroTrash })],
  host: { class: 'block' },
  template: `
    <app-dialog-shell
      [title]="'Share ' + data.title"
      description="Choose who can use this workflow, and who can also change it."
      (closed)="close()"
    >
      @if (!canManage()) {
        <p class="rounded-2xl border border-gray-200 bg-gray-50 px-4 py-3 text-sm/6 text-gray-600 dark:border-gray-700 dark:bg-white/5 dark:text-gray-400">
          Only the owner can change who this workflow is shared with.
        </p>
      } @else {
        <section>
          <h3 class="text-sm/6 font-semibold text-gray-900 dark:text-white">Add people</h3>
          <div class="mt-2 flex gap-2">
            <div class="relative min-w-0 flex-1">
              <ng-icon
                name="heroMagnifyingGlass"
                class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                aria-hidden="true"
              />
              <label for="wf-share-add" class="sr-only">Add people by name or email</label>
              <input
                id="wf-share-add"
                type="text"
                cdkFocusInitial
                autocomplete="off"
                [value]="query()"
                (input)="onQuery($any($event.target).value)"
                (keydown.enter)="$event.preventDefault(); addTyped()"
                [disabled]="busy()"
                placeholder="Name or email address"
                class="block w-full rounded-2xl border border-gray-300 bg-white py-2 pr-3 pl-9 text-sm/6 text-gray-900 placeholder:text-gray-500 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:placeholder:text-gray-400"
              />
            </div>
            <div class="relative inline-flex shrink-0">
              <label for="wf-share-permission" class="sr-only">Permission for people you add</label>
              <select
                id="wf-share-permission"
                [value]="newPermission()"
                (change)="newPermission.set($any($event.target).value)"
                class="appearance-none rounded-2xl border border-gray-300 bg-white py-2 pr-9 pl-3 text-sm/6 text-gray-900 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none dark:border-gray-600 dark:bg-gray-900 dark:text-white"
              >
                <option value="viewer">Can use</option>
                <option value="editor">Can edit</option>
              </select>
              <ng-icon
                name="heroChevronDown"
                class="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                aria-hidden="true"
              />
            </div>
          </div>
          <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
            Can use opens, previews and starts it. Can edit also saves changes to it.
          </p>

          @if (query().trim().length > 0) {
            <div class="mt-2 overflow-hidden rounded-2xl border border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-900">
              @if (typedEmails().length; as count) {
                <button
                  type="button"
                  (click)="addTyped()"
                  [disabled]="busy()"
                  class="flex w-full items-center gap-2.5 px-4 py-2.5 text-left text-sm/6 text-gray-900 hover:bg-gray-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-60 dark:text-white dark:hover:bg-gray-800 dark:focus-visible:outline-primary-accessible-dark"
                >
                  <ng-icon name="heroPlus" class="size-4 shrink-0 text-primary-accessible dark:text-primary-accessible-dark" aria-hidden="true" />
                  <span class="truncate">Add {{ count === 1 ? typedEmails()[0] : count + ' email addresses' }}</span>
                </button>
              }
              @if (searching()) {
                <p class="px-4 py-2.5 text-sm/6 text-gray-600 dark:text-gray-400" role="status">Searching for people…</p>
              } @else if (results().length) {
                <ul class="max-h-48 divide-y divide-gray-200 overflow-y-auto dark:divide-gray-700" role="listbox" aria-label="Matching people">
                  @for (person of results(); track person.userId) {
                    <li>
                      <button
                        type="button"
                        role="option"
                        [attr.aria-selected]="hasAccess(person.email)"
                        [disabled]="hasAccess(person.email) || busy()"
                        (click)="add([person.email])"
                        class="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-sm/6 hover:bg-gray-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-60 dark:hover:bg-gray-800 dark:focus-visible:outline-primary-accessible-dark"
                      >
                        <span class="min-w-0 flex-1">
                          <span class="block truncate font-medium text-gray-900 dark:text-white">{{ person.name }}</span>
                          <span class="block truncate text-xs/5 text-gray-600 dark:text-gray-400">{{ person.email }}</span>
                        </span>
                        @if (hasAccess(person.email)) {
                          <span class="shrink-0 text-xs/5 text-gray-600 dark:text-gray-400">Already has access</span>
                        }
                      </button>
                    </li>
                  }
                </ul>
              } @else if (!typedEmails().length && query().trim().length >= 2) {
                <p class="px-4 py-3 text-sm/6 text-gray-600 dark:text-gray-400">
                  Nobody by that name. Type a full email address to add someone who hasn’t signed in yet.
                </p>
              }
            </div>
          }
        </section>
      }

      <section [class.mt-6]="canManage()">
        <div class="flex items-baseline justify-between gap-3">
          <h3 class="text-sm/6 font-semibold text-gray-900 dark:text-white">People with access</h3>
          @if (loaded()) {
            <span class="text-xs/5 text-gray-600 tabular-nums dark:text-gray-400">{{ shares().length }}</span>
          }
        </div>

        @if (!loaded()) {
          <ul aria-hidden="true" class="mt-2 overflow-hidden rounded-2xl border border-gray-200 dark:border-gray-700">
            <li class="flex items-center gap-3 px-4 py-2.5">
              <div class="h-3 flex-1 animate-pulse rounded-sm bg-gray-200 motion-reduce:animate-none dark:bg-gray-700"></div>
              <div class="h-7 w-24 shrink-0 animate-pulse rounded-2xl bg-gray-100 motion-reduce:animate-none dark:bg-gray-800"></div>
            </li>
          </ul>
          <span class="sr-only" role="status">Loading who this workflow is shared with…</span>
        } @else if (!shares().length) {
          <p class="mt-2 rounded-2xl border border-dashed border-gray-300 px-4 py-5 text-center text-sm/6 text-gray-600 dark:border-gray-700 dark:text-gray-400">
            Not shared with anyone yet.
          </p>
        } @else {
          <ul class="mt-2 max-h-56 divide-y divide-gray-200 overflow-y-auto rounded-2xl border border-gray-200 dark:divide-gray-700 dark:border-gray-700" aria-label="People with access">
            @for (entry of shares(); track entry.email) {
              <li class="flex items-center gap-3 px-4 py-2.5">
                <p class="min-w-0 flex-1 truncate text-sm/6 text-gray-900 dark:text-white">{{ entry.email }}</p>
                @if (canManage()) {
                  <div class="relative inline-flex shrink-0">
                    <label class="sr-only" [attr.for]="'wf-share-perm-' + $index">Permission for {{ entry.email }}</label>
                    <select
                      [id]="'wf-share-perm-' + $index"
                      [value]="entry.permission"
                      [disabled]="busy()"
                      (change)="setPermission(entry, $any($event.target).value)"
                      class="appearance-none rounded-2xl border border-gray-300 bg-white py-1 pr-8 pl-2.5 text-xs/5 text-gray-900 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                    >
                      <option value="viewer">Can use</option>
                      <option value="editor">Can edit</option>
                    </select>
                    <ng-icon
                      name="heroChevronDown"
                      class="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                      aria-hidden="true"
                    />
                  </div>
                  <button
                    type="button"
                    (click)="remove(entry)"
                    [disabled]="busy()"
                    [attr.aria-label]="'Remove ' + entry.email"
                    class="flex size-8 shrink-0 items-center justify-center rounded-2xl text-gray-500 hover:bg-state-danger-50 hover:text-state-danger-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-state-danger-500 disabled:opacity-60 dark:text-gray-400 dark:hover:bg-state-danger-900/20 dark:hover:text-state-danger-400"
                  >
                    <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                  </button>
                } @else {
                  <span class="shrink-0 text-xs/5 text-gray-600 dark:text-gray-400">
                    {{ entry.permission === 'editor' ? 'Can edit' : 'Can use' }}
                  </span>
                }
              </li>
            }
          </ul>
        }

        @if (data.agentNames.length) {
          <p class="mt-3 flex items-start gap-2 text-xs/5 text-gray-600 dark:text-gray-400" data-testid="wf-share-agents-note">
            <ng-icon name="heroInformationCircle" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>
              Sharing this workflow doesn’t share its Agents ({{ agentList() }}). Someone who can’t use one of
              them sees that step blocked until they remove it or the Agent’s owner shares it.
            </span>
          </p>
        }
      </section>

      @if (error(); as message) {
        <p role="alert" class="mt-4 rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-2 text-sm/6 text-state-danger-800 dark:border-state-danger-800/60 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          {{ message }}
        </p>
      }
      <p class="sr-only" aria-live="polite">{{ announcement() }}</p>

      <div dialogFooter class="flex justify-end border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        <button
          type="button"
          (click)="close()"
          class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark"
        >
          Done
        </button>
      </div>
    </app-dialog-shell>
  `,
})
export class ShareWorkflowDialogComponent {
  protected readonly data = inject<ShareWorkflowDialogData>(DIALOG_DATA);
  private readonly dialogRef = inject<DialogRef<ShareWorkflowDialogResult>>(DialogRef);
  private readonly workflows = inject(WorkflowsApiService);
  private readonly users = inject(UserApiService);

  protected readonly query = signal('');
  protected readonly results = signal<UserSearchResult[]>([]);
  protected readonly searching = signal(false);
  protected readonly newPermission = signal<WorkflowSharePermission>('viewer');

  protected readonly shares = signal<WorkflowShareEntry[]>([]);
  protected readonly loaded = signal(false);
  /** The owner's own reading of the answer, once loaded; until then, what the caller said. */
  protected readonly canManage = signal(this.data.permission === 'owner');
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly announcement = signal('');

  protected readonly agentList = computed(() => this.data.agentNames.join(', '));

  /** Addresses typed into the field, comma-separated runs included; all of them must parse. */
  protected readonly typedEmails = computed(() => {
    const raw = this.query().trim();
    if (!raw) return [];
    const parts = raw.split(/[,;\s]+/).map((part) => part.trim().toLowerCase()).filter(Boolean);
    const valid = parts.filter((part) => EMAIL_PATTERN.test(part) && !this.hasAccess(part));
    return valid.length === parts.length ? valid : [];
  });

  private readonly queries = new Subject<string>();

  constructor() {
    this.queries
      .pipe(
        debounceTime(250),
        distinctUntilChanged(),
        switchMap((q) => {
          if (q.length < 2 || EMAIL_PATTERN.test(q)) return of({ users: [] as UserSearchResult[] });
          this.searching.set(true);
          return this.users.searchUsers(q, 10).pipe(catchError(() => of({ users: [] as UserSearchResult[] })));
        }),
        takeUntilDestroyed(inject(DestroyRef)),
      )
      .subscribe((response) => {
        this.searching.set(false);
        this.results.set(response.users ?? []);
      });
    void this.load();
  }

  protected onQuery(value: string): void {
    this.query.set(value);
    this.queries.next(value.trim());
  }

  protected hasAccess(email: string): boolean {
    const normalized = email.trim().toLowerCase();
    return this.shares().some((entry) => entry.email === normalized);
  }

  protected addTyped(): void {
    const emails = this.typedEmails();
    if (emails.length) void this.add(emails);
    else if (this.query().trim()) this.error.set('That doesn’t look like an email address.');
  }

  protected async add(emails: string[]): Promise<void> {
    const permission = this.newPermission();
    const label = permission === 'editor' ? 'Can edit' : 'Can use';
    const done = await this.apply(() => this.workflows.share(this.data.ref, emails, permission), 'People couldn’t be added. Try again.');
    if (!done) return;
    this.query.set('');
    this.queries.next('');
    this.results.set([]);
    this.announcement.set(`${emails.length === 1 ? emails[0] : emails.length + ' people'} added with ${label}.`);
  }

  protected async setPermission(entry: WorkflowShareEntry, permission: WorkflowSharePermission): Promise<void> {
    if (entry.permission === permission) return;
    const done = await this.apply(
      () => this.workflows.updateShare(this.data.ref, entry.email, permission),
      'That permission couldn’t be changed. Try again.',
    );
    if (done) this.announcement.set(`${entry.email} now ${permission === 'editor' ? 'can edit' : 'can use'} this workflow.`);
  }

  protected async remove(entry: WorkflowShareEntry): Promise<void> {
    const done = await this.apply(
      () => this.workflows.unshare(this.data.ref, [entry.email]),
      'That person couldn’t be removed. Try again.',
    );
    if (done) this.announcement.set(`${entry.email} no longer has access.`);
  }

  protected close(): void {
    this.dialogRef.close();
  }

  private async load(): Promise<void> {
    try {
      this.adopt(await this.workflows.listShares(this.data.ref));
    } catch (err) {
      this.error.set(this.workflows.messageFor(err, 'Who has this workflow couldn’t be loaded.'));
    } finally {
      this.loaded.set(true);
    }
  }

  /** Run one change, redraw from the server's answer, and say why when it fails. */
  private async apply(call: () => Promise<WorkflowShares>, fallback: string): Promise<boolean> {
    if (this.busy()) return false;
    this.busy.set(true);
    this.error.set(null);
    try {
      this.adopt(await call());
      return true;
    } catch (err) {
      this.error.set(this.workflows.messageFor(err, fallback));
      // A failed change may have half-landed (a dropped connection): show what is stored.
      try {
        this.adopt(await this.workflows.listShares(this.data.ref));
      } catch {
        /* the error above already says something went wrong */
      }
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private adopt(shares: WorkflowShares): void {
    this.shares.set(shares.sharedWith);
    this.canManage.set(shares.canManage);
  }
}
